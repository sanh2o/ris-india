#!/usr/bin/env python3
"""Add the browsable, search-engine-friendly parts of the public site to main/docs/ (after build_public.py).

  about.html            introduction: what this is, why, what it does not do, sources, corrections
  read.html             how to read the site, and what "No public finding" means
  checks/               one page per check, from detectors/<name>/CARD.md
  checked/              every paper the screen has taken: a filter page, plain listing pages by year (crawlable),
                        and one JSON file per year; docs/data/checked_papers_<year>.csv for download
  sitemap.xml, robots.txt, and canonical / description / structured-data tags on every page

The list of checked papers shows each paper's public status: "No public finding", why it was not screened, or an
objective, diplomatic "Automated flag for review: ..." summary of what was flagged (never claiming fraud or
misconduct). Titles containing a word the S2 safeguard bans from public pages are left out; the PMCID and DOI still
identify the paper.

Bulky generated parts (checked/, data/) are built in data/interim/site_extra/ and are not committed to the main branch: scripts/publish.py pushes the whole site
to the one-commit `site` branch, which the Pages workflow deploys.
"""
from __future__ import annotations

import csv
import html
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

MAIN = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(MAIN / "src"))
from guards.publish_guard import S1_FORBIDDEN_KEYS, S2_FORBIDDEN_RE  # noqa: E402
from pipeline.tracker_db import DEFAULT_DB_PATH  # noqa: E402

DOCS = MAIN / "docs"
# The bulky generated parts (checked/, data/) are built outside docs/ so the safeguard runs the dashboard repeats stay fast;
# update_github.sh merges them into the public copy, where publish_guard.py checks them before every commit and push.
EXTRA = Path(os.environ.get("RIS_SITE_EXTRA", MAIN / "data" / "interim" / "site_extra"))
URL = "https://sanh2o.github.io/ris-india/"
REPO = "https://github.com/sanh2o/ris-india"
PER_PAGE = 500
SCREENED = ("NO_SIGNAL", "CANDIDATE", "AGENT_TRIAGED")
NOT_SCREENED = {"unsupported_field": "field not covered by the checks yet", "no_oa": "no open-access full text",
                "fetch_blocked": "full text could not be fetched", "non_english": "not in English"}
CHECK_NAMES = {"stats_recompute": "P-values recomputed", "count_percent": "Counts against percentages", "ratio_interval": "Ratios against their intervals",
               "retracted_reference": "References to retracted papers", "tortured_phrases": "Tortured phrases", "text_overlap": "Shared text between papers",
               "number_mismatch": "Abstract against results (AI reading)", "seeded_random": "Random-number match in tables",
               "seeded_random_files": "Random-number match in data files"}
FLAG_LABELS = {
    "stats_recompute": "statistical test recomputation difference",
    "count_percent": "count/percentage discrepancy",
    "ratio_interval": "ratio/confidence-interval discrepancy",
    "retracted_reference": "citation to a retracted paper",
    "tortured_phrases": "unusual phrasing",
    "text_overlap": "text overlap",
    "number_mismatch": "number mismatch between abstract and results",
    "seeded_random": "random-number pattern in tables",
    "seeded_random_files": "random-number pattern in supplementary data",
}
NAV = [("", "Results"), ("checked/", "Papers checked"), ("checks/", "Checks"), ("method.html", "Methodology"), ("about.html", "About"), ("read.html", "How to read")]
TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def nav(depth: int, here: str) -> str:
    up = "../" * depth
    links = "".join(f'<a href="{up}{href}"{" aria-current=\"page\"" if href == here else ""}>{label}</a>' for href, label in NAV)
    return f'<nav aria-label="Sections">{links}<a href="{REPO}">Code</a></nav>'


def head_tags(path: str, title: str, description: str, jsonld: dict | None = None) -> str:
    tags = [f'<link rel="canonical" href="{URL}{path}">', f'<meta property="og:title" content="{esc(title)}">',
            f'<meta property="og:description" content="{esc(description)}">', f'<meta property="og:url" content="{URL}{path}">',
            '<meta property="og:type" content="website">', '<meta property="og:site_name" content="Research Integrity Screen India">']
    if jsonld:
        tags.append(f'<script type="application/ld+json">{json.dumps(jsonld, ensure_ascii=False)}</script>')
    if path == "":  # search-engine ownership tags, one token a line in config/site_verification.txt (public by design)
        f = MAIN / "config" / "site_verification.txt"
        for token in (f.read_text(encoding="utf-8").split() if f.is_file() else []):
            if re.fullmatch(r"[A-Za-z0-9_-]{20,100}", token):
                tags.append(f'<meta name="google-site-verification" content="{token}">')
    return "\n  ".join(tags)


def page(path: str, title: str, description: str, body: str, jsonld: dict | None = None, script: str = "") -> str:
    depth = path.count("/")
    here = path if path.endswith(".html") and "/" not in path else (path.split("/")[0] + "/" if "/" in path else path)
    up = "../" * depth
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  {head_tags(path, title, description, jsonld)}
  <link rel="stylesheet" href="{up}explorer.css">
  <link rel="stylesheet" href="{up}site.css">
</head>
<body>
  <header id="top">
    <div class="brand"><p class="h1"><a href="{up or './'}">Research Integrity Screen <span>India</span></a></p><p>Open checks for numbers, references and text that do not add up in research papers.</p></div>
    {nav(depth, here)}
  </header>
  <main class="wrap prose">
{body}
  </main>
  <footer class="wrap foot"><p>Software checks only. A flag is a place where printed items do not agree by a stated rule; it says nothing about people. <a href="{up}read.html#corrections">Corrections</a> · <a href="{REPO}">Code and data</a> · Updated {TODAY}</p></footer>
{script}</body>
</html>
"""


# ---------------------------------------------------------------- a small Markdown subset, for the check cards

def _inline(s: str) -> str:
    s = esc(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![*\w])\*([^*]+)\*(?![*\w])", r"<em>\1</em>", s)
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', s)


def markdown(md: str, drop_h1: bool = True) -> str:
    out, para, lines, i = [], [], md.splitlines(), 0

    def flush():
        if para:
            out.append("<p>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para.clear()
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            flush()
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            out.append("<pre>" + esc("\n".join(lines[i + 1:j])) + "</pre>")
            i = j + 1
            continue
        if m := re.match(r"(#{1,4})\s+(.*)", ln):
            flush()
            n = len(m.group(1))
            if not (n == 1 and drop_h1):
                out.append(f"<h{n + 1}>{_inline(m.group(2))}</h{n + 1}>")
        elif ln.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                out.append('<div class="scroll"><table class="plain"><thead><tr>' + "".join(f"<th>{_inline(c)}</th>" for c in rows[0]) + "</tr></thead><tbody>"
                           + "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:]) + "</tbody></table></div>")
            continue
        elif re.match(r"\s*[-*]\s+", ln):
            flush()
            items = []
            while i < len(lines) and re.match(r"\s*[-*]\s+", lines[i]):
                items.append(re.sub(r"\s*[-*]\s+", "", lines[i], count=1))
                i += 1
            out.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + "</ul>")
            continue
        elif not ln.strip():
            flush()
        else:
            para.append(ln.strip())
        i += 1
    flush()
    return "\n".join(out)


# ---------------------------------------------------------------- papers checked

def safe_title(t: str) -> str:
    return "" if not t or S2_FORBIDDEN_RE.search(t) else re.sub(r"\s+", " ", t).strip()


def _format_flag_summary(findings: list[tuple[str, str]]) -> str:
    items: list[str] = []
    seen: set[str] = set()
    for det, loc in findings:
        label = FLAG_LABELS.get(det, det.replace("_", " "))
        loc_clean = safe_title(loc or "")
        entry = f"{label} ({loc_clean})" if loc_clean else label
        if entry not in seen:
            seen.add(entry)
            items.append(entry)
    if not items:
        return "Automated flag for review: automated check triggered"
    shown = items[:4]
    suffix = f" (+{len(items) - 4} more)" if len(items) > 4 else ""
    return "Automated flag for review: " + "; ".join(shown) + suffix


def _sanitize_public(val):
    if isinstance(val, str):
        return S2_FORBIDDEN_RE.sub("[omitted]", val)
    if isinstance(val, list):
        return [_sanitize_public(x) for x in val]
    if isinstance(val, dict):
        return {k: _sanitize_public(v) for k, v in val.items() if str(k).lower() not in S1_FORBIDDEN_KEYS}
    return val


def flagged_details(db: Path = DEFAULT_DB_PATH) -> dict[str, list[dict]]:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out: dict[str, list[dict]] = defaultdict(list)
    for pid, det, ver, tier, score, thr, loc, ev_s, ctx_s in c.execute(
        "SELECT f.paper_id, f.detector_name, f.detector_version, f.tier, f.score, f.threshold, f.location, f.evidence_json, f.source_context_json "
        "FROM findings f JOIN papers p ON p.paper_id = f.paper_id "
        "WHERE p.state IN ('CANDIDATE', 'AGENT_TRIAGED') ORDER BY f.tier ASC, f.finding_id ASC"
    ):
        ev = json.loads(ev_s or "{}")
        ctx = json.loads(ctx_s or "{}")
        ev_clean = {k: v for k, v in ev.items() if k not in ("printed", "cells") and str(k).lower() not in S1_FORBIDDEN_KEYS}
        sl = ctx.get("second_look")
        out[pid].append(_sanitize_public({
            "detector": det or "",
            "version": ver or "",
            "tier": tier or "",
            "location": loc or "",
            "score": score,
            "threshold": thr,
            "claim": ctx.get("claim", ""),
            "quote": ctx.get("quote", ""),
            "second_look": sl if isinstance(sl, dict) else None,
            "evidence": ev_clean,
        }))
    c.close()
    return dict(out)


def checked_rows(db: Path = DEFAULT_DB_PATH) -> list[dict]:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    findings_by_paper: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for pid, det, loc in c.execute("SELECT paper_id, detector_name, location FROM findings ORDER BY finding_id"):
        findings_by_paper[pid].append((det or "", loc or ""))
    out = []
    for pid, doi, title, year, venue, field, state, when in c.execute(
            "SELECT paper_id, doi, title, year, venue, field_profile, state, screened_at FROM papers WHERE state != 'QUEUED'"):
        if state == "NO_SIGNAL":
            status = "No public finding"
        elif state in ("CANDIDATE", "AGENT_TRIAGED"):
            status = _format_flag_summary(findings_by_paper.get(pid, []))
        elif state.startswith("NOT_SCREENED:"):
            status = "Not screened: " + NOT_SCREENED.get(state.split(":", 1)[1], state.split(":", 1)[1].replace("_", " "))
        else:
            continue  # anything a person has moved on is published only through its own approved record
        out.append({"paper_id": pid, "doi": doi or "", "title": safe_title(title), "year": int(year or 0), "journal": venue or "",
                    "field": (field or "").replace("_", " "), "checked": (when or "")[:10], "public_status": status})
    c.close()
    out.sort(key=lambda r: (-r["year"], r["journal"].lower(), r["title"].lower(), r["paper_id"]))
    return out


def paper_link(pid: str) -> str:
    if pid.startswith("PMC"):
        return f"https://pmc.ncbi.nlm.nih.gov/articles/{pid}/"
    if pid.lower().startswith("arxiv"):
        return "https://arxiv.org/abs/" + pid[6:]
    return ""


def row_html(r: dict) -> str:
    link = paper_link(r["paper_id"])
    t = esc(r["title"]) if r["title"] else f'<span class="dim">Title not shown here; open {esc(r["paper_id"])}</span>'
    doi = f' · <a href="https://doi.org/{esc(r["doi"])}">doi:{esc(r["doi"])}</a>' if r["doi"] else ""
    st = esc(r["public_status"])
    if r["public_status"].startswith("Automated flag for review:"):
        st += f' <a class="small" href="../index.html?status=flagged&amp;paper={esc(r["paper_id"])}">Inspect details</a>'
    return (f'<tr><td><a href="{esc(link)}">{t}</a><div class="dim small">{esc(r["paper_id"])}{doi}</div></td>'
            f'<td>{esc(r["journal"])}</td><td>{esc(r["field"])}</td><td>{esc(r["checked"])}</td><td>{st}</td></tr>')


TABLE_HEAD = '<div class="scroll"><table class="plain list"><thead><tr><th>Paper</th><th>Journal</th><th>Field</th><th>Checked</th><th>Public finding</th></tr></thead><tbody>'


def build_checked(rows: list[dict], details: dict[str, list[dict]] | None = None) -> list[str]:
    base = EXTRA / "checked"
    if base.exists():
        for p in sorted(base.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
    (base / "data").mkdir(parents=True)
    (base / "data" / "flagged_details.json").write_text(
        json.dumps(details or {}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    by_year: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_year[r["year"]].append(r)
    paths, year_links = [], []
    for y in sorted(by_year, reverse=True):
        rs, label = by_year[y], str(y) if y else "year-unknown"
        (base / "data" / f"{label}.json").write_text(json.dumps(rs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        pages = [rs[i:i + PER_PAGE] for i in range(0, len(rs), PER_PAGE)]
        year_links.append(f'<li><a href="{label}/1.html">{label if y else "Year unknown"}</a>: {len(rs):,} papers</li>')
        for n, chunk in enumerate(pages, 1):
            path = f"checked/{label}/{n}.html"
            pager = " ".join(f'<a href="{k}.html"{" aria-current=\"page\"" if k == n else ""}>{k}</a>' for k in range(1, len(pages) + 1))
            body = (f'<h1>Papers checked: {label if y else "year unknown"}, page {n} of {len(pages)}</h1>\n'
                    f'<p>{len(rs):,} papers published in {label if y else "an unknown year"} that the screen has taken, in order of journal and title. '
                    f'<a href="../index.html">Search and filter all years</a>. <a href="../../read.html#no-public-finding">What "No public finding" means</a>.</p>\n'
                    f'<p class="pager">Pages: {pager}</p>\n{TABLE_HEAD}{"".join(row_html(r) for r in chunk)}</tbody></table></div>\n<p class="pager">Pages: {pager}</p>')
            desc = f"Research papers published in {label} with an Indian affiliation that the Research Integrity Screen has checked, page {n}."
            (base / label).mkdir(exist_ok=True)
            (base / label / f"{n}.html").write_text(page(path, f"Papers checked, {label}, page {n} | Research Integrity Screen India", desc, body), encoding="utf-8")
            paths.append(path)
    years = [str(y) if y else "year-unknown" for y in sorted(by_year, reverse=True)]
    fields = sorted({r["field"] for r in rows if r["field"]})
    flagged_rows = [r for r in rows if r["public_status"].startswith("Automated flag for review:")]
    body = f"""<h1>Papers checked</h1>
<p>Every paper the screen has taken so far: <b>{len(rows):,}</b> open-access papers with an author affiliated in India (<b>{len(flagged_rows):,}</b> with automated flags for review).
Search here before repeating a check: each row says when the paper was checked and what, if anything, was flagged. The checks that ran are listed on the <a href="../checks/">checks page</a>.</p>
<p>An <b>Automated flag for review</b> indicates a potential numerical, statistical, or citation discrepancy worth checking — not misconduct or bad faith.
<a href="?status=flagged">Show flagged papers only</a> · <a href="../data/flagged_papers.csv">Download flagged papers (CSV)</a> · <a href="../read.html#flag">How to read flags</a>.</p>
<form class="filters" id="f" onsubmit="return false">
  <label>Search title, journal, PMCID, DOI or flag<input id="q" type="search" autocomplete="off"></label>
  <label>Status<select id="st"><option value="">All statuses</option><option value="flagged">Flagged for review ({len(flagged_rows):,})</option><option value="clean">No public finding</option><option value="not_screened">Not screened</option></select></label>
  <label>Year<select id="y"><option value="">All years</option>{''.join(f'<option>{y}</option>' for y in years)}</select></label>
  <label>Field<select id="fd"><option value="">All fields</option>{''.join(f'<option>{esc(f)}</option>' for f in fields)}</select></label>
</form>
<p id="count" aria-live="polite">Loading…</p>
{TABLE_HEAD}</tbody></table></div>
<button id="more" type="button" hidden>Show 200 more</button>
<h2>Browse by year</h2>
<ul class="cols">{''.join(year_links)}</ul>
<p>Download the list as CSV, one file a year (one row per paper, the same columns): {' · '.join(f'<a href="../data/checked_papers_{y}.csv">{y}</a>' for y in years)}.</p>
<noscript><p>The search needs JavaScript. The year pages above list every paper without it.</p></noscript>"""
    busiest = max(by_year, key=lambda y: len(by_year[y]))
    script = '<script>window.YEARS=' + json.dumps(years) + ';window.BUSIEST="' + (str(busiest) if busiest else "year-unknown") + '";</script>\n<script src="checked.js"></script>\n'
    jsonld = {"@context": "https://schema.org", "@type": "Dataset", "name": "Papers checked by the Research Integrity Screen India",
              "description": "List of open-access research papers with an Indian affiliation that the Research Integrity Screen has checked, with the date checked. No results per paper.",
              "url": URL + "checked/", "isAccessibleForFree": True, "creator": {"@type": "Organization", "name": "Research Integrity Screen India", "url": URL},
              "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": f"{URL}data/checked_papers_{y}.csv"} for y in years],
              "temporalCoverage": "2015/2025", "spatialCoverage": "India", "dateModified": TODAY}
    (base / "index.html").write_text(page("checked/", "Papers checked | Research Integrity Screen India",
                                          f"Search {len(rows):,} open-access papers with an Indian affiliation that have been through automated integrity checks, before repeating the work.", body, jsonld, script), encoding="utf-8")
    (base / "checked.js").write_text(CHECKED_JS, encoding="utf-8")
    out = EXTRA / "data"
    if out.exists():
        for f in out.glob("checked_papers*.csv"):
            f.unlink()
    out.mkdir(exist_ok=True)
    for y in years:  # one file a year keeps each well under GitHub's file-size limits
        with (out / f"checked_papers_{y}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(by_year[int(y) if y[0].isdigit() else 0])
    if rows:
        with (out / "flagged_papers.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(flagged_rows)
    return ["checked/"] + paths


CHECKED_JS = r"""(() => {
  const $ = s => document.querySelector(s), cache = {}, rows = $("tbody"), esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"})[c]);
  const LOOK = { holds: "the numbers or words do conflict", explained: "the paper gives a reason", misread: "the software misread the text", unclear: "could not tell" };
  let hits = [], shown = 0, detailsCache = null;
  const link = p => p.startsWith("PMC") ? `https://pmc.ncbi.nlm.nih.gov/articles/${p}/` : /^arxiv/i.test(p) ? `https://arxiv.org/abs/${p.slice(6)}` : "";
  const statusCell = r => r.public_status.startsWith("Automated flag for review:")
    ? `${esc(r.public_status)} <button type="button" class="flag-btn" data-pid="${esc(r.paper_id)}" aria-expanded="false">Inspect details</button>`
    : esc(r.public_status);
  const tr = r => `<tr data-pid="${esc(r.paper_id)}"><td><a href="${link(r.paper_id)}">${r.title ? esc(r.title) : `<span class="dim">Title not shown here; open ${esc(r.paper_id)}</span>`}</a><div class="dim small">${esc(r.paper_id)}${r.doi ? ` · <a href="https://doi.org/${esc(r.doi)}">doi:${esc(r.doi)}</a>` : ""}</div></td><td>${esc(r.journal)}</td><td>${esc(r.field)}</td><td>${esc(r.checked)}</td><td>${statusCell(r)}</td></tr>`;
  const load = y => cache[y] ??= fetch(`data/${y}.json`).then(r => r.json());
  const loadDetails = () => detailsCache ??= fetch("data/flagged_details.json").then(r => r.json());
  const matchStatus = (r, st) => !st || (st === "flagged" ? r.public_status.startsWith("Automated flag for review:") : st === "clean" ? r.public_status === "No public finding" : r.public_status.startsWith("Not screened:"));
  function renderDetails(pid, items) {
    if (!items || !items.length) return `<div class="finding-card"><p class="dim">No detailed finding records stored for ${esc(pid)}.</p></div>`;
    return items.map(f => {
      const tier = f.tier === "T1" ? "Moderate / strong signal (T1)" : "Supporting signal (T2)";
      const look = f.second_look ? `<div class="look-box"><b>AI second look: ${esc(LOOK[f.second_look.verdict] || f.second_look.verdict)}.</b> ${esc(f.second_look.reason || "")}${f.second_look.quote ? ` <q>${esc(f.second_look.quote)}</q>` : ""}</div>` : "";
      const ev = Object.entries(f.evidence || {}).map(([k, v]) => `<span><b>${esc(k.replace(/_/g, " "))}:</b> ${esc(Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v)}</span>`).join("");
      const q = f.quote ? `<blockquote class="finding-quote">${esc(f.quote)}</blockquote>` : "";
      return `<div class="finding-card"><div class="finding-meta"><span class="tier-pill">${esc(tier)}</span> <b>${esc(f.location || "Paper")}</b> · <span class="dim">${esc((f.detector || "").replace(/_/g, " "))} ${esc(f.version || "")}</span></div>${f.claim ? `<p class="finding-claim">${esc(f.claim)}</p>` : ""}${look}${ev ? `<div class="finding-ev">${ev}</div>` : ""}${q}</div>`;
    }).join("");
  }
  async function toggleDetail(btn) {
    const pid = btn.dataset.pid, row = btn.closest("tr"), next = row.nextElementSibling;
    if (next && next.classList.contains("detail-row") && next.dataset.pid === pid) {
      next.remove(); btn.setAttribute("aria-expanded", "false"); btn.textContent = "Inspect details"; return;
    }
    btn.disabled = true; btn.textContent = "Loading…";
    try {
      const all = await loadDetails();
      const dr = document.createElement("tr");
      dr.className = "detail-row"; dr.dataset.pid = pid;
      dr.innerHTML = `<td colspan="5">${renderDetails(pid, all[pid])}</td>`;
      row.after(dr);
      btn.setAttribute("aria-expanded", "true"); btn.textContent = "Hide details";
    } finally { btn.disabled = false; }
  }
  rows.addEventListener("click", e => { const b = e.target.closest(".flag-btn"); if (b) toggleDetail(b); });
  async function run() {
    const y = $("#y").value, fd = $("#fd").value, st = $("#st").value, q = $("#q").value.trim().toLowerCase();
    $("#count").textContent = "Loading…";
    const sets = await Promise.all((y ? [y] : window.YEARS).map(load));
    hits = sets.flat().filter(r => (!fd || r.field === fd) && matchStatus(r, st) && (!q || `${r.title} ${r.journal} ${r.paper_id} ${r.doi} ${r.public_status}`.toLowerCase().includes(q)));
    shown = 0; rows.innerHTML = ""; more();
    $("#count").textContent = `${hits.length.toLocaleString()} papers`;
    const want = new URLSearchParams(location.search).get("paper");
    if (want) { const b = rows.querySelector(`.flag-btn[data-pid="${CSS.escape(want)}"]`); if (b) toggleDetail(b); }
  }
  function more() { rows.insertAdjacentHTML("beforeend", hits.slice(shown, shown + 200).map(tr).join("")); shown += 200; $("#more").hidden = shown >= hits.length; }
  let t; $("#q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(run, 250); });
  $("#y").addEventListener("change", run); $("#fd").addEventListener("change", run); $("#st").addEventListener("change", run); $("#more").addEventListener("click", more);
  const p = new URLSearchParams(location.search);
  if (p.get("paper")) { $("#q").value = p.get("paper"); } else if (p.get("q")) { $("#q").value = p.get("q"); }
  if (p.get("status")) $("#st").value = p.get("status");
  $("#y").value = p.get("year") || (p.get("q") || p.get("status") || p.get("paper") ? "" : window.BUSIEST); run();
})();
"""


# ---------------------------------------------------------------- checks, about, how to read

def build_checks() -> list[str]:
    base = DOCS / "checks"
    base.mkdir(exist_ok=True)
    cards, items = sorted((MAIN / "detectors").glob("*/CARD.md")), []
    for card in cards:
        name = card.parent.name
        md = card.read_text(encoding="utf-8")
        version = (re.match(r"#\s+\S+\s+(\S+)", md) or [None, ""])[1]
        title = CHECK_NAMES.get(name, name.replace("_", " ").capitalize())
        first = next((ln.strip() for ln in md.split("## What it does", 1)[-1].splitlines() if ln.strip()), "")
        body = (f'<p class="crumb"><a href="./">Checks</a></p>\n<h1>{esc(title)}</h1>\n<p class="dim">Check <code>{esc(name)}</code>, version {esc(version)}. '
                f'<a href="{REPO}/tree/main/detectors/{esc(name)}">Code and card on GitHub</a>.</p>\n{markdown(md)}')
        (base / f"{name}.html").write_text(page(f"checks/{name}.html", f"{title} | Checks | Research Integrity Screen India", f"{title}: {first}"[:300], body), encoding="utf-8")
        items.append(f'<li><a href="{name}.html">{esc(title)}</a> <span class="dim">({esc(name)} {esc(version)})</span>: {_inline(first)}</li>')
    body = ("<h1>The checks</h1>\n<p>Each check is a fixed rule, published with its code, its version and how it did on planted errors and on correct papers. "
            "A check flags a place where printed items do not agree; it does not judge why. "
            '<a href="../method.html">Methodology</a> explains how papers are chosen and in which order the checks run.</p>\n<ul class="checks">' + "".join(items) + "</ul>")
    (base / "index.html").write_text(page("checks/", "Checks | Research Integrity Screen India", "Every automated check the Research Integrity Screen India runs on research papers, with code, version and measured performance.", body), encoding="utf-8")
    return ["checks/"] + [f"checks/{c.parent.name}.html" for c in cards]


def build_text_pages(summary: dict, rows: list[dict]) -> list[str]:
    s = {k: f"{int(summary.get(k) or 0):,}" for k in ("frame", "person_reviewed")}
    n_checked, s["screened"] = len(rows), f"{sum(r['public_status'] == 'No public finding' for r in rows):,}"
    about = f"""<h1>About the Research Integrity Screen India</h1>
<p>The Research Integrity Screen India runs open, automated checks on open-access research papers that have at least one author affiliated in India.
It reads the full text of each paper and checks numbers, statistics, references and wording against fixed, published rules.</p>
<h2>Why</h2>
<ul>
<li><b>Checks anyone can repeat.</b> Every rule, its code and its measured error rates are public, so any result can be traced and tested.</li>
<li><b>No need to redo work.</b> The <a href="checked/">list of papers checked</a> shows what has been through which checks and when.</li>
<li><b>Errors get fixed sooner.</b> Most inconsistencies in papers are honest slips; finding them early helps authors and journals correct the record.</li>
</ul>
<h2>What it covers</h2>
<p>{s['frame']} open-access papers on PubMed Central published 2015 to 2025, plus papers on arXiv, all with an affiliation in India.
They are taken highest <a href="method.html#ladder">priority</a> first, so the papers checked so far are not a random sample. So far: <b>{n_checked:,}</b> papers taken, <b>{s['screened']}</b> analysed.</p>
<h2>What it does not do</h2>
<ul>
<li>It makes no judgement about people, intent or institutions, and never ranks authors or institutions.</li>
<li>A flag means printed items do not agree by a stated rule. Typesetting, rounding, subgroups and ordinary explanations are common; the <a href="read.html">guide</a> lists them.</li>
<li>Flags are not shown paper by paper until a person has reviewed them ({s['person_reviewed']} reviewed so far). Counts of flags are on the <a href="./">results page</a>.</li>
<li>It does not host papers, figures or data. Every paper links to its open copy on PubMed Central or arXiv.</li>
</ul>
<h2>Sources</h2>
<ul>
<li>Full text: the PubMed Central open-access subset (NCBI) and arXiv, read under their terms.</li>
<li>Retractions and corrections: the Retraction Watch database, via Crossref.</li>
<li>Citation counts for ordering: NIH iCite; identifiers: OpenAlex.</li>
</ul>
<h2>Code and data</h2>
<p>All code, the check cards, the pre-registration drafts and the list of papers checked are on <a href="{REPO}">GitHub</a>.
The list of papers checked can be downloaded as CSV from the <a href="checked/">papers checked</a> page.</p>
<p id="contact">Questions and corrections: <a href="read.html#corrections">see how to send one</a>.</p>"""
    read = f"""<h1>How to read this site</h1>
<h2 id="flag">What a flag is</h2>
<p>A flag is a place in a paper where two printed items do not agree by a stated rule: a percentage that its own count and total cannot give,
a p-value that its test statistic and degrees of freedom do not give, a reference to a paper that was later retracted, a number in the abstract that differs from the same number in the results.
A flag is a pointer to a page and a line, with the exact quote. It is not a conclusion about the paper or its authors.</p>
<h2 id="ordinary">Ordinary reasons a flag can be wrong or harmless</h2>
<ul>
<li>Rounding, or a value given in another unit or scale.</li>
<li>A subgroup, a different time point, or missing data that change the total.</li>
<li>One-tailed tests, corrected p-values, or weighted percentages.</li>
<li>A reference cited before the cited paper was retracted, or cited because it was retracted.</li>
<li>The software misreading a table or a symbol.</li>
</ul>
<p>Every flag gets an automated second look for these reasons. When a paper is flagged in the <a href="checked/?status=flagged">list of papers checked</a>,
the entry states objectively what the software flagged for review; it does not allege misconduct or bad faith. Significant cases may be reviewed more thoroughly before any note is sent to the journal or authors.</p>
<h2 id="no-public-finding">What "No public finding" and "Automated flag for review" mean</h2>
<p>In the <a href="checked/">list of papers checked</a>, <b>No public finding</b> means the automated checks found no discrepancy above threshold.
<b>Automated flag for review</b> lists the specific numerical, statistical, or citation check(s) triggered and their location in the paper, so anyone can inspect them directly.</p>
<h2 id="not-screened">"Not screened"</h2>
<p>Some papers are taken but not analysed: the field is not covered by the checks yet, the full text is not open, could not be fetched, or is not in English. The row says which.</p>
<h2 id="corrections">Corrections and questions</h2>
<p>If something on this site is wrong, or you are an author with a question about a paper, open an issue on <a href="{REPO}/issues">GitHub</a>.
Corrections come first: an open correction stops every update of this site until it is dealt with.</p>"""
    org = {"@context": "https://schema.org", "@type": "Organization", "name": "Research Integrity Screen India", "url": URL, "sameAs": [REPO]}
    (DOCS / "about.html").write_text(page("about.html", "About | Research Integrity Screen India", "Open, automated checks of numbers, statistics, references and wording in open-access research papers with an Indian affiliation: what it is, why, and what it does not do.", about, org), encoding="utf-8")
    (DOCS / "read.html").write_text(page("read.html", "How to read this site | Research Integrity Screen India", "What a flag is, ordinary reasons a flag can be harmless, and what No public finding means on the Research Integrity Screen India.", read), encoding="utf-8")
    return ["about.html", "read.html"]


def retrofit(name: str, path: str, description: str, jsonld: dict | None = None) -> None:
    """Give the pages build_public.py writes the same navigation and search-engine tags as the rest."""
    p = DOCS / name
    t = p.read_text(encoding="utf-8")
    t = re.sub(r'<nav aria-label="Sections">.*?</nav>', nav(0, path), t, count=1, flags=re.S)
    t = re.sub(r'<meta name="description" content="[^"]*">', f'<meta name="description" content="{esc(description)}">', t, count=1)
    if 'rel="canonical"' not in t:
        title = re.search(r"<title>(.*?)</title>", t, re.S).group(1)
        t = t.replace("</head>", f"  {head_tags(path, html.unescape(title), description, jsonld)}\n</head>", 1)
    p.write_text(t, encoding="utf-8")


EXTRA_CSS = """
/* build_site.py */
#top .h1 { margin: 0; font: 600 20px/1.2 var(--serif); }
#top .h1 a { color: inherit; text-decoration: none; }
#top .h1 span { font-weight: 400; }
#top nav a { color: var(--mast-ink); padding: 6px 8px; border-radius: 6px; text-decoration: none; }
#top nav a[aria-current] { background: #3B4850; }
.prose { max-width: 980px; }
.prose h1 { margin: 8px 0 12px; font: 600 32px/1.2 var(--serif); }
.prose h3 { margin: 22px 0 6px; font: 600 19px/1.3 var(--serif); }
.prose li { margin: 4px 0; }
.prose pre { overflow-x: auto; padding: 10px 12px; background: var(--card); border: 1px solid var(--line2); border-radius: 6px; }
.prose code { font-size: 14px; }
.list td { vertical-align: top; }
.list td:last-child, .list th:last-child { text-align: left; }
.list td:nth-child(4) { white-space: nowrap; }
.small { font-size: 13px; }
.pager a { display: inline-block; min-width: 30px; padding: 2px 6px; text-align: center; }
.pager a[aria-current] { font-weight: 700; color: var(--ink); text-decoration: none; }
.crumb { margin: 0; font-size: 14px; }
.cols { columns: 4 160px; }
.filters input { display: block; width: 100%; height: 38px; margin-top: 2px; padding: 0 8px; border: 1px solid var(--line2); border-radius: 6px; background: #FAF8F3; font-size: 16px; }
.foot { padding-top: 0; color: var(--ink2); font-size: 14px; }
.flag-btn { display: inline-block; margin-left: 6px; padding: 2px 8px; font-size: 12px; font-weight: 600; color: #1A6B6D; background: #EDF4F3; border: 1px solid #BCD5D3; border-radius: 999px; cursor: pointer; }
.flag-btn:hover { background: #1A6B6D; color: #fff; }
.detail-row td { background: #F7F4EC; padding: 12px 14px !important; border-bottom: 2px solid var(--line2); }
.finding-card { background: #fff; border: 1px solid var(--line2); border-left: 3px solid #A46F1E; border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; }
.finding-card:last-child { margin-bottom: 0; }
.finding-meta { font-size: 13px; margin-bottom: 4px; }
.tier-pill { display: inline-block; padding: 1px 7px; font-size: 11px; font-weight: 600; border-radius: 999px; background: #F6EFE2; color: #8A5600; border: 1px solid #D8C3A0; margin-right: 4px; }
.finding-claim { margin: 4px 0; font-size: 14px; }
.look-box { margin: 6px 0; padding: 6px 9px; background: #FAF8F3; border: 1px solid var(--line); border-radius: 6px; font-size: 13px; }
.finding-ev { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12.5px; color: var(--ink2); margin: 4px 0; }
.finding-quote { margin: 6px 0 0; padding: 6px 10px; border-left: 3px solid var(--line2); background: #FAF8F3; font-size: 13px; color: var(--ink2); }
@media (max-width: 700px) { .list thead { display: none; } .list tr { display: block; padding: 10px 12px; border-bottom: 1px solid var(--line); } .list td { display: block; padding: 1px 0 !important; border: 0 !important; } .list td:nth-child(n+2) { font-size: 14px; color: var(--ink2); } }
"""


def build() -> dict:
    summary = json.loads((DOCS / "summary.json").read_text(encoding="utf-8"))
    rows = checked_rows()
    details = flagged_details()
    paths = ["", "method.html"] + build_text_pages(summary, rows) + build_checks() + build_checked(rows, details)
    dataset = {"@context": "https://schema.org", "@type": "Dataset", "name": "Research Integrity Screen India: results",
               "description": "Counts of automated integrity checks on open-access research papers with an Indian affiliation, the method, and the list of papers checked.",
               "url": URL, "isAccessibleForFree": True, "spatialCoverage": "India", "dateModified": TODAY,
               "creator": {"@type": "Organization", "name": "Research Integrity Screen India", "url": URL}}
    retrofit("index.html", "", "Open, automated checks for numbers, references and text that do not add up in open-access research papers with an Indian affiliation: results, method and the list of papers checked.", dataset)
    retrofit("method.html", "method.html", "How the Research Integrity Screen India chooses papers, which checks run in which order, how flags are scored, and what is published.")
    css = DOCS / "site.css"
    t = css.read_text(encoding="utf-8")
    css.write_text(t.split("\n/* build_site.py */")[0].rstrip() + "\n" + EXTRA_CSS, encoding="utf-8")
    (DOCS / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                      + "".join(f"  <url><loc>{URL}{p}</loc><lastmod>{TODAY}</lastmod></url>\n" for p in paths) + "</urlset>\n", encoding="utf-8")
    f = MAIN / "config" / "site_verification.txt"  # Google Search Console ownership files, one name a line (public by design)
    for token in (f.read_text(encoding="utf-8").split() if f.is_file() else []):
        if re.fullmatch(r"google[0-9a-f]{8,32}\.html", token):
            (DOCS / token).write_text(f"google-site-verification: {token}", encoding="utf-8")
    (DOCS / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {URL}sitemap.xml\n", encoding="utf-8")
    return {"pages": len(paths), "checked": len(rows), "titles_left_out": sum(1 for r in rows if not r["title"])}


if __name__ == "__main__":
    r = build()
    print(f"Site pages: {r['pages']:,}; papers checked listed: {r['checked']:,} ({r['titles_left_out']} without title)")

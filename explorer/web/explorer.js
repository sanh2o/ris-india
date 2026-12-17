(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const num = (n) => Number(n || 0).toLocaleString();
  const PUB = window.RIS_PUBLIC; // set only on the public site, where static-api.js answers the API calls
  const fetch = PUB ? PUB.fetch : window.fetch.bind(window);
  const METHOD = PUB ? PUB.method : "method";

  // ------------------------------------------------------------ columns
  // f: facet (tick list) | text (contains) | year / date (range)
  const DEGREES = ["Very high", "High", "Moderate", "Low"];
  const tone = (d) => `d-${String(d).split(" ")[0]}`;
  const whose = (r) => (r.source === "Our check" ? "ours" : "theirs");
  const COLS = [
    { k: "source", t: "Found by", w: 138, f: "facet", html: (r) => `<div class="who ${whose(r)}">${esc(r.source)}</div>${r.also_ours ? `<div class="s">We flagged it too</div>` : ""}` },
    { k: "degree", t: "Severity", w: 108, f: "facet", tone: 1, html: (r) => esc(r.degree) },
    { k: "issue", t: "Issue", w: 300, f: "facet", html: (r) => r.claim ? `<div class="t one">${esc(r.issue_text)}</div><div class="s two" title="${esc(r.claim)}">${esc(r.claim)}</div>` : `<div>${esc(r.issue_text)}</div>` },
    { k: "where", t: "Where in the paper", w: 190, f: "facet", html: (r) => r.where
      ? `<div class="w">${esc(r.where)}</div><div class="s">${esc(r.where_section || r.places[0])}</div>` : `<div class="none">Not specified</div>` },
    { k: "title", t: "Paper", w: 400, f: "text", html: (r) => `<div class="t">${esc(r.title)}</div>` },
    { k: "journal", t: "Journal", w: 180, f: "text", html: (r) => `<div>${esc(r.journal)}</div>` },
    { k: "impact", t: "Journal impact", w: 130, num: 1, html: (r) => r.impact == null ? `<div class="none">None</div>` : r.impact.toFixed(1) },
    { k: "field", t: "Field", w: 150, f: "facet", html: (r) => `<div>${esc(r.field)}</div>` },
    { k: "institution", t: "Institution in India", w: 230, f: "text", html: (r) => `<div title="${esc(r.institution)}">${esc(r.institution)}</div>` },
    { k: "tier", t: "Tier", w: 116, f: "facet", html: (r) => esc(r.tier) },
    { k: "year", t: "Published", w: 108, f: "year", num: 1, html: (r) => esc(r.year) },
    { k: "status", t: "Status", w: 140, f: "facet", html: (r) => `<div>${esc(r.status)}</div>` },
    { k: "date", t: "Notice date", w: 122, f: "date", num: 1, html: (r) => esc(r.date) },
    { k: "text", t: "Paper text", w: 122, f: "facet", html: (r) => `<div${r.text === "Full text" ? "" : ' class="none"'}>${esc(r.text)}</div>` },
    { k: "checked", t: "Checked in", w: 140, f: "facet", html: (r) => `<div${r.checked === "Passes 1 and 2" ? "" : ' class="none"'}>${esc(r.checked)}</div>` },
    { k: "flagged_in", t: "Flagged in", w: 120, f: "facet", html: (r) => `<div${r.flagged_in_text === "No flag" || r.flagged_in_text === "Not our check" ? ' class="none"' : ""}>${esc(r.flagged_in_text)}</div>` },
  ].filter((c) => !PUB?.hide.includes(c.k)).map((c) => ({ ...c, t: PUB?.titles[c.k] || c.t }));
  const ANYWHERE = ["Abstract", "Introduction", "Methods", "Results", "Discussion", "Conclusion", "References", "Supplement", "Other"];
  const VIEWS = [["ours", "Flagged by us", "ours"], ["analysed", "Analysed by us", "ours"], ["clean", "Nothing flagged by us", "ours"], ["notices", "Show issues found by others", "theirs"]].filter(([k]) => !PUB || PUB.views[k]);
  const KEYS = ["view", "q", "degree", "issue", "where", "title", "journal", "field", "institution", "tier", "year_min", "year_max", "status", "date_min", "date_max", "text", "source", "checked", "flagged_in"];
  const dflt = () => ({ sort: S.f.view === "notices" ? "where" : "degree", order: "desc" });

  const S = { f: {}, sort: "", order: "", open: "", loc: 0 };
  let hidden = new Set();
  try { hidden = new Set(JSON.parse(localStorage.getItem("ris.hidden") || "[]")); } catch { /* storage off */ }
  const seen = new Set();
  const cols = () => COLS.filter((c) => !hidden.has(c.k));

  // ------------------------------------------------------------ address bar
  function readUrl() {
    const sp = new URLSearchParams(location.search);
    S.f = {};
    for (const k of KEYS) if (sp.get(k)) S.f[k] = sp.get(k);
    S.sort = sp.get("sort") || dflt().sort;
    S.order = sp.get("order") || dflt().order;
    S.open = sp.get("open") || "";
    S.loc = Number(sp.get("loc")) || 0;
  }
  function query(extra) {
    const sp = new URLSearchParams(S.f);
    sp.set("sort", S.sort);
    sp.set("order", S.order);
    for (const [k, v] of Object.entries(extra || {})) sp.set(k, v);
    return sp.toString();
  }
  function writeUrl(push) {
    const sp = new URLSearchParams(S.f);
    if (S.sort !== dflt().sort || S.order !== dflt().order) { sp.set("sort", S.sort); sp.set("order", S.order); }
    if (S.open) { sp.set("open", S.open); if (S.loc) sp.set("loc", S.loc); }
    const url = location.pathname + (sp.size ? `?${sp}` : "");
    history[push ? "pushState" : "replaceState"]({ inApp: push || history.state?.inApp || false }, "", url);
  }

  // ------------------------------------------------------------ data: pages of 200, drawn only where visible
  const PAGE = 200, ROW = 62;
  let gen = 0, total = 0, all = 0, views = {}, facets = {}, pages = new Map();

  async function load(page) {
    if (pages.has(page)) return pages.get(page);
    const mine = gen;
    const p = fetch(`api/issues?${query({ offset: page * PAGE, limit: PAGE })}`).then(async (r) => {
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || `The server answered ${r.status}`);
      if (mine !== gen) return null;
      pages.set(page, d.items);
      ({ total, all, views, facets } = d);
      return d.items;
    });
    pages.set(page, p);
    p.catch(() => pages.delete(page));
    return p;
  }
  async function rowAt(i) {
    const items = await load(Math.floor(i / PAGE));
    return items?.[i % PAGE];
  }
  async function refresh() {
    gen++;
    const mine = gen;
    pages = new Map();
    $("grid").scrollTop = 0;
    $("csv").href = PUB ? PUB.csv : `api/issues?${query({ format: "csv", limit: 20000 })}`;
    drawHead();
    try {
      await load(0);
      if (mine !== gen) return;
      $("empty").hidden = total > 0;
      $("empty").textContent = all ? "No papers match these filters. Remove one above to widen the search."
        : "The issue index has not been built yet. Run main/src/pipeline/build_issue_index.py.";
    } catch (e) {
      if (mine !== gen) return;
      total = 0;
      $("empty").hidden = false;
      $("empty").textContent = `The table could not load: ${e.message}. Reload to try again.`;
    }
    drawBar();
    drawRows(true);
  }

  // ------------------------------------------------------------ table
  function drawHead() {
    const cs = cols();
    $("cg").innerHTML = cs.map((c) => `<col style="width:${c.w}px">`).join("");
    $("grid").querySelector("table").style.minWidth = `${cs.reduce((a, c) => a + c.w, 0)}px`;
    $("heads").innerHTML = cs.map((c) => {
      const on = S.sort === c.k;
      return `<th scope="col"${on ? ` aria-sort="${S.order === "asc" ? "ascending" : "descending"}"` : ""}><button type="button" data-sort="${c.k}">${c.t}<span aria-hidden="true">${on ? (S.order === "asc" ? "▲" : "▼") : ""}</span></button></th>`;
    }).join("");
    if (document.activeElement?.closest?.("#filters") && $("filters").children.length === cs.length) return; // keep typing
    $("filters").innerHTML = cs.map((c) => {
      const v = c.f === "text" || c.f === "facet" ? S.f[c.k] : S.f[`${c.k}_min`] || S.f[`${c.k}_max`];
      if (!c.f) return "<th></th>";
      if (c.f === "text") return `<th><input id="f-${c.k}" data-k="${c.k}" class="${v ? "set" : ""}" value="${esc(v)}" placeholder="Contains…" aria-label="Filter ${c.t}" autocomplete="off"></th>`;
      const label = !v ? "All" : c.f === "facet" ? v.split("|").join(", ") : `${S.f[`${c.k}_min`] || "…"} – ${S.f[`${c.k}_max`] || "…"}`;
      return `<th><button type="button" id="f-${c.k}" data-pop="${c.k}" class="${v ? "set" : ""}" aria-label="Filter ${c.t}: ${esc(label)}">${esc(label)}</button></th>`;
    }).join("");
  }

  let drawn = "";
  async function drawRows(force) {
    const g = $("grid"), n = cols().length;
    const a = Math.max(0, Math.floor(g.scrollTop / ROW) - 8);
    const b = Math.min(total, Math.ceil((g.scrollTop + g.clientHeight) / ROW) + 8);
    const key = `${gen}:${a}:${b}:${n}`;
    if (!force && key === drawn) return;
    drawn = key;
    const paint = () => {
      const focus = document.activeElement?.dataset?.i;
      let h = a ? `<tr style="height:${a * ROW}px"><td colspan="${n}"></td></tr>` : "";
      for (let i = a; i < b; i++) {
        const items = pages.get(Math.floor(i / PAGE));
        const r = Array.isArray(items) ? items[i % PAGE] : null;
        h += r ? `<tr class="r ${whose(r)}${seen.has(r.key) ? " seen" : ""}" tabindex="0" data-i="${i}" aria-rowindex="${i + 3}">${cols().map((c) => `<td class="${c.num ? "n" : c.tone ? tone(r.degree) : ""}">${c.html(r)}</td>`).join("")}</tr>`
          : `<tr class="r"><td colspan="${n}" class="none">Loading…</td></tr>`;
      }
      if (b < total) h += `<tr style="height:${(total - b) * ROW}px"><td colspan="${n}"></td></tr>`;
      $("rows").innerHTML = h;
      if (focus) $("rows").querySelector(`[data-i="${focus}"]`)?.focus({ preventScroll: true });
    };
    paint();
    const want = [];
    for (let p = Math.floor(a / PAGE); p <= Math.floor(Math.max(b - 1, 0) / PAGE) && total; p++) if (!Array.isArray(pages.get(p))) want.push(load(p));
    if (want.length) { await Promise.allSettled(want); if (drawn === key) paint(); }
  }

  function drawBar() {
    const view = S.f.view || "ours";
    $("views").innerHTML = VIEWS.map(([k, t, c]) => `<button type="button" id="v-${k}" data-view="${k}" aria-pressed="${view === k}" class="${c}${view === k ? " on" : ""}">${t} <b>${num(views[k])}</b></button>`).join("");
    $("count").textContent = total === all ? `${num(all)} papers` : `${num(total)} of ${num(all)} papers`;
    const on = (k, v) => S.f[k] === v;
    const picked = (S.f.degree || "").split("|").filter(Boolean), n = new Map(facets.degree || []);
    $("degrees").className = picked.length ? "some" : "";
    $("degrees").innerHTML = DEGREES.map((d) => `<button type="button" id="d-${d.split(" ")[0]}" data-degree="${d}" aria-pressed="${picked.includes(d)}" class="${tone(d)}${picked.includes(d) ? " on" : ""}">${d} ${num(n.get(d))}</button>`).join("");
    const places = ANYWHERE.join("|");
    let h = `<button type="button" data-set="where" data-v="${places}" class="${on("where", places) ? "on" : ""}">Exact place known</button>
      ${PUB ? "" : `<button type="button" data-set="text" data-v="Full text" class="${on("text", "Full text") ? "on" : ""}">Full text open</button>`}`;
    for (const [k, v] of Object.entries(S.f)) {
      if ((k === "where" && v === places) || (k === "text" && v === "Full text") || k === "q" || k === "degree" || k === "view") continue;
      const c = COLS.find((x) => x.k === k.replace(/_(min|max)$/, ""));
      const how = k.endsWith("_min") ? " from" : k.endsWith("_max") ? " to" : ":";
      h += `<button type="button" class="on" data-drop="${k}" aria-label="Remove filter ${esc(c.t)} ${esc(v)}">${esc(c.t)}${how} ${esc(v.split("|").join(", "))} ×</button>`;
    }
    if (Object.keys(S.f).some((k) => k !== "view")) h += `<button type="button" class="clear" data-clear>Clear all</button>`;
    $("chips").innerHTML = h;
  }

  function setFilter(k, v) {
    if (v) S.f[k] = v; else delete S.f[k];
    writeUrl();
    return refresh();
  }

  // ------------------------------------------------------------ filter popovers
  let popFrom = null;
  function place(btn) {
    const p = $("pop"), r = btn.getBoundingClientRect();
    p.hidden = false;
    p.style.left = `${Math.max(8, Math.min(r.left, innerWidth - p.offsetWidth - 8))}px`;
    p.style.top = `${Math.max(8, Math.min(r.bottom + 4, innerHeight - p.offsetHeight - 8))}px`;
    popFrom = btn.id;
  }
  function closePop(refocus) {
    if ($("pop").hidden) return;
    $("pop").hidden = true;
    if (refocus) $(popFrom)?.focus();
  }
  function facetList(k) {
    const picked = new Set((S.f[k] || "").split("|").filter(Boolean));
    const items = new Map(facets[k] || []);
    for (const p of picked) if (!items.has(p)) items.set(p, 0);
    $("pop").innerHTML = [...items].map(([v, n], i) => `<label><input type="checkbox" id="p-${i}" data-facet="${k}" value="${esc(v)}"${picked.has(v) ? " checked" : ""}><span>${esc(v)}</span><small>${num(n)}</small></label>`).join("") || "<p>Nothing to filter on.</p>";
  }
  function openPop(btn) {
    const c = COLS.find((x) => x.k === btn.dataset.pop);
    if (c.f === "facet") facetList(c.k);
    else {
      const ph = c.f === "year" ? ["2005", "2026"] : ["2020", "2026-06"];
      $("pop").innerHTML = `<div class="range">${["min", "max"].map((e, i) => `<label for="p-${e}">${i ? "To" : "From"}<input id="p-${e}" data-range="${c.k}_${e}" value="${esc(S.f[`${c.k}_${e}`])}" placeholder="${ph[i]}" ${c.f === "year" ? 'inputmode="numeric"' : ""}></label>`).join("")}</div>`;
    }
    place(btn);
    $("pop").querySelector("input")?.focus();
  }

  // ------------------------------------------------------------ reader: the issue beside the paper's own text
  let at = -1, readGen = 0, paper = null;

  async function openRow(i) {
    const r = await rowAt(i);
    if (!r) return;
    at = i;
    const push = !S.open;
    S.open = r.key;
    S.loc = 0;
    writeUrl(push);
    showReader(r.key);
  }
  function leave() {
    if (history.state?.inApp) history.back();
    else { S.open = ""; S.loc = 0; writeUrl(); hideReader(); }
  }
  function hideReader() {
    readGen++;
    $("reader").hidden = true;
    const g = $("grid");
    if (at >= 0) {
      const y = at * ROW;
      if (y < g.scrollTop || y > g.scrollTop + g.clientHeight - 2 * ROW) g.scrollTop = Math.max(0, y - g.clientHeight / 3);
    }
    drawRows(true).then(() => $("rows").querySelector(`[data-i="${at}"]`)?.focus({ preventScroll: true }));
  }

  async function showReader(key) {
    const mine = ++readGen;
    paper = null;
    seen.add(key);
    $("reader").hidden = false;
    $("r-prev").disabled = at <= 0;
    $("r-next").disabled = at < 0 || at >= total - 1;
    $("r-title").textContent = "Loading…";
    $("r-issue").innerHTML = "";
    $("r-text").innerHTML = `<p class="blank">Opening the paper…</p>`;
    let d;
    try {
      const r = await fetch(`api/issue/${encodeURIComponent(key)}`);
      d = await r.json();
      if (!r.ok) throw new Error(d.error);
    } catch (e) {
      if (mine === readGen) { $("r-title").textContent = "This row could not be opened"; $("r-text").innerHTML = `<p class="blank">${esc(e.message)}</p>`; }
      return;
    }
    if (mine !== readGen) return;
    $("r-title").textContent = d.title;
    drawIssue(d);
    let t = { available: false, reason: "No open-access copy of this paper is available, so it can only be read at the publisher." };
    if (d.has_text) t = await fetch(`api/text/${encodeURIComponent(key)}`).then((r) => r.json()).catch(() => ({ available: false, reason: "The paper text did not load. Reload to try again." }));
    if (mine !== readGen) return;
    paper = { d, t };
    if (t.locations) d.locations = t.locations;
    if (t.available) drawText(t);
    else $("r-text").innerHTML = `<div class="blank"><p>${esc(t.reason || t.error)}</p>${d.doi_url ? `<a class="go main" href="${esc(d.doi_url)}" target="_blank" rel="noopener">Read it at the publisher ↗</a>` : ""}</div>`;
    drawIssue(d);
    const first = d.locations.findIndex((x) => x.status === "located");
    goTo(d.locations[S.loc]?.status === "located" ? S.loc : first, true);
    $(first >= 0 ? "r-text" : "r-close").focus({ preventScroll: true });
  }

  const WHY = {
    not_in_text: "Named in the notice, but no matching label in the open copy",
    supplement: "In the supplementary files, which the open copy does not include",
    no_full_text: "The paper's text is not open access",
    elsewhere: "Quoted from the paper's open copy",
    moved: "This passage could not be matched in the copy now on PubMed Central",
    unresolved: "Looking for this place in the paper…",
  };
  const LOOK = { holds: "the numbers or words do conflict", explained: "the paper gives a reason", misread: "the software misread the text", unclear: "could not tell" };
  function drawIssue(d) {
    const locs = d.locations.map((x, i) => {
      const quotes = (x.quotes || []).map((q) => `<q>${esc(q)}</q>`).join("");
      const f = x.finding;
      const bare = !quotes && !f ? "<small>See the full notice wording below.</small>" : "";
      const look = f?.second_look;
      const ev = f ? `${f.claim ? `<span class="claim">${esc(f.claim)}</span>` : ""}${look ? `<small class="look"><b>AI second look: ${esc(LOOK[look.verdict] || look.verdict)}.</b> ${esc(look.reason)}${look.quote ? ` “${esc(look.quote)}”` : ""}</small>` : ""}<small>Check: ${esc(f.detector.replace(/_/g, " "))} ${esc(f.version)}, ${f.signal_tier === "T1" ? "strong signal" : "supporting signal"}${f.page ? `. PDF page ${esc(f.page)}` : ""}</small>
        ${Object.entries(f.evidence).filter(([k]) => !["printed", "cells"].includes(k)).map(([k, v]) => `<small>${esc(k.replace(/_/g, " "))}: ${esc(Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v)}</small>`).join("")}` : "";
      const ai = x.status === "located" && x.by === "ai" ? "<small>Matched by AI from the notice's description. Check it against the quote.</small>" : "";
      const body = `<b>${esc(x.label)}</b><small>${esc(x.status === "located" ? x.section : WHY[x.status] || "")}</small>${ai}${ev}${quotes}${bare}`;
      return x.status === "located" ? `<button type="button" class="loc" data-loc="${i}">${body}</button>` : `<div class="loc">${body}</div>`;
    }).join("");
    const isNotice = d.key.startsWith("rw:");
    const none = !isNotice ? "Nothing was flagged in this paper."
      : d.notice_text ? "The notice does not name a figure, table or section, so the concern covers the paper as a whole." : "The notice's wording is not openly available. Read it at the publisher to see whether it names a place.";
    $("r-issue").innerHTML = `
      <p class="found ${whose(d)}"><b>${isNotice ? "Found by others" : d.locations.length ? "Found by our checks" : "Checked by us"}</b>${isNotice ? "The journal published a notice about this paper, and Retraction Watch recorded it. RIS-India did not find this." : d.locations.length ? "RIS-India software flagged this. No person has confirmed it, and it may be wrong." : "RIS-India software checked this paper and flagged nothing. That does not mean the paper has no errors."}</p>
      ${d.also_ours ? `<p>Our checks also flagged something in this paper. <a href="?open=${encodeURIComponent(d.also_ours)}">See our flag</a></p>` : ""}
      ${d.also_notice ? `<p>A journal has also published a notice about this paper. <a href="?open=${encodeURIComponent(d.also_notice)}">See the notice</a></p>` : ""}
      <h3>${isNotice ? "What was reported" : "What was flagged"}</h3>
      <p class="big">${esc(d.issue_text)}</p>
      <p class="dim">${esc(d.status)}${d.date ? `, ${esc(d.date)}` : ""}.</p>
      <div class="rating ${tone(d.degree)}"><b>Severity: ${esc(d.degree)}</b>${d.degree_parts.length ? ` (${d.points} of 6 points)<table>${d.degree_parts.map(([a, b, c]) => `<tr><td>${esc(a)}</td><td>${esc(b)}</td><td>${c}</td></tr>`).join("")}</table>` : ""}</div>
      <p><a href="${METHOD}#severity">How severity is worked out</a></p>
      <h3>Where in the paper</h3>
      ${locs || `<p>${none}</p>`}
      <div id="r-go"></div>
      ${d.notice_text ? `<details${locs ? "" : " open"}><summary>Full notice wording</summary><p>${esc(d.notice_text)}</p></details>` : ""}
      ${d.reasons.length ? `<details><summary>Reasons as listed by Retraction Watch</summary><p>${d.reasons.map(esc).join("<br>")}</p></details>` : ""}
      <h3>Paper</h3>
      <dl><dt>Journal</dt><dd>${esc(d.journal)}${d.year ? `, ${esc(d.year)}` : ""}</dd><dt>DOI</dt><dd>${d.doi_url ? `<a href="${esc(d.doi_url)}" target="_blank" rel="noopener">${esc(d.doi)}</a>` : esc(d.doi || "None listed")}</dd>
      <dt>Field</dt><dd>${esc(d.field)}</dd>${PUB ? "" : `<dt>Institution</dt><dd>${esc(d.institution || "Not listed")}</dd>`}</dl>
      ${d.links.filter((u) => /^https?:/.test(u)).map((u) => `<p><a href="${esc(u)}" target="_blank" rel="noopener">${esc(u.replace(/^https?:\/\/(www\.)?/, "").slice(0, 46))} ↗</a></p>`).join("")}`;
    drawLinks();
  }
  function drawLinks() {
    if (!$("r-go")) return;
    const d = paper?.d, x = d?.locations[S.loc];
    $("r-go").innerHTML = !d ? "" : [
      x?.url && (x.status === "located" || PUB) ? `<a class="go main" href="${esc(x.url)}" target="_blank" rel="noopener">Open ${esc(x.label)} on ${esc(paper.t.site)} ↗</a>`
        : paper.t.available ? `<a class="go main" href="${esc(paper.t.url)}" target="_blank" rel="noopener">Open on ${esc(paper.t.site)} ↗</a>` : "",
      d.notice_url ? `<a class="go" href="${esc(d.notice_url)}" target="_blank" rel="noopener">Read the notice ↗</a>` : "",
    ].join("");
  }

  function drawText(t) {
    $("r-text").innerHTML = t.blocks.map((b) => {
      if (b.t === "h") { const h = b.depth > 1 ? "h4" : "h3"; return `<${h} id="${b.k}">${esc(b.title)}</${h}>`; }
      if (b.t === "p") return `<p id="${b.k}">${b.html}</p>`; // escaped on the server, which adds only i, b, sub, sup and span
      const media = b.t === "table"
        ? `<div class="tbl"><table>${b.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table></div>${b.rows_cut ? `<p>${b.rows_cut} more rows on ${esc(t.site)}.</p>` : ""}`
        : b.images.length ? `<img alt="${esc(b.label)}" loading="lazy" referrerpolicy="no-referrer" data-more="${esc(b.images.slice(1).join(" "))}" src="${esc(b.images[0])}">` : "";
      const link = b.t === "figure" && b.id ? `<a href="${esc(t.url)}#${encodeURIComponent(b.id)}" target="_blank" rel="noopener">${b.images.length ? "Full size" : "See the image"} on ${esc(t.site)} ↗</a>` : "";
      return `<figure id="${b.k}"><b>${esc(b.label)}</b>${media}<figcaption>${esc(b.caption)}</figcaption>${link}</figure>`;
    }).join("");
    for (const img of $("r-text").querySelectorAll("img")) {
      img.addEventListener("error", () => {
        const more = (img.dataset.more || "").split(" ").filter(Boolean);
        if (!more.length) return img.remove();
        img.dataset.more = more.slice(1).join(" ");
        img.src = more[0];
      });
      img.addEventListener("load", () => settle && settle());
    }
  }

  // The exact words or cells that were flagged, marked inside their paragraph or table.
  const bare = (s) => String(s ?? "").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  function markWords(el, words) {
    const want = bare(words), at = [];
    let flat = "";
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) for (let i = 0; i < n.data.length; i++) for (const c of bare(n.data[i])) { flat += c; at.push([n, i]); }
    const a = want ? flat.indexOf(want) : -1;
    if (a < 0) return false;
    const spans = new Map(); // text node -> first and last character flagged
    for (const [n, i] of at.slice(a, a + want.length)) spans.set(n, [spans.get(n)?.[0] ?? i, i]);
    const ends = [...spans.keys()].pop(), last = spans.get(ends); // keep a closing "%)" with its number
    last[1] += /^[%)\]]*/.exec(ends.data.slice(last[1] + 1))[0].length;
    for (const [n, [from, to]] of spans) { const r = document.createRange(); r.setStart(n, from); r.setEnd(n, to + 1); r.surroundContents(document.createElement("mark")); }
    return true;
  }
  function markPassage(el, x) {
    const ev = x.finding?.evidence || {}, quote = x.quotes?.[0];
    if (!x.finding) return;
    if (el.tagName === "FIGURE") {
      const rows = [...el.querySelectorAll("tr")], cells = Array.isArray(ev.cells) ? ev.cells : [];
      for (const c of cells) {
        const same = (tr) => [...tr.cells].filter((td) => bare(td.textContent) === bare(c.cell));
        const tr = rows.find((r) => bare(r.cells[0]?.textContent) === bare(c.row) && same(r).length) || rows.find((r) => same(r).length);
        for (const td of tr ? same(tr) : []) if (!td.querySelector("mark")) markWords(td, td.textContent);
      }
      if (!cells.length && quote) for (const part of [quote, ...quote.split(/;\s|\s\|\s/)]) if (markWords(el, part)) break;
    } else if (!markWords(el, typeof ev.printed === "string" ? ev.printed : quote) && !markWords(el, quote)) {
      const w = String(quote || "").split(/\s+/); // the stored words can run on past this paragraph: mark the first stretch that is in it
      for (let i = 0; i + 8 <= w.length; i++) if (markWords(el, w.slice(i, i + 24).join(" ")) || markWords(el, w.slice(i, i + 8).join(" "))) break;
    }
    if (ev.abstract_quote) for (const p of $("r-text").querySelectorAll("p")) if (markWords(p, ev.abstract_quote)) break;
  }

  let settle = null;
  function goTo(i, first) {
    if (i == null || i < 0 || !paper?.t.available) { drawLinks(); return; }
    const x = paper.d.locations[i], box = $("r-text");
    S.loc = i;
    writeUrl();
    for (const b of $("r-issue").querySelectorAll("[data-loc]")) b.classList.toggle("on", Number(b.dataset.loc) === i);
    for (const el of box.querySelectorAll(".hit, .about, .hot")) el.classList.remove("hit", "about", "hot");
    box.querySelector(".tag")?.remove();
    for (const m of box.querySelectorAll("mark")) { const up = m.parentNode; m.replaceWith(...m.childNodes); up.normalize(); }
    const el = $(x.block);
    if (!el) return;
    el.classList.add("hit");
    el.insertAdjacentHTML("beforebegin", `<span class="tag">${x.by === "ai" ? "AI match for the notice's description" : x.finding ? "Flagged by our check" : "Named in the notice"}: ${esc(x.label)}${x.section ? `, in ${esc(x.section)}` : ""}${x.quotes?.[0] ? `<q>${esc(x.quotes[0])}</q>` : ""}</span>`);
    markPassage(el, x);
    const id = paper.t.blocks.find((b) => b.k === x.block)?.id;
    if (id) for (const c of box.querySelectorAll(".cite")) if (c.dataset.rid.split(" ").includes(id)) { c.classList.add("hot"); c.closest("p")?.classList.add("about"); }
    const jump = () => (el.previousElementSibling || el).scrollIntoView({ block: "start" });
    jump();
    if (first || settle) { // images above the target shift it as they load; hold the place until the reader moves
      settle = jump;
      const free = () => { settle = null; };
      for (const ev of ["wheel", "touchmove", "keydown", "pointerdown"]) box.addEventListener(ev, free, { once: true, passive: true });
      setTimeout(free, 6000);
    }
    drawLinks();
  }

  // ------------------------------------------------------------ events
  let timer;
  const typed = (k, v) => { clearTimeout(timer); timer = setTimeout(() => setFilter(k, v.trim()), 220); };
  $("q").addEventListener("input", (e) => typed("q", e.target.value));
  $("filters").addEventListener("input", (e) => { if (e.target.dataset.k) { e.target.classList.toggle("set", !!e.target.value); typed(e.target.dataset.k, e.target.value); } });
  $("filters").addEventListener("click", (e) => { const b = e.target.closest("[data-pop]"); if (b) popFrom === b.id && !$("pop").hidden ? closePop() : openPop(b); });
  $("heads").addEventListener("click", (e) => {
    const k = e.target.closest("[data-sort]")?.dataset.sort;
    if (!k) return;
    if (S.sort === k) S.order = S.order === "asc" ? "desc" : "asc";
    else { S.sort = k; S.order = ["degree", "where", "year", "date", "impact"].includes(k) ? "desc" : "asc"; }
    writeUrl();
    refresh().then(() => $("heads").querySelector(`[data-sort="${k}"]`)?.focus());
  });
  $("pop").addEventListener("change", async (e) => {
    const el = e.target;
    if (el.dataset.facet) {
      const k = el.dataset.facet, id = el.value;
      await setFilter(k, [...$("pop").querySelectorAll("input:checked")].map((x) => x.value).join("|"));
      if ($("pop").hidden) return;
      facetList(k);
      [...$("pop").querySelectorAll("input")].find((x) => x.value === id)?.focus();
    } else if (el.dataset.range) setFilter(el.dataset.range, el.value.trim());
    else if (el.dataset.col) {
      el.checked ? hidden.delete(el.dataset.col) : hidden.add(el.dataset.col);
      try { localStorage.setItem("ris.hidden", JSON.stringify([...hidden])); } catch { /* storage off */ }
      drawHead();
      drawRows(true);
    }
  });
  $("cols-btn").addEventListener("click", (e) => {
    if (popFrom === "cols-btn" && !$("pop").hidden) return closePop();
    $("pop").innerHTML = COLS.map((c) => `<label><input type="checkbox" id="c-${c.k}" data-col="${c.k}"${hidden.has(c.k) ? "" : " checked"}${c.k === "title" ? " disabled" : ""}><span>${c.t}</span></label>`).join("");
    place(e.currentTarget);
  });
  $("scale-btn").addEventListener("click", (e) => {
    if (popFrom === "scale-btn" && !$("pop").hidden) return closePop();
    const theirs = S.f.view === "notices";
    $("pop").innerHTML = `<div class="scale"><p><b>Severity is how much is reported about a paper</b>, from 0 to 6 points. It is not a judgement of any person, or of intent.</p>
      <p>${theirs ? "Outcome: retraction 2, expression of concern 1, correction 0." : "Review: 0 until a person confirms the flag, 1 after that, 2 after an outside expert agrees."}<br>Kind: a problem in the paper's content 2, in references or process 1.<br>Extent: 4 or more places or issue types 2, two or three 1.</p>
      <table>${[["Very high", "6"], ["High", "5"], ["Moderate", "3 or 4"], ["Low", "0 to 2"]].map(([n, p]) => `<tr><td class="${tone(n)}">${n}</td><td>${p} points</td></tr>`).join("")}</table>
      ${theirs ? "" : "<p>No flag of ours can pass Moderate until a person has confirmed it.</p>"}<a href="${METHOD}#severity">Full explanation with examples</a></div>`;
    place(e.currentTarget);
  });
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#pop, [data-pop], #cols-btn, #scale-btn")) closePop(); });
  $("views").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-view]");
    if (!b) return;
    delete S.f.source;
    const v = b.dataset.view;
    if (v === "ours") delete S.f.view; else S.f.view = v;
    ({ sort: S.sort, order: S.order } = dflt());
    await setFilter("view", S.f.view);
    $(b.id)?.focus();
  });
  $("degrees").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-degree]");
    if (!b) return;
    const set = new Set((S.f.degree || "").split("|").filter(Boolean));
    set.delete(b.dataset.degree) || set.add(b.dataset.degree);
    await setFilter("degree", [...set].join("|"));
    $(b.id)?.focus();
  });
  $("chips").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.set) setFilter(b.dataset.set, S.f[b.dataset.set] === b.dataset.v ? "" : b.dataset.v);
    else if (b.dataset.drop) setFilter(b.dataset.drop, "");
    else if ("clear" in b.dataset) { S.f = S.f.view ? { view: S.f.view } : {}; $("q").value = ""; writeUrl(); refresh(); }
  });
  $("grid").addEventListener("scroll", () => requestAnimationFrame(() => drawRows()), { passive: true });
  new ResizeObserver(() => drawRows()).observe($("grid"));
  $("rows").addEventListener("click", (e) => { const r = e.target.closest("tr[data-i]"); if (r && !String(getSelection())) openRow(Number(r.dataset.i)); });
  $("rows").addEventListener("keydown", (e) => {
    const r = e.target.closest("tr[data-i]");
    if (!r) return;
    if (e.key === "Enter") return openRow(Number(r.dataset.i));
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = $("rows").querySelector(`[data-i="${Number(r.dataset.i) + step}"]`);
    next?.focus({ preventScroll: true });
    next?.scrollIntoView({ block: "center" });
  });
  $("r-issue").addEventListener("click", (e) => { const b = e.target.closest("[data-loc]"); if (b && !String(getSelection())) goTo(Number(b.dataset.loc)); });
  $("r-close").addEventListener("click", leave);
  $("r-prev").addEventListener("click", () => openRow(at - 1));
  $("r-next").addEventListener("click", () => openRow(at + 1));
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("pop").hidden) closePop(true);
    else if (!$("reader").hidden) leave();
  });
  addEventListener("popstate", () => {
    const before = JSON.stringify([S.f, S.sort, S.order]);
    readUrl();
    if (before !== JSON.stringify([S.f, S.sort, S.order])) { $("q").value = S.f.q || ""; refresh(); }
    if (S.open) showReader(S.open); else hideReader();
  });

  // ------------------------------------------------------------ start
  readUrl();
  $("q").value = S.f.q || "";
  refresh();
  if (S.open) showReader(S.open);
  $("sub").textContent = PUB ? PUB.sub : "Problems our checks flag in papers with an Indian affiliation. No flag is confirmed until a person reviews it.";
})();

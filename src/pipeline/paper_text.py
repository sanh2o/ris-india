#!/usr/bin/env python3
"""Open-access paper text: fetch, cache, parse into sections, and locate a cited figure/table/section.

Only PubMed Central full text that NCBI E-utilities serves with a <body> is used (no paywall bypass).
XML is cached outside the project and its Drive backup, in ~/risdata/raw/pmc_xml/.
Contributor names are never parsed or returned (Safeguard S1).
"""
from __future__ import annotations

import datetime as dt
import gzip
import html
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote

import requests

EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
IDCONV_URL = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
USER_AGENT = "RIS-India/0.1 (research tool)"
CACHE_DIR = Path(os.environ.get("RIS_PMC_CACHE", str(Path.home() / "risdata" / "raw" / "pmc_xml")))
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
PMCID_RE = re.compile(r"^PMC\d+$")
BULK_URL = "https://pmc-oa-opendata.s3.amazonaws.com/"  # NCBI's open-access dataset on AWS, meant for bulk use
_bulk_pool = ThreadPoolExecutor(16)  # threads start on first use
PAPER_RE = re.compile(r"^(?:PMC\d+|arXiv:\d{4}\.\d{4,5})$")


def paper_url(pid: str) -> str:
    """Where a person can read this paper."""
    if not pid.startswith("arXiv:"):
        return f"https://pmc.ncbi.nlm.nih.gov/articles/{pid}/"
    num = pid[6:]
    return f"https://arxiv.org/html/{num}" if num >= "2312" else f"https://ar5iv.labs.arxiv.org/html/{num}"


def site_name(pid: str) -> str:
    return "arXiv" if pid.startswith("arXiv:") else "PubMed Central"

_http_lock = threading.Lock()
_last_request = 0.0


# ---------------------------------------------------------------- fetch + cache

def http_get(url: str, params: dict[str, Any], timeout: float = 60, tries: int = 3) -> requests.Response:
    """Polite GET: one request at a time, at most ~2 per second, retry on 429/5xx."""
    global _last_request
    err: Optional[Exception] = None
    for attempt in range(tries):
        with _http_lock:
            wait = 0.5 - (time.time() - _last_request)
            if wait > 0:
                time.sleep(wait)
            _last_request = time.time()
        try:
            r = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
            if r.status_code == 429 or r.status_code >= 500:
                err = RuntimeError(f"HTTP {r.status_code}")
            else:
                r.raise_for_status()
                return r
        except (requests.ConnectionError, requests.Timeout) as exc:
            err = exc
        if attempt + 1 < tries:
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{url} failed after {tries} tries: {err}")


def cache_path(pmcid: str) -> Path:
    if not PAPER_RE.match(pmcid):
        raise ValueError("Bad paper id")
    return CACHE_DIR / f"{pmcid.replace(':', '_')}.xml.gz"


def _article_pmcid(article: ET.Element) -> str:
    for aid in article.findall("./front/article-meta/article-id"):
        if aid.get("pub-id-type") in ("pmcid", "pmc", "pmcaid"):
            digits = re.sub(r"\D", "", aid.text or "")
            if digits:
                return f"PMC{digits}"
    return ""


def _store_article(pid: str, art: ET.Element) -> None:
    tmp = cache_path(pid).with_suffix(f".tmp{threading.get_ident()}")
    tmp.write_bytes(gzip.compress(ET.tostring(art, encoding="utf-8")))
    tmp.replace(cache_path(pid))


_bulk = threading.local()


def _bulk_get(url: str, **kw: Any) -> requests.Response:
    """One kept-open connection per thread, and a short wait before trying again: now and then a connection hangs."""
    for attempt in range(3):
        if not hasattr(_bulk, "session"):
            _bulk.session = requests.Session()
            _bulk.session.headers["User-Agent"] = USER_AGENT
        try:
            return _bulk.session.get(url, timeout=(4, 15), **kw)
        except requests.RequestException:
            del _bulk.session
            if attempt == 2:
                raise
    raise AssertionError


def _from_bulk(pid: str) -> bool:
    """Latest version of one paper from NCBI's open-data bucket. False when it is not there."""
    try:
        r = _bulk_get(BULK_URL, params={"list-type": 2, "prefix": f"{pid}.", "delimiter": "/"})
        versions = [int(v) for v in re.findall(rf"<Prefix>{pid}\.(\d+)/</Prefix>", r.text)] if r.status_code == 200 else []
        if not versions:
            return False
        name = f"{pid}.{max(versions)}"
        r = _bulk_get(f"{BULK_URL}{name}/{name}.xml")
        if r.status_code != 200:
            return False
        root = ET.fromstring(r.content)
    except (requests.RequestException, ET.ParseError):
        return False
    art = root if root.tag == "article" else next(root.iter("article"), None)
    if art is None:
        return False
    _store_article(pid, art)
    return True


def fetch_bulk(pmcids: Iterable[str]) -> int:
    """Cache papers from the bulk dataset, several at once. It has no request limit, unlike E-utilities."""
    todo = [p for p in pmcids if PMCID_RE.match(p) and not cache_path(p).is_file()]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return sum(_bulk_pool.map(_from_bulk, todo))


def fetch_articles(pmcids: Iterable[str], timeout: float = 90, tries: int = 3) -> int:
    """Fetch uncached PMCIDs in one E-utilities call and cache each article. Returns the number cached."""
    todo = [p for p in pmcids if PMCID_RE.match(p) and not cache_path(p).is_file()]
    if not todo:
        return 0
    r = http_get(EFETCH_URL, {"db": "pmc", "id": ",".join(p[3:] for p in todo), "tool": "ris-india"}, timeout, tries)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    n = 0
    for art in ET.fromstring(r.content).iter("article"):
        pid = _article_pmcid(art)
        if pid in todo:
            _store_article(pid, art)
            n += 1
    return n


def load_article(pmcid: str, fetch: bool = False) -> Optional[ET.Element]:
    p = cache_path(pmcid)
    if not p.is_file() and fetch and PMCID_RE.match(pmcid):
        fetch_articles([pmcid], timeout=15, tries=1)
    return ET.fromstring(gzip.decompress(p.read_bytes())) if p.is_file() else None


def ids_to_pmcid(ids: list[str], idtype: str) -> dict[str, str]:
    """Map DOIs or PMIDs (max 100 per call) to PMCIDs."""
    out: dict[str, str] = {}
    r = http_get(IDCONV_URL, {"ids": ",".join(ids), "idtype": idtype, "format": "json", "tool": "ris-india"})
    for rec in r.json().get("records", []):
        if rec.get("pmcid"):
            out[str(rec.get(idtype) or rec.get("requested-id") or "").lower()] = rec["pmcid"]
    return out


# ---------------------------------------------------------------- text helpers

def clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace(" ", " ").replace(" ", " ")).strip()


def node_text(el: Optional[ET.Element], skip: tuple[str, ...] = ()) -> str:
    if el is None:
        return ""
    parts: list[str] = []

    def walk(n: ET.Element) -> None:
        if n.tag in skip:
            return
        parts.append(n.text or "")
        for c in n:
            walk(c)
            if c.tag in ("p", "title", "sec", "td", "th", "label"):
                parts.append(" ")
            parts.append(c.tail or "")

    walk(el)
    return clean("".join(parts))


_ABBR = re.compile(r"\b(?:Figs?|Tabs?|Suppl?|et al|ref|refs|no|vol|vs|Dr|Prof|e\.g|i\.e|cf|approx|[A-Z])\.$", re.I)


def split_sentences(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for m in re.finditer(r"[.!?][\"”’)\]]*\s+(?=[\"“(\[]?[A-Z0-9])", text):
        head = text[start:m.start() + 1]
        if _ABBR.search(head):
            continue
        spans.append((start, m.end()))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


# ---------------------------------------------------------------- what the notice names

_HEAD = re.compile(r"\b(?P<sup>(?:Supplementa(?:ry|l)|Suppl?\.?|Supporting)\s+)?(?P<kind>Fig(?:ure)?s?\b\.?|Tables?\b)\s*", re.I)
_ITEM = re.compile(r"\(?(?P<num>S?\d{1,2})(?![\d%]|\.\d)(?:\s?\((?P<pp>[A-Za-z](?:\s*[-–,&/]\s*[A-Za-z])*)\)|(?P<p>[A-Za-z](?:\s?[-–/]\s?[A-Za-z])?)(?![A-Za-z])|\s(?P<ps>[B-HJ-Z])(?![A-Za-z'’]))?\)?")
_SEP = re.compile(r"\s*(?P<sep>,\s*and\b|,|;|&|\band\b|\bto\b|\bversus\b|\bvs\.?|[-–—])\s*(?:Fig(?:ure)?s?\b\.?\s*)?", re.I)
_LETTER = re.compile(r"(?P<p>[B-Zb-z])(?![A-Za-z'’])")
_ELSEWHERE = re.compile(
    r"^\W{0,2}\s*(?:panels?\s+\w\s+)?(?:of|in|from)\s+(?:the\s+)?"
    r"(?:\[(?!1\])\d|\(?[A-Z][\w'’-]+(?:\s+[A-Z]{1,3})?,?\s+et\s+al|(?:\w+\s+)?thesis\b|dissertation\b|refs?\b|another\b|other\b|an?\s+(?:earlier|previous|unrelated|different|separate|article|paper|study|\d{4})"
    r"|(?:earlier|previous|unrelated|different|later|second|former)\b|[A-Z][\w'’-]+\s+(?:et\s+al|and\s+[A-Z]|&))"
)
_FIRST_REF = re.compile(r"^\W{0,2}\s*(?:of|in|from)\s+(?:the\s+)?\[1\]")
_SELF_REF = re.compile(r"\b(?:article|paper|publication|study)\W{0,3}\[1\]", re.I)  # "[1]" is the paper itself only where the notice says so
_CLEARED = re.compile(r"(?<!not )(?<!longer )\b(?:available|provided|supplied)\s+for\s*(?:the\s+)?$", re.I)
# Safeguards S1/S2: sentences about a person's conduct are never highlighted; the full notice stays one click away.
CONDUCT = re.compile(r"fraud|fabricat|falsif|misconduct|intentional|knowingly|deliberate|dishonest|plagiari[sz]ed by|\bauthor [A-Z]", re.I)
_SECTION_WORDS = (
    r"Abstract|Introduction|Background|Materials?\s+and\s+Methods?|Methods?\s+and\s+Materials?|Methods?|Methodology"
    r"|Experimental|Results\s+and\s+Discussion|Results|Discussion|Conclusions?|Literature\s+Review|Reference|References"
)
_SECTION_A = re.compile(rf"\b(?P<s>{_SECTION_WORDS})\s+sections?\b", re.I)
_SECTION_B = re.compile(
    r"\b(?:in|of|within|from|throughout)\s+the\s+(?P<s>Abstract|Introduction|Background|Materials and Methods|Methods|Discussion|Literature Review)\b(?!\s+of\b)"
)
_SECTION_C = re.compile(r"\b(?P<s>reference\s+list|list\s+of\s+references)\b", re.I)


def _letters(raw: str) -> list[str]:
    raw = raw.upper()
    m = re.match(r"^\s*([A-Z])\s*[-–]\s*([A-Z])\s*$", raw)
    if m and ord(m.group(1)) < ord(m.group(2)):
        return [chr(c) for c in range(ord(m.group(1)), ord(m.group(2)) + 1)]
    return re.findall(r"[A-Z]", raw)


def extract_mentions(text: str) -> list[dict[str, Any]]:
    """Figures, tables and sections a notice names, merged per figure, each with the sentence(s) naming it."""
    text = clean(text)
    sents = split_sentences(text)
    first_ref_is_other = not _SELF_REF.search(text)

    def sentence_at(pos: int) -> str:
        for a, b in sents:
            if a <= pos < b:
                return text[a:b].strip()
        return ""

    found: dict[tuple[str, str], dict[str, Any]] = {}

    def add(kind: str, num: str, panels: list[str], pos: int, elsewhere: bool) -> None:
        rec = found.setdefault((kind, num), {"kind": kind, "num": num, "panels": [], "quotes": [], "elsewhere": True})
        rec["elsewhere"] = rec["elsewhere"] and elsewhere
        if not elsewhere:
            rec["panels"] += [p for p in panels if p not in rec["panels"]]
        q = sentence_at(pos)
        if q and not elsewhere and not CONDUCT.search(q) and q not in rec["quotes"] and len(rec["quotes"]) < 4:
            rec["quotes"].append(q)

    for h in _HEAD.finditer(text):
        kind = "table" if h.group("kind").lower().startswith("tab") else "figure"
        pos, items = h.end(), []
        m = _ITEM.match(text, pos)
        while m:
            panels = _letters(m.group("pp") or m.group("p") or m.group("ps") or "")
            items.append([m.group("num").upper(), panels])
            pos = m.end()
            s = _SEP.match(text, pos)
            while s and items[-1][1]:  # "3A and B"
                lm = _LETTER.match(text, s.end())
                if not lm:
                    break
                letter = lm.group("p").upper()
                prev = items[-1][1][-1]
                if s.group("sep") in "-–—" and ord(prev) < ord(letter):
                    items[-1][1] += [chr(c) for c in range(ord(prev) + 1, ord(letter) + 1)]
                else:
                    items[-1][1].append(letter)
                pos = lm.end()
                s = _SEP.match(text, pos)
            if not s:
                break
            nxt = _ITEM.match(text, s.end())
            if nxt and (s.group("sep") in "-–—" or s.group("sep").lower() == "to"):
                a, b = items[-1][0], nxt.group("num").upper()
                if a.isdigit() and b.isdigit() and int(a) < int(b) <= int(a) + 15:
                    items += [[str(n), []] for n in range(int(a) + 1, int(b))]
            m = nxt
        after = text[pos:pos + 90]
        elsewhere = bool(_ELSEWHERE.match(after) or (first_ref_is_other and _FIRST_REF.match(after)) or _CLEARED.search(text[max(0, h.start() - 40):h.start()]))
        for num, panels in items:
            if h.group("sup") and not num.startswith("S"):
                num = "S" + num
            add(kind, num, panels, h.start(), elsewhere)

    for rx in (_SECTION_A, _SECTION_B, _SECTION_C):
        for m in rx.finditer(text):
            name = section_type(m.group("s"))
            if name != "Other":
                add("section", name, [], m.start(), bool(_ELSEWHERE.match(text[m.end():m.end() + 90])))
    return list(found.values())


def mention_label(m: dict[str, Any]) -> str:
    if m["kind"] == "section":
        return f"{m['num']} section"
    return f"{'Table' if m['kind'] == 'table' else 'Fig'} {m['num']}{''.join(sorted(m['panels']))}"


# ---------------------------------------------------------------- paper structure

_SECTION_TYPES = (
    ("Abstract", r"abstract|summary|highlights"),
    ("Methods", r"method|materials|experimental|patients and|subjects|study design|statistical anal|procedure"),
    ("Results", r"result|finding|observation"),
    ("Discussion", r"discussion"),
    ("Conclusion", r"conclu"),
    ("Introduction", r"introduction|background|literature review|related work"),
    ("References", r"reference|bibliograph"),
    ("Supplement", r"supplement|supporting|additional file|appendix"),
)
SECTION_TYPES = [n for n, _ in _SECTION_TYPES] + ["Other"]
_SKIP_SECTIONS = re.compile(r"author|acknowledg|compet|conflict|funding|disclosure|contribut|ethic.*(approval|statement)|publisher.s note|abbreviation", re.I)


def section_type(title: str) -> str:
    t = (title or "").lower()
    if re.search(r"result", t) and re.search(r"discussion", t):
        return "Results"
    for name, rx in _SECTION_TYPES:
        if re.search(rx, t):
            return name
    return "Other"


def _norm_label(raw: str) -> tuple[str, str]:
    m = re.search(r"(S?)\s*(\d{1,2})", raw or "", re.I)
    return (m.group(1).upper(), m.group(2)) if m else ("", "")


_INLINE = {"italic": "i", "bold": "b", "sub": "sub", "sup": "sup"}
_FLOATS = ("fig", "table-wrap", "fig-group", "table-wrap-group")


class Paper:
    """Sections and floats of one JATS article, in reading order."""

    def __init__(self, article: ET.Element, pmcid: str = "") -> None:
        self.pmcid = pmcid or _article_pmcid(article)
        self.article = article
        self.doi = next((clean(a.text or "") for a in article.findall("./front/article-meta/article-id") if a.get("pub-id-type") == "doi"), "")
        self.body = article.find("body")
        self.published = self._published()
        self.title = node_text(article.find("./front/article-meta/title-group/article-title"))
        self.blocks: list[dict[str, Any]] = []
        self.floats: dict[tuple[str, str], dict[str, Any]] = {}
        self._path: list[str] = []
        self._n = 0
        self._placed: set[str] = set()
        self._pending = {f.get("id"): f for f in article.findall("./floats-group//fig") + article.findall("./floats-group//table-wrap") if f.get("id")}
        self._build()

    def _published(self) -> Optional[dt.date]:
        """Earliest publication date. A date without a month counts as the end of that year, the cautious reading."""
        dates = []
        for d in self.article.findall("./front/article-meta/pub-date"):
            if "collection" in (d.get("pub-type") or d.get("date-type") or "") or (d.findtext("year") or "").strip()[:4].isdigit() is False:
                continue
            y, m = int(d.findtext("year").strip()[:4]), (d.findtext("month") or "").strip()
            dates.append(dt.date(y, int(m), 1) if m.isdigit() and 1 <= int(m) <= 12 else dt.date(y, 12, 31))
        return min(dates) if dates else None

    @property
    def has_text(self) -> bool:
        return self.body is not None and any(b["t"] == "p" for b in self.blocks)

    def _add(self, block: dict[str, Any]) -> dict[str, Any]:
        self._n += 1
        block["k"] = f"b{self._n}"
        self.blocks.append(block)
        return block

    def _section_now(self) -> tuple[str, str]:
        """(display path, section type). The innermost recognisable heading decides the type."""
        for title in reversed(self._path):
            if section_type(title) != "Other":
                return " › ".join(self._path), section_type(title)
        return " › ".join(self._path), "Other"

    def _inline(self, el: ET.Element, refs: list[str], floats: list[ET.Element]) -> str:
        out = [html.escape(el.text or "")]
        for c in el:
            if c.tag in _FLOATS:
                floats.append(c)
            elif c.tag in ("disp-formula", "inline-formula", "tex-math"):
                out.append(html.escape(node_text(c, skip=("tex-math", "annotation"))))
            elif c.tag == "xref" and c.get("ref-type") in ("fig", "table"):
                rids = (c.get("rid") or "").split()
                refs.extend(rids)
                out.append(f'<span class="cite" data-rid="{html.escape(" ".join(rids), quote=True)}">{self._inline(c, [], floats)}</span>')
            else:
                inner = self._inline(c, refs, floats)
                tag = _INLINE.get(c.tag)
                out.append(f"<{tag}>{inner}</{tag}>" if tag else (f" {inner} " if c.tag in ("p", "list-item", "title") else inner))
            out.append(html.escape(c.tail or ""))
        return re.sub(r"\s+", " ", "".join(out))

    def _para(self, el: ET.Element) -> None:
        refs: list[str] = []
        floats: list[ET.Element] = []
        body = self._inline(el, refs, floats).strip()
        if body:
            path, stype = self._section_now()
            self._add({"t": "p", "html": body, "section": path, "section_type": stype})
        for f in floats:
            self._float(f)
        for rid in refs:  # floats stored at the end of the file belong where the text first cites them
            if rid in self._pending:
                self._float(self._pending[rid])

    def _float(self, el: ET.Element) -> None:
        if el.tag in ("fig-group", "table-wrap-group"):
            for c in el:
                if c.tag in _FLOATS:
                    self._float(c)
            return
        fid = el.get("id") or ""
        if fid:
            if fid in self._placed:
                return
            self._placed.add(fid)
            self._pending.pop(fid, None)
        kind = "table" if el.tag == "table-wrap" else "figure"
        label = clean(node_text(el.find("label")))
        caption = node_text(el.find("caption"))
        sup, num = _norm_label(label or caption[:14])
        path, stype = self._section_now()
        block: dict[str, Any] = {
            "t": kind, "id": fid, "label": label or (f"{kind.title()} {num}" if num else kind.title()),
            "caption": caption, "section": path, "section_type": stype,
        }
        if kind == "figure":
            block["images"] = self._image_urls([g.get(XLINK_HREF) or "" for g in el.iter("graphic")])
        else:
            rows = [[node_text(c) for c in tr if c.tag in ("td", "th")] for tr in el.iter("tr")]
            block["rows"] = rows[:80]
            block["rows_cut"] = max(0, len(rows) - 80)
            block["foot"] = node_text(el.find("table-wrap-foot"))
        self._add(block)
        if num:
            self.floats.setdefault((kind, sup + num), block)

    def _image_urls(self, hrefs: list[str]) -> list[str]:
        """Publisher image addresses that are predictable for open-access titles; the page falls back to a PMC link."""
        urls: list[str] = []
        for h in hrefs[:1]:
            stem = re.sub(r"\.(jpe?g|gif|png|tiff?)$", "", h, flags=re.I)
            if not stem:
                continue
            if self.doi.startswith("10.1371/"):
                urls.append("https://journals.plos.org/plosone/article/figure/image?size=large&id=10.1371/" + quote(stem if stem.startswith("journal.") else "journal." + stem))
            elif stem.endswith("_HTML"):
                base = f"https://media.springernature.com/lw1200/springer-static/image/art%3A{quote(self.doi, safe='')}/MediaObjects/{quote(stem)}"
                urls += [base + ext for ext in (".png", ".jpg", ".gif")]
        return urls

    def _sec(self, sec: ET.Element, depth: int) -> None:
        title = node_text(sec.find("title"))
        if title and _SKIP_SECTIONS.search(title) and section_type(title) == "Other":
            return
        if title:
            self._path.append(title)
            path, stype = self._section_now()
            self._add({"t": "h", "depth": min(depth, 3), "id": sec.get("id") or "", "title": title, "section": path, "section_type": stype})
        for c in sec:
            if c.tag not in ("title", "label", "sec-meta"):
                self._node(c, depth)
        if title:
            self._path.pop()

    def _node(self, el: ET.Element, depth: int) -> None:
        if el.tag == "sec":
            self._sec(el, depth + 1)
        elif el.tag in _FLOATS:
            self._float(el)
        elif el.tag in ("list", "def-list", "boxed-text", "disp-quote", "statement", "list-item", "supplementary-material"):
            for c in el:
                self._node(c, depth)
        elif el.tag in ("p", "disp-formula", "def-item", "title"):
            self._para(el)

    def _build(self) -> None:
        for ab in self.article.findall("./front/article-meta/abstract"):
            if ab.get("abstract-type") in ("graphical", "teaser", "toc", "key-points", "web-summary"):
                continue
            self._path = ["Abstract"]
            self._add({"t": "h", "depth": 1, "id": ab.get("id") or "", "title": "Abstract", "section": "Abstract", "section_type": "Abstract"})
            for c in ab:
                if c.tag != "title":
                    self._node(c, 1)
            self._path = []
        for c in (self.body if self.body is not None else []):
            self._node(c, 0)
        if self._pending:
            for f in list(self._pending.values()):
                self._float(f)
        refs = self.article.findall("./back//ref")
        if refs:
            self._add({"t": "h", "depth": 1, "id": "", "title": "References", "section": "References", "section_type": "References"})
            for i, r in enumerate(refs, 1):
                # Titles and identifiers only: cited people's names are left out (S1).
                bits = [node_text(x) for x in r.iter() if x.tag in ("article-title", "chapter-title", "source", "year")]
                doi = next((clean(x.text or "") for x in r.iter("pub-id") if x.get("pub-id-type") == "doi"), "")
                line = ". ".join(b for b in bits if b) + (f". doi:{doi}" if doi else "")
                self._add({"t": "p", "ref": doi, "section": "References", "section_type": "References", "html": html.escape(f"{i}. {line or 'Reference details not structured in the source file'}")})

    # -------------------------------------------------------- locate

    def locate(self, mention: dict[str, Any]) -> dict[str, Any]:
        """Resolve one mention to a block. status: located | supplement | not_in_text."""
        if mention["kind"] == "section":
            want = mention["num"]
            heads = [b for b in self.blocks if b["t"] == "h" and b["section_type"] == want]
            if heads:
                return self._hit(heads[0])
            return {"status": "not_in_text"}
        block = self.floats.get((mention["kind"], mention["num"]))
        if block:
            return self._hit(block)
        return {"status": "supplement" if mention["num"].startswith("S") else "not_in_text"}

    def _hit(self, b: dict[str, Any]) -> dict[str, Any]:
        base = paper_url(self.pmcid)
        if b["id"]:
            url = f"{base}#{quote(b['id'])}"
        else:
            url = f"{base}#:~:text={quote(b.get('title') or b.get('label') or '', safe='')}"
        return {"status": "located", "block": b["k"], "section": b["section"], "section_type": b["section_type"], "url": url}


def notice_text(article: ET.Element) -> str:
    """Body (or abstract) of a notice, without its reprinted figures and reference list."""
    skip = ("fig", "table-wrap", "ref-list", "xref-group", "contrib-group")
    body = node_text(article.find("body"), skip=skip)
    return body or " ".join(node_text(a, skip=skip) for a in article.findall("./front/article-meta/abstract"))

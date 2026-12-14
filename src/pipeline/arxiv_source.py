#!/usr/bin/env python3
"""arXiv as a source: list papers with an affiliation in India, read their HTML, convert it to the JATS form the checks use.

List:  DataCite's open records for arXiv DOIs. Only some carry affiliations, so this is a partial list.
Text:  arxiv.org/html, or ar5iv.labs.arxiv.org for papers without it. Both allow robots; arXiv asks for 15 s between requests.
Author names are never stored, and reference entries keep only their DOI (S1).
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

import requests

MAIN_DIR = Path(__file__).resolve().parents[2]
if str(MAIN_DIR / "src") not in sys.path:
    sys.path.insert(0, str(MAIN_DIR / "src"))

from pipeline.journal_impact import frame_dois  # noqa: E402
from pipeline.paper_text import USER_AGENT, cache_path, clean, http_get  # noqa: E402

FRAME = MAIN_DIR / "data" / "interim" / "frame_arxiv.json.gz"
DELAY = 15.5
_INDIA = re.compile(r"\bIndia\b|\bIndian (?:Institute|Statistical|Association|Centre|Center|Space|National|Council|Agricultural|School)\b")
_last = 0.0


# ---------------------------------------------------------------- list

def build_frame() -> list[dict[str, Any]]:
    out, cursor, in_pmc = {}, "1", frame_dois()
    while cursor:
        r = http_get("https://api.datacite.org/dois", {"client-id": "arxiv.content", "query": "creators.affiliation.name:(India OR Indian)", "page[size]": 500, "page[cursor]": cursor}, timeout=120).json()
        for d in r.get("data", []):
            a = d["attributes"]
            m = re.search(r"(\d{4}\.\d{4,5})$", a["doi"])
            affs = list(dict.fromkeys(str(x.get("name") if isinstance(x, dict) else x) for c in a.get("creators", []) for x in c.get("affiliation", [])))
            here = [x for x in affs if _INDIA.search(x)]
            if not m or not here or not "1501" <= m.group(1)[:4] <= "2612":
                continue
            published = next((x["relatedIdentifier"].lower() for x in a.get("relatedIdentifiers", []) if x.get("relatedIdentifierType") == "DOI" and x.get("relationType") == "IsVersionOf"), "")
            if published in in_pmc:
                continue
            out[m.group(1)] = {"id": f"arXiv:{m.group(1)}", "doi": published or a["doi"].lower(), "title": clean(a["titles"][0]["title"]) if a.get("titles") else "",
                               "affiliations": here[:3], "subjects": [s["subject"] for s in a.get("subjects", []) if not s["subject"].startswith("FOS")][:3]}
        nxt = (r.get("links") or {}).get("next") or ""
        got = re.search(r"page%5Bcursor%5D=([^&]+)|page\[cursor\]=([^&]+)", nxt)
        cursor = requests.utils.unquote(got.group(1) or got.group(2)) if got and r.get("data") else ""
    rows = sorted(out.values(), key=lambda p: p["id"], reverse=True)  # newest first: those have arXiv's own HTML
    FRAME.write_bytes(gzip.compress(json.dumps(rows).encode()))
    return rows


def frame() -> list[dict[str, Any]]:
    return json.loads(gzip.decompress(FRAME.read_bytes())) if FRAME.is_file() else []


# ---------------------------------------------------------------- HTML to JATS

_VOID = {"br", "img", "hr", "meta", "link", "input", "col", "wbr", "source", "area", "base", "embed"}


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = ET.Element("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        el = ET.SubElement(self.stack[-1], tag, {k: v or "" for k, v in attrs if re.match(r"^[A-Za-z_][\w.-]*$", k)})
        if tag not in _VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        data = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", data)
        top = self.stack[-1]
        if len(top):
            top[-1].tail = (top[-1].tail or "") + data
        else:
            top.text = (top.text or "") + data


def _cls(el: ET.Element) -> set[str]:
    return set((el.get("class") or "").split())


_DROP = {"ltx_note", "ltx_ERROR", "ltx_tag_bibitem", "ltx_authors", "ltx_role_footnote"}


def _text(el: Optional[ET.Element]) -> str:
    """Reading text; a formula keeps its displayed symbols and loses its TeX source."""
    if el is None:
        return ""
    out = [el.text or ""]
    for c in el:
        if c.tag not in ("annotation", "annotation-xml", "script", "style") and not _cls(c) & _DROP:
            out.append(_text(c))
        out.append(c.tail or "")
    return "".join(out)


def _para(parent: ET.Element, el: ET.Element) -> None:
    p = ET.SubElement(parent, "p")
    p.text = ""

    def add(text: str) -> None:
        if len(p):
            p[-1].tail = (p[-1].tail or "") + text
        else:
            p.text += text

    def walk(n: ET.Element) -> None:
        add(n.text or "")
        for c in n:
            m = re.match(r"#(?:.*\.)?([TF])\d+$", "#" + (c.get("href") or "").partition("#")[2]) if c.tag == "a" else None
            if m:
                x = ET.SubElement(p, "xref", {"ref-type": "table" if m.group(1) == "T" else "fig", "rid": c.get("href", "").partition("#")[2]})
                x.text = clean(_text(c))
            elif c.tag == "math":
                add(_text(c))
            elif c.tag in ("sup", "sub"):
                ET.SubElement(p, c.tag).text = _text(c)
            elif c.tag not in ("annotation", "script", "style", "figure", "table") and not _cls(c) & _DROP:
                walk(c)
            add(c.tail or "")
    walk(el)
    if not clean("".join(p.itertext())):
        parent.remove(p)


def _float(parent: ET.Element, el: ET.Element) -> None:
    table = "ltx_table" in _cls(el)
    out = ET.SubElement(parent, "table-wrap" if table else "fig", {"id": el.get("id") or ""})
    cap = next((c for c in el.iter("figcaption")), None)
    tag = next((c for c in cap.iter("span") if "ltx_tag" in _cls(c)), None) if cap is not None else None
    label = clean(_text(tag)).rstrip(": .")
    ET.SubElement(out, "label").text = label
    ET.SubElement(ET.SubElement(out, "caption"), "p").text = clean(_text(cap))[len(clean(_text(tag))):].strip()
    if table:
        grid = ET.SubElement(out, "table")
        for tr in el.iter("tr"):
            row = ET.SubElement(grid, "tr")
            for c in tr:
                if c.tag in ("td", "th"):
                    ET.SubElement(row, c.tag).text = clean(_text(c))


def _walk(parent: ET.Element, el: ET.Element) -> None:
    for c in el:
        k = _cls(c)
        if k & _DROP or k & {"ltx_bibliography", "ltx_abstract", "ltx_title_document", "ltx_dates", "ltx_keywords"}:
            continue
        if c.tag == "section":
            sec = ET.SubElement(parent, "sec", {"id": c.get("id") or ""})
            head = next((h for h in c if h.tag in ("h2", "h3", "h4", "h5", "h6")), None)
            ET.SubElement(sec, "title").text = re.sub(r"^(?:[\dIVX]+\.?)+\s+", "", clean(_text(head)))
            _walk(sec, c)
        elif c.tag == "figure" and k & {"ltx_table", "ltx_figure"}:
            _float(parent, c)
        elif c.tag == "p":
            _para(parent, c)
        elif c.tag in ("div", "article", "ul", "ol", "li", "span", "figure"):
            _walk(parent, c)


def to_jats(page: str, meta: dict[str, Any]) -> Optional[ET.Element]:
    """None when the page is not a converted paper."""
    t = _Tree()
    t.feed(page)
    doc = next((a for a in t.root.iter("article") if "ltx_document" in _cls(a)), None)
    if doc is None:
        return None
    num = meta["id"].partition(":")[2]
    art = ET.Element("article", {"article-type": "research-article"})
    front = ET.SubElement(art, "front")
    ET.SubElement(ET.SubElement(front, "journal-meta"), "journal-title").text = "arXiv"
    am = ET.SubElement(front, "article-meta")
    ET.SubElement(am, "article-id", {"pub-id-type": "doi"}).text = meta["doi"]
    subj = ET.SubElement(ET.SubElement(am, "article-categories"), "subj-group")
    for s in meta["subjects"]:
        ET.SubElement(subj, "subject").text = s
    ET.SubElement(ET.SubElement(am, "title-group"), "article-title").text = meta["title"]
    for a in meta["affiliations"]:
        ET.SubElement(am, "aff").text = a if "India" in a.split() else f"{a}, India"
    date = ET.SubElement(am, "pub-date", {"pub-type": "epub"})
    ET.SubElement(date, "month").text = num[2:4]
    ET.SubElement(date, "year").text = "20" + num[:2]
    ab = ET.SubElement(am, "abstract")
    for d in doc.iter("div"):
        if "ltx_abstract" in _cls(d):
            for p in d.iter("p"):
                _para(ab, p)
    _walk(ET.SubElement(art, "body"), doc)
    if len(art.findall("./body//p")) < 5:
        return None  # only the abstract was converted
    refs = ET.SubElement(ET.SubElement(art, "back"), "ref-list")
    for li in doc.iter("li"):
        if "ltx_bibitem" in _cls(li):
            ref = ET.SubElement(refs, "ref")
            found = re.search(r"10\.\d{4,9}/[^\s\"<>,;]+", " ".join(a.get("href") or "" for a in li.iter("a")) + " " + _text(li))
            if found:
                ET.SubElement(ref, "pub-id", {"pub-id-type": "doi"}).text = requests.utils.unquote(found.group(0)).rstrip(".)")
    return art


def fetch(meta: dict[str, Any]) -> bool:
    """Download and cache one paper. False when no HTML version exists."""
    global _last
    if cache_path(meta["id"]).is_file():
        return True
    num = meta["id"].partition(":")[2]
    hosts = ["https://arxiv.org/html/"] if num >= "2312" else []
    for host in hosts + ["https://ar5iv.labs.arxiv.org/html/"]:
        time.sleep(max(0.0, DELAY - (time.time() - _last)))
        _last = time.time()
        r = requests.get(host + num, headers={"User-Agent": USER_AGENT}, timeout=90)
        if r.status_code == 429 or r.status_code >= 500:
            raise RuntimeError(f"{host} answered {r.status_code}")
        if r.status_code != 200 or "/html/" not in r.url:
            continue
        r.encoding = "utf-8"
        art = to_jats(r.text, meta)
        if art is not None:
            cache_path(meta["id"]).write_bytes(gzip.compress(ET.tostring(art, encoding="utf-8")))
            return True
    return False


if __name__ == "__main__":
    rows = build_frame()
    print(len(rows), "arXiv papers with an affiliation in India;", sum(r["id"][6:] >= "2312" for r in rows), "since December 2023")

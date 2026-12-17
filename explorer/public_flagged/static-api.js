// The Explorer's API, answered in the browser from static files (built by src/pipeline/build_flagged.py).
// Paper text is not hosted here: it is loaded from PubMed Central's public service when a reader opens a paper.
window.RIS_PUBLIC = (() => {
  "use strict";
  const PMC = (pid) => `https://pmc.ncbi.nlm.nih.gov/articles/${pid}/`;
  const EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&retmode=xml&tool=ris-india-site&id=";
  const json = async (f) => { const r = await fetch(f); if (!r.ok) throw new Error(`The server answered ${r.status}`); return r.json(); };
  const VIEW = { ours: 1 };

  // ------------------------------------------------------------ table (the same rules as explorer/api/issues.py)
  let rowsP = null;
  const rows = () => rowsP ??= json("rows.json").then((list) => list.map((r) => ({
    ...r, key: `ris:${r.paper_id}`, source: "Our check", issue_text: r.issues.join(", "), where: r.place_list.join(", "), flagged_in_text: r.flagged_in.join(", "),
    located: r.place_list.length, text: "Full text", institution: "", tier: "", view: "ours", also_ours: "", also_notice: "",
    hay: [r.title, r.doi, r.journal, r.place_list.join(" "), r.issues.join(" "), r.paper_id, r.claim, r.public_status].join(" ").toLowerCase(),
  }))).catch((e) => { rowsP = null; throw e; });
  const FACETS = { degree: "degree", issue: "issues", where: "places", field: "field", status: "status", text: "text", checked: "checked", flagged_in: "flagged_in" };
  const SORT = { issue: "issue_text", degree: "points", flagged_in: "flagged_in_text", where: "located" };

  async function issues(sp) {
    const all = await rows(), one = (k) => (sp.get(k) || "").trim();
    const words = one("q").toLowerCase().split(/\s+/).filter(Boolean), title = one("title").toLowerCase(), journal = one("journal").toLowerCase();
    const picks = Object.keys(FACETS).map((k) => [k, one(k).split("|").filter(Boolean)]).filter(([, v]) => v.length);
    const counts = Object.fromEntries(Object.keys(FACETS).map((k) => [k, new Map()]));
    const add = (k, r) => { for (const v of [].concat(r[FACETS[k]])) counts[k].set(v, (counts[k].get(v) || 0) + 1); };
    const hits = all.filter((r) => {
      if (!words.every((w) => r.hay.includes(w)) || !r.title.toLowerCase().includes(title) || !r.journal.toLowerCase().includes(journal)) return false;
      if ((one("year_min") && r.year < +one("year_min")) || (one("year_max") && r.year > +one("year_max"))) return false;
      if ((one("date_min") && r.date < one("date_min")) || (one("date_max") && r.date.slice(0, one("date_max").length) > one("date_max"))) return false;
      const failed = picks.filter(([k, want]) => ![].concat(r[FACETS[k]]).some((v) => want.includes(v)));
      if (!failed.length) for (const k in FACETS) add(k, r);
      else if (failed.length === 1) add(failed[0][0], r);
      return !failed.length;
    });
    const col = SORT[one("sort")] || one("sort") || "points", dir = one("order") === "asc" ? 1 : -1, blank = (v) => v === null || v === undefined || v === "";
    hits.sort((a, b) => {
      const x = a[col], y = b[col];
      if (blank(x) || blank(y)) return blank(x) - blank(y);
      return (typeof x === "number" ? x - y : String(x).localeCompare(String(y))) * dir;
    });
    const offset = +one("offset") || 0, limit = +one("limit") || 200;
    return { total: hits.length, all: all.length, views: { ours: hits.length }, items: hits.slice(offset, offset + limit),
      facets: Object.fromEntries(Object.entries(counts).map(([k, m]) => [k, [...m].sort((a, b) => b[1] - a[1])])) };
  }

  async function issue(key) {
    const pid = key.replace(/^ris:/, ""), r = (await rows()).find((x) => x.paper_id === pid);
    if (!r) throw new Error("This paper is not in the list of flagged papers. It may have been checked again since the link was made.");
    const d = (await json(`d/${pid.replace(/\D/g, "").slice(-2).padStart(2, "0")}.json`))[pid];
    return { ...r, degree_parts: d.degree_parts, doi_url: r.doi.startsWith("10.") ? `https://doi.org/${r.doi}` : "", reasons: [], links: [], notice_text: "", notice_url: "", has_text: true,
      locations: d.items.map((x) => ({ ...x, place: x.block, block: "", kind: "finding", status: "unresolved" })) };
  }

  // ------------------------------------------------------------ paper text: the same blocks as src/pipeline/paper_text.py
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const clean = (t) => (t || "").replace(/\s+/g, " ").trim();
  const bare = (t) => (t || "").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  const SPACED = new Set(["p", "title", "sec", "td", "th", "label"]), FLOATS = new Set(["fig", "table-wrap", "fig-group", "table-wrap-group"]);
  const INLINE = { italic: "i", bold: "b", sub: "sub", sup: "sup" };
  const SKIP = /author|acknowledg|compet|conflict|funding|disclosure|contribut|ethic.*(approval|statement)|publisher.s note|abbreviation/i;
  const KNOWN = /abstract|summary|highlights|method|materials|experimental|patients and|subjects|study design|statistical anal|procedure|result|finding|observation|discussion|conclu|introduction|background|literature review|related work|reference|bibliograph|supplement|supporting|additional file|appendix/i;
  const name = (n) => n.localName, kids = (el, ...tags) => [...el.children].filter((c) => tags.includes(name(c)));
  function text(el, skip = []) {
    if (!el || skip.includes(name(el))) return "";
    let out = "";
    for (const c of el.childNodes) {
      if (c.nodeType === 3 || c.nodeType === 4) out += c.data;
      else if (c.nodeType === 1) out += text(c, skip) + (SPACED.has(name(c)) ? " " : "");
    }
    return out;
  }

  function blocksOf(article) {
    const blocks = [], path = [], placed = new Set(), pending = new Map();
    for (const g of kids(article, "floats-group")) for (const f of g.querySelectorAll("fig, table-wrap")) if (f.id) pending.set(f.id, f);
    const add = (b) => { b.k = `b${blocks.length + 1}`; b.section = path.join(" › "); blocks.push(b); };

    function inline(el, refs, floats) {
      let out = "";
      for (const c of el.childNodes) {
        if (c.nodeType === 3 || c.nodeType === 4) { out += esc(c.data); continue; }
        if (c.nodeType !== 1) continue;
        const t = name(c);
        if (FLOATS.has(t)) floats.push(c);
        else if (["disp-formula", "inline-formula", "tex-math"].includes(t)) out += t === "tex-math" ? "" : esc(text(c, ["tex-math", "annotation"]));
        else if (t === "xref" && ["fig", "table"].includes(c.getAttribute("ref-type"))) {
          const rid = c.getAttribute("rid") || "";
          refs.push(...rid.split(/\s+/).filter(Boolean));
          out += `<span class="cite" data-rid="${esc(rid)}">${inline(c, [], floats)}</span>`;
        } else {
          const inner = inline(c, refs, floats), tag = INLINE[t];
          out += tag ? `<${tag}>${inner}</${tag}>` : ["p", "list-item", "title"].includes(t) ? ` ${inner} ` : inner;
        }
      }
      return out.replace(/\s+/g, " ");
    }
    function para(el) {
      const refs = [], floats = [], body = inline(el, refs, floats).trim();
      if (body) add({ t: "p", html: body });
      floats.forEach(float);
      for (const rid of refs) if (pending.has(rid)) float(pending.get(rid));
    }
    function float(el) {
      if (name(el).endsWith("-group")) return kids(el, ...FLOATS).forEach(float);
      const id = el.id || "", table = name(el) === "table-wrap";
      if (id && placed.has(id)) return;
      if (id) { placed.add(id); pending.delete(id); }
      const b = { t: table ? "table" : "figure", id, label: clean(text(kids(el, "label")[0])) || (table ? "Table" : "Figure"), caption: clean(text(kids(el, "caption")[0])) };
      if (table) b.rows = [...el.getElementsByTagName("tr")].map((tr) => kids(tr, "td", "th").map((c) => clean(text(c))));
      else b.images = [];
      add(b);
    }
    function node(el, depth) {
      const t = name(el);
      if (t === "sec") {
        const title = clean(text(kids(el, "title")[0]));
        if (title && SKIP.test(title) && !KNOWN.test(title)) return;
        if (title) { path.push(title); add({ t: "h", depth: Math.min(depth + 1, 3), id: el.id || "", title }); }
        for (const c of el.children) if (!["title", "label", "sec-meta"].includes(name(c))) node(c, depth + 1);
        if (title) path.pop();
      } else if (FLOATS.has(t)) float(el);
      else if (["list", "def-list", "boxed-text", "disp-quote", "statement", "list-item", "supplementary-material"].includes(t)) for (const c of el.children) node(c, depth);
      else if (["p", "disp-formula", "def-item", "title"].includes(t)) para(el);
    }

    for (const ab of article.querySelectorAll(":scope > front > article-meta > abstract")) {
      if (["graphical", "teaser", "toc", "key-points", "web-summary"].includes(ab.getAttribute("abstract-type"))) continue;
      path.push("Abstract");
      add({ t: "h", depth: 1, id: ab.id || "", title: "Abstract" });
      for (const c of ab.children) if (name(c) !== "title") node(c, 1);
      path.pop();
    }
    const body = kids(article, "body")[0];
    if (!body) return [];
    for (const c of body.children) node(c, 0);
    [...pending.values()].forEach(float);
    const refs = [...article.querySelectorAll(":scope > back ref")];
    if (refs.length) {
      path.push("References");
      add({ t: "h", depth: 1, id: "", title: "References" });
      refs.forEach((r, i) => { // titles and identifiers only, as on the private dashboard
        const bits = [...r.getElementsByTagName("*")].filter((x) => ["article-title", "chapter-title", "source", "year"].includes(name(x))).map((x) => clean(text(x))).filter(Boolean);
        const doi = [...r.getElementsByTagName("pub-id")].find((x) => x.getAttribute("pub-id-type") === "doi");
        add({ t: "p", ref: i + 1, html: esc(`${i + 1}. ${bits.join(". ") || "Reference details not structured in the source file"}${doi ? `. doi:${clean(doi.textContent)}` : ""}`) });
      });
    }
    return blocks;
  }

  const plain = (b) => { const d = new DOMParser().parseFromString(b.html || "", "text/html"); return d.body.textContent; };
  function locate(blocks, x) {
    const p = x.place, same = blocks.find((b) => p && b.k === p.k);
    if (p?.t === "table") return (same?.t === "table" && same.id === p.id ? same : null) || blocks.find((b) => b.t === "table" && ((p.id && b.id === p.id) || bare(b.label) === bare(x.label)));
    const want = bare(p?.text).slice(0, 80), quote = bare(x.quotes[0]).slice(0, 60);
    if (want && same?.t === "p" && bare(plain(same)).startsWith(want)) return same;
    return blocks.find((b) => b.t === "p" && ((want && bare(plain(b)).startsWith(want)) || (quote.length > 12 && bare(plain(b)).includes(quote))));
  }

  async function paperText(key) {
    const d = await issue(key), pid = d.paper_id, arxiv = pid.startsWith("arXiv:"), site = arxiv ? "arXiv" : "PubMed Central";
    const closed = (reason) => ({ available: false, site, reason, locations: d.locations.map((x) => ({ ...x, status: "elsewhere" })) });
    if (arxiv) return closed("This paper is on arXiv. The flagged passage is quoted beside this; use the button there to open the same place on arXiv.");
    let blocks = [];
    try {
      const r = await fetch(EFETCH + pid.slice(3));
      if (!r.ok) throw new Error(r.status);
      const article = new DOMParser().parseFromString(await r.text(), "text/xml").querySelector("article");
      blocks = article ? blocksOf(article) : [];
    } catch { /* told below */ }
    if (!blocks.some((b) => b.t === "p")) return closed("PubMed Central did not send the paper's text just now. The flagged passage is quoted beside this; reload to try again, or use the button to open the same place on PubMed Central.");
    return { available: true, site, url: PMC(pid), blocks, locations: d.locations.map((x) => {
      const b = locate(blocks, x);
      return b ? { ...x, status: "located", block: b.k, section: b.section || x.section } : { ...x, status: "moved" };
    }) };
  }

  const answer = (p) => p.then((v) => ({ ok: true, status: 200, json: async () => v }), (e) => ({ ok: false, status: 404, json: async () => ({ error: e.message }) }));
  return {
    views: VIEW, method: "../method.html", csv: "../data/flagged_papers.csv",
    hide: ["source", "institution", "tier", "text"], titles: { date: "Checked on" },
    sub: "Places our software flagged for review. No flag is confirmed until a person reviews it, and some are wrong.",
    fetch: (url) => {
      const [path, qs] = url.split("?"), key = decodeURIComponent(path.split("/").slice(2).join("/"));
      return answer(path === "api/issues" ? issues(new URLSearchParams(qs)) : path.startsWith("api/issue/") ? issue(key) : paperText(key));
    },
  };
})();

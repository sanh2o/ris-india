"""The issues table, and the drill-down from a row to the named place inside the paper's own text."""
from __future__ import annotations

import gzip
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

MAIN_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIN_DIR / "src"))
sys.path.insert(0, str(MAIN_DIR / "explorer" / "api"))

from pipeline import build_issue_index, paper_text  # noqa: E402
from pipeline.match_descriptions import accept, relevant  # noqa: E402
from pipeline.paper_text import Paper, extract_mentions, mention_label  # noqa: E402
from pipeline.tracker_db import add_finding, connect_rw, init_db, upsert_paper  # noqa: E402
from server import create_server  # noqa: E402

JATS = """<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
<article-id pub-id-type="pmcid">PMC1</article-id><article-id pub-id-type="doi">10.1186/test</article-id>
<contrib-group><contrib><name><surname>Surnameson</surname></name></contrib></contrib-group>
<abstract><p>Short abstract.</p></abstract></article-meta></front>
<body><sec id="S1"><title>Methods</title><p>We did <italic>this</italic> &lt;script&gt;.</p></sec>
<sec id="S2"><title>Results</title><sec id="S3"><title>Cell migration</title><p>See <xref ref-type="fig" rid="F5">Fig. 5</xref>.</p></sec></sec></body>
<floats-group><fig id="F5"><label>Figure 5</label><caption><p>Migration assay.</p></caption><graphic xlink:href="x_HTML.jpg"/></fig></floats-group></article>"""
NOTICE = "Concerns were raised about this article. Figure 5A and B show overlapping panels. The migration assay images were reused."


def labels(text: str) -> list[str]:
    return [mention_label(m) for m in extract_mentions(text) if not m["elsewhere"]]


class TestLocator(unittest.TestCase):
    def test_reads_lists_ranges_and_panels(self):
        self.assertEqual(labels("results in Figs 3, 5–7, and 10. In Fig 3A, the panel"), ["Fig 3A", "Fig 5", "Fig 6", "Fig 7", "Fig 10"])
        self.assertEqual(labels("reported in Fig 1C and 1D and Table 2"), ["Fig 1CD", "Table 2"])
        self.assertEqual(labels("text in the Methods section was copied"), ["Methods section"])

    def test_ignores_general_wording_and_other_papers(self):
        self.assertEqual(labels("unreliable results and conclusions; peer review was compromised"), [])
        self.assertEqual(labels("a panel matches Figure 3 of another article and Figure 4 in [5]"), [])

    def test_ignores_other_documents_cleared_figures_and_conduct(self):
        self.assertEqual(labels("Panel B of Fig. 4 overlaps with panel B of Fig. 19 in [1]."), ["Fig 4"])
        self.assertEqual(labels("After this article [1] was published: Fig 4 of [1] and Fig 7A of [2] look alike."), ["Fig 4"])
        self.assertEqual(labels("It also appeared in Figure 4.3 in the thesis, and as Figure 14 in (Rao et al. 2018)."), [])
        self.assertEqual(labels("Data are available for Figs 1a and 2c, but are not available for Figs 3 and 4."), ["Fig 3", "Fig 4"])
        m = extract_mentions("The report found author Xyz intentionally altered Figure 6. Figure 6 shows repeated peaks.")[0]
        self.assertEqual(m["quotes"], ["Figure 6 shows repeated peaks."])

    def test_float_is_placed_in_the_section_that_cites_it(self):
        p = Paper(ET.fromstring(JATS))
        hit = p.locate({"kind": "figure", "num": "5"})
        self.assertEqual((hit["status"], hit["section"], hit["section_type"]), ("located", "Results › Cell migration", "Results"))
        self.assertTrue(hit["url"].endswith("/PMC1/#F5"))
        self.assertEqual(p.locate({"kind": "figure", "num": "9"})["status"], "not_in_text")
        dump = json.dumps(p.blocks)
        self.assertNotIn("Surnameson", dump)  # S1
        self.assertNotIn("<script>", dump)

    def test_ai_answers_are_kept_only_when_they_check_out(self):
        p = Paper(ET.fromstring(JATS))
        fig = next(b["k"] for b in p.blocks if b["t"] == "figure")
        good = {"id": fig, "quote": "The migration assay images were reused"}
        self.assertEqual(accept(json.dumps({"matches": [good]}), NOTICE, p)[0]["by"], "ai")
        for bad in ({**good, "id": "b999"}, {**good, "quote": "The western blot images were reused"}):
            self.assertEqual(accept(json.dumps({"matches": [bad]}), NOTICE, p), [])
        self.assertEqual(accept("not json", NOTICE, p), [])
        other = "The migration assay image was reused from Figure 5 of [2] here."
        self.assertEqual(accept(json.dumps({"matches": [{"id": fig, "quote": other}]}), other, p), [])
        self.assertEqual(relevant("The peer review process was compromised. The authors agree with the retraction of the images."), "")


class TestIssueTable(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        td = Path(self._td.name)
        (td / "PMC1.xml.gz").write_bytes(gzip.compress(JATS.encode()))
        for target, value in (("CACHE_DIR", td),):
            p = patch.object(paper_text, target, value)
            p.start()
            self.addCleanup(p.stop)
        db = td / "ris.db"
        init_db(db)
        conn = connect_rw(db)
        upsert_paper(conn, paper_id="p1", title="Screened paper", year=2024, state="CANDIDATE", findings_count=1)
        add_finding(conn, finding_id="f1", paper_id="p1", finding_type="image", detector_name="d", detector_version="0.1", tier="T1", location="Fig 5A")
        upsert_paper(conn, paper_id="p2", title="Clean paper", year=2023, state="NO_SIGNAL")
        upsert_paper(conn, paper_id="p3", doi="10.1/1", title="Found by both", year=2020, state="CANDIDATE", findings_count=1)
        add_finding(conn, finding_id="f3", paper_id="p3", finding_type="statistic", detector_name="d", detector_version="0.1", tier="T1", location="Table 1", source_context={"claim": "It does not add up."})
        conn.commit()
        conn.close()

        base = {"notice_doi": "", "pmid": "", "notice_pmid": "", "notice_pmcid": "", "journal": "J", "publisher": "P", "notice_date": "2024-01-02",
                "notice_type": "Retraction", "field_profile": "computer_science", "tier": "A", "institution": ["Inst"], "links": [], "notice_source": ""}
        recs = []
        for i, (title, notice, pmcid, reason) in enumerate([("Named figure", NOTICE, "PMC1", "Duplication of/in Image"), ("Whole paper", "", "", "Paper Mill")], 1):
            r = {**base, "record_id": str(i), "doi": f"10.1/{i}", "pmcid": pmcid, "title": title, "year": 2019 + i, "reasons": [reason],
                 "issue_types": build_issue_index.issue_types([reason]), "notice_text": notice}
            r["has_text"], r["locations"] = build_issue_index.locate_all(r, notice, {"left": 0, "usage": {}, "show": False})
            recs.append(r)
        with patch.object(build_issue_index, "ISSUES_DB", td / "issues.db"):
            build_issue_index.write_db(recs, {})
        self.srv = create_server(port=0, db_path=db, issues_db=td / "issues.db")
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self._td.cleanup()

    def get(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.srv.server_address[1]}{path}", timeout=5) as r:
            return json.loads(r.read())

    def titles(self, qs: str) -> list[str]:
        return [r["title"] for r in self.get(f"/api/issues?{qs}")["items"]]

    def test_table_to_the_named_figure_within_four_steps(self):
        steps = 1  # 1: click the row; the page requests these two and scrolls to the block
        row = self.get("/api/issues?view=notices&where=Results")["items"][0]
        self.assertEqual((row["title"], row["where"], row["where_section"]), ("Named figure", "Fig 5AB", "Results"))
        t = self.get("/api/text/" + urllib.parse.quote(row["key"], safe=""))
        loc = t["locations"][0]
        block = next(b for b in t["blocks"] if b["k"] == loc["block"])
        self.assertEqual((block["label"], block["section"]), ("Figure 5", "Results › Cell migration"))
        self.assertIn("Figure 5A and B", loc["quotes"][0])
        steps += 1  # 2: the link out to the same figure in the published copy
        self.assertTrue(loc["url"].endswith("#F5"))
        self.assertLessEqual(steps, 4)

    def test_filters_counts_and_sorting(self):
        self.assertEqual(self.titles("view=notices&where=Results"), ["Named figure"])
        self.assertEqual(self.titles("view=notices&issue=Paper+mill|Image+duplication+or+alteration&sort=title&order=asc"), ["Named figure", "Whole paper"])
        self.assertEqual(self.titles("view=analysed&title=paper&year_min=2023&sort=year&order=asc"), ["Clean paper", "Screened paper"])
        self.assertEqual(self.titles("view=notices&q=overlapping+panels"), ["Named figure"])
        self.assertEqual(self.titles("view=notices&sort=date&order=asc"), ["Named figure", "Whole paper"])
        facets = self.get("/api/issues?view=notices&issue=Paper+mill")["facets"]
        self.assertIn(["Image duplication or alteration", 1], facets["issue"])  # a column's own counts ignore its own filter
        self.assertEqual(facets["source"], [["Published notice", 1]])
        self.assertNotIn("institution", facets)  # S6: no institution tallies

    def test_found_by_others_and_by_us_never_mix(self):
        got = {v: set(self.titles(f"view={v}")) for v in ("notices", "analysed", "ours", "clean")}
        self.assertEqual(got["notices"], {"Named figure", "Whole paper"})
        self.assertEqual(got["analysed"], {"Screened paper", "Clean paper"})
        self.assertEqual((got["ours"], got["clean"]), ({"Screened paper"}, {"Clean paper"}))
        self.assertEqual(set(self.titles("")), got["ours"])  # the default view holds nothing found by others
        self.assertFalse(got["notices"] & got["analysed"])
        d = self.get("/api/issues?view=analysed")
        self.assertEqual({r["source"] for r in d["items"]}, {"Our check"})
        self.assertEqual(d["views"], {k: len(v) for k, v in got.items()})
        self.assertNotIn("Found by both", set().union(*got.values()))  # it already has a notice, so only the notice is listed
        notice = next(r for r in self.get("/api/issues?view=notices")["items"] if r["title"] == "Named figure")
        self.assertEqual(notice["also_ours"], "ris:p3")
        self.assertEqual(self.get("/api/issue/ris%3Ap3")["also_notice"], "rw:1")
        m = self.get("/api/method")
        self.assertEqual((m["screened"], m["flagged"], m["overlap"]), (2, 1, 1))
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/api/issues?view=nonsense")

    def test_degree_is_the_sum_shown_and_drives_filter_and_sort(self):
        rows = {r["title"]: r for v in ("notices", "ours", "clean") for r in self.get(f"/api/issues?view={v}")["items"]}
        # retraction 2 + content of the paper 2 + one type, one place 0
        self.assertEqual((rows["Named figure"]["degree"], rows["Named figure"]["points"]), ("Moderate", 4))
        self.assertEqual(rows["Whole paper"]["points"], 3)
        self.assertEqual(rows["Clean paper"]["degree"], "None")
        self.assertEqual(rows["Screened paper"]["degree"], "Low")  # nobody has reviewed it yet
        for r in rows.values():
            if r["degree_parts"]:
                self.assertEqual(sum(p[2] for p in r["degree_parts"]), r["points"])
        self.assertEqual(self.titles("view=notices&degree=Moderate&sort=degree"), ["Named figure", "Whole paper"])
        m = self.get("/api/method")
        self.assertEqual((m["notices"], m["screened"], m["papers_located"]), (2, 2, 1))
        self.assertEqual(sum(n for _, _, n in m["degrees"]), 2)

    def test_contributor_filters_are_refused(self):
        for qs in ("author=x", "sort=author"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.get(f"/api/issues?{qs}")
            self.assertEqual(ctx.exception.code, 400)

    def test_notices_never_enter_the_screening_funnel(self):
        self.assertEqual(self.get("/api/pulse")["funnel"]["sampled"], 3)


if __name__ == "__main__":
    unittest.main()

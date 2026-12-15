"""The project's own screen: detectors, the checks on AI answers, and a paper's way through the states."""
from __future__ import annotations

import datetime as dt
import gzip
import json
import sqlite3
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

MAIN = Path(__file__).resolve().parents[1]
for p in (str(MAIN / "src"), str(MAIN)):
    if p not in sys.path:
        sys.path.insert(0, p)

from detectors import count_percent, ratio_interval, retracted_reference, seeded_random, stats_recompute, text_overlap, tortured_phrases  # noqa: E402
from pipeline import ai_checks, arxiv_source, paper_text, priority, screen  # noqa: E402
from pipeline.validate_detectors import doc  # noqa: E402


def flags(detector, text="", **kw):
    return [f.claim for f in detector.run(doc(text, **kw))[0]]


class TestDetectors(unittest.TestCase):
    def test_statistics(self):
        self.assertTrue(flags(stats_recompute, "The groups differed (t(28) = 1.20, p = 0.01)."))
        for fine in ("t(28) = 2.10, p = 0.045", "t(28) = 1.80, p = 0.041", "F(2, 57) = 4.10, p < 0.05", "t(28) = 1.2, p = 0.01 × 10", "F(1, 20) = 0.5, p = 0.49"):
            self.assertFalse(flags(stats_recompute, f"The groups differed ({fine})."), fine)  # the second is one-tailed

    def test_counts(self):
        self.assertTrue(flags(count_percent, "Fever was seen in 26/28 cases (82%)."))
        self.assertFalse(flags(count_percent, "It raised Cmax (38.67%) and T1/2 (37.84%)."))  # a half-life
        self.assertFalse(flags(count_percent, "Fever was seen in 26/28 cases (92.8%)."))  # cut off, not rounded
        head = ["Item", "Group (n = 40), n (%)"]
        bad = [head] + [[f"row {i}", c] for i, c in enumerate(("17 (51.3)", "19 (57.9)", "10 (25.0)", "20 (50.0)", "30 (75.0)", "12 (30.0)"))]
        self.assertTrue(flags(count_percent, table=bad))
        of_all = [head] + [[f"row {i}", c] for i, c in enumerate(("17 (2.7)", "19 (3.1)", "10 (25.0)", "20 (50.0)", "30 (75.0)", "12 (30.0)"))]
        self.assertTrue(flags(count_percent, table=of_all))
        self.assertFalse(flags(count_percent, "We enrolled 3,390 respondents.", table=of_all))  # percentages of everyone, not of the column
        self.assertFalse(flags(count_percent, table=[head[:1] + ["Group (n = 40), mean (SD)"]] + bad[1:]))

    def test_ratios(self):
        self.assertTrue(flags(ratio_interval, "Women had higher odds (AOR: 1.6; 95% CI 1.1–1.3)."))
        self.assertTrue(flags(ratio_interval, "Smoking was linked to it (OR 1.50, 95% CI 0.60-3.75, p = 0.001)."))
        self.assertFalse(flags(ratio_interval, "Mortality was lower (RR 0.87, 95% CI 78-97)."))
        self.assertFalse(flags(ratio_interval, "Women had higher odds (OR 1.60, 95% CI 1.10-2.33, p = 0.014)."))

    def test_references_and_phrases(self):
        ref = {"t": "p", "k": "b1", "ref": "10.1/x", "html": "3. A study. doi:10.1/x"}
        paper = SimpleNamespace(blocks=[ref], published=dt.date(2022, 1, 1))
        self.assertTrue(retracted_reference.run(paper, {"10.1/x": dt.date(2019, 1, 1)})[0])
        self.assertFalse(retracted_reference.run(paper, {"10.1/x": dt.date(2021, 6, 1)})[0])  # could have been in press
        ref["html"] = "3. RETRACTED: A study."
        self.assertFalse(retracted_reference.run(paper, {"10.1/x": dt.date(2019, 1, 1)})[0])
        self.assertEqual(len(flags(tortured_phrases, "We used profound learning and an irregular woodland.")), 2)
        self.assertFalse(flags(tortured_phrases, "We used profound learning."))

    def test_shared_text(self):
        words = " ".join(f"w{i * 7919 % 10007}" for i in range(900))
        a, b = doc(words), doc("Something new. " + words)
        a.pmcid, a.doi, b.pmcid, b.doi = "PMC1", "10.1/a", "PMC2", "10.1/b"
        conn = sqlite3.connect(":memory:")
        self.assertFalse(text_overlap.run(a, conn, lambda i: a)[0])
        found = text_overlap.run(b, conn, lambda i: a)[0]
        self.assertEqual(found[0].evidence["shared_words"], 900)


class TestAIChecks(unittest.TestCase):
    ABSTRACT = "The response rate was 41.2% in the treated group overall."

    def mismatch(self, **change):
        paper = doc("The response rate was 47.9% in the treated group.")
        m = {"quantity": "response rate", "abstract_quote": self.ABSTRACT[:-1], "abstract_number": "41.2", "body_id": "b1", "body_quote": "The response rate was 47.9%", "body_number": "47.9", **change}
        return ai_checks.accept_mismatch({"mismatches": [m]}, self.ABSTRACT, {"b1": "The response rate was 47.9% in the treated group."}, paper)

    def test_mismatch_needs_verbatim_quotes_and_different_numbers(self):
        self.assertEqual(len(self.mismatch()), 1)
        self.assertFalse(self.mismatch(body_quote="The rate of response was 47.9%"))
        self.assertFalse(self.mismatch(abstract_number="47.9"))
        self.assertFalse(self.mismatch(body_id="b9"))
        paper = doc("The gap was 0.0739 mm wide.")
        m = {"quantity": "gap", "abstract_quote": "The gap was 73.9 µm wide", "abstract_number": "73.9", "body_id": "b1", "body_quote": "The gap was 0.0739 mm", "body_number": "0.0739"}
        self.assertFalse(ai_checks.accept_mismatch({"mismatches": [m]}, "The gap was 73.9 µm wide.", {"b1": "The gap was 0.0739 mm wide."}, paper))

    def test_second_look_needs_the_explanation_in_the_paper(self):
        paper = doc("The groups differed (t(28) = 1.20, p = 0.01). Reported values are for a subgroup of twelve.")
        f = stats_recompute.run(paper)[0]
        for quote, verdict in (("are for a subgroup of twelve", "explained"), ("these words are not there", "unclear")):
            budget = SimpleNamespace(ask=lambda *a, **k: {"checks": [{"flag": 1, "verdict": "explained", "quote": quote, "reason": "Subgroup."}]})
            self.assertEqual(ai_checks.second_look(paper, f, budget)[0]["verdict"], verdict)


ARTICLE = """<article article-type="research-article"><front><journal-meta><journal-title-group><journal-title>J Clinic</journal-title></journal-title-group></journal-meta>
<article-meta><article-id pub-id-type="doi">10.1/q</article-id><title-group><article-title>T</article-title></title-group>
<contrib-group><contrib><name><surname>Nameless</surname></name></contrib></contrib-group><aff><institution>Some University</institution>, Pune, India</aff>
<pub-date pub-type="epub"><year>2020</year></pub-date><abstract><p>A.</p></abstract></article-meta></front>
<body><sec><title>Results</title><p>{}</p></sec></body></article>"""


class TestRunner(unittest.TestCase):
    def test_states_rows_and_redo(self):
        with tempfile.TemporaryDirectory() as d, patch.object(paper_text, "CACHE_DIR", Path(d)):
            td = Path(d)
            for pid, text in (("PMC1", "It differed (t(28) = 1.20, p = 0.01)."), ("PMC2", "All was well.")):
                (td / f"{pid}.xml.gz").write_bytes(gzip.compress(ARTICLE.format(text).encode()))
            (td / "PMC3.xml.gz").write_bytes(gzip.compress(ARTICLE.format("x").replace("research-article", "retraction").encode()))
            go = lambda n=9: screen.run(n, 0, td / "r.db", td / "f.db", ["PMC1", "PMC2", "PMC3"], quiet=True)
            self.assertEqual(dict(go()), {"flagged": 1, "no_signal": 1, "not_screened": 1})
            c = sqlite3.connect(td / "r.db")
            self.assertEqual(dict(c.execute("SELECT paper_id, state FROM papers")), {"PMC1": "CANDIDATE", "PMC2": "NO_SIGNAL", "PMC3": "NOT_SCREENED:unsupported_field"})
            self.assertEqual(c.execute("SELECT institution_name, field_profile, tier FROM papers WHERE paper_id='PMC1'").fetchone(), ("Some University", "clinical_pharmacy", "Development"))
            ctx = json.loads(c.execute("SELECT source_context_json FROM findings").fetchone()[0])
            self.assertEqual((ctx["section_type"], ctx["second_look"]), ("Results", None))
            self.assertNotIn("Nameless", "".join(c.iterdump()))  # S1
            self.assertEqual(sum(go().values()), 0)  # nothing new to do
            with patch.dict(screen.VERSIONS, {"stats_recompute": "9"}):
                c.execute("UPDATE papers SET state='HUMAN_REVIEWED' WHERE paper_id='PMC1'")
                c.commit()
                self.assertEqual(dict(go()), {"no_signal": 1})  # a paper a person has reviewed is left alone


class TestSources(unittest.TestCase):
    PAGE = ('<html><body><article class="ltx_document"><div class="ltx_authors">Jane Roe</div><div class="ltx_abstract"><p class="ltx_p">Short summary.</p></div>'
            '<section id="S1" class="ltx_section"><h2 class="ltx_title">1 Results</h2>' + '<p class="ltx_p">The groups differed (t(28) = 1.20, p = 0.01), see <a href="#S1.T1">Table 1</a>.</p>' * 5 +
            '<figure id="S1.T1" class="ltx_table"><figcaption><span class="ltx_tag">Table 1: </span>Counts</figcaption><table><tr><th>Item</th><td>5</td></tr></table></figure></section>'
            '<ul><li class="ltx_bibitem">A. Writer, A study, <a href="https://doi.org/10.1/abc">doi:10.1000/abc</a></li></ul></article></body></html>')
    META = {"id": "arXiv:2401.00001", "doi": "10.48550/arxiv.2401.00001", "title": "A title", "affiliations": ["IIT Bombay, India"], "subjects": ["Optics (physics.optics)"]}

    def test_arxiv_page_becomes_a_paper(self):
        paper = paper_text.Paper(arxiv_source.to_jats(self.PAGE, self.META), self.META["id"])
        self.assertTrue(paper.has_text)
        self.assertEqual([b["label"] for b in paper.blocks if b["t"] == "table"], ["Table 1"])
        self.assertTrue(stats_recompute.run(paper)[0])
        self.assertNotIn("Roe", json.dumps(paper.blocks))  # S1: no author names
        self.assertNotIn("Writer", json.dumps(paper.blocks))
        self.assertIsNone(arxiv_source.to_jats("<html><body><article class='ltx_document'><p>Only a stub.</p></article></body></html>", self.META))
        self.assertIn("arxiv.org/html/2401.00001", paper_text.paper_url(self.META["id"]))

    def test_order_of_work(self):
        idx = {"journals": [["Low", 1.0], ["High", 9.0], ["Unranked", None]], "papers": {"PMC1": 0, "PMC2": 2, "PMC3": 1, "PMC4": 0}}
        with patch.object(screen, "frame", lambda: {"order": ["PMC1", "PMC2", "PMC3", "PMC4"]}), patch.object(screen.journal_impact, "load", lambda: idx):
            with patch.object(priority, "load", dict):
                self.assertEqual(screen.queue(), ["PMC3", "PMC1", "PMC4", "PMC2"])
            with patch.object(priority, "load", lambda: {"PMC4": 80, "PMC1": 60}):
                self.assertEqual(screen.queue()[:2], ["PMC4", "PMC1"])


@unittest.skipUnless(find_spec("numpy"), "needs numpy")
class TestRandomNumbers(unittest.TestCase):
    def test_sequences_are_the_real_ones(self):
        for got, known in ((seeded_random.r_normal(42, 3), (1.370958, -0.564698, 0.363128)), (seeded_random.r_uniform(42, 2), (0.914806, 0.937075)), (seeded_random.python_uniform(42, 1), (0.639427,))):
            for x, y in zip(got, known):
                self.assertAlmostEqual(x, y, places=5)

    def test_match(self):
        column = lambda z: [["Sample", "Weight"]] + [[str(i), f"{50 + 8 * v:.2f}"] for i, v in enumerate(z)]
        self.assertIn("All 14 values in a row in column Weight equal the R rnorm sequence for seed 123", flags(seeded_random, table=column(seeded_random.r_normal(123, 14)))[0])
        self.assertFalse(flags(seeded_random, table=column(seeded_random.r_normal(87654321, 14))))  # a seed that is not tried
        self.assertFalse(flags(seeded_random, "We simulated 14 samples.", table=column(seeded_random.r_normal(123, 14))))


class TestAbstractCheckSkipsUselessCalls(unittest.TestCase):
    def test_no_call_when_every_abstract_number_is_in_the_body(self):
        asked = []
        budget = SimpleNamespace(ask=lambda *a, **k: asked.append(a) or {"mismatches": []})

        def paper(abstract):
            p = doc("Mean age was 42.5 years; 61.3% were women and 128 patients finished.")
            p.blocks.insert(0, {"t": "p", "k": "b0", "html": abstract, "section_type": "Abstract"})
            return p

        self.assertEqual(ai_checks.number_mismatch(paper("Age 42.5 years, 61.3% women, 128 finished."), budget), [])
        self.assertEqual(asked, [])
        ai_checks.number_mismatch(paper("Age 42.5 years, 63.1% women, 128 finished."), budget)  # 63.1 is nowhere else
        self.assertEqual(len(asked), 1)


class TestLadder(unittest.TestCase):
    def test_priority(self):
        w = priority.ladder()["priority"]
        self.assertEqual(sum(w.values()), 100)
        self.assertEqual(priority.combine(1, 1, True, 1, w), 100)
        self.assertGreater(priority.combine(.5, .5, True, 1, w), priority.combine(.5, .5, False, 1, w))

    def test_ai_goes_to_flagged_papers_then_highest_priority(self):
        with tempfile.TemporaryDirectory() as d, patch.object(priority, "load", lambda: {"PMC1": 90, "PMC2": 10, "PMC3": 50}):
            s = screen.Screen(Path(d) / "r.db", Path(d) / "f.db")
            for pid, n in (("PMC1", 0), ("PMC2", 1)):
                screen.upsert_paper(s.db, paper_id=pid, tier=screen.TIER, state="CANDIDATE" if n else "NO_SIGNAL", findings_count=n, detectors_run=["count_percent"])
            again = s.choose_for_ai(["PMC3"], [], screen.AI_PICK_USD * 2.5)
            self.assertEqual((s.ai_ids, again), ({"PMC1", "PMC2"}, ["PMC1", "PMC2"]))
            s.db.close()
            s.prints.close()


class TestSecondReader(unittest.TestCase):
    """Answers from the second reader (second_reader.py) are used only for the identical prompt, and say who read."""

    def paper(self):
        p = doc("Mean age was 42.5 years; 61.3% were women and 128 patients finished.")
        p.blocks.insert(0, {"t": "p", "k": "b0", "html": "Age 42.5 years, 63.1% women, 128 finished.", "section_type": "Abstract"})
        p.pmcid = "PMC9"
        return p

    def test_answer_used_only_for_the_same_prompt(self):
        p = self.paper()
        abstract, body, text = ai_checks.mismatch_input(p)
        key = next(k for k, v in body.items() if "61.3" in v)
        answer = {"mismatches": [{"quantity": "share of women", "abstract_quote": "Age 42.5 years, 63.1% women", "abstract_number": "63.1",
                                  "body_id": key, "body_quote": "61.3% were women", "body_number": "61.3"}]}
        user = f"ABSTRACT\n{abstract}\n\nRESULTS AND TABLES\n{text}"
        asked = []
        budget = SimpleNamespace(ask=lambda *a, **k: asked.append(a) or {"mismatches": []})
        with tempfile.TemporaryDirectory() as d, patch.object(ai_checks, "READER_DIR", Path(d)):
            (Path(d) / "PMC9.json").write_text(json.dumps({"model": "claude-haiku-5-5", "digest": ai_checks.prompt_digest(ai_checks.MISMATCH, user), "answer": answer}))
            found = ai_checks.number_mismatch(p, budget)
            self.assertEqual((len(found), found[0].evidence["reader"], asked), (1, "claude-haiku-5-5", []))
            (Path(d) / "PMC9.json").write_text(json.dumps({"model": "claude-haiku-5-5", "digest": "other text", "answer": answer}))
            self.assertEqual(ai_checks.number_mismatch(p, budget), [])
            self.assertEqual(len(asked), 1)  # a stale answer is ignored and the usual reader is asked

    def test_answered_papers_are_taken_at_no_cost(self):
        with tempfile.TemporaryDirectory() as d, patch.object(priority, "load", lambda: {"PMC1": 90, "PMC2": 10, "PMC3": 50}), \
                patch.object(ai_checks, "READER_DIR", Path(d)):
            (Path(d) / "PMC2.json").write_text("{}")
            s = screen.Screen(Path(d) / "r.db", Path(d) / "f.db")
            for pid in ("PMC1", "PMC2", "PMC3"):
                screen.upsert_paper(s.db, paper_id=pid, tier=screen.TIER, state="NO_SIGNAL", findings_count=0, detectors_run=["count_percent"])
            again = s.choose_for_ai([], [], screen.AI_PICK_USD * 1.5)  # money for one paper
            self.assertEqual((s.ai_ids, again), ({"PMC1", "PMC2"}, ["PMC1", "PMC2"]))
            s.db.close()
            s.prints.close()


if __name__ == "__main__":
    unittest.main()

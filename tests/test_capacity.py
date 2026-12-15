import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from pipeline import capacity


class TestCapacity(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(capacity.tranche(150, 999, 1, 40), 6000)
        self.assertEqual(capacity.tranche(150, 1000, 1, 40), 4000)
        self.assertEqual(capacity.tranche(150, 0, 15, 40), 4000)
        self.assertEqual(capacity.tranche(119, 0, 1, 40), 2000)
        self.assertEqual(capacity.tranche(150, 4100, 1, 40), 2000)
        self.assertEqual(capacity.tranche(150, 8000, 1, 40), 0)
        self.assertEqual(capacity.tranche(110, 0, 1, 40), 0)
        self.assertEqual(capacity.tranche(150, 0, 1, 5), 0)

    def test_workers(self):
        with patch.object(capacity.os, 'cpu_count', return_value=12):
            for load, mem, expected in [(0, 40, 8), (6, 40, 4), (15, 40, 2), (0, 9, 2)]:
                with patch.object(capacity, 'room', return_value=(load, mem)):
                    self.assertEqual(capacity.workers(8), expected)

    def test_lag(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d)/'main.db', Path(d)/'assets.db'
            with sqlite3.connect(a) as db:
                db.executescript("""create table papers(paper_id text, state text);
                insert into papers values ('PMC1','CANDIDATE'),('PMC2','NO_SIGNAL'),
                ('PMC3','NOT_SCREENED:no_oa'),('arXiv:12','CANDIDATE'),('PMC5','NO_SIGNAL'),
                ('PMC6','NO_SIGNAL'),('PMC7','NO_SIGNAL');""")
            with sqlite3.connect(b) as db:
                db.executescript("""create table papers(pid text, state text);
                insert into papers values ('PMC1','uploaded'),('PMC2','absent'),
                ('PMC5','packed'),('PMC6','staged');""")
            self.assertEqual(capacity.archive_lag(a,b), 3)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'The live runner uses fork on Linux')
    def test_mixed_batch_finishes_after_pool_release(self):
        import gzip
        from pipeline import screen, paper_text
        doc = b'<article article-type="research-article"><front><article-meta><title-group><article-title>Test</article-title></title-group></article-meta></front><body><p>A sentence.</p></body></article>'
        extra = {'id':'arXiv:2401.00001', 'doi':'10.48550/arxiv.2401.00001'}
        with tempfile.TemporaryDirectory() as d, patch.object(paper_text, 'CACHE_DIR', Path(d)), \
                patch.object(screen.arxiv_source, 'frame', return_value=[extra]), \
                patch.object(screen, 'collect'), patch.object(screen.priority, 'load', return_value={}):
            for pid in ('PMC1', extra['id']):
                paper_text.cache_path(pid).write_bytes(gzip.compress(doc))
            totals = screen.run(1, 0, Path(d)/'main.db', Path(d)/'prints.db',
                                ['PMC1'], quiet=True, arxiv=1, workers=1)
            self.assertEqual(sum(totals.values()), 2)
            self.assertFalse(totals['error'] or totals['fetch_failed'])
            with sqlite3.connect(Path(d)/'main.db') as db:
                self.assertEqual(db.execute('select count(*) from papers').fetchone()[0], 2)

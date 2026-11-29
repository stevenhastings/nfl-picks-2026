import tempfile, unittest
from pathlib import Path
import platform_core as core
import research_cycle as lab

class ResearchTests(unittest.TestCase):
    def test_registry_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with core.initialize_database(root/"picks.sqlite") as c:
                lab.initialize(c)
                lab.initialize(c)
                self.assertEqual(c.execute("SELECT count(*) FROM research_challengers").fetchone()[0],2)
                p=root/"source.csv";p.write_text("sample")
                lab.archive(c,p,"https://example.org/data")
                lab.archive(c,p,"https://example.org/data")
                self.assertEqual(c.execute("SELECT count(*) FROM research_sources").fetchone()[0],1)
                self.assertEqual(lab.compare(c)["shrink_10"]["challenger"]["games"],0)
                lab.register_forecasts(c,{"snapshot_id":"s","games":[{"game_id":"g","home_win_probability":.8}]})
                self.assertAlmostEqual(c.execute("SELECT probability FROM research_predictions WHERE name='shrink_10'").fetchone()[0],.77)
    def test_dashboard_escapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"research.html"
            lab.dashboard({"challengers":{},"refresh":"<script>"},p)
            self.assertIn("&lt;script&gt;",p.read_text(encoding="utf-8"))

if __name__=="__main__": unittest.main()

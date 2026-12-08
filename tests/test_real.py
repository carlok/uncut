"""End to end on real footage: six shots cut from a live-action film, an original cut and a messed-up re-export.

Skipped unless UNCUT_REAL_SOURCE points at tears_of_steel_720p.mov (see make_real.py for where to get it).
Needs ffmpeg and ImageMagick; takes about a minute.

    UNCUT_REAL_SOURCE=/path/to/tears_of_steel_720p.mov python -m unittest tests.test_real
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from uncut import core  # noqa: E402

SOURCE = os.environ.get("UNCUT_REAL_SOURCE")


@unittest.skipUnless(SOURCE and os.path.exists(SOURCE), "set UNCUT_REAL_SOURCE to tears_of_steel_720p.mov")
class RealFootage(unittest.TestCase):
    def test_both_cuts_are_traced(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, f"{HERE}/make_real.py", SOURCE, d], check=True, capture_output=True)
            rushes = sorted(f"{d}/rushes/{f}" for f in os.listdir(f"{d}/rushes"))
            for video, truth_file in (("v1.mp4", "truth_v1.json"), ("v2.mkv", "truth_v2.json")):
                e = core.analyze(f"{d}/{video}", rushes)
                with open(f"{d}/{truth_file}", encoding="utf-8") as fh:
                    truth = json.load(fh)
                matched = [s for s in e["segments"] if s["kind"] == "matched"]
                self.assertEqual(len(matched), len(truth), video)
                self.assertEqual(len(e["segments"]) - len(matched), 1, "the title card is the only unmatched part")
                for t, seg in zip(truth, matched):
                    self.assertEqual(os.path.basename(seg["rush"]), t["rush"], video)
                    self.assertAlmostEqual(seg["src_in"], t["src_in"], delta=0.1, msg=video)
                    self.assertAlmostEqual(seg["src_out"], t["src_in"] + t["dur"], delta=0.1, msg=video)
                    self.assertAlmostEqual(seg["speed"], t["speed"], delta=0.05 * t["speed"], msg=video)
                    self.assertAlmostEqual(seg["final_in"], t["final_in"], delta=0.1, msg=video)
                    if t["speed"] != 1:
                        self.assertAlmostEqual(seg["src_in"], t["src_in"], delta=0.04, msg=video)
                        # all come back exact except the 2x clip of the degraded export: its pixels favour 1.987x
                        if (video, t["speed"]) != ("v2.mkv", 2.0):
                            self.assertEqual(seg["speed"], t["speed"], video)
                if video == "v2.mkv":  # heavily compressed, so some segments score under 0.9; none may be "low"
                    core.render(e, f"{d}/rebuilt.mp4", d, lambda *_: None)
                    verdicts = [r["verdict"] for r in core.verify(e, f"{d}/rebuilt.mp4")]
                    self.assertNotIn("low", verdicts)


if __name__ == "__main__":
    unittest.main()

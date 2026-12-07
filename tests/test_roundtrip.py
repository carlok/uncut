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


class RoundTrip(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, f"{HERE}/make_demo.py", d], check=True)
            truth = json.load(open(f"{d}/truth.json", encoding="utf-8"))
            edit_path = f"{d}/edit.json"
            subprocess.run([sys.executable, "-m", "uncut", "analyze", f"{d}/final.mkv",
                            *[f"{d}/{n}.mp4" for n in "ABC"], "-o", edit_path], cwd=ROOT, check=True,
                           capture_output=True)
            edit = json.load(open(edit_path, encoding="utf-8"))
            segs = edit["segments"]
            self.assertEqual(len(segs), len(truth), [(s["final_in"], s["kind"]) for s in segs])
            for s, t in zip(segs, truth):
                self.assertAlmostEqual(s["final_in"], t["final_in"], delta=0.08)
                if t["rush"] is None:
                    self.assertEqual(s["kind"], "unmatched")
                else:
                    self.assertEqual(os.path.basename(s["rush"]), t["rush"])
                    self.assertAlmostEqual(s["src_in"], t["src_in"], delta=0.1)
                    self.assertEqual(s["speed"], t["speed"])  # the retimed clip must come back as exactly 2x
                    self.assertAlmostEqual(s["src_out"] - s["src_in"], s["speed"] * (s["final_out"] - s["final_in"]),
                                           delta=0.01)
            self.assertTrue(any(c.get("rush") for c in edit["subtitles"]))
            # the command above ran with several ffmpeg processes at once; one at a time must give the same edit
            self.assertEqual(core.analyze(f"{d}/final.mkv", [f"{d}/{n}.mp4" for n in "ABC"], jobs=1), edit)
            out = f"{d}/rebuilt.mp4"
            subprocess.run([sys.executable, "-m", "uncut", "render", edit_path, "-o", out], cwd=ROOT,
                           check=True, capture_output=True)
            p = subprocess.run([sys.executable, "-m", "uncut", "verify", edit_path, out], cwd=ROOT,
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout)


if __name__ == "__main__":
    unittest.main()

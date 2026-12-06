import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)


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
                    self.assertAlmostEqual(s["speed"], t["speed"], delta=0.1)
            self.assertTrue(any(c.get("rush") for c in edit["subtitles"]))
            out = f"{d}/rebuilt.mp4"
            subprocess.run([sys.executable, "-m", "uncut", "render", edit_path, "-o", out], cwd=ROOT,
                           check=True, capture_output=True)
            p = subprocess.run([sys.executable, "-m", "uncut", "verify", edit_path, out], cwd=ROOT,
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stdout)


if __name__ == "__main__":
    unittest.main()

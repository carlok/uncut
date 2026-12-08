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
            self.assertEqual(sorted(edit["rush_info"]), sorted(edit["rushes"]))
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
            names = sorted(edit["rushes"])
            for name, change in (("3 frames late", 3 / edit["final"]["fps"]), ("2 s late", 2.0), ("other rush", None)):
                wrong = json.loads(json.dumps(edit))
                for s in wrong["segments"]:
                    if s["kind"] != "matched":
                        continue
                    if change is None:
                        s["rush"] = names[(names.index(s["rush"]) + 1) % len(names)]
                    else:
                        s["src_in"], s["src_out"] = s["src_in"] + change, s["src_out"] + change
                core.render(wrong, out, d, lambda *_: None)
                got = {r["segment"]: r["verdict"] for r in core.verify(wrong, out) if r["kind"] == "matched"}
                with self.subTest(wrong=name):
                    if change is None:
                        self.assertEqual(set(got.values()), {"low"}, got)
                    else:  # not every segment shows it (see HANDOFF), but the edit as a whole must not pass
                        self.assertIn("low", got.values(), got)


class Timecode(unittest.TestCase):
    def test_the_start_timecode_written_by_ffmpeg_is_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            for name, rate, tc in (("a.mov", "25", "10:00:00:00"), ("b.mp4", "30000/1001", "01:00:00;00"),
                                   ("c.mkv", "30000/1001", "01:00:00;00"), ("d.mp4", "25", None)):
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s=160x90:r={rate}:d=1",
                                *(["-timecode", tc] if tc else []), f"{d}/{name}"], check=True)
                with self.subTest(name=name):
                    self.assertEqual(core.probe(f"{d}/{name}")["timecode"], tc)


if __name__ == "__main__":
    unittest.main()

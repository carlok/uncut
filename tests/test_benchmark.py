"""End to end on the hard benchmark: degraded export with captions, watermark, drops, trims, a swap and a jump cut."""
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


class Benchmark(unittest.TestCase):
    def trace(self, d, seed, log=lambda *_: None):
        """Build the benchmark with R5's pattern `seed`, analyze both exports, check every segment against the plan."""
        subprocess.run([sys.executable, f"{HERE}/make_benchmark.py", d, str(seed)], check=True, capture_output=True)
        rushes = [f"{d}/rushes/R{i}.mp4" for i in range(1, 6)]
        e1 = core.analyze(f"{d}/v1.mp4", rushes)
        e2 = core.analyze(f"{d}/v2.mkv", rushes, log=log)
        for e, truth_file in ((e1, "truth_v1.json"), (e2, "truth_v2.json")):
            with open(f"{d}/{truth_file}", encoding="utf-8") as f:
                truth = json.load(f)
            self.assertEqual(len(e["segments"]), len(truth))
            for t in truth:
                seg = max((s for s in e["segments"] if s["kind"] == "matched"
                           and os.path.basename(s["rush"]) == t["rush"]),
                          key=lambda s: min(t["src_in"] + t["dur"], s["src_out"]) - max(t["src_in"], s["src_in"]))
                self.assertAlmostEqual(seg["src_in"], t["src_in"], delta=0.1)
                self.assertAlmostEqual(seg["src_out"], t["src_in"] + t["dur"], delta=0.1)
        return e1, e2

    def rebuild(self, d, e2):
        """Render v2 from the rushes and return the SSIM of each segment against the export."""
        with open(f"{d}/e2.json", "w", encoding="utf-8") as f:
            json.dump(e2, f)
        out = f"{d}/rebuilt.mp4"
        subprocess.run([sys.executable, "-m", "uncut", "render", f"{d}/e2.json", "-o", out], cwd=ROOT,
                       check=True, capture_output=True)
        return out, core.verify(e2, out)

    def test_r5_seed_2_stays_on_the_right_stretch(self):
        # R5 is a zooming Sierpinski carpet, self-similar. With seed 2 the 32x18 fingerprint alone put the last clip
        # (R5 17.5-19.0) on R5 9.6-11.1; check_sources has to move it back (HANDOFF 1c).
        with tempfile.TemporaryDirectory() as d:
            lines = []
            _, e2 = self.trace(d, 2, lines.append)
            self.assertTrue(any("fits better than" in ln for ln in lines), "the source check did not move any run")
            _, v = self.rebuild(d, e2)
            self.assertTrue(all(x["ssim"] > 0.9 for x in v), v)

    def test_v2_is_traced_and_diffed(self):
        with tempfile.TemporaryDirectory() as d:
            e1, e2 = self.trace(d, 1)
            ops = [(o["op"], o.get("v1")) for o in core.diff(e1, e2)]
            self.assertEqual(sorted(v for op, v in ops if op == "dropped"), [3, 8])
            self.assertIn(("trimmed", 2), ops)
            self.assertIn(("trimmed", 6), ops)
            self.assertIn(("moved", 4), ops)
            self.assertTrue(any(op == "jump-cut" for op, _ in ops))
            # the subtitle track of v2 is mapped back onto source footage
            self.assertTrue(any(c.get("rush") for c in e2["subtitles"]))
            # rebuild v2 from the rushes and compare with the export
            _, v = self.rebuild(d, e2)
            edl = core.to_edl(e2)
            self.assertEqual(sum(1 for ln in edl.splitlines() if ln[:3].isdigit()), len(e2["segments"]))
            self.assertIn("00:00:01:24 00:00:06:00 00:00:00:00 00:00:04:01", edl)  # first event, 25 fps timecode
            otio = core.to_otio(e2)
            self.assertEqual(len(otio["tracks"]["children"][0]["children"]), len(e2["segments"]))
            self.assertTrue(all(x["ssim"] > 0.9 for x in v), v)


if __name__ == "__main__":
    unittest.main()

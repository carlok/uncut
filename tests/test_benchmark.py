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
    def test_v2_is_traced_and_diffed(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run([sys.executable, f"{HERE}/make_benchmark.py", d], check=True, capture_output=True)
            rushes = [f"{d}/rushes/R{i}.mp4" for i in range(1, 6)]
            e1 = core.analyze(f"{d}/v1.mp4", rushes)
            e2 = core.analyze(f"{d}/v2.mkv", rushes)
            for e, truth_file in ((e1, "truth_v1.json"), (e2, "truth_v2.json")):
                truth = json.load(open(f"{d}/{truth_file}", encoding="utf-8"))
                self.assertEqual(len(e["segments"]), len(truth))
                for t in truth:
                    seg = max((s for s in e["segments"] if s["kind"] == "matched"
                               and os.path.basename(s["rush"]) == t["rush"]),
                              key=lambda s: min(t["src_in"] + t["dur"], s["src_out"]) - max(t["src_in"], s["src_in"]))
                    self.assertAlmostEqual(seg["src_in"], t["src_in"], delta=0.1)
                    self.assertAlmostEqual(seg["src_out"], t["src_in"] + t["dur"], delta=0.1)
            ops = [(o["op"], o.get("v1")) for o in core.diff(e1, e2)]
            self.assertEqual(sorted(v for op, v in ops if op == "dropped"), [3, 8])
            self.assertIn(("trimmed", 2), ops)
            self.assertIn(("trimmed", 6), ops)
            self.assertIn(("moved", 4), ops)
            self.assertTrue(any(op == "jump-cut" for op, _ in ops))
            # the subtitle track of v2 is mapped back onto source footage
            self.assertTrue(any(c.get("rush") for c in e2["subtitles"]))
            # rebuild v2 from the rushes and compare with the export
            json.dump(e2, open(f"{d}/e2.json", "w", encoding="utf-8"))
            out = f"{d}/rebuilt.mp4"
            subprocess.run([sys.executable, "-m", "uncut", "render", f"{d}/e2.json", "-o", out], cwd=ROOT,
                           check=True, capture_output=True)
            edl = core.to_edl(e2)
            self.assertEqual(sum(1 for ln in edl.splitlines() if ln[:3].isdigit()), len(e2["segments"]))
            self.assertIn("00:00:01:24 00:00:06:00 00:00:00:00 00:00:04:01", edl)  # first event, 25 fps timecode
            otio = core.to_otio(e2)
            self.assertEqual(len(otio["tracks"]["children"][0]["children"]), len(e2["segments"]))
            v = core.verify(e2, out)
            self.assertTrue(all(x["ssim"] > 0.9 for x in v), v)


if __name__ == "__main__":
    unittest.main()

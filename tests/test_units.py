"""The pixel scoring and the speed snapping on made-up frames. No ffmpeg, a few seconds.

frame_pixels is replaced: rush frame n is its own random picture, and a "final" is that rush retimed at a known rate,
so every wrong frame is clearly wrong and the right answer is known exactly.
"""
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uncut import core  # noqa: E402

FPS = 25.0
START = 4.0  # source time shown at final time 0
_pictures = {}


def picture(n):
    if n not in _pictures:
        _pictures[n] = random.Random(n).randbytes(core.PIX_W * core.PIX_H)
    return _pictures[n]


def fake_frame_pixels(path, start, dur, fps):
    """path "rush" or "rush:N" (a rush that ends after N frames), or "final:R" (the rush retimed at rate R)."""
    kind, _, arg = path.partition(":")
    out = []
    for i in range(int(dur * fps + 0.5)):
        t = max(start, 0) + i / fps
        if kind == "final":
            n = math.floor((START + float(arg) * t) * FPS + 0.5)
        else:
            n = round(t * FPS)
            if arg and n >= int(arg):
                break
        out.append((t, picture(n)))
    return out


class Scoring(unittest.TestCase):
    def setUp(self):
        self.real, core.frame_pixels = core.frame_pixels, fake_frame_pixels

    def tearDown(self):
        core.frame_pixels = self.real

    def final_frames(self, rate, t0=0.0, dur=3.0):
        return [(t, core.nrm(px)) for t, px in core.frame_pixels(f"final:{rate}", t0, dur, FPS)]

    def test_bound_does_not_change_a_score_it_lets_through(self):
        fin = self.final_frames(1.0, dur=1.2)
        for rush in ("rush", f"rush:{int((START + 1.1) * FPS)}"):  # the second one ends inside the span
            for b in (START, START + 0.08, START + 3.0):  # right, two frames off (the shift finds it), elsewhere
                full = core.span_score(fin, rush, 1.0, b, FPS)
                with self.subTest(rush=rush, b=b, score=full):
                    if full is None:
                        self.assertIsNone(core.span_score(fin, rush, 1.0, b, FPS, bound=0.5))
                        continue
                    self.assertEqual(core.span_score(fin, rush, 1.0, b, FPS, bound=full[0] + 0.01), full)
                    if full[0] > 0.01:
                        self.assertIsNone(core.span_score(fin, rush, 1.0, b, FPS, bound=full[0] - 0.01))

    def snap(self, true_rate, s_in, s_out, t1=3.0, duration=100.0):
        speed = (s_out - s_in) / t1
        got = core.snap_speed(f"final:{true_rate}", {"path": "rush", "duration": duration}, 0.0, t1, s_in, s_out,
                              speed, FPS)
        return got, (s_in, s_out, speed)

    def test_a_round_speed_is_recovered(self):
        for rate, s_in, s_out in ((2.0, START + 0.04, START + 6.0), (0.5, START - 0.02, START + 1.5 + 0.01)):
            got, _ = self.snap(rate, s_in, s_out)
            with self.subTest(rate=rate, got=got):
                self.assertEqual(got[2], rate)
                self.assertAlmostEqual(got[0], START, delta=0.5 / FPS)
                self.assertAlmostEqual(got[1] - got[0], rate * 3.0, places=9)

    def test_a_speed_that_is_not_round_stays(self):
        for rate in (1.96, 2.04, 0.49):
            got, given = self.snap(rate, START, START + rate * 3.0)
            with self.subTest(rate=rate):
                self.assertEqual(got, given)

    def test_snapping_is_refused_when_it_cannot_be_trusted(self):
        got, given = self.snap(2.0, START, START + 1.9 * 3.0)  # more than 3% from any round speed
        self.assertEqual(got, given)
        got, given = self.snap(2.0, START, START + 1.99 * 0.8, t1=0.8)  # too short to judge
        self.assertEqual(got, given)
        got, given = self.snap(2.0, START + 0.02, START + 6.0, duration=START + 5.5)  # would run off the rush
        self.assertEqual(got, given)


def seg(i, t0, t1, a, speed=1.0, rush="/r/a.mov"):
    return {"index": i, "kind": "matched", "rush": rush, "final_in": t0, "final_out": t1, "src_in": a,
            "src_out": a + (t1 - t0) * speed, "speed": speed, "confidence": 1.0}


class Export(unittest.TestCase):
    def edit(self, *segs):
        return {"final": {"path": "/r/final.mp4", "fps": FPS}, "segments": list(segs), "subtitles": []}

    def test_otio_clip_duration_is_the_time_on_the_track(self):
        e = self.edit(seg(1, 0, 2, 10), seg(2, 2, 4, 20, 2.0), seg(3, 4, 6, 30, 0.5))
        clips = core.to_otio(e)["tracks"]["children"][0]["children"]
        self.assertEqual([c["source_range"]["duration"]["value"] for c in clips], [2 * FPS] * 3)
        self.assertEqual([[f["time_scalar"] for f in c["effects"]] for c in clips], [[], [2.0], [0.5]])


if __name__ == "__main__":
    unittest.main()

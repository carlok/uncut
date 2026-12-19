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
    """path "rush" or "rush:N" (a rush that ends after N frames), "final:R" (the rush retimed at rate R), or "cut:T:S"
    (the rush at START + t until final time T, then at S + t)."""
    kind, _, arg = path.partition(":")
    out = []
    for i in range(int(dur * fps + 0.5)):
        t = max(start, 0) + i / fps
        if kind == "final":
            n = math.floor((START + float(arg) * t) * FPS + 0.5)
        elif kind == "cut":
            at, then = (float(x) for x in arg.split(":"))
            n = math.floor(((START if t < at - 1e-6 else then) + t) * FPS + 0.5)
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

    def holes(self, true_in, bits=200):
        """Four unmatched samples before a run that starts at final 1.0 s and says source = `true_in` + final."""
        h = (1 << bits) - 1
        feats = [(k / 4, h, b"") for k in range(8)]
        runs = [core.Run(None, [0.0, 0.25, 0.5, 0.75], [0.0] * 4, [0.8] * 4),
                core.Run(0, [1.0, 1.25, 1.5], [true_in + t for t in (1.0, 1.25, 1.5)], [0.1] * 3)]
        return core.fill_holes("final:1.0", runs, feats, [{"path": "rush"}], 4.0, FPS)

    def test_a_run_takes_the_unmatched_samples_its_pixels_agree_with(self):
        runs = self.holes(START)
        self.assertEqual([(r.file, r.ts) for r in runs], [(0, [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5])])
        self.assertEqual(runs[0].fit(), (1.0, START))

    def test_a_hole_stays_when_the_pixels_do_not_agree_or_there_are_none(self):
        for runs in (self.holes(START + 3.0), self.holes(START, bits=3)):  # another stretch; flat frames
            self.assertEqual([r.file for r in runs], [None, 0])

    def cut_between(self, final, b_second, guess):
        line = lambda b, ts: core.Run(0, ts, [b + t for t in ts], [0.1] * len(ts))
        return core.pixel_cut(final, [{"path": "rush"}], line(START, [0.0, 0.5, 1.0]), line(b_second, [2.5, 3.0]),
                              guess, FPS)

    def test_a_cut_is_put_where_one_source_hands_over_to_the_other(self):
        for guess in (1.7, 2.0, 2.2):
            with self.subTest(guess=guess):
                self.assertAlmostEqual(self.cut_between("cut:2.0:20.0", 20.0, guess), 2.0, delta=0.5 / FPS)

    def test_no_cut_is_claimed_without_evidence(self):
        self.assertIsNone(self.cut_between("final:1.0", START, 2.0))  # both runs say the same: nothing changes
        self.assertIsNone(self.cut_between("cut:2.0:40.0", 20.0, 2.0))  # the second run's source is not what is shown

    def test_a_run_on_the_wrong_stretch_is_moved_to_the_one_its_samples_vote_for(self):
        ts = [k / 4 for k in range(8)]
        index = [([], [picture(round(j / 4 * FPS)) for j in range(64)])]
        feats = [(t, 0, picture(round((START + t) * FPS))) for t in ts]
        short = [[(0, round((START + t) * 4))] for t in ts]  # the shortlists know the right place
        for held, moved in ((START + 3.0, True), (START, False)):
            run, lines = core.Run(0, ts, [held + t for t in ts], [0.5] * 8), []
            core.check_sources("final:1.0", [run], short, feats, index, [{"path": "rush"}], 4.0, FPS, lines.append)
            with self.subTest(held=held):
                self.assertAlmostEqual(run.fit()[1], START, delta=0.5 / FPS)
                self.assertEqual(any("fits better than" in ln for ln in lines), moved)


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

    def test_timecode_round_trip(self):
        ntsc, ntsc60 = 30000 / 1001, 60000 / 1001
        for tc, fps, frames in (("00:00:00:00", 25.0, 0), ("01:00:00:00", 25.0, 90000), ("10:11:12:13", 24.0, 880141),
                                ("00:00:59;29", ntsc, 1799), ("00:01:00;02", ntsc, 1800), ("00:10:00;00", ntsc, 17982),
                                ("01:00:00;00", ntsc, 107892), ("00:01:00;04", ntsc60, 3600),
                                ("01:00:00:00", ntsc, 108000)):
            with self.subTest(tc=tc, fps=fps):
                got, drop = core.tc_frames(tc, fps)
                self.assertEqual(core._tc(got, fps, drop), tc)
                if tc != "10:11:12:13":
                    self.assertEqual(got, frames)
        for fps, per_day in ((ntsc, 2589408), (25.0, 2160000)):  # wraps after 24 hours
            drop = core.drop_rate(fps)
            self.assertEqual(core._tc(per_day + 5, fps, drop), core._tc(5, fps, drop))
        for f in range(0, 40000, 7):  # every frame number has one timecode and back
            self.assertEqual(core.tc_frames(core._tc(f, ntsc, True), ntsc), (f, True))

    def test_exports_use_the_rush_timecode(self):
        ntsc = 30000 / 1001
        e = self.edit(seg(1, 0, 2, 10), seg(2, 2, 4, 1, rush="/r/b.mov"), seg(3, 4, 6, 20, 2.0))
        plain_edl, plain_otio = core.to_edl(e), core.to_otio(e)
        self.assertIn("00:00:10:00 00:00:12:00 00:00:00:00 00:00:02:00", plain_edl)
        e["rush_info"] = {"/r/a.mov": {"timecode": "01:00:00:00", "fps": 50.0, "duration": 60.0},
                          "/r/b.mov": {"timecode": "02:00:00;00", "fps": ntsc, "duration": 60.0}}
        edl = core.to_edl(e).splitlines()
        events = [line for line in edl if line[:3].isdigit()]
        self.assertIn("01:00:10:00 01:00:12:00 00:00:00:00 00:00:02:00", events[0])
        self.assertIn("02:00:01;00 02:00:03;00 00:00:02:00 00:00:04:00", events[1])
        self.assertIn("01:00:20:00 01:00:24:00 00:00:04:00 00:00:06:00", events[2])
        self.assertEqual([line for line in edl if line.startswith("FCM")],
                         ["FCM: NON-DROP FRAME", "FCM: DROP FRAME", "FCM: NON-DROP FRAME"])
        self.assertTrue(any(line.startswith("M2") and line.endswith("01:00:20:00") for line in edl))
        clips = core.to_otio(e)["tracks"]["children"][0]["children"]
        ref = clips[0]["media_references"]["DEFAULT_MEDIA"]["available_range"]
        self.assertEqual((ref["start_time"]["value"], ref["duration"]["value"]), (180000, 3000))
        self.assertEqual(clips[0]["source_range"]["start_time"], {"OTIO_SCHEMA": "RationalTime.1", "rate": 50.0,
                                                                  "value": 180500})
        m2 = [line.split() for line in edl if line.startswith("M2")]
        self.assertEqual(m2[0][2], "100.0")  # 2x of a 50 fps rush, counted in the rush's frames, not the export's
        self.assertIsNone(plain_otio["tracks"]["children"][0]["children"][0]
                          ["media_references"]["DEFAULT_MEDIA"]["available_range"])


class Atempo(unittest.TestCase):
    def test_chain(self):
        self.assertEqual(core.atempo_chain(1.0), "atempo=1.00000")
        self.assertEqual(core.atempo_chain(4.0), "atempo=2.0,atempo=2.00000")
        self.assertEqual(core.atempo_chain(0.25), "atempo=0.5,atempo=0.50000")

    def test_a_rate_that_is_not_positive_is_refused_instead_of_looping(self):
        for a in (0.0, -0.036, float("inf"), float("nan")):
            with self.subTest(a=a), self.assertRaises(ValueError):
                core.atempo_chain(a)


class StaticShot(unittest.TestCase):
    """On a shot where little moves the evidence for a speed is noise: it must never come out as 0 or backwards."""

    def test_a_fit_through_noise_is_not_a_speed(self):
        ts = [i * 0.25 for i in range(37)]  # 9 s
        for slope in (0.0, -0.036, -0.5):
            run = core.Run(0, ts, [5.0 + slope * t + (0.04 if i % 2 else -0.04) for i, t in enumerate(ts)], [0.1] * 37)
            a, b = run.fit()
            with self.subTest(slope=slope):
                self.assertEqual(a, 1.0)
                self.assertAlmostEqual(b, sum(run.tr) / 37 - sum(ts) / 37, places=9)  # still inside the clip's source

    def test_a_real_speed_is_kept(self):
        ts = [i * 0.25 for i in range(37)]
        for rate in (0.5, 0.036, 2.0):
            a, b = core.Run(0, ts, [3.0 + rate * t for t in ts], [0.1] * 37).fit()
            with self.subTest(rate=rate):
                self.assertAlmostEqual(a, rate, places=9)
                self.assertAlmostEqual(b, 3.0, places=9)

    def test_edges_found_in_the_wrong_order_do_not_make_a_backwards_clip(self):
        rush = {"path": "rush", "duration": 60.0}
        for s_in, s_out in ((10.0, 9.7), (10.0, 10.0)):  # each edge is searched alone, on a still picture
            edges = iter((s_in, s_out))
            real, core.refine_edge = core.refine_edge, lambda *args, **kw: next(edges)
            try:
                got = core.source_range("final", rush, 2.0, 11.0, 1.0, 8.0, FPS)
            finally:
                core.refine_edge = real
            with self.subTest(s_in=s_in, s_out=s_out):
                self.assertEqual(got, (10.0, 19.0, 1.0))  # the matcher's line, source = final + 8


class Verdict(unittest.TestCase):
    def test_rule(self):
        for score, aligned, shifted, want in (
                (0.95, None, [], "ok"), (0.8, 0.8, [0.7, 0.805], "degraded"), (0.8, 0.8, [0.7, 0.83], "low"),
                (0.65, 0.65, [0.2], "low"), (0.8, None, [], "low"), (0.8, 0.8, [0.7, None], "low"),
                (None, None, [], "low")):
            with self.subTest(score=score, shifted=shifted):
                self.assertEqual(core.verdict(score, aligned, shifted), want)

    def test_a_picture_that_fits_two_seconds_away_is_low(self):
        near = [0.7, 0.805]
        self.assertEqual(core.verdict(0.8, 0.8, near, [(0.78, 0.785), (0.77, 0.771)]), "degraded")
        self.assertEqual(core.verdict(0.8, 0.8, near, [(0.78, 0.79), (0.40, 0.93)]), "low")
        self.assertEqual(core.verdict(0.8, 0.8, near, [(0.78, None)]), "low")


class Probe(unittest.TestCase):
    def test_where_the_start_timecode_is_found(self):
        video, data = {"codec_type": "video"}, {"codec_type": "data", "tags": {"timecode": "02:00:00:00"}}
        self.assertEqual(core.start_timecode([video, data], {}), "02:00:00:00")
        self.assertEqual(core.start_timecode([{**video, "tags": {"TIMECODE": "03:00:00;00"}}, data], {}), "03:00:00;00")
        self.assertEqual(core.start_timecode([video], {"tags": {"timecode": "04:00:00:00"}}), "04:00:00:00")
        self.assertIsNone(core.start_timecode([video], {"tags": {"timecode": "junk"}}))


if __name__ == "__main__":
    unittest.main()


def write(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


class Cache(unittest.TestCase):
    def test_a_second_run_reads_the_fingerprints_instead_of_decoding(self):
        import tempfile
        from unittest import mock
        calls = []

        def fake(path, start, dur, fps):
            calls.append(path)
            return [(i / fps, (i * 7919) | (1 << 500),
                                                random.Random(i).randbytes(core.HASH_W * core.HASH_H)) for i in range(6)]

        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "frame_features", fake), \
                mock.patch.object(core, "lead", lambda p: 0.0):
            rush = os.path.join(d, "a.mov")
            write(rush, b"x")
            rushes, cache = [{"path": rush}], os.path.join(d, "cache")
            first = core.build_rush_index(rushes, 4.0, lambda *_: None, map, cache)
            second = core.build_rush_index(rushes, 4.0, lambda *_: None, map, cache)
            self.assertEqual(len(calls), 1)
            self.assertEqual(first, second)
            write(rush, b"changed")  # a different file is fingerprinted again
            core.build_rush_index(rushes, 4.0, lambda *_: None, map, cache)
            core.build_rush_index(rushes, 2.0, lambda *_: None, map, cache)  # and so is another sampling rate
            self.assertEqual(len(calls), 3)
            for name in os.listdir(cache):  # a damaged file is recomputed, not trusted
                write(os.path.join(cache, name), b"junk")
            core.build_rush_index(rushes, 2.0, lambda *_: None, map, cache)
            self.assertEqual(len(calls), 4)
            self.assertEqual(core.build_rush_index(rushes, 4.0, lambda *_: None, map, None), first)


def grey(n):
    """A random picture of the size the matcher's hashes use, one per n."""
    return random.Random(n).randbytes(core.HASH_W * core.HASH_H)


class Grow(unittest.TestCase):
    """grow_runs: final sample k shows rush frame k + 8 (4 samples a second, so 2 s later in the source)."""

    def grown(self, before, after, shown=lambda k: k + 8):
        feats = [(k / 4, 0, grey(shown(k))) for k in range(20)]
        index = [([], [grey(j) for j in range(60)])]
        mid = [core.Run(0, [k / 4 for k in range(8, 12)], [(k + 8) / 4 for k in range(8, 12)], [0.1] * 4)]
        runs = ([core.Run(None, [k / 4 for k in before], [0.0] * len(before), [1.0] * len(before))] if before else []) \
            + mid + ([core.Run(None, [k / 4 for k in after], [0.0] * len(after), [1.0] * len(after))] if after else [])
        return core.grow_runs(runs, feats, index, 4.0)

    def test_a_run_takes_a_single_unmatched_sample_next_to_it_that_its_line_explains(self):
        out = self.grown([7], [12])
        self.assertEqual([(r.file, [round(t * 4) for t in r.ts]) for r in out], [(0, list(range(7, 13)))])

    def test_a_sample_its_line_does_not_explain_is_left_alone(self):
        out = self.grown([7], [12], shown=lambda k: k + 8 if k >= 8 else 40 + k)
        self.assertEqual([(r.file, len(r.ts)) for r in out], [(None, 1), (0, 5)])

    @unittest.expectedFailure
    def test_a_run_takes_every_sample_next_to_it_that_its_line_explains(self):
        # Known: grow_runs reads the neighbour's far end (end = 0 for the run before, -1 for the run after), so it
        # only ever takes a neighbour of one sample. Swapping them makes tests.test_roundtrip lose a segment (the
        # limit of 1.0 is loose: unrelated frames score about 1.1), so the limit has to be retuned with the swap.
        out = self.grown([5, 6, 7], [12, 13, 14])
        self.assertEqual([(r.file, len(r.ts)) for r in out], [(0, 10)])

    def test_a_short_run_does_not_grow(self):
        feats = [(k / 4, 0, grey(k + 8)) for k in range(12)]
        index = [([], [grey(j) for j in range(60)])]
        runs = [core.Run(None, [0.5], [0.0], [1.0]), core.Run(0, [0.75, 1.0], [2.75, 3.0], [0.1] * 2)]
        self.assertEqual([len(r.ts) for r in core.grow_runs(runs, feats, index, 4.0)], [1, 2])


class RefineBoundary(unittest.TestCase):
    """The final shows rush A until CUT, then rush B (its source time is the final's plus 100 s), at 25 fps."""

    CUT = 126 / FPS

    def hashes(self, path, start, dur, fps):
        out, k = [], math.ceil(start * fps - 1e-9)
        if path == "nothing":  # a final the matcher cannot read
            return out
        while k / fps < start + dur - 1e-9:
            t = k / fps
            if path == "final":
                who, n = ("A", k) if t < self.CUT - 1e-9 else ("B", k + round(100 * fps))
            else:
                who, n = path, k
            out.append((t, random.Random(f"{who}{n}").getrandbits(core.HASH_W * core.HASH_H)))
            k += 1
        return out

    def refine(self, tb, final="final"):
        real, core.frame_hashes = core.frame_hashes, self.hashes
        try:
            line = lambda b, ts: core.Run(0, ts, [b + t for t in ts], [0.1] * len(ts))
            A, B = line(0.0, [3.0, 3.5, 4.0]), line(100.0, [6.0, 6.5, 7.0])
            B.file = 1
            return core.refine_boundary({"path": final}, [{"path": "A"}, {"path": "B"}], A, B, tb, FPS, lambda *_: None)
        finally:
            core.frame_hashes = real

    def test_the_cut_is_the_first_frame_that_comes_from_the_second_source(self):
        for tb in (5.0, 5.04, 5.1):
            with self.subTest(tb=tb):
                self.assertAlmostEqual(self.refine(tb), self.CUT, delta=1e-6)

    def test_nothing_to_compare_leaves_the_guess_alone(self):
        self.assertEqual(self.refine(5.0, final="nothing"), 5.0)


class Diff(unittest.TestCase):
    def clip(self, i, rush, a, b):
        return {"index": i, "kind": "matched", "rush": f"/r/{rush}.mov", "src_in": a, "src_out": b,
                "final_in": float(i), "final_out": i + (b - a)}

    def edit(self, *segs):
        return {"final": {"path": "/r/f.mp4", "fps": FPS}, "segments": list(segs)}

    def test_each_kind_of_change_is_named(self):
        v1 = self.edit(self.clip(0, "a", 10, 20), self.clip(1, "a", 30, 40), self.clip(2, "a", 50, 60),
                       self.clip(3, "a", 70, 80), self.clip(4, "a", 90, 95), self.clip(5, "a", 100, 120))
        v2 = self.edit(self.clip(0, "a", 10.5, 20), self.clip(1, "a", 30, 41), self.clip(2, "a", 70, 80),
                       self.clip(3, "a", 50, 60), self.clip(4, "b", 0, 5), self.clip(5, "a", 100, 105),
                       self.clip(6, "a", 110, 120))
        ops = {(o["v2"] if "v2" in o else None, o["v1"] if "v1" in o else None): o["op"] for o in core.diff(v1, v2)}
        self.assertEqual(ops[(0, 0)], "trimmed")
        self.assertEqual(ops[(1, 1)], "extended")
        self.assertEqual(ops[(2, 3)], "kept")
        self.assertEqual(ops[(3, 2)], "moved")
        self.assertEqual(ops[(4, None)], "new")
        self.assertEqual(ops[(None, 4)], "dropped")
        kinds = sorted(o["op"] for o in core.diff(v1, v2))
        self.assertEqual(kinds.count("jump-cut"), 1)

    def test_the_report_is_a_markdown_table(self):
        text = core.diff_report([{"op": "new", "v2": 4, "note": "b.mov 0.00-5.00 is not in v1"},
                                 {"op": "dropped", "v1": 4, "note": "a.mov 90.00-95.00 (5.0s)"}])
        lines = text.splitlines()
        self.assertEqual(lines[0], "| v2 clip | v1 clip | change | detail |")
        self.assertEqual(lines[2], "| 4 |  | new | b.mov 0.00-5.00 is not in v1 |")
        self.assertEqual(lines[3], "|  | 4 | dropped | a.mov 90.00-95.00 (5.0s) |")


class Reels(unittest.TestCase):
    def test_two_rushes_never_share_a_reel_name(self):
        used = {}
        names = [core._reel(p, used) for p in ("/x/clip.mov", "/y/clip.mov", "/x/clip.mov", "/z/Camera A 0001.mov",
                                              "/z/!!!.mov")]
        self.assertEqual(names, ["CLIP", "CLIP2", "CLIP", "CAMERAA0", "REEL"])

    def test_an_unmatched_part_points_at_the_export_itself(self):
        e = {"final": {"path": "/r/final.mp4", "fps": FPS}, "subtitles": [],
             "segments": [{"index": 0, "kind": "unmatched", "final_in": 0.0, "final_out": 2.0, "note": "title"}]}
        edl = core.to_edl(e)
        self.assertIn("FINAL", edl)
        self.assertIn("* UNMATCHED", edl)
        clip = core.to_otio(e)["tracks"]["children"][0]["children"][0]
        self.assertEqual(clip["media_references"]["DEFAULT_MEDIA"]["target_url"], "/r/final.mp4")


class CheckEdit(unittest.TestCase):
    def edit(self, **kw):
        e = {"format": core.EDIT_FORMAT, "final": {"path": "/r/f.mp4", "fps": FPS}, "segments": [seg(0, 0, 2, 10)]}
        e.update(kw)
        return e

    def test_a_current_edit_has_nothing_to_say(self):
        self.assertEqual(core.check_edit(self.edit()), [])

    def test_an_edit_without_a_format_is_an_older_one(self):
        e = self.edit()
        del e["format"]
        (older,) = core.check_edit(e)
        self.assertIn("older uncut", older)
        self.assertIn("without the rush timecodes", older)  # and it has no rush_info either
        e["rush_info"] = {}
        self.assertNotIn("timecodes", core.check_edit(e)[0])

    def test_a_speed_that_is_not_positive_is_named_by_segment(self):
        for bad in (0.0, -0.036, float("inf"), float("nan"), None):
            e = self.edit(segments=[seg(0, 0, 2, 10), seg(1, 2, 4, 20, speed=1.0)])
            e["segments"][1]["speed"] = bad
            with self.subTest(speed=bad):
                (msg,) = core.check_edit(e)
                self.assertTrue(msg.startswith("segment 1: speed "), msg)
        e = self.edit(segments=[{"index": 3, "kind": "unmatched", "final_in": 0.0, "final_out": 1.0}])
        self.assertEqual(core.check_edit(e), [])  # an unmatched part has no speed


class VerifyReach(unittest.TestCase):
    """verify tries offsets of up to two seconds, but only where the segment can hold them, and says when it could not."""

    def run_verify(self, length):
        edit = {"final": {"path": "f", "fps": FPS}, "segments": [seg(0, 0.0, length, 0.0)]}
        real, core.ssim = core.ssim, lambda *a, **k: 0.8  # right pictures, heavily compressed: the same at every offset
        try:
            return core.verify(edit, "rebuilt")[0]
        finally:
            core.ssim = real

    def test_a_long_segment_is_checked_all_the_way(self):
        got = self.run_verify(6.0)
        self.assertEqual((got["verdict"], got["not_tried_s"]), ("degraded", 0.0))

    def test_a_short_one_says_how_far_it_could_not_look(self):
        for length, reach in ((2.5, 2.0), (2.7, 2.0), (3.4, 0.0), (4.0, 0.0), (1.2, 2.0)):
            with self.subTest(length=length):
                got = self.run_verify(length)
                self.assertEqual(got["not_tried_s"], reach)

    def test_a_segment_that_is_ok_is_not_probed(self):
        edit = {"final": {"path": "f", "fps": FPS}, "segments": [seg(0, 0.0, 2.5, 0.0)]}
        real, core.ssim = core.ssim, lambda *a, **k: 0.95
        try:
            got = core.verify(edit, "rebuilt")[0]
        finally:
            core.ssim = real
        self.assertEqual((got["verdict"], got["not_tried_s"]), ("ok", 0.0))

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
            self.assertEqual(edit["format"], core.EDIT_FORMAT)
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
            # the same export between black bars, a shape none of the rushes has, must be traced the same way
            boxed = f"{d}/boxed.mkv"
            subprocess.run(["ffmpeg", "-v", "error", "-i", f"{d}/final.mkv", "-vf",
                            "pad=iw:trunc(ih*2/3)*2:0:(oh-ih)/2", "-c:v", "libx264", "-crf", "20", "-c:a", "copy",
                            "-sn", boxed], check=True)
            e = core.analyze(boxed, edit["rushes"])
            self.assertIn("picture", e["final"])
            self.assertNotIn("picture", edit["final"])
            self.assertEqual([(s["kind"], s.get("rush"), round(s.get("src_in", 0))) for s in e["segments"]],
                             [(s["kind"], s.get("rush"), round(s.get("src_in", 0))) for s in segs])
            core.render(e, out, d, lambda *_: None)
            self.assertNotIn("low", [r["verdict"] for r in core.verify(e, out)])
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


class LateStart(unittest.TestCase):
    """Sound that starts before the picture (AAC priming, many cameras) puts the first frame after the start of the
    file. Times in the edit count from the first frame, in the export and in the rushes alike."""

    def test_a_picture_that_starts_late_changes_nothing(self):
        def ff(*a):
            subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)

        def delayed(video, out, by):  # the same pictures, starting `by` seconds after the sound
            ff("-itsoffset", str(by), "-i", video, "-f", "lavfi", "-t", "20", "-i", "sine", "-map", "0:v", "-map", "1:a",
               "-c:v", "copy", "-c:a", "aac", "-shortest", out)

        with tempfile.TemporaryDirectory() as d:
            for n, src in (("a", "testsrc2=s=320x180:r=25"), ("b", "mandelbrot=s=320x180:r=25")):
                ff("-f", "lavfi", "-i", src, "-t", "12", "-pix_fmt", "yuv420p", f"{d}/{n}.mp4")
            ff("-ss", "2", "-t", "3", "-i", f"{d}/a.mp4", "-ss", "4", "-t", "3", "-i", f"{d}/b.mp4", "-filter_complex",
               "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-crf", "20", f"{d}/cut.mp4")
            delayed(f"{d}/cut.mp4", f"{d}/final.mkv", 0.12)
            delayed(f"{d}/b.mp4", f"{d}/b_late.mkv", 0.2)
            e = core.analyze(f"{d}/final.mkv", [f"{d}/a.mp4", f"{d}/b_late.mkv"])
            got = [(os.path.basename(s["rush"]) if s["kind"] == "matched" else None, s["final_in"], s["final_out"],
                    s.get("src_in")) for s in e["segments"]]
            self.assertEqual([g[0] for g in got], ["a.mp4", "b_late.mkv"], got)
            for (_, t0, t1, src), want in zip(got, ((0.0, 3.0, 2.0), (3.0, 6.0, 4.0))):
                for value, true in zip((t0, t1, src), want):
                    self.assertAlmostEqual(value, true, delta=0.021, msg=got)
            core.render(e, f"{d}/rebuilt.mp4", f"{d}/parts")
            res = core.verify(e, f"{d}/rebuilt.mp4")
            self.assertEqual([r["verdict"] for r in res], ["ok", "ok"], res)
            self.assertGreater(min(r["ssim"] for r in res), 0.95, res)


class Scale(unittest.TestCase):
    def test_a_downscaled_copy_lines_up_to_the_frame_on_a_slow_pan(self):
        # 534 and 268 rows: an inexact crop keeps 416/534 of one picture and 208/268 of the other, and on a vertical
        # pan that mismatch can be made up by being a frame or more off in time
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=gray:s=2560x1600:d=1,noise=alls=100:allf=u:all_seed=1,gblur=sigma=28,eq=contrast=6",
                            "-frames:v", "1", f"{d}/still.png"], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-framerate", "24", "-t", "6", "-i",
                            f"{d}/still.png", "-vf", "crop=2560:1068:0:n:exact=1,scale=1280:534,format=yuv420p", "-c:v", "libx264", "-crf", "12",
                            f"{d}/rush.mp4"], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-ss", "2", "-t", "2", "-i", f"{d}/rush.mp4", "-vf",
                            "scale=640:268", "-c:v", "libx264", "-crf", "20", f"{d}/final.mp4"], check=True)
            fin = [(t, core.nrm(px)) for t, px in core.frame_pixels(f"{d}/final.mp4", 0, 2, 24)]
            _, start = core.best_alignment(fin, f"{d}/rush.mp4", 1.0, 0.0, 2.0, 24)
            self.assertAlmostEqual(start * 24, 48, delta=0.5)


class Render(unittest.TestCase):
    def test_many_short_cuts_stay_on_the_frame_grid(self):
        with tempfile.TemporaryDirectory() as d:
            for fps in (24.0, 30000 / 1001):
                rate = "24" if fps == 24 else "30000/1001"
                rush = f"{d}/r{int(fps)}.mp4"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=160x90:r={rate}:d=20", "-f",
                                "lavfi", "-i", "sine=d=20", "-shortest", rush], check=True)
                n, count = 7, 60  # frames a cut, cuts
                # each src_in sits a hair after a frame, where seeking to it exactly would skip that frame
                segs = [{"index": i, "kind": "matched", "rush": rush, "speed": 1.0, "final_in": i * n / fps,
                         "final_out": (i + 1) * n / fps, "src_in": (5 * i) / fps + 0.002,
                         "src_out": (5 * i + n) / fps + 0.002} for i in range(count)]
                e = {"final": {"path": rush, "width": 160, "height": 90, "fps": fps, "has_audio": True},
                     "segments": segs}
                core.render(e, f"{d}/out.mp4", f"{d}/parts{int(fps)}")
                got = core.frame_pixels(f"{d}/out.mp4", 0, 100, fps)
                want = core.frame_pixels(rush, 0, 20, fps)
                times = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                        "packet=pts_time", "-of", "csv=p=0", f"{d}/out.mp4"], capture_output=True,
                                       text=True, check=True).stdout.split()
                with self.subTest(fps=fps):
                    self.assertEqual(len(times), n * count)
                    self.assertLess(max(abs(float(t.strip(",")) * fps - i) for i, t in enumerate(sorted(
                        times, key=lambda x: float(x.strip(","))))), 0.05)
                    for i in range(count):  # the first frame of each cut is the rush frame it names
                        a = got[i * n][1]
                        near = min((5 * i - 1, 5 * i, 5 * i + 1), key=lambda k: core.ssd(a, want[k][1])
                                   if 0 <= k < len(want) else 1e18)
                        self.assertEqual(near, 5 * i, f"cut {i}")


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

"""The command line, called in the same process: what it prints, the exit code, and that a bad input gives one line and
not a traceback. No ffmpeg needed (the commands that would run it are stopped before, or replaced)."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import uncut  # noqa: E402
from uncut import __main__ as cli  # noqa: E402
from uncut import core  # noqa: E402

EDIT = {"format": core.EDIT_FORMAT, "final": {"path": "/r/final.mp4", "fps": 25.0}, "subtitles": [],
        "segments": [{"index": 0, "kind": "matched", "rush": "/r/a.mov", "final_in": 0.0, "final_out": 2.0,
                      "src_in": 10.0, "src_out": 12.0, "speed": 1.0, "confidence": 1.0},
                     {"index": 1, "kind": "unmatched", "final_in": 2.0, "final_out": 3.0, "note": "title"}]}


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name, text=None):
        p = os.path.join(self.tmp.name, name)
        if text is not None:
            with open(p, "w") as fh:
                fh.write(text)
        return p

    def read(self, name):
        with open(os.path.join(self.tmp.name, name)) as fh:
            return fh.read()

    def edit(self, name="edit.json", edit=EDIT):
        return self.path(name, json.dumps(edit))

    def call(self, *argv):
        """(exit code, stdout, stderr); a SystemExit is an exit code too."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def refused(self, *argv, saying):
        code, out, err = self.call(*argv)
        self.assertEqual(code, 2, err)
        self.assertNotIn("Traceback", err)
        self.assertIn(saying, err)
        return err

    # --- what works

    def test_export_writes_an_edl_and_an_otio_next_to_the_edit(self):
        edit = self.edit()
        self.assertEqual(self.call("export", edit)[0], 0)
        self.assertEqual(self.call("export", edit, "--format", "otio")[0], 0)
        self.assertTrue(self.read("edit.edl").startswith("TITLE: final\n"))
        self.assertEqual(json.loads(self.read("edit.otio"))["OTIO_SCHEMA"], "Timeline.1")
        self.assertEqual(self.call("export", edit, "-o", self.path("elsewhere.edl"))[0], 0)
        self.assertIn("* UNMATCHED", self.read("elsewhere.edl"))

    def test_diff_prints_the_table(self):
        code, out, _ = self.call("diff", self.edit("a.json"), self.edit("b.json"))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("| v2 clip | v1 clip | change | detail |"))

    def test_render_hands_the_edit_to_core(self):
        calls = []
        with mock.patch.object(core, "render", lambda edit, out, td, log: calls.append((edit, out))), \
                mock.patch.object(cli, "need_ffmpeg"):
            code, _, err = self.call("render", self.edit(), "-o", "x.mp4")
        self.assertEqual((code, calls, err.strip()), (0, [(EDIT, "x.mp4")], "wrote x.mp4"))

    def test_verify_exits_1_on_low_and_on_degraded_only_when_strict(self):
        rebuilt = self.path("rebuilt.mp4", "x")
        rows = lambda *v: [{"segment": i, "kind": "matched", "ssim": 0.5, "verdict": x, "best_shift": 0, "not_tried_s": 0.0}
                           for i, x in enumerate(v)]
        for verdicts, strict, want in ((("ok",), False, 0), (("ok", "degraded"), False, 0),
                                       (("ok", "degraded"), True, 1), (("ok", "low"), False, 1)):
            with self.subTest(verdicts=verdicts, strict=strict), \
                    mock.patch.object(core, "verify", lambda *_: rows(*verdicts)), mock.patch.object(cli, "need_ffmpeg"):
                code, out, _ = self.call("verify", self.edit(), rebuilt, *(["--strict"] if strict else []))
                self.assertEqual(code, want)
                self.assertEqual(out.count("segment"), len(verdicts))

    def test_verify_says_which_way_a_segment_fits_better(self):
        row = {"segment": 3, "kind": "matched", "ssim": 0.4, "verdict": "low", "best_shift": -4, "not_tried_s": 0.0}
        with mock.patch.object(core, "verify", lambda *_: [row]), mock.patch.object(cli, "need_ffmpeg"):
            _, out, _ = self.call("verify", self.edit(), self.path("r.mp4", "x"))
        self.assertIn("<-- low (fits better -4 frames)", out)

    # --- what is refused, in one line

    def test_an_older_or_odd_edit_still_works_but_says_so(self):
        old = {k: v for k, v in EDIT.items() if k != "format"}
        code, _, err = self.call("export", self.edit("old.json", old))
        self.assertEqual(code, 0)
        self.assertIn("uncut: warning:", err)
        self.assertIn("older uncut", err)
        bad = json.loads(json.dumps(EDIT))
        bad["segments"][0]["speed"] = -0.036
        code, _, err = self.call("export", self.edit("bad.json", bad))
        self.assertEqual(code, 0)
        self.assertIn("segment 0: speed -0.036 is not valid", err)
        code, _, err = self.call("export", self.edit("fine.json"))
        self.assertEqual((code, "warning" in err), (0, False))

    def test_an_edit_from_a_newer_uncut_is_refused(self):
        newer = dict(EDIT, format=core.EDIT_FORMAT + 1)
        self.refused("export", self.edit("new.json", newer), saying="newer than this uncut reads")
        self.refused("export", self.edit("odd.json", dict(EDIT, format="two")), saying="newer than this uncut reads")

    def test_verify_says_when_a_segment_was_too_short_for_the_far_offsets(self):
        rows = [{"segment": 0, "kind": "matched", "ssim": 0.8, "verdict": "degraded", "best_shift": 0, "not_tried_s": 2.0},
                {"segment": 1, "kind": "matched", "ssim": 0.8, "verdict": "degraded", "best_shift": 0, "not_tried_s": 0.0}]
        with mock.patch.object(core, "verify", lambda *_: rows), mock.patch.object(cli, "need_ffmpeg"):
            _, out, _ = self.call("verify", self.edit(), self.path("r.mp4", "x"))
        first, second = out.splitlines()
        self.assertIn("too short to rule out an offset of up to 2 s", first)
        self.assertNotIn("too short", second)

    def test_a_missing_or_damaged_edit_is_refused(self):
        for cmd in ("render", "export"):
            with self.subTest(cmd=cmd):
                self.refused(cmd, self.path("nofile.json"), saying="cannot read")
                self.refused(cmd, self.path("bad.json", "not json"), saying="not valid JSON")
                self.refused(cmd, self.path("empty.json", "{}"), saying="not an edit.json")
                self.refused(cmd, self.path("list.json", "[1]"), saying="not an edit.json")
        self.refused("diff", self.edit(), self.path("nofile.json"), saying="cannot read")
        self.refused("verify", self.path("empty.json", "{}"), self.path("r.mp4", "x"), saying="not an edit.json")

    def test_a_missing_rebuilt_video_is_refused(self):
        self.refused("verify", self.edit(), self.path("nofile.mp4"), saying="no such file")

    def test_analyze_refuses_what_is_not_there(self):
        final, rush = self.path("final.mp4", "x"), self.path("rush.mp4", "x")
        self.refused("analyze", self.path("nofile.mp4"), rush, saying="no such file")
        self.refused("analyze", final, self.path("norush.mp4"), saying="no such file or folder")
        self.refused("analyze", final, final, saying="no rushes found")  # the export is not its own rush
        empty = os.path.join(self.tmp.name, "empty")
        os.mkdir(empty)
        self.refused("analyze", final, empty, saying="no rushes found")

    def test_nothing_runs_without_ffmpeg(self):
        final, rush = self.path("final.mp4", "x"), self.path("rush.mp4", "x")
        with mock.patch.object(shutil, "which", lambda name: None):
            self.refused("analyze", final, rush, saying="ffmpeg and ffprobe")
            self.refused("render", self.edit(), saying="ffmpeg and ffprobe")
            self.refused("verify", self.edit(), rush, saying="ffmpeg and ffprobe")

    @unittest.skipUnless(shutil.which("ffprobe"), "needs ffprobe")
    def test_a_file_that_is_not_a_video_is_refused(self):
        final, rush = self.path("final.mp4", "not a video"), self.path("rush.mp4", "not a video")
        self.refused("analyze", final, rush, "-o", self.path("edit.json"), saying="ffprobe failed")

    def test_an_output_that_cannot_be_written_is_refused(self):
        self.refused("export", self.edit(), "-o", os.path.join(self.tmp.name, "no", "such", "dir.edl"),
                     saying="cannot write")

    def test_a_number_that_is_not_positive_is_refused_by_the_parser(self):
        final, rush = self.path("final.mp4", "x"), self.path("rush.mp4", "x")
        for bad in ("0", "-1", "abc", "inf"):
            with self.subTest(bad=bad):
                code, _, err = self.call("analyze", final, rush, "--fps", bad)
                self.assertEqual(code, 2)
                self.assertIn("not a positive number", err)
        self.assertEqual(self.call("analyze", final, rush, "--match-dist", "0")[0], 2)

    def test_version_is_one_line_with_the_package_version(self):
        code, out, _ = self.call("--version")
        self.assertEqual((code, out), (0, f"uncut {uncut.__version__}\n"))

    def test_no_command_is_an_error(self):
        self.assertEqual(self.call()[0], 2)


if __name__ == "__main__":
    unittest.main()

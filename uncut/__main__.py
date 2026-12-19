"""uncut analyze FINAL RUSHES... -o edit.json | render edit.json -o out.mp4 | verify edit.json REBUILT | diff OLD.json NEW.json | export edit.json --format edl|otio"""
import argparse
import glob
import json
import os
import shutil
import sys
import tempfile

from . import __version__, core


def log(*a):
    print(*a, file=sys.stderr)


def fail(msg):
    """A problem with what the user gave us: one line on stderr and exit code 2, like argparse."""
    print(f"uncut: {msg}", file=sys.stderr)
    raise SystemExit(2)


def positive(text):
    try:
        x = float(text)
    except ValueError:
        x = 0.0
    if not 0 < x < float("inf"):
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive number")
    return x


def load_edit(path):
    try:
        with open(path) as fh:
            edit = json.load(fh)
    except OSError as e:
        fail(f"cannot read {path}: {e.strerror}")
    except ValueError as e:
        fail(f"{path} is not valid JSON: {e}")
    missing = [k for k in ("final", "segments") if not isinstance(edit, dict) or k not in edit]
    if missing:
        fail(f"{path} is not an edit.json written by 'uncut analyze' (no {', no '.join(missing)})")
    fmt = edit.get("format", 1)
    if not isinstance(fmt, int) or fmt > core.EDIT_FORMAT:
        fail(f"{path} is edit format {fmt}, newer than this uncut reads ({core.EDIT_FORMAT}): update uncut")
    for problem in core.check_edit(edit):
        log(f"uncut: warning: {path} {problem}")
    return edit


def need_ffmpeg():
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        fail("ffmpeg and ffprobe are needed on the PATH for this command")


def build_parser():
    ap = argparse.ArgumentParser(prog="uncut", description=__doc__)
    ap.add_argument("--version", action="version", version=f"uncut {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="trace a finished video back to its rushes")
    a.add_argument("final")
    a.add_argument("rushes", nargs="+", help="rush files or folders")
    a.add_argument("-o", "--out", default="edit.json")
    a.add_argument("--fps", type=positive, default=4.0, help="sampling rate for matching (default 4)")
    a.add_argument("--match-dist", type=positive, default=0.8, help="max normalised frame difference to accept a match; unrelated frames score about 1.1 (default 0.8)")
    a.add_argument("--no-cache", action="store_true", help="do not keep the rushes' fingerprints between runs (kept in $XDG_CACHE_HOME/uncut, or ~/.cache/uncut)")
    a.add_argument("-j", "--jobs", type=int, default=0, help="ffmpeg processes to run at once (default: one per CPU, at most 8); the result does not depend on it")
    r = sub.add_parser("render", help="rebuild the video from edit.json")
    r.add_argument("edit")
    r.add_argument("-o", "--out", default="rebuilt.mp4")
    v = sub.add_parser("verify", help="SSIM of each segment, original vs rebuilt")
    v.add_argument("edit")
    v.add_argument("rebuilt")
    v.add_argument("--strict", action="store_true", help="exit 1 on degraded segments too, not only on low ones")
    x = sub.add_parser("export", help="write the recovered edit as an EDL (CMX3600) or OpenTimelineIO file")
    x.add_argument("edit")
    x.add_argument("--format", choices=("edl", "otio"), default="edl")
    x.add_argument("-o", "--out")
    d = sub.add_parser("diff", help="how does one recovered edit differ from another (e.g. original cut vs later export)")
    d.add_argument("old")
    d.add_argument("new")
    return ap


def cmd_analyze(args):
    paths = []
    for p in args.rushes:
        if os.path.isdir(p):
            paths += sorted(f for f in glob.glob(os.path.join(p, "**", "*"), recursive=True)
                            if f.lower().endswith(core.VIDEO_EXT))
        elif os.path.isfile(p):
            paths.append(p)
        else:
            fail(f"no such file or folder: {p}")
    if not os.path.isfile(args.final):
        fail(f"no such file: {args.final}")
    paths = [p for p in paths if os.path.abspath(p) != os.path.abspath(args.final)]
    if not paths:
        fail("no rushes found")
    need_ffmpeg()
    edit = core.analyze(args.final, paths, args.fps, args.match_dist, log, args.jobs,
                        None if args.no_cache else os.path.join(
                            os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "uncut"))
    md = os.path.splitext(args.out)[0] + ".md"
    text = core.report(edit)
    try:
        with open(args.out, "w") as fh:
            json.dump(edit, fh, indent=2)
        with open(md, "w") as fh:
            fh.write(text)
    except OSError as e:
        fail(f"cannot write {e.filename}: {e.strerror}")
    print(text)
    log(f"wrote {args.out} and {md}")
    return 0


def cmd_render(args):
    edit = load_edit(args.edit)
    need_ffmpeg()
    with tempfile.TemporaryDirectory() as td:
        core.render(edit, args.out, td, log)
    log(f"wrote {args.out}")
    return 0


def cmd_export(args):
    edit = load_edit(args.edit)
    out = args.out or os.path.splitext(args.edit)[0] + (".edl" if args.format == "edl" else ".otio")
    try:
        with open(out, "w") as fh:
            if args.format == "edl":
                fh.write(core.to_edl(edit))
            else:
                json.dump(core.to_otio(edit), fh, indent=2)
    except OSError as e:
        fail(f"cannot write {out}: {e.strerror}")
    log(f"wrote {out}")
    return 0


def cmd_diff(args):
    print(core.diff_report(core.diff(load_edit(args.old), load_edit(args.new))))
    return 0


def cmd_verify(args):
    edit = load_edit(args.edit)
    if not os.path.isfile(args.rebuilt):
        fail(f"no such file: {args.rebuilt}")
    need_ffmpeg()
    bad = 0
    fails = ("low", "degraded") if args.strict else ("low",)
    for x in core.verify(edit, args.rebuilt):
        flag = "" if x["verdict"] == "ok" else f"  <-- {x['verdict']}"
        if x["best_shift"]:
            flag += f" (fits better {x['best_shift']:+d} frames)"
        elif x["verdict"] == "degraded" and x["not_tried_s"]:
            flag += f" (too short to rule out an offset of up to {x['not_tried_s']:g} s)"
        bad += x["verdict"] in fails
        print(f"segment {x['segment']:>3} {x['kind']:<9} ssim={x['ssim']}{flag}")
    return 1 if bad else 0


COMMANDS = {"analyze": cmd_analyze, "render": cmd_render, "verify": cmd_verify, "export": cmd_export,
            "diff": cmd_diff}


def main(argv=None):
    """Run one command and return its exit code: 0 done, 1 a verify failure, 2 a problem with the input."""
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.cmd](args)
    except RuntimeError as e:  # ffprobe could not read a file, or ffmpeg was killed: the message says which
        fail(str(e))


if __name__ == "__main__":
    sys.exit(main())

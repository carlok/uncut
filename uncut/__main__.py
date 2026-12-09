"""uncut analyze FINAL RUSHES... -o edit.json | render edit.json -o out.mp4 | verify edit.json REBUILT | diff OLD.json NEW.json | export edit.json --format edl|otio"""
import argparse
import glob
import json
import os
import sys
import tempfile

from . import core


def log(*a):
    print(*a, file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="uncut", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="trace a finished video back to its rushes")
    a.add_argument("final")
    a.add_argument("rushes", nargs="+", help="rush files or folders")
    a.add_argument("-o", "--out", default="edit.json")
    a.add_argument("--fps", type=float, default=4.0, help="sampling rate for matching (default 4)")
    a.add_argument("--match-dist", type=float, default=0.8, help="max normalised frame difference to accept a match; unrelated frames score about 1.1 (default 0.8)")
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
    args = ap.parse_args(argv)

    if args.cmd == "analyze":
        paths = []
        for p in args.rushes:
            if os.path.isdir(p):
                paths += sorted(f for f in glob.glob(os.path.join(p, "**", "*"), recursive=True)
                                if f.lower().endswith(core.VIDEO_EXT))
            else:
                paths.append(p)
        paths = [p for p in paths if os.path.abspath(p) != os.path.abspath(args.final)]
        if not paths:
            sys.exit("no rushes found")
        edit = core.analyze(args.final, paths, args.fps, args.match_dist, log, args.jobs,
                            None if args.no_cache else os.path.join(
                                os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "uncut"))
        json.dump(edit, open(args.out, "w"), indent=2)
        md = os.path.splitext(args.out)[0] + ".md"
        open(md, "w").write(core.report(edit))
        print(core.report(edit))
        log(f"wrote {args.out} and {md}")
    elif args.cmd == "render":
        edit = json.load(open(args.edit))
        with tempfile.TemporaryDirectory() as td:
            core.render(edit, args.out, td, log)
        log(f"wrote {args.out}")
    elif args.cmd == "export":
        edit = json.load(open(args.edit))
        out = args.out or os.path.splitext(args.edit)[0] + (".edl" if args.format == "edl" else ".otio")
        with open(out, "w") as fh:
            if args.format == "edl":
                fh.write(core.to_edl(edit))
            else:
                json.dump(core.to_otio(edit), fh, indent=2)
        log(f"wrote {out}")
    elif args.cmd == "diff":
        print(core.diff_report(core.diff(json.load(open(args.old)), json.load(open(args.new)))))
    else:
        edit = json.load(open(args.edit))
        bad = 0
        fails = ("low", "degraded") if args.strict else ("low",)
        for x in core.verify(edit, args.rebuilt):
            flag = "" if x["verdict"] == "ok" else f"  <-- {x['verdict']}"
            if x["best_shift"]:
                flag += f" (fits better {x['best_shift']:+d} frames)"
            bad += x["verdict"] in fails
            print(f"segment {x['segment']:>3} {x['kind']:<9} ssim={x['ssim']}{flag}")
        sys.exit(1 if bad else 0)


main()

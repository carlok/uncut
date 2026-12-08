"""Footage that is harder than the real benchmark: a dissolve, a locked-off shot, letterbox bars, near-identical takes
and an export several minutes long. A measuring tool, not a test: it prints what uncut gets and what is true.

usage: make_hard.py SOURCE_FILM OUT_DIR [case ...]      (cases: dissolve locked letterbox takes long)

SOURCE_FILM is the same file as for make_real.py (Tears of Steel, CC-BY 3.0); the times below are tied to it.
Needs only ffmpeg. The long case is the slow one (a few minutes).
"""
import copy
import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from uncut import core  # noqa: E402

FPS = 24


def sh(*c):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, c)], check=True)


def rush(src, out, name, start, length):
    p = f"{out}/{name}.mp4"
    if not os.path.exists(p):
        sh("-ss", start, "-t", length, "-i", src, "-an", "-c:v", "libx264", "-crf", 14, "-preset", "fast",
           "-pix_fmt", "yuv420p", "-r", FPS, p)
    return p


def export(path, clips, vf="null", crf=26, dissolve=0.0):
    """clips: [(rush path, src_in, seconds)]. Cuts, or a cross-dissolve of `dissolve` seconds between the first two."""
    args, chains = [], []
    for k, (p, ss, d) in enumerate(clips):
        args += ["-ss", ss, "-t", d, "-i", p]
        chains.append(f"[{k}:v]setpts=PTS-STARTPTS,fps={FPS},settb=AVTB,setsar=1[v{k}]")
    if dissolve:
        chains.append(f"[v0][v1]xfade=transition=fade:duration={dissolve}:offset={clips[0][2] - dissolve},{vf}[out]")
    else:
        chains.append("".join(f"[v{k}]" for k in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0,{vf}[out]")
    sh(*args, "-filter_complex", ";".join(chains), "-map", "[out]", "-c:v", "libx264", "-crf", crf, "-pix_fmt",
       "yuv420p", path)


def trace(out, name, rushes):
    t = time.time()
    e = core.analyze(f"{out}/{name}.mp4", rushes)
    print(f"  analyze {time.time() - t:.1f}s")
    return e


def show(e):
    for s in e["segments"]:
        where = f"{os.path.basename(s['rush'])} {s['src_in']:.2f}-{s['src_out']:.2f} x{s['speed']:g}" \
            if s["kind"] == "matched" else "unmatched"
        print(f"  {s['final_in']:7.2f}-{s['final_out']:7.2f}  {where}")


def check(e, out, label="verify"):
    td = f"{out}/_render"
    os.makedirs(td, exist_ok=True)
    core.render(e, f"{out}/rebuilt.mp4", td, lambda *_: None)
    t = time.time()
    res = core.verify(e, f"{out}/rebuilt.mp4")
    print(f"  {label} ({time.time() - t:.1f}s): " +
          " ".join(f"{r['segment']}:{r['verdict']}:{r['ssim']:.3f}" for r in res[:20]))
    return res


def case_dissolve(src, out):
    a, b = rush(src, out, "street", 258.42, 30.6), rush(src, out, "bridge", 25.5, 14.2)
    export(f"{out}/dissolve.mp4", [(a, 2.0, 5.0), (b, 3.0, 5.0)], dissolve=1.0)
    print("  truth: street from 2.00, dissolving to bridge (from 3.00) between 4.00 and 5.00; bridge 3.00 is at 4.00")
    e = trace(out, "dissolve", [a, b])
    show(e)
    check(e, out)


def case_locked(src, out):
    city = rush(src, out, "city", 18.6, 6.0)
    other = [rush(src, out, "bridge", 25.5, 14.2), rush(src, out, "sniper", 120.38, 14.0)]
    export(f"{out}/locked.mp4", [(other[0], 2.0, 3.0), (city, 1.5, 3.0), (other[1], 3.0, 3.0)])
    print("  truth: bridge 2.00, city 1.50 (camera does not move), sniper 3.00; 3 s each")
    e = trace(out, "locked", [city, *other])
    show(e)
    check(e, out)


def case_letterbox(src, out):
    names = (("street", 258.42, 30.6), ("bridge", 25.5, 14.2), ("sniper", 120.38, 14.0))
    r = [rush(src, out, *n) for n in names]
    export(f"{out}/letterbox.mp4", [(r[0], 2.0, 4.0), (r[1], 1.0, 4.0), (r[2], 3.0, 4.0)], vf="pad=1280:720:0:93")
    print("  truth: street 2.00, bridge 1.00, sniper 3.00; 4 s each, padded 1280x534 -> 1280x720")
    e = trace(out, "letterbox", r)
    show(e)
    check(e, out)


def case_takes(src, out):
    """Two takes of the same set-up. Is the right one found, and does verify refuse the wrong one?"""
    for a, b in ((96.0, 103.0), (313.0, 354.0), (90.0, 336.0)):
        one, two = rush(src, out, f"take{a:.0f}", a, 3.0), rush(src, out, f"take{b:.0f}", b, 3.0)
        export(f"{out}/takes.mp4", [(one, 0.5, 2.0)])
        print(f"  truth: take{a:.0f} from 0.50; the other take is take{b:.0f}")
        e = trace(out, "takes", [one, two])
        show(e)
        wrong = copy.deepcopy(e)
        for s in wrong["segments"]:
            s.update(kind="matched", rush=two, src_in=0.5, src_out=2.5, speed=1.0)
        check(wrong, out, "verify with the OTHER take")


def frame_score(e, out, clips):
    """(right, unmatched, wrong) over the export's frames that are not flat: right means the recovered edit shows the
    true rush within a frame and a half."""
    starts, t = [], 0.0
    for p, ss, d in clips:
        starts.append((t, t + d, p, ss))
        t += d
    right = unmatched = wrong = 0
    for i, (_, h, _) in enumerate(core.frame_features(f"{out}/long.mp4", 0, None, FPS)):
        if h.bit_count() < core.MIN_BITS:  # black and title cards: reported as unmatched by design
            continue
        at, mid = i / FPS, (i + 0.5) / FPS
        a, _, p, ss = next((c for c in starts if c[0] <= at + 1e-6 < c[1]), starts[-1])
        s = next((s for s in e["segments"] if s["final_in"] <= mid < s["final_out"]), None)
        if s is None or s["kind"] != "matched":
            unmatched += 1
        elif s["rush"] == p and abs(s["src_in"] + (at - s["final_in"]) * s["speed"] - (ss + at - a)) <= 1.5 / FPS:
            right += 1
        else:
            wrong += 1
    return right, unmatched, wrong


def case_long(src, out):
    """UNCUT_SEED picks another cut (default 1)."""
    seed = int(os.environ.get("UNCUT_SEED", "1"))
    rng = random.Random(seed)
    rushes = [rush(src, out, f"reel{i}", 30 + 60 * i, 60.0) for i in range(9)]
    clips = []
    while sum(c[2] for c in clips) < 300:
        d = rng.randint(48, 144) / FPS
        clips.append((rng.choice(rushes), round(rng.uniform(0, 59 - d) * FPS) / FPS, d))
    export(f"{out}/long.mp4", clips, vf="scale=640:-2", crf=30)
    total = sum(c[2] for c in clips)
    print(f"  truth: seed {seed}, {len(clips)} clips, {total:.0f}s, from 9 one-minute rushes")
    e = trace(out, "long", rushes)
    json.dump(e, open(f"{out}/long.json", "w"), indent=1)
    right, unmatched, wrong = frame_score(e, out, clips)
    n = right + unmatched + wrong
    off = [s["speed"] for s in e["segments"] if s["kind"] == "matched" and s["speed"] != 1]
    print(f"  frames right {right}/{n} ({100 * right / n:.2f}%), unmatched {unmatched}, wrong {wrong}; "
          f"{len(e['segments'])} segments, speeds other than 1x: {off}")
    res = check(e, out)
    print("  verdicts:", {v: sum(r["verdict"] == v for r in res) for v in ("ok", "degraded", "low")})


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    SRC, OUT = sys.argv[1], sys.argv[2]
    for name in sys.argv[3:] or ["dissolve", "locked", "letterbox", "takes", "long"]:
        os.makedirs(f"{OUT}/{name}", exist_ok=True)
        print(f"== {name}", flush=True)
        globals()[f"case_{name}"](SRC, f"{OUT}/{name}")

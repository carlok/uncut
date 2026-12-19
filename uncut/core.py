"""uncut: recover an edit decision list from a finished video and its rushes.

Pure standard library; shells out to ffmpeg/ffprobe.

Pipeline
  1. fingerprint every rush and the final video (256-bit difference hash of
     the top 78% of the frame, so burned-in captions at the bottom do not hurt)
  2. match each sample of the final to the rush frame that looks like it,
     preferring the match that continues the previous one
  3. group samples into runs with a constant source offset (a cut is where the
     offset jumps), merge runs that are one linear ramp (speed change)
  4. refine every boundary to the exact frame by testing which side explains
     each frame better
  5. map embedded subtitle cues onto source files and times
"""
from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".mts", ".mxf")
EDIT_FORMAT = 2  # edit.json layout: 1 had no "format" field (and, early on, no "rush_info"); 2 is the current one
HASH_W, HASH_H = 32, 18
MAX_BITS = (HASH_W - 1) * HASH_H
MIN_BITS = 26  # a hash with fewer set bits is a flat frame
SHORTLIST = 40  # candidates kept per sample by hash before comparing pixels
CROP_TOP = 0.78  # keep the top 78% of the frame; captions live below


def run(cmd, **kw):
    """ffmpeg or ffprobe with captured output and no stdin (several run at once, and ffmpeg would otherwise take over
    the terminal). A negative return code means the process was killed and its output is cut short, so raise instead
    of analyzing half a file."""
    p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, **kw)
    if p.returncode < 0:
        raise RuntimeError(f"{cmd[0]} was killed by signal {-p.returncode}: {' '.join(map(str, cmd))[:300]}")
    return p


STANDARD_FPS = (24000 / 1001, 24.0, 25.0, 30000 / 1001, 30.0, 48.0, 50.0, 60000 / 1001, 60.0)


def snap_fps(fps, tol=0.01):
    """Container frame rates can be a guess: a mkv whose timestamps have a missing frame or two reports 24.92 for a
    25 fps video. Every refinement, render and verify step lives on the frame grid, and a grid that is 0.3% off
    drifts a frame every 13 s. Within 1% of a standard rate, use the standard rate."""
    near = min(STANDARD_FPS, key=lambda s: abs(s - fps))
    return near if abs(near - fps) / near <= tol else fps


_LEADS = {}


def lead(path):
    """Seconds from the start of the file to its first picture. Sound often starts first (AAC priming, many cameras),
    and ffmpeg counts -ss and filter timestamps from the start of the file. Every time uncut reports counts from the
    first picture instead, so this is added to each seek and taken off each timestamp read back."""
    st = os.stat(path)
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _LEADS:
        p = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=start_time:format=start_time", "-of", "json", path])
        j = json.loads(p.stdout or b"{}")
        at = lambda d: float(d.get("start_time", 0)) if d.get("start_time") not in (None, "N/A") else 0.0
        _LEADS[key] = max(at((j.get("streams") or [{}])[0]) - at(j.get("format", {})), 0.0)
    return _LEADS[key]


def start_timecode(streams, fmt):
    """The timecode of a file's first frame, as written ("01:00:00:00", ";" before the frames for drop-frame), or None.
    MOV and MP4 put it on the video stream and on a tmcd data stream, MXF on the container, MKV in capitals on either."""
    video = [s for s in streams if s.get("codec_type") == "video"][:1]
    data = [s for s in streams if s.get("codec_type") == "data"]
    for tags in [s.get("tags", {}) for s in video + data] + [fmt.get("tags", {})]:
        for k, v in tags.items():
            if k.lower() == "timecode" and re.fullmatch(r"\d\d[:;.]\d\d[:;.]\d\d[:;.]\d\d", v.strip()):
                return v.strip()
    return None


def probe(path):
    p = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path])
    if p.returncode:
        raise RuntimeError(f"ffprobe failed on {path}: {p.stderr.decode()[:300]}")
    j = json.loads(p.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise RuntimeError(f"{path}: no video stream")
    num, den = (v.get("r_frame_rate") or "25/1").split("/")
    fps = snap_fps(float(num) / float(den or 1) or 25.0)
    # the container duration includes subtitle and audio tails; what matters is where the picture ends
    try:
        dur = float(v["duration"])
    except (KeyError, ValueError):
        # mkv carries no stream duration: take the end of the last picture packet. Counting frames and dividing by the
        # rate is short by one frame for every hole in the timestamps (an export with two missing frames ends 0.08 s
        # after that count says, and the last segment would be cut short).
        q = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "packet=pts_time,duration_time", "-of", "csv=p=0", path])
        ends = []
        for row in q.stdout.decode().split():
            try:
                t, d = (x.strip() for x in row.split(",")[:2])
                ends.append(float(t) + (float(d) if d not in ("", "N/A") else 1 / fps))
            except ValueError:
                continue
        first = float(v["start_time"]) if v.get("start_time") not in (None, "N/A") else 0.0
        dur = max(ends) - first if ends else float(j["format"].get("duration") or 0)
    return {
        "path": path,
        "duration": dur,
        "fps": fps,
        "width": int(v["width"]),
        "height": int(v["height"]),
        "has_audio": any(s["codec_type"] == "audio" for s in j["streams"]),
        "subtitle_streams": [s["index"] for s in j["streams"] if s["codec_type"] == "subtitle"],
        "timecode": start_timecode(j["streams"], j.get("format", {})),
    }


class Cropped(str):
    """A path whose picture sits between black bars: every decode below cuts them off first."""

    def __new__(cls, path, picture):
        self = super().__new__(cls, path)
        self.pre = "crop={}:{}:{}:{},".format(*picture)
        return self


def find_bars(path, width, height, shapes, tol=0.03):
    """The picture inside the black bars of `path` as [w, h, x, y], or None. Only when the frame as a whole has the
    shape of no rush (width/height in `shapes`) and the picture inside the bars has: a dark scene must not be cropped."""
    like = lambda a: any(abs(a - b) <= tol * b for b in shapes)
    if like(width / height):
        return None
    p = run(["ffmpeg", "-v", "info", "-i", path, "-an", "-sn", "-vf", "cropdetect=limit=24:round=2:reset=0",
             "-f", "null", "-"])
    found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", p.stderr.decode(errors="replace"))
    if not found:
        return None
    w, h, x, y = (int(v) for v in found[-1])  # with reset=0 the last line covers the whole video
    return [w, h, x, y] if like(w / h) else None


def frame_features(path, start, dur, fps):
    """Return [(time, hash, pixels)] for frames sampled at `fps` from start to start+dur.

    pixels is a small grayscale image (the top of the frame only); hash is a difference
    hash of it, used to shortlist candidates cheaply."""
    vf = (f"{getattr(path, 'pre', '')}fps={fps},crop=iw:floor(ih*{CROP_TOP}):0:0:exact=1,"
          f"scale={HASH_W}:{HASH_H}:flags=area,format=gray")
    # seek 1 ms early so a start that sits on a frame (give or take float error) keeps that frame
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(start + lead(path) - 0.001, 0):.4f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.4f}"]
    cmd += ["-i", path, "-an", "-sn", "-vf", vf, "-f", "rawvideo", "-"]
    data = run(cmd).stdout
    n = HASH_W * HASH_H
    out = []
    for i in range(len(data) // n):
        f = data[i * n:(i + 1) * n]
        h = 0
        for r in range(HASH_H):
            row = f[r * HASH_W:(r + 1) * HASH_W]
            for c in range(HASH_W - 1):
                h = (h << 1) | (row[c] < row[c + 1])
        out.append((max(start, 0) + i / fps, h, f))
    return out


def frame_hashes(path, start, dur, fps):
    return [(t, h) for t, h, _ in frame_features(path, start, dur, fps)]


def nrm(px):
    """Zero mean, unit spread: a match then survives brightness, contrast and saturation changes."""
    n = len(px)
    m = sum(px) / n
    sd = max((sum((x - m) ** 2 for x in px) / n) ** 0.5, 2.0)  # floor: do not blow up noise in flat frames
    return [(x - m) / sd for x in px]


def l1(a, b):
    """Mean absolute difference of two normalised frames (about 1.1 for unrelated frames)."""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def scene_cuts(path, thr=0.3):
    p = run(["ffmpeg", "-v", "info", "-i", path, "-an", "-vf",
             getattr(path, "pre", "") + f"select='gt(scene,{thr})',showinfo", "-f", "null", "-"])
    first = lead(path)
    return [max(float(m) - first, 0.0) for m in re.findall(r"pts_time:([0-9.]+)", p.stderr.decode())]


def read_srt(path, stream_index):
    p = run(["ffmpeg", "-v", "error", "-i", path, "-map", f"0:{stream_index}", "-f", "srt", "-"])
    cues, first = [], lead(path)  # cue times count from the start of the file
    for block in re.split(r"\n\s*\n", p.stdout.decode("utf-8", "replace").strip()):
        lines = block.strip().splitlines()
        for i, ln in enumerate(lines):
            m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", ln)
            if m:
                g = [int(x) for x in m.groups()]
                cues.append({"start": round(max(g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000 - first, 0), 3),
                             "end": round(max(g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000 - first, 0), 3),
                             "text": " ".join(lines[i + 1:]).strip()})
                break
    return cues


@dataclass
class Run:
    file: int | None  # index into rushes, None = unmatched
    ts: list = field(default_factory=list)  # final times
    tr: list = field(default_factory=list)  # source times
    dist: list = field(default_factory=list)

    def fit(self):
        """Least squares tr = a*tf + b. Snaps a to 1 when close, and when it is not positive: a clip does not stand
        still or play backwards, and on a shot where little moves the slope is only noise."""
        n = len(self.ts)
        if n < 2:
            return 1.0, (self.tr[0] - self.ts[0]) if n else 0.0
        mt, mr = sum(self.ts) / n, sum(self.tr) / n
        den = sum((t - mt) ** 2 for t in self.ts)
        a = sum((t - mt) * (r - mr) for t, r in zip(self.ts, self.tr)) / den if den else 1.0
        if abs(a - 1) < 0.03 or not a > 0:
            return 1.0, sum(r - t for t, r in zip(self.ts, self.tr)) / n
        return a, mr - a * mt

    def residual(self):
        a, b = self.fit()
        return max((abs(a * t + b - r) for t, r in zip(self.ts, self.tr)), default=0.0)


CACHE_VERSION = 1


def _cache_file(cache, path, fps):
    """Where a rush's fingerprints are kept: one file per (file, its size and time, sampling, crop, picture size)."""
    st = os.stat(path)
    key = repr((CACHE_VERSION, os.path.abspath(path), st.st_mtime_ns, st.st_size, fps, CROP_TOP, HASH_W, HASH_H,
                round(lead(path), 4)))
    return os.path.join(cache, hashlib.sha1(key.encode()).hexdigest() + ".fp")


def _cache_read(file):
    """Hashes and pixels written by _cache_write, or None if absent or damaged (the caller recomputes)."""
    try:
        with open(file, "rb") as fh:
            head = json.loads(fh.readline())
            body = fh.read()
        n, size = len(head), HASH_W * HASH_H
        if len(body) != n * size:
            return None
        return [int(x, 16) for x in head], [body[i * size:(i + 1) * size] for i in range(n)]
    except (OSError, ValueError):
        return None


def _cache_write(file, hashes, pixels):
    tmp = f"{file}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(os.path.dirname(file), exist_ok=True)
        with open(tmp, "wb") as fh:
            fh.write(json.dumps([f"{h:x}" for h in hashes]).encode() + b"\n" + b"".join(pixels))
        os.replace(tmp, file)  # readers never see half a file
    except OSError:
        pass  # a cache that cannot be written is just a cache that is not there


def build_rush_index(rushes, fps, log, mapper=map, cache=None):
    def one(r):
        file = _cache_file(cache, r["path"], fps) if cache else None
        hit = _cache_read(file) if file else None
        if hit:
            return hit + (True,)
        fs = frame_features(r["path"], 0, None, fps)
        hashes, pixels = [h for _, h, _ in fs], [px for _, _, px in fs]
        if file:
            _cache_write(file, hashes, pixels)
        return hashes, pixels, False

    idx = []
    for i, (r, (hashes, pixels, hit)) in enumerate(zip(rushes, mapper(one, rushes))):
        log(f"  {'cached' if hit else 'fingerprinted'} rush {i + 1}/{len(rushes)}: {os.path.basename(r['path'])}")
        idx.append((hashes, pixels))
    return idx


JUMP_COST = 1.0  # price of a cut, in units of frame mismatch; keeps look-alike frames from splitting a shot
KEEP = 12        # best survivors of the previous sample whose continuations are always considered


def shortlists(final_feats, index):
    """Per final sample: the SHORTLIST rush frames (file, frame) nearest by hash, best first; [] for a flat frame."""
    import heapq
    short = []
    for tf, h, px0 in final_feats:
        if h.bit_count() < MIN_BITS:
            short.append([])
        else:
            short.append([(fi, j) for _, fi, j in heapq.nsmallest(
                SHORTLIST, (((h ^ x).bit_count(), fi, j) for fi, (H, _) in enumerate(index)
                            for j, x in enumerate(H)))])
    return short


def match_samples(final_feats, index, fps, match_dist, log, short=None):
    """Best (file, source time, distance) for every final sample.

    Viterbi decode. For each sample the candidates are the nearest rush frames by hash plus the
    continuations of the best candidates of the previous sample; the emission cost is the pixel
    difference; moving on by 0..3 rush frames is free, any other move costs JUMP_COST. A look-alike
    frame elsewhere therefore loses to the frame that continues the shot."""
    dt = 1.0 / fps
    if short is None:
        short = shortlists(final_feats, index)
    layers = []  # per sample: {(cand, step): (cost, previous state)}; cand None = unmatched
    for k, (tf, h, px0) in enumerate(final_feats):
        px = nrm(px0)
        flat = h.bit_count() < MIN_BITS
        cands = {}
        if not flat:
            for c in short[k]:
                cands[c] = None
            # the first frames of a shot rank badly by hash; the frames a few samples later usually do not,
            # so also try where those would have been one to three samples earlier (at 1x and at 2x)
            for m in (1, 2, 3):
                if k + m < len(short):
                    for fi, j in short[k + m][:6]:
                        for back in (m, 2 * m):
                            if j - back >= 0:
                                cands[(fi, j - back)] = None
            if layers:
                prev_best = sorted((st for st in layers[-1] if st[0] is not None), key=lambda st: layers[-1][st][0])[:KEEP]
                for (fi, j), _ in prev_best:
                    for d in range(0, 4):
                        if j + d < len(index[fi][0]):
                            cands[(fi, j + d)] = None
            for c in cands:
                cands[c] = min(l1(px, nrm(index[c[0]][1][c[1]])), 2 * match_dist)
        emis = dict(cands)
        emis[None] = match_dist
        new = {}
        if not layers:
            for c, e in emis.items():
                new[(c, 1)] = (e, None)
        else:
            P = layers[-1]
            best_m = min(((v[0], st) for st, v in P.items() if st[0] is not None), default=(1e18, None))
            best_u = (P[(None, 1)][0], (None, 1)) if (None, 1) in P else (1e18, None)
            # jumps: any matched state to any candidate costs JUMP; to or from "unmatched" costs 0.3
            for c, e in emis.items():
                if c is None:
                    opts = [(best_m[0] + 0.3, best_m[1]), (best_u[0], best_u[1])]
                else:
                    opts = [(best_m[0] + JUMP_COST, best_m[1]), (best_u[0] + 0.3, best_u[1])]
                v, back = min(opts, key=lambda o: o[0])
                new[(c, 1)] = (v + e, back)
            # continuing a shot: move on by 0..3 rush frames; only a change of speed costs anything
            for (pc, pstep), (pcost, _) in P.items():
                if pc is None:
                    continue
                for d in range(0, 4):
                    c = (pc[0], pc[1] + d)
                    if c in emis:
                        v = pcost + 0.15 * abs(d - pstep) + emis[c]
                        if (c, d) not in new or v < new[(c, d)][0]:
                            new[(c, d)] = (v, (pc, pstep))
        layers.append(new)
    # backtrack
    res = []
    path = []
    if layers:
        st = min(layers[-1], key=lambda x: layers[-1][x][0])
        for L in range(len(layers) - 1, -1, -1):
            path.append(st[0])
            st = layers[L][st][1]
        path.reverse()
    for (tf, h, px), c in zip(final_feats, path):
        if c is None:
            res.append((tf, None, None, match_dist))
        else:
            res.append((tf, c[0], c[1] / fps, l1(nrm(px), nrm(index[c[0]][1][c[1]]))))
    return res


def group_runs(samples, fps):
    dt = 1.0 / fps
    # one-sample outliers take their neighbours' identity
    s = list(samples)
    for i in range(1, len(s) - 1):
        a, b, c = s[i - 1], s[i], s[i + 1]
        if a[1] is not None and a[1] == c[1] and abs((c[2] - a[2]) - 2 * dt) < 1.5 * dt \
                and (b[1] != a[1] or abs((b[2] - a[2]) - dt) > 1.5 * dt):
            s[i] = (b[0], a[1], (a[2] + c[2]) / 2, b[3])
    runs = []
    for tf, fi, tr, d in s:
        cur = runs[-1] if runs else None
        if cur is not None and cur.file == fi and (
                fi is None or abs((tr - cur.tr[-1]) - (tf - cur.ts[-1])) <= 1.2 * dt):
            cur.ts.append(tf)
            cur.tr.append(tr if tr is not None else 0.0)
            cur.dist.append(d)
        else:
            runs.append(Run(fi, [tf], [tr if tr is not None else 0.0], [d]))
    return runs


def grow_runs(runs, feats, index, fps, limit=1.0):
    """Let a matched run take over neighbouring unmatched samples that its own line explains better than
    chance. The first frames of a shot are often the worst quality (a fade, a dissolve, a fresh keyframe)."""
    dt = 1.0 / fps
    norm = {}

    def fits(a, b, t):
        k = round(t * fps)
        if not 0 <= k < len(feats):
            return None
        px = norm.setdefault(k, nrm(feats[k][2]))
        j = round((a * t + b) * fps)
        H = index[r.file][1]
        if not 0 <= j < len(H):
            return None
        d = l1(px, nrm(H[j]))
        return (d, j / fps) if d <= limit else None

    for i, r in enumerate(runs):
        if r.file is None or len(r.ts) < 3:
            continue
        a, b = r.fit()
        for step, nb_i, end in ((-1, i - 1, 0), (1, i + 1, -1)):
            if not 0 <= nb_i < len(runs) or runs[nb_i].file is not None:
                continue
            u = runs[nb_i]
            while u.ts:
                t = u.ts[end]
                if abs(t - (r.ts[0] if step < 0 else r.ts[-1])) > 1.01 * dt:
                    break
                hit = fits(a, b, t)
                if hit is None:
                    break
                d, tr = hit
                u.ts.pop(end), u.tr.pop(end), u.dist.pop(end)
                if step < 0:
                    r.ts.insert(0, t), r.tr.insert(0, tr), r.dist.insert(0, d)
                else:
                    r.ts.append(t), r.tr.append(tr), r.dist.append(d)
    return [r for r in runs if r.ts]


def merge_ramps(runs, fps, max_resid=None):
    """Join neighbouring runs that lie on one straight line: a speed change."""
    dt = 1.0 / fps
    max_resid = 0.7 * dt if max_resid is None else max_resid  # samples are quantised to dt
    out = []
    for r in runs:
        if out and r.file is not None and out[-1].file == r.file and len(r.ts) + len(out[-1].ts) >= 4:
            prev = out[-1]
            joined = Run(r.file, prev.ts + r.ts, prev.tr + r.tr, prev.dist + r.dist)
            gap = r.tr[0] - prev.tr[-1]
            if 0 < gap < 3 * dt * 4 and joined.residual() <= max_resid:
                out[-1] = joined
                continue
        out.append(r)
    return out


def refine_boundary(final_info, rushes, A, B, tb, fps, log):
    """Exact cut time between matched runs A and B near tb."""
    dt = 1.0 / fps
    lo = math.floor((tb - 3 * dt) * fps) / fps
    lo = max(lo, 0.0)
    n = int(round(6 * dt * fps)) + 1
    fin = frame_hashes(final_info["path"], lo, (n + 0.5) / fps, fps)[:n]
    if len(fin) < 2:
        return tb
    costs = []
    side = []
    for run_ in (A, B):
        a, b = run_.fit()
        r = rushes[run_.file]
        s0 = a * lo + b - 0.3
        rh = frame_hashes(r["path"], s0, a * (n / fps) + 0.6, fps)
        row = []
        for tf, h in fin:
            st = a * tf + b
            near = [(h ^ x).bit_count() for t, x in rh if abs(t - st) <= 1.6 * dt]
            row.append(min(near) if near else MAX_BITS)
        side.append(row)
    dA, dB = side
    best_k, best_c = 0, 10**9
    for k in range(len(fin) + 1):
        c = sum(dA[:k]) + sum(dB[k:])
        if c < best_c:
            best_k, best_c = k, c
    return lo + best_k / fps


PIX_W, PIX_H = 48, 36


def frame_pixels(path, start, dur, fps):
    """Like frame_hashes but returns small grayscale images, for frame-exact alignment."""
    vf = (f"{getattr(path, 'pre', '')}fps={fps},crop=iw:floor(ih*{CROP_TOP}):0:0:exact=1,scale={PIX_W}:{PIX_H}:flags=area,format=gray")
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(start + lead(path) - 0.001, 0):.4f}", "-t", f"{dur:.4f}", "-i", path,
           "-an", "-sn", "-vf", vf, "-f", "rawvideo", "-"]
    data = run(cmd).stdout
    n = PIX_W * PIX_H
    return [(max(start, 0) + i / fps, data[i * n:(i + 1) * n]) for i in range(len(data) // n)]


def ssd(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b))


def refine_edge(final_path, rush_path, tf, pred, fps, rate=1.0, forward=True, frames=10, span=0.35):
    """Source time that shows at final time tf, searched around pred, to the frame."""
    step = 1.0 / fps
    lo = tf + step if forward else tf - (frames + 1) * step
    lo = max(lo, 0.0)
    fin = [(t, nrm(px)) for t, px in frame_pixels(final_path, lo, (frames + 0.5) * step, fps)[:frames]]
    if not fin:
        return pred
    centre = pred + rate * (lo - tf)
    r0 = math.floor((centre - span - 0.1) * fps) / fps  # stay on the frame grid
    rh = [(t, nrm(px)) for t, px in frame_pixels(rush_path, r0, 2 * span + rate * frames * step + 0.3, fps)]
    if not rh:
        return pred
    best_t, best_c = None, None
    for t_r0, _ in rh:
        if abs(t_r0 - centre) > span:
            continue
        c = 0
        for i, (_, px) in enumerate(fin):
            want = t_r0 + i * step * rate
            nearest = min(rh, key=lambda r: abs(r[0] - want))
            c += ssd(px, nearest[1])
        if best_c is None or c < best_c:
            best_t, best_c = t_r0, c
    if best_t is None:
        return pred
    return best_t + rate * (tf - lo)


def alt_sources(run, short, fps, a, top=3, tol=0.2):
    """Where else could this run come from? Peaks in the hash shortlists of its samples: (file, offset b, votes)
    for source = a*final + b, where several samples agree on the offset. In a self-similar rush (a fractal, a
    grid, a crowd) the stretch the matcher chose and the true one both show up here."""
    ks = [round(t * fps) for t in run.ts][::max(1, len(run.ts) // 12)]
    hits = [(fi, j / fps - a * k / fps, k) for k in ks if k < len(short) for fi, j in short[k]]
    found = []
    while hits and len(found) < top:
        best = None
        for fi, b, _ in hits:
            near = [h for h in hits if h[0] == fi and abs(h[1] - b) <= tol]
            votes = len({h[2] for h in near})
            if best is None or votes > best[0]:
                best = (votes, fi, near)
        votes, fi, near = best
        if votes < 2:
            break
        bs = sorted(h[1] for h in near)
        c = bs[len(bs) // 2]
        found.append((fi, c, votes))
        hits = [h for h in hits if not (h[0] == fi and abs(h[1] - c) <= 3 * tol)]
    return found


def span_score(fin, rush_path, a, b, ffps, margin=0.2, bound=None):
    """Mean normalised pixel difference between final frames fin = [(t, nrm pixels)] and the rush at a*t + b, frame
    by frame at full rate, allowing a shift of up to `margin` seconds. Returns (score, shift) or None.

    With `bound`, only a score up to `bound` is of interest: the result is the same as without it, or None if the best
    score is higher. Either way a shift is dropped as soon as it can no longer beat the best one (or the bound)."""
    r0 = max(math.floor((a * fin[0][0] + b - margin - 0.1) * ffps) / ffps, 0.0)
    rh = frame_pixels(rush_path, r0, a * (fin[-1][0] - fin[0][0]) + 2 * margin + 0.3, ffps)
    if not rh:
        return None
    cache = {}
    best = None
    for s in range(-round(margin * ffps), round(margin * ffps) + 1):
        # a mean over at most len(fin) frames cannot end below `limit` once the sum passes limit * len(fin)
        limit = best[0] if best else math.inf
        if bound is not None:
            limit = min(limit, bound)
        stop = (limit + 1e-9) * len(fin)
        ds, total = [], 0.0
        for t, p in fin:
            i = round((a * t + b + s / ffps - r0) * ffps)
            if 0 <= i < len(rh):
                if i not in cache:
                    cache[i] = nrm(rh[i][1])
                ds.append(l1(p, cache[i]))
                total += ds[-1]
                if total > stop:
                    break
        if total <= stop and len(ds) >= 0.8 * len(fin):
            m = sum(ds) / len(ds)
            if best is None or m < best[0]:
                best = (m, s / ffps)
    if best is not None and bound is not None and best[0] > bound:
        return None
    return best


def rival_source(final, r, short, rushes, fps, ffps):
    """A clearly better source for run r than the one it has: (file, b, score, current score), where
    source = a * final + b and a is the run's fitted rate. None to leave the run alone. Reads only."""
    if r.file is None or len(r.ts) < 2:
        return None
    a, b = r.fit()
    alts = [(fi, bb) for fi, bb, _ in alt_sources(r, short, fps, a) if not (fi == r.file and abs(bb - b) <= 0.3)]
    if not alts:
        return None
    t0, t1 = r.ts[0], r.ts[-1]
    if t1 - t0 > 5.0:  # five seconds are evidence enough
        t0, t1 = (t0 + t1) / 2 - 2.5, (t0 + t1) / 2 + 2.5
    frames = frame_pixels(final, t0, t1 - t0 + 0.5 / ffps, ffps)
    fin = [(t, nrm(px)) for t, px in frames[::max(1, len(frames) // 30)]]
    if len(fin) < 2:
        return None
    cur = span_score(fin, rushes[r.file]["path"], a, b, ffps)
    if cur is None:
        cur = (2.0, 0.0)
    bound = min(0.7 * cur[0], cur[0] - 0.05)  # another source must score below this to take over
    if bound <= 0:
        return None
    pick = None
    for fi, bb in alts:
        sc = span_score(fin, rushes[fi]["path"], a, bb, ffps, bound=bound if pick is None else min(bound, pick[0]))
        if sc is not None and (pick is None or sc[0] < pick[0]):
            pick = (sc[0], sc[1], fi, bb)
    if pick is None or not (pick[0] < 0.7 * cur[0] and cur[0] - pick[0] > 0.05):
        return None
    score, shift, fi, bb = pick
    return fi, bb + shift, score, cur[0]


def check_sources(final, runs, short, feats, index, rushes, fps, ffps, log, mapper=map):
    """Re-score where each matched run comes from at full frame rate, against the other sources its samples vote for.

    The matcher compares 4 samples a second at 32x18, and a sample falls up to an eighth of a second away from the
    frame it should meet. On fast, self-similar footage that is enough for a wrong stretch of the same rush to look
    as close as the right one (SSIM 0.5 after a rebuild). At full rate, frame to frame, the right stretch is
    several times closer, so a run moves to another source only when that is clearly the better fit."""
    found = mapper(lambda r: rival_source(final, r, short, rushes, fps, ffps), runs)
    for r, better in zip(runs, found):
        if better is None:
            continue
        fi, b, score, cur = better
        a = r.fit()[0]
        log(f"  run at {r.ts[0]:.2f}s: {os.path.basename(rushes[fi]['path'])} fits better than "
            f"{os.path.basename(rushes[r.file]['path'])} ({score:.3f} against {cur:.3f} at full rate)")
        r.file = fi
        r.tr = [a * t + b for t in r.ts]
        n = len(index[fi][1])
        r.dist = [l1(nrm(feats[round(t * fps)][2]), nrm(index[fi][1][min(max(round(tr * fps), 0), n - 1)]))
                  for t, tr in zip(r.ts, r.tr)]


HOLE_DIST = 0.2  # frame to frame: right pictures of a degraded export score 0.04 mostly, unrelated ones about 1.1


def fill_holes(final, runs, feats, rushes, fps, ffps):
    """Give unmatched samples beside a matched run to that run when the pictures agree frame for frame.

    The matcher compares with rush frames taken 4 a second, so on fast movement the right answer can fall 3 frames from
    every one of them and score as badly as an unrelated frame. The run next to the hole says where to look; there the
    comparison is made at full rate. Flat frames stay unmatched."""
    dt = 1.0 / fps
    for i, r in enumerate(runs):
        if r.file is None or len(r.ts) < 2:
            continue
        a, b = r.fit()
        for j, end in ((i - 1, -1), (i + 1, 0)):  # the unmatched run before takes from its end, the one after its start
            if not 0 <= j < len(runs) or runs[j].file is not None:
                continue
            u = runs[j]
            while u.ts:
                t = u.ts[end]
                k = round(t * fps)
                if abs(t - r.ts[0 if end else -1]) > 1.01 * dt or not 0 <= k < len(feats) \
                        or feats[k][1].bit_count() < MIN_BITS:
                    break
                at_frame = math.ceil((t - 0.001) * ffps) / ffps  # label the frames with their own times
                fin = [(x, nrm(px)) for x, px in frame_pixels(final, at_frame, dt, ffps)]
                got = span_score(fin, rushes[r.file]["path"], a, b, ffps, margin=0.25, bound=HOLE_DIST) if fin else None
                if got is None:
                    break
                u.ts.pop(end), u.tr.pop(end), u.dist.pop(end)
                at = 0 if end else len(r.ts)
                r.ts.insert(at, t), r.tr.insert(at, a * t + b), r.dist.insert(at, got[0])
    return [r for r in runs if r.ts]


def pixel_cut(final, rushes, A, B, tb, ffps, reach=0.75):
    """The cut between matched runs A and B near tb, from the pictures: the time that splits the frames around tb into
    those A's source explains and those B's does. None unless that is clear, so that the caller falls back on scene
    detection. Scene detection alone goes wrong when a source has a cut of its own close to the editor's."""
    lo = math.ceil(max(tb - reach, 0.0) * ffps - 1e-6) / ffps
    fin = [(t, nrm(px)) for t, px in frame_pixels(final, lo, 2 * reach, ffps)]
    quarter = len(fin) // 4
    if quarter < 3:
        return None
    rows = []
    for r, own in ((A, fin[:quarter]), (B, fin[-quarter:])):  # align each source where it is surely the one on screen
        a, b = r.fit()
        path, t0 = rushes[r.file]["path"], own[0][0]
        r0 = max(math.floor((a * fin[0][0] + b - 0.35) * ffps) / ffps, 0.0)
        rh = frame_pixels(path, r0, a * len(fin) / ffps + 0.8, ffps)  # one decode serves alignment and scoring
        got = best_alignment(own, path, a, t0, a * t0 + b, ffps, margin=0.25, decoded=(r0, rh))
        if got is None or got[0] > HOLE_DIST:
            return None
        start = got[1] + a * (fin[0][0] - t0)  # source time under the first frame of the window
        at = [round((start + a * (t - fin[0][0]) - r0) * ffps) for t, _ in fin]
        rows.append([l1(p, nrm(rh[i][1])) if 0 <= i < len(rh) else 2.0 for i, (_, p) in zip(at, fin)])
    dA, dB = rows
    k = min(range(1, len(fin)), key=lambda k: sum(dA[:k]) + sum(dB[k:]))
    near = range(max(k - 3, 0), min(k + 3, len(fin)))
    gain = sum(dB[i] - dA[i] if i < k else dA[i] - dB[i] for i in near) / len(near)
    if sum(dA[:k]) / k > HOLE_DIST or sum(dB[k:]) / (len(fin) - k) > HOLE_DIST or gain < 0.1:
        return None
    return fin[k][0]


ROUND_SPEEDS = (0.25, 0.5, 1.5, 2.0, 3.0, 4.0)


def best_alignment(fin, rush_path, rate, t0, s_in, ffps, margin=0.2, decoded=None):
    """How well the pixels agree with source = start + rate * (final - t0), for the best start within `margin` seconds
    of s_in: (score, start) or None. A retimed line falls between rush frames, so starts are tried an eighth and three
    eighths of a frame either side of each frame. Those never put a sample exactly halfway between two rush frames,
    where rounding noise, not the footage, would decide which one it is compared with. `decoded` is (source time, frames)
    when the caller has the rush frames already."""
    grid, reach = round(s_in * ffps), round(margin * ffps)
    first = max(grid - reach - 2, 0)
    r0, rh = decoded or (first / ffps,
                         frame_pixels(rush_path, first / ffps, rate * (fin[-1][0] - t0) + 2 * margin + 0.3, ffps))
    pixels, dist, tries = {}, {}, []
    for shift in range(-reach, reach + 1):
        for eighths in (-3, -1, 1, 3):
            start = (grid + shift + eighths / 8) / ffps
            ds = []
            for k, (t, p) in enumerate(fin):
                i = round((start + rate * (t - t0) - r0) * ffps)
                if 0 <= i < len(rh):
                    if (k, i) not in dist:
                        if i not in pixels:
                            pixels[i] = nrm(rh[i][1])
                        dist[k, i] = l1(p, pixels[i])
                    ds.append(dist[k, i])
            if len(ds) >= 0.8 * len(fin):
                tries.append((sum(ds) / len(ds), start))
    if not tries:
        return None
    score = min(x for x, _ in tries)
    starts = sorted(at for x, at in tries if x <= score + 1e-12)  # neighbouring starts often pick the same frames
    return score, (starts[(len(starts) - 1) // 2] + starts[len(starts) // 2]) / 2


def snap_speed(final, rush, t0, t1, s_in, s_out, speed, ffps):
    """A retimed clip was almost always set to a round speed in the editor, and the two refined edges give it a little
    off (1.987 for 2x). Return (source in, source out, speed) at the round speed if the whole segment's pixels agree
    at least as well with it, else what came in. Nothing moves by more than a few frames."""
    unchanged = (s_in, s_out, speed)
    dur = t1 - t0
    r = min(ROUND_SPEEDS, key=lambda x: abs(x - speed))
    if r == speed or dur < 1.0 or abs(r - speed) > 0.03 * r or abs(r - speed) * dur > 0.15:
        return unchanged
    frames = frame_pixels(final, t0 + 1 / ffps, dur - 2 / ffps, ffps)  # a frame in from each cut
    fin = [(t, nrm(px)) for t, px in frames[::max(1, len(frames) // 40)]]
    if len(fin) < 2:
        return unchanged
    src_mid = (s_in + s_out) / 2  # both rates pivot on the middle of the segment
    fitted = best_alignment(fin, rush["path"], speed, t0, src_mid - speed * dur / 2, ffps)
    rounded = best_alignment(fin, rush["path"], r, t0, src_mid - r * dur / 2, ffps)
    # on a still shot every alignment scores alike, so a move of more than a few frames is noise and not evidence
    if fitted is None or rounded is None or rounded[0] > fitted[0] or abs(rounded[1] - (src_mid - r * dur / 2)) > 0.1:
        return unchanged
    new_in = rounded[1]
    new_out = new_in + r * dur
    if new_in < -0.5 / ffps or new_out > rush["duration"] + 0.5 / ffps:
        return unchanged
    return max(new_in, 0.0), new_out, r


def source_range(final, rush, t0, t1, a, b, ffps):
    """Source in, source out and speed of the final's [t0, t1], given the matcher's line source = a*final + b."""
    if t1 - t0 <= 0.6:
        return a * t0 + b, a * t1 + b, a
    s_in = refine_edge(final, rush["path"], t0, a * t0 + b, ffps, a, True)
    s_out = refine_edge(final, rush["path"], t1, a * t1 + b, ffps, a, False)
    speed = (s_out - s_in) / (t1 - t0)
    if not speed > 0:  # the two edges are searched alone: on a still picture they can come out in the wrong order
        return a * t0 + b, a * t1 + b, a
    if abs(speed - 1) < 0.03:
        return s_in, s_in + (t1 - t0), 1.0
    return snap_speed(final, rush, t0, t1, s_in, s_out, speed, ffps)


def analyze(final, rush_paths, fps=4.0, match_dist=0.8, log=lambda *_: None, jobs=None, cache=None):
    """The edit of `final` against `rush_paths`. `jobs` is how many ffmpeg processes may run at once (default: one per
    CPU, at most 8); the result does not depend on it. `cache` is a folder where the rushes' fingerprints are kept
    between runs (None: not kept)."""
    jobs = max(1, jobs or min(8, os.cpu_count() or 1))
    with ThreadPoolExecutor(jobs) as pool:  # the threads only wait for ffmpeg and score what it returns
        return _analyze(final, rush_paths, fps, match_dist, log, pool.map, cache)


def _analyze(final, rush_paths, fps, match_dist, log, mapper, cache=None):
    finfo = probe(final)
    rushes = [probe(p) for p in rush_paths]
    log(f"final: {finfo['duration']:.2f}s {finfo['width']}x{finfo['height']} @ {finfo['fps']:.2f}")
    picture = find_bars(final, finfo["width"], finfo["height"], [r["width"] / r["height"] for r in rushes])
    if picture:
        log("black bars around the picture: matching the {}x{} inside them (at {},{})".format(*picture))
        final = Cropped(final, picture)
    log("indexing rushes")
    index = build_rush_index(rushes, fps, log, mapper, cache)
    log("fingerprinting final")
    fh = frame_features(final, 0, None, fps)
    log(f"matching {len(fh)} samples")
    short = shortlists(fh, index)
    samples = match_samples(fh, index, fps, match_dist, log, short)
    runs = merge_ramps(group_runs(samples, fps), fps)
    check_sources(final, runs, short, fh, index, rushes, fps, finfo["fps"], log, mapper)
    runs = grow_runs(runs, fh, index, fps)
    runs = fill_holes(final, runs, fh, rushes, fps, finfo["fps"])
    # tiny runs (< 2 samples) carry too little evidence; fold them into unmatched
    for r in runs:
        if r.file is not None and len(r.ts) < 2:
            r.file = None
    cuts = scene_cuts(final)
    dt = 1.0 / fps

    def between(p, q):
        return pixel_cut(final, rushes, p, q, (p.ts[-1] + dt + q.ts[0]) / 2, finfo["fps"]) \
            if p.file is not None and q.file is not None else None

    # one unmatched sample between two matched runs is usually the sample that straddles their cut
    straddling = [i for i in range(1, len(runs) - 1) if runs[i].file is None and len(runs[i].ts) == 1]
    gone = {i for i, c in zip(straddling, mapper(lambda i: between(runs[i - 1], runs[i + 1]), straddling))
            if c is not None}
    runs = [r for i, r in enumerate(runs) if i not in gone]
    # boundaries between runs
    bounds = [0.0]
    pairs = list(zip(runs, runs[1:]))
    for (p, q), exact in zip(pairs, mapper(lambda pq: between(*pq), pairs)):
        tb = (p.ts[-1] + dt + q.ts[0]) / 2
        snap = min(cuts, key=lambda c: abs(c - tb), default=None)
        if exact is not None:
            tb = exact
        elif snap is not None and abs(snap - tb) <= dt * 1.5:
            tb = snap
        elif p.file is not None and q.file is not None:
            log(f"  refining boundary near {tb:.2f}s")
            tb = refine_boundary(finfo, rushes, p, q, tb, finfo["fps"], log)
        bounds.append(tb)
    bounds.append(finfo["duration"])
    matched = [i for i, r in enumerate(runs) if r.file is not None]
    ranges = dict(zip(matched, mapper(lambda i: source_range(final, rushes[runs[i].file], bounds[i],
                                                             bounds[i + 1], *runs[i].fit(), finfo["fps"]), matched)))
    segs = []
    for i, r in enumerate(runs):
        t0, t1 = bounds[i], bounds[i + 1]
        seg = {"index": i, "final_in": round(t0, 3), "final_out": round(t1, 3)}
        if r.file is None:
            seg.update(kind="unmatched", note="no rush frame resembles this part: title card, graphic, "
                       "generated or reframed footage")
        else:
            mean_d = sum(r.dist) / len(r.dist)
            conf = max(0.0, 1 - mean_d / match_dist)
            s_in, s_out, sp = ranges[i]
            seg.update(kind="matched", rush=rushes[r.file]["path"], src_in=round(s_in, 3), src_out=round(s_out, 3),
                       speed=round(sp, 3), confidence=round(conf, 2), samples=len(r.ts))
        segs.append(seg)
    # subtitles
    cues = []
    for si in finfo["subtitle_streams"][:1]:
        cues = read_srt(final, si)
    for c in cues:
        mid = (c["start"] + c["end"]) / 2
        for s in segs:
            if s["final_in"] <= mid < s["final_out"]:
                c["segment"] = s["index"]
                if s["kind"] == "matched":
                    c["rush"] = s["rush"]
                    c["src_start"] = round(s["src_in"] + (c["start"] - s["final_in"]) * s["speed"], 3)
                    c["src_end"] = round(s["src_in"] + (c["end"] - s["final_in"]) * s["speed"], 3)
                break
    shown = {k: finfo[k] for k in ("path", "duration", "fps", "width", "height", "has_audio")}
    if picture:
        shown["picture"] = picture
    return {"format": EDIT_FORMAT, "final": shown,
            "rushes": [r["path"] for r in rushes], "segments": segs, "subtitles": cues,
            "rush_info": {r["path"]: {k: r[k] for k in ("timecode", "fps", "duration")} for r in rushes},
            "params": {"sample_fps": fps, "match_dist": match_dist}}


def check_edit(edit):
    """What is wrong with an edit.json that was read from disk, as a list of sentences (empty if nothing). Nothing is
    changed: a file from an older uncut still exports and renders, this only says where it may differ from a new one."""
    out = []
    if "format" not in edit:
        out.append("has no format field, so an older uncut wrote it" + (
            "; its EDL and OTIO count from zero at the final's rate, without the rush timecodes"
            if "rush_info" not in edit else "") + "; run 'uncut analyze' again for a current one")
    for s in edit["segments"]:
        sp = s.get("speed")
        if s.get("kind") == "matched" and not (isinstance(sp, (int, float)) and 0 < sp < math.inf):
            out.append(f"segment {s.get('index')}: speed {sp} is not valid (a fit on a still shot can do that); render "
                       "plays it at 1x and the exports write it as it is; run 'uncut analyze' again")
    return out


def fmt(t):
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:05.2f}"


def report(edit):
    L = [f"# Recovered edit of {os.path.basename(edit['final']['path'])}", "",
         "| # | final | rush | source | speed | conf | subtitles |", "|---|---|---|---|---|---|---|"]
    for s in edit["segments"]:
        subs = " / ".join(c["text"] for c in edit["subtitles"] if c.get("segment") == s["index"])[:60]
        if s["kind"] == "matched":
            L.append(f"| {s['index']} | {fmt(s['final_in'])}–{fmt(s['final_out'])} | "
                     f"{os.path.basename(s['rush'])} | {fmt(s['src_in'])}–{fmt(s['src_out'])} | "
                     f"{s['speed']:g}x | {s['confidence']:.2f} | {subs} |")
        else:
            L.append(f"| {s['index']} | {fmt(s['final_in'])}–{fmt(s['final_out'])} | ? | ? | | | {subs} |")
    un = [s for s in edit["segments"] if s["kind"] == "unmatched"]
    L += ["", f"{len(edit['segments']) - len(un)} segments traced to source, {len(un)} unmatched "
          f"({sum(s['final_out'] - s['final_in'] for s in un):.1f}s)."]
    return "\n".join(L) + "\n"


def atempo_chain(a):
    if not (0 < a < math.inf):  # 0 or a negative rate never leaves the loops below
        raise ValueError(f"cannot retime audio at speed {a}")
    parts = []
    while a > 2.0:
        parts.append("atempo=2.0")
        a /= 2.0
    while a < 0.5:
        parts.append("atempo=0.5")
        a /= 0.5
    parts.append(f"atempo={a:.5f}")
    return ",".join(parts)


def render(edit, out, workdir, log=lambda *_: None):
    """Rebuild the video from the rushes. Unmatched parts are copied from the final.

    The rebuilt picture sits on the frame grid of the final: each segment is cut to exactly the number of frames the
    final has there, so the first frame is at 0 and there are no holes or drift. That matters because `verify` pairs
    frames by time, and one frame of error on a fast-moving shot is enough to drop SSIM to 0.5. Two things keep it
    exact. Parts are MOV, whose clock holds the frame times exactly (Matroska rounds them to the millisecond, which adds
    up to half a frame after a few minutes of 24 fps cuts), written with PCM sound (an AAC part is longer than its picture by the encoder padding, which
    moves every later part) and without B-frames (no start delay), and are joined by a stream copy; the sound is
    encoded to AAC once, at the join. And each part is its own ffmpeg process with one input: seeking into the final
    and joining it with the concat filter in one graph hangs ffmpeg 7.1."""
    f = edit["final"]
    W, H, F = f["width"], f["height"], f["fps"]
    w, h, x, y = f.get("picture") or (W, H, "(ow-iw)/2", "(oh-ih)/2")  # where the rushes sit in the frame
    os.makedirs(workdir, exist_ok=True)
    parts, infos = [], {}
    for s in edit["segments"]:
        n = round(s["final_out"] * F) - round(s["final_in"] * F)  # frames of the final this segment covers
        if n <= 0:
            continue
        dur = n / F
        if s["kind"] == "matched":
            src, ss, a = s["rush"], s["src_in"], s["speed"]
            if not (0 < a < math.inf):  # a fit on a near-static shot can come out as 0 or negative: play it at 1x
                log(f"  segment {s['index']}: speed {a:g}x cannot be rendered, using 1x")
                a = 1.0
        else:
            src, ss, a = f["path"], s["final_in"], 1.0
        part = os.path.join(workdir, f"part{s['index']:03d}.mov")
        # an unmatched part comes from the final itself, bars and all
        box = (w, h, x, y) if s["kind"] == "matched" else (W, H, "(ow-iw)/2", "(oh-ih)/2")
        place = (f"scale={box[0]}:{box[1]}:force_original_aspect_ratio=decrease,"
                 f"pad={box[0]}:{box[1]}:(ow-iw)/2:(oh-ih)/2,pad={W}:{H}:{box[2]}:{box[3]}" if box[0] != W or box[1] != H
                 else f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2")
        g = (f"[0:v]setpts=(PTS-STARTPTS)/{a},{place},setsar=1,format=yuv420p,fps={F},"
             f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={n},setpts=PTS-STARTPTS[v]")
        if src not in infos:
            infos[src] = probe(src)
        # -ss keeps the first frame at or after the time given, so ask half a frame early to get the frame nearest to
        # src_in (one that sits a hair before it would be lost). The sound is trimmed back to src_in itself.
        seek = max(ss - 0.5 / infos[src]["fps"], 0)
        if f["has_audio"]:
            tail = f"aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={dur:.6f},asetpts=PTS-STARTPTS[a]"
            g += (f";[0:a]asetpts=PTS-STARTPTS,atrim=start={max(ss, 0) - seek:.6f},asetpts=PTS-STARTPTS,"
                  f"{atempo_chain(a)},{tail}" if infos[src]["has_audio"]
                  else f";anullsrc=r=48000:cl=stereo,{tail}")  # a rush without sound under a final with sound
        cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(seek + lead(src) - 0.001, 0):.4f}", "-t", f"{dur * a + 1:.4f}", "-i", src,
               "-filter_complex", g, "-map", "[v]"]
        cmd += ["-map", "[a]"] if f["has_audio"] else ["-an"]
        cmd += ["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-bf", "0", "-pix_fmt", "yuv420p"]
        if f["has_audio"]:
            cmd += ["-c:a", "pcm_s16le"]
        cmd.append(part)
        p = run(cmd)
        if p.returncode:
            raise RuntimeError(p.stderr.decode()[:500])
        parts.append(part)
        log(f"  rendered segment {s['index']}: {n} frames")
    if not parts:
        raise RuntimeError("nothing to render: every segment is shorter than half a frame")
    lst = os.path.join(workdir, "list.txt")
    with open(lst, "w") as fh:
        fh.writelines(f"file '{os.path.abspath(p)}'\n" for p in parts)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c:v", "copy"]
    cmd += ["-c:a", "aac", "-b:a", "192k"] if f["has_audio"] else ["-an"]
    p = run(cmd + [out])
    if p.returncode:
        raise RuntimeError(p.stderr.decode()[:500])
    return out


def ssim(final, rebuilt, t0, t1, shift=0.0, picture=None):
    """SSIM of final's t0..t1 against rebuilt's, or against the rebuilt's picture `shift` seconds later."""
    crop = f"crop=iw:floor(ih*{CROP_TOP}):0:0"
    bars = "crop={}:{}:{}:{},".format(*picture) if picture else ""  # identical black bars would flatter any score
    # The window is in the final's own time, the same time analyze reports, and both streams are shifted by the same
    # amount. Do not move each stream's first frame to zero: a final whose picture starts at 0.04 s (B-frame delay,
    # audio that starts earlier) would then be compared one frame off, and on fast-moving shots one frame is enough to
    # drop SSIM to 0.5. render() writes its first frame at 0, so the two agree.
    # Seek to a couple of seconds before the window, so a late segment does not decode the whole file to get there.
    # After -ss the timestamps count from the seek point, hence the subtraction.
    at = [max(int(t0 + d) - 2, 0) for d in (0, shift)]
    off = [lead(path) - at[i] for i, path in enumerate((final, rebuilt))]  # picture time to filter time, per input
    chain = lambda i, d: (f"[{i}:v]trim=start={t0 + d + off[i]:.3f}:end={t1 + d + off[i]:.3f},"
                          f"setpts=PTS-({t0 + d + off[i]:.3f})/TB,{bars}scale=320:-2,{crop}")
    p = run(["ffmpeg", "-v", "info", "-ss", str(at[0]), "-i", final, "-ss", str(at[1]), "-i", rebuilt, "-lavfi",
             f"{chain(0, 0)}[a];{chain(1, shift)}[b];[a][b]ssim", "-f", "null", "-"])
    m = re.search(r"All:([0-9.]+)", p.stderr.decode())
    return float(m.group(1)) if m else None


OK_SSIM = 0.9
DEGRADED_SSIM = 0.7  # on the real-footage benchmark correct segments score 0.80 and up, wrong pictures 0.63 and less
SHIFTS = (-5, -2, -1, 1, 2, 5)  # frames
WIDE = (-50, -25, -12, 12, 25, 50)  # frames; tried only on a segment that is not ok, and only where the window fits
TRIM = 5  # frames left out at each end of a segment, so that a shifted window stays inside it
BETTER = 0.01


def verdict(score, aligned, shifted, wide=()):
    """"ok", "degraded" (the right pictures at the right time, of lower quality) or "low". `aligned` and `shifted` are
    the scores of the trimmed window, in place and moved by a few frames; None and [] if it was not measured. `wide` is
    a list of (in place, moved) pairs over windows cut down to fit, for offsets of up to two seconds."""
    if score is None:
        return "low"
    if score > OK_SSIM:
        return "ok"
    if score >= DEGRADED_SSIM and aligned is not None and shifted and None not in shifted:
        if max(shifted) - aligned <= BETTER and all(m is not None and m - w <= BETTER for w, m in wide):
            return "degraded"
    return "low"


def verify(edit, rebuilt):
    res = []
    final, fps, picture = edit["final"]["path"], edit["final"]["fps"], edit["final"].get("picture")
    half = 0.5 / fps  # window edges at mid-frame, so timestamp rounding cannot shift a frame
    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        for s in edit["segments"]:
            if s["final_out"] - s["final_in"] < 0.2:
                continue
            t0, t1 = s["final_in"] - half, s["final_out"] - half
            v = ssim(final, rebuilt, t0, t1, picture=picture)
            aligned, shifted, wide, not_tried = None, [], [], 0.0  # not_tried: seconds of offset the segment was too short for
            a, b = t0 + TRIM / fps, t1 - TRIM / fps
            if v is not None and DEGRADED_SSIM <= v <= OK_SSIM and b - a >= TRIM / fps:
                aligned, *shifted = pool.map(lambda k: ssim(final, rebuilt, a, b, k / fps, picture), (0, *SHIFTS))
                windows = []
                for k in WIDE:  # the moved picture must stay inside the segment, so the window shrinks by |k|
                    wa, wb = a + max(-k, 0) / fps, b - max(k, 0) / fps
                    if wb - wa >= 10 / fps:
                        windows.append((k, wa, wb))
                got = list(pool.map(lambda x: ssim(final, rebuilt, x[1], x[2], x[0] / fps * x[3], picture),
                                    [(k, wa, wb, j) for k, wa, wb in windows for j in (0, 1)]))
                pairs = list(zip(got[0::2], got[1::2]))
                tried = {k for (k, *_), (w, _) in zip(windows, pairs) if w is not None}
                not_tried = max((abs(k) for k in WIDE if k not in tried), default=0) / fps
                wide = [(w, m) for w, m in pairs if w is not None]
            res.append({"segment": s["index"], "kind": s["kind"], "ssim": v, "verdict": verdict(v, aligned, shifted, wide),
                        "not_tried_s": not_tried,
                        "best_shift": max(zip(shifted, SHIFTS))[1] if shifted and None not in shifted and
                        max(shifted) - aligned > BETTER else 0})
    return res


def diff(e1, e2, tol=0.15):
    """Describe how edit e2 differs from edit e1, both recovered against the same rushes."""
    m1 = [s for s in e1["segments"] if s["kind"] == "matched"]
    m2 = [s for s in e2["segments"] if s["kind"] == "matched"]
    name = lambda s: os.path.basename(s["rush"])
    ov = lambda a, b: min(a["src_out"], b["src_out"]) - max(a["src_in"], b["src_in"]) if name(a) == name(b) else 0
    ops, used = [], set()
    # which v1 clip each v2 clip comes from (largest overlap)
    origin = []
    for s in m2:
        best = max(m1, key=lambda a: ov(a, s), default=None)
        origin.append(best if best is not None and ov(best, s) > tol else None)
    # order: longest increasing run of v1 positions is "in place"; the rest moved
    pos = [o["index"] if o else None for o in origin]
    seq = [(i, p) for i, p in enumerate(pos) if p is not None]
    best_run, runs = [], []
    for i, (k, p) in enumerate(seq):  # O(n^2) longest increasing subsequence, n is a few hundred at most
        runs.append(max([r for r in runs[:i] if r[-1][1] <= p], key=len, default=[]) + [(k, p)])
    best_run = max(runs, key=len, default=[])
    in_place = {k for k, _ in best_run}
    parts_of = {}
    for i, o in enumerate(origin):
        if o is not None:
            parts_of.setdefault(o["index"], []).append(i)
    for i, s in enumerate(m2):
        o = origin[i]
        if o is None:
            ops.append({"op": "new", "v2": s["index"], "note": f"{name(s)} {s['src_in']:.2f}-{s['src_out']:.2f} is not in v1"})
            continue
        head, tail = s["src_in"] - o["src_in"], o["src_out"] - s["src_out"]
        sib = parts_of[o["index"]]
        if len(sib) > 1:  # one v1 clip used in several pieces: only its first piece has a head, only its last a tail
            if i != sib[0]:
                head = 0.0
            if i != sib[-1]:
                tail = 0.0
        kind = "kept"
        notes = []
        if head > tol:
            kind = "trimmed"; notes.append(f"{head:.2f}s cut from the start")
        elif head < -tol:
            kind = "extended"; notes.append(f"starts {-head:.2f}s earlier than v1")
        if tail > tol:
            kind = "trimmed" if kind in ("kept", "trimmed") else kind; notes.append(f"{tail:.2f}s cut from the end")
        elif tail < -tol:
            kind = "extended"; notes.append(f"runs {-tail:.2f}s past v1's end")
        if i not in in_place:
            notes.append("moved in the sequence")
            kind = "moved" if kind == "kept" else kind + "+moved"
        ops.append({"op": kind, "v1": o["index"], "v2": s["index"], "note": "; ".join(notes)})
        used.add(o["index"])
    # a v1 clip covered by two v2 clips with a gap between: a jump cut inside it
    for o in m1:
        parts = sorted((s for s in m2 if ov(o, s) > tol), key=lambda s: s["src_in"])
        for a, b in zip(parts, parts[1:]):
            gap = b["src_in"] - a["src_out"]
            if gap > tol:
                ops.append({"op": "jump-cut", "v1": o["index"], "v2": b["index"],
                            "note": f"{gap:.2f}s removed from inside v1 clip {o['index']} "
                                    f"({name(o)} {a['src_out']:.2f}-{b['src_in']:.2f})"})
    for o in m1:
        if o["index"] not in used:
            ops.append({"op": "dropped", "v1": o["index"],
                        "note": f"{name(o)} {o['src_in']:.2f}-{o['src_out']:.2f} ({o['final_out'] - o['final_in']:.1f}s)"})
    ops.sort(key=lambda o: (o.get("v2", 999), o.get("v1", 999)))
    return ops


def diff_report(ops):
    L = ["| v2 clip | v1 clip | change | detail |", "|---|---|---|---|"]
    for o in ops:
        L.append(f"| {o.get('v2', '')} | {o.get('v1', '')} | {o['op']} | {o['note']} |")
    return "\n".join(L) + "\n"


def drop_rate(fps):
    """Drop-frame timecode exists only at 29.97 and 59.94."""
    return any(abs(fps - n * 1000 / 1001) < 0.01 for n in (30, 60))


def _tc(frames, fps, drop=False):
    """Frame count to timecode, wrapping at 24 hours. Drop-frame skips frame numbers (not frames): the first 2 of every
    minute (4 at 59.94), except each tenth minute, so that the clock keeps up with real time."""
    n = int(round(fps))
    f = int(round(frames))
    if drop:
        d = n // 15
        per_min, per_10 = n * 60 - d, n * 600 - 9 * d
        f %= per_10 * 144
        tens, rest = divmod(f, per_10)
        f += 9 * d * tens + (d * ((rest - d) // per_min) if rest >= d else 0)
    else:
        f %= n * 86400
    return f"{f // (n * 3600):02d}:{f // (n * 60) % 60:02d}:{f // n % 60:02d}{';' if drop else ':'}{f % n:02d}"


def tc_frames(tc, fps):
    """(frame count, is drop-frame) for a timecode string at this rate; the inverse of _tc."""
    h, m, sec, f = (int(x) for x in re.split("[:;.]", tc))
    n = int(round(fps))
    drop = tc[-3] in ";." and drop_rate(fps)
    total = (h * 3600 + m * 60 + sec) * n + f
    if drop:
        minutes = h * 60 + m
        total -= n // 15 * (minutes - minutes // 10)
    return total, drop


def _source_clock(edit, path):
    """How to count a source file's frames: (rate, number of its first frame, drop-frame). Edit files written before
    rush_info, and the export itself (unmatched parts), count from zero at the export's rate."""
    info = edit.get("rush_info", {}).get(path)
    if info is None:
        return edit["final"]["fps"], 0, False
    start, drop = tc_frames(info["timecode"], info["fps"]) if info.get("timecode") else (0, False)
    return info["fps"], start, drop


def _reel(path, used):
    stem = re.sub(r"[^A-Za-z0-9]", "", os.path.splitext(os.path.basename(path))[0]).upper()[:8] or "REEL"
    name, i = stem, 1
    while used.setdefault(name, path) != path:  # two rushes must not share a reel name
        i += 1
        name = stem[:8 - len(str(i))] + str(i)
    return name


def to_edl(edit, title=None):
    """CMX3600 EDL. Source timecode is each rush's own: its start timecode plus the position in the file, counted at its
    rate, drop-frame where the rush is. Record timecode starts at zero at the final's rate, drop-frame if that rate has
    it and a rush used does. Unmatched parts point at the export itself (reel FINAL) so the list covers the timeline."""
    fps = edit["final"]["fps"]
    segs = [(n, s) for n, s in enumerate(edit["segments"], 1) if s["final_out"] - s["final_in"] > 0]
    rec_drop = drop_rate(fps) and any(_source_clock(edit, s["rush"])[2] for _, s in segs if s["kind"] == "matched")
    rec = lambda t: _tc(t * fps, fps, rec_drop)
    used, L, mode = {}, [f"TITLE: {title or os.path.splitext(os.path.basename(edit['final']['path']))[0]}"], None
    for n, s in segs:
        if s["kind"] == "matched":
            reel, path, a, b, sp = _reel(s["rush"], used), s["rush"], s["src_in"], s["src_out"], s["speed"]
            rate, start, drop = _source_clock(edit, path)
        else:
            reel, path, a, b, sp = "FINAL", edit["final"]["path"], s["final_in"], s["final_out"], 1.0
            rate, start, drop = fps, 0, rec_drop
        if drop != mode:  # the frame code mode applies to every event after the line
            L += [f"FCM: {'DROP FRAME' if drop else 'NON-DROP FRAME'}"] + ([""] if mode is None else [])
            mode = drop
        src = lambda t: _tc(start + t * rate, rate, drop)
        L.append(f"{n:03d}  {reel:<8} B     C        {src(a)} {src(b)} {rec(s['final_in'])} {rec(s['final_out'])}")
        if abs(sp - 1) > 0.01:
            L.append(f"M2   {reel:<8} {rate * sp:05.1f}                {src(a)}")  # the source's frames per second
        L.append(f"* FROM CLIP NAME: {os.path.basename(path)}")
        if s["kind"] != "matched":
            L.append("* UNMATCHED: no rush found for this part; it points at the export itself")
        else:
            L.append(f"* CONFIDENCE: {s['confidence']}")
        for c in edit.get("subtitles", []):
            if c.get("segment") == s["index"]:
                L.append(f"* SUBTITLE: {c['text']}")
    return "\n".join(L) + "\n"


def to_otio(edit):
    """OpenTimelineIO JSON (Timeline.1) with one video track; speed changes become LinearTimeWarp. A clip's source_range
    is on its media's clock (start timecode included), as is the media's available_range."""
    rt = lambda value, rate: {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": round(value, 3)}
    rng = lambda a, d, rate, start: {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(start + a * rate, rate),
                                     "duration": rt(d * rate, rate)}
    kids = []
    for s in edit["segments"]:
        d = s["final_out"] - s["final_in"]
        if d <= 0:
            continue
        matched = s["kind"] == "matched"
        path = s["rush"] if matched else edit["final"]["path"]
        a = s["src_in"] if matched else s["final_in"]
        sp = s["speed"] if matched else 1.0
        rate, start, _ = _source_clock(edit, path)
        info = edit.get("rush_info", {}).get(path)
        meta = {"uncut": {"kind": s["kind"], "confidence": s.get("confidence"),
                          "subtitles": [c["text"] for c in edit.get("subtitles", []) if c.get("segment") == s["index"]]}}
        kids.append({
            "OTIO_SCHEMA": "Clip.2", "name": os.path.basename(path) + ("" if matched else " (unmatched)"),
            "source_range": rng(a, d, rate, start),  # duration is time on the track; source used is d * time_scalar
            "effects": [{"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "speed", "effect_name": "LinearTimeWarp",
                         "time_scalar": sp, "metadata": {}}] if abs(sp - 1) > 0.01 else [],
            "markers": [], "enabled": True, "metadata": meta,
            "media_references": {"DEFAULT_MEDIA": {"OTIO_SCHEMA": "ExternalReference.1", "name": os.path.basename(path),
                                                   "target_url": os.path.abspath(path), 
                                                   "available_range": rng(0, info["duration"], rate, start) if info else None,
                                                   "available_image_bounds": None, "metadata": {}}},
            "active_media_reference_key": "DEFAULT_MEDIA"})
    track = {"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "children": kids, "markers": [],
             "effects": [], "metadata": {}, "enabled": True, "source_range": None}
    return {"OTIO_SCHEMA": "Timeline.1", "name": os.path.basename(edit["final"]["path"]), "global_start_time": None,
            "metadata": {"generator": "uncut"},
            "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": [track], "markers": [], "effects": [],
                       "metadata": {}, "enabled": True, "source_range": None}}

#!/usr/bin/env python3
"""Build the explainer short for uncut: vertical 1080x1920, 30 fps, narrated, diagrams drawn from the real benchmark.
The video is not in the repository; this script makes it. Three steps:

  1. python docs/make_short.py script OUT_DIR
        writes OUT_DIR/narration.txt, one sentence per paragraph.
  2. synthesise it with Kokoro (voice am_michael, speed 0.9), one WAV per sentence, e.g. with narrate.py from the
     blindhex project:
        python narrate.py OUT_DIR/narration.txt --voice am_michael --model-dir models --speed 0.9 \\
               --keep-scenes --out-dir OUT_DIR/audio
  3. python docs/make_short.py build BENCH_DIR OUT_DIR/audio short/uncut-short.mp4

BENCH_DIR is the output of tests/make_real.py after you ran, inside it (see docs/short.md):
    python -m uncut analyze v1.mp4 rushes/ -o edit_v1.json
    python -m uncut analyze v2.mkv rushes/ -o edit_v2.json
    python -m uncut render  edit_v2.json -o rebuilt_v2.mp4
Needs ffmpeg and ImageMagick (magick). Set UNCUT_FONT to a .ttf/.ttc if the default is not on your machine.
Footage: "Tears of Steel" (c) Blender Foundation | mango.blender.org, CC-BY 3.0. Keep the credit on the last card.
GitHub mark: docs/assets (Octicons, MIT, see the licence file next to it).
"""
import argparse
import array
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from uncut import core  # noqa: E402

W, H, FPS = 1080, 1920, 30
BG, BGH = "0x0e1116", "#0e1116"
PANEL, LINE, FG, ACCENT, DIM, GOOD = "#161c27", "#4a566b", "#f2f2f2", "#ffb000", "#8a94a3", "#57ab5a"
LEAD, GAP, TAIL = 0.3, 0.25, 0.7     # seconds before the first sentence, between sentences, after the last
FADE = 0.3
GHMARK = f"{HERE}/assets/github-mark-white.png"
RUSH_COLORS = {"bridge": "#4e9af1", "sniper": "#e5534b", "trio": "#57ab5a", "street": "#e0a63a",
               "robot": "#b083f0", "office": "#39c5cf"}
FONT = os.environ.get("UNCUT_FONT") or next(
    (f for f in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans.ttf") if os.path.exists(f)), None)
MONO = next((f for f in ("/System/Library/Fonts/Menlo.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
             if os.path.exists(f)), FONT)

# One sentence per audio file. [word](/ipa/) is Kokoro's pronunciation markup.
SCENES = [
    ("hook", ["You have a finished video, compressed and re-cut.", "There is no project file."]),
    ("premise", ["The original footage still exists: the rushes.",
                 "It was edited, exported and cut again, and the project is gone.",
                 "Can the finished video tell you where every piece came from?",
                 "That is what uncut does. It rebuilds the edit, backwards."]),
    ("export", ["The hard part: the export is smaller, compressed and recoloured, with a watermark and captions "
                "on top.", "And clips were dropped, trimmed and swapped."]),
    ("overview", ["Fingerprint the video and the rushes.", "Shortlist, then compare.",
                  "Find the best path through time.", "Read off the cuts and speeds.",
                  "Refine them, and map the subtitles.", "Write the edit, and everything else comes from it."]),
    ("fingerprint", ["First, the fingerprint.",
                     "Each frame becomes a grey image, thirty-two pixels by eighteen. The bottom is ignored, "
                     "and brightness and contrast are removed.",
                     "So re-encoding and colour grading barely matter."]),
    ("shortlist", ["Second, a quick hash shortlists the closest rush frames.", "Then the pixels decide."]),
    ("path", ["Third, the best path through time: the [Viterbi](/vɪtˈɛɹbi/) algorithm.",
              "Staying inside a shot is nearly free. Jumping has a fixed price, so a look-alike frame elsewhere "
              "loses.", "If nothing fits, the frame stays unmatched."]),
    ("cuts", ["A jump in the path is a cut.", "A line at another slope is a speed change.",
              "A double-speed clip comes back at one point nine nine, a half-speed clip at zero point five one."]),
    ("refine", ["Each cut is refined frame by frame, giving exact in and out points.",
                "Subtitles are mapped back to the source too."]),
    ("outputs", ["The result is an edit you can read, an E D L, an Open Timeline I O file, and a diff."]),
    ("verify", ["Then it proves it: it rebuilds the video from the rushes, and scores each segment.",
                "A low score tells you where to look."]),
    ("tested", ["We tested it on six shots from the open film Tears of Steel.",
                "All twelve clips of the degraded export were traced back, within four hundredths of a second.",
                "One film only: camera originals and dissolves are untested."]),
    ("outro", ["It is open source: Python and F F mpeg, no cloud.", "Find it on GitHub: Carlo K slash uncut."]),
]


def run(*c):
    subprocess.run([str(x) for x in c], check=True)


def plain(s):
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)


def dims(p):
    w, h = subprocess.check_output(["magick", "identify", "-format", "%w %h", p]).decode().split()
    return int(w), int(h)


# ---- picture helpers (ImageMagick, because many ffmpeg builds have no drawtext) -----------------------------------
def text_png(path, s, size=52, width=920, color=FG, box=None, font=None, align="center"):
    a = ["magick", "-background", box or "none", "-fill", color, "-font", font or FONT, "-pointsize", size,
         "-size", f"{width}x", "-gravity", align, f"caption:{s}"]
    if box:
        a += ["-bordercolor", box, "-border", "24x16"]
    run(*a, path)
    return (path, *dims(path))


def node_png(path, label, w, h, border, fill, color=FG, size=34):
    run("magick", "-size", f"{w}x{h}", "xc:none", "-fill", fill, "-stroke", border, "-strokewidth", 4,
        "-draw", f"roundrectangle 3,3 {w - 3},{h - 3} 24,24",
        "(", "-background", "none", "-fill", color, "-stroke", "none", "-font", FONT, "-pointsize", size,
        "-size", f"{w - 36}x", "-gravity", "center", f"caption:{label}", ")",
        "-gravity", "center", "-composite", path)


def arrow_png(path, pts, color, dashed=False, width=5):
    m = 30
    x0, y0 = min(p[0] for p in pts) - m, min(p[1] for p in pts) - m
    x1, y1 = max(p[0] for p in pts) + m, max(p[1] for p in pts) + m
    P = [(x - x0, y - y0) for x, y in pts]
    a = ["magick", "-size", f"{x1 - x0}x{y1 - y0}", "xc:none", "-fill", "none", "-stroke", color,
         "-strokewidth", width]
    dash = "stroke-dasharray 16 12 " if dashed else ""
    for p, q in zip(P, P[1:]):
        a += ["-draw", f"{dash}line {p[0]},{p[1]} {q[0]},{q[1]}"]
    (px, py), (qx, qy) = P[-2], P[-1]
    L = math.hypot(qx - px, qy - py) or 1.0
    dx, dy = (qx - px) / L, (qy - py) / L
    bx, by = qx - dx * 28, qy - dy * 28
    a += ["-fill", color, "-strokewidth", 1, "-draw",
          f"polygon {qx},{qy} {bx - dy * 14},{by + dx * 14} {bx + dy * 14},{by - dx * 14}"]
    run(*a, path)
    return path, x0, y0


def compose(path, items):
    cmd = ["magick", "-size", f"{W}x{H}", "xc:none"]
    for p, x, y in items:
        cmd += [p, "-geometry", f"+{x}+{y}", "-composite"]
    run(*cmd, path)
    return path


class Diagram:
    """A mermaid-style flow drawn node by node. Each step adds elements; the newest are lit in the accent colour."""

    def __init__(self, tmp, tag):
        self.tmp, self.tag, self.nodes, self.edges, self.n = tmp, tag, [], [], 0

    def node(self, cx, y, w, h, label, step, kind="normal", size=34, gone=99):
        self.nodes.append(dict(cx=cx, y=y, w=w, h=h, label=label, step=step, kind=kind, size=size, gone=gone))

    def edge(self, pts, step, kind="normal", dashed=False, gone=99):
        self.edges.append(dict(pts=pts, step=step, kind=kind, dashed=dashed, gone=gone))

    def _png(self, key, make):
        self.n += 1
        p = f"{self.tmp}/{self.tag}_e{self.n}.png"
        make(p)
        return p

    def states(self):
        last = max(e["step"] for e in self.nodes + self.edges)
        cache, out = {}, []
        for k in range(last + 1):
            items = []
            for e in self.edges:
                if not e["step"] <= k < e["gone"]:
                    continue
                hot = e["step"] == k and e["kind"] == "normal"
                col = ACCENT if (hot or e["kind"] == "accent") else LINE
                key = (id(e), col)
                if key not in cache:
                    cache[key] = arrow_png(self._png(key, lambda p: None), e["pts"], col, e["dashed"])
                items.append(cache[key])
            for nd in self.nodes:
                if not nd["step"] <= k < nd["gone"]:
                    continue
                hot = nd["step"] == k
                if nd["kind"] == "accent":
                    border, fill, color = ACCENT, "#2a2210", FG
                elif nd["kind"] == "ghost":
                    border, fill, color = DIM, BGH, DIM
                else:
                    border, fill, color = (ACCENT, "#231f12", FG) if hot else (LINE, PANEL, FG)
                key = (id(nd), border)
                if key not in cache:
                    p = self._png(key, lambda p: None)
                    node_png(p, nd["label"], nd["w"], nd["h"], border, fill, color, nd["size"])
                    cache[key] = (p, nd["cx"] - nd["w"] // 2, nd["y"])
                items.append(cache[key])
            out.append(compose(f"{self.tmp}/{self.tag}_state{k}.png", items))
        return out


def grab(src, t, path, w):
    run("ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", src, "-frames:v", 1, "-vf", f"scale={w}:-2", path)
    return path, *dims(path)


def thumb(src, t, path, w, border=None, alpha=1.0):
    grab(src, t, path, w)
    if alpha < 1.0:
        run("magick", path, "-alpha", "set", "-channel", "A", "-evaluate", "multiply", alpha, "+channel", path)
    if border:
        run("magick", path, "-bordercolor", border, "-border", "5", path)
    return path, *dims(path)


# ---- a scene: video layers and picture layers on a timeline set by the narration ---------------------------------
class Scene:
    def __init__(self, name, durs, tmp):
        self.name, self.tmp, self.n = name, tmp, 0
        t, self.start, self.stop = LEAD, [], []
        for d in durs:
            self.start.append(t)
            t += d
            self.stop.append(t)
            t += GAP
        self.dur = math.ceil((self.stop[-1] + TAIL) * FPS) / FPS
        self.vids, self.pngs = [], []

    def at(self, k):
        """Time of sentence k (int), or the time itself (float), seconds from the start of the scene."""
        return k if isinstance(k, float) else max(0.0, self.start[k] - 0.15)

    def file(self, ext="png"):
        self.n += 1
        return f"{self.tmp}/{self.name}_{self.n}.{ext}"

    def video(self, path, ss, chain, x, y):
        self.vids.append((path, ss, chain, x, y))

    def png(self, p, x, y, k=0, until=None, t0=None, fade=FADE, z=1):
        self.pngs.append(dict(p=p, x=x, y=y, t0=self.at(k) if t0 is None else t0,
                              t1=self.dur if until is None else until, fade=fade, z=z))

    def wipe(self, p, t0, t1, x0, w):
        """Reveal the opaque full-frame picture p from left to right between t0 and t1; the strip [x0, x0+w] sweeps."""
        self.pngs.append(dict(p=p, wipe=True, t0=t0, t1=t1, x0=x0, w=w, z=0.5))

    def text(self, s, y, k=0, size=52, width=920, color=FG, box=None, x=None, until=None, font=None, align="center"):
        p, w, h = text_png(self.file(), s, size, width, color, box, font, align)
        self.png(p, (W - w) // 2 if x is None else x, y, k, until)
        return w, h

    def header(self, s):
        self.text(s, 110, 0, size=50, color=ACCENT)

    def states(self, paths, ks):
        for i, p in enumerate(paths):
            end = self.at(ks[i + 1]) + 0.45 if i + 1 < len(paths) else None
            self.png(p, 0, 0, ks[i], until=end)

    def render(self, out):
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={BG}:s={W}x{H}:r={FPS}:d={self.dur}"]
        g, last, i = [], "0:v", 1
        for path, ss, chain, x, y in self.vids:
            cmd += ["-stream_loop", -1, "-ss", ss, "-t", self.dur, "-i", path]
            g.append(f"[{i}:v]{chain},setsar=1,fps={FPS},setpts=PTS-STARTPTS[v{i}]")
            g.append(f"[{last}][v{i}]overlay={x}:{y}[o{i}]")
            last, i = f"o{i}", i + 1
        for L in sorted(self.pngs, key=lambda L: L["z"]):
            cmd += ["-loop", 1, "-framerate", FPS, "-t", self.dur, "-i", L["p"]]
            if L.get("wipe"):
                rw, x0, a, b = L["w"], L["x0"], L["t0"], L["t1"]
                g.append(f"[{i}:v]format=gbrp[pa{i}]")
                g.append(f"color=c=black:s={W}x{H}:r={FPS}:d={self.dur}[mk{i}]")
                g.append(f"color=c=white:s={rw}x{H}:r={FPS}:d={self.dur}[wh{i}]")
                g.append(f"[mk{i}][wh{i}]overlay=x='{x0 - rw}+{rw}*max(0,min(1,(t-{a:.3f})/{b - a:.3f}))':y=0,"
                         f"format=gbrp[mm{i}]")
                g.append(f"[{last}]format=gbrp[la{i}]")
                g.append(f"[la{i}][pa{i}][mm{i}]maskedmerge[o{i}]")
            else:
                f = f"format=rgba,fade=t=in:st={L['t0']:.3f}:d={L['fade']}:alpha=1" if L["fade"] else "format=rgba"
                g.append(f"[{i}:v]{f}[p{i}]")
                g.append(f"[{last}][p{i}]overlay=x={L['x']}:y={L['y']}:enable='between(t,{L['t0']:.3f},{L['t1']:.3f})'"
                         f"[o{i}]")
            last, i = f"o{i}", i + 1
        g.append(f"[{last}]fade=t=in:st=0:d=0.3,fade=t=out:st={self.dur - 0.3:.3f}:d=0.3,format=yuv420p[out]")
        run(*cmd, "-filter_complex", ";".join(g), "-map", "[out]", "-c:v", "libx264", "-crf", 17, "-preset", "medium",
            "-r", FPS, "-an", out)


# ---- shared data from the benchmark run ----------------------------------------------------------------------------
class Data:
    def __init__(self, bench, tmp):
        self.b, self.tmp = bench, tmp
        self.v2, self.reb = f"{bench}/v2.mkv", f"{bench}/rebuilt_v2.mp4"
        self.rush = lambda n: f"{bench}/rushes/{n}.mp4"
        self.rec = self._load("edit_v2.json", self.v2)
        self.v1 = self._load("edit_v1.json", f"{bench}/v1.mp4") if os.path.exists(f"{bench}/edit_v1.json") else None
        self.names = ["bridge", "sniper", "trio", "street", "robot", "office"]
        self.total = self.rec["segments"][-1]["final_out"]
        self._ssim = None

    def _load(self, name, final):
        """The edit files hold the paths they were made with; point them at this folder."""
        e = json.load(open(f"{self.b}/{name}", encoding="utf-8"))
        e["final"]["path"] = final
        for s in e["segments"]:
            if s.get("rush"):
                s["rush"] = self.rush(os.path.basename(s["rush"]).rsplit(".", 1)[0])
        for q in e.get("subtitles", []):
            if q.get("rush"):
                q["rush"] = self.rush(os.path.basename(q["rush"]).rsplit(".", 1)[0])
        return e

    def seg_at(self, t):
        return next(s for s in self.rec["segments"] if s["final_in"] <= t < s["final_out"])

    def ssim(self):
        """Per-segment SSIM: the saved `uncut verify` output (verify_v2.txt) if there is one, else run verify now."""
        if self._ssim is None:
            saved = f"{self.b}/verify_v2.txt"
            if os.path.exists(saved):
                rows = re.findall(r"segment\s+(\d+)\s+\w+\s+ssim=([0-9.]+)", open(saved).read())
                self._ssim = {int(k): float(v) for k, v in rows}
            else:
                self._ssim = {x["segment"]: x["ssim"] for x in core.verify(self.rec, self.reb)}
        return self._ssim

    def plot(self, top, bottom):
        """Geometry of the path plot: lanes of rush time, x = export time."""
        dur = {n: core.probe(self.rush(n))["duration"] for n in self.names}
        gap, un = 26, 40
        k = (bottom - top - un - gap * len(self.names) - gap) / sum(dur.values())
        lane, y = {}, top + un + gap
        for n in self.names:
            lane[n] = (y, dur[n] * k)
            y += dur[n] * k + gap
        return dict(k=k, lane=lane, top=top, un=un, px=70, pw=940)


def name_of(s):
    return os.path.basename(s["rush"]).rsplit(".", 1)[0]


SCENE_FUNCS = {}


def scene(name):
    def deco(f):
        SCENE_FUNCS[name] = f
        return f
    return deco


@scene("hook")
def _hook(c, d):
    c.video(d.v2, 2, "scale=1080:452", 0, 734)
    c.text("A finished video.", 400, 0, 84)
    c.text("Compressed. Re-cut. Captioned.", 1290, 0, 56, 960, DIM)
    c.text("No project file.", 1470, 1, 84, 960, ACCENT)


@scene("premise")
def _premise(c, d):
    g = Diagram(c.tmp, "premise")
    g.node(540, 220, 520, 110, "rushes\n(original footage)", 0)
    g.node(540, 410, 520, 110, "editing project\n(gone)", 1, "ghost")
    g.node(540, 600, 700, 110, "export: compressed,\ndegraded, subtitles", 1)
    g.node(540, 790, 640, 110, "re-cut by the director,\nextra cuts", 1)
    g.node(540, 980, 460, 110, "finished video", 1)
    for a, b in ((330, 410), (520, 600), (710, 790), (900, 980)):
        g.edge([(540, a), (540, b)], 1)
    g.node(540, 1230, 420, 110, "?", 2, "ghost", 60, gone=3)
    g.node(540, 1230, 420, 110, "uncut", 3, "accent", 44)
    g.node(540, 1440, 720, 110, "recovered edit\nedit.json, EDL, OTIO", 3, "accent")
    for st, gone in ((2, 3), (3, 99)):
        g.edge([(540, 1090), (540, 1230)], st, "accent", True, gone)
        g.edge([(280, 275), (110, 275), (110, 1285), (330, 1285)], st, "accent", True, gone)
    g.edge([(540, 1340), (540, 1440)], 3, "accent")
    c.states(g.states(), [0, 1, 2, 3])


@scene("export")
def _export(c, d):
    c.header("The export")
    c.video(d.v2, 6, "scale=1080:452", 0, 230)
    first = ["Half the size: 640x268", "25 fps, not 24", "Heavy compression (crf 34)",
             "Colour change, watermark, burned captions"]
    for i, s in enumerate(first):
        c.png(text_png(c.file(), s, 50, 940)[0], 70, 780 + i * 125, t0=c.start[0] + 1.2 + i * 1.3)
    c.text("Re-cut: 2 dropped, 2 trimmed, 2 swapped, 1 jump cut", 780 + 4 * 125 + 30, 1, 50, 940, ACCENT)


@scene("overview")
def _overview(c, d):
    g = Diagram(c.tmp, "overview")
    g.node(300, 200, 440, 100, "finished video", 0)
    g.node(780, 200, 440, 100, "rushes", 0)
    g.node(300, 360, 440, 110, "fingerprint\n32x18 gray", 1)
    g.node(780, 360, 440, 110, "fingerprint\n+ hash", 1)
    g.edge([(300, 300), (300, 360)], 1)
    g.edge([(780, 300), (780, 360)], 1)
    g.node(540, 530, 800, 110, "shortlist by hash,\ncompare pixels", 2)
    g.edge([(300, 470), (430, 530)], 2)
    g.edge([(780, 470), (650, 530)], 2)
    g.node(540, 700, 800, 100, "best path through time", 3)
    g.edge([(540, 640), (540, 700)], 3)
    g.node(540, 860, 800, 100, "cuts and speed changes", 4)
    g.edge([(540, 800), (540, 860)], 4)
    g.node(540, 1020, 800, 100, "refine in and out points", 5)
    g.edge([(540, 960), (540, 1020)], 5)
    g.node(540, 1180, 800, 100, "map subtitle cues", 5)
    g.edge([(540, 1120), (540, 1180)], 5)
    g.node(540, 1340, 600, 100, "edit.json", 6, "accent", 40)
    g.edge([(540, 1280), (540, 1340)], 6)
    for cx, w, lab in ((130, 200, "EDL"), (370, 200, "OTIO"), (660, 300, "rebuild +\nSSIM check"), (950, 200, "diff")):
        g.node(cx, 1500, w, 100, lab, 6)
        g.edge([(540, 1440), (cx, 1500)], 6)
    c.states(g.states(), [0, c.start[0] + 1.2, 1, 2, 3, 4, 5])


@scene("fingerprint")
def _fingerprint(c, d):
    c.header("1  Fingerprint")
    c.video(d.v2, 24, "scale=1080:452", 0, 230)
    fp = "crop=iw:ih*0.78:0:0,scale=32:18:flags=area,format=gray,scale=1080:608:flags=neighbor,format=yuv420p"
    c.video(d.v2, 24, fp, 0, 790)
    c.text("the export", 692, 0, 34, 900, DIM)
    c.text("what the matcher sees", 1405, 0, 34, 900, DIM)
    c.text("32 x 18 gray pixels", 1460, 1, 50, 900, ACCENT)
    band, bw, bh = text_png(c.file(), "ignored", 34, 1080, FG, "#000000b0")
    c.png(band, (W - bw) // 2, 230 + 452 - bh, 1)
    c.text("A re-encode or a colour grade barely changes it.", 1560, 2, 46, 940)


@scene("shortlist")
def _shortlist(c, d):
    c.header("2  Shortlist")
    te = 10.0
    s = d.seg_at(te)
    best_t = s["src_in"] + (te - s["final_in"]) * s["speed"]
    ex = thumb(d.v2, te, c.file(), 560)
    c.png(ex[0], (W - ex[1]) // 2, 210, 0)
    c.text("export frame", 210 + ex[2] + 12, 0, 34, 900, DIM)
    others = [("sniper", 3.0), ("trio", 6.0), None, ("robot", 7.0), ("office", 12.0), ("street", 22.0)]
    best = (name_of(s), best_t)
    row_y, step = 760, 176
    ap1 = arrow_png(c.file(), [(540, 500), (540, 575)], LINE)
    c.png(ap1[0], ap1[1], ap1[2], t0=c.start[0] + 0.6)
    hp = c.file()
    node_png(hp, "short hash", 360, 90, ACCENT, "#231f12")
    c.png(hp, 360, 580, t0=c.start[0] + 0.6)
    c.text("all the rush frames", row_y - 56, 0, 34, 900, DIM)
    for i, o in enumerate(others):
        n, t = best if o is None else o
        dim = thumb(d.rush(n), t, c.file(), 160, alpha=0.4)
        c.png(dim[0], 20 + i * step, row_y, 0)
        if i in (1, 2, 4):
            hot = thumb(d.rush(n), t, c.file(), 160, border=ACCENT)
            c.png(hot[0], 20 + i * step - 5, row_y - 5, t0=c.start[0] + 2.2)
    ap = arrow_png(c.file(), [(540, 870), (540, 945)], ACCENT)
    c.png(ap[0], ap[1], ap[2], 1)
    cp = c.file()
    node_png(cp, "compare pixels", 560, 90, ACCENT, "#231f12")
    c.png(cp, 260, 950, 1)
    win = thumb(d.rush(best[0]), best[1], c.file(), 560, border=ACCENT)
    c.png(win[0], (W - win[1]) // 2, 1070, 1)
    c.text(f"best match: {best[0]}, {best[1]:.1f} s", 1070 + win[2] + 12, 1, 38, 900, ACCENT)


def plot_layers(c, d, base_y=300, bottom=1560):
    """Draw the recovered edit as a path: one lane per rush, export time along x. Returns (path layer, empty layer)."""
    P = d.plot(base_y, bottom)
    px, pw, tot = P["px"], P["pw"], d.total
    xs = lambda t: px + t / tot * pw
    lanes = ["-fill", PANEL, "-stroke", "none"]
    un_y = P["top"]
    lanes += ["-draw", f"rectangle {px},{un_y} {px + pw},{un_y + P['un']}"]
    for n, (y, h) in P["lane"].items():
        lanes += ["-draw", f"rectangle {px},{y:.0f} {px + pw},{y + h:.0f}"]
    for n, (y, h) in P["lane"].items():
        lanes += ["-fill", DIM, "-font", FONT, "-pointsize", 26, "-annotate", f"+{px + 10}+{y + 30:.0f}", n]
    lanes += ["-fill", DIM, "-annotate", f"+{px + 10}+{un_y + 29}", "unmatched"]
    empty = f"{c.tmp}/plot_empty.png"
    run("magick", "-size", f"{W}x{H}", f"xc:{BGH}", *lanes, empty)
    path = f"{c.tmp}/plot_path.png"
    cmd = ["magick", empty, "-fill", "none", "-stroke", "white", "-strokewidth", 2]
    prev = None
    segs = d.rec["segments"]
    for s in segs:
        if s["kind"] == "matched":
            y, h = P["lane"][name_of(s)]
            a, b = (xs(s["final_in"]), y + s["src_in"] * P["k"]), (xs(s["final_out"]), y + s["src_out"] * P["k"])
        else:
            a, b = (xs(s["final_in"]), un_y + P["un"] / 2), (xs(s["final_out"]), un_y + P["un"] / 2)
        if prev:
            cmd += ["-stroke", "#c9d1dc", "-strokewidth", 2, "-draw",
                    f"stroke-dasharray 8 8 line {prev[0]:.1f},{prev[1]:.1f} {a[0]:.1f},{a[1]:.1f}"]
        col = RUSH_COLORS.get(name_of(s), "#6b7482") if s["kind"] == "matched" else "#6b7482"
        cmd += ["-stroke", col, "-strokewidth", 9, "-draw", f"line {a[0]:.1f},{a[1]:.1f} {b[0]:.1f},{b[1]:.1f}"]
        prev = b
    run(*cmd, path)
    return P, xs, path, empty


@scene("path")
def _path(c, d):
    c.header("3  Best path through time")
    P, xs, path, empty = plot_layers(c, d)
    c.png(empty, 0, 0, 0, fade=0, z=0)
    c.wipe(path, c.start[0] + 0.4, c.stop[1] - 0.2, P["px"] - 14, P["pw"] + 28)
    c.text("export time, left to right", 1600, 0, 34, 900, DIM)
    c.text("each lane is one rush; the line is where the export reads from", 1650, 0, 32, 940, DIM)
    # mark the unmatched title card
    ring = c.file()
    x1 = xs(d.rec["segments"][0]["final_out"])
    run("magick", "-size", f"{int(x1 - P['px']) + 16}x{P['un'] + 16}", "xc:none", "-fill", "none", "-stroke", ACCENT,
        "-strokewidth", 4, "-draw", f"roundrectangle 3,3 {int(x1 - P['px']) + 12},{P['un'] + 12} 8,8", ring)
    c.png(ring, P["px"] - 6, P["top"] - 6, 2)
    c.text("unmatched: a title card", P["top"] - 62, 2, 38, 700, ACCENT, x=P["px"], align="west")


@scene("cuts")
def _cuts(c, d):
    c.header("4  Cuts and speed changes")
    P, xs, path, empty = plot_layers(c, d)
    c.png(path, 0, 0, 0, fade=0, z=0)
    segs = [s for s in d.rec["segments"]]
    circ = c.file()
    cmd = ["magick", "-size", f"{W}x{H}", "xc:none", "-fill", "none", "-stroke", "white", "-strokewidth", 5]
    for s in segs[1:]:
        if s["kind"] != "matched":
            continue
        y, _ = P["lane"][name_of(s)]
        cmd += ["-draw", f"circle {xs(s['final_in']):.1f},{y + s['src_in'] * P['k']:.1f} "
                         f"{xs(s['final_in']) + 14:.1f},{y + s['src_in'] * P['k']:.1f}"]
    run(*cmd, circ)
    c.png(circ, 0, 0, 0)
    c.text("a jump is a cut", 1600, 0, 44, 900, FG)
    hot = c.file()
    cmd = ["magick", "-size", f"{W}x{H}", "xc:none", "-fill", "none", "-stroke", ACCENT, "-strokewidth", 15]
    labels = []
    for s in segs:
        if s["kind"] == "matched" and abs(s["speed"] - 1) > 0.1:
            y, _ = P["lane"][name_of(s)]
            a = (xs(s["final_in"]), y + s["src_in"] * P["k"])
            b = (xs(s["final_out"]), y + s["src_out"] * P["k"])
            cmd += ["-draw", f"line {a[0]:.1f},{a[1]:.1f} {b[0]:.1f},{b[1]:.1f}"]
            labels.append((f"{s['speed']:.2f}x", max(a[0], b[0]) + 36, (a[1] + b[1]) / 2))
    run(*cmd, hot)
    c.png(hot, 0, 0, 1)
    for txt, x, y in labels:
        c.text(txt, int(y) - 40, 2, 56, 200, ACCENT, box=BGH, x=int(min(x, W - 300)))
    c.text("a line at another slope is a speed change", 1660, 1, 40, 940, ACCENT)


@scene("refine")
def _refine(c, d):
    c.header("5  Exact in and out points")
    segs = [s for s in d.rec["segments"] if s["kind"] == "matched"]
    s = segs[2]
    tc = s["final_in"]
    a = thumb(d.v2, tc - 0.06, c.file(), 500)
    b = thumb(d.v2, tc + 0.02, c.file(), 500)
    c.png(a[0], 30, 230, 0)
    c.png(b[0], 550, 230, 0)
    c.text("last frame of one clip", 230 + a[2] + 12, 0, 32, 500, DIM, x=30)
    c.text("first frame of the next", 230 + b[2] + 12, 0, 32, 500, DIM, x=550)
    mm = lambda t: f"{int(t // 60)}:{t % 60:05.2f}"  # noqa: E731
    info = (f"cut at {mm(tc)} in the export\n{name_of(s)}.mp4\nin {mm(s['src_in'])}   out {mm(s['src_out'])}"
            f"   speed {s['speed']:.2f}x")
    c.text(info, 230 + a[2] + 110, 0, 44, 940, FG, align="center")
    cues = d.rec["subtitles"]
    for i, q in enumerate([cues[0], cues[2], cues[5]]):
        y = 980 + i * 190
        c.text(f"“{q['text']}”", y, 1, 46, 940, FG)
        c.text(f"{os.path.basename(q['rush'])}   {mm(q['src_start'])} – {mm(q['src_end'])}", y + 66, 1, 34, 940, ACCENT)
    c.text("subtitles, placed in the source", 900, 1, 38, 940, DIM)


@scene("outputs")
def _outputs(c, d):
    c.header("6  Outputs")
    edl = [ln.split() for ln in core.to_edl(d.rec).splitlines() if ln[:3].isdigit()]
    c.text("edit_v2.edl  (excerpt)", 230, 0, 38, 940, DIM)
    for i, f in enumerate(edl[1:4]):
        y = 320 + i * 200
        c.text(f"{f[0]}  {f[1]}  {f[2]}  {f[3]}", y, 0, 40, 940, FG, font=MONO)
        c.text(" ".join(f[4:8]), y + 60, 0, 29, 1040, ACCENT, font=MONO)
    c.text("edit_v2.otio  OpenTimelineIO", 960, 0, 38, 940, DIM)
    if d.v1:
        ops = core.diff(d.v1, d.rec)
        rows = [next(o for o in ops if o["op"] == k) for k in ("dropped", "trimmed", "moved", "jump-cut")
                if any(o["op"] == k for o in ops)]
        tdiff = c.start[0] + 4.6
        c.text("diff, v1 to v2", 1080, tdiff, 38, 940, DIM)
        for i, o in enumerate(rows):
            note = (o.get("note") or o.get("detail") or "").replace("\n", " ").split(" (")[0]
            c.text(f"{o['op']}: {note}", 1170 + i * 100, tdiff + 0.3 * i, 36, 1000, FG)


@scene("verify")
def _verify(c, d):
    c.header("7  Rebuild and compare")
    c.text("the export, the only input", 190, 0, 34, 900, DIM)
    c.video(d.v2, 12, "scale=1080:452", 0, 240)
    c.text("rebuilt from the rushes and the recovered edit", 705, 0, 34, 900, DIM)
    c.video(d.reb, 12, "scale=1080:452", 0, 755)
    ss = d.ssim()
    keys = sorted(ss)
    base, top, bw, gap = 1590, 1330, 52, 14
    lo, hi = 0.6, 1.0
    x0 = (W - (len(keys) * bw + (len(keys) - 1) * gap)) // 2
    bars = c.file()
    cmd = ["magick", "-size", f"{W}x{H}", "xc:none", "-stroke", "none"]
    for i, k in enumerate(keys):
        v = ss[k] or 0
        h = max(4, (min(max(v, lo), hi) - lo) / (hi - lo) * (base - top))
        cmd += ["-fill", GOOD if v > 0.9 else ACCENT, "-draw",
                f"rectangle {x0 + i * (bw + gap)},{base - h:.0f} {x0 + i * (bw + gap) + bw},{base}"]
    ty = base - (0.9 - lo) / (hi - lo) * (base - top)
    cmd += ["-fill", "none", "-stroke", FG, "-strokewidth", 2, "-draw",
            f"stroke-dasharray 10 8 line {x0 - 10},{ty:.0f} {x0 + len(keys) * (bw + gap)},{ty:.0f}"]
    run(*cmd, bars)
    c.png(bars, 0, 0, 1)
    c.text("SSIM per segment, against the export", 1250, 1, 38, 940, FG)
    c.text("below the line: check it by eye", 1625, 1, 38, 940, ACCENT)


@scene("tested")
def _tested(c, d):
    c.header("8  Tested on a real film")
    for i, n in enumerate(d.names):
        x, y = 36 + (i % 2) * 528, 230 + (i // 2) * 250
        t = thumb(d.rush(n), 4.0, c.file(), 504)
        c.png(t[0], x, y, 0)
        c.text(n, y + t[2] + 6, 0, 30, 500, DIM, x=x)
    lines = ["12 of 12 clips traced to their rush", "in and out points within 0.04 s",
             "speeds found: 1.99x and 0.51x", "9 of 9 subtitle cues placed"]
    for i, s in enumerate(lines):
        c.text(s, 1050 + i * 100, 1, 50, 960, FG)
    c.text("One film, six shots.\nNot camera originals yet.", 1500, 2, 52, 920, ACCENT)


@scene("outro")
def _outro(c, d):
    c.text("uncut", 330, 0, 170, 900)
    mark = c.file()
    run("magick", GHMARK, "-resize", "230x230", mark)
    c.png(mark, (W - 230) // 2, 640, 1)
    c.text("github.com/carlok/uncut", 920, 1, 64, 1000, ACCENT)
    c.text("MIT licence. Python and ffmpeg. No cloud, no keys.", 1050, 1, 40, 940, FG)
    c.text("Footage: Tears of Steel\n(c) Blender Foundation | mango.blender.org | CC-BY 3.0\n"
           "Voice: Kokoro-82M (hexgrad), am_michael", 1380, 0, 32, 1000, DIM)


# ---- audio, timeline, build ----------------------------------------------------------------------------------------
def read_wav(p):
    with wave.open(p, "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2, f"{p}: expected mono 16-bit"
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
        return a, w.getframerate()


def cmd_script(a):
    os.makedirs(a.out, exist_ok=True)
    sents = [s for _, ss in SCENES for s in ss]
    open(f"{a.out}/narration.txt", "w", encoding="utf-8").write("\n\n".join(sents) + "\n")
    print(f"{len(sents)} sentences, {sum(len(plain(s).split()) for s in sents)} words -> {a.out}/narration.txt")


def srt_time(t):
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(round(t % 1 * 1000)):03d}"


def cmd_build(a):
    only = set(a.only.split(",")) if a.only else None
    wavs = sorted(f for f in os.listdir(a.audio_dir) if re.fullmatch(r"scene_\d+\.wav", f))
    nsent = sum(len(ss) for _, ss in SCENES)
    if len(wavs) != nsent:
        sys.exit(f"{a.audio_dir}: {len(wavs)} scene_*.wav but the script has {nsent} sentences")
    tmp = tempfile.mkdtemp(prefix="uncut_short_")
    d = Data(a.bench, tmp)
    parts, audio, sr, srt, cursor, idx = [], array.array("h"), 24000, [], 0.0, 0
    for name, sents in SCENES:
        clips = []
        for _ in sents:
            clip, sr = read_wav(f"{a.audio_dir}/{wavs[idx]}")
            clips.append(clip)
            idx += 1
        if only and name not in only:
            continue
        c = Scene(name, [len(x) / sr for x in clips], tmp)
        SCENE_FUNCS[name](c, d)
        out = f"{tmp}/{name}.mp4"
        c.render(out)
        parts.append(out)
        buf = array.array("h", bytes(2 * round(c.dur * sr)))
        for k, clip in enumerate(clips):
            o = round(c.start[k] * sr)
            buf[o:o + len(clip)] = clip
            srt.append((cursor + c.start[k], cursor + c.stop[k], plain(sents[k])))
        audio.extend(buf)
        cursor += c.dur
        print(f"{name}: {c.dur:.1f} s", file=sys.stderr)
    wav = f"{tmp}/voice.wav"
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(audio.tobytes())
    lst = f"{tmp}/list.txt"
    open(lst, "w").writelines(f"file '{p}'\n" for p in parts)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    run("ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", 0, "-i", lst, "-i", wav, "-c:v", "copy", "-c:a",
        "aac", "-b:a", "160k", "-ar", 48000, "-shortest", "-movflags", "+faststart", a.out)
    open(os.path.splitext(a.out)[0] + ".srt", "w", encoding="utf-8").write(
        "".join(f"{i}\n{srt_time(s)} --> {srt_time(e)}\n{t}\n\n" for i, (s, e, t) in enumerate(srt, 1)))
    if not a.keep:
        shutil.rmtree(tmp)
    else:
        print("kept", tmp, file=sys.stderr)
    print(f"{a.out}  {cursor:.1f} s")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("script", help="write the narration text")
    s.add_argument("out")
    s.set_defaults(f=cmd_script)
    b = sub.add_parser("build", help="render the video")
    b.add_argument("bench")
    b.add_argument("audio_dir")
    b.add_argument("out")
    b.add_argument("--only", help="comma-separated scene names, for quick iteration")
    b.add_argument("--keep", action="store_true", help="keep the temp folder")
    b.set_defaults(f=cmd_build)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()

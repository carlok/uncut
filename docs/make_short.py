"""Build the vertical explainer short (1080x1920, 30 fps, silent, captions only, about 57 s) from a real-footage
benchmark run. The video itself is not in the repository; this script makes it.

usage: make_short.py BENCH_DIR OUT.mp4

BENCH_DIR is the output of tests/make_real.py after you ran, inside it:
    python -m uncut analyze v2.mkv rushes/ -o edit_v2.json
    python -m uncut render  edit_v2.json -o rebuilt_v2.mp4
It must contain v2.mkv, rebuilt_v2.mp4, edit_v2.json and rushes/. The picture is all taken from there, so the clips
in the short are the actual benchmark files, and the timeline is drawn from the actual recovered edit.

Needs ffmpeg and ImageMagick (magick). Set UNCUT_FONT to a .ttf/.ttc file if the default is not on your machine.
The footage is from "Tears of Steel" (c) Blender Foundation | mango.blender.org, CC-BY 3.0: keep the credit on the
last card and in the video description (see docs/short.md).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

D, OUT = sys.argv[1], sys.argv[2]
FONT = os.environ.get("UNCUT_FONT") or next(
    (f for f in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans.ttf") if os.path.exists(f)), None)
if not FONT:
    sys.exit("no font found; set UNCUT_FONT to a .ttf or .ttc file")
for need in ("v2.mkv", "rebuilt_v2.mp4", "edit_v2.json", "rushes"):
    if not os.path.exists(f"{D}/{need}"):
        sys.exit(f"{D}/{need} is missing, see the docstring")

W, H, FPS = 1080, 1920, 30
BG, FG, ACCENT, DIM = "0x0e1116", "#f2f2f2", "#ffb000", "#8a94a3"
FADE = 0.25
TMP = tempfile.mkdtemp(prefix="uncut_short_")
V2, REB = f"{D}/v2.mkv", f"{D}/rebuilt_v2.mp4"
RUSH = lambda n: f"{D}/rushes/{n}.mp4"  # noqa: E731
rec = json.load(open(f"{D}/edit_v2.json", encoding="utf-8"))


def run(*c):
    subprocess.run([str(x) for x in c], check=True)


def text(name, s, size=56, width=920, color=FG, box=None):
    """Caption PNG. Returns (path, w, h). Avoid '%' and a leading '@' in s: ImageMagick reads them as escapes."""
    p = f"{TMP}/{name}.png"
    a = ["magick", "-background", box or "none", "-fill", color, "-font", FONT, "-pointsize", size,
         "-size", f"{width}x", "-gravity", "center", f"caption:{s}"]
    if box:
        a += ["-bordercolor", box, "-border", "24x16"]
    run(*a, p)
    w, h = subprocess.check_output(["magick", "identify", "-format", "%w %h", p]).decode().split()
    return p, int(w), int(h)


def scene(name, dur, vids=(), pngs=()):
    """vids: (path, ss, chain, x, y). pngs: (path, x_or_None_for_centre, y, t0, t1)."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={BG}:s={W}x{H}:r={FPS}:d={dur}"]
    g, last, i = [], "0:v", 1
    for path, ss, chain, x, y in vids:
        cmd += ["-ss", ss, "-t", dur, "-i", path]
        g.append(f"[{i}:v]{chain},setsar=1,fps={FPS},setpts=PTS-STARTPTS[v{i}]")
        g.append(f"[{last}][v{i}]overlay={x}:{y}[o{i}]")
        last, i = f"o{i}", i + 1
    for path, x, y, t0, t1 in pngs:
        cmd += ["-loop", "1", "-framerate", FPS, "-t", dur, "-i", path]
        g.append(f"[{last}][{i}:v]overlay={'(W-w)/2' if x is None else x}:{y}:enable='between(t,{t0},{t1})'[o{i}]")
        last, i = f"o{i}", i + 1
    g.append(f"[{last}]fade=t=in:st=0:d={FADE},fade=t=out:st={dur - FADE}:d={FADE},format=yuv420p[out]")
    p = f"{TMP}/{name}.mp4"
    run(*cmd, "-filter_complex", ";".join(g), "-map", "[out]", "-c:v", "libx264", "-crf", 17, "-preset", "medium",
        "-r", FPS, "-an", p)
    return p


def scale(w, h):
    return f"scale={w}:{h}:flags=bicubic"


def head(name, s):
    return text(name, s, 50, 920, ACCENT)


scenes = []

# 1. hook ---------------------------------------------------------------------------------------------------------
a, b = text("s1a", "A finished film.", 84), text("s1b", "No editing project.", 84, color=ACCENT)
scenes.append(scene("s1", 4, [(V2, 2, scale(1080, 452), 0, 734)],
                    [(a[0], None, 420, 0, 4), (b[0], None, 1290, 1.4, 4)]))

# 2. the export ---------------------------------------------------------------------------------------------------
bullets = ["Half the size: 640x268", "25 fps, not 24", "Heavy compression (crf 34)",
           "Colour change, watermark, burned captions", "Re-cut: 2 dropped, 2 trimmed, 2 swapped, 1 jump cut"]
h = head("s2h", "The export")
pn = [(h[0], None, 170, 0, 7)]
for k, s in enumerate(bullets):
    t = text(f"s2b{k}", s, 50, 940)
    pn.append((t[0], None, 860 + k * 150, 0.4 + k * 0.9, 7))
scenes.append(scene("s2", 7, [(V2, 6, scale(1080, 452), 0, 300)], pn))

# 3. the rushes ---------------------------------------------------------------------------------------------------
names = ["bridge", "sniper", "trio", "street", "robot", "office"]
vids, pn = [], [(head("s3h", "The rushes")[0], None, 170, 0, 6)]
for k, n in enumerate(names):
    x, y = 36 + (k % 2) * 528, 300 + (k // 2) * 290
    vids.append((RUSH(n), 3, scale(504, 210), x, y))
    t = text(f"s3n{k}", n, 34, 500, DIM)
    pn.append((t[0], x + (504 - t[1]) // 2, y + 216, 0, 6))
pn.append((text("s3t", "Six continuous shots, full quality. Everything in the export was cut from these.", 52)[0],
           None, 1280, 0.5, 6))
scenes.append(scene("s3", 6, vids, pn))

# 4. fingerprint --------------------------------------------------------------------------------------------------
fp = "crop=iw:ih*0.78:0:0,scale=32:18:flags=area,format=gray,scale=1080:608:flags=neighbor,format=yuv420p"
pn = [(head("s4h", "Step 1: fingerprint")[0], None, 170, 0, 8),
      (text("s4a", "export frame", 36, 900, DIM)[0], None, 755, 0, 8),
      (text("s4b", "what the matcher sees: 32x18 gray", 36, 900, DIM)[0], None, 1425, 0, 8),
      (text("s4c", "Brightness and contrast are normalised before comparing, so compression and colour grade "
                   "mostly wash out.", 46, 940)[0], None, 1500, 1, 8)]
scenes.append(scene("s4", 8, [(V2, 24, scale(1080, 452), 0, 290), (V2, 24, fp, 0, 800)], pn))

# 5. the path, drawn from the real recovered edit -----------------------------------------------------------------
colors = {"bridge": "#4e9af1", "sniper": "#e5534b", "trio": "#57ab5a", "street": "#e0a63a", "robot": "#b083f0",
          "office": "#39c5cf"}
total = rec["segments"][-1]["final_out"]
TLX, TLW = 60, 960
tl = f"{TMP}/timeline.png"
cmd = ["magick", "-size", f"{TLW}x300", "xc:none"]
for s in rec["segments"]:
    x0, x1 = round(s["final_in"] / total * TLW), round(s["final_out"] / total * TLW)
    col = colors.get(os.path.basename(s.get("rush", "")).rsplit(".", 1)[0], "#555d69")
    cmd += ["-fill", col, "-draw", f"rectangle {x0},100 {max(x1 - 3, x0 + 1)},200"]
run(*cmd, tl)
head_png = f"{TMP}/playhead.png"
run("magick", "-size", "6x300", "xc:white", head_png)
legend = f"{TMP}/legend.png"
cmd = ["magick", "-size", "960x200", "xc:none", "-font", FONT, "-pointsize", "34"]
for k, n in enumerate(names):
    lx, ly = (k % 3) * 320, (k // 3) * 80
    cmd += ["-fill", colors[n], "-draw", f"rectangle {lx},{ly + 8} {lx + 34},{ly + 42}",
            "-fill", FG, "-annotate", f"+{lx + 50}+{ly + 38}", n]
run(*cmd, legend)
pn = [(head("s5h", "Step 2: best path through time")[0], None, 170, 0, 9),
      (text("s5a", "Staying in a shot is cheap. Jumping to another costs.", 48, 940)[0], None, 330, 0.3, 9),
      (tl, TLX, 600, 0, 9), (legend, TLX, 960, 0, 9),
      (text("s5b", "Each jump is a cut. A straight ramp is a speed change.", 48, 940)[0], None, 1290, 4, 9)]
sc = scene("s5", 9, [], pn)
# playhead sweeps the timeline: second pass over the finished scene keeps the helper simple
sc2 = f"{TMP}/s5p.mp4"
run("ffmpeg", "-v", "error", "-y", "-i", sc, "-loop", "1", "-t", 9, "-i", head_png, "-filter_complex",
    f"[0:v][1:v]overlay=x='{TLX}+({TLW}-6)*min(t,9)/9':y=600:shortest=1,format=yuv420p[o]", "-map", "[o]",
    "-c:v", "libx264", "-crf", 17, "-r", FPS, "-an", sc2)
scenes.append(sc2)

# 6. rebuild ------------------------------------------------------------------------------------------------------
pn = [(head("s6h", "Step 3: rebuild and compare")[0], None, 170, 0, 9),
      (text("s6a", "the export (the only input)", 36, 900, DIM)[0], None, 250, 0, 9),
      (text("s6b", "rebuilt from the rushes and the recovered edit", 36, 900, DIM)[0], None, 810, 0, 9),
      (text("s6c", "SSIM per segment tells you which ones to check by eye.", 48, 940)[0], None, 1400, 2, 9)]
scenes.append(scene("s6", 9, [(V2, 12, scale(1080, 452), 0, 305), (REB, 12, scale(1080, 452), 0, 865)], pn))

# 7. results ------------------------------------------------------------------------------------------------------
lines = ["12 of 12 clips traced to their rush", "in and out points within 0.04 s",
         "speed changes found: 1.99x and 0.51x", "9 of 9 subtitle cues placed in the source",
         "EDL and OpenTimelineIO exported"]
pn = [(head("s7h", "Result on the real-footage test")[0], None, 170, 0, 9)]
for k, s in enumerate(lines):
    pn.append((text(f"s7l{k}", s, 54, 940)[0], None, 380 + k * 170, 0.3 + k * 0.7, 9))
pn.append((text("s7n", "One film, six shots. Not camera originals yet.", 50, 900, ACCENT)[0], None, 1330, 4.2, 9))
scenes.append(scene("s7", 9, [], pn))

# 8. end card -----------------------------------------------------------------------------------------------------
pn = [(text("s8a", "uncut", 150)[0], None, 520, 0, 5),
      (text("s8b", "Python and ffmpeg. No cloud, no keys.", 52, 940)[0], None, 800, 0.3, 5),
      (text("s8c", "github.com/carlok/uncut", 62, 960, ACCENT)[0], None, 1000, 0.6, 5),
      (text("s8d", "Footage: Tears of Steel (c) Blender Foundation | mango.blender.org | CC-BY 3.0", 32, 900,
            DIM)[0], None, 1450, 0, 5)]
scenes.append(scene("s8", 5, [], pn))

# concat ----------------------------------------------------------------------------------------------------------
lst = f"{TMP}/list.txt"
open(lst, "w").write("".join(f"file '{p}'\n" for p in scenes))
os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
run("ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", "-movflags", "+faststart", OUT)
shutil.rmtree(TMP)
print(OUT)

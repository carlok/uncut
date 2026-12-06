"""Real-footage benchmark: cut rushes out of a live-action film, build an original cut and a messed-up re-export.

usage: make_real.py SOURCE_FILM OUT_DIR

SOURCE_FILM is "Tears of Steel" (c) Blender Foundation | mango.blender.org, CC-BY 3.0:
    https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov   (372,178,639 bytes, 1280x534, 24 fps)
The shot table below is tied to that exact file.

OUT_DIR/rushes/*.mp4        six continuous shots, native size, high quality
OUT_DIR/v1.mp4              the original edit: title card + 13 clips, one at 2x and one at 0.5x
OUT_DIR/v2.mkv              a later export: half size, 25 fps, crf 34, colour change, watermark, burned captions
                            (one mid-screen), embedded subtitle track; two clips dropped, two trimmed, two swapped,
                            one extra jump cut
OUT_DIR/truth_v1.json, truth_v2.json   the plans: rush, src_in, dur (SOURCE seconds), speed, final_in, final_out.
                            The title card is not listed; it is the first 2 s of both videos.

Captions, watermark and title card are PNGs made with ImageMagick and composited with ffmpeg's overlay filter,
because many ffmpeg builds (Homebrew's, for one) ship without drawtext. Needs ffmpeg and ImageMagick (magick).
Set UNCUT_FONT to a .ttf/.ttc file if the default is not on your machine.
"""
import json
import os
import shutil
import subprocess
import sys

SRC, OUT = sys.argv[1], sys.argv[2]
FONT = os.environ.get("UNCUT_FONT") or next(
    (f for f in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans.ttf") if os.path.exists(f)), None)
if not FONT:
    sys.exit("no font found; set UNCUT_FONT to a .ttf or .ttc file")
W, H, FPS = 1280, 534, 24
TMP = f"{OUT}/_tmp"
os.makedirs(f"{OUT}/rushes", exist_ok=True)
os.makedirs(TMP, exist_ok=True)


def sh(*c):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, c)], check=True)


# ---- 1. rushes: whole continuous shots (found with scene detection, threshold 0.25), 0.5 s trimmed off each end
SHOTS = {  # name: (start, length) in the film
    "bridge": (25.5, 14.2), "sniper": (120.38, 14.0), "trio": (239.17, 13.8),
    "street": (258.42, 30.6), "robot": (445.38, 15.9), "office": (564.79, 22.7),
}
for n, (ss, d) in SHOTS.items():
    p = f"{OUT}/rushes/{n}.mp4"
    if not os.path.exists(p):
        sh("-ss", ss, "-t", d, "-i", SRC, "-c:v", "libx264", "-crf", 14, "-preset", "fast", "-pix_fmt", "yuv420p",
           "-r", FPS, "-c:a", "aac", "-b:a", "160k", p)

# ---- 2. the plans: (rush, src_in, source_seconds, speed). rush None = title card (2 s)
TITLE = (None, 0, 2.0, 1.0)
v1 = [TITLE,
      ("street", 2.0, 5.0, 1), ("bridge", 1.0, 4.0, 1), ("trio", 0.5, 3.5, 1), ("office", 3.0, 5.0, 1),
      ("robot", 2.0, 4.0, 1), ("sniper", 1.0, 4.0, 1), ("street", 14.0, 4.0, 1), ("office", 14.0, 6.0, 2.0),
      ("bridge", 8.0, 2.0, 0.5), ("trio", 8.0, 4.0, 1), ("robot", 9.0, 4.0, 1), ("sniper", 8.0, 4.0, 1),
      ("street", 24.0, 5.0, 1)]
v2 = [TITLE,
      ("street", 2.0, 5.0, 1), ("bridge", 1.0, 4.0, 1),
      ("trio", 1.0, 2.5, 1),                                   # trimmed (was 0.5 + 3.5)
      ("robot", 2.0, 4.0, 1), ("office", 3.0, 5.0, 1),          # swapped
      ("street", 14.0, 1.5, 1), ("street", 17.0, 2.0, 1),       # jump cut inside the old 14.0 + 4.0 clip
      ("office", 14.0, 6.0, 2.0), ("bridge", 8.0, 2.0, 0.5), ("trio", 8.0, 4.0, 1),
      ("sniper", 8.0, 4.0, 1),                                  # the sniper 1.0 and robot 9.0 clips are dropped
      ("street", 24.0, 3.5, 1)]                                 # trimmed (was 5.0)


def out_dur(c):
    return c[2] / c[3]


# ---- 3. overlay images
def png_label(path, text, size, fill="white", under="#000000a0"):
    subprocess.run(["magick", "-background", "none", "-fill", fill, "-font", FONT, "-pointsize", str(size),
                    "-undercolor", under, f"label: {text} ", path], check=True)


subprocess.run(["magick", "-size", f"{W}x{H}", "xc:black", "-fill", "white", "-font", FONT, "-pointsize", "56",
                "-gravity", "center", "-annotate", "+0+0", "A SHORT TEST CUT", f"{TMP}/title.png"], check=True)
png_label(f"{TMP}/wm.png", "MYSTUDIO", 14, "#ffffffa0", "none")
CUES = [(2.5, 5.0, "Where were you last night"), (5.5, 8.0, "I was walking by the river"),
        (8.5, 10.5, "That is not what I heard"), (12.0, 14.5, "Believe what you want"),
        (18.0, 21.0, "The train leaves at nine"), (27.0, 29.0, "Then we have no time"),
        (33.5, 36.5, "Take the long way home"), (38.0, 41.0, "Nobody follows us"), (42.0, 44.0, "Not tonight")]
for i, (_, _, t) in enumerate(CUES):
    png_label(f"{TMP}/cue{i}.png", t, 20)


# ---- 4. export: one pass from the rushes, concat filter, so nothing is encoded twice
def export(plan, path, degrade):
    args, chains, labels = [], [], []
    n_in = 0
    for k, (rush, ss, sd, sp) in enumerate(plan):
        if rush is None:
            args += ["-loop", 1, "-framerate", FPS, "-t", sd, "-i", f"{TMP}/title.png",
                     "-f", "lavfi", "-t", sd, "-i", "anullsrc=r=44100:cl=stereo"]
            chains.append(f"[{n_in}:v]fps={FPS},scale={W}:{H},setsar=1,format=yuv420p[v{k}]")
            chains.append(f"[{n_in + 1}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{k}]")
            n_in += 2
        else:
            args += ["-ss", ss, "-t", sd, "-i", f"{OUT}/rushes/{rush}.mp4"]
            chains.append(f"[{n_in}:v]setpts=(PTS-STARTPTS)/{sp},fps={FPS},scale={W}:{H},setsar=1,format=yuv420p[v{k}]")
            atempo = f"atempo={sp}," if sp != 1 else ""
            chains.append(f"[{n_in}:a]asetpts=PTS-STARTPTS,{atempo}aformat=sample_rates=44100:channel_layouts=stereo[a{k}]")
            n_in += 1
        labels.append(f"[v{k}][a{k}]")
    total = sum(out_dur(c) for c in plan)
    chains.append(f"{''.join(labels)}concat=n={len(plan)}:v=1:a=1[vc][ac]")
    if not degrade:
        chains.append("[vc]null[vout]")
        enc = ["-c:v", "libx264", "-crf", 18, "-c:a", "aac", "-b:a", "128k"]
    else:
        # half size, 25 fps, colour change, watermark, burned captions, then heavy compression
        args += ["-loop", 1, "-framerate", 25, "-i", f"{TMP}/wm.png"]
        wm = n_in
        n_in += 1
        cue_in = []
        for i in range(len(CUES)):
            args += ["-loop", 1, "-framerate", 25, "-i", f"{TMP}/cue{i}.png"]
            cue_in.append(n_in)
            n_in += 1
        chains.append("[vc]fps=25,scale=640:-2:flags=bicubic,eq=saturation=0.85:contrast=1.08:brightness=0.03[b0]")
        chains.append(f"[b0][{wm}:v]overlay=W-w-10:10:shortest=1[b1]")
        cur = "b1"
        for i, ((a, b, _), ci) in enumerate(zip(CUES, cue_in)):
            y = "H*0.45" if i == 3 else "H-h-14"  # one caption mid-screen, to stress the bottom-strip mask
            chains.append(f"[{cur}][{ci}:v]overlay=(W-w)/2:{y}:enable='between(t,{a},{b})':shortest=1[c{i}]")
            cur = f"c{i}"
        chains.append(f"[{cur}]null[vout]")
        enc = ["-c:v", "libx264", "-crf", 34, "-preset", "medium", "-c:a", "aac", "-b:a", "64k"]
    sh(*args, "-filter_complex", ";".join(chains), "-map", "[vout]", "-map", "[ac]", *enc, "-pix_fmt", "yuv420p",
       "-t", round(total, 3), path)
    return total


def truth(plan):
    t, o = 0.0, []
    for rush, ss, sd, sp in plan:
        if rush is not None:
            o.append({"rush": f"{rush}.mp4", "src_in": ss, "dur": sd, "speed": sp,
                      "final_in": round(t, 3), "final_out": round(t + sd / sp, 3)})
        t += sd / sp
    return o


export(v1, f"{OUT}/v1.mp4", False)
enc = f"{TMP}/v2_enc.mp4"
export(v2, enc, True)
srt = "".join(f"{i + 1}\n{int(a // 3600):02d}:{int(a % 3600 // 60):02d}:{a % 60:06.3f} --> "
              f"{int(b // 3600):02d}:{int(b % 3600 // 60):02d}:{b % 60:06.3f}\n{t}\n\n".replace(".", ",")
              for i, (a, b, t) in enumerate(CUES))
open(f"{TMP}/subs.srt", "w").write(srt)
sh("-i", enc, "-i", f"{TMP}/subs.srt", "-map", 0, "-map", 1, "-c", "copy", "-c:s", "srt", f"{OUT}/v2.mkv")
json.dump(truth(v1), open(f"{OUT}/truth_v1.json", "w"), indent=1)
json.dump(truth(v2), open(f"{OUT}/truth_v2.json", "w"), indent=1)
shutil.rmtree(TMP)
print("ok", OUT)

"""Synthetic benchmark.

rushes/R1..R5.mp4   640x360, 30 s each, high quality
v1.mp4              the original edit (10 clips), full quality
v2.mkv              a later export of v1: 480x270, heavy compression, burned captions (bottom and
                    mid-screen), a watermark, an embedded subtitle track, two clips dropped, two trimmed,
                    two swapped, one extra jump cut, shorter overall
truth_v1.json / truth_v2.json   the plans, as (rush, src_in, dur)

usage: make_benchmark.py DIR [R5_SEED]   (default seed 1)
"""
import json
import os
import subprocess
import sys

out = sys.argv[1]
seed = int(sys.argv[2]) if len(sys.argv) > 2 else 1  # R5's pattern; the self-similarity test builds it with seed 2
os.makedirs(f"{out}/rushes", exist_ok=True)
sh = lambda *c: subprocess.run(["ffmpeg", "-v", "error", "-y", *c], check=True)
S = "640x360"
src = {
    "R1": f"mandelbrot=size={S}:rate=25", "R2": f"testsrc2=size={S}:rate=25",
    "R3": f"nullsrc=size={S}:rate=25,format=yuv444p,geq=lum='128+80*sin(X/31+Y/47+T*T/9)+40*sin(X/11-T*1.3)':cb=128:cr=128",
    "R4": f"nullsrc=size={S}:rate=25,format=yuv444p,geq=lum='128+90*sin(hypot(X-320+40*sin(T/3),Y-180)/25-T*1.7)':cb='128+60*sin(X/90+T/2)':cr='128+60*cos(Y/70-T/3)'",
    "R5": f"sierpinski=size={S}:rate=25:seed={seed}",  # without a seed ffmpeg picks a random one: a different R5 every build
}
for i, (n, f) in enumerate(src.items()):
    sh("-f", "lavfi", "-i", f, "-f", "lavfi", "-i", f"aevalsrc='sin(2*PI*({200 + 60 * i}+{7 + i})*t*(1+t/40))':s=48000", "-t", "30",
       "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", f"{out}/rushes/{n}.mp4")

v1 = [("R1", 2, 4), ("R2", 5, 3), ("R3", 1, 5), ("R1", 15, 3), ("R4", 8, 4),
      ("R5", 3, 3), ("R2", 18, 4), ("R3", 12, 3), ("R4", 20, 3), ("R5", 14, 4)]
# v2: drop clips 4 and 9, trim 3 and 7, swap 5 and 6, split 10 with a gap (extra jump cut)
v2 = [v1[0], v1[1], ("R3", 1, 3), v1[5], v1[4], ("R2", 19.5, 2.5), v1[7], ("R5", 14, 2), ("R5", 17.5, 1.5)]


def build(plan, name, vf_extra, crf, size):
    parts = []
    for i, (r, ss, d) in enumerate(plan):
        p = f"{out}/_{name}{i}.mp4"
        sh("-ss", str(ss), "-t", str(d), "-i", f"{out}/rushes/{r}.mp4", "-vf",
           f"scale={size},fps=25,setsar=1", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p",
           "-c:a", "aac", p)
        parts.append(p)
    lst = f"{out}/_{name}.txt"
    open(lst, "w").write("".join(f"file '{os.path.abspath(p)}'\n" for p in parts))
    sh("-f", "concat", "-safe", "0", "-i", lst, "-vf", vf_extra, "-c:v", "libx264", "-crf", str(crf),
       "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", f"{out}/_{name}_enc.mp4")
    for p in parts + [lst]:
        os.remove(p)
    return f"{out}/_{name}_enc.mp4"


def plan_json(plan):
    t, o = 0.0, []
    for r, ss, d in plan:
        o.append({"rush": f"{r}.mp4", "src_in": ss, "dur": d, "final_in": t, "final_out": t + d})
        t += d
    return o


sh_v1 = build(v1, "v1", "null", 18, S)
os.replace(sh_v1, f"{out}/v1.mp4")

cues = [(0.5, 3.5, "Where were you last night"), (4.0, 6.5, "I was walking by the river"),
        (7.0, 9.0, "That is not what I heard"), (10.0, 12.5, "Believe what you want"),
        (13.0, 16.0, "The train leaves at nine"), (16.5, 19.5, "Then we have no time"),
        (20.0, 23.0, "Take the long way home"), (23.5, 27.0, "Nobody follows us")]
srt = "".join(f"{i + 1}\n00:00:{a:06.3f} --> 00:00:{b:06.3f}\n{t}\n\n".replace(".", ",", 2)
              for i, (a, b, t) in enumerate(cues))
open(f"{out}/subs.srt", "w").write(srt)
dt = ["drawtext=text='MYSTUDIO':fontcolor=white@0.6:fontsize=16:x=w-tw-10:y=10"]  # watermark, top right
for i, (a, b, t) in enumerate(cues):
    y = "h*0.45" if i == 3 else "h-th-18"  # one caption mid-screen, to stress the bottom-strip mask
    dt.append(f"drawtext=text='{t}':enable='between(t,{a},{b})':fontcolor=white:fontsize=20:"
              f"box=1:boxcolor=black@0.6:boxborderw=5:x=(w-tw)/2:y={y}")
vf2 = ",".join(dt + ["eq=saturation=0.92:contrast=1.04"])
enc = build(v2, "v2", vf2, 33, "480x270")
sh("-i", enc, "-i", f"{out}/subs.srt", "-map", "0", "-map", "1", "-c", "copy", "-c:s", "srt", f"{out}/v2.mkv")
os.remove(enc)
json.dump(plan_json(v1), open(f"{out}/truth_v1.json", "w"), indent=1)
json.dump(plan_json(v2), open(f"{out}/truth_v2.json", "w"), indent=1)
print("ok", out)

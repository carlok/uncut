"""Build a synthetic project: 3 rushes, a final with known cuts, a speed ramp,
a title card, burned captions and an embedded subtitle track. Writes ground truth."""
import json
import os
import subprocess
import sys

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
sh = lambda *c: subprocess.run(["ffmpeg", "-v", "error", "-y", *c], check=True)
W = "320x240"
srcs = {
    "A.mp4": f"mandelbrot=size={W}:rate=25", "B.mp4": f"testsrc2=size={W}:rate=25",
    "C.mp4": f"life=size={W}:rate=25:mold=10:ratio=0.1:death_color=#C83232:life_color=#00ff00",
}
for i, (n, f) in enumerate(srcs.items()):
    sh("-f", "lavfi", "-i", f, "-f", "lavfi", "-i", f"sine=f={300 + 150 * i}:r=48000", "-t", "20",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", f"{out}/{n}")
# plan: (rush, src_in, dur, speed)  None rush = title card
plan = [("B.mp4", 3.0, 3.0, 1), (None, 0, 1.5, 1), ("A.mp4", 8.0, 2.0, 1),
        ("C.mp4", 2.0, 3.0, 1), ("A.mp4", 12.0, 4.0, 2), ("B.mp4", 14.0, 2.0, 1)]
parts, truth, t = [], [], 0.0
for i, (r, ss, d, sp) in enumerate(plan):
    p = f"{out}/_p{i}.mp4"
    if r is None:
        sh("-f", "lavfi", "-i", f"color=c=navy:s={W}:r=25:d={d}", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
           "-t", str(d), "-vf", "drawtext=text='TITLE':fontcolor=white:fontsize=40:x=(w-tw)/2:y=(h-th)/2",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", p)
    else:
        sh("-ss", str(ss), "-t", str(d * sp), "-i", f"{out}/{r}", "-vf", f"setpts=PTS/{sp},fps=25",
           "-af", "atempo=%s" % sp, "-t", str(d), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", p)
    parts.append(p)
    truth.append({"final_in": t, "final_out": t + d, "rush": r, "src_in": ss, "speed": sp})
    t += d
open(f"{out}/list.txt", "w").write("".join(f"file '{os.path.abspath(p)}'\n" for p in parts))
sh("-f", "concat", "-safe", "0", "-i", f"{out}/list.txt", "-c", "copy", f"{out}/_raw.mp4")
srt = ("1\n00:00:00,500 --> 00:00:02,500\nHello from rush B\n\n2\n00:00:03,200 --> 00:00:04,200\nTitle card words\n\n"
       "3\n00:00:05,000 --> 00:00:06,500\nFractal zoom\n\n4\n00:00:12,000 --> 00:00:14,000\nFast part\n")
open(f"{out}/subs.srt", "w").write(srt)
sh("-i", f"{out}/_raw.mp4", "-vf",
   "drawtext=text='burned caption':fontcolor=white:fontsize=22:box=1:boxcolor=black@0.7:x=(w-tw)/2:y=h-40",
   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "copy", f"{out}/_burn.mp4")
sh("-i", f"{out}/_burn.mp4", "-i", f"{out}/subs.srt", "-c", "copy", "-c:s", "srt", f"{out}/final.mkv")
json.dump(truth, open(f"{out}/truth.json", "w"), indent=1)
for p in parts + [f"{out}/_raw.mp4", f"{out}/_burn.mp4", f"{out}/list.txt"]:
    os.remove(p)

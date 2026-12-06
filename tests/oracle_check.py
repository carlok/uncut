"""Control for `uncut verify`: render the TRUE plan with uncut's own renderer, score it with uncut's own verify,
and put it next to the SSIM of the reconstructed edit.

verify compares against the export, and render does not recreate a colour grade, a frame-rate change, a watermark or
a mid-screen caption. So a perfect reconstruction can still score under 0.9. If the true plan scores the same as the
recovered one on a segment, the shortfall comes from the export, not from the reconstruction.

usage: oracle_check.py BENCH_DIR     (after make_real.py and `uncut analyze` + `uncut render` for v2)
needs BENCH_DIR/edit_v2.json, BENCH_DIR/rebuilt_v2.mp4, BENCH_DIR/truth_v2.json
"""
import copy
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uncut import core  # noqa: E402

D = sys.argv[1]
rec = json.load(open(f"{D}/edit_v2.json"))
truth = json.load(open(f"{D}/truth_v2.json"))
fps = rec["final"]["fps"]

oracle = copy.deepcopy(rec)
title = rec["segments"][0]
segs = [{"index": 0, "final_in": 0.0, "final_out": title["final_out"], "kind": "unmatched"}]
matched = [s for s in rec["segments"] if s["kind"] == "matched"]
assert len(matched) == len(truth), "the recovered edit must have one segment per true clip"


def on_grid(t_true, t_rec):
    """Final-time boundary on the export's frame grid. A 24 fps cut lands between two frames of a 25 fps export
    (13.5 s is frame 337.5); either neighbour is a fair reading, so take the recovered one when it is within a frame.
    Only the boundary time is borrowed from the recovery; rush, source range and speed come from the truth."""
    return t_rec if abs(t_rec - t_true) <= 1 / fps + 1e-6 else round(t_true * fps) / fps


for i, (t, r) in enumerate(zip(truth, matched), start=1):
    fi, fo = on_grid(t["final_in"], r["final_in"]), on_grid(t["final_out"], r["final_out"])
    segs.append({"index": i, "final_in": fi, "final_out": fo, "kind": "matched",
                 "rush": f"{D}/rushes/{t['rush']}", "src_in": t["src_in"], "src_out": t["src_in"] + t["dur"],
                 "speed": t["speed"]})
oracle["segments"] = segs

with tempfile.TemporaryDirectory() as td:
    core.render(oracle, f"{td}/oracle.mp4", td)
    a = {x["segment"]: x["ssim"] for x in core.verify(oracle, f"{td}/oracle.mp4")}
b = {x["segment"]: x["ssim"] for x in core.verify(rec, f"{D}/rebuilt_v2.mp4")}
print("| segment | true plan | recovered | difference |")
print("|---|---|---|---|")
for k in sorted(a):
    print(f"| {k} | {a[k]:.4f} | {b[k]:.4f} | {b[k] - a[k]:+.4f} |")

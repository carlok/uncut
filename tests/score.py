"""Run uncut on the benchmark and score it against the known plans.
usage: score.py BENCH_DIR"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uncut import core  # noqa: E402

D = sys.argv[1]
rushes = sorted(f"{D}/rushes/{f}" for f in os.listdir(f"{D}/rushes"))
log = lambda *a: print(*a, file=sys.stderr)
for name in ("v1.mp4", "v2.mkv"):
    truth = json.load(open(f"{D}/truth_{name[:2]}.json"))
    edit = core.analyze(f"{D}/{name}", rushes, log=log)
    json.dump(edit, open(f"{D}/edit_{name[:2]}.json", "w"), indent=2)
    open(f"{D}/edit_{name[:2]}.md", "w").write(core.report(edit))
    print(f"\n=== {name}: truth {len(truth)} clips, recovered {len(edit['segments'])} segments")
    ok = 0
    for t in truth:
        t0, t1 = t["src_in"], t["src_in"] + t["dur"]
        cands = [s for s in edit["segments"] if s["kind"] == "matched" and os.path.basename(s["rush"]) == t["rush"]]
        ov = lambda s: min(t1, s["src_out"]) - max(t0, s["src_in"])
        s = max(cands, key=ov, default=None)
        if s is None or ov(s) <= 0:
            print(f"  MISS  {t['rush']} src {t0}-{t1}: nothing recovered from that source range")
            continue
        din, dout = s["src_in"] - t0, s["src_out"] - t1
        good = abs(din) <= 0.1 and abs(dout) <= 0.1
        ok += good
        print(f"  {'ok  ' if good else 'WRONG'} {t['rush']} src {t0:>5}-{t1:<5} -> {s['src_in']:.2f}-{s['src_out']:.2f} "
              f"(in {din:+.2f}, out {dout:+.2f})  at {s['final_in']:.2f}-{s['final_out']:.2f}  conf {s['confidence']}")
    print(f"  {ok}/{len(truth)} clips recovered with in/out within 0.1 s")
    print(f"  segments recovered: {len(edit['segments'])} (truth {len(truth)})")

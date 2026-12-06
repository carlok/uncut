# Handoff: uncut

Goal: recover the edit (timeline/project) of a re-exported short film from its rushes, when the export has
noise (embedded or burned subtitles, watermark, lower resolution, heavy compression) and a different edit
(cuts, drops, trims, swaps). Output: edit.json/md, EDL (CMX3600), OTIO, rebuild + SSIM verify, diff of two edits.

State: working. Tested on synthetic data (`python -m unittest tests.test_roundtrip tests.test_benchmark`, about 2
minutes, needs ffmpeg with drawtext; the Homebrew ffmpeg on the dev machine has none, so these two cannot run there)
and on six shots of one live-action film (`tests/make_real.py`, `tests/test_real.py`, results in `examples/real/`;
12/12 clips of the messed-up export recovered; needs ImageMagick, not drawtext). Published at github.com/carlok/uncut.
The benchmark film is not in the repo; the README links to it.
Also in the repo: a Dockerfile (works with Docker and Podman, both checked), mermaid diagrams in the README, and
docs/make_short.py, which builds a 2 min 54 s narrated vertical explainer (Kokoro am_michael, as in the blindhex
project; needs espeak-ng and the kokoro package, see docs/short.md) from a benchmark run (the video is git-ignored, only the
script and docs/short.md are published). GitHub topics are set on the repo.

Matcher (uncut/core.py): 32x18 gray fingerprint of top 78% of frame -> hash shortlist -> normalised pixel L1 ->
Viterbi over time (jump cost, step-change cost, back-projected candidates) -> runs -> ramp merge -> grow into
unmatched neighbours -> boundary refine (scene cut snap or frame-exact) -> edge refine on pixels.

Known weak spots / next steps, in priority order:
1. Real footage, done once (see State). Still open: camera originals (start timecode, long takes), a dissolve, a
   locked-off shot, and material longer than a minute.
1a. Speed segments: the 2x clip came back at 1.987x with its in-point 0.04 s late, and that is the one segment where
   the recovered edit scores below the true plan (0.88 vs 0.90). Snapping speed to a nearby round value, or refining
   the in-point of a speed segment against pixels, should close it.
1b. `verify` exits 1 on a perfect reconstruction of a degraded export: the true plan scores 0.85 and 0.80 on two
   segments too (`tests/oracle_check.py`). Likely causes, not yet isolated: colour grade, watermark, mid-screen caption,
   25 vs 24 fps resampling. Options: compare with luma and contrast normalised as the matcher does, or report the
   score relative to an oracle-style ceiling.
1c. The container `test` target (Debian ffmpeg 7.1.6, `docker build --target test`) passes every matching assertion of
   test_roundtrip and test_benchmark but fails the last one, SSIM > 0.9 per segment: 0.88-0.93 and 0.51-0.98, the two
   lowest on rush R5 (fine pattern). Spot-checked frames line up, so it looks like a verify/SSIM problem, same family
   as 1b. Not isolated: run the oracle control on the synthetic benchmark, and find what changed from the first run
   (0.94-0.99). Do not loosen the tests until that is known.
2. Audio fingerprint matching (subtitles never touch audio; fixes static/dark shots). Needs numpy or a Goertzel bank.
3. Auto-detect letterbox bars / aspect change, and optional --crop; mask subtitle regions that are not at the bottom.
4. EDL source timecode offset for rushes with camera start timecode; export of colour/titles is out of scope.
5. Speed: matching is brute force (export samples x all rush frames); add an index if rushes are hours long.
6. Licence: MIT, added after publishing (see LICENSE). The benchmark film stays CC-BY 3.0.

Benchmark scratch dirs (bench, bench2, dbg*) lived in the session scratchpad and are not in the zip; regenerate with
`python tests/make_benchmark.py DIR` then `python tests/score.py DIR`.

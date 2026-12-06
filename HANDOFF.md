# Handoff: uncut

Goal: recover the edit (timeline/project) of a re-exported short film from its rushes, when the export has
noise (embedded or burned subtitles, watermark, lower resolution, heavy compression) and a different edit
(cuts, drops, trims, swaps). Output: edit.json/md, EDL (CMX3600), OTIO, rebuild + SSIM verify, diff of two edits.

State: working. Tested on synthetic data (`python -m unittest tests.test_roundtrip tests.test_benchmark`, about 2
minutes, needs ffmpeg with drawtext; the Homebrew ffmpeg on the dev machine has none, so run them in the container:
`docker build --target test -t uncut-test . && docker run --rm uncut-test`, which passes)
and on six shots of one live-action film (`tests/make_real.py`, `tests/test_real.py`, results in `examples/real/`;
12/12 clips of the messed-up export recovered; needs ImageMagick, not drawtext). Published at github.com/carlok/uncut.
The benchmark film is not in the repo; the README links to it.
Also in the repo: a Dockerfile (works with Docker and Podman, both checked), mermaid diagrams in the README, and
docs/make_short.py, which builds a 2 min 54 s narrated vertical explainer (Kokoro am_michael, as in the blindhex
project; needs espeak-ng and the kokoro package, see docs/short.md) from a benchmark run (the video is git-ignored, only the
script and docs/short.md are published). GitHub topics are set on the repo.
Repo hygiene: CONTRIBUTING, SECURITY (private vulnerability reporting), CODE_OF_CONDUCT, issue forms, PR template,
CITATION.cff, Dependabot (actions, Docker base image), and `.github/workflows/ci.yml` (compile and CLI start on Python
3.10, 3.12, 3.14; the container tests). Actions are pinned by commit SHA; Dependabot keeps them current.

Matcher (uncut/core.py): 32x18 gray fingerprint of top 78% of frame -> hash shortlist -> normalised pixel L1 ->
Viterbi over time (jump cost, step-change cost, back-projected candidates) -> runs -> ramp merge -> source check at
full frame rate against the shortlist's other offsets -> grow into unmatched neighbours -> boundary refine (scene cut
snap or frame-exact) -> edge refine on pixels.

Known weak spots / next steps, in priority order:
1. Real footage, done once (see State). Still open: camera originals (start timecode, long takes), a dissolve, a
   locked-off shot, and material longer than a minute.
1a. Speed segments: the 2x clip came back at 1.987x with its in-point 0.04 s late, and that is the one segment where
   the recovered edit scores below the true plan (0.88 vs 0.90). Snapping speed to a nearby round value, or refining
   the in-point of a speed segment against pixels, should close it.
1b. `verify` exits 1 on a perfect reconstruction of a degraded export: the true plan scores 0.85 and 0.80 on two
   segments too (`tests/oracle_check.py`). Timing is ruled out (clean-strip SSIM peaks at zero offset on every
   segment). Left: the colour grade (`render` does not redo it) and crf 34, not separated. Options: compare with luma
   and contrast normalised as the matcher does, or report the score relative to an oracle-style ceiling.
1c. Synthetic tests in the container: fixed, all pass. Three faults had made the SSIM > 0.9 check fail (0.51-0.93):
   R5 (`sierpinski`) had a random seed, now `seed=1`; `probe` trusted a container frame rate of 24.92 for a 25 fps
   export with two timestamp holes (now snapped to a standard rate, duration from the last packet); `render` did not
   produce a clean frame grid and `verify` re-zeroed each stream (both rewritten, see core.py). Open from it:
   (i) Fixed: with R5 seed=2 the last clip (R5 17.5-19.0) was matched to R5 9.6-11.1; the carpet is self-similar and
   the 4 samples/s, 32x18 comparison cannot tell the stretches apart. `check_sources` in core.py now re-scores each run
   against the other sources its hash shortlists vote for, frame by frame at 48x36 (the true stretch scores 0.04-0.06,
   the wrong one 0.22), and moves the run if another source is < 0.7x as far and 0.05 better. Seeds 1, 2, 3 all pass
   (min SSIM 0.95). tests.test_benchmark covers seeds 1 and 2 (`test_r5_seed_2_stays_on_the_right_stretch`);
   `python tests/make_benchmark.py DIR 3` builds another. Not covered: a run that is wrong in only
   part of its length, and a true source that is absent from the shortlists (hash too far off).
   (ii) Next to a hole in the export's timestamps the boundary can land one frame late (24.68 for a cut measured at
   24.64), enough to cost SSIM 0.1 on R5; unmatched-segment seeks into an mkv hang ffmpeg 7.1.6 when joined with the
   concat filter in one graph, which is why `render` runs one ffmpeg per part.
2. Audio fingerprint matching (subtitles never touch audio; fixes static/dark shots). Needs numpy or a Goertzel bank.
3. Auto-detect letterbox bars / aspect change, and optional --crop; mask subtitle regions that are not at the bottom.
4. EDL source timecode offset for rushes with camera start timecode; export of colour/titles is out of scope.
5. Speed: matching is brute force (export samples x all rush frames); add an index if rushes are hours long.
6. Licence: MIT, added after publishing (see LICENSE). The benchmark film stays CC-BY 3.0.

Benchmark scratch dirs (bench, bench2, dbg*) lived in the session scratchpad and are not in the zip; regenerate with
`python tests/make_benchmark.py DIR` then `python tests/score.py DIR`.

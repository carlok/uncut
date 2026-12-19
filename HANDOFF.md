# Handoff: uncut

Goal: recover the edit (timeline/project) of a re-exported short film from its rushes, when the export has
noise (embedded or burned subtitles, watermark, lower resolution, heavy compression) and a different edit
(cuts, drops, trims, swaps). Output: edit.json/md, EDL (CMX3600), OTIO, rebuild + SSIM verify, diff of two edits.

State: working. `tests.test_units` and `tests.test_cli` need no ffmpeg. Tested on synthetic data (`python -m unittest
tests.test_roundtrip tests.test_benchmark`, about 2 minutes, needs ffmpeg with drawtext; the Homebrew ffmpeg on the dev machine has none, so run them in the container:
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
3.10, 3.12, 3.14, 3.15, plus tests.test_units and tests.test_cli; the container tests, on the image's Python 3.15). Actions are pinned by commit SHA; Dependabot keeps them current.

Matcher (uncut/core.py): 32x18 gray fingerprint of top 78% of frame -> hash shortlist -> normalised pixel L1 ->
Viterbi over time (jump cost, step-change cost, back-projected candidates) -> runs -> ramp merge -> source check at
full frame rate against the shortlist's other offsets -> grow into unmatched neighbours -> boundary refine (scene cut
snap or frame-exact) -> edge refine on pixels -> retimed clips take a nearby round speed if the pixels agree (`snap_speed`).
Rush indexing, the source check and the edge refinement run in a thread pool (`--jobs`); the result does not depend on it.

Known weak spots / next steps, in priority order:
0. Clock (fixed): times count from the first picture frame. ffmpeg counts `-ss` and filter timestamps from the start of
   the file, so `lead(path)` is added to every seek and taken off every timestamp read back (scene cuts, subtitles,
   `verify`'s trim, mkv duration). Any new ffmpeg call that deals in times must do the same. It had shown as cuts one
   frame late and six `low` segments on `v2.mkv` in the container only, because ffmpeg 7.1.6 reports that file as
   starting at -0.023 s (AAC priming) and 9.0.2 at 0. `tests.test_roundtrip.LateStart` forces it on any build.
1. Real footage: the benchmark (see State) and `tests/make_hard.py` (dissolve, locked-off, letterbox, similar takes,
   five minutes; results in the README). Still open: camera originals, and an EDL with timecode opened in a real editor.
   Five-minute cuts (seeds 1-4) went from 95-99% to 99.75-100% of frames right with three fixes: `exact=1` on the 78%
   crop (without it the export and a rush of another size kept different slices, and slow pans slid 2-3 frames),
   `fill_holes` and `pixel_cut`. Still lost: a clip none of whose 4 samples/s finds a rush frame (no neighbour to grow
   from); indexing rushes denser than the export would address it.
   Measured and left alone: after the verify and cache changes, seeds 1-4 lose 0, 0, 18 and 5+1 frames of about 7200
   each (0.08% overall), so a denser re-sample of lost stretches has nothing worth its complexity to win.
1a. Speed segments: round speeds are used when the pixels agree at least as well; the 2x and 0.5x clips of both real
   exports are exact. (The 2x clip of `v2` used to stick at 1.987x; that was the inexact crop, not the footage.)
1b. `verify` has three verdicts (`verdict` in core.py); it used to fail correct segments of a degraded export, where
   compression (half size, crf 34) and overlays pull SSIM to 0.80. The 0.7 floor rests on one film. Known false
   accepts: a nearly identical take (0.82). Offsets of 12, 25, 50 frames are tried too (window shrunk by the offset); with
   in points 2 s late 1 of 12 segments still reads `degraded` (2.5 s long, too short for a 2 s offset), and now says
   so: `not_tried_s` in the result, "too short to rule out an offset of up to 2 s" on the line. `--strict` fails on `degraded` too.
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
1d. `grow_runs` only takes a neighbour of one sample: it reads the far end of the neighbouring run (`end` is 0 for the
   run before and -1 for the run after; the ends are swapped), so a stretch of two or more unmatched samples is left
   to `fill_holes`. It has been so since the first commit. Swapping them (an expected-failure test in
   `tests.test_units.Grow` states the intent) makes `tests.test_roundtrip` lose a segment (5 of 6): the limit of 1.0
   is loose, unrelated frames score about 1.1. Retune the limit with the swap, then check the benchmark, `test_real`
   and the five-minute seeds before changing it.
2. Audio fingerprint matching (subtitles never touch audio; fixes static/dark shots). Needs numpy or a Goertzel bank.
3. Letterbox and pillarbox bars are removed when the picture inside has a rush's shape (`find_bars`). Still open:
   an optional --crop for other reframing; mask subtitle regions that are not at the bottom.
4. Timecode: done (`start_timecode`, `rush_info` in edit.json, `_tc`/`tc_frames`). The M2 speed value is in the rush's
   frames per second like the source timecode (was the final's rate); check with an editor on mixed rates.
   Export of colour and titles is out of scope.
5. Performance: matching (brute force, samples x rush frames) is about 1 s for a 45 s export against an hour of rushes,
   so it is not the bottleneck at this length; it will matter for long exports. The cost is ffmpeg decoding, now run in
   parallel. Rush fingerprints are cached in `$XDG_CACHE_HOME/uncut` (`--no-cache`; key = path, mtime, size, rate, crop, lead).
6. Licence: MIT, added after publishing (see LICENSE). The benchmark film stays CC-BY 3.0.

Benchmark scratch dirs (bench, bench2, dbg*) lived in the session scratchpad and are not in the zip; regenerate with
`python tests/make_benchmark.py DIR` then `python tests/score.py DIR`.

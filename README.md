# uncut

[![CI](https://github.com/carlok/uncut/actions/workflows/ci.yml/badge.svg)](https://github.com/carlok/uncut/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

Recover the edit of a finished video. Give it the final file and the folder of raw footage; it works out which
rush each part came from, the exact in/out points, speed changes, which parts it could not trace, and, if the
final has an embedded subtitle track, where each subtitle line sits in the source footage.

Then it proves it: it rebuilds the video from the rushes and scores every segment against the original with SSIM.

Standard library Python 3.10+ and FFmpeg only. No cloud, no keys.

```
python -m uncut analyze final.mkv rushes/ -o edit.json   # also writes edit.md; -j N limits parallel ffmpegs
python -m uncut export  edit.json --format edl           # CMX3600 EDL for Premiere, Resolve, Avid...
python -m uncut export  edit.json --format otio          # OpenTimelineIO JSON
python -m uncut render  edit.json -o rebuilt.mp4          # rebuild from the rushes
python -m uncut verify  edit.json rebuilt.mp4             # SSIM per segment, ok / degraded / low; exit 1 on low
python -m uncut diff    edit_v1.json edit_v2.json         # how a later export differs from the original cut
```

Nothing needs installing to run it from a checkout. `pip install .` (or `pipx install .`) also gives an `uncut` command
with the same arguments; it adds no dependency, and `uncut --version` says which version it is. To install a release
without cloning:

```
pipx install git+https://github.com/carlok/uncut@v0.1.0
```

What changed in each release is in [CHANGELOG.md](CHANGELOG.md).

`edit.md` looks like:

| # | final | rush | source | speed | conf | subtitles |
|---|---|---|---|---|---|---|
| 0 | 0:00.00–0:03.04 | B.mp4 | 0:02.96–0:06.00 | 1x | 0.94 | Hello from rush B |
| 1 | 0:03.04–0:04.56 | ? | ? | | | Title card words |
| 4 | 0:09.56–0:13.56 | A.mp4 | 0:12.00–0:20.00 | 2x | 0.97 | Fast part |

`verify` gives each segment a verdict:

- `ok`: SSIM above 0.9;
- `degraded`: 0.7 to 0.9, and moving the rebuilt picture by 1, 2, 5, 12, 25 or 50 frames either way does not fit better (the far offsets only where the
  segment is long enough to hold them: about 2.8 s for the 2 s one, and a shorter segment says "too short to rule out an
  offset of up to 2 s"). This is what a correct segment of a heavily compressed export looks like;
- `low`: anything else. If another offset fits better, it is printed.

It exits 1 if any segment is `low`; with `--strict`, on `degraded` too. `degraded` is not proof: a very similar take, or
the right shot at the wrong moment when little changes in it, can score that way (see [Limits](#limits-read-these)).

`export` uses each rush's start timecode (MOV, MP4, MXF, MKV), drop-frame included, and counts source frames at the
rush's own rate. Edit files written by older versions export as before: from zero, at the final's rate. `edit.json` has a
`format` field (2 now); a file without it, or with a speed that is not positive, still works and prints a warning that
says so, and a file from a newer uncut is refused.

## Docker or Podman

The `Dockerfile` (Python 3.15 and Debian's ffmpeg, about 790 MB) works with both runtimes. The working directory in
the container is `/work`, so mount your footage there and use relative paths:

```
docker build -t uncut .                 # podman build -t uncut .
docker run --rm -v "$PWD":/work uncut analyze final.mkv rushes/ -o edit.json
podman run --rm -v "$PWD":/work:Z uncut export edit.json --format edl
```

On both exports of the real-footage test, Debian's ffmpeg 7.1.6 in the container gives the same edit as Homebrew's
9.0.2 on the host.

All times in an edit count from the first picture frame, of the export and of each rush. Sound often starts a little
earlier (AAC does), which moves ffmpeg's own timestamps; `uncut` takes that out.

## Where this came from

It started with a video that had been compressed, degraded and exported with subtitles embedded. The director had
then re-cut it, adding extra cuts of their own, so the file had no direct link to the editing project it came from:
no project file, no timeline, nothing to open in an editor. The original footage still existed.

The goal was to work backwards from that one flattened file. Find where every cut falls. Find which original clip
each piece came from, and the exact time frame inside it. Then build the editing project again, with every segment
pointing back at its source clip. The embedded subtitles turned out to be useful too: each line can be placed in
the source footage, not just in the export.

```mermaid
flowchart LR
    RU["rushes<br/>(original footage)"] --> PRJ["editing project<br/>(not available)"]
    PRJ --> EXP["export: compressed, degraded,<br/>subtitles embedded"]
    EXP --> RC["director re-cuts it,<br/>extra cuts"]
    RC --> FIN["final file"]
    FIN -. uncut .-> OUT["recovered edit<br/>edit.json, EDL, OTIO"]
    RU -. uncut .-> OUT
```

`uncut` is that tool. It has not been run on that original project. The [real footage](#real-footage) section below
recreates the situation with a public short film: rushes cut from the film, an original edit, and a later,
degraded and re-cut export, with the answer known in advance.

## How it works

1. If the export has black bars and its shape inside them is that of a rush, cut them off. Fingerprint every rush and the export: a 32x18 grayscale image of the top 78% of the frame (so captions
   at the bottom are ignored), plus a difference hash of it for cheap shortlisting.
2. For each sample of the export, shortlist the nearest rush frames by hash, then compare pixels after
   removing brightness and contrast, so a re-encode, a grade or a different resolution does not matter.
3. Decode the best path through time (Viterbi): continuing a shot is nearly free, a jump costs a fixed
   price, "unmatched" is always available. A look-alike frame elsewhere loses to the frame that continues
   the shot. Cuts are the places where the path jumps; a straight ramp is a speed change.
4. Re-score each run at full frame rate against the other sources its samples voted for, and move it only if
   another source fits clearly better. Four samples a second are too coarse to tell two stretches of a
   self-similar rush apart.
5. Give unmatched samples beside a matched shot to that shot if the frames agree one for one (on fast movement all of
   the 4 rush frames a second can be too far off). Put each cut where one source's frames hand over to the next's,
   falling back on ffmpeg's scene detection, then refine each segment's source in/out against real pixels. A retimed
   clip that comes out near a round speed (0.5x, 2x...) takes that speed if its pixels agree at least as well.
6. Read the embedded subtitle stream and map each cue to rush and source time.

```mermaid
flowchart TD
    F["final video"] --> FP1["fingerprint<br/>32x18 gray, top 78%"]
    R["rushes"] --> FP2["fingerprint<br/>+ difference hash"]
    FP1 --> M["shortlist by hash,<br/>compare pixels without<br/>brightness and contrast"]
    FP2 --> M
    M --> V["Viterbi path over time<br/>(jump cost, unmatched allowed)"]
    V --> G["group into runs,<br/>ramps are speed changes"]
    G --> S["re-score each run's source<br/>at full frame rate"]
    S --> B["refine cuts and<br/>source in/out on pixels"]
    B --> C["map subtitle cues<br/>to rush time"]
    SUB["subtitle track"] --> C
    C --> E["edit.json + edit.md"]
    E --> X["export: EDL, OTIO"]
    E --> RR["render from rushes"] --> VV["verify: SSIM per segment"]
    E --> D["diff against<br/>another edit"]
```

## The benchmark

`tests/make_benchmark.py` builds five rushes, an original cut `v1` (10 clips) and a later export `v2`:
480x270 instead of 640x360, heavy compression, a colour change, a watermark, burned captions (one mid-screen),
an embedded subtitle track, two clips dropped, two trimmed, two swapped and one jump cut inside a clip. The
tool is given only `v2` and the rushes (see `examples/benchmark/`):

- all 9 clips of `v2` are recovered with in/out within 0.1 s; `v1` gives 10/10;
- `diff v1 v2` reports the 2 dropped clips, the 2 trims, the moved clip, the jump cut and the extension;
- the rebuilt video scores SSIM 0.95 to 0.99 per segment against the export (measured with Debian's ffmpeg 7.1.6, R5
  seeded 1, 2 or 3, see [Test](#test));
- EDL and OTIO load in OpenTimelineIO (checked with its CMX3600 adapter).

Three separate generations of the benchmark gave identical segment counts. Earlier versions of the matcher
did not: matching frame by frame, then without contrast normalisation, then without looking ahead, each
failed on some of the clips.

## Real footage

`tests/make_real.py` cuts six continuous shots out of a live-action film as rushes (bridge, sniper, trio, street,
robot, office), builds an original cut `v1` (a title card and 13 clips, one at 2x and one at 0.5x) and a later
export `v2`: 640x268 instead of 1280x534, 25 fps instead of 24, crf 34, a colour change, a watermark, burned
captions (one mid-screen), an embedded subtitle track, two clips dropped, two trimmed, two swapped and one jump
cut inside a clip. The tool is given only the export and the rushes. Results are in `examples/real/`:

- all 13 clips of `v1` and all 12 of `v2` are recovered with in/out within 0.02 s; the title card is reported as
  unmatched, as it should be;
- the 2x and 0.5x clips come back at exactly those speeds in both exports;
- `diff v1 v2` reports the 2 dropped clips, the 2 trims, the swap, the jump cut and the extension;
- all 9 subtitle cues land on the right segment;
- the EDL carries both speed changes as `M2` lines and the OTIO has 13 clips.

`verify` passes `v2` (exit 0) with segments 5 and 6 as `degraded`, at SSIM 0.85 and 0.80. `tests/oracle_check.py`
renders the true plan with the same code and scores it the same way, and gets the same figure as the recovered edit to
four decimals on all 13 segments. So the ceiling comes from the export. It is not timing: a strip of the picture with no
caption or watermark scores best at zero frames of offset on every segment. Nor is it the colour grade: matching the
export's brightness, contrast and colour first raises SSIM by 0.007 at most. What is left is the compression (half size,
crf 34) and what is drawn on top, which `render` does not redo. Table in `examples/real/oracle_vs_recovered.md`.

**The film is not in this repository.** It is *Tears of Steel*, (c) Blender Foundation | [mango.blender.org](https://mango.blender.org/),
licensed [CC-BY 3.0](https://creativecommons.org/licenses/by/3.0/). To rebuild the benchmark, download the 720p
file yourself (372,178,639 bytes) and point the script and the test at it:

```
curl -LO https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov
python tests/make_real.py tears_of_steel_720p.mov bench_real      # needs ImageMagick; writes rushes, v1, v2, truth
python tests/score.py bench_real
```

`tests/make_hard.py` builds harder cases from the same film and prints what comes out:

| case | result |
|---|---|
| one-second cross-dissolve | both rushes found; one hard cut, 0.12 s after the middle of the dissolve |
| locked-off camera (a skyline with a rocket rising) | found, in point exact |
| letterboxed export (1280x534 inside 1280x720) | exact, after the bar removal this case led to |
| two nearly identical takes | the right one is found; `verify` would accept the other as `degraded` (0.82) |
| two other similar pairs | the right one is found; `verify` rejects the other (0.43, 0.62) |
| four five-minute exports, 75 to 77 clips from 9 one-minute rushes (`UNCUT_SEED=1` to `4`) | 100, 100, 99.75 and 99.92% of frames trace to the right source within a frame and a half (black frames and the film's title card, reported unmatched by design, not counted). No wrong speeds. `analyze` 42 to 61 s |

`tests/test_real.py` does the same end to end and is skipped unless `UNCUT_REAL_SOURCE` points at the file. The
shot table in `tests/make_real.py` is tied to that exact file. `examples/real/compare.jpg` contains a few frames
from the film, under the same licence.

## Limits (read these)

- Tested on synthetic projects (`tests/`) and on six shots of one live-action film (above). Not yet tried on camera
  originals, or on anything longer than five minutes. A shot where nothing at all moves cannot be placed in time by
  picture alone.
- `verify` averages over a segment, so a part of one can be wrong and hide in the mean. Small timing errors on slow
  shots can still score above 0.9. On the real test, moving every in point 2 s late left 1 of 12 segments `degraded`
  (one of 2.5 s, too short to look 2 s away) and the rest `low`.
- Flat frames (title cards, black, fades) carry no signal and are reported as `unmatched`; they are copied from
  the final when you render.
- Reframed, zoomed, mirrored, colour-graded or picture-in-picture footage is not matched; the fingerprint
  assumes the picture is geometrically the same as the rush.
- A dissolve comes back as a hard cut, a few frames from its middle, and is not reported as a transition.
- Speed is estimated as one constant rate per segment. Ramps inside a segment are not modelled.
- Cuts shorter than about 0.4 s may be merged into their neighbours at the default `--fps 4`; raise `--fps`
  if you need them (slower).
- Matching compares every final sample with every rush frame, so cost grows with rush hours times final
  length. Fine for minutes of final over hours of rushes; not for a feature film.
- Audio is not used to match. It is assumed to travel with its picture when rendering. Matching audio
  fingerprints would help most on static or dark shots and is the next obvious addition.
- Timecode has been tested on files written by ffmpeg, not on camera originals, and no EDL that mixes frame rates or
  drop and non-drop frame has been opened in an editing program. Speed changes are written as `M2` lines. Colour, titles and transitions are not exported.

## Test

```
python -m unittest tests.test_units tests.test_cli             # no ffmpeg, a few seconds
python -m unittest tests.test_roundtrip tests.test_benchmark   # needs ffmpeg with drawtext; about 2 minutes
UNCUT_REAL_SOURCE=tears_of_steel_720p.mov python -m unittest tests.test_real   # needs ImageMagick, not drawtext; about 1 minute
docker build --target test -t uncut-test . && docker run --rm uncut-test        # unit and synthetic tests with Debian's ffmpeg, then a coverage report
```

The container target exists for machines whose ffmpeg has no drawtext (Homebrew's, for one). The tests pass there, with
Debian's ffmpeg 7.1.6. Its first run did not: every matching assertion passed but the last check, that every
segment's SSIM is above 0.9, failed (0.88 to 0.93 in `test_roundtrip`, 0.51 to 0.98 in `test_benchmark`). That was
three separate faults, and a fourth that showed on one seed of R5 only. All four are fixed:

- **R5 was random.** ffmpeg's `sierpinski` source picks a new seed on every run, so the benchmark's R5 was a different
  picture each build. `tests/make_benchmark.py` now passes `seed=1`.
- **A wrong frame rate.** ffmpeg 7.1.6 leaves two missing frames in the timestamps of `v2.mkv`, so ffprobe reports
  24.92 fps for a 25 fps video. uncut used that as its frame grid, which drifts a frame every 13 s: the last clips'
  boundaries came out one or two frames late. The same holes made "frame count / rate" two frames short as a duration,
  so the last segment was cut short. `probe` now snaps a rate within 1% of a standard one (24, 25, 29.97...) and takes
  the duration from the end of the last packet.
- **A rebuild that was not on the frame grid.** `render` joined separately encoded AAC parts with a stream copy; the
  encoder padding put the rebuilt picture at 0.061 s and left five one-frame holes, and `verify` moved each stream's
  first frame to zero before pairing, which is a frame off when the export's picture starts at 0.04 s. One frame is
  enough to take SSIM on a fast-moving pattern to 0.5. `render` now cuts each segment to exactly the frames the final
  has there (PCM sound, no B-frames, one ffmpeg per part, stream-copied together, sound encoded once), and `verify`
  compares in the final's own time.
- **A self-similar rush.** With R5 seeded 2 the last clip came back as R5 9.6 to 11.1 s instead of 17.5 to 19.0 s and
  scored 0.55. The matcher compares four samples a second at 32x18, and a sample can sit an eighth of a second from
  the frame it should meet. On a zooming fractal that is enough for a wrong stretch of the same rush to look as close
  as the right one (0.07 to 0.22 against 0.20 to 0.22 on the last clip's samples). Frame to frame at 48x36 the right
  stretch is far closer: 0.04 to 0.06 against 0.22. `analyze` now collects the other sources a run's hash shortlists
  vote for (`alt_sources`), re-scores them at full frame rate (`span_score`) and moves the run only when one fits
  clearly better (`check_sources`).

How I know: a plan built by matching every export frame to rush frames (not from the recovered edit) scores 0.95 to 0.99
on all nine segments through the new `render` and `verify`. With the matcher fix, R5 seeds 1, 2 and 3 all pass (lowest
segment 0.948, 0.957 and 0.949) and the last clip lands within 0.06 s of its true source in point. Seed 1 was my first
choice, not picked for passing; seed 2 is the one that failed before the fix, and `tests.test_benchmark` now builds it
and checks it too (`python tests/make_benchmark.py DIR 3` builds any other seed). `tests.test_real` still passes (12 of
12 clips).

## Speed

`analyze` runs its ffmpeg work in parallel (`--jobs`, by default one per CPU up to 8; the result does not depend on it). The rushes' fingerprints are kept in
`$XDG_CACHE_HOME/uncut` (`~/.cache/uncut`), keyed by file, size, modification time and sampling, so a second export
over the same rushes skips that decoding; `--no-cache` turns it off.
On an 11-core Mac the two real-footage exports (55 s and 44 s, against six rushes, 111 s in all) take 13 to 15 s each. Most of
that is ffmpeg decoding: matching takes about a second even with an hour of rushes.

## The explainer short

[docs/make_short.py](docs/make_short.py) builds a narrated vertical video, 2 min 54 s, that explains the theory step
by step (fingerprint, shortlist, best path through time, cuts and speeds, outputs, rebuild and check), with animated
diagrams drawn from a real benchmark run. The voice is synthetic: Kokoro-82M (hexgrad, Apache-2.0), voice
`am_michael`. [docs/short.md](docs/short.md) has the build steps, the storyboard and the text to upload with it. The
video itself is not in the repository. The GitHub mark in it is from Octicons (MIT, licence in `docs/assets`).

## Contributing

Bug reports and footage that fails are the most useful thing. [CONTRIBUTING.md](CONTRIBUTING.md) says what to include
and how to run the tests; [SECURITY.md](SECURITY.md) says how to report a vulnerability privately; everyone taking part
follows the [code of conduct](CODE_OF_CONDUCT.md). CI runs the container tests on every push and pull request.

## Licence

The code is MIT, see `LICENSE`. The film used for the real-footage benchmark, and the frames from it in
`examples/real/compare.jpg`, stay under their own licence, CC-BY 3.0 (see above).

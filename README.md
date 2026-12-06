# uncut

Recover the edit of a finished video. Give it the final file and the folder of raw footage; it works out which
rush each part came from, the exact in/out points, speed changes, which parts it could not trace, and, if the
final has an embedded subtitle track, where each subtitle line sits in the source footage.

Then it proves it: it rebuilds the video from the rushes and scores every segment against the original with SSIM.

Standard library Python 3.10+ and FFmpeg only. No cloud, no keys.

```
python -m uncut analyze final.mkv rushes/ -o edit.json   # also writes edit.md
python -m uncut export  edit.json --format edl           # CMX3600 EDL for Premiere, Resolve, Avid...
python -m uncut export  edit.json --format otio          # OpenTimelineIO JSON
python -m uncut render  edit.json -o rebuilt.mp4          # rebuild from the rushes
python -m uncut verify  edit.json rebuilt.mp4             # SSIM per segment, exit 1 if any is below 0.9
python -m uncut diff    edit_v1.json edit_v2.json         # how a later export differs from the original cut
```

`edit.md` looks like:

| # | final | rush | source | speed | conf | subtitles |
|---|---|---|---|---|---|---|
| 0 | 0:00.00–0:03.04 | B.mp4 | 0:02.96–0:06.00 | 1x | 0.80 | Hello from rush B |
| 1 | 0:03.04–0:04.56 | ? | ? | | | Title card words |
| 4 | 0:09.56–0:13.56 | A.mp4 | 0:12.00–0:19.96 | 1.99x | 0.92 | Fast part |

## Docker or Podman

The `Dockerfile` (Python 3.12 and Debian's ffmpeg, about 790 MB) works with both runtimes. The working directory in
the container is `/work`, so mount your footage there and use relative paths:

```
docker build -t uncut .                 # podman build -t uncut .
docker run --rm -v "$PWD":/work uncut analyze final.mkv rushes/ -o edit.json
podman run --rm -v "$PWD":/work:Z uncut export edit.json --format edl
```

On the real-footage test, Debian's ffmpeg 7.1.6 in the container gave the same 13 segments, rushes and source ranges
as Homebrew's 9.0.2 on the host. Final-time boundaries came out 0.02 s later and the 2x clip at 1.998x instead of
1.987x, so expect a frame of difference between ffmpeg builds.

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

1. Fingerprint every rush and the export: a 32x18 grayscale image of the top 78% of the frame (so captions
   at the bottom are ignored), plus a difference hash of it for cheap shortlisting.
2. For each sample of the export, shortlist the nearest rush frames by hash, then compare pixels after
   removing brightness and contrast, so a re-encode, a grade or a different resolution does not matter.
3. Decode the best path through time (Viterbi): continuing a shot is nearly free, a jump costs a fixed
   price, "unmatched" is always available. A look-alike frame elsewhere loses to the frame that continues
   the shot. Cuts are the places where the path jumps; a straight ramp is a speed change.
4. Snap each cut to ffmpeg's scene detection or refine it frame by frame, then refine each segment's
   source in/out against real pixels.
5. Read the embedded subtitle stream and map each cue to rush and source time.

```mermaid
flowchart TD
    F["final video"] --> FP1["fingerprint<br/>32x18 gray, top 78%"]
    R["rushes"] --> FP2["fingerprint<br/>+ difference hash"]
    FP1 --> M["shortlist by hash,<br/>compare pixels without<br/>brightness and contrast"]
    FP2 --> M
    M --> V["Viterbi path over time<br/>(jump cost, unmatched allowed)"]
    V --> G["group into runs,<br/>ramps are speed changes"]
    G --> B["refine cuts and<br/>source in/out on pixels"]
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
- the rebuilt video scores SSIM 0.94 to 0.99 per segment against the export (lower when the same test runs in the
  container with Debian's ffmpeg, down to 0.51; see [Test](#test));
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

- all 13 clips of `v1` and all 12 of `v2` are recovered with in/out within 0.04 s; the title card is reported as
  unmatched, as it should be;
- speeds come back as 1.987x for the 2x clip and 0.506x for the 0.5x clip (0.495x in `v1`);
- `diff v1 v2` reports the 2 dropped clips, the 2 trims, the swap, the jump cut and the extension;
- all 9 subtitle cues land on the right segment;
- the EDL carries both speed changes as `M2` lines and the OTIO has 13 clips.

`verify` exits 1 on `v2`: segments 5, 6 and 8 score 0.85, 0.80 and 0.88. Two of those are not reconstruction
errors. `tests/oracle_check.py` renders the true plan with the same code and scores it the same way: it gets 0.85
and 0.80 on segments 5 and 6 too, and matches the recovered edit to four decimals on 11 of 13 segments. So the
ceiling comes from the export, most likely from what `render` does not redo (the colour grade, the watermark, the
mid-screen caption, the 24 to 25 fps resampling); I did not isolate which. Segment 8 is a small real error: the 2x
clip is recovered at 1.987x with its in-point 0.04 s late, and the true plan scores 0.90 there against 0.88. Table
in `examples/real/oracle_vs_recovered.md`.

**The film is not in this repository.** It is *Tears of Steel*, (c) Blender Foundation | [mango.blender.org](https://mango.blender.org/),
licensed [CC-BY 3.0](https://creativecommons.org/licenses/by/3.0/). To rebuild the benchmark, download the 720p
file yourself (372,178,639 bytes) and point the script and the test at it:

```
curl -LO https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov
python tests/make_real.py tears_of_steel_720p.mov bench_real      # needs ImageMagick; writes rushes, v1, v2, truth
python tests/score.py bench_real
```

`tests/test_real.py` does the same end to end and is skipped unless `UNCUT_REAL_SOURCE` points at the file. The
shot table in `tests/make_real.py` is tied to that exact file. `examples/real/compare.jpg` contains a few frames
from the film, under the same licence.

## Limits (read these)

- Tested on synthetic projects (`tests/`) and on six shots of one live-action film (above). Not yet tried on camera
  originals, on longer material, or on cuts with dissolves. Every real shot so far has something moving in it; a
  locked-off shot with nothing moving cannot be placed in time by picture alone.
- Flat frames (title cards, black, fades) carry no signal and are reported as `unmatched`; they are copied from
  the final when you render.
- Reframed, zoomed, mirrored, colour-graded or picture-in-picture footage is not matched; the fingerprint
  assumes the picture is geometrically the same as the rush.
- Dissolves and other transitions blur the boundary; expect a frame or two of error there.
- Speed is estimated as one constant rate per segment. Ramps inside a segment are not modelled.
- Cuts shorter than about 0.4 s may be merged into their neighbours at the default `--fps 4`; raise `--fps`
  if you need them (slower).
- Matching compares every final sample with every rush frame, so cost grows with rush hours times final
  length. Fine for minutes of final over hours of rushes; not for a feature film.
- Audio is not used to match. It is assumed to travel with its picture when rendering. Matching audio
  fingerprints would help most on static or dark shots and is the next obvious addition.
- EDL source timecode is time from the start of each rush; real camera files often carry a start timecode
  that you must add. Speed changes are written as `M2` lines. Colour, titles and transitions are not exported.

## Test

```
python -m unittest tests.test_roundtrip tests.test_benchmark   # needs ffmpeg with drawtext; about 2 minutes
UNCUT_REAL_SOURCE=tears_of_steel_720p.mov python -m unittest tests.test_real   # needs ImageMagick, not drawtext; about 1 minute
docker build --target test -t uncut-test . && docker run --rm uncut-test        # the two synthetic tests, with Debian's ffmpeg
```

The container target exists for machines whose ffmpeg has no drawtext (Homebrew's, for one). On its first run, with
ffmpeg 7.1.6, every matching assertion passed (segment count, rush, in and out points, speed, subtitles, diff, EDL,
OTIO) but both tests failed their last check, that every segment's SSIM is above 0.9. `test_roundtrip` scored its
matched segments 0.88 to 0.93; `test_benchmark` scored 0.51 to 0.98, the two lowest on the finely patterned rush R5.
I compared the export and the rebuild by eye at two of those moments and the pictures line up; the visible
differences are the burned captions and compression. So this looks like whole-frame SSIM being harsh on that
material (the same symptom as `verify` on the real-footage export, above), not a matching error. I have not run the
oracle control on it, and I did not find why the first run scored higher.

## The explainer short

[docs/make_short.py](docs/make_short.py) builds a narrated vertical video, 2 min 54 s, that explains the theory step
by step (fingerprint, shortlist, best path through time, cuts and speeds, outputs, rebuild and check), with animated
diagrams drawn from a real benchmark run. The voice is synthetic: Kokoro-82M (hexgrad, Apache-2.0), voice
`am_michael`. [docs/short.md](docs/short.md) has the build steps, the storyboard and the text to upload with it. The
video itself is not in the repository. The GitHub mark in it is from Octicons (MIT, licence in `docs/assets`).

## Licence

The code is MIT, see `LICENSE`. The film used for the real-footage benchmark, and the frames from it in
`examples/real/compare.jpg`, stay under their own licence, CC-BY 3.0 (see above).

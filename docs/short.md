# The explainer short

A 57 s vertical video (1080x1920, 30 fps, no audio, captions only) that walks through what `uncut` does, using the
real-footage benchmark. **The video is not in this repository** (it is git-ignored); [make_short.py](make_short.py)
builds it from a benchmark run, so every clip in it is the actual benchmark file and the timeline is drawn from the
actual recovered edit.

## Build it

```
python tests/make_real.py tears_of_steel_720p.mov bench_real           # rushes, v1, v2, truth (needs ImageMagick)
python -m uncut analyze bench_real/v2.mkv bench_real/rushes/ -o bench_real/edit_v2.json
python -m uncut render  bench_real/edit_v2.json -o bench_real/rebuilt_v2.mp4
python docs/make_short.py bench_real short/uncut-short.mp4             # about 15 s
```

## Storyboard

| s | scene | on screen |
|---|---|---|
| 0-4 | Hook | An export frame with its burned caption and watermark. "A finished film. No editing project." |
| 4-11 | The export | The export playing; the five things done to it (half size, 25 fps, crf 34, grade + watermark + captions, re-cut). |
| 11-17 | The rushes | The six rushes in a grid. |
| 17-25 | Step 1: fingerprint | An export frame next to its 32x18 gray fingerprint, live. |
| 25-34 | Step 2: best path | The recovered timeline, one colour per rush, with a playhead; jumps are cuts, ramps are speed changes. |
| 34-43 | Step 3: rebuild | The export above, the rebuild from the rushes below, same moment. |
| 43-52 | Result | 12 of 12 clips, 0.04 s, 1.99x and 0.51x, 9 of 9 subtitle cues, EDL and OTIO. "Not camera originals yet." |
| 52-57 | End card | Name, repo, footage credit. |

Every number on the result card is from [the real-footage results](../examples/real/) and the README.

## Upload text

Title: `Rebuilding a video's edit from its rushes (uncut)`

Description:

```
A finished video, compressed and re-cut, with no editing project. uncut matches every part of it back to the
original footage and rebuilds the edit: cuts, source in and out points, speed changes, subtitle placement, EDL and
OpenTimelineIO.

Code (MIT, Python + ffmpeg): https://github.com/carlok/uncut

Demo footage: "Tears of Steel" (c) Blender Foundation | mango.blender.org, CC-BY 3.0
https://creativecommons.org/licenses/by/3.0/
The film was cut into six shots, re-edited, scaled, colour-shifted and compressed for this demo, and the watermark
and burned captions were added by the test script.

The results shown come from one film and six shots. It has not been tried on camera originals yet.
```

Tags: `video editing`, `ffmpeg`, `EDL`, `OpenTimelineIO`, `post production`, `python`.

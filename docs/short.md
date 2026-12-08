# The explainer short

A narrated vertical video (1080x1920, 30 fps, 2 min 54 s, inside YouTube's 3-minute limit for Shorts) that explains
how `uncut` works and why, on the real-footage benchmark. **The video is not in this repository** (`/short/` is
git-ignored). [make_short.py](make_short.py) builds it, so every clip in it is a real benchmark file and every diagram
and plot is drawn from the recovered edit, not from a mock-up. The voice is synthetic.

## Build it

1. A benchmark run, with the edits and the verify output it needs (about 2 minutes, see the README for the film):

```
python tests/make_real.py tears_of_steel_720p.mov bench_real           # needs ImageMagick
cd bench_real
python -m uncut analyze v1.mp4 rushes/ -o edit_v1.json
python -m uncut analyze v2.mkv rushes/ -o edit_v2.json
python -m uncut render  edit_v2.json -o rebuilt_v2.mp4
python -m uncut verify  edit_v2.json rebuilt_v2.mp4 > verify_v2.txt    # three segments score under 0.9 ("degraded")
cd ..
```

2. The narration: one sentence per audio file, voice [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M)
   (hexgrad, Apache-2.0), `am_michael`, at speed 0.95. I used `narrate.py` from the blindhex project, which runs
   Kokoro from local model files (`brew install espeak-ng`, `pip install kokoro soundfile numpy`, Python 3.11):

```
python docs/make_short.py script voice                                  # writes voice/narration.txt
python narrate.py voice/narration.txt --voice am_michael --model-dir models --speed 0.95 \
       --keep-scenes --out-dir voice/audio                              # scene_001.wav ... one per sentence
```

3. The video, and an SRT of the narration to upload as captions:

```
python docs/make_short.py build bench_real voice/audio short/uncut-short.mp4   # about 90 s; also short/uncut-short.srt
```

`build --only hook,path` renders just those scenes, for quick iteration. Each diagram step appears on the sentence that
explains it, so changing the text changes the timing; the video is as long as the narration needs.

## Storyboard

| time | scene | on screen |
|---|---|---|
| 0:00 | hook | A frame of the export, with its caption and watermark. "A finished video. Compressed. Re-cut. Captioned. No project file." |
| 0:07 | premise | A flow diagram built node by node: rushes, the lost project, the export, the re-cut, the finished video; then `uncut` and the recovered edit. |
| 0:27 | export | The export playing, and the five things done to it. |
| 0:39 | overview | The whole pipeline as one diagram, lit one step per sentence, down to `edit.json` and its four outputs. |
| 0:59 | 1 fingerprint | An export frame above its live 32x18 gray fingerprint; the ignored bottom band is marked. |
| 1:16 | 2 shortlist | An export frame, the row of all rush frames, the three the hash keeps, then the pixel comparison and the best match. |
| 1:24 | 3 best path | The recovered edit as a path: one lane per rush, export time along x, drawn left to right. The title card is marked unmatched. |
| 1:42 | 4 cuts, speed | The same path with each jump circled, and the two sloped lines lit: 1.99x and 0.50x. |
| 1:57 | 5 in and out | The last and first frame around a cut, the recovered in and out, and three subtitle cues placed in the source. |
| 2:07 | 6 outputs | An EDL excerpt, the OTIO file, and four rows of the v1 to v2 diff. |
| 2:16 | 7 rebuild | The export above its rebuild from the rushes, and the SSIM of each segment as bars, three below 0.9. |
| 2:26 | 8 tested | The six rushes, the numbers, and "Not camera originals yet." |
| 2:44 | outro | The GitHub mark, `github.com/carlok/uncut`, MIT, and the credits. |

Every number on screen is in the README's [real-footage results](../README.md#real-footage). The diagrams in the
premise and overview scenes are the README's two mermaid diagrams, redrawn with ImageMagick so they can be animated.

## Upload text

Title: `How uncut rebuilds a video's edit from its rushes`

Description:

```
A finished video, compressed and re-cut, with no editing project. uncut matches every part of it back to the
original footage and rebuilds the edit: cuts, source in and out points, speed changes, subtitle placement, EDL and
OpenTimelineIO. The theory in three minutes: fingerprints, a hash shortlist, and the best path through time.

Code (MIT, Python + ffmpeg): https://github.com/carlok/uncut

Demo footage: "Tears of Steel" (c) Blender Foundation | mango.blender.org, CC-BY 3.0
https://creativecommons.org/licenses/by/3.0/
The film was cut into six shots, re-edited, scaled, colour-shifted and compressed for this demo, and the watermark
and burned captions were added by the test script.

Voice: synthetic, Kokoro-82M by hexgrad (Apache-2.0), voice am_michael.

The results shown come from one film and six shots. It has not been tried on camera originals yet.
```

Tags: `video editing`, `ffmpeg`, `EDL`, `OpenTimelineIO`, `post production`, `python`, `computer vision`.

Upload `short/uncut-short.srt` as the captions. The GitHub mark in the last scene is from
[Octicons](https://github.com/primer/octicons) (MIT, licence in [assets](assets/)).

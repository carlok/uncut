# Changelog

Versions follow [semantic versioning](https://semver.org). Before 1.0.0 a minor version may change the command line or
the `edit.json` layout.

## 0.1.0 - 2026-12-23

First tagged release.

### What it does

- `analyze` traces a finished video back to its rushes: cuts, source in and out points, speed changes, parts it cannot
  trace, and where each line of an embedded subtitle track sits in the source footage.
- `export` writes a CMX3600 EDL or OpenTimelineIO, using each rush's start timecode (drop-frame included).
- `render` rebuilds the video from the rushes; `verify` scores each segment against the original with SSIM and calls it
  `ok`, `degraded` or `low`.
- `diff` says how a later export differs from an earlier cut.
- Black bars around the picture are removed before matching. Rush fingerprints are cached between runs.
- `pip install .` gives an `uncut` command. Python 3.10+ and ffmpeg; no other dependency. A Dockerfile is included.
- `edit.json` carries `"format": 2`. A file from an older commit still works and prints a warning; one from a newer
  uncut is refused.

### Fixed since the first public commits

- Slow pans and holes on fast movement in long edits; times are counted from the first picture frame.
- `render` no longer runs out of memory on a segment with a speed of zero or less (thanks to Massimo Rossi), and
  `analyze` no longer writes such a speed.
- A missing or damaged input prints one line and exits 2 instead of a traceback.

### Known limits

- Audio is not used to match, so static and dark shots are the weakest.
- Camera originals, and an EDL opened in a real editor, have not been tested.
- A segment shorter than about 2.8 s cannot be checked for a 2 s offset; `verify` says so.
- The grow step only takes a neighbouring stretch of one sample ([HANDOFF.md](HANDOFF.md), item 1d).
- See [Limits](README.md#limits-read-these) in the README for the measured numbers.

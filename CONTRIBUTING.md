# Contributing

Bug reports, a footage case that fails and small fixes are welcome. By taking part you agree to the
[code of conduct](CODE_OF_CONDUCT.md). For a security problem, see [SECURITY.md](SECURITY.md) instead.

## Report a bug

Open an [issue](https://github.com/carlok/uncut/issues/new/choose) and give:

- the command, and what you expected against what you got;
- your `ffmpeg -version` line and Python version (ffmpeg builds differ: Homebrew 9.0.2 and Debian 7.1.6 gave slightly
  different frame timestamps on the same file);
- the generated `edit.md` for the segment that is wrong, and what the rush and the export are (camera original, screen
  recording, a render from an editor; length; frame rate).

A wrong match on footage you cannot share is still useful: say what is in the shot. Camera originals, dissolves,
locked-off shots and anything over a minute are the open cases, see [HANDOFF.md](HANDOFF.md).

## Develop

Standard-library Python 3.10+ and ffmpeg. There is no dependency to install and none should be added: that is the
point of the tool.

```
python -m unittest tests.test_units tests.test_cli             # no ffmpeg, a few seconds
python -m unittest tests.test_roundtrip tests.test_benchmark   # needs ffmpeg with drawtext; about 2 minutes
docker build --target test -t uncut-test . && docker run --rm uncut-test    # same tests, with Debian's ffmpeg
UNCUT_REAL_SOURCE=tears_of_steel_720p.mov python -m unittest tests.test_real   # real footage, needs ImageMagick
ruff check                                                     # unused and undefined names only; CI runs it (pip install ruff)
```

Homebrew's ffmpeg has no drawtext, so on a Mac use the container (Docker or Podman). The README's
[Test](README.md#test) section says what each test covers and how to get the real-footage source. CI runs the unit
tests on three Python versions and the container tests on every push and pull request.

## Change code

- Keep a change small and say why in the pull request. A matcher change needs the synthetic tests and `tests.test_real`
  to pass; say if you could not run the second. A change meant only to be faster must give identical edits.
- A fix for a failure gets a test that fails without it (the seed-2 case in `tests/test_benchmark.py` is an example).
- Do not loosen a threshold to make a test pass. If a test is wrong, explain why.
- No footage in the repository (`.gitignore` blocks video files). The benchmark film is downloaded, never committed,
  and its credit stays in the README.
- Commit messages: one line saying what changed, a short paragraph saying why. Numbers you quote should come from a run.
- By contributing you license your change under the project's [MIT licence](LICENSE).

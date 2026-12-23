# Security policy

## Reporting a vulnerability

Please report it privately, not in a public issue: use **Report a vulnerability** on the
[Security tab](https://github.com/carlok/uncut/security/advisories/new). Include what you ran, the uncut version or commit
(`uncut --version`, `git rev-parse HEAD`), your ffmpeg version (`ffmpeg -version`), and, if a file triggers it, how to make one.

This is a one-person hobby project. I will read a report within about a week and say whether I think it is a
vulnerability. There is no bounty.

## Supported versions

Only the latest [release](https://github.com/carlok/uncut/releases) and the latest commit on `main` are supported.

## What counts

uncut is a command-line tool that runs ffmpeg and ffprobe on the files you give it. It makes no network calls, takes
no credentials and writes only the outputs you name, plus temporary files. In scope:

- a media file, an `edit.json` or a file name that makes uncut run a command or write a file you did not ask for (it
  starts subprocesses with an argument list, never through a shell);
- a crash or runaway memory use that a crafted `edit.json` can force in `render`, `export` or `verify`.

Out of scope: bugs in ffmpeg itself (report those to the FFmpeg project; use a current build, and treat footage from
people you do not trust like any other untrusted media), and a wrong match, which is a bug and belongs in a normal
[issue](https://github.com/carlok/uncut/issues/new/choose).

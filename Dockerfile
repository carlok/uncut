# uncut in a container. Works unchanged with Docker and Podman (podman build -t uncut .).
#
#   docker build -t uncut .
#   docker run --rm -v "$PWD":/work uncut analyze final.mkv rushes/ -o edit.json
#
# The working directory is /work, so mount your footage there and use relative paths.
# Debian's ffmpeg ships with drawtext, so the synthetic tests can run in the `test` target (the matching assertions
# pass; the final SSIM > 0.9 check does not, see HANDOFF.md 1c):
#
#   docker build --target test -t uncut-test . && docker run --rm uncut-test

FROM python:3.12-slim AS base
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work
ENV PYTHONPATH=/opt/uncut PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

FROM base AS test
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY uncut /opt/uncut/uncut
COPY tests /opt/uncut/tests
WORKDIR /opt/uncut
CMD ["python", "-m", "unittest", "tests.test_roundtrip", "tests.test_benchmark"]

FROM base AS final
COPY uncut /opt/uncut/uncut
ENTRYPOINT ["python", "-m", "uncut"]
CMD ["--help"]

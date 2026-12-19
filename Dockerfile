# uncut in a container. Works unchanged with Docker and Podman (podman build -t uncut .).
#
#   docker build -t uncut .
#   docker run --rm -v "$PWD":/work uncut analyze final.mkv rushes/ -o edit.json
#
# The working directory is /work, so mount your footage there and use relative paths.
# Debian's ffmpeg ships with drawtext, so the unit and synthetic tests can run in the `test` target:
#
#   docker build --target test -t uncut-test . && docker run --rm uncut-test

FROM python:3.15-slim AS base
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work
ENV PYTHONPATH=/opt/uncut PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

FROM base AS test
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
# coverage.py is for the tests only; uncut itself needs nothing outside the standard library.
RUN pip install --no-cache-dir "coverage>=7.10,<8"
COPY .coveragerc /opt/uncut/.coveragerc
COPY uncut /opt/uncut/uncut
COPY tests /opt/uncut/tests
WORKDIR /opt/uncut
CMD ["sh", "-c", "coverage run -m unittest tests.test_units tests.test_cli tests.test_roundtrip tests.test_benchmark && coverage combine -q && coverage report --fail-under=90"]

FROM base AS final
COPY uncut /opt/uncut/uncut
ENTRYPOINT ["python", "-m", "uncut"]
CMD ["--help"]

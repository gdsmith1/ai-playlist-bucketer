#!/usr/bin/env bash
# Installs Poetry in a GitHub Actions job from the hash-locked poetry.txt next to this script: a fresh venv built with
# the interpreter from actions/setup-python, pip in --require-hashes mode with wheels only (an sdist build would pull
# unhashed build dependencies), then `pip check` so a missing or conflicting pin fails here. Only the `poetry`
# command goes on PATH, so `python` still resolves to the setup-python interpreter that Poetry builds the project venv with.
set -euo pipefail

venv="$RUNNER_TEMP/poetry-venv"
bin="$RUNNER_TEMP/poetry-bin"

python -m venv "$venv"
"$venv/bin/python" -m pip install --disable-pip-version-check --no-input \
  --require-hashes --no-deps --only-binary :all: -r "$(dirname "$0")/poetry.txt"
"$venv/bin/python" -m pip check

mkdir -p "$bin"
ln -s "$venv/bin/poetry" "$bin/poetry"
echo "$bin" >> "$GITHUB_PATH"
"$bin/poetry" --version

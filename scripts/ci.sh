#!/usr/bin/env sh
# CI without a specific host: create a venv, install, run every test.
set -eu
python3 -m venv .venv-ci
. .venv-ci/bin/activate
pip install -q -e ".[dev]"
python -m playwright install chromium || echo "playwright browsers unavailable; the browser smoke test will be skipped"
pytest

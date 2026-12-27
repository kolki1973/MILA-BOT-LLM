#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
PYTHON="${MILA_TEST_PYTHON:-.venv/bin/python}"
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT
export DCSS_OVERLAY_STATS="$TMP/stats.json"
"$PYTHON" -m pytest -q tests/test_ollama_provider.py tests/test_webtiles_035_parser.py tests/test_experience.py tests/test_knowledge.py

#!/bin/bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$ROOT"
if [[ $# == 0 || ( $# == 1 && $1 == --status ) ]]; then
    exec "$ROOT/.venv/bin/python" -B -m selflearn.runner
fi
exec "$ROOT/.venv/bin/python" -B -m selflearn.runner "$@"

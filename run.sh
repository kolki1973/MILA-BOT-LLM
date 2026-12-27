#!/usr/bin/env bash
# Compatibility entry point; the native launcher replaces the old Docker workflow.
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec ./start.sh "$@"

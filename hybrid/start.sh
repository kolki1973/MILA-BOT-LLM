#!/bin/bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$ROOT"
if [[ $# == 0 ]]; then set -- --independent --web --lan --permanent; export MILA_LAN_INTERFACE=lo; fi
# Independent WebTiles sessions learn after confirmed permanent-mode deaths.
# --no-self-learn or explicit model selection retains the normal launcher.
args=()
learn=auto
independent=0
web=0
fixed=0
for arg in "$@"; do
    case "$arg" in
      --self-learn) learn=on; continue;;
      --no-self-learn) learn=off; continue;;
      --independent) independent=1;;
      --web) web=1;;
      --no-advisor|--base-model|--v2-model|--v3-model|--self-test|--fresh|--help|-h) fixed=1;;
    esac
    args+=("$arg")
done
if [[ "$learn" == on ]] || { [[ "$learn" == auto ]] && (( independent && web && !fixed )); }; then
    exec "$ROOT/.venv/bin/python" -m selflearn.supervisor "${args[@]}"
fi
exec "$ROOT/.venv/bin/python" -m launcher "${args[@]}"

#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
ROOT=$PWD
SRC="$ROOT/webtiles/crawl/crawl-ref/source"
MODEL=${MILA_MODEL:-qwen3:8b-q4_K_M}
case "${1:-}" in
  -h|--help)
    echo "Usage: ./start.sh [--services-only|--pull-model|--benchmark|--pilot|driver options]"
    echo "MILA_MODEL selects the local Ollama model. Ctrl+C requests a save before shutdown."
    exit 0 ;;
esac
[[ -x .venv/bin/python && -x ollama/bin/ollama && -x "$SRC/crawl" && -f runtime/config.json ]] ||
  { echo "Please run ./install.sh first." >&2; exit 1; }
mkdir -p logs runtime saves experience ollama/home ollama/models
exec 9>"$ROOT/runtime/run.lock"
flock -n 9 || { echo "Another launcher is already running." >&2; exit 1; }
export OLLAMA_HOST=127.0.0.1:11435
export OLLAMA_NO_CLOUD=1
export OLLAMA_MODELS="$ROOT/ollama/models"
export HOME="$ROOT/ollama/home"
export PATH="$ROOT/.venv/bin:$PATH"
export MILA_CONFIG_PATH="$ROOT/runtime/config.json"
export MILA_KNOWLEDGE_DIR="$ROOT/runtime/knowledge"
export DCSS_OVERLAY_STATS="$ROOT/runtime/stats.json"
pids=()
bot_pid=""
cleanup() {
  for p in "${pids[@]}"; do kill -TERM "$p" 2>/dev/null || true; done
  for p in "${pids[@]}"; do wait "$p" 2>/dev/null || true; done
}
stop() {
  trap '' INT TERM
  if [[ -n "$bot_pid" ]]; then
    echo "Shutdown requested: waiting for MilaBot to save. Please wait..."
    kill -TERM "$bot_pid" 2>/dev/null || true
    local status=0
    wait "$bot_pid" || status=$?
    exit "$status"
  fi
  exit 0
}
trap cleanup EXIT
trap stop INT TERM
ports=(11435)
if [[ "${1:-}" != --pull-model ]]; then ports+=(8080 8889); fi
python - "${ports[@]}" <<'PY'
import socket, sys
for p in map(int, sys.argv[1:]):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", p))
        except OSError as exc:
            raise SystemExit(f"Port {p} is unavailable: {exc}")
PY
wait_ready() {
  local url=$1
  for ((i=0;i<60;i++)); do
    for p in "${pids[@]}"; do
      kill -0 "$p" 2>/dev/null || { echo "A service exited; check logs/" >&2; return 1; }
    done
    curl -fsS --max-time 2 "$url" >/dev/null 2>&1 && return 0
    sleep 1
  done
  echo "Service not ready: $url; check logs/" >&2
  return 1
}
setsid "$ROOT/ollama/bin/ollama" serve > logs/ollama.log 2>&1 & pids+=("$!")
wait_ready http://127.0.0.1:11435/api/tags
if [[ "${1:-}" == --pull-model ]]; then
  "$ROOT/ollama/bin/ollama" pull "$MODEL"
  exit
fi
if [[ "${1:-}" != --services-only ]] && ! "$ROOT/ollama/bin/ollama" show "$MODEL" >/dev/null 2>&1; then
  echo "Model not installed: $MODEL. Run ./start.sh --pull-model." >&2
  exit 1
fi
(cd "$SRC" && exec setsid python webserver/server.py) > logs/webtiles.log 2>&1 & pids+=("$!")
wait_ready http://127.0.0.1:8080/
echo "WebTiles: http://127.0.0.1:8080/ | Ollama: $OLLAMA_HOST"
case "${1:-}" in
  --services-only) wait -n "${pids[@]}" ;;
  --benchmark) shift; setsid python -m dcss_ai.evaluate benchmark --model "$MODEL" "$@" & bot_pid=$! ;;
  --pilot) shift; setsid python -m dcss_ai.evaluate pilot --model "$MODEL" "$@" & bot_pid=$! ;;
  *) setsid python -m dcss_ai.driver --provider ollama --base-url http://127.0.0.1:11435/v1 --model "$MODEL" --no-analyzer --no-narrate --save-dir "$ROOT/saves" --experience-dir "$ROOT/experience" "$@" & bot_pid=$! ;;
esac
if [[ -n "$bot_pid" ]]; then
  status=0
  wait "$bot_pid" || status=$?
  bot_pid=""
  exit "$status"
fi

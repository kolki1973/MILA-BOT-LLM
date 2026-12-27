#!/usr/bin/env bash
# Native, project-local Linux setup. No sudo, Docker, or system services.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
ROOT=$PWD
PYTHON=${PYTHON:-python3.13}
CRAWL_TAG=0.35.0
CRAWL_COMMIT=c5371359e89cfeca8e81a352f17019da98ac79e1
OLLAMA_VERSION=0.30.11
OLLAMA_SHA256=11dc89b6c68f136f85ef10e00957530ffab61c35f227696dbf8a11169b47f165
MODEL=${MILA_MODEL:-qwen3:8b-q4_K_M}
JOBS=${JOBS:-4}
PULL=1
case "${1:-}" in
  "") ;;
  --skip-model) PULL=0 ;;
  --help|-h) echo "Usage: ./install.sh [--skip-model] (PYTHON, JOBS, MILA_MODEL optional)"; exit 0 ;;
  *) echo "Unknown option: $1" >&2; exit 2 ;;
esac
[[ $EUID -ne 0 ]] || { echo "Run as your normal user, not root." >&2; exit 1; }
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || { echo "This installer targets Linux x86_64." >&2; exit 1; }
[[ $ROOT != *[[:space:]]* ]] || { echo "Choose a project path without whitespace for the Crawl Makefile." >&2; exit 1; }
[[ $JOBS =~ ^[1-9][0-9]*$ ]] || { echo "JOBS must be a positive integer." >&2; exit 1; }
for cmd in git make gcc g++ perl pkg-config curl sha256sum tar zstd flock "$PYTHON"; do
  command -v "$cmd" >/dev/null || { echo "Missing $cmd. See README prerequisites." >&2; exit 1; }
done
mkdir -p runtime/knowledge logs saves experience ollama/home ollama/models webtiles
exec 9>"$ROOT/runtime/install.lock"
flock -n 9 || { echo "An installation is already running." >&2; exit 1; }
exec 8>"$ROOT/runtime/run.lock"
flock -n 8 || { echo "Stop the running bot before installing." >&2; exit 1; }
"$PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 13), "Python 3.13 is required"'
"$PYTHON" -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip check
export PATH="$ROOT/.venv/bin:$PATH"
CRAWL="$ROOT/webtiles/crawl"
if [[ ! -d "$CRAWL/.git" ]]; then
  git clone --branch "$CRAWL_TAG" --depth 1 https://github.com/crawl/crawl.git "$CRAWL"
fi
[[ $(git -C "$CRAWL" rev-parse HEAD) == "$CRAWL_COMMIT" ]] || {
  echo "Existing Crawl checkout is not the expected $CRAWL_TAG; refusing to overwrite." >&2; exit 1;
}
git -C "$CRAWL" submodule update --init --recursive
SRC="$CRAWL/crawl-ref/source"
make -C "$SRC" -j"$JOBS" WEBTILES=y USE_DGAMELAUNCH=y prefix="$ROOT/webtiles/install" SAVEDIR="$ROOT/saves" DATADIR="$SRC" 2>&1 | tee logs/webtiles-build.log
"$SRC/crawl" -version
mkdir -p "$SRC/rcs/running" "$SRC/rcs/ttyrecs"
python - "$ROOT" "$SRC" <<'PY'
import json, pathlib, secrets, shutil, sys, yaml
root, src = map(pathlib.Path, sys.argv[1:])
conf = src / "webserver/config.yml"
conf.write_text(yaml.safe_dump({
    "bind_address": "127.0.0.1",
    "bind_port": 8080,
    "password_db": str(root / "runtime/webtiles-users.db3"),
    "settings_db": str(root / "runtime/webtiles-settings.db3"),
    "enable_ttyrecs": False,
}))
local = root / "runtime/config.json"
if not local.exists():
    cfg = json.loads((root / "config.json").read_text())
    cfg["password"] = secrets.token_urlsafe(24)
    local.write_text(json.dumps(cfg, indent=2) + "\n")
    local.chmod(0o600)
for source in (root / "knowledge").glob("*.json"):
    target = root / "runtime/knowledge" / source.name
    if not target.exists():
        shutil.copyfile(source, target)
PY
if [[ ! -x ollama/bin/ollama ]]; then
  archive=$(mktemp "$ROOT/ollama/ollama-download.XXXXXX")
  trap 'rm -f -- "$archive"' EXIT
  curl --fail --location --retry 3 --output "$archive" \
    "https://github.com/ollama/ollama/releases/download/v$OLLAMA_VERSION/ollama-linux-amd64.tar.zst"
  printf '%s  %s\n' "$OLLAMA_SHA256" "$archive" | sha256sum --check
  tar --zstd -xf "$archive" -C "$ROOT/ollama"
  rm -f -- "$archive"
  trap - EXIT
fi
[[ -x ollama/bin/ollama ]] || { echo "Ollama executable not found after extraction." >&2; exit 1; }
flock -u 8
if (( PULL )); then MILA_MODEL="$MODEL" ./start.sh --pull-model; fi
echo "Setup done. Start with ./start.sh. Spectate at http://127.0.0.1:8080/"

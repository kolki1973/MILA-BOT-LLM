#!/usr/bin/env bash
# Native, local installation; no Docker, no system service and no driver updates.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "$0")" && pwd -P)"
cd "$ROOT"
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || { echo "Linux x86_64 required"; exit 1; }
[[ $EUID -ne 0 ]] || { echo "Run as your regular user, not root."; exit 1; }
mode=full
system=auto
for arg in "$@"; do case "$arg" in
  --skip-system) system=skip;;
  --base-only) mode=base;;
  --help) echo "Usage: ./install.sh [--skip-system] [--base-only]"; exit 0;;
  *) echo "Unknown option: $arg"; exit 2;;
esac; done
command -v nvidia-smi >/dev/null || { echo "Install a working NVIDIA driver first (nvidia-smi)."; exit 1; }
nvidia-smi --query-gpu=name,memory.total --format=csv
if [[ "$system" == auto ]]; then
  if command -v apt-get >/dev/null; then
    sudo apt-get update
    sudo apt-get install -y build-essential git curl ca-certificates cmake ninja-build zstd python3 python3-venv python3-dev python-is-python3 lua5.4 bison flex pkg-config libncursesw5-dev liblua5.4-dev libsqlite3-dev zlib1g-dev libpng-dev libfreetype6-dev fonts-dejavu-core advancecomp pngcrush libcrypt-dev iproute2
  else
    echo "Install prerequisites using your distro's package manager, then rerun ./install.sh --skip-system."
    exit 1
  fi
fi
for cmd in git curl make gcc g++ cmake python3 lua ip zstd; do command -v "$cmd" >/dev/null || { echo "Missing dependency: $cmd"; exit 1; }; done
python3 -c 'import sys; assert (3,11)<=sys.version_info[:2]<=(3,13), "Python 3.11–3.13 required"'
mkdir -p dependencies native-web native-console training/{models,tools,logs,tmp,auto-jobs} bridge/runs logs experience/live ollama/models
jobs="$(nproc)"; [[ "$jobs" -le 6 ]] || jobs=6
# Pin upstream source; use original code and licenses rather than bundling game assets.
crawlrev=c5371359e89cfeca8e81a352f17019da98ac79e1
# Git's upstream repository containing crawl-ref/ is normalized into a
# separate checkout directory by linking its actual crawl-ref directory.
get_crawl() {
    local dest="$1"; shift
    local checkout="$ROOT/dependencies/crawl-$dest"
    if [[ ! -d "$checkout/.git" ]]; then git clone --depth 1 --branch 0.35.0 https://github.com/crawl/crawl.git "$checkout"; fi
    [[ "$(git -C "$checkout" rev-parse HEAD)" == "$crawlrev" ]] || { echo "Unexpected Crawl revision"; exit 1; }
    local sub="$checkout/crawl-ref"
    [[ -d "$sub/source" ]] || sub="$checkout"
    [[ -d "$sub/source" ]] || { echo "Crawl source layout unexpected"; exit 1; }
    if [[ ! -e "$ROOT/native-$dest/crawl-ref" ]]; then ln -s "$sub" "$ROOT/native-$dest/crawl-ref"; fi
    [[ "$(readlink -f "$ROOT/native-$dest/crawl-ref")" == "$(readlink -f "$sub")" ]] || { echo "Existing Crawl source differs"; exit 1; }
    if [[ ! -x "$sub/source/crawl" ]]; then make -C "$sub/source" -j"$jobs" "$@"; fi
    "$sub/source/crawl" -version
}
get_crawl web WEBTILES=y USE_DGAMELAUNCH=y
get_crawl console
mkdir -p dependencies/crawl-console/bin
[[ -e dependencies/crawl-console/bin/crawl ]] || ln -s "$ROOT/native-console/crawl-ref/source/crawl" dependencies/crawl-console/bin/crawl
[[ -e dependencies/crawl-console/dat ]] || ln -s "$ROOT/native-console/crawl-ref/source/dat" dependencies/crawl-console/dat
python3 -m venv .venv
.venv/bin/python -m pip install tornado==6.6.2 websockets==17.4 PyYAML==6.0.5 crypt-r==3.13.1
.venv/bin/python knowledge/build_monsters.py native-web/crawl-ref/source
# Verified official Ollama archive, no daemon installed into the OS.
if [[ ! -x dependencies/ollama/bin/ollama ]]; then
    url=https://github.com/ollama/ollama/releases/download/v0.30.11/ollama-linux-amd64.tar.zst
    curl -fL --retry 3 "$url" -o dependencies/ollama.tar.zst.part
    echo "11dc89b6c68f136f85ef10e00957530ffab61c35f227696dbf8a11169b47f165  dependencies/ollama.tar.zst.part" | sha256sum -c -
    mkdir -p dependencies/ollama
    tar --zstd -xf dependencies/ollama.tar.zst.part -C dependencies/ollama
    rm dependencies/ollama.tar.zst.part
fi
# Restore only missing local state; never overwrite user experience.
.venv/bin/python -m seed.restore
if [[ "$mode" == full ]]; then
    free_kb=$(df -Pk . | awk 'END{print $4}')
    [[ "$free_kb" -ge 73400320 ]] || { echo "Full V3 bootstrap requires at least 70 GiB free after dependency setup; use --base-only for play without weight training."; exit 1; }
    python3 -m venv training/.venv
    P=training/.venv/bin/python
    "$P" -m pip install torch==2.8.0 --index-url https://download.pytorch.org/whl/cu128
    "$P" -m pip install -r training/requirements.txt numpy sentencepiece protobuf safetensors
    "$P" -c 'import torch; assert torch.cuda.is_available(), "CUDA unavailable"; print(torch.cuda.get_device_name())'
    "$P" - <<'PY'
from huggingface_hub import snapshot_download
from pathlib import Path
root=Path("training/models")
snapshot_download("Qwen/Qwen3-8B",revision=(root/"base-revision.txt").read_text().strip(),
    local_dir=root/"Qwen3-8B",allow_patterns=["*.safetensors","*.json","*.txt","README.md","LICENSE"])
PY
    llama="$ROOT/training/tools/llama.cpp"
    revision=7bbd213072979b31829186d401fdfd8bd917e655
    if [[ ! -d "$llama/.git" ]]; then
        git init "$llama"
        git -C "$llama" remote add origin https://github.com/ggml-org/llama.cpp.git
        git -C "$llama" fetch --depth 1 origin "$revision"
        git -C "$llama" checkout --detach FETCH_HEAD
    fi
    [[ "$(git -C "$llama" rev-parse HEAD)" == "$revision" ]] || { echo "Unexpected llama.cpp revision"; exit 1; }
    "$P" -m pip install -e "$llama/gguf-py"
    cmake -S "$llama" -B "$llama/build" -DGGML_CUDA=OFF -DGGML_NATIVE=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TOOLS=ON
    cmake --build "$llama/build" --target llama-quantize -j "$jobs"
fi
# Starts an isolated local service and creates the model from the exact V3 adapter.
.venv/bin/python -m seed.bootstrap_model "$mode"
.venv/bin/python -m unittest discover -s tests
echo
echo "Installation complete. Start: ./start.sh"
echo "Cockpit: http://127.0.0.1:8085/live"
[[ "$mode" == full ]] || echo "Base-only: use ./start.sh --independent --web --lan --permanent --base-model --no-self-learn (set MILA_LAN_INTERFACE=lo for localhost)."

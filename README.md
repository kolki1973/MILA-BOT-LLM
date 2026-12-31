# MILA-BOT-LLM

> **New: [MILA NEXT — independent hybrid & self-learning](hybrid/README.md)** · One-command native Linux installer, trained V3 adapter and anonymized starting experience. The original LLM bot remains below.

A local LLM-controlled agent for Dungeon Crawl Stone Soup **0.35.0**. Watch the agent choose its own character, explore, fight, equip items and make decisions in the native WebTiles client.

Built as a GitHub fork of [nkhoit/dcss-ai](https://github.com/nkhoit/dcss-ai), with a local Ollama provider, updated 0.35 WebTiles protocol handling, native Linux launcher and saved-game lifecycle. No Docker, Flatpak, cloud LLM subscription, screen capture, or modification of the DCSS game source is required.

[Deutsch](docs/README.de.md) · [Upstream and permissions](docs/PROVENANCE.md)

## Architecture

```text
Qwen3 8B / Ollama (127.0.0.1:11435)
    ↕ structured tool calls, observations
MILA-BOT-LLM (Python 3.13)
    ↕ WebSocket (127.0.0.1:8080/socket)
DCSS 0.35.0 native WebTiles service
    ↳ browser spectator (http://127.0.0.1:8080/)
    ↳ local game saves
MILA-BOT-LLM → experience/ (JSONL and Lua-review cases)
```

The model sees structured game observations, not the desktop. Python validates and executes game tools; the model does not execute shell commands. Each decision normally allows one tool call before refreshing the state.

## Requirements

- Linux x86_64; development and local live validation on Gentoo, Python **3.13.18**.
- Python 3.13 with venv and pip, Git, GNU make, GCC/G++, Perl, pkg-config, curl, tar, zstd, util-linux (setsid/flock), SHA-256 tools.
- DCSS development dependencies: Lua 5.4 (or supported bundled Lua), ncurses, SQLite, zlib, libpng, FreeType, SDL2/image/mixer, fonts, bison/flex; see the [0.35.0 build instructions](https://github.com/crawl/crawl/blob/0.35.0/crawl-ref/INSTALL.md).
- Python dependency versions are recorded in `requirements.lock`; the installer creates a separate venv.
- Default local model: **`qwen3:8b-q4_K_M`**, 8.2 billion parameters, Q4_K_M quantization, approximately 5.2 GB model download. Recommended: 16–32 GB system RAM and a GPU with around 12 GB VRAM (tested with RTX 4070 12 GB). CPU inference is possible but slower. Actual memory depends on context size and backend.
- Reserve at least 20 GB free disk space for downloaded packages, build files, models and growing logs. Compile speed and disk needs vary. Initial installation needs internet.

On Gentoo, install the needed system development dependencies using Portage according to your local USE flags and Python targets. On Debian/Ubuntu, follow the upstream package list and provide a Python 3.13 interpreter with venv support. The installer does not change your package manager, root partition, global Ollama service or existing DCSS installation.

## Native installation

This fork creates its own local checkout of the official game (tag 0.35.0, exact commit verified), builds WebTiles with project-local data and save paths, installs the tested Python dependency set, downloads the official Ollama 0.30.11 Linux AMD64 release and verifies its SHA-256 digest. It pulls the default Qwen3 model into the project directory. No root privileges are required; the OS/compiler and GPU drivers still need to be installed separately.

```bash
git clone https://github.com/kolki1973/MILA-BOT-LLM.git
cd MILA-BOT-LLM
JOBS=6 ./install.sh
./start.sh
```

Use a project directory without spaces. Set `PYTHON=/path/to/python3.13` if needed. Use `./install.sh --skip-model` for setup without the model download, then `./start.sh --pull-model` later. The installer targets Linux x86_64 and the official standard Ollama binary; other architectures and GPU-specific distributions need manual adaptation.

To watch, open **http://127.0.0.1:8080/** in your browser and select the running **MilaBot** game in the lobby. Anonymous spectating does not require the bot password. A local account is created automatically on its first bot connection. The generated password lives only in `runtime/config.json`; do not publish it.

## Control and resume

| Command | Purpose |
| --- | --- |
| `./start.sh` | Start local Ollama, WebTiles and the agent |
| `./start.sh --single` | Play one character rather than repeat after death |
| `./start.sh --services-only` | Start services without the agent |
| `./start.sh --pull-model` | Download the configured model |
| `MILA_MODEL=qwen3:8b-q4_K_M ./start.sh` | Select a locally installed model |
| `./start.sh --benchmark` | Run repeatable structured-tool decision fixtures |
| `./start.sh --pilot --steps 24` | Bounded game pilot using a separate random test account |
| `./test.sh` | Offline provider, parser, experience and knowledge tests |

**To stop, press Ctrl+C once and wait.** The launcher signals the driver first, the driver attempts a normal DCSS save and verifies it, then the launcher stops its own services. Restart with the same local account and the same save directory to resume. Never delete or replace the save directory to resume. If saving cannot be confirmed, the driver reports failure; do not assume progress was saved. DCSS remains a permadeath game. The LLM conversation is not restored verbatim after a restart.

The running services listen on loopback only. Do not bind these interfaces to the internet. Ports 8080, 11435 and 8889 must be available. The project is intended for local single-user operation. The overlay/SSE service uses port 8889.

## Local data and privacy

| Directory | Contents |
| --- | --- |
| `webtiles/` | Official game checkout and native compiled binary |
| `.venv/` | Isolated Python packages |
| `ollama/` | Ollama binary, libraries, local home and model weights |
| `runtime/` | Generated config, local WebTiles accounts, settings, knowledge, overlay state |
| `saves/` | Local DCSS saves |
| `experience/` | Structured action/observation logs and review exports |
| `logs/` | Build and service logs |

These paths are ignored by Git. Never commit model weights, passwords, user databases or recordings. The recorded experience is useful for reviewing bad decisions and designing rules for another bot; it is **not automatic LLM fine-tuning**. The Ollama configuration disables cloud features. Local inference needs no external API key.

## Development status

- Added native Ollama provider with validated tool calls, bounded history and local-only endpoint.
- DCSS 0.35 parser/action updates (map and monster deltas, menus, consumables, input modes, save/quit handling).
- Autonomous live play, structured tool calls, isolated benchmark/pilot and save/resume verified on the original Gentoo installation.
- Local logs for evaluating tool decisions and exporting cases for Lua strategy review.
- Bounded deterministic death-screen handling (More, death inventory, game-over); only the server-confirmed result counts as death. A zero-HP revival may return to normal play. An unchanged state for 12 consecutive LLM decisions triggers save-and-stop instead of an indefinite GPU retry loop.
- This is experimental research code, not an optimal DCSS player. It can get stuck, make poor tactical choices or die. The fresh-clone installer was assembled from the working native setup; it still needs a complete clean-machine installation/build test. The tests in `test.sh` run without the game or model.

## Credits and licensing

Original bot: [nkhoit/dcss-ai](https://github.com/nkhoit/dcss-ai), preserved as a GitHub fork at upstream commit `1d5c818ce7380ae1872f9a782a9be39186dda739`. MILA additions and release preparation: kolki1973 and Mila (AI-assisted). Game: [crawl/crawl](https://github.com/crawl/crawl). Local inference: [Ollama](https://github.com/ollama/ollama), [Qwen3](https://ollama.com/library/qwen3). The upstream bot does not specify a software license; this fork does not claim that upstream code is open-source or grant additional rights to redistribute it. See [provenance](docs/PROVENANCE.md).

# MILA NEXT — a dungeon crawler that learns from its own games

**Native Lua tactics · local Qwen3-8B · persistent experience · autonomous QLoRA**  
DCSS 0.35.0 | Linux x86_64 | NVIDIA CUDA | No cloud API | No Docker

MILA NEXT is an experimental independent agent for Dungeon Crawl Stone Soup.
Watch a Minotaur Hunter explore, fight, retreat, buy supplies, upgrade gear
and restart automatically after death. It remembers measured outcomes from
previous games and consults a locally running, fine-tuned Qwen model. Once
enough diverse observations accumulate, it can train a new adapter, convert
it to GGUF, compare it against the previous model, and keep it only if the
quality gate passes.

[Deutsch](docs/README.de.md) · [Attribution](NOTICE.md) · [Seed and model](seed/README.md)

## Quick start

Linux x86_64 PC with a working NVIDIA driver, Python 3.11–3.13,
12 GB VRAM recommended, 32 GB RAM recommended, and **at least 100 GB
free disk for installation and future training**:

    git clone https://github.com/kolki1973/MILA-BOT-LLM.git
    cd MILA-BOT-LLM/hybrid
    ./install.sh
    ./start.sh

The installer downloads and builds pinned **official DCSS 0.35.0** source,
sets up isolated Python environments, verifies and unpacks Ollama, downloads
the exact Qwen3 base, reconstructs the included trained V3 adapter, merges
and quantizes it locally, restores starter experience and runs tests.
No existing save or local experience is replaced. Initial download and
compilation can take a long time. No system daemon or driver is installed.

Debian/Ubuntu prerequisites are installed using apt/sudo. On Gentoo or
another distro, install equivalent build tools, Lua 5.4 development,
ncurses, SQLite, zlib, libpng, FreeType, Python venv/dev, bison, flex, cmake,
ninja, zstd, git, curl, iproute2 and fonts, then run ./install.sh --skip-system.
The script has been syntax-, seed-, and unit-tested on Gentoo but **not
yet tested end-to-end on a clean machine**: experimental preview.

Open:

- **Live game:** http://127.0.0.1:8083/#watch-MilaNext
- **Cockpit:** http://127.0.0.1:8085/live

Default ./start.sh runs permanent mode and local-only cockpit. Ctrl+C
requests a clean save and stop. For a trusted private LAN use
./start.sh --independent --web --lan --permanent (optionally set
MILA_LAN_INTERFACE to your interface). The spectator is limited to the
private subnet and remote controls use a private control link; never
forward these HTTP ports to the Internet.

## How learning works

    Observed game
       ↓ checked Lua actions and later outcome
    SQLite experience ──→ Qwen tactical advice, while playing
       ↓ after confirmed death, enough diverse measured situations
    QLoRA continuation → merge → Q4_K_M GGUF → model evaluation
       ↓ only when better on fresh held-out cases without regression
    New model active → next run

The seed contains thousands of anonymized measured episodes and 148
game deaths plus the exact V3 adapter and 1,800/200 replay/validation
examples. Learning is **not** unrestricted model control or proof of
causal reward. Early training may remain in collecting mode for many
games. The GPU continuation pipeline was software-tested, but has not yet
completed a qualifying real-data automatic training cycle. No win-rate
or dungeon-completion guarantee.

- ./learn.sh --status shows readiness and model.
- ./learn.sh --report shows observed action outcomes and recent death windows (not causal evidence).
- --no-self-learn disables automatic training; --v3-model fixes the
  released adapter.
- ./install.sh --base-only skips full model bootstrap. Then run
  MILA_LAN_INTERFACE=lo ./start.sh --independent --web --lan --permanent --base-model --no-self-learn.
- Installed data lives under experience/, runtime-independent-web/,
  ollama/, training/. Keep these if reinstalling; do not commit them.

## Release status

Independent port and policy: 58 public-package Python unit tests, including
304 Lua policy assertions; original Gentoo project has 79 unit tests.
The isolated escape-hatch recovery and the New Year survival changes were
also tested against copies of real saved games. See [the update notes](docs/2027-01-01-survival-learning.md). The one-command fresh-machine install and the first actual
automatic GPU update still need end-to-end validation. Issues and testing
reports welcome.

Independent source: MIT; V3 adapter: Apache-2.0. Upstream components retain
their licenses. See [NOTICE](NOTICE.md).

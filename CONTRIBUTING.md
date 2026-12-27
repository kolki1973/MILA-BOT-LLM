# Contributing to MILA-BOT-LLM

This project is maintained as a fork of nkhoit/dcss-ai. Review [provenance and permissions](docs/PROVENANCE.md) before contributing; the upstream project has no identified software license.

- Read AGENTS.md and README.md.
- Use Python 3.13. Install with ./install.sh or create a venv and install requirements.lock to run offline tests.
- Run ./test.sh. For real-game integration tests, use a separate disposable WebTiles instance and test accounts, never the active bot or a human's character.
- For new game actions, update the game API, tool schema, system prompt and tests together.
- Document changes and test results. Do not upload models, account data, passwords, game saves, personal logs or experience records.
- No Docker or modifications to the DCSS game are needed.

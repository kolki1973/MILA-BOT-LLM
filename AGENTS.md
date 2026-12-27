# MILA-BOT-LLM coding guide

Public fork of nkhoit/dcss-ai. See docs/PROVENANCE.md for attribution and licensing.

## Architecture and boundaries
- dcss_ai/game/ owns parsed game state, prompts, actions, save confirmation and DCSS 0.35 protocol details.
- dcss_ai/webtiles.py is the WebSocket transport; no tactical decisions.
- dcss_ai/tools.py defines provider-neutral, validated tool handlers.
- dcss_ai/providers/ handles LLM inference and tool call schemas. Ollama uses the local native API.
- dcss_ai/driver.py orchestrates sessions, game lifecycle, shutdown and retries.
- dcss_ai/config.py owns defaults and loading; CLI overrides local config.
- dcss_ai/experience.py records local action/observation cases; evaluate.py handles isolated benchmark/pilot.
- system_prompt.md is the gameplay prompt. Keep tool names and argument schemas in sync.

For new actions, use the game's central action dispatcher, respect pending prompts and menu state, validate arguments and test protocol behavior. Never interpret a text-input prompt as death. Keep save/quit paths separate: normal shutdown must request a save, verify it and report failure if it cannot be confirmed.

## Native setup and tests

Use Python 3.13 and the root install.sh/start.sh/test.sh scripts. No Docker. Run ./test.sh before and after changes. Integration tests and tests/test_mock_provider.py need a **separate disposable** WebTiles runtime/account on port 8080; never run those tests against a user's active game. CI runs offline unit tests. Use random usernames and test invariants rather than random game outcomes.

Do not store secrets in config.json. Runtime configuration, logs, accounts, models, experiences, generated knowledge and saves are local-only. Keep loopback-only service binding. Never change DCSS game source to implement a bot behavior.

## Style

Use type hints, clear docstrings, logging, f-strings and focused tests. Keep pull requests small, describe changes and observed test results. Preserve upstream attribution.

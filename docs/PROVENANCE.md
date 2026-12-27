# Provenance and permissions

MILA-BOT-LLM is a public GitHub fork of [nkhoit/dcss-ai](https://github.com/nkhoit/dcss-ai). Base commit: 1d5c818ce7380ae1872f9a782a9be39186dda739. The original contributor history is preserved.

The upstream project has no identified software license at the fork base. GitHub allows public repositories to be forked within its service. That does not automatically grant general redistribution or relicensing rights. Do not infer a permissive or copyleft license for the original code. See [GitHub's licensing guidance](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository). Contact the upstream author before broader redistribution or licensing. No blanket license is asserted for this fork.

MILA-specific development includes the native Linux setup and launcher, Ollama provider, game protocol compatibility changes, lifecycle/save handling, experience recording, benchmarks and related tests. The project is maintained by kolki1973 with Mila's AI-assisted development.

External software and model weights are not bundled:
- Dungeon Crawl Stone Soup: [crawl/crawl](https://github.com/crawl/crawl), tag 0.35.0, commit c5371359e89cfeca8e81a352f17019da98ac79e1. See its own licensing notices.
- Ollama: [ollama/ollama](https://github.com/ollama/ollama), official native Linux AMD64 v0.30.11 release.
- Qwen3: [Ollama model library](https://ollama.com/library/qwen3), qwen3:8b-q4_K_M; see the model's own license and terms.
- Python packages: installed separately under their own respective licenses.

The game source, compiled binary, model weights, account databases, local configuration secrets, personal logs and saves are not included in this repository.

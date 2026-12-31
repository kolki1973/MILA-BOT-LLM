# Starter experience and V3 adapter

- 4164 measured checked game situations and 148 recorded game deaths, exported from the project's own gameplay. Run identifiers pseudonymized; timestamps, saves, audit paths and personal details excluded. Not a causal reward dataset.
- V3 replay/evaluation label bank (1,800 train / 200 eval). Run identifiers pseudonymized; exact original game-context prompts and labels kept. Game reference fields describe factual upstream monster statistics; see attribution. Original deployment accuracy is not a win-rate guarantee.
- Qwen3-8B V3 LoRA adapter: exact trained safetensors, base revision recorded in training/models/base-revision.txt. Derived from Qwen3-8B (Apache-2.0); see training/QWEN-LICENSE.txt. Data labels are weak tactical annotations, not expert or win-rate guarantees.
- Game-specific names and facts refer to Dungeon Crawl Stone Soup, generated monster database is built locally from the pinned upstream source. No game binaries, source tree, personal saves or private logfiles bundled.

# Attribution and boundaries

MILA NEXT is an independent Lua/Python automation and local Qwen advisor
for Dungeon Crawl Stone Soup (DCSS). It is not a copy of the game or an
official Crawl project.

- [Dungeon Crawl Stone Soup](https://github.com/crawl/crawl), version 0.35.0,
  commit c5371359e89cfeca8e81a352f17019da98ac79e1. Original source and assets
  are downloaded from the upstream project during installation and remain
  under their upstream licenses: see upstream CREDITS.txt and docs/license.
  Factual game statistics in prompts refer to that version; monster index
  is generated locally by knowledge/build_monsters.py from the upstream
  data. The game and its artwork are not bundled in this repository.
- Inspiration and prior local project: [elliptic/qw](https://github.com/elliptic/qw)
  and the Crawl community. The historic local qw-derived Lua tree has
  unresolved redistribution provenance and is deliberately excluded. The
  independent policy and adapter are the newly developed implementation.
- [Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B), pinned revision
  b968826d9c46dd6066d109eabc6255188de91218. Apache License 2.0; license
  included as training/QWEN-LICENSE.txt. V3 is a modified model via our
  QLoRA adapter, not an upstream Qwen release. Model adapter remains
  Apache-2.0; base weights downloaded separately, no base weights bundled.
- [Ollama](https://github.com/ollama/ollama) v0.30.11 and
  [llama.cpp](https://github.com/ggml-org/llama.cpp), pinned revision
  7bbd213072979b31829186d401fdfd8bd917e655, obtained separately with upstream
  notices. Other dependencies are obtained from their standard registries.
- Seed: anonymized local gameplay measurements and individually AI-reviewed
  or synthetic tactical prompts, not human expert annotations, see seed/README.md.
  No original personal saves, raw logs, credentials, or home paths.

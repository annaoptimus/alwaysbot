# AlwaysBot Architecture

Modular, config-driven, future-proof. Inspired by Hermes Agent + neural memory principles.

## Core Principles

1. **No vendor lock-in** — Any OpenAI-compatible endpoint works (base_url + api_key + model).
2. **Config-driven** — New models added via YAML, no code change required.
3. **Pluggable** — Providers, memory backends, tools and orchestration strategies are plugins.
4. **Per-bot isolation** — Each bot has its own environment, memory, computer and model strategy.
5. **Always-on** — Docker + Tailscale, usable from anywhere.

## High-level Components

```
├── Provider Registry     (any API, custom or built-in)
├── Memory System         (multi-layer neural-inspired)
├── Orchestration Layer   (routing, delegation, routines)
├── Bot Runtime           (isolated Docker env + filesystem)
├── Connectors            (email, GitHub, Slack, etc.)
└── Access Layer          (Web, API, Tailscale, mobile)
```

## Provider System

- Built-in providers: DeepSeek, Qwen/Alibaba, Xiaomi MiMo, Anthropic, OpenAI, xAI/Grok, Gemini, OpenRouter, local (Ollama/vLLM)
- Named custom providers (any OpenAI-compatible endpoint)
- Routing strategies: principal, fallback, task-type, cost, quality, parallel
- Context length auto-detection + per-model overrides
- Future models: just add a new entry in config

See `docs/providers.md` and `configs/providers.example.yml`.

## Memory System

Multi-layer, inspired by neuroscience and Othman's neural organization:

| Layer       | Duration     | Purpose                          |
|-------------|--------------|----------------------------------|
| Working     | Session      | Current context                  |
| Short-term  | Hours–Days   | Recent interactions              |
| Episodic    | Weeks–Months | Specific events / conversations  |
| Semantic    | Permanent    | Facts, preferences, knowledge    |

Mechanisms: consolidation, controlled forgetting, reconsolidation, hybrid retrieval.

Pluggable backends (local SQLite/vector, Honcho, Mem0, custom).

See `docs/memory.md`.

## Orchestration

- Per-bot model strategies
- Task delegation (sub-agents)
- Mixture-of-Agents (optional)
- Routines / cron
- Sharing & agent rental

## Extensibility

- Provider plugins
- Memory provider interface
- Tool / skill plugins
- Everything config-driven

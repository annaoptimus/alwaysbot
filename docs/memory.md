# Memory System

Multi-layer memory inspired by neuroscience and neural organization (Othman).

## Layers

| Layer      | Storage          | Lifetime     | Content                     |
|------------|------------------|--------------|-----------------------------|
| Working    | In-memory / Redis| Session      | Current conversation        |
| Short-term | SQLite / Vector  | Hours–Days   | Recent turns & summaries    |
| Episodic   | Vector + metadata| Weeks–Months | Specific events             |
| Semantic   | Knowledge graph / Vector | Permanent | Facts, preferences, skills |

## Mechanisms

- **Consolidation** (sleep-like): periodic summarization and promotion between layers
- **Controlled forgetting**: decay + interference
- **Reconsolidation**: update memory on retrieval
- **Hybrid retrieval**: semantic + recency + importance + entity graph

## Pluggable Backends

Implement the `MemoryProvider` interface:

- `write(event)`
- `recall(query, layers, limit)`
- `consolidate()`
- `forget(criteria)`

Supported out of the box (planned):
- Local (SQLite + optional vector)
- Honcho
- Mem0
- Custom

## Per-bot Memory

Each bot has its own isolated memory volume. Sharing is explicit (project or agent rental).

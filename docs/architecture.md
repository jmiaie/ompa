# Architecture

The three layers of an OMPA vault and the layout of the Python package. Moved here from the README. Back to the [README](https://github.com/jmiaie/ompa/blob/main/README.md).

## Three-Layer Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/architecture-dark.svg">
  <img alt="OMPA architecture: agent → interfaces (MCP, CLI, Python, hooks) → vault, palace and temporal KG → local hybrid search → cited results; opt-in audit memory." src="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/architecture-light.svg" width="100%">
</picture>

```
┌───────────────────────────────────────────────────────────────┐
│  Layer 1: Vault  (human-navigable markdown)                   │
│  brain/  work/  org/  perf/  ← obsidian-mind structure        │
├───────────────────────────────────────────────────────────────┤
│  Layer 2: Palace  (agent-accessible metadata)                 │
│  wings → rooms → drawers  (vault file references)             │
│  halls: facts · events · discoveries · preferences            │
│  tunnels: cross-wing connections                              │
├───────────────────────────────────────────────────────────────┤
│  Layer 3: Knowledge Graph  (temporal triples)                 │
│  SQLite: subject → predicate → object + validity window       │
│  Query any entity's history at any point in time              │
└───────────────────────────────────────────────────────────────┘
```

## Package Structure

```
ompa/
├── core.py              # Ompa main class - lifecycle, hooks, dual-vault
├── vault.py             # Vault management (brain/work/org/perf)
├── palace.py            # Palace metadata (wings/rooms/drawers/halls/tunnels)
├── knowledge_graph.py   # Temporal KG (SQLite triples + validity windows)
├── hooks.py             # 5 lifecycle hooks + HookManager
├── classifier.py        # 15 message types with auto-routing
├── semantic.py          # Semantic index (resident float16 matrix) + RRF hybrid
├── keyword.py           # BM25 keyword index (stdlib SQLite FTS5)
├── audit.py             # Hash-chained audit log, Merkle checkpoints, signing, bundles
├── governance.py        # ACL, retention, legal hold, forget(), as_of views
├── provenance.py        # Citations for search / KG results
├── mcp_server.py        # MCP protocol server (25 tools)
├── config.py            # Dual-vault configuration
└── cli.py               # typer CLI (40 commands)
```

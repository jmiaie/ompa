# CLAUDE.md — OMPA

You are building **OMPA** (Obsidian-MemPalace-Agnostic) — give your agent a memory it can write and cite.

## What It Does

Gives any AI agent persistent memory with:
- **Vault** (obsidian-mind conventions): brain/work/org/perf folders, wikilinks, frontmatter
- **Palace** (MemPalace): wings/rooms/closets/drawers metadata layer
- **Knowledge Graph**: temporal SQLite triples with validity windows
- **5 Lifecycle hooks**: session_start, user_message, post_tool, pre_compact, stop
- **15 Message types**: with routing hints (DECISION, INCIDENT, WIN, etc.)
- **Semantic search**: local sentence-transformers (zero API cost)
- **MCP server**: 28 tools via Model Context Protocol; 9 are listed by default (the `core` profile), `--profile full` lists all

## Package Structure

```
ompa/
├── __init__.py          # Public API exports
├── __main__.py          # python -m ompa support
├── core.py              # Ompa main class
├── vault.py             # Vault management
├── palace.py            # Palace metadata (wings/rooms/closets/drawers)
├── knowledge_graph.py   # Temporal KG (SQLite triples)
├── kg_view.py           # `ompa kg-view` page (with kg_view.html; the same two files ship in Locus, change both)
├── hooks.py             # 5 lifecycle hooks + HookManager
├── classifier.py        # 15 message types + multilingual
├── semantic.py          # Local semantic search
├── trash.py             # Trash for deleted notes (.palace/trash/; delete_note / restore_note)
├── mcp_server.py        # MCP protocol server (28 tools, core/full profiles)
└── cli.py               # typer CLI
```

## Key APIs

```python
from ompa import Ompa

ao = Ompa(vault_path="./workspace")

# Lifecycle
result = ao.session_start()    # ~2K tokens
result = ao.handle_message(msg) # ~100 tokens
ao.post_tool("write", {"file_path": "work/active/auth.md"})
ao.stop()

# Palace
ao.palace.list_wings()
ao.palace.create_tunnel("Kai", "Orion", "auth-migration")

# KG
ao.kg.add_triple("Kai", "works_on", "Orion", valid_from="2025-06-01")
ao.kg.query_entity("Kai")

# Search
ao.search("authentication", wing="Orion", room="auth-migration")

# Delete goes to the vault's trash (.palace/trash/); restore puts it back
r = ao.delete_note("work/old-plan.md")
ao.restore_note(r["trash_id"])
```

## MCP Server

```bash
# Claude Code (uvx needs --from: the package is ompa, the command is ompa-mcp)
claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from ompa@latest ompa-mcp

# Listed by default (core profile):
# ao_session_start, ao_search, ao_retrieve, ao_write,
# ao_kg_query, ao_kg_add, ao_status, ao_forget, ao_delete
# All 28 tools: add --profile full or set OMPA_MCP_PROFILE=full.
# ao_delete is in core (by path, or by tag with a dry run first); ao_restore / ao_trash
# are full-profile only: docs/guides/delete-and-trash.md
# Full table: docs/features.md
# --read-only or OMPA_MCP_READ_ONLY=1 serves only tools marked "read" in TOOL_PERMS
```

**Read-only mode trusts `TOOL_PERMS`**: a new tool marked `read` is served by `--read-only`, so it may not change anything but the search index. `tests/test_read_only.py` calls every tool over stdio and compares the vault on disk. A new method that writes must call `gov.require("write", ...)` or `_refuse_if_read_only`.

## Architecture Decisions

1. **Lazy semantic loading**: `SemanticIndex._model` loaded on first access
2. **Framework-agnostic**: Pure Python, no agent SDK deps
3. **Vault + Palace dual-layer**: Vault=source of truth, Palace=retrieval acceleration
4. **Verbatim storage**: No summarization (OMPA's measured LongMemEval-S numbers: benchmarks/README.md)
5. **Temporal KG**: SQLite triples with validity windows
6. **Path traversal guards**: All vault file ops resolve + boundary-check paths
7. **Context managers**: All SQLite connections use `with` for leak-free operation

## Development

```bash
pip install -e ".[all]"   # Install with all deps
pip install -e ".[dev]"   # Dev deps

# Run tests
pytest tests/ -v
# Version and description drift (pyproject, server.json, __version__, docs):
pytest tests/test_distribution.py
# Release checklist: docs/RELEASING.md

# CLI (`ompa` since 1.3.0; `ao` is the same CLI under its older name)
ompa init
ompa status
ompa classify "message"
ompa wings
ompa kg-query "Entity"
```

## Adding Message Types

1. Add enum to `MessageType` in `classifier.py`
2. Add regex patterns to `PATTERNS[MessageType]`
3. Add routing hints to `ROUTING_HINTS[MessageType]`
4. Add folder to `FOLDER_MAP[MessageType]`

## Adding Custom Hooks

```python
from ompa.hooks import Hook, HookContext, HookResult

class MyHook(Hook):
    def __init__(self):
        super().__init__("my_hook", token_budget=50)
    def execute(self, context: HookContext, **kwargs) -> HookResult:
        return HookResult(hook_name=self.name, success=True, output="...", tokens_hint=50)

ao = Ompa("./workspace")
ao.hooks.register_hook("my_hook", MyHook())
```

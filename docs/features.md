# Feature reference

Lifecycle hooks, message types, every MCP tool, audit memory, dual-vault mode, the CLI, framework adapters and a comparison with related projects. Moved here from the README. Back to the [README](https://github.com/jmiaie/ompa/blob/main/README.md).

## Features

### 5 Lifecycle Hooks

| Hook | Token Budget | Fires When |
|------|-------------|------------|
| `session_start` | ~2,000 | Session begins - full context injection |
| `user_message` | ~100 | Each incoming user message |
| `post_tool` | ~200 | After each tool call |
| `pre_compact` | ~100 | Before context compaction |
| `stop` | ~500 | Session ends - wrap-up and persist |

### 15 Message Types

Auto-classified and routed to the right vault folder:

`DECISION` · `INCIDENT` · `WIN` · `LOSS` · `BLOCKER` · `QUESTION` · `SUGGESTION` · `REVIEW` · `BUG` · `FEATURE` · `LEARN` · `RETROSPECTIVE` · `ALERT` · `STATUS` · `CHORE`

```bash
ompa classify "We decided to go with Postgres over MySQL"
# → MessageType.DECISION → vault/work/decisions/2026-05-07-postgres.md
```

### MCP Server (28 Tools)

Plug directly into **Claude Desktop, Cursor, or Windsurf** with one command:

```bash
claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from ompa@latest ompa-mcp
# or, after pip install ompa / uv tool install ompa:
claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- ompa-mcp
```

| Tool | Description |
|------|-------------|
| `ao_session_start` | Inject full memory context (~2K tokens) |
| `ao_classify` | Route a message to the right vault folder |
| `ao_search` | Hybrid keyword + semantic search across vault |
| `ao_retrieve` | Search, then read a bounded slice of each hit |
| `ao_kg_query` | Query knowledge graph for an entity |
| `ao_kg_add` | Add a triple to the knowledge graph |
| `ao_kg_stats` | Knowledge graph statistics |
| `ao_palace_wings` | List all wings |
| `ao_palace_rooms` | List rooms in a wing |
| `ao_palace_tunnel` | Create/traverse cross-wing tunnel |
| `ao_validate` | Validate vault structure |
| `ao_wrap_up` | Session summary + persist |
| `ao_status` | Vault health status |
| `ao_orphans` | Detect orphaned notes |
| `ao_init` | Initialize a new vault |
| `ao_write` | Write a note (indexed, KG-extracted, audited) |
| `ao_kg_populate` | Extract facts from notes into the KG |
| `ao_sync` | Rebuild the knowledge graph, palace and search index from the vault |
| `ao_export` / `ao_import` | Move notes between personal and shared vaults |
| `ao_audit_verify` | Verify the tamper-evident audit chain (+ note drift) |
| `ao_audit_head` | Current chain head, for external anchoring |
| `ao_audit_export` | Exportable JSON evidence bundle |
| `ao_forget` | Right-to-erasure (dry run by default) |
| `ao_as_of` | What the agent knew at time T |
| `ao_delete` | Move one note, or every note with a tag, to the vault's trash (restorable) |
| `ao_restore` | Put a deleted note back where it was |
| `ao_trash` | List deleted notes and their trash ids |

`ao_delete` is in the `core` profile from 1.5.0; `ao_restore` and `ao_trash` are in the `full` profile only. See
[Delete, restore and the trash](guides/delete-and-trash.md).

### Audit Memory (opt-in)

Tamper-evident, hash-chained audit log of every memory mutation, with Merkle
checkpoints, optional Ed25519/HMAC signing and exportable evidence bundles.
Also: citations (path, line/byte span, content hash, author, recorded and valid
time) on search and KG results, `as_of(t)` point-in-time views, retention TTLs,
legal hold, right-to-erasure with proof of deletion, and per-vault ACLs.
Stdlib-only (`pip install ompa[audit]` adds Ed25519). Off by default.

```python
ompa = Ompa(vault_path="./vault", audit=True, principal="agent-7")
ao.search("Orion budget")[0].citation
ao.audit_verify()["ok"]
```

See [docs/AUDIT.md](AUDIT.md) for the threat model, the guarantees and
non-guarantees, migration and a compliance mapping (supports, not certifies).

### Dual-Vault Mode

Isolate team/org content from personal or private notes:

```python
from ompa import Ompa, DualVaultConfig, IsolationMode

config = DualVaultConfig(
    shared_vault="./team-vault",
    personal_vault="./private-vault",
    mode=IsolationMode.AUTO,
)
ompa = Ompa(config=config)
```

## CLI Reference

```
ompa init              Initialize a new vault
ompa status            Health check and stats
ompa session-start     Inject memory context (use at session start)
ompa classify <msg>    Classify and route a message
ompa search <query>    Hybrid search (BM25 + semantic)
ompa orphans           Detect orphaned notes
ompa wrap-up           Session summary and save
ompa wings             List palace wings
ompa rooms <wing>      List rooms in a wing
ompa tunnel            Create/traverse cross-wing tunnel
ompa kg-query <entity> Query knowledge graph
ompa kg-timeline <e>   Entity timeline
ompa kg-view [entity]  See the graph as a picture, in your browser
ompa kg-stats          Knowledge graph statistics
ompa validate          Validate vault structure
ompa rebuild-index     Rebuild the search indexes
ompa audit …           enable | verify | head | log | export | verify-bundle | keygen | as-of
ompa forget <subject>  Right-to-erasure with a tombstone in the audit chain
ompa delete <path>     Move a note to the trash
ompa restore <id>      Put a deleted note back
ompa trash …           (list) | empty               (deleted notes)
ompa retention …       add | list | apply | remove   (TTL rules)
ompa hold …            add | release                 (legal hold)
ompa acl …             init | show                   (vault access control)
```

## Framework Compatibility

| Agent Framework | Integration Method |
|---|---|
| Claude Code | Python API + MCP server |
| OpenClaw | Python API + MCP server |
| Codex | Python API + MCP server |
| Gemini CLI | Python API + MCP server |
| LangChain | Python API + `OmpaRetriever`, `OmpaMemory` |
| LlamaIndex | Python API + `OmpaReader`, `OmpaVaultRetriever` |
| OpenAI Agents SDK | Python API + `OmpaAgentHooks` |
| Custom agents | Python API |

Adapter install, usage and examples: [Framework integrations](guides/integrations.md).

## Comparison

| Feature | **OMPA** | MemPalace | obsidian-mind |
|---|---|---|---|
| Framework support | **Any** | Claude Code only | Claude Code only |
| Memory layers | **Vault + Palace + KG** | Palace + KG | Vault only |
| Search | **Local BM25 + optional local embeddings (free)** | ChromaDB API | QMD (paid) |
| Temporal KG | **SQLite ✓** | SQLite ✓ | ✗ |
| MCP server | **28 tools** | 15 tools | ✗ |
| CLI | **44 commands** | ✗ | ✗ |
| Lifecycle hooks | **5** | 3 | 3 |
| Message types | **15** | 15 | 5 |
| Verbatim storage | **✓** | ✓ | ✗ |
| Multi-agent | **✓** | ✗ | ✗ |
| Dual-vault isolation | **✓** | ✗ | ✗ |

<sub>OMPA's column is checked against this repo. The other columns come from those projects' docs when the table was written and have not been re-verified.</sub>

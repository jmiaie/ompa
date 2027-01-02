# Quickstart

This guide walks you from zero to a running OMPA vault in under 5 minutes.

## Install or upgrade

Pick one installer. `uv tool install` keeps the CLI in its own environment, so a later `pip install` does not add packages to that `ompa`. Install extras with the same installer.

CLI on PATH:

```bash
uv tool install --upgrade ompa                  # keyword search; upgrades a previous uv tool install
uv tool install --upgrade "ompa[semantic-lite]" # hybrid search without PyTorch
```

Current Python environment, including the Python API examples below:

```bash
pip install -U ompa                # keyword search, no ML dependencies
pip install -U "ompa[all]"         # hybrid search (sentence-transformers) plus tiktoken
```

Newest CLI with nothing installed:

```bash
uvx ompa@latest --version
```

Requires Python 3.10+. `@latest` makes `uvx` check PyPI for a newer release. Pin `ompa==1.6.0` when you need a frozen install.

## Initialize a vault

Navigate to your project directory and run:

```bash
ompa init
```

This creates the vault structure:

```
./
├── brain/        # Persistent agent memory: North Star, active work, people
├── work/         # Project work: decisions, incidents, wins, features
├── org/          # Organization: people, teams, processes
├── perf/         # Performance: retros, reviews, blockers
└── .palace/      # Agent metadata: wings, rooms, KG database, semantic index
```

Verify with:

```bash
ompa status
ompa doctor      # Full health check
```

## Use in a session

### CLI workflow

```bash
# At session start — inject ~2K tokens of context
ompa session-start

# Route a message to the right vault folder
ompa classify "We decided to go with Postgres over MySQL"
# → MessageType.DECISION → work/decisions/...

# Search (keyword-only without a semantic extra)
ompa search "database decisions"

# Query the knowledge graph
ompa kg-query "Postgres"

# End of session
ompa wrap-up
```

`ao` is the same CLI under its older name.

### Python API

```python
from ompa import Ompa

ao = Ompa(vault_path="./workspace")

# Session start — returns ~2K token context string
context = ao.session_start()
print(context.output)  # inject this into your agent's system prompt

# Handle a user message
ao.handle_message("We're switching to Postgres for the main DB")

# After a tool call
ao.post_tool("write", {"file_path": "work/decisions/postgres.md"})

# Search
results = ao.search("authentication decisions")
for r in results:
    print(f"{r.score:.2f}  {r.path}")

# Knowledge graph
ao.kg.add_triple("Kai", "works_on", "auth-service", valid_from="2026-01-01")
facts = ao.kg.query_entity("Kai")

# End session
ao.stop()
```

## MCP server (Claude Desktop / Cursor)

Add OMPA as an MCP server so Claude can access your vault directly:

```bash
claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from ompa@latest ompa-mcp
```

Then restart the client. The server exposes 28 tools, including `ao_session_start`, `ao_search`, `ao_retrieve`, and `ao_classify`. By default it lists the 9 tools of the `core` profile; add `--profile full` for all of them (see [Tool profiles](guides/mcp.md#tool-profiles)).

See the [MCP Server guide](guides/mcp.md) for full setup instructions.

## Semantic search

Semantic search is optional and uses local embeddings — no OpenAI/Anthropic API calls.

```bash
# Same installer as the CLI:
uv tool install --upgrade "ompa[semantic]"   # or "ompa[semantic-lite]" without PyTorch
# or, in the current Python environment:
pip install -U "ompa[semantic]"              # or "ompa[semantic-lite]"
ompa rebuild-index                           # Build the index from your vault
ompa search "your query"                     # hybrid ranking when a semantic extra is installed
```

## Next steps

- [Lifecycle Hooks](guides/hooks.md) — wire OMPA into your agent's session loop
- [Dual-Vault](guides/dual-vault.md) — separate shared and personal notes
- [Message Types](guides/message-types.md) — all 15 types and their routing rules
- [API Reference](api/ompa.md) — full `Ompa` class documentation

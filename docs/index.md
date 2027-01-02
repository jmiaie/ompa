# OMPA

**Give your agent a memory it can write and cite.**

A verbatim markdown vault, a temporal knowledge graph and local search, served over MCP. With an audit trail and right-to-erasure. No LLM calls to store or search.

[![PyPI](https://img.shields.io/pypi/v/ompa?color=blue)](https://pypi.org/project/ompa/)
[![Python](https://img.shields.io/pypi/pyversions/ompa)](https://pypi.org/project/ompa/)
[![License](https://img.shields.io/pypi/l/ompa)](https://github.com/jmiaie/ompa/blob/main/LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-listed-blueviolet?logo=modelcontextprotocol&logoColor=white)](https://registry.modelcontextprotocol.io/?q=io.github.jmiaie/ompa)

---

OMPA stores what an agent writes as markdown a person can read, and search returns the note path and the line it is on. LongMemEval-S R@5 **0.970** out of the box (keyword, no ML dependencies); **0.981** with `[semantic]` (hybrid BM25 + local MiniLM). 470 questions, 0 LLM calls. See [Benchmarks](benchmarks.md).

## Install or upgrade

```bash
uv tool install --upgrade ompa     # CLI on PATH; upgrades a previous uv tool install
pip install -U ompa                # upgrade in the current Python environment
uvx ompa@latest --version          # newest CLI with nothing installed
```

`@latest` makes `uvx` check PyPI for a newer release. Pin `ompa==1.6.0` when you need a frozen install. These lines are alternatives. `uv tool install` isolates the CLI, so add a semantic extra with the same installer (`uv tool install --upgrade "ompa[semantic-lite]"`), not with a later `pip install`.

## Quick start

```bash
pip install ompa
mkdir my-vault && cd my-vault && ompa init
ompa write-note "We decided to use Postgres for sessions." --file-path work/decisions/postgres.md
ompa search "Postgres sessions"
```

`ompa` is the CLI and `ompa-mcp` is the MCP server. `ao` and `ao-mcp` are the same commands under their older names.

MCP clients (Claude Code shown):

```bash
claude mcp add ompa --env OMPA_VAULT_PATH=$HOME/ompa-vault -- uvx --from ompa@latest ompa-mcp
```

## Why OMPA (vs raw Obsidian)?

**[OMPA vs raw Obsidian](why-ompa.md)**: what OMPA adds for an agent on top of a markdown vault, and when a plain vault is enough.

**[Locus vs OMPA: when to use which](ompa-vs-locus.md)** — retrieval over a folder of files, or a vault the agent writes and cites.

## Companion stack

| Layer | Project | Role |
|---|---|---|
| Memory | **OMPA** | Vault + palace + temporal KG |
| Retrieval | **[Locus](https://github.com/jmiaie/locus)** | Vectorless, explainable RAG |

## What's next

- [Quickstart guide](quickstart.md) — detailed walkthrough
- [Install or upgrade](quickstart.md#install-or-upgrade)
- [Lifecycle Hooks](guides/hooks.md) — wire OMPA into any agent
- [MCP Server](guides/mcp.md) — Claude Desktop / Cursor setup
- [API Reference](api/ompa.md) — full Python API docs
- [Release checklist](RELEASING.md) — keep public descriptions in sync

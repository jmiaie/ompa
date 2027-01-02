<!-- mcp-name: io.github.jmiaie/ompa -->

<div align="center">

# OMPA

**Give your agent a memory it can write and cite.**

A verbatim markdown vault, a temporal knowledge graph and local search, served over MCP.<br>
With an audit trail and right-to-erasure. No LLM calls to store or search.

[![PyPI](https://img.shields.io/pypi/v/ompa?color=blue)](https://pypi.org/project/ompa/)
[![License: MIT](https://img.shields.io/pypi/l/ompa)](https://github.com/jmiaie/ompa/blob/main/LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-listed-blueviolet?logo=modelcontextprotocol&logoColor=white)](https://registry.modelcontextprotocol.io/?q=io.github.jmiaie/ompa)
[![Python](https://img.shields.io/pypi/pyversions/ompa)](https://pypi.org/project/ompa/)
[![CI](https://github.com/jmiaie/ompa/actions/workflows/ci.yml/badge.svg)](https://github.com/jmiaie/ompa/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-jmiaie.github.io%2Fompa-blue)](https://jmiaie.github.io/ompa/)

</div>

| If you want to | Use |
|:---|:---|
| Give an agent a memory it can write to and cite | **OMPA** (this repo) |
| Search documents you already have, and see why each result came back | **[Locus](https://github.com/jmiaie/locus)** |

Not sure which? [OMPA vs Locus](https://github.com/jmiaie/ompa/blob/main/docs/ompa-vs-locus.md).

**Benchmark:** LongMemEval-S R@5 **0.970** out of the box (keyword, no ML dependencies); **0.981** with `[semantic]` (hybrid BM25 + local MiniLM). 470 questions, 0 LLM calls. `[semantic-lite]` runs the same hybrid search without PyTorch. [Method and caveats](#benchmarks).

**Install** (needs [uv](https://docs.astral.sh/uv/); nothing to `pip install`):

```bash
# 1. add the MCP server (Claude Code shown; the vault folder is created on first use)
claude mcp add ompa --env OMPA_VAULT_PATH=$HOME/ompa-vault -- uvx --from ompa@latest ompa-mcp
# 2. tell your agent: "Remember that we chose Postgres for sessions."
# 3. in a later session: "What did we decide about sessions, and where is it written down?"
```

Other clients: [Install](#install).

<div align="center">

<img alt="Terminal demo of the OMPA quick start: a vault is created with ompa init, a decision is written with the Python API, and a search returns the note path, the match type and the line it is on." src="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/demo.gif" width="760">

**Works with** Claude Desktop · Claude Code · Cursor · VS Code · Codex · Windsurf · Python

[Quick start](#quick-start) &nbsp;·&nbsp;
[Install](#install) &nbsp;·&nbsp;
[Benchmarks](#benchmarks) &nbsp;·&nbsp;
[How it works](#how-it-works) &nbsp;·&nbsp;
[MCP tools](#mcp-server-28-tools) &nbsp;·&nbsp;
[Docs](https://jmiaie.github.io/ompa/)

</div>

---

## Quick start

Thirty seconds, Python 3.10+:

```bash
pip install ompa
mkdir my-vault && cd my-vault && ompa init
python -c "
from ompa import Ompa
ao = Ompa(vault_path='.')
ao.write(content='We decided to use Postgres for sessions.',
         file_path='work/decisions/postgres.md', date='2026-11-02')
for r in ao.search('Postgres sessions'):
    print(r.path, r.match_type, 'line', r.citation['line_start'])
"
```

That prints the note path, `keyword`, and `line 7`. Without the semantic extra, search is keyword-only (BM25).

**Want a guided tour first?** `ompa demo` builds a throwaway vault in `./ompa-demo` and walks through four examples: remembering a decision and finding it later with a line citation, facts that change over time, noticing a note that was edited behind the agent's back, and forgetting a person on request. The command arrived in release 1.3.1. With [uv](https://docs.astral.sh/uv/) and nothing installed: `uvx ompa@latest demo`. Guide: [four worked examples](https://github.com/jmiaie/ompa/blob/main/docs/guides/demo.md). Or try the same examples in a browser, with nothing to install: [OMPA demo on Hugging Face](https://huggingface.co/spaces/jmiaie/ompa-demo). Agents can try it too: the demo is an MCP server at `https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/`, where each agent gets its own throwaway sandbox.

`ompa` is the CLI and `ompa-mcp` is the MCP server. Both names arrived in release 1.3.0. On 1.2.1 and earlier the same commands are `ao` and `ao-mcp`, which keep working. From 1.3.0, every one of these commands accepts `--version`.

Optional hybrid search (local embeddings, still no API): `pip install "ompa[semantic]"`. `pip install "ompa[all]"` installs that extra plus `tiktoken`. For the same model without PyTorch (203 MB installed instead of 5.6 GB), install `"ompa[semantic-lite]"`; it is used when `sentence-transformers` is not installed (pass `semantic_backend="lite"` or set `OMPA_SEMANTIC_BACKEND=lite` to choose it when both are); see [Semantic search without PyTorch](https://github.com/jmiaie/ompa/blob/main/docs/guides/semantic-lite.md). If the CLI came from `uv tool install`, add the extra with that same installer (`uv tool install --upgrade "ompa[semantic-lite]"`); a `pip install` goes into the current Python environment and does not change the uv-installed `ompa`.

On the full LongMemEval-S set (470 questions) this default install measures **R@5 0.970** out of the box (keyword, no ML dependencies), and **R@5 0.981** with `[semantic]` (hybrid BM25 + local MiniLM). `[semantic-lite]`, the same model without PyTorch, measures R@5 0.9787 in OMPA's own harness. Every mode makes **0 LLM calls**. Method and caveats: [Benchmarks](#benchmarks).

The longer walkthrough (CLI session, Python API, opt-in date-aware ranking): [docs/setup.md](https://github.com/jmiaie/ompa/blob/main/docs/setup.md). Docs site: https://jmiaie.github.io/ompa/.

## Install or upgrade

Install the latest release, or upgrade an existing install:

```bash
uv tool install --upgrade ompa     # put ompa / ompa-mcp on PATH; upgrades a previous uv tool install
pip install -U ompa                # upgrade in the current Python environment
uvx ompa@latest --version          # run the newest CLI with nothing installed
```

`uv tool install --upgrade ompa`, `pip install -U ompa` and `uvx ompa@latest` were checked against PyPI for this tree (they resolve to 1.6.0). `@latest` makes `uvx` check for a newer release. Pin `ompa==1.6.0` when a frozen install matters more than picking up the next release. These three lines are alternatives: extras belong on the same installer as the CLI (`uv tool install --upgrade "ompa[semantic-lite]"`, `pip install -U "ompa[semantic]"`, or `uvx --from "ompa[semantic-lite]@latest" ompa`).

## Install

Every client runs the same server command, `uvx --from ompa@latest ompa-mcp`, with the vault folder in the `OMPA_VAULT_PATH` environment variable. `uvx` is part of [uv](https://docs.astral.sh/uv/); it downloads and runs OMPA on demand, so there is no separate install step. `--from ompa@latest` names the package and asks `uvx` to check PyPI for a newer release; `uvx` would otherwise look for a package called `ompa-mcp`, and plain `--from ompa` can reuse a copy it downloaded earlier. Pin a version (`--from ompa==1.6.0`) when you need a frozen install. The MCP Registry listing stays pinned to the published version. The folder does not have to exist yet: the first write creates the vault structure. Use an absolute path in config files.

| Client | How to add OMPA |
|:---|:---|
| Claude Code | `claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from ompa@latest ompa-mcp` |
| Codex | `codex mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from ompa@latest ompa-mcp` |
| VS Code | Run the `code --add-mcp` command below. |
| Claude Desktop | Settings > Developer > Edit Config opens `claude_desktop_config.json`. Add the JSON block below, then restart the app. |
| Cursor | Add the JSON block below to `~/.cursor/mcp.json` (every project) or `.cursor/mcp.json` (one project). |
| Windsurf | Use the app's "Open MCP config file" action and add the JSON block below. |

The JSON block for Claude Desktop, Cursor and Windsurf:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp"],
      "env": {
        "OMPA_VAULT_PATH": "/path/to/vault"
      }
    }
  }
}
```

The VS Code command:

```bash
code --add-mcp '{"name":"ompa","type":"stdio","command":"uvx","args":["--from","ompa@latest","ompa-mcp"],"env":{"OMPA_VAULT_PATH":"/path/to/vault"}}'
```

<details>
<summary>Config-file forms for Codex and VS Code, releases before 1.3.0, and client notes</summary>

Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.ompa]
command = "uvx"
args = ["--from", "ompa@latest", "ompa-mcp"]

[mcp_servers.ompa.env]
OMPA_VAULT_PATH = "/path/to/vault"
```

VS Code, in `.vscode/mcp.json` (the top-level key is `servers`, not `mcpServers`):

```json
{
  "servers": {
    "ompa": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp"],
      "env": {
        "OMPA_VAULT_PATH": "/path/to/vault"
      }
    }
  }
}
```

**Releases before 1.3.0.** The `ompa-mcp` command arrived in 1.3.0. On 1.2.1 and earlier, start the same server under its older name: replace `ompa-mcp` with `ao-mcp` in the commands and blocks above, for example `claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from ompa ao-mcp`. `ao-mcp` keeps working in 1.3.0 and later. Those releases list every tool and have no `--profile` flag.

These forms were checked against each vendor's documentation on 2026-12-11. If a client has moved its settings since, use its own "add MCP server" screen with the command `uvx`, the arguments `--from ompa@latest ompa-mcp` and the environment variable shown.

</details>

**Tool profile.** The server lists a `core` set of 9 memory tools by default (`ao_session_start`, `ao_search`, `ao_retrieve`, `ao_write`, `ao_kg_query`, `ao_kg_add`, `ao_status`, `ao_forget`, `ao_delete`). Add `--profile full`, or set `OMPA_MCP_PROFILE=full`, for every tool. See [MCP server](#mcp-server-28-tools).

**Read-only (from 1.6.0).** Add `--read-only`, or set `OMPA_MCP_READ_ONLY=1`, to serve search and lookups without any way to change a note or a fact. Writing tools are neither listed nor run, and no `acl.json` is needed. See [read-only mode](https://github.com/jmiaie/ompa/blob/main/docs/guides/mcp.md#read-only-mode).

**Local models.** llama.cpp, LM Studio, Jan, Open WebUI and Ollama: setup, what was run and how small models did with the core tools are in the [local models guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/local-models.md). On 1.3.0, start the server from inside the vault folder; that page explains why. Release 1.3.1 removed the cause; if `uvx` already downloaded 1.3.0, run `uvx --from ompa@latest ompa-mcp` once or pin a release from 1.3.1 on, such as `ompa==1.6.0`.

**Which folders the server opens.** Only `OMPA_VAULT_PATH` (the working directory when that is unset) and directories listed in `OMPA_VAULT_ROOTS`. A `vault_path` outside those is refused. Upgrading from a release that accepted any client path: [changelog](https://github.com/jmiaie/ompa/blob/main/CHANGELOG.md) and [MCP guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/mcp.md).

**Hybrid search over MCP, without PyTorch.** Use `uvx --from "ompa[semantic-lite]@latest" ompa-mcp` (in a config file, `"args": ["--from", "ompa[semantic-lite]@latest", "ompa-mcp"]`). From 1.5.0 the server starts loading the model (an 87 MB download the first time) in the background as soon as it starts, without delaying the client's handshake; until it is ready, `ao_search` and `ao_retrieve` return keyword results at once with `search: "keyword"` and a `search_hint` saying so, and `ao_status` shows `semantic_warmup` (`warming`, `ready` or `unavailable`). `ompa warmup` downloads it ahead of time. The MCP Registry entry installs this extra from 1.5.0. This extra arrived in release 1.3.0, which also needed `OMPA_SEMANTIC_BACKEND=lite` in the environment variables; from 1.4.0 the extra alone is enough (the variable still works). `ao_search` and `ao_retrieve` say which search ran in their `search` field. Details: [Semantic search without PyTorch](https://github.com/jmiaie/ompa/blob/main/docs/guides/semantic-lite.md).

**Without `uvx`.** After `pip install ompa`, the same server is `ompa-mcp`, `ao-mcp` or `python -m ompa.mcp_server`.

### Python package

```bash
# Core (vault + palace + KG + CLI + MCP server)
pip install ompa

# With local semantic + hybrid search (adds sentence-transformers + numpy).
# Keyword (BM25) search over note content works without it.
pip install "ompa[all]"

# The same hybrid search without PyTorch (fastembed on ONNX Runtime).
# Used when sentence-transformers is not installed; choose it explicitly with
# Ompa(semantic_backend="lite") or OMPA_SEMANTIC_BACKEND=lite.
pip install "ompa[semantic-lite]"

# Development
pip install "ompa[dev]"

# From source
git clone https://github.com/jmiaie/ompa && cd ompa
pip install -e ".[all]"
```

Requires Python 3.10+.

OMPA is listed on the official [MCP Registry](https://registry.modelcontextprotocol.io/?q=io.github.jmiaie/ompa) as
`io.github.jmiaie/ompa`, described by [`server.json`](https://github.com/jmiaie/ompa/blob/main/server.json). Registry clients start the server with `uvx --from ompa==<version>`: the console script is `ompa-mcp` from 1.3.0, and `ao-mcp` in 1.2.1 and earlier. `ao-mcp` keeps working.

## Why OMPA?

LLM-memory libraries such as mem0, LangMem and Graphiti call an LLM to extract facts before anything can be searched.
OMPA stores what was said, verbatim, and searches it locally. On the same 30 LongMemEval-S questions, run in one harness (OMPA with hybrid search):

- **Better ranking.** MRR@10 0.967 vs mem0 0.722, LangMem 0.606 and Graphiti 0.428 (0.547 with its cosine floor
  removed). Every one of these gaps is significant (paired bootstrap). Letta's archival-search API is level with
  OMPA (0.957, difference not significant). With 30 questions this comparison has low power.
- **No LLM bill.** 0 LLM calls and $0 per question. In our runs mem0 made 49 calls per question, LangMem 53 and
  Graphiti 218 (gpt-4o-mini, upper bounds from gateway logs).
- **Faster to ingest.** A ~48-session history takes 9.6 s to store and index, against 228 s for mem0, 238 s for
  LangMem and 438 s for Graphiti. A search takes about 25 ms.
- **Citable and auditable.** Search results carry path, line span and content hash; the opt-in audit log is
  hash-chained and tamper-evident.
- **Any agent.** Python API, CLI and a 28-tool MCP server for Claude Code, Codex, Gemini CLI, OpenClaw or your own
  agent.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/headtohead-dark.svg">
  <img alt="MRR@10 with 95% CIs on the same 30 LongMemEval-S questions: OMPA 0.967, Letta archival API 0.957, Locus 0.917, Letta agent 0.800, mem0 0.722, LangMem 0.606, Graphiti 0.547 / 0.428." src="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/headtohead-light.svg" width="100%">
</picture>

<sub>30-question stratified LongMemEval-S subset (low power); OMPA with hybrid search; open-source libraries with default settings, not the vendors' managed services. Per-question rows and harness: [`benchmarks/published/2026-10-24-headtohead/`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-10-24-headtohead) (in the Locus repo; copies of the rows used for these charts are in this repo).</sub>

### The problem OMPA solves

Every AI agent starts empty every session. Important decisions get lost. Context grows expensive. Summaries lose nuance.

OMPA's answers:

| Problem | OMPA's Answer |
|---|---|
| Lost decisions | Vault: every significant event persisted as markdown |
| Expensive context | 5 lifecycle hooks with token budgets (~2K at start, ~100 per message) |
| Summarization loss | Verbatim storage; search runs over the full note text ([measured](https://github.com/jmiaie/ompa/blob/main/benchmarks/README.md)) |
| Framework lock-in | Works with any Python agent, any LLM |
| API cost for search | Local SQLite FTS5 (BM25) out of the box; optional local `sentence-transformers` for hybrid search |

## Benchmarks

Full LongMemEval-S (470 questions), session-level retrieval, 0 LLM calls in every row. R@5 is the share of questions with an answer session in the top 5:

| Mode | R@5 [95% CI] | MRR@10 [95% CI] | Source |
|---|---|---|---|
| Out of the box: keyword (BM25), no ML dependencies | **0.9702** [0.9553, 0.9851] | 0.9191 [0.8980, 0.9389] | OMPA's own script, 2026-12-11 run (same as the 2026-12-01 run) |
| With `ompa[semantic-lite]`: hybrid BM25 + local MiniLM on ONNX Runtime, no PyTorch | 0.9787 [0.9638, 0.9915] | 0.9305 [0.9115, 0.9481] | OMPA's own script, 2026-12-11 run |
| With `ompa[semantic]`: hybrid BM25 + local MiniLM on PyTorch | **0.981** [0.968, 0.992] | **0.933** [0.913, 0.950] | 2026-11-12 cross-system harness; 26 ms per search (p50) |

The two hybrid rows come from different harnesses, so they are not directly comparable. In OMPA's own harness the two extras returned the same top-10 lists on all 104 questions where both were run, and the PyTorch extra measured hybrid R@5 0.979 [0.964, 0.991] for 1.1.0. Against keyword-only, hybrid search with `semantic-lite` is significantly better on nDCG@10 (+0.0175 [+0.0064, +0.0285]); its R@5 and MRR@10 gains are not significant.

Install size, measured 2026-12-11 in a fresh Python 3.12 environment: the default install is 15 packages and 20 MB and is keyword-only, as is a plain `uvx` run. `ompa[semantic-lite]` is 41 packages and 203 MB. `ompa[semantic]` is 68 packages and 5,586 MB with default PyPI resolution, because `sentence-transformers` brings PyTorch. Each extra downloads the model on first use (87 MB and 88 MB). Report: [`benchmarks/published/2026-12-11-semantic-lite/`](https://github.com/jmiaie/ompa/tree/main/benchmarks/published/2026-12-11-semantic-lite/).

The full tables (comparison with Locus, by question type, cost and speed against LLM-memory libraries, why vendors' published numbers are not comparable, latency, audit-log tamper detection and the head-to-head details) are in [docs/benchmarks.md](https://github.com/jmiaie/ompa/blob/main/docs/benchmarks.md). Method and caveats: [`benchmarks/README.md`](https://github.com/jmiaie/ompa/blob/main/benchmarks/README.md).

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/architecture-dark.svg">
  <img alt="OMPA architecture: agent → interfaces (MCP, CLI, Python, hooks) → vault, palace and temporal KG → local hybrid search → cited results; opt-in audit memory." src="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/architecture-light.svg" width="100%">
</picture>

OMPA (Obsidian-MemPalace-Agnostic) has three layers. The **vault** is markdown a person can read and open in Obsidian (`brain/`, `work/`, `org/`, `perf/`). The **palace** is metadata for the agent: wings, rooms and drawers that point at vault files, with tunnels across wings. The **knowledge graph** is SQLite triples with validity windows, so you can ask what was true at a point in time. Search is local: SQLite FTS5 (BM25) out of the box, plus local embeddings for hybrid ranking with `ompa[semantic]` or, without PyTorch, `ompa[semantic-lite]`.

Layer diagram and package layout: [docs/architecture.md](https://github.com/jmiaie/ompa/blob/main/docs/architecture.md).

## Features

- **5 lifecycle hooks** with token budgets: session start, user message, post tool, pre compact and stop. [Guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/hooks.md).
- **15 message types**, classified and routed to the right vault folder (`DECISION`, `INCIDENT`, `WIN` and others). [Guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/message-types.md).
- **Citations.** Search and knowledge-graph results carry path, line and byte span, content hash, author, and recorded and valid time.
- **Audit memory (opt-in).** A hash-chained, tamper-evident log of every memory change, point-in-time views, retention rules, legal hold, right-to-erasure with proof of deletion, and per-vault access control. [docs/AUDIT.md](https://github.com/jmiaie/ompa/blob/main/docs/AUDIT.md).
- **Dual-vault mode.** Keep shared team notes apart from personal ones. [Guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/dual-vault.md).
- **Framework adapters** for LangChain, LlamaIndex and the OpenAI Agents SDK. [Guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/integrations.md).
- **Opt-in ranking switches, each measured:** date-aware ranking, time-aware query expansion and contextual indexing. [docs/setup.md](https://github.com/jmiaie/ompa/blob/main/docs/setup.md).

Every feature in detail, the CLI reference, the framework table and a comparison with MemPalace and obsidian-mind: [docs/features.md](https://github.com/jmiaie/ompa/blob/main/docs/features.md).

## MCP server (28 tools)

The server registers 28 tools. By default it lists the 9 tools of the `core` profile; start it with `--profile full` (or set `OMPA_MCP_PROFILE=full`) for all of them. Every tool carries MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`), so clients can auto-approve read-only tools. Deleting a note, or every note with a tag (`ao_delete`, in `core` since 1.5.0; by tag it previews first), moves it to a trash it can be restored from (`ao_restore`, `ao_trash`, full profile); see [Delete, restore and the trash](https://github.com/jmiaie/ompa/blob/main/docs/guides/delete-and-trash.md). The table of every tool is in [docs/features.md](https://github.com/jmiaie/ompa/blob/main/docs/features.md#mcp-server-28-tools); profiles, the vault path rules and client setup are in the [MCP guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/mcp.md#tool-profiles).

## CLI

```
ompa init              Initialize a new vault
ompa status            Health check and stats
ompa session-start     Inject memory context (use at session start)
ompa write-note <txt>  Write a note to the vault
ompa search <query>    Hybrid search (keyword-only without a semantic extra)
ompa kg-query <entity> Query the knowledge graph
ompa kg-view           See the knowledge graph as a picture, in your browser
ompa wrap-up           Session summary and save
ompa delete <path>     Move a note to the trash (ompa restore <id> undoes it)
ompa trash             List deleted notes (ompa trash empty deletes them for good)
```

`ao` is the same CLI under its older name. The full command list is in [docs/features.md](https://github.com/jmiaie/ompa/blob/main/docs/features.md#cli-reference) and the [CLI reference](https://github.com/jmiaie/ompa/blob/main/docs/api/cli.md).

## OMPA and Locus

OMPA is the **memory + temporal KG** layer. Pair it with Locus when the agent also has to search documents it did not write.

| Layer | Project | Role |
|---|---|---|
| Memory schema | **OMPA** ([PyPI](https://pypi.org/project/ompa/)) | Vault · palace · temporal KG · MCP · lifecycle hooks |
| Explainable retrieval | **[Locus](https://github.com/jmiaie/locus)** ([`locus-rag`](https://pypi.org/project/locus-rag/)) | Vectorless RAG: BM25 + KG + link walking, zero GPU |

**When to use Locus or OMPA:** [docs/ompa-vs-locus.md](https://github.com/jmiaie/ompa/blob/main/docs/ompa-vs-locus.md). **OMPA or a plain Obsidian vault:** [OMPA vs raw Obsidian](https://github.com/jmiaie/ompa/blob/main/docs/why-ompa.md)

## Use cases

- **Coding agents that remember.** Decisions, incidents and preferences from Claude Code or Codex sessions land in a
  markdown vault you can open in Obsidian, and come back at the next `session-start`.
- **Multi-agent teams.** Shared and personal vaults with isolation (dual-vault mode) and per-agent provenance.
- **Point-in-time answers.** The temporal KG answers "who owned Orion in June?" and `as_of(t)` shows what the agent
  knew at a given moment.
- **Regulated work.** The opt-in audit log, retention, legal hold, right-to-erasure and ACLs support evidence
  requirements ([docs/AUDIT.md](https://github.com/jmiaie/ompa/blob/main/docs/AUDIT.md); supports, does not certify).
- **Explainable retrieval on top.** Pair with [Locus](https://github.com/jmiaie/locus) for BM25 + KG retrieval with
  per-result explanations.

## Roadmap

From [`docs/ROADMAP.md`](https://github.com/jmiaie/ompa/blob/main/docs/ROADMAP.md); dates are not commitments.

- **Done:** MCP Registry listing (listed as `io.github.jmiaie/ompa`).
- **Now:** documenting or implementing `OMPA_ENABLE_SEMANTIC` / `OMPA_AGENT_NAME`.
- **Next:** Locus reads OMPA's KG through the v1 schema contract; a one-page bundle install guide; Smithery and
  PulseMCP listings; a LongMemEval-S re-run with every release.
- **Later:** kg-schema v2 with vault-relative paths and a migration; latency targets for MCP calls.
- **Measured headroom:** questions that need several sessions at once (R_all@5 0.785 on multi-session, 0.787 on
  temporal, hybrid search) are the largest remaining gap on LongMemEval-S.
- **Not planned:** a hosted memory service, or GPU / vector-database backends in core.

## Credits & Attribution

OMPA is a synthesis of ideas from the AI agent memory community:

- **[MemPalace](https://github.com/MemPalace/mempalace)** by Milla Jovovich and Ben Sigman: palace metaphor (wings/rooms/drawers), temporal KG design, and verbatim storage approach
- **[obsidian-mind](https://github.com/breferrari/obsidian-mind)** by Brenno Ferrari: vault structure (brain/work/org/perf), wikilink conventions, frontmatter validation, session lifecycle patterns
- **Claude Code / Anthropic**: hook patterns and agent-tool interaction models
- **OpenClaw**: framework-agnostic agent runtime that inspired the "universal" design goal

## License

MIT. [Micap AI](https://micap.ai)

# OMPA vs raw Obsidian

OMPA is an installable agent-memory layer on top of an Obsidian-style markdown vault. This page says what it adds for an AI agent, and when a plain vault is enough.

---

## What a notes folder gives people, and what agents need

Teams already write decisions into Obsidian or a shared markdown vault. That works for people. Agents need a few more things:

| Problem | What raw Obsidian gives you | What OMPA adds |
|---|---|---|
| Decisions lost between sessions | Notes in folders | Lifecycle hooks that inject about 2K tokens of relevant memory at session start |
| Expensive context windows | Manual copy and paste | Token-budgeted hooks (about 100 tokens per message) |
| Search with a per-query API cost | Embeddings and a vector database, if you add them | Local keyword search (BM25) out of the box, and optional local embeddings |
| No provenance for an agent's answer | Wikilinks people follow | Results that carry path, line span and content hash, plus a temporal knowledge graph |
| Tied to one app | Plugins for one editor | A Python API, a CLI and an MCP server for any agent host |

`pip install ompa` gives you the vault, the palace and the temporal knowledge graph in one package.

---

## What you get in one install

```
Vault (human markdown)  ->  Palace (agent metadata)  ->  Temporal KG (SQLite facts)
```

- **Vault**: brain / work / org / perf layout. Every significant event is markdown a person can read and audit.
- **Palace**: wings, rooms and drawers, with tunnels across wings. A structure over the vault that an agent can navigate.
- **Knowledge graph**: subject, predicate, object triples with validity windows, so you can ask what was true at a point in time.
- **25 MCP tools (8 listed by default) and a CLI (`ompa`)**: works with Claude Desktop, Cursor, Windsurf or any MCP host.
- **Dual-vault isolation**: a shared team vault and personal notes, kept apart.

Benchmark: on the full LongMemEval-S (n=470), OMPA's own measured R@5 is **0.979** with hybrid search and **0.970** with keyword-only search. These are retrieval metrics, not answer accuracy. Storage is verbatim, and local search has no per-query API cost. See [benchmarks/README.md](https://github.com/jmiaie/ompa/blob/main/benchmarks/README.md).

```bash
pip install ompa
ompa init && ompa session-start
```

---

## Why not "just Obsidian"?

Raw Obsidian is an excellent second brain for a person. It is not an agent memory runtime:

1. **No session contract.** Agents do not get a budgeted `session_start` / `wrap-up` lifecycle.
2. **No typed routing.** OMPA classifies 15 message types (DECISION, INCIDENT, WIN and others) and routes each to the right folder.
3. **No temporal facts.** Obsidian links say what is connected. OMPA's knowledge graph also tracks when a fact was valid.
4. **No MCP surface.** With OMPA an agent host connects to the vault with one server command.
5. **No dual-vault setup.** Keeping team and personal notes apart is a configuration option, not a folder convention you have to police.

Keep Obsidian, or any markdown editor, for people. Put OMPA underneath so agents write to and recall from the same notes.

## When plain Obsidian is enough

If only people read and write the vault, you do not need OMPA. It earns its place when an agent has to remember across sessions and say where an answer came from.

---

## Related projects

OMPA is the memory layer. It can be used alone.

| Project | Where | Role |
|---|---|---|
| **OMPA** | [jmiaie/ompa](https://github.com/jmiaie/ompa) · [PyPI](https://pypi.org/project/ompa/) | Vault, palace and temporal knowledge graph; agent lifecycle hooks and MCP server |
| **Locus** | [jmiaie/locus](https://github.com/jmiaie/locus) · [PyPI `locus-rag`](https://pypi.org/project/locus-rag/) | Search over documents you already have (BM25, knowledge graph and link walking), with a reason for each result |
| **CognitionOS** | Private; not a public install | A separate commercial product for compliance needs (audit, access control, retention), built on Locus and OMPA |

OMPA and Locus are MIT licensed and free to use. CognitionOS is a separate commercial product, and nothing in OMPA or Locus requires it.

---

## Next step

- Docs site: [jmiaie.github.io/ompa](https://jmiaie.github.io/ompa/)
- Quickstart: [quickstart.md](quickstart.md)
- Issues and support: [github.com/jmiaie/ompa](https://github.com/jmiaie/ompa)

MIT. [Micap AI](https://micap.ai)

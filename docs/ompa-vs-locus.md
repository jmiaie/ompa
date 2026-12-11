# Locus vs OMPA: when to use which

Both libraries are by Micap AI. They share a local-first stance (SQLite, no required LLM calls to store or search) and they share published LongMemEval-S numbers, but they are not the same product. Do not merge them. Install only the one that matches the job, or both if you have both jobs.

## One-line choice

- **Use Locus** when you have documents (notes, specs, code, RFIs) and you need retrieval you can explain.
- **Use OMPA** when an AI agent needs a citable memory that survives sessions: a markdown vault, a palace, and an optional audit trail.
- **Use both** when an agent must remember decisions and search a document corpus. [Cortex](https://github.com/jmiaie/cortex-core) sits in front and routes. CognitionOS is a private, compliance-oriented layer on top and is not a public install.

## Side by side

| | Locus | OMPA |
| --- | --- | --- |
| Job | Explainable retrieval over your files | Persistent agent memory (write path + search) |
| Package | `pip install locus-rag` | `pip install ompa` |
| Requires | Python 3.11+, zero runtime dependencies | Python 3.10+, Typer, Rich, and python-frontmatter; optional `ompa[semantic]` |
| You point it at | A folder of files | A vault (`ompa init`) |
| Typical commands | `locus index ./docs` then `locus retrieve "…"` | `ompa init`, `ompa write-note`, `ompa search`, `ompa session-start` |
| What you get back | Chunks printed with `via=bm25` (also `kg`, `link:hopN`, and other provenance tags) and an `explain` narrative | Python results with path, line span, and `content_sha256` on `SearchResult.citation`. The CLI prints score, match type, path, and an excerpt |
| Memory shape | Chunk index + temporal knowledge graph | Vault + palace (wings, rooms, and drawers) + temporal knowledge graph |
| MCP | `locus mcp --store /path/to/.locus` | `uvx --from ompa ompa-mcp`, or `ompa-mcp` after `pip install ompa` |
| Docs | https://github.com/jmiaie/locus | https://jmiaie.github.io/ompa/ |
| LongMemEval-S (470 questions) | R@5 0.977, MRR@10 0.911; opt-in dense re-rank plus date-aware ranking lifts MRR to 0.937 | R@5 0.981, MRR@10 0.933 |

Figures are from the published harness in the two repos, with caveats in each benchmark README. They are not a claim about hosted vendor services. OMPA's own `benchmarks/longmemeval_s.py` run for 1.1.0 measures hybrid R@5 0.979, which agrees with 0.981 inside the confidence intervals ([benchmarks](https://github.com/jmiaie/ompa/blob/main/benchmarks/README.md)).

## Pick Locus if

- You want “search this directory and tell me why this chunk came back.”
- You care about a zero-dependency, deterministic, local index.
- You are building retrieval over existing documentation, not a session log.
- You want a 30-second CLI try path: install, index, retrieve.

## Pick OMPA if

- The agent should still know last week's decision after the context window is gone.
- You want verbatim markdown the human can open in a vault, not a summary of what was said.
- You need citations, an optional hash-chained audit log, or right-to-erasure.
- You are wiring Claude Code, Cursor, or another MCP client as a memory layer, not as a doc search tool.

## Use both if

- The agent writes memory into OMPA and, in the same product, searches a document set with Locus.
- You want a routing gate in front of more than one “brain” (see Cortex).

Locus has an optional `ompa` extra (`pip install "locus-rag[ompa]"`) and an `OMPABridge` (`locus ingest-ompa`). OMPA can sit beside Locus without replacing it.

## What not to do

- Do not install both just to compare benchmarks. They are measured on the same question set, but they index different kinds of state.
- Do not treat [agnostic-obsidian](https://github.com/jmiaie/agnostic-obsidian) as a third library. That repository is an earlier name for this project. Install [`ompa`](https://github.com/jmiaie/ompa).
- Do not call OMPA “vectorless RAG” or Locus “agent memory.” Locus is the vectorless retrieval library. OMPA's default search is BM25, and hybrid search adds local embeddings. The overlap is the temporal graph and local search, not the product.

## Install either in thirty seconds

```bash
# Retrieval over files (Python 3.11+)
pip install locus-rag
# Three notes: with a single note BM25 IDF collapses and the score is close to zero
mkdir -p notes
printf '# Auth\n\nJWT tokens are validated on every request by the gateway.\n' > notes/auth.md
printf '# Billing\n\nInvoices are sent on the first of the month.\n' > notes/billing.md
printf '# Deploy\n\nProduction deploys require a green CI run.\n' > notes/deploy.md
locus index ./notes
locus retrieve "how are JWT tokens validated?"

# Memory for an agent (Python 3.10+)
pip install ompa
mkdir my-vault && cd my-vault && ompa init
ompa write-note "We decided to use Postgres for sessions." --file-path work/decisions/postgres.md
ompa search "Postgres sessions"
```

The OMPA block prints a score, `keyword`, the note path, and an excerpt. For the path, line number, and content hash, use the Python `Ompa.write` / `Ompa.search` example in the [README quick start](https://github.com/jmiaie/ompa/blob/main/README.md#quick-start). The CLI command is `ompa write-note`. On 1.2.1 and earlier the same CLI is `ao`, which keeps working.

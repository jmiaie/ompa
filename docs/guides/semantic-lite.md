# Semantic search without PyTorch (`semantic-lite`)

OMPA's search is keyword-only (SQLite FTS5 BM25) unless an embedding model is
installed. Two optional extras add local embeddings for hybrid search
(BM25 + embeddings, fused by reciprocal rank fusion). Both run the same model,
`all-MiniLM-L6-v2`, on CPU, with no API calls:

| Extra | Runtime | Install (fresh venv, Python 3.12) | Model download |
|---|---|---|---|
| none (default) | keyword-only | 15 packages, 20 MB | none |
| `ompa[semantic-lite]` | fastembed on ONNX Runtime, no PyTorch | 41 packages, 203 MB | 87 MB |
| `ompa[semantic]` | sentence-transformers + PyTorch | 68 packages, 5,586 MB (default PyPI resolution pulls CUDA wheels) | 88 MB |

Measured 2026-12-11 with `uv pip install --no-cache` on Linux x86_64.

## Use it

```bash
pip install "ompa[semantic-lite]"
```

Installing the extra is enough: the default backend, `"auto"`, uses it when
sentence-transformers is not installed. To ask for it by name (for example
when both extras are installed):

```python
from ompa import Ompa

ao = Ompa(vault_path="./workspace", semantic_backend="lite")
```

For the CLI and the MCP server, the environment variable does the same:

```bash
OMPA_SEMANTIC_BACKEND=lite ompa-mcp
```

`semantic_backend` accepts `"auto"` (the default: sentence-transformers if it
is installed, else this backend if fastembed is installed, else keyword-only)
and `"lite"`. An explicit argument wins over the environment variable.
Selecting `lite` without the extra raises an `ImportError` that names the
extra to install. Which packages are installed is checked without importing
them, and fastembed itself is imported only at the first search that needs
it, so a keyword-only install starts as fast as before. Release 1.3.0 used
the lite backend only when it was selected; from the next release `"auto"`
picks it too (see the changelog).

`ao_search` and `ao_retrieve` report which search ran in a `search` field
(`hybrid` or `keyword`). When it was keyword only, `search_hint` says why:
no embedding package installed (with the install command), or a model that
could not be loaded.

A note whose best chunk is less similar to the query than 0.15 (cosine) is
not a semantic result, so a question about something the vault never
mentions returns nothing. The value was measured for this model; set
`Ompa(semantic_min_similarity=...)` or `OMPA_SEMANTIC_MIN_SIMILARITY` to
change it (-1 turns it off).

## Switching between backends

The semantic index records the model that built it (`index_meta.json`,
`"model"`). The lite backend tags its index `fastembed:sentence-transformers/all-MiniLM-L6-v2`;
the default backend tags it `all-MiniLM-L6-v2`. When the tag does not match
the backend in use, OMPA does not load the stored vectors. It logs a warning
and rebuilds the index with the current backend, so vectors from different
models are never mixed. Switching back and forth costs one rebuild each way.

## Offline use

The model downloads from the Hugging Face Hub on first use into
`$FASTEMBED_CACHE_PATH` (default `~/.cache/fastembed`). After that,
`HF_HUB_OFFLINE=1` runs without network access.

## Measured on LongMemEval-S

470 non-abstention questions, session-level retrieval, harness
`benchmarks/longmemeval_s.py`, bootstrap 95% CIs (B=10,000, seed 20261020),
4 vCPU Linux container, 2026-12-11. Full report, rows and commands:
[`benchmarks/published/2026-12-11-semantic-lite/`](https://github.com/jmiaie/ompa/tree/main/benchmarks/published/2026-12-11-semantic-lite).

| Search | R@5 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|
| keyword-only (default install) | 0.9702 [0.9553, 0.9851] | 0.9191 [0.8980, 0.9389] | 0.8511 | 0.9100 |
| hybrid, `semantic-lite` | 0.9787 [0.9638, 0.9915] | 0.9305 [0.9115, 0.9481] | 0.8745 | 0.9275 |

Against keyword-only, the paired difference is significant for nDCG@10
(+0.0175 [+0.0064, +0.0285]) and not for R@5, MRR@10 or R_all@5. The lite
backend returned the same top-10 lists as the PyTorch `semantic` extra on
all 104 questions where both were run.

On a 53-note vault (same container, model files cached), cold start to the
first search result took 8.0 s with `semantic-lite` and 12.7 s with
`semantic`; hybrid search took 5.95 ms p50 with `semantic-lite` and 14.43 ms
with `semantic`. Keyword-only took 0.28 s and 4.56 ms.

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
the lite backend only when it was selected; from 1.4.0 `"auto"` picks
it too (see the changelog).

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
`HF_HUB_OFFLINE=1` runs without network access. `ompa warmup` downloads
and loads the model ahead of time (for a CI job, a container image, or before
going offline); it exits 1 if the model cannot be loaded and 2 if the extra is
not installed.

## Background warmup in the MCP server (1.5.0)

When the server's semantic search would use this backend, `ompa-mcp` starts
loading the model on a daemon thread right after it reads its arguments,
before it answers anything. The handshake never waits for it. Until the model
is loaded, `ao_search` and `ao_retrieve` return keyword results at once with
`"search": "keyword"` and a `search_hint` that says the model is still
loading; once it is loaded they run hybrid search. If the model cannot be
downloaded or loaded (offline on first use, for example) they stay
keyword-only and the hint says why. `ao_status` reports
`semantic_warmup`: `state` is `warming`, `ready`, `unavailable` (with `error`)
or `off`, with `seconds`.

Why: in 1.4.x the first search that needed the model downloaded and loaded
it while the agent waited (3.2 s measured on a fast link on 2026-12-13; the
LongMemEval run below saw 8.0 s), and a slow or blocked download looked like
a hung tool call. The warmup moves that wait off the agent's path, and the
keyword fallback means there is always an answer.

Download output cannot corrupt the protocol: the server keeps a private copy
of stdout for JSON-RPC and points stdout itself (Python's `sys.stdout` and
file descriptor 1) at stderr, so progress bars or library messages land in
the server log. `HF_HUB_DISABLE_PROGRESS_BARS`, `TQDM_DISABLE` and
`HF_HUB_DISABLE_TELEMETRY` are also set for the download unless already set.

Set `OMPA_SEMANTIC_WARMUP=0` to turn the warmup off (the first search then
loads the model as before). The `semantic` (sentence-transformers) backend is
not warmed up; it loads on first search as before.

Measured on 2026-12-13 (Linux container, Python 3.13, wheel installed as
`ompa[semantic-lite]`, real stdio): spawn to `initialize` reply 0.16 s cold
and 0.22 s warm; first search 0.003 s (keyword, during warmup); warmup
3.35 s with an empty cache (download included) and 0.51 s with the model
cached; offline with an empty cache the warmup ends `unavailable` in 0.33 s.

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

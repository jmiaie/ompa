# Semantic search without PyTorch: fastembed vs model2vec (LongMemEval-S, n=470)

Measured 2026-12-11 on a 4 vCPU Linux x86_64 container (Intel Xeon @ 2.30 GHz, 15 GB RAM,
Python 3.12), CPU only, no LLM calls. Harness: `benchmarks/longmemeval_s.py` (one fresh vault per
question, top-10 notes per mode), 470 non-abstention questions, bootstrap 95% CIs (B=10,000,
seed 20261020). Dataset: `longmemeval_s_cleaned.json` from
https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned.

**Recommendation: ship fastembed with `all-MiniLM-L6-v2` as `ompa[semantic-lite]`. Ship no
model2vec backend.** fastembed runs the same model as `ompa[semantic]` on ONNX Runtime, returned
the same top-10 lists as the PyTorch path on every question compared, and installs 203 MB
instead of 5,586 MB. Both model2vec models scored below keyword-only on MRR@10 in hybrid mode.

## Candidates

| Candidate | Version / model | License | Imports torch |
|---|---|---|---|
| fastembed | fastembed 0.9.1, `sentence-transformers/all-MiniLM-L6-v2` (ONNX export `Qdrant/all-MiniLM-L6-v2-onnx`) | Apache-2.0 (library and model) | no |
| model2vec | model2vec 0.12.1, `minishlab/potion-base-8M` | MIT (library and model) | no |
| model2vec | model2vec 0.12.1, `minishlab/potion-retrieval-32M` | MIT (library and model) | no |
| reference | sentence-transformers 6.3.0 + torch 2.15.0 (default PyPI resolution, CUDA build run on CPU), `all-MiniLM-L6-v2` | Apache-2.0 | yes |

fastembed's own default model is `BAAI/bge-small-en-v1.5`. It was not benchmarked: on the first 3
questions it took 34 to 37 s per question to index on 4 vCPU (about 4 times MiniLM), and MiniLM is
the model the existing `semantic` extra uses, so the comparison isolates the runtime.

## Retrieval (hybrid = BM25 + embeddings, reciprocal rank fusion, k=60; same fusion for every backend)

| Backend (n=470) | R@5 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|
| keyword-only (default install, no model) | 0.9702 [0.9553, 0.9851] | 0.9191 [0.8980, 0.9389] | 0.8511 [0.8191, 0.8830] | 0.9100 [0.8915, 0.9270] |
| hybrid, fastembed MiniLM (**shipped**) | 0.9787 [0.9638, 0.9915] | 0.9305 [0.9115, 0.9481] | 0.8745 [0.8447, 0.9043] | 0.9275 [0.9116, 0.9424] |
| hybrid, model2vec potion-base-8M | 0.9617 [0.9426, 0.9787] | 0.8911 [0.8680, 0.9131] | 0.8553 [0.8234, 0.8872] | 0.8923 [0.8733, 0.9101] |
| hybrid, model2vec potion-retrieval-32M | 0.9702 [0.9532, 0.9851] | 0.9041 [0.8827, 0.9247] | 0.8617 [0.8298, 0.8915] | 0.9075 [0.8896, 0.9241] |
| semantic only, fastembed MiniLM | 0.9745 [0.9596, 0.9872] | 0.9016 [0.8796, 0.9227] | 0.8426 [0.8085, 0.8766] | 0.8954 [0.8764, 0.9132] |
| semantic only, potion-base-8M | 0.9362 [0.9128, 0.9574] | 0.8256 [0.7978, 0.8533] | 0.7830 [0.7447, 0.8191] | 0.8275 [0.8040, 0.8506] |
| semantic only, potion-retrieval-32M | 0.9319 [0.9085, 0.9532] | 0.8430 [0.8155, 0.8694] | 0.8170 [0.7830, 0.8511] | 0.8524 [0.8293, 0.8742] |

The keyword row is identical in every run and matches the published 2026-12-01 keyword numbers.

**PyTorch MiniLM reference (subset, not comparable to the n=470 rows).** The sentence-transformers
run was stopped after the first 104 questions (file order) to free the CPU. On those 104
questions its hybrid, semantic and keyword top-10 lists are identical to fastembed's on 104/104,
so every metric is the same: hybrid R@5 0.9904, MRR@10 0.9575 for both. The published
all-470 MiniLM number from a different harness (`../2026-11-12-lme500/`, no note tags) is
R@5 0.981, MRR@10 0.933.

Paired hybrid minus keyword (`paired.json`):

| Backend | ΔR@5 | ΔMRR@10 | ΔR_all@5 | ΔnDCG@10 |
|---|---|---|---|---|
| fastembed MiniLM | +0.0085 [-0.0043, +0.0213] | +0.0114 [-0.0036, +0.0265] | +0.0234 [0.0000, +0.0468] | **+0.0175 [+0.0064, +0.0285]** |
| potion-base-8M | -0.0085 [-0.0255, +0.0064] | **-0.0280 [-0.0473, -0.0092]** | +0.0043 [-0.0191, +0.0277] | **-0.0177 [-0.0324, -0.0039]** |
| potion-retrieval-32M | 0.0000 [-0.0149, +0.0149] | -0.0150 [-0.0341, +0.0044] | +0.0106 [-0.0128, +0.0340] | -0.0025 [-0.0167, +0.0114] |

Bold = the 95% CI excludes 0. On this benchmark hybrid search with MiniLM adds a significant
nDCG@10 gain over keyword-only and small, non-significant gains elsewhere; potion-base-8M makes
MRR@10 and nDCG@10 significantly worse.

## Install size and model download

Fresh venv, Python 3.12, `uv pip install --no-cache`, size of `site-packages`:

| Install | Packages | site-packages | Model download on first use |
|---|---|---|---|
| `ompa` (no extra) | 15 | 20 MB | none |
| `ompa[semantic-lite]` (fastembed 0.9.1, onnxruntime, numpy) | 41 | 203 MB | 87 MB |
| `ompa` + `model2vec` + `numpy` (not shipped) | 35 | 118 MB | 30 MB (potion-base-8M), 125 MB (potion-retrieval-32M) |
| `ompa[semantic]` (default PyPI resolution, CUDA torch) | 68 | 5,586 MB | 88 MB |

A CPU-only torch install could not be measured here: the PyTorch wheel index was not reachable
from the test machine.

## Latency on a small vault

`latency.py`, one vault built from the first question's haystack (53 notes, 185 chunks), queried
with the first 50 non-abstention questions; one process per backend; model files already cached;
default threads (4). Cold start = process start to the first search result (imports, model load,
indexing, first query). Raw output: `latency.jsonl`.

| Backend | Cold start | Index build (53 notes) | Hybrid search p50 / p95 | Semantic-only p50 / p95 | Imports torch |
|---|---|---|---|---|---|
| keyword-only (no extra) | 0.28 s | 0.03 s | 4.56 / 6.32 ms (BM25) | n/a | no |
| `semantic-lite` (fastembed MiniLM) | 8.04 s | 7.52 s | 5.95 / 7.79 ms | 5.21 / 6.34 ms | no |
| `semantic` (sentence-transformers MiniLM) | 12.71 s | 12.38 s | 14.43 / 17.73 ms | 13.61 / 18.80 ms | yes |
| model2vec potion-base-8M (not shipped) | 1.18 s | 0.18 s | 2.95 / 3.54 ms | 2.42 / 2.98 ms | no |

One run each on a shared container; treat differences under a few milliseconds as noise.

## Commands

```bash
pip install "ompa[semantic-lite]" ijson
python benchmarks/longmemeval_s.py run --data longmemeval_s_cleaned.json \
    --out rows__fastembed_minilm.jsonl --semantic-backend lite
python benchmarks/longmemeval_s.py analyze rows__fastembed_minilm.jsonl

# candidates that were not shipped (needs model2vec), and the PyTorch reference (needs ompa[semantic])
python benchmarks/published/2026-12-11-semantic-lite/run_candidates.py model2vec:minishlab/potion-base-8M \
    run --data longmemeval_s_cleaned.json --out rows__model2vec_potion_base_8m.jsonl
python benchmarks/published/2026-12-11-semantic-lite/run_candidates.py default \
    run --data longmemeval_s_cleaned.json --out rows__sentence_transformers_minilm.jsonl
python benchmarks/published/2026-12-11-semantic-lite/paired.py rows__*.jsonl > paired.json
python benchmarks/published/2026-12-11-semantic-lite/latency.py lite longmemeval_s_cleaned.json 50
```

The fastembed rows were produced by `run_candidates.py fastembed:sentence-transformers/all-MiniLM-L6-v2`,
whose backend makes the same fastembed calls as `ompa.semantic_lite` (`passage_embed` for notes,
`query_embed` for queries). The shipped `--semantic-backend lite` path was checked separately with
the real model in `tests/test_semantic_lite.py` (`OMPA_TEST_MODELS=1`).

## Files

- `rows__*.jsonl`: top-10 note ids per mode per question (harness format).
- `analyze__*.json`: harness `analyze` output, with per-type breakdowns.
- `paired.json`, `paired.py`: hybrid minus keyword, paired bootstrap.
- `latency.jsonl`, `latency.py`: small-vault cold start and query latency.
- `run_candidates.py`: runs the harness with a candidate backend injected.

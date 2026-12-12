# LongMemEval-S on the 1.4.0 search code (after #59), n=470

Measured 2026-12-12 on `main` at d88443d, the code released as 1.4.0 (the release commit
961670a changed no OMPA code, only version numbers, docs and release metadata), with the same
harness and settings as
`../2026-12-11-semantic-lite/`: `benchmarks/longmemeval_s.py run --semantic-backend lite`, one
fresh vault per question, top-10 notes per mode, 470 non-abstention questions, bootstrap 95% CIs
(B=10,000, seed 20261020), CPU only, no LLM calls. Dataset: `longmemeval_s_cleaned.json` from
https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned (sha256
d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442).

**Why:** #59 changed search in four ways that could move retrieval: a stopword filter on keyword
queries, a 0.15 similarity floor on semantic hits, de-duplication of hits from the same note, and
excerpts without frontmatter. This run checks that none of them cost recall on a public benchmark.

**Result: no measurable regression in hybrid search, the mode OMPA uses when semantic-lite is installed.**
Every hybrid metric is within 0.005 of the 2026-12-11 run and no paired difference is
significant. Keyword-only gained 2 questions at R@5. Semantic-only lost a little nDCG@10 because
the new floor drops some low-scoring relevant notes. In hybrid search the changes cancel out:
5 relevant notes left the top 10, all from ranks 7 to 10, and 5 others entered it.

## Retrieval

| Mode (n=470) | R@5 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|
| hybrid, fastembed MiniLM, 2026-12-11 | 0.9787 | 0.9305 | 0.8745 | 0.9275 |
| hybrid, fastembed MiniLM, **after #59** | 0.9830 [0.9702, 0.9936] | 0.9300 [0.9112, 0.9481] | 0.8745 [0.8447, 0.9043] | 0.9274 [0.9117, 0.9423] |
| keyword-only, 2026-12-11 | 0.9702 | 0.9191 | 0.8511 | 0.9100 |
| keyword-only, **after #59** | 0.9745 [0.9596, 0.9872] | 0.9194 [0.8986, 0.9393] | 0.8532 [0.8213, 0.8851] | 0.9103 [0.8918, 0.9275] |
| semantic-only, 2026-12-11 | 0.9745 | 0.9016 | 0.8426 | 0.8954 |
| semantic-only, **after #59** | 0.9723 [0.9574, 0.9852] | 0.9009 [0.8785, 0.9224] | 0.8362 [0.8021, 0.8681] | 0.8919 [0.8723, 0.9106] |

Full metrics, by question type, are in `analyze__fastembed_minilm.json`.

## Paired difference, after #59 minus 2026-12-11 (`compare.json`, matched by question id)

| Mode | ΔR@5 | ΔMRR@10 | ΔR_all@5 | ΔnDCG@10 | Same top-10 list |
|---|---|---|---|---|---|
| hybrid | +0.0043 [0, +0.0106] | -0.0005 [-0.0044, +0.0031] | 0.0000 [-0.0106, +0.0106] | -0.0002 [-0.0031, +0.0025] | 73 of 470 |
| keyword | +0.0043 [0, +0.0106] | +0.0003 [0, +0.0009] | +0.0021 [0, +0.0064] | +0.0003 [0, +0.0008] | 411 of 470 |
| semantic | -0.0021 [-0.0064, 0] | -0.0007 [-0.0021, 0] | -0.0064 [-0.0149, 0] | **-0.0035 [-0.0063, -0.0011]** | 194 of 470 |

Bold = the 95% CI excludes 0.

- **Hybrid:** the lists changed on 397 questions, mostly below the first relevant note. 23
  questions got a better nDCG@10 and 16 a worse one; the net is zero. 5 relevant notes left the
  top 10, all from ranks 7 to 10, and 5 others entered it.
- **Keyword:** the stopword filter changed 59 lists and helped 3 questions, hurting none.
- **Semantic-only:** results now stop at the 0.15 similarity floor, so lists average 7.9 notes
  instead of 10 (232 of 470 still return 10). On 12 questions a relevant note moved or dropped,
  mostly a second or third answer note in multi-session questions; on 1 question
  (a96c20ee, which has two answer notes) the only one in its semantic top 10, at rank 3, fell under
  the floor. That is the price of #59
  returning nothing for unrelated queries instead of 10 weak matches. Of the 7 relevant notes
  that left semantic-only top-10 lists, hybrid search still ranks 3 in its top 10, 3 were not in
  its top 10 before either, and 1 (question gpt4_372c3eed, hybrid rank 7) left it.

Hybrid minus keyword, both after #59: nDCG@10 **+0.0171 [+0.0059, +0.0282]**, other metrics not
significant, the same picture as on 2026-12-11 (+0.0175).

## Latency is not comparable

This run used two shards in parallel (`--shard 0/1 --nshards 2`, `OMP_NUM_THREADS=2`) on a
different 4 vCPU container (Intel Xeon @ 2.10 GHz, 15 GB RAM, Python 3.13) to finish in about 2
hours. Median search times (hybrid 24.4 ms, keyword 9.7 ms, semantic 18.3 ms) and index times
(17.6 s per question) are 2 to 3 times the 2026-12-11 single-process figures and reflect the
contention, not the code. Use `../2026-12-11-semantic-lite/latency.jsonl` for latency.

## Reproduce

```bash
pip install -e ".[semantic-lite]" ijson numpy
python benchmarks/longmemeval_s.py run --data longmemeval_s_cleaned.json \
  --out rows.jsonl --semantic-backend lite
python benchmarks/longmemeval_s.py analyze rows.jsonl > analyze.json
python benchmarks/published/2026-12-12-after-59/compare_runs.py \
  benchmarks/published/2026-12-11-semantic-lite/rows__fastembed_minilm.jsonl rows.jsonl
```

## Files

- `rows__fastembed_minilm.jsonl`: one row per question (top-10 per mode, timings).
- `analyze__fastembed_minilm.json`: `longmemeval_s.py analyze` output.
- `compare.json`, `compare_runs.py`: paired comparison with the 2026-12-11 run.

# Benchmarks

Full benchmark results, method and caveats. The short version is in the [README](https://github.com/jmiaie/ompa/blob/main/README.md#benchmarks). Moved here from the README. Back to the [README](https://github.com/jmiaie/ompa/blob/main/README.md).

### Full LongMemEval-S (470 questions)

| System | R@5 [95% CI] | R_all@5 | MRR@10 [95% CI] | Search p50 | Ingest p50 per history | LLM calls |
|---|---|---|---|---|---|---|
| **OMPA** (hybrid BM25 + MiniLM) | **0.981** [0.968, 0.992] | 0.877 | **0.933** [0.913, 0.950] | 26 ms | 10.1 s | 0 |
| Locus (BM25) | 0.977 [0.962, 0.989] | 0.860 | 0.911 [0.889, 0.931] | 2.3 ms | 0.22 s | 0 |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/by-type-dark.svg">
  <img alt="MRR@10 by LongMemEval-S question type for OMPA and Locus, with 95% CIs." src="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/by-type-light.svg" width="100%">
</picture>

Session-level retrieval on the 470 non-abstention questions of `longmemeval_s_cleaned.json` (about 48 sessions per
history), both systems in one harness on 2026-11-12. R@5: an answer session is in the top 5. R_all@5: every answer
session is in the top 5. 95% CIs are percentile bootstrap, B=10,000, seed 20261020. Local `all-MiniLM-L6-v2`
embeddings, CPU only, shared VM, so latencies are indicative. OMPA's MRR lead over Locus (+0.022) is significant and
comes almost entirely from preference questions. Summary: [`2026-11-12-lme500/`](https://github.com/jmiaie/ompa/tree/main/benchmarks/published/2026-11-12-lme500). OMPA's own
benchmark script, run for 1.1.0, gives R@5 0.979 for hybrid and 0.970 keyword-only (below); both runs agree within
their CIs.

### Cost and speed against LLM-memory libraries

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/efficiency-dark.svg">
  <img alt="LLM calls, LLM cost, ingest time and query latency per question on the same 30 LongMemEval-S questions, log scales. OMPA and Locus make 0 LLM calls." src="https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/efficiency-light.svg" width="100%">
</picture>

Same 30-question subset and harness as the head-to-head chart in the [README](https://github.com/jmiaie/ompa/blob/main/README.md#why-ompa). mem0, LangMem and Graphiti call the LLM at ingest; Letta's
agent calls it at query time. Cost and call counts come from our gateway logs and include pilot runs, so they are
upper bounds.

### About vendors' published numbers

mem0 reports 94.4% on LongMemEval and Zep reports 90.2%. Those are **end-to-end answer accuracy**: a reader LLM
answers from the retrieved memories and a judge LLM grades the answer, with each vendor's own models and managed
service. The numbers here are **retrieval recall and ranking** with no reader and no judge. They measure different
things and **cannot be compared directly**: high recall is necessary for a correct answer but does not guarantee one.
Sources: [`published_competitors.md`](https://github.com/jmiaie/ompa/tree/main/benchmarks/published/2026-11-12-lme500/published_competitors.md).

### Benchmarks at a glance

| What | Result | Data / n |
|---|---|---|
| LongMemEval-S R@5 (session retrieval) | keyword **0.970** out of the box; hybrid **0.981** with `[semantic]` (README lead). The 1.1.0 script measured hybrid **0.979** [0.964, 0.991] and keyword-only **0.970** [0.953, 0.985] | 470 questions |
| Search latency, hybrid p50 (vs 1.0.8) | 1k: 17.4 → **2.1 ms** · 10k: 185 → **9.4 ms** · 50k: 1,061 → **44 ms** (8-24× faster) | synthetic notes, stub embedder |
| MCP tool calls on 10,000 notes, p50 (vs 1.1.1) | session start 1,769 → **308 ms** · status 906 → **268 ms** · search 128 → **14 ms** in a burst, 132 → **53 ms** alone (2.5-9.5× faster); with `ompa[semantic]`, search 253 → **26 ms** in a burst | synthetic notes, keyword-only unless stated, 4 vCPU |
| Temporal KG point-in-time accuracy (vs 1.0.8) | 0.895 → **1.000** | 20-seed Monte Carlo, 400 queries/seed |
| Audit log tamper detection | unsigned **24,998 / 24,998**, HMAC **25,000 / 25,000**, 0 false positives | randomized tamper Monte Carlo, 5 seeds |
| Full-chain rewrite (no key) | detected **only** against an external anchor (1,500 / 1,500 with, 0 / 1,500 without) | by design; see [docs/AUDIT.md](AUDIT.md) |
| Audit write overhead | +0.50 ms p50 per write (unsigned), +0.84 ms (Ed25519) | 900 writes/mode |
| Head-to-head vs LLM-memory systems (LME-S session retrieval, same questions; LLM `gpt-4o-mini`, MiniLM embeddings) | OMPA R@5 **1.000**, MRR **0.967**; Locus 1.000 / 0.917; mem0 2.2.1 0.933 / 0.722 (ΔMRR vs OMPA −0.24, sig.); LangMem 0.767 / 0.606 (−0.36, sig.). OMPA uses no LLM at ingest or query; mem0/LangMem spend ~4 min and 4-6¢ of LLM per 48-session haystack. Letta 0.16.8 (n=30): agent R@5 0.800, MRR 0.800 (ΔMRR vs OMPA −0.17, sig.); its direct archival-search API 1.000 / 0.957 (−0.01, ns: tied). Zep (Graphiti OSS 0.31.2, n=30): R@5 0.467, MRR 0.428 (ΔMRR vs OMPA −0.54, sig.; ~$0.39 + 7 min of LLM per haystack); same graph with the cosine floor removed 0.733 / 0.547 (−0.42, sig.). Graphiti on Gemini `gemini-3.5-flash-lite`, minimal reasoning (free tier, n=30, $0; different LLM, not directly comparable to the gpt-4o-mini rows): R@5 0.167, MRR 0.167 (ΔMRR vs OMPA −0.80, sig.); floor removed 0.367 / 0.295 (−0.67, sig.). Separate setting, label `gemini-3.5-flash-lite, reasoning high; different LLM setting, not directly comparable` (n=30 unique questions, 0 ingest errors, $0): default R@5 0.500, MRR 0.467, 1/30 empty searches (minimal was 19/30); floor removed R@5 0.633, MRR 0.539. Paired bootstrap vs Graphiti `gpt-4o-mini`, B=10,000, seed 20261020: MRR p=0.7622 default and p=0.9324 floor removed (no significant difference, and not evidence of equivalence). Vs minimal Gemini: MRR p=0.0026 default and p=0.0054 floor removed (significant). | 30-question stratified subset (low power) |

Latencies come from a shared VM and are indicative. Head-to-head method, per-question results and harness:
[locus `benchmarks/published/2026-10-24-headtohead/`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-10-24-headtohead)
(OMPA main `34d533e`, hybrid search with MiniLM). The minimal Gemini rows are
`results/lme30__graphiti_gemini.jsonl` and `summary_graphiti_gemini.json` in that tree.
The high-reasoning rows are not published there yet.

The high-reasoning label is a different LLM setting from both the `gpt-4o-mini` Graphiti rows and the minimal-reasoning Gemini rows. Default search was nonempty for 29 of 30 questions; 29/30 means the search returned something, not that the answer was correct (an answer session is in the top 5 for 15/30, R@5 0.500). No significant MRR difference versus `gpt-4o-mini` is not evidence the settings are equivalent (n=30, wide intervals). Extraction diagnosis, from prior diagnostic notes and not a fresh recomputation: minimal reasoning produced empty fact extraction on 74% of episodes (1,070/1,455 haystack sessions) versus 1% (16/1,454) for `gpt-4o-mini`.

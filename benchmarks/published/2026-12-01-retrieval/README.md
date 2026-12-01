# Opt-in time expansion and contextual indexing (LongMemEval-S, keyword, n=470)

Measured 2026-12-01 with `benchmarks/longmemeval_s.py run --modes keyword --variants`.
Keyword search only (SQLite FTS5, no embedding model). Hybrid and semantic were not re-run:
with the new flags off, keyword top-10 lists match a pre-change run of the same protocol on
all 470 questions, and the semantic index code is unchanged. The 30 abstention questions are
excluded. Bootstrap 95% CIs, B=10,000, seed 20261020. No LLM.

`keyword` is the existing harness (frontmatter `date` is today). `keyword_dated` writes each
session's haystack date and leaves ranking off. The two differ in 2 of 470 top-10 lists; the
metrics below are the same. Feature rows use the dated notes, so the comparison is against
`keyword_dated`.

| | R@5 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|
| keyword / keyword_dated | 0.9702 [0.9553, 0.9851] | 0.9191 [0.8980, 0.9389] | 0.8511 [0.8191, 0.8830] | 0.9100 [0.8915, 0.9270] |
| `time_expand=True` | 0.9745 | 0.9192 | 0.8468 | 0.9046 |
| contextual index only | 0.9702 | 0.9191 | 0.8511 | 0.9097 |
| both | 0.9766 | 0.9205 | 0.8468 | 0.9050 |
| both + event anchors | 0.9638 | 0.9064 | 0.8255 | 0.8896 |

Paired vs `keyword_dated`:

| | ΔR@5 | ΔMRR@10 | ΔR_all@5 | temporal-reasoning ΔR@5 (n=127) |
|---|---|---|---|---|
| time expand | +0.0043 [−0.0064, +0.0149] | +0.0001 [−0.0082, +0.0075] | −0.0043 [−0.0149, +0.0064] | **+0.0315 [+0.0079, +0.0630]** |
| contextual only | 0 | 0 | 0 | 0 |
| both | +0.0064 [−0.0043, +0.0170] | +0.0014 [−0.0066, +0.0084] | −0.0043 [−0.0149, +0.0064] | **+0.0394 [+0.0079, +0.0709]** |
| both + event anchors | −0.0064 [−0.0191, +0.0064] | **−0.0127 [−0.0257, −0.0012]** | **−0.0255 [−0.0426, −0.0106]** | +0.0315 [+0.0079, +0.0630] |

Overall R@5 and MRR changes are not significant. The temporal-reasoning R@5 gain is significant
for time expansion alone (4 questions gained, 0 lost) and for both (5 gained, 0 lost).
Multi-session ΔR@5 for both is −0.0083 [−0.0248, 0.0000] and single-session-user is −0.0156
[−0.0469, 0.0000]; neither is significant. Contextual indexing alone changed 47 top-10 lists and
no recall or MRR figure. Event anchors ("before the trip") significantly lowered MRR and R_all,
so `event_anchors` stays off unless a caller asks for it.

`rows.jsonl` is one line per question. `analyze.json` is the harness `analyze` output.
`summary.json` adds the paired deltas.

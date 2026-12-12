"""Paired bootstrap of this run minus the 2026-12-11 run, per mode, matched by question id.
B=10,000, seed 20261020, percentile 95% CIs, same metric code as ../2026-12-11-semantic-lite/paired.py.
usage: python compare_runs.py ../2026-12-11-semantic-lite/rows__fastembed_minilm.jsonl rows__fastembed_minilm.jsonl > compare.json"""

import json
import math
import sys

import numpy as np

B, SEED = 10_000, 20261020
MODES = ("keyword", "semantic", "hybrid")
METRICS = ("R@5", "MRR@10", "R_all@5", "nDCG@10")


def met(r, a):
    a = set(a)
    dcg = sum(1 / math.log2(i + 2) for i, d in enumerate(r[:10]) if d in a)
    idcg = sum(1 / math.log2(i + 2) for i in range(min(len(a), 10)))
    return {
        "R@5": float(bool(set(r[:5]) & a)),
        "MRR@10": next((1 / (i + 1) for i, d in enumerate(r[:10]) if d in a), 0.0),
        "R_all@5": float(a <= set(r[:5])),
        "nDCG@10": dcg / idcg,
    }


def ci(d):
    d = np.asarray(d, float)
    m = d[np.random.default_rng(SEED).integers(0, len(d), (B, len(d)))].mean(1)
    lo, hi = float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))
    return {
        "diff": round(float(d.mean()), 4),
        "ci": [round(lo, 4), round(hi, 4)],
        "significant": lo > 0 or hi < 0,
        "better": int((d > 0).sum()),
        "worse": int((d < 0).sum()),
    }


def load(paths):
    rows = {}
    for p in paths:
        with open(p) as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    rows[r["qid"]] = r
    return rows


old = load(sys.argv[1:2])
new = load(sys.argv[2:])
qids = sorted(set(old) & set(new))
out = {"n": len(qids), "modes": {}}
for mode in MODES:
    o = [met(old[q][mode], old[q]["answers"]) for q in qids]
    n = [met(new[q][mode], new[q]["answers"]) for q in qids]
    out["modes"][mode] = {
        "old": {k: round(sum(x[k] for x in o) / len(o), 4) for k in METRICS},
        "new": {k: round(sum(x[k] for x in n) / len(n), 4) for k in METRICS},
        "new_minus_old": {k: ci([b[k] - a[k] for a, b in zip(o, n)]) for k in METRICS},
        "identical_top10": sum(old[q][mode][:10] == new[q][mode][:10] for q in qids),
        "mean_list_len_old": round(sum(len(old[q][mode]) for q in qids) / len(qids), 2),
        "mean_list_len_new": round(sum(len(new[q][mode]) for q in qids) / len(qids), 2),
    }
kw = [met(new[q]["keyword"], new[q]["answers"]) for q in qids]
hy = [met(new[q]["hybrid"], new[q]["answers"]) for q in qids]
out["new_hybrid_minus_new_keyword"] = {k: ci([b[k] - a[k] for a, b in zip(kw, hy)]) for k in METRICS}
print(json.dumps(out, indent=1))

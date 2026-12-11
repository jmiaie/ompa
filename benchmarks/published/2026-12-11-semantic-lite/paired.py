"""Paired bootstrap of hybrid minus keyword per rows file (B=10,000, seed 20261020, percentile 95% CIs).
usage: python paired.py rows__*.jsonl > paired.json"""

import json
import math
import sys

import numpy as np

B, SEED = 10_000, 20261020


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


out = {}
for f in sys.argv[1:]:
    with open(f) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    out[f] = {
        "n": len(rows),
        "hybrid_minus_keyword": {
            k: ci(
                [
                    met(r["hybrid"], r["answers"])[k] - met(r["keyword"], r["answers"])[k]
                    for r in rows
                ]
            )
            for k in ("R@5", "MRR@10", "R_all@5", "nDCG@10")
        },
    }
print(json.dumps(out, indent=1))

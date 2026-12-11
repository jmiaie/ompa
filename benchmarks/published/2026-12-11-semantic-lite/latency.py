"""Cold start and query latency on a small vault: the first LongMemEval-S haystack (53 notes, 185 chunks),
queried with the first N non-abstention questions.

    python latency.py <auto|lite|keyword|model2vec:<model>> longmemeval_s_cleaned.json 50

auto = sentence-transformers (``ompa[semantic]``), lite = ``ompa[semantic-lite]``, keyword = no model.
Cold start = process start to the first search result (imports, model load, indexing, first query).
Needs ``ijson``.
"""

import json
import logging
import statistics
import sys
import tempfile
import time

T0 = time.perf_counter()
spec, data, nq = sys.argv[1], sys.argv[2], int(sys.argv[3])
logging.disable(logging.WARNING)
import ijson  # noqa: E402

from ompa import Ompa  # noqa: E402

kw = {}
if spec == "lite":
    kw["semantic_backend"] = "lite"
elif spec == "keyword":
    kw["enable_semantic"] = False
elif spec.startswith("model2vec:"):
    from run_candidates import make

    kw["embedding_backend"] = make(spec)
qs = []
with open(data, "rb") as f:
    for e in ijson.items(f, "item"):
        if not e["question_id"].endswith("_abs"):
            qs.append(e)
        if len(qs) >= nq:
            break
e = qs[0]
with tempfile.TemporaryDirectory() as tmp:
    ao = Ompa(vault_path=tmp, **kw)
    for sid, sess in zip(e["haystack_session_ids"], e["haystack_sessions"], strict=True):
        text = "\n".join(f"{t['role']}: {t['content']}" for t in sess)
        ao.write(content=text, file_path=f"work/s/{sid}.md")
    t = time.perf_counter()
    ao.rebuild_index()
    t_index = time.perf_counter() - t
    t = time.perf_counter()
    ao.search(e["question"], limit=10)
    t_first = time.perf_counter() - t
    cold = time.perf_counter() - T0
    lat = {"hybrid": [], "semantic": []}
    for q in qs:
        for mode, hybrid in (("hybrid", True), ("semantic", False)):
            if mode == "semantic" and spec == "keyword":
                continue
            t = time.perf_counter()
            ao.search(q["question"], limit=10, hybrid=hybrid)
            lat[mode].append((time.perf_counter() - t) * 1000)

    def p(xs, q):
        return round(sorted(xs)[min(len(xs) - 1, int(q * len(xs)))], 2)

    out = {
        "backend": spec,
        "notes": len(e["haystack_sessions"]),
        "rebuild_index_s": round(t_index, 2),
        "first_search_s": round(t_first, 3),
        "cold_start_to_first_result_s": round(cold, 2),
        "torch_imported": "torch" in sys.modules,
        "n_queries": len(qs),
    }
    for mode, xs in lat.items():
        if xs:
            out[f"{mode}_ms_p50_p95"] = [round(statistics.median(xs), 2), p(xs, 0.95)]
    print(json.dumps(out))

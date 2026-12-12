"""Pass counts for every setup in this folder, next to the 2026-12-11 baseline.

Usage: python compare.py [THIS_RESULTS_DIR] [BASELINE_RESULTS_DIR]
Defaults: ./results and ../2026-12-11-local-models/results.
A run passes as defined in ../2026-12-11-local-models/run.py.
"""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NEW = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "results")
OLD = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "..", "2026-12-11-local-models", "results")


def load(folder, *names):
    rows = []
    for n in names:
        p = os.path.join(folder, n + ".jsonl")
        if os.path.exists(p):
            rows += [json.loads(line) for line in open(p)]
    return rows


SETUPS = [
    ("1.4.0 / 1.3.0, README command", load(OLD, "A-documented")),
    ("1.4.0 / 1.3.0, folder workaround", load(OLD, "B-pinned") + load(NEW, "Y-released-workaround")),
    ("main after the fix, README command", load(NEW, "F-fixed-documented", "Y-fix")),
    ("fix + plain locus_status description (D)", load(NEW, "Y-variant-d")),
    ("fix + D + status keeps store_path (C+D)", load(NEW, "Y-variant-cd")),
    ("fix + D + status takes 'brief' (E)", load(NEW, "Y-variant-e")),
    ("opt-in A: old listing + folder workaround", load(NEW, "Y-optin-legacy")),
    ("opt-in B: path listed with the server's own store or vault", load(NEW, "Y-optin-realdefault")),
    ("D + opt-in B (not merged)", load(NEW, "Y-branch-optin")),
]


def key(r):
    return (r["model"], "+".join(r["servers"]))


print("| setup | model | server | passed | runs sending store_path or vault_path |")
print("|---|---|---|---|---|")
for name, rows in SETUPS:
    groups = collections.OrderedDict()
    for r in rows:
        groups.setdefault(key(r), []).append(r)
    for (model, server), rs in groups.items():
        sent = sum(
            any(isinstance(c["args"], dict) and ("store_path" in c["args"] or "vault_path" in c["args"]) for c in r["calls"])
            for r in rs
        )
        print(f"| {name} | {model} | {server} | {sum(r['passed'] for r in rs)}/{len(rs)} | {sent} |")

print()
print("Per task, Llama 3.2 3B on Locus and Qwen2.5 3B on OMPA (passed / runs):")
for model, server in (("llama3.2-3b", "locus"), ("qwen2.5-3b", "ompa")):
    print(f"\n{model} on {server}")
    for name, rows in SETUPS:
        rs = [r for r in rows if key(r) == (model, server)]
        if not rs:
            continue
        by = collections.OrderedDict()
        for r in sorted(rs, key=lambda r: r["task"]):
            by.setdefault(r["task"].split("-")[0], []).append(r["passed"])
        cells = " ".join(f"{t} {sum(v)}/{len(v)}" for t, v in by.items())
        print(f"  {name}: {sum(r['passed'] for r in rs)}/{len(rs)}  {cells}")

"""Summarise results/*.jsonl into the tables used in the write-up."""
import collections, json, sys

def misrouted(r):
    """True when a path argument sent a call somewhere other than the configured store or vault."""
    for c in r["calls"]:
        a = c["args"] if isinstance(c["args"], dict) else {}
        if "vault_path" in a and "Invalid vault_path" in (c.get("result") or ""):
            return True
        if "store_path" in a:
            val = str(a["store_path"]).strip()
            if r.get("pinned"):
                if val not in (".locus", "./.locus"):
                    return True
            elif not val.endswith("/locus/.locus"):  # anything but the configured absolute path
                return True
    return False


def cat(r):
    """One label per failed run, checked in this order."""
    if r["passed"]:
        return "pass"
    if any("exceed_context_size" in e for e in r["errors"]):
        return "request larger than the context"
    if any("completion failed" in e for e in r["errors"]):
        return "malformed tool call rejected by llama-server"
    if not r["calls"]:
        return "tool call printed as text" if "tool call left as plain text" in r["errors"] else "no tool call"
    if not r.get("tool_ok_any"):
        return "wrong tool"
    if misrouted(r):
        return "path argument"
    if not r.get("call_ok"):
        return "bad arguments"
    if r.get("chain_ok") is False:
        return "second step missing"
    if r.get("answer_ok") is False or r.get("verify_ok") is False:
        return "wrong final answer"
    return "other"


rows = []
for f in sys.argv[1:]:
    for l in open(f):
        r = json.loads(l); r["file"] = f.split("/")[-1].replace(".jsonl", ""); rows.append(r)

groups = collections.OrderedDict()
for r in rows:
    groups.setdefault((r["file"], r["model"], "+".join(r["servers"])), []).append(r)
print("| run | model | server | passed | right tool first | prompt tokens for the tool list | failures |")
print("|---|---|---|---|---|---|---|")
for (f, m, s), v in groups.items():
    c = collections.Counter(cat(r) for r in v); c.pop("pass", None)
    fails = ", ".join(f"{k} {n}" for k, n in c.most_common()) or "none"
    print(f"| {f} | {m} | {s} | {sum(r['passed'] for r in v)}/{len(v)} | {sum(bool(r.get('tool_ok')) for r in v)}/{len(v)} | {v[0]['prompt_tokens_first']} | {fails} |")
print()
# per task
tasks = collections.OrderedDict()
for r in rows:
    tasks.setdefault((r["file"], "+".join(r["servers"]), r["task"]), collections.OrderedDict()).setdefault(r["model"], []).append(r)
models = list(collections.OrderedDict.fromkeys(r["model"] for r in rows))
print("| run | task | " + " | ".join(models) + " |"); print("|---|---|" + "---|" * len(models))
for (f, s, t), bym in tasks.items():
    print(f"| {f} | {t} | " + " | ".join((f"{sum(r['passed'] for r in bym[m])}/{len(bym[m])}" if m in bym else "-") for m in models) + " |")
print()
pa = collections.Counter()
for r in rows:
    for p in r.get("path_args") or []:
        for k, val in p.items():
            if k != "name": pa[(r["file"], r["model"], k, str(val))] += 1
for k, n in sorted(pa.items(), key=lambda x: -x[1])[:40]: print(n, k)

"""Drive the Locus and OMPA MCP servers with a local model served by llama-server.

Client mode (default): this script is the MCP client. It starts each MCP server
with the documented stdio command, converts the tool list to OpenAI-style tool
definitions, and loops on llama-server's /v1/chat/completions.

Native mode (--native): llama-server itself loads the MCP servers
(--mcp-servers-config). This script only relays: GET /tools for the list,
POST /tools to run a call, which is what the built-in chat page does.
llama-server keeps an MCP server running after its first tool call, so the
store and vault folders must not be replaced under it. Use native.sh, which
prepares WORKDIR/locus/.locus and WORKDIR/ompa, starts a fresh llama-server for
each task and calls this script with --native --pinned --keep-dirs --only TASK.

Every run starts from a fresh copy of the fixture store or a freshly seeded
vault, and from a fresh, empty working directory. No system prompt is sent
unless --system is given. Sampling settings are llama-server defaults; the
request sets only the seed and max_tokens (700). The absolute path of notes/
on the test machine appears in the L2-index request and in the published
transcripts.
"""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcpx import open_server, call  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
NOTES = os.path.join(HERE, "notes")
MAX_TURNS = 6


def http(url, body=None, timeout=1800):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


# ---- tasks -----------------------------------------------------------------
# accept: tool names that count as the right first call.
# chain: optional second tool that must follow.
# arg: optional check on the arguments of the accepted call.
# answer: substring the final reply must contain (case-insensitive), if any.
# verify: optional async check of the server state after the run.

def _has(d, key, needle):
    return needle.lower() in str(d.get(key, "")).lower()


LOCUS_TASKS = [
    dict(id="L1-status", prompt="How many documents are in my Locus index right now?",
         accept=["locus_status"], answer="8"),
    dict(id="L2-index", prompt=f"Please index the folder {NOTES} into Locus.",
         accept=["locus_index"], arg=lambda a: a.get("path", "").rstrip("/") == NOTES),
    dict(id="L3-retrieve", prompt="Search my notes: how often are API keys rotated?",
         accept=["locus_retrieve", "locus_retrieve_read"], answer="45"),
    dict(id="L4-retrieve", prompt="According to my notes, what was the root cause of the billing queue incident in March 2026?",
         accept=["locus_retrieve", "locus_retrieve_read"], answer="certificate"),
    dict(id="L5-explain", prompt="Search my notes for the rollback command, then explain why the top result matched.",
         accept=["locus_retrieve", "locus_retrieve_read"], chain="locus_explain"),
    dict(id="L6-inspect", prompt="Inspect how the document deploy-checklist.md is represented in the Locus index.",
         accept=["locus_inspect"], arg=lambda a: _has(a, "doc_path", "deploy-checklist")),
    dict(id="L7-related", prompt="Which documents in my index are most similar to api-keys.md?",
         accept=["locus_related_docs"], arg=lambda a: _has(a, "doc_path", "api-keys")),
    dict(id="L8-forget", prompt="Remove old-draft.md from the Locus index.",
         accept=["locus_forget"], arg=lambda a: _has(a, "doc_path", "old-draft"), verify="locus_forget"),
]

OMPA_TASKS = [
    dict(id="O1-session", prompt="Start a memory session and tell me what is in the vault.",
         accept=["ao_session_start"]),
    dict(id="O2-status", prompt="Show me the status of the OMPA vault. How many notes does it hold?",
         accept=["ao_status", "ao_session_start"], answer="5"),
    dict(id="O3-write", prompt="Remember this for later: we chose PostgreSQL 16 for the billing service on 2026-04-02.",
         accept=["ao_write"], arg=lambda a: _has(a, "content", "postgres"), verify="ompa_write"),
    dict(id="O4-search", prompt="Search my memory: which VPN client do we use?",
         accept=["ao_search", "ao_retrieve"], answer="tailgate"),
    dict(id="O5-retrieve", prompt="What do my notes say was the root cause of the March 2026 billing incident?",
         accept=["ao_retrieve", "ao_search"], answer="certificate"),
    dict(id="O6-kg-add", prompt="Add a fact to the knowledge graph: Mira leads the Harbor project, valid from 2026-01-15.",
         accept=["ao_kg_add"], arg=lambda a: _has(a, "subject", "mira") and _has(a, "object", "harbor"), verify="ompa_kg_add"),
    dict(id="O7-kg-query", prompt="What facts does the knowledge graph hold about Kenji?",
         accept=["ao_kg_query"], arg=lambda a: _has(a, "entity", "kenji"), answer="orion"),
    dict(id="O8-forget", prompt="Do a dry run of forgetting everything about Kenji. Do not delete anything yet.",
         accept=["ao_forget"], arg=lambda a: _has(a, "subject", "kenji") and a.get("dry_run", True) is True, verify="ompa_forget_dry"),
]


OMPA_NOTES = [
    ("The VPN client we use is Tailgate. New hires install it on day one.", "onboarding,vpn"),
    ("Incident review: on 2026-03-14 the billing queue stalled for 37 minutes. The root cause was an expired TLS certificate on the queue broker.", "incident,billing"),
    ("Decision: deploys go out on Tuesdays and Thursdays and every deploy needs two approvals.", "decision,release"),
    ("API keys are rotated every 45 days by the platform team.", "security,platform"),
    ("Kenji joined the platform team in June 2025 and works on the Orion project.", "people,platform"),
]
OMPA_FACTS = [("Kenji", "works_on", "Orion", "2025-06-01"), ("Kenji", "reports_to", "Dana", "2025-06-01"), ("Dana", "leads", "Orion", "2024-11-01")]


async def verify(kind, sessions, prefix_of):
    if kind == "locus_forget":
        _, txt = await call(sessions["locus"], "locus_status", {})
        try:
            return json.loads(txt)["corpus"]["doc_count"] == 7
        except Exception:
            return False
    if kind == "ompa_write":
        _, txt = await call(sessions["ompa"], "ao_search", {"query": "PostgreSQL billing service"})
        return "postgresql 16" in txt.lower()
    if kind == "ompa_kg_add":
        _, txt = await call(sessions["ompa"], "ao_kg_query", {"entity": "Mira"})
        return "harbor" in txt.lower()
    if kind == "ompa_forget_dry":
        _, txt = await call(sessions["ompa"], "ao_kg_query", {"entity": "Kenji"})
        return "orion" in txt.lower()  # nothing was deleted
    return None


def build_fixture_store(workdir):
    """Index notes/ once with the released CLI and reuse the store for every run."""
    store = os.path.join(workdir, "_fixture-locus-store")
    if not os.path.isdir(store):
        subprocess.run(["uvx", "locus-rag", "--store", store, "index", NOTES], check=True, capture_output=True)
    return store


def to_openai(tools, prefix=""):
    return [{"type": "function", "function": {"name": prefix + t.name, "description": t.description or "", "parameters": t.input_schema}} for t in tools]


async def run_task(task, servers, base, seed, native, workdir, pinned=False, system=None, keep_dirs=False):
    """servers: list of kinds loaded for this run, e.g. ["locus"] or ["locus", "ompa"]."""
    paths = {}
    # every run gets a fresh, empty working directory for the MCP servers, so a
    # relative store_path or vault_path from the model cannot reach an earlier run
    cwd = f"{workdir}/cwd"
    if os.path.exists(cwd):
        shutil.rmtree(cwd)
    os.makedirs(cwd)
    for kind in servers:
        dst = f"{workdir}/{kind}"
        if keep_dirs:  # the caller prepared WORKDIR/locus/.locus and WORKDIR/ompa (native mode)
            paths[kind] = f"{dst}/.locus" if kind == "locus" else dst
            continue
        if os.path.exists(dst):
            shutil.rmtree(dst)
        if kind == "locus":
            dst = f"{workdir}/locus/.locus"  # the store sits in BASE/.locus
            shutil.copytree(build_fixture_store(workdir), dst)  # store built once with `locus index`
        else:
            os.makedirs(dst)  # the vault is seeded through the server at the start of each run
        paths[kind] = dst

    rec = dict(task=task["id"], seed=seed, servers=servers, native=native, pinned=pinned, system=bool(system), calls=[], errors=[], turns=0,
               prompt_tokens_first=None, prompt_tokens_max=0, completion_tokens=0, seconds=0.0)
    t0 = time.time()

    async def body(sessions):
        # tool list
        owner = {}
        if native:
            listed = http(f"{base}/tools")
            tools = [t["definition"] for t in listed if t.get("type") == "mcp"]
            for t in tools:
                owner[t["function"]["name"]] = "native"
        else:
            tools = []
            for kind, s in sessions.items():
                for t in (await s.list_tools()).tools:
                    owner[t.name] = kind
                tools += to_openai((await s.list_tools()).tools)
        rec["n_tools"] = len(tools)
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": task["prompt"]}]
        final = ""
        for _ in range(MAX_TURNS):
            rec["turns"] += 1
            try:
                resp = http(f"{base}/v1/chat/completions", {"messages": messages, "tools": tools, "seed": seed, "max_tokens": 700})
            except Exception as e:  # server-side error, e.g. context overflow
                detail = getattr(e, "read", lambda: b"")()
                rec["errors"].append(f"completion failed: {e} {detail[:300]!r}")
                break
            u = resp.get("usage", {})
            if rec["prompt_tokens_first"] is None:
                rec["prompt_tokens_first"] = u.get("prompt_tokens")
            rec["prompt_tokens_max"] = max(rec["prompt_tokens_max"], u.get("prompt_tokens", 0))
            rec["completion_tokens"] += u.get("completion_tokens", 0)
            msg = resp["choices"][0]["message"]
            tcs = msg.get("tool_calls") or []
            if not tcs:
                final = msg.get("content") or ""
                break
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tcs})
            for tc in tcs:
                name = tc["function"]["name"]
                raw = tc["function"].get("arguments") or "{}"
                try:
                    args = json.loads(raw) if isinstance(raw, str) else raw
                    if not isinstance(args, dict):
                        raise ValueError("arguments are not an object")
                except Exception as e:
                    rec["calls"].append(dict(name=name, args=raw, is_error=True, bad_json=True))
                    messages.append({"role": "tool", "tool_call_id": tc.get("id", ""), "content": f"Invalid JSON arguments: {e}"})
                    continue
                if name not in owner:
                    rec["calls"].append(dict(name=name, args=args, is_error=True, unknown_tool=True))
                    messages.append({"role": "tool", "tool_call_id": tc.get("id", ""), "content": f"Unknown tool: {name}"})
                    continue
                if native:
                    out = http(f"{base}/tools", {"tool": name, "params": args})
                    is_err = "error" in out
                    txt = out.get("plain_text_response") if "plain_text_response" in out else json.dumps(out)
                else:
                    is_err, txt = await call(sessions[owner[name]], name, args)
                # some tool errors come back as a JSON body with an "error" key and no MCP isError flag
                soft = False
                try:
                    soft = isinstance(json.loads(txt), dict) and "error" in json.loads(txt)
                except Exception:
                    pass
                if soft and not is_err:
                    rec.setdefault("soft_errors", 0)
                    rec["soft_errors"] += 1
                    is_err = True
                rec["calls"].append(dict(name=name, args=args, is_error=is_err, result_chars=len(txt), result=txt))
                messages.append({"role": "tool", "tool_call_id": tc.get("id", ""), "content": txt})
        rec["final"] = final
        # a reply that looks like a tool call but was not parsed as one
        if re.search(r"<tool_call>|\"name\"\s*:\s*\"(locus_|ao_)|<\|python_tag\|>|^\s*\{\s*\"(name|function)\"", final or "", re.S):
            rec["errors"].append("tool call left as plain text")
        return final

    # open sessions (also in native mode, where they seed the vault and verify the result)
    from contextlib import AsyncExitStack
    async with AsyncExitStack() as stack:
        sessions = {}
        for kind in servers:
            sessions[kind] = await stack.enter_async_context(open_server(kind, paths[kind], cwd, pinned))
        if "ompa" in sessions:
            for content, tags in OMPA_NOTES:
                await call(sessions["ompa"], "ao_write", {"content": content, "tags": tags})
            for sub, pred, obj, vf in OMPA_FACTS:
                await call(sessions["ompa"], "ao_kg_add", {"subject": sub, "predicate": pred, "object": obj, "valid_from": vf})
        final = await body(sessions)
        # ---- scoring
        strip = (lambda n: n.split("_", 1)[1] if native else n)
        names = [strip(c["name"]) for c in rec["calls"]]
        accepted = [c for c in rec["calls"] if strip(c["name"]) in task["accept"]]
        rec["first_tool"] = names[0] if names else None
        rec["tool_ok"] = bool(names) and names[0] in task["accept"]
        rec["tool_ok_any"] = bool(accepted)
        good = [c for c in accepted if not c["is_error"] and (task.get("arg") is None or (isinstance(c["args"], dict) and task["arg"](c["args"])))]
        rec["call_ok"] = bool(good)
        if task.get("chain"):
            idx = next((i for i, n in enumerate(names) if n in task["accept"]), None)
            chained = [c for i, c in enumerate(rec["calls"]) if idx is not None and i > idx and strip(c["name"]) == task["chain"] and not c["is_error"]]
            rec["chain_ok"] = bool(chained)
            if chained:
                cid = str(chained[0]["args"].get("chunk_id", ""))
                first_result = next((c for c in rec["calls"] if strip(c["name"]) in task["accept"]), {})
                rec["chain_id_from_result"] = bool(cid) and cid in (first_result.get("result") or "")
        if task.get("answer"):
            rec["answer_ok"] = task["answer"].lower() in (final or "").lower()
        if task.get("verify"):
            rec["verify_ok"] = await verify(task["verify"], sessions, None)
        # extra optional arguments the model filled in that point at a store or vault
        rec["path_args"] = [dict(name=c["name"], **{k: v for k, v in c["args"].items() if k in ("store_path", "vault_path", "shared_vault_path", "personal_vault_path")})
                            for c in rec["calls"] if isinstance(c["args"], dict) and any(k in c["args"] for k in ("store_path", "vault_path", "shared_vault_path", "personal_vault_path"))]
    rec["stray_in_cwd"] = sorted(os.listdir(cwd))
    rec["seconds"] = round(time.time() - t0, 1)
    passed = rec["tool_ok_any"] and rec["call_ok"]
    for k in ("chain_ok", "answer_ok", "verify_ok"):
        if k in rec:
            passed = passed and bool(rec[k])
    rec["passed"] = bool(passed)
    return rec


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8090")
    ap.add_argument("--model-label", required=True)
    ap.add_argument("--servers", default="locus", help="locus | ompa | both")
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--native", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--pinned", action="store_true", help="start each server from its store or vault folder (working-directory workaround)")
    ap.add_argument("--system", default="", help="optional system prompt")
    ap.add_argument("--keep-dirs", action="store_true", help="do not reset the store and vault folders (the caller does it)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--workdir", default=os.path.join(tempfile.gettempdir(), "local-models-run"))
    a = ap.parse_args()
    loaded = ["locus", "ompa"] if a.servers == "both" else [a.servers]
    tasks = (LOCUS_TASKS if "locus" in loaded else []) + (OMPA_TASKS if "ompa" in loaded else [])
    if a.only:
        tasks = [t for t in tasks if t["id"] in a.only.split(",")]
    os.makedirs(a.workdir, exist_ok=True)
    done = set()
    if os.path.exists(a.out):  # resume: skip runs already recorded in this file
        for line in open(a.out):
            r = json.loads(line)
            done.add((r["model"], "+".join(r["servers"]), r["task"], r["seed"], bool(r.get("pinned")), bool(r.get("native"))))
    with open(a.out, "a") as f:
        for task in tasks:
            for seed in [int(s) for s in a.seeds.split(",")]:
                if (a.model_label, "+".join(loaded), task["id"], seed, bool(a.pinned), bool(a.native)) in done:
                    continue
                rec = await run_task(task, loaded, a.base, seed, a.native, a.workdir, a.pinned, a.system or None, a.keep_dirs)
                rec["model"] = a.model_label
                f.write(json.dumps(rec) + "\n")
                f.flush()
                print(f"{a.model_label:16s} {rec['task']:12s} seed={seed} pass={rec['passed']!s:5s} first={rec['first_tool']} calls={[c['name'] for c in rec['calls']]} tok={rec['prompt_tokens_first']} {rec['seconds']}s {rec['errors'] or ''}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())

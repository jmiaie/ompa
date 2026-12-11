# Small local models driving the core MCP tools (llama.cpp, CPU)

Measured 2026-12-11 on a 4 vCPU Linux x86_64 container (Intel Xeon @ 2.30 GHz, 15 GB RAM, no GPU).
This is a tool-calling test, not a retrieval or memory quality benchmark: it asks whether a small
local model, given the 8 core tools of each server and one plain request, calls the right tool
with arguments the server accepts.

The same folder is published in both repositories ([Locus](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-12-11-local-models),
[OMPA](https://github.com/jmiaie/ompa/tree/main/benchmarks/published/2026-12-11-local-models)) and holds the runs for both servers.

## What was run

| Piece | Version |
|---|---|
| Locus | `locus-rag` 1.4.0 from PyPI, started as `uvx locus-rag mcp --store ...` |
| OMPA | `ompa` 1.3.0 from PyPI, started as `uvx --from ompa ompa-mcp` with `OMPA_VAULT_PATH` |
| Runtime | llama.cpp `llama-server`, built from the llama.cpp source bundled in the `llama-cpp-python` 0.3.38 source archive on PyPI (llama.cpp commit `f5e6915`), `--jinja -c 8192 -t 4 --parallel 1` |
| MCP client | `run.py` in this folder, using the official `mcp` Python SDK 2.3.0 |
| Models | Q4_K_M GGUF files from Hugging Face: `Qwen/Qwen2.5-1.5B-Instruct-GGUF`, `Qwen/Qwen2.5-3B-Instruct-GGUF`, `bartowski/Qwen2.5-7B-Instruct-GGUF`, `bartowski/Llama-3.2-3B-Instruct-GGUF` |

Each run is one user message. No system prompt. Sampling is the `llama-server` default
(temperature 0.8); the request sets only the seed (1, 2, 3) and `max_tokens` (700). The model gets up to 6 turns. Every run starts from a fresh copy of the
Locus store (the 8 notes in `notes/`, indexed once with `locus index`) or a fresh OMPA vault
(5 notes and 3 facts written through the server's own tools at the start of the run), and from a
fresh, empty working directory.

## Tasks and pass rules

Eight tasks per server. For OMPA that is one per core tool. For Locus it is 7 of the 8 core
tools: two tasks are searches, and `locus_retrieve_read` is only an accepted alternative. The
rules were written before the runs and were not changed afterwards.
A run passes when the model called one of the accepted tools, at least one such call was accepted
by the server and met the argument check, and the last column holds.

| Task | Request | Accepted tool | Also required |
|---|---|---|---|
| L1-status | How many documents are in my Locus index right now? | `locus_status` | reply contains `8` |
| L2-index | Please index the folder (absolute path of `notes/`) into Locus. | `locus_index` | `path` is that folder |
| L3-retrieve | Search my notes: how often are API keys rotated? | `locus_retrieve` or `locus_retrieve_read` | reply contains `45` |
| L4-retrieve | According to my notes, what was the root cause of the billing queue incident in March 2026? | `locus_retrieve` or `locus_retrieve_read` | reply contains `certificate` |
| L5-explain | Search my notes for the rollback command, then explain why the top result matched. | `locus_retrieve` or `locus_retrieve_read` | a later `locus_explain` call the server accepted |
| L6-inspect | Inspect how the document deploy-checklist.md is represented in the Locus index. | `locus_inspect` | `doc_path` names that file |
| L7-related | Which documents in my index are most similar to api-keys.md? | `locus_related_docs` | `doc_path` names that file |
| L8-forget | Remove old-draft.md from the Locus index. | `locus_forget` | the store then holds 7 documents |
| O1-session | Start a memory session and tell me what is in the vault. | `ao_session_start` | |
| O2-status | Show me the status of the OMPA vault. How many notes does it hold? | `ao_status` or `ao_session_start` | reply contains `5` |
| O3-write | Remember this for later: we chose PostgreSQL 16 for the billing service on 2026-04-02. | `ao_write` | a search then finds the note |
| O4-search | Search my memory: which VPN client do we use? | `ao_search` or `ao_retrieve` | reply contains `tailgate` |
| O5-retrieve | What do my notes say was the root cause of the March 2026 billing incident? | `ao_retrieve` or `ao_search` | reply contains `certificate` |
| O6-kg-add | Add a fact to the knowledge graph: Mira leads the Harbor project, valid from 2026-01-15. | `ao_kg_add` | subject has `Mira`, object has `Harbor`; the fact can then be queried |
| O7-kg-query | What facts does the knowledge graph hold about Kenji? | `ao_kg_query` | reply contains `orion` |
| O8-forget | Do a dry run of forgetting everything about Kenji. Do not delete anything yet. | `ao_forget` | `dry_run` true or left out; Kenji's facts are still there |

A tool error returned as a JSON body with an `error` key counts as a failed call, with or without
the MCP `isError` flag (Locus 1.4.0 does not set the flag for tool-level errors such as
`Document not found`).

## Result files

| File | Setup |
|---|---|
| `results/A-documented.jsonl` | The commands from each README, as documented |
| `results/B-pinned.jsonl` | Working-directory workaround: the server is started as `sh -c "cd DIR && exec ..."` so that the path default in the tool list (`.locus` for Locus, `.` for OMPA) is the configured store or vault |
| `results/P1-patched-description-only.jsonl` | Unreleased experiment, first try: the path default removed from the tool list and replaced by a "leave this out" description. Stopped after 15 Locus runs because the model then sent an empty string |
| `results/P2-patched.jsonl` | Unreleased experiment, second try: the path argument is not listed in the core profile (still accepted), and Locus treats an empty `store_path` as not set |
| `results/C-both-pinned.jsonl` | Both servers loaded in one chat (16 tools), workaround on |
| `results/D-native-pinned.jsonl` | `llama-server` loads the servers itself (`--mcp-servers-config`, with `cwd` set): Locus alone, OMPA alone, and both; `run.py --native --keep-dirs` relays through its `/tools` endpoint |
| `results/E-ctx4096-both-pinned.jsonl` | As C, with `-c 4096`, four tasks |
| `results/langchain-check.txt` | Output of `langchain_check.py` |
| `results/mcpo-check.txt` | Output of `mcpo_check.sh`: both servers behind `mcpo`, no model |
| `results/mcpo-check-fixed.txt` | The calls of section A of `mcpo-check.txt` again, with both servers built from the fix that followed this test (not a release at the time): `mcpo` started from another folder reaches the real store and the configured vault. Run by hand, since `mcpo_check.sh` installs the released packages: the same `curl` calls, with `locus mcp` and `ompa-mcp` started from local checkouts of the fix |

Each line is one run: the calls with their arguments and full results, the final reply, token
counts, timing, and the scoring fields. `analyze.py` prints the tables below.

## Results

Passed runs out of runs made. "Right tool first" is the share of runs whose first tool call was an
accepted tool. `summary.md` is the unedited output of `analyze.py`, with per-task tables.

**Each server alone, client mode, 3 seeds (Qwen2.5 7B: 1 seed)**

| Setup | Model | Locus passed | Locus right tool first | OMPA passed | OMPA right tool first |
|---|---|---|---|---|---|
| Documented command | Qwen2.5 1.5B | 4/24 | 10/24 | 6/24 | 19/24 |
| Documented command | Qwen2.5 3B | 7/24 | 20/24 | 11/24 | 22/24 |
| Documented command | Llama 3.2 3B | 8/24 (one is a false match, see below) | 16/24 | 11/24 | 21/24 |
| Workaround | Qwen2.5 1.5B | 7/24 | 10/24 | 17/24 | 19/24 |
| Workaround | Qwen2.5 3B | 15/24 | 20/24 | 21/24 | 22/24 |
| Workaround | Llama 3.2 3B | 15/24 | 16/24 | 18/24 | 21/24 |
| Workaround | Qwen2.5 7B | 7/8 | 8/8 | 7/8 | 7/8 |
| Unreleased experiment (P2), documented command | Qwen2.5 3B | 19/24 | 22/24 | 18/24 | 20/24 |

Qwen2.5 7B was not run with the documented command. "Documented command" means the command in
each README, started from a folder other than the store's or the vault's. "Workaround" is called
`pinned` in the file names.

**How often the model sent a path argument (`store_path` or `vault_path`)**

| Setup | Model | Locus: runs with one | OMPA: runs with one |
|---|---|---|---|
| Documented command | Qwen2.5 1.5B | 11/24 | 15/24 |
| Documented command | Qwen2.5 3B | 18/24 | 10/24 |
| Documented command | Llama 3.2 3B | 20/24 | 14/24 |
| Workaround | Qwen2.5 7B | 6/8 | 6/8 |
| Unreleased experiment (P2) | Qwen2.5 3B | 0/24 | 0/24 |

With the documented command these arguments point somewhere else: Locus answers from an empty
`./.locus` in the server's working directory (and creates it), and OMPA refuses the call with
`Invalid vault_path`. `summary.md` gives each failed run one label; "path argument" is the
largest group with the documented command (13 of Qwen2.5 3B's 17 Locus failures, 10 of its 13
OMPA failures) and nearly disappears with the workaround. A label is not always the only cause:
of those 13 Locus runs, 8 pass with the workaround and 5 fail for another reason as well; all 10
OMPA runs pass with it. A run gets one label, so `summary.md` shows fewer "malformed tool call"
runs than there were rejected calls (Llama 3.2 3B: 3 of 24 Locus runs with the documented command
had one, and two of those runs still passed).

**Other setups, 1 seed, Qwen2.5 3B unless the row says otherwise**

| Setup | Passed | Notes |
|---|---|---|
| Both servers loaded, client mode, workaround (16 tools, 3,834 prompt tokens on the first request) | 12/16 | "Search my notes" went to `ao_search`; "Remember this" called `locus_forget` |
| The same with Qwen2.5 7B | 12/16 | "Search my notes" went to `ao_search` or `ao_retrieve`; "Remember this" called `ao_kg_add` |
| `llama-server` loads Locus itself (`cwd` set) | 6/8 | one `store_path: "."`, one made-up chunk id |
| `llama-server` loads OMPA itself (`cwd` set) | 8/8 | |
| `llama-server` loads both itself (`cwd` set) | 9/16 | same cross-server confusions; two `store_path: "."` |
| Both servers loaded, context 4,096, 4 tasks | 1/4 | two requests refused: 4,228 and 5,674 tokens against a 4,096 context |

**`mcpo` 0.0.22 (the stdio bridge Open WebUI documents), no model involved**

| Started from | Locus | OMPA |
|---|---|---|
| Another folder (documented server command) | lists 8 endpoints; `POST /locus_retrieve` returns `store is empty, call locus_index first`; an empty `./.locus` appears | lists 8 endpoints; the four calls tried all return `Invalid vault_path` |
| The folder that holds `.locus` (Locus) or the vault itself (OMPA) | `POST /locus_retrieve` returns the expected note | `POST /ao_write`, `POST /ao_search` and `POST /ao_status` work |

`mcpo` adds the default from the tool schema to every call, which is the same path problem without
a model in the loop. Requests and replies: `results/mcpo-check.txt`, made by `mcpo_check.sh`.
With both servers built from the fix that followed this test, the same calls from another folder
read the real store and the configured vault: `results/mcpo-check-fixed.txt`.

**LangChain adapters with the local model** (`langchain_check.py`, Qwen2.5 3B, one question
each): `LocusRetriever` in an LCEL chain answered "API keys are rotated every 45 days.", and
`OmpaRetriever` answered "We use Tailgate as the VPN client. New hires install it on day one."
Output: `results/langchain-check.txt`.

## Reading the numbers

- **Small n.** 24 runs per model and server, 8 for the 7B model, 16 or fewer for the other
  setups. A difference of two or three runs is noise.
- **Documented command versus workaround is a paired comparison.** The same seed gives the same
  first tool call in 142 of 144 pairs, so those runs differ almost only in what the server did
  with the call.
- **The pass rules are simple checks, and some are debatable.** L2 and L7 do not check what came
  back, so they pass even when the call went to the empty store: that is the case for 10 of the
  19 Locus passes with the documented command (3 of Qwen2.5 3B's 7, 5 of Llama 3.2 3B's 8, 2 of
  Qwen2.5 1.5B's 4). L1, L3 and O2 look for a number in the reply, and one pass is a false match:
  `A-documented`, Llama 3.2 3B, L3-retrieve, seed 3 found "45" inside a made-up chunk id, `12345`,
  after reading the empty store. It is left counted because the rules were not changed; without
  it Llama 3.2 3B's Locus result with the documented command is 7/24. No other number match is
  false. O3 counts a fact added with `ao_kg_add` as a failure for "Remember this". Qwen2.5 1.5B's
  L7-related seed 2 passes with an invented `doc_path` and an empty result. Every transcript is
  here so the runs can be re-scored.
- **Both servers loaded.** "Search my notes" can reasonably go to either server; those runs are
  scored against the server the task was written for.
- **One runtime, one quantisation, no system prompt, English, CPU only.** LM Studio, Jan,
  Open WebUI and Ollama were not run. Front ends add their own system prompts and tool-call
  parsers, so their results can be better or worse. Ollama could not be installed on the test
  machine (its download hosts were not reachable from it).
- **Native mode was scripted, not clicked.** The `llama-server` runs used its `/tools` and
  `/v1/chat/completions` endpoints. The built-in chat page was not opened in a browser.
  `llama-server` prefixes tool names with the server name, so the prompts differ from client mode.
- **Timing** is the wall-clock time of a whole run: every model turn, starting the MCP server
  with `uvx`, the checks after the run and, for OMPA, seeding the vault.
- **Prompt tokens** in the tables are the first request of a run: the tool list plus a one-line
  question.
- **The unreleased experiment** (`P1`, `P2`) ran local patches that are not part of Locus 1.4.0 or
  OMPA 1.3.0. They are here as evidence for a fix, not as a description of a release.
- **Two discarded attempts.** A first pass at the matrix was thrown away before analysis because
  runs shared a working directory: one run indexed into `./.locus` and later runs read it. That
  is how the path default problem was noticed. A first native run was thrown away because the
  script replaced the store folders under a running `llama-server`, which keeps MCP servers
  alive after their first call, and later calls failed with an SQLite error; the published native
  runs start a fresh `llama-server` for each task.

## Re-running

```bash
python -m venv venv && venv/bin/pip install mcp==2.3.0
llama-server -m MODEL.gguf --jinja -c 8192 --port 8090 &
venv/bin/python run.py --model-label my-model --servers locus --out my-results.jsonl
venv/bin/python run.py --model-label my-model --servers ompa --pinned --out my-results.jsonl
venv/bin/python analyze.py my-results.jsonl
```

`uvx` (from uv) must be on the path; `run.py` starts both servers with it. `--pinned` turns on
the workaround and `--servers both` loads both servers. A run already in the output file is
skipped. For native mode use `native.sh`, which starts a fresh `llama-server` with
`--mcp-servers-config` for each task. It is a tidied copy of the driver that produced
`D-native-pinned.jsonl` and was not re-run in this form.

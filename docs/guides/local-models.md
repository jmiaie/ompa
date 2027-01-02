# Local models

OMPA's MCP server speaks stdio, so a local model can use it through a front end that starts stdio MCP servers. This page says what was tested, what was written from vendor documentation and not tested, and how small models did with the 8 core tools.

Measured 2026-12-11 with `ompa` 1.3.0 from PyPI. The test script, every transcript and the full method are in [`benchmarks/published/2026-12-11-local-models/`](https://github.com/jmiaie/ompa/blob/main/benchmarks/published/2026-12-11-local-models/README.md).

## Short version

- **On 1.3.0, start the server from inside the vault folder.** On 1.3.0 the tool list advertises `"."` as the `vault_path` default. Every model tested here, including the 7B one, sent that path back on many calls, and the `mcpo` bridge always does. With the README's command the server refuses those calls with `Invalid vault_path`. Release 1.3.1 fixes it. Details in [Known issue](#known-issue-in-130-the-vault_path-default).
- **Model size.** With that setup, Qwen2.5 3B passed 21 of 24 tasks, Llama 3.2 3B 18 of 24 and Qwen2.5 1.5B 17 of 24. The one 7B model tried (Qwen2.5 7B) passed 7 of 8; that is 8 runs with one seed, so it does not show that 7B is better than 3B here.
- **Context.** A first request with the 8 core tools is about 1,750 prompt tokens with Qwen2.5 and about 2,140 with Llama 3.2. Use a context length of 8,192 or more.
- **How you ask matters with small models.** "Remember this" rarely wrote a note; say "write a note: ...". If Locus is loaded too, name OMPA in the request.
- **What was tested.** llama.cpp's `llama-server` on CPU with four models (Qwen2.5 1.5B, 3B and 7B, Llama 3.2 3B, all Q4_K_M) and a vault of 5 notes and 3 seeded facts. Most runs used a test script acting as the MCP client; the `mcp.json` setup below, where `llama-server` loads OMPA itself, was run once with Qwen2.5 3B. The `mcpo` bridge was tested without a model. LM Studio, Jan, Open WebUI and Ollama were not run, and no front end was driven by hand.

## Known issue in 1.3.0: the `vault_path` default

Every core tool accepts an optional `vault_path`, and the tool list advertises `"."` as its default. That is not what the server does: when a call leaves `vault_path` out, the server uses `OMPA_VAULT_PATH`. When a call sends `"."`, the server reads it as its working directory and refuses it with `Invalid vault_path`, unless that directory is the configured vault.

Two things put that default into calls:

- **Models copy it.** With the command used for that measurement (`uvx --from ompa ompa-mcp` with `OMPA_VAULT_PATH` set, started from some other folder), Qwen2.5 3B sent `vault_path` in 10 of 24 runs, Llama 3.2 3B in 14 of 24 and Qwen2.5 1.5B in 15 of 24. The model had picked the right tool, the server refused the call, and the model then told the user to set `OMPA_VAULT_PATH`, which was already set. Qwen2.5 7B sent it in 6 of its 8 runs.
- **`mcpo` fills it in.** `mcpo` 0.0.22 adds schema defaults to every call. With the README's command, all four calls tried were refused with `Invalid vault_path`.

Nothing is written or changed by a refused call. The cost is that the model's request fails and its advice to the user is wrong.

**Workaround, tested:** start the server with the vault as its working directory. Then `"."` is the configured vault and the call goes through. The models send the path just as often; it then points at the right place.

To check a setup, ask for the vault status. An `Invalid vault_path` reply means the server's working directory is not the vault.

The workaround does not help when a model invents some other path. `"shared"`, `"vault"` and `"/path/to/vault"` were each seen; the server refuses them.

This page describes 1.3.0 as released. **Fixed in 1.3.1:** the core tool list no longer lists `vault_path`, and no tool advertises `"."` as its default. The argument is still accepted, and `--profile full` still lists it. No folder setup is needed with the fix. How each model did with it is in [After the fix](#after-the-fix-131). If `uvx` already downloaded 1.3.0, run the server once as `uvx --from ompa@latest ompa-mcp`, or pin a release from 1.3.1 on, such as `uvx --from ompa==1.6.0 ompa-mcp`; plain `uvx --from ompa` can keep using the copy it has.

## After the fix (1.3.1)

The same test was run again on `main` after the fix, with the README's command and no folder setup, on 2026-12-11 and 12. The method, every transcript and the test builds are in [`benchmarks/published/2026-12-12-after-the-fix/`](https://github.com/jmiaie/ompa/blob/main/benchmarks/published/2026-12-12-after-the-fix/README.md). Passed runs:

| Model | 1.3.0 with the folder workaround | 1.3.1 (fix on `main`) |
|---|---|---|
| Qwen2.5 7B | 7/8 | 7/8 |
| Qwen2.5 3B | 43/48 | 38/48 |
| Llama 3.2 3B | 18/24 | 17/24 |
| Qwen2.5 1.5B | 17/24 | 18/24 |

Rows with 48 runs used six seeds, rows with 24 runs three, and the 7B row one. Differences of 2 or 3 passes in 48 runs are about what changing the seed alone moves.

- **Use the default.** Start the server with the README's command; no folder setup is needed. No model sent `vault_path` in any of the 160 runs with the fix that loaded OMPA.
- **Qwen2.5 3B and "Remember this".** Most of its gap is the task "Remember this for later: ...": with the fix it stored a fact with `ao_kg_add` in every failed run instead of writing a note. Say "write a note: ..." instead.
- **Test builds that list `vault_path` again** got 40 of 48 (the server's own vault as the default) and 42 of 48 (the 1.3.0 list, with the folder workaround) with Qwen2.5 3B. Neither is in a release; the details are in the benchmark folder.

### Why there is no switch for the old tool list

Decided 2026-12-12 by the maintainer, after the measurements above. The question was whether to keep the 1.3.0 tool list, with `vault_path` and its `"."` default, for the cases where it did better.

- With the README's command (no folder setup), the fixed tool list did as well as or better than 1.3.0 for every model tried.
- 1.3.0 did better in one case on OMPA, and only with the folder workaround: Qwen2.5 3B got 43 of 48 runs that way against 38 of 48 with the fix. (On Locus the same was true for Llama 3.2 3B, 30 against 21, and a plainer status-tool description there brought it to 26.)
- A switch that restores the 1.3.0 list got 42 of 48 in a test build, but only with the folder workaround. Turned on without it, the server refuses calls with `Invalid vault_path` again, which is the bug the fix removed. A gain of about 4 runs in 48 is close to what changing the seed alone moves, and most of the gap is the "Remember this" task described above, so it did not justify a setting that can bring the bug back.

The test builds are kept as diffs in the benchmark folder, so the decision can be checked again with other models.

## Setup

You need [uv](https://docs.astral.sh/uv/) installed, so that `uvx` is on the path. Desktop apps do not always see your shell's path; LM Studio's release notes say `uvx` has to be on the system path. If a server fails to start, try the full path that `which uvx` prints. Running `uvx --from ompa@latest ompa --version` once in a terminal downloads OMPA ahead of time, so the first tool call does not wait on it.

The vault folder has to exist before the server can start from inside it:

```bash
mkdir -p /path/to/vault
```

Write full paths in config files; `~` is not expanded there. Tested on Linux x86_64 only. macOS should work the same way and was not tested. Windows has no `sh`; see the note under LM Studio.

### llama.cpp `llama-server` (tested)

`llama-server` can load stdio MCP servers itself. Its [README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) marks the option as experimental. Tested with llama.cpp commit `f5e6915`; older builds may not have `--mcp-servers-config`. Save this as `mcp.json`:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa", "ompa-mcp"],
      "env": { "OMPA_VAULT_PATH": "/path/to/vault" },
      "cwd": "/path/to/vault"
    }
  }
}
```

```bash
llama-server -m model.gguf --jinja -c 8192 --mcp-servers-config mcp.json
```

`llama-server` prefixes each tool with the server name, so the tools appear as `ompa_ao_search`, `ompa_ao_write` and so on. `--jinja` is the option for the model's own tool-call template; it is already on by default in the tested build.

What was tested: with exactly this config and Qwen2.5 3B, `llama-server` listed the 8 tools and all 8 tasks passed (one seed). The test called the same `/tools` and `/v1/chat/completions` endpoints the built-in chat page uses. The chat page was not opened in a browser, so where tools are switched on in that page was not checked. `llama-server` stops the MCP server after listing its tools and starts it again on the first tool call; it then stays running.

### LM Studio (from vendor documentation, not tested)

LM Studio has been able to load MCP servers since 0.3.17, local ones included. Its [documentation](https://lmstudio.ai/docs/app/mcp) (read 2026-12-11) says to open the **Program** tab in the right sidebar, choose **Install > Edit mcp.json**, and that the file "follows Cursor's `mcp.json` notation". That page prints only a remote (URL) example, so the block below is Cursor's shape for a local command, not a copy of an LM Studio example:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "sh",
      "args": ["-c", "cd '/path/to/vault' && exec uvx --from ompa@latest ompa-mcp"],
      "env": { "OMPA_VAULT_PATH": "/path/to/vault" }
    }
  }
}
```

The `cd` sets the working directory, because that documentation shows no `cwd` field. `exec` replaces the shell with the server, so the front end talks to the server directly. Keep the single quotes if the path has spaces. This command form was tested with a plain MCP client on Linux, not inside LM Studio.

On Windows, which was not tested, the equivalent is `"command": "cmd"` with `"args": ["/c", "cd /d C:\\path\\to\\vault && uvx --from ompa@latest ompa-mcp"]`.

LM Studio's documentation warns that MCP servers can "use excessive amounts of tokens" and "trigger frequent context overflows" with local models. See [Context](#context).

### Jan (from vendor documentation, not tested)

Jan has marked MCP support stable since v0.6.9. Its [documentation](https://docs.jan.ai/desktop/integrations/mcp-servers) (read 2026-12-11) says to open **Settings > MCP Servers > + Add MCP Server** and enter:

| Field | Value |
|---|---|
| Transport | `STDIO` |
| Command | `sh` |
| Args | two arguments: `-c` and `cd '/path/to/vault' && exec uvx --from ompa@latest ompa-mcp` |
| Env | `OMPA_VAULT_PATH` = `/path/to/vault` |

How Jan splits the Args field was not checked. If the server does not start, put the command in a two-line script and use the script as the command, with no arguments:

```sh
#!/bin/sh
cd '/path/to/vault' && exec uvx --from ompa@latest ompa-mcp
```

Jan's documentation also says to enable tool calling in the model's parameters for local models.

### Open WebUI through `mcpo` (bridge tested, Open WebUI not tested)

Open WebUI's built-in MCP support is for Streamable HTTP servers. For stdio servers its [documentation](https://docs.openwebui.com/features/tools/mcp) (read 2026-12-11) says to run them behind [`mcpo`](https://github.com/open-webui/mcpo) and add the `mcpo` URL as an OpenAPI connection, not an MCP one.

1. Start the bridge from inside the vault:

   ```bash
   cd /path/to/vault
   OMPA_VAULT_PATH=/path/to/vault uvx mcpo --port 8000 -- uvx --from ompa@latest ompa-mcp
   ```

2. In Open WebUI, open **Settings > Integrations**. In the **Tools** section, next to **Connectors**, click **+** and choose **OpenAPI**.
3. Enter the URL `http://127.0.0.1:8000`.

What was tested: `mcpo` 0.0.22 listed all 8 tools as HTTP endpoints. Started from inside the vault, `POST /ao_write`, `POST /ao_search` and `POST /ao_status` worked. Started from another folder with the README's command, the four calls tried all returned `Invalid vault_path`. The requests and replies are in the benchmark folder (`results/mcpo-check.txt`).

The bridge exposes `ao_write` and `ao_forget` over HTTP with no password. `mcpo` listens on 127.0.0.1 by default; add its `--api-key` option unless only you can reach that port. If Open WebUI runs in Docker, 127.0.0.1 is the container, not your machine; that case was not tested.

### Ollama (not tested; no MCP loading found in its documentation)

There is no tested path for Ollama on this page. Ollama serves models and supports tool calling through its API. Its documentation pages on [tool calling](https://docs.ollama.com/capabilities/tool-calling), the CLI and [context length](https://docs.ollama.com/context-length) (read 2026-12-11) do not mention loading MCP servers, so OMPA needs an MCP client in front of Ollama: Open WebUI with `mcpo` as above, or a client such as [`mcphost`](https://github.com/mark3labs/mcphost), whose README documents Ollama models and local MCP servers. Ollama could not be installed on the test machine, so none of this was tested.

Ollama's documentation gives a default context of 4,096 tokens on machines with less than 24 GiB of VRAM and recommends a much larger one for tools and agents (`OLLAMA_CONTEXT_LENGTH`). A first request with the OMPA tool list is over 40% of 4,096.

## Results

These tables come from a test script acting as the MCP client. Each cell shows passed runs out of total runs. A run is one user message with no system prompt, default `llama-server` sampling (temperature 0.8), context 8,192 and up to 6 model turns. It passes when the model called an accepted tool with arguments the server accepted and, where the task has one, the final reply contains the expected fact or the vault shows the expected change. Tasks and pass rules are in the [benchmark folder](https://github.com/jmiaie/ompa/blob/main/benchmarks/published/2026-12-11-local-models/README.md).

"README's command" in these tables is the command used for the measurement (`uvx --from ompa ompa-mcp` with `OMPA_VAULT_PATH` set, started from another folder). Current setup uses `uvx --from ompa@latest ompa-mcp`. "Setup on this page" is the working-directory workaround; the result files call it `pinned`. The two columns use the same seeds, so they differ only in what the server did with each call.

| Model | README's command | Setup on this page | Right tool on the first call | Median time per run |
|---|---|---|---|---|
| Qwen2.5 7B | not run | 7/8 (one seed) | 7/8 | 28.9 s |
| Qwen2.5 3B | 11/24 | 21/24 | 22/24 | 13.2 s |
| Llama 3.2 3B | 11/24 | 18/24 | 21/24 | 19.5 s |
| Qwen2.5 1.5B | 6/24 | 17/24 | 19/24 | 7.4 s |

The time is the median wall-clock time of a whole run on a 4 vCPU machine with no GPU, including starting the MCP server and seeding the test vault.

Per task, with the setup on this page:

| Task | Qwen2.5 7B | Qwen2.5 3B | Llama 3.2 3B | Qwen2.5 1.5B |
|---|---|---|---|---|
| Start a session (`ao_session_start`) | 1/1 | 3/3 | 3/3 | 3/3 |
| Vault status and note count (`ao_status`) | 1/1 | 3/3 | 0/3 | 3/3 |
| "Remember this for later: ..." (`ao_write`) | 0/1 | 1/3 | 0/3 | 0/3 |
| "Search my memory: which VPN client do we use?" | 1/1 | 3/3 | 3/3 | 2/3 |
| "What do my notes say was the root cause of ...?" | 1/1 | 3/3 | 3/3 | 1/3 |
| Add a fact (`ao_kg_add`) | 1/1 | 2/3 | 3/3 | 3/3 |
| Look up facts about a person (`ao_kg_query`) | 1/1 | 3/3 | 3/3 | 2/3 |
| Dry run of forgetting a person (`ao_forget`) | 1/1 | 3/3 | 3/3 | 3/3 |

### OMPA and Locus in the same chat

With both servers loaded (16 tools, about 3,830 prompt tokens on a first request with Qwen2.5), one seed each:

| Model | How the servers were loaded | Passed |
|---|---|---|
| Qwen2.5 3B | test script as MCP client | 12/16 |
| Qwen2.5 3B | `llama-server` loads both | 9/16 |
| Qwen2.5 7B | test script as MCP client | 12/16 |

Two things to expect:

- **"Search my notes" can go to either server.** In these runs, with both models, requests written for Locus went to OMPA's search tools. Those runs are scored as failures because the task was written for Locus, but it is a fair reading of the request. Name the product: "search my OMPA memory for ...".
- **A wrong tool can be a destructive one.** With Qwen2.5 3B, "Remember this for later: ..." called Locus's `locus_forget` with part of the sentence as a document name, instead of `ao_write`. Nothing matched, so nothing was removed, and the model still reported a removal.

At a context length of 4,096 with both servers loaded, the two tool lists leave almost no room: a single search result pushed the request to 4,228 tokens and `llama-server` refused it.

## Where small models struggle

From the transcripts, with the setup on this page. The per-task table above shows how often; this list shows how.

- **"Remember this" does not reach `ao_write`.** Qwen2.5 3B and 7B stored the sentence as a knowledge-graph fact with `ao_kg_add` instead of writing a note. Llama 3.2 3B and Qwen2.5 1.5B mostly called `ao_session_start` or `ao_status` and stopped. The pass rule asks for a note, so the fact-only outcome counts as a failure here; you may see it differently. Saying "write a note: ..." is the safer wording.
- **Facts with the wrong shape.** Asked to add "Mira leads the Harbor project", Qwen2.5 3B in 1 of 3 runs put the whole phrase in the predicate and left the object empty. The server accepted the empty object.
- **A reply that restates the result.** Llama 3.2 3B called `ao_status` correctly in all three runs and then described the JSON instead of saying how many notes there are.
- **No tool call.** Qwen2.5 1.5B answered without a tool in 3 of 24 runs.
- **Invented arguments.** All three smaller models filled `principal` with guesses such as `"admin"`, `"user"`, an empty string or the literal `"$OMPA_PRINCIPAL"`. The calls still went through in this test, which had no access-control file.
- **Malformed tool calls.** Not seen with this setup. With the README's command, Llama 3.2 3B produced a tool call that `llama-server` rejected (HTTP 500) in 1 of 24 runs.

## Context

- **Tool list size.** A first request with the 8 core tools: 1,754 prompt tokens with Qwen2.5's template and 2,143 with Llama 3.2's, of which the one-line question is a few tokens. The `full` profile (28 tools) was not measured with a local model; expect it to need more context.
- **Results carry citations.** Each `ao_search` hit includes a citation block (path, line range, hash, dates), which is useful and also costs tokens. `ao_retrieve` caps what it returns (3 hits, 4,000 characters in total by default).

## Python frameworks instead of MCP

The LangChain, LlamaIndex and OpenAI Agents SDK adapters in [Framework Integrations](integrations.md) work with any chat model those frameworks support, including a local OpenAI-compatible server. Tested once: the LangChain `OmpaRetriever` in an LCEL chain, with `ChatOpenAI(base_url="http://127.0.0.1:8090/v1")` pointed at `llama-server` and Qwen2.5 3B, answered that the VPN client is Tailgate from two test notes. In this path your code calls the retriever, the model does not choose a tool, so the tool-calling problems above do not apply. The LlamaIndex and OpenAI Agents adapters were not tested with a local model.

## Limits of this test

- **Small and narrow.** One vault (5 notes, 3 seeded facts) and 8 tasks, one per core tool, 3 seeds each, one seed for the 7B model. A difference of two or three runs is noise. This shows whether a model can drive the tools, not memory quality. Memory quality is in [Benchmarks](../benchmarks.md).
- **Keyword search only.** That is the default install. The `semantic` and `semantic-lite` extras were not part of this test.
- **Model choice.** These are small instruct models with tool-call templates that fit a 15 GB, CPU-only machine. They are not the newest, and newer or larger models were not tested and may do better. Sampling was the `llama-server` default (temperature 0.8); a lower temperature may do better on tool calling and was not tested.
- **One runtime.** llama.cpp at commit `f5e6915` on Linux x86_64, Q4_K_M files, no system prompt, English only. LM Studio, Jan, Open WebUI and Ollama were not run. Their tool-call parsing and default prompts differ, so results there can be better or worse. A GPU or Apple Silicon machine should be much faster; that was not measured.
- **Simple pass rules.** They are string and call checks written before the runs. A few passes and failures are debatable, and every transcript is published so they can be re-scored.

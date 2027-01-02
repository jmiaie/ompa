# Publishing the OMPA browser demo

This folder is a complete Hugging Face Space: `README.md` (the Space card and its settings), `app.py` and `requirements.txt`. Nothing in the repository publishes it. Publishing is a manual step.

## What it needs

- A Hugging Face account. The free CPU tier (`cpu-basic`) is enough: no model is loaded, and search is keyword-only.
- No secrets, no tokens, no persistent storage. Sandboxes live on the Space's temporary disk and are meant to disappear.
- Gradio's `mcp` extra, which `requirements.txt` installs, for the MCP server.

## How visitors are kept apart

OMPA is a memory store, so a shared vault would let one visitor read what another typed. The app avoids that this way:

- Each browser session gets its own vault folder under the system temp directory. The folder name is a random id made on the server; no visitor input is ever used in a path.
- The handle to that folder lives in the visitor's own session state. No handler takes a folder name from the page.
- A sandbox is deleted at once when the visitor presses Reset, and otherwise about 30 minutes after its last use: a background sweep runs every 5 minutes and removes any sandbox idle for 30 minutes, so the wait can reach about 35 minutes. Closing the tab does not delete it sooner; Gradio drops a closed tab's state about an hour later, and the sweep gets there first. Every sandbox is removed when the app starts.
- A visitor who comes back to an expired sandbox gets a fresh one and a line saying so.
- Limits per sandbox: 20 changes (notes, facts and erasures) and 600 characters per note or query. A name to forget needs at least three letters or digits.
- At most 60 sandboxes exist at once, and at most 45 of them belong to agents, so a burst of MCP calls leaves 15 slots for people using the page. When a cap is reached, a new sandbox takes the place of one that has been idle for 5 minutes or more. If none has, the caller sees "The demo is full right now" and no sandbox that was used in the last 5 minutes is removed.
- One visitor holds at most 5 sandboxes at once, browser and MCP together. Starting a sixth removes that visitor's own oldest one, so one caller cannot take every slot. A visitor is told apart by a salted hash, never the address, and the salt is new at every start. The address is the last public one in `X-Forwarded-For` (then the socket peer); a caller cannot change the result by putting other addresses first, and internal hops are skipped. IPv6 addresses in the same /64 count as one visitor. When that chain has no public address, the app also checks `CF-Connecting-IP`, `True-Client-IP`, `X-Real-IP`, the `Forwarded` header, and the `ip` claim of Hugging Face's `X-IP-Token` (or its `uuid` / `user` claim when the token has no public address). A page call with none of those is keyed by its Gradio session. On a Space (`SPACE_ID` is set), a call that still has no identity shares one key, so the cap stays on. A local run with no public address and no session has no per-visitor key. `OMPA_DEMO_PER_VISITOR` changes the number; 0 turns it off. People behind one shared address share the 5.
- The whole server starts at most 20 new sandboxes per minute (`OMPA_DEMO_CREATE_RATE`; 0 turns it off). Each visitor and each browser session is limited to 30 requests per minute (`OMPA_DEMO_CALL_RATE`) on the page and the MCP tools, and the upload, queue-join and MCP HTTP routes have the same limit (`OMPA_DEMO_HTTP_RATE`) so one script cannot sit in the queue. Gradio's MCP client then posts `queue/join` to itself from loopback with `x-gradio-user: mcp`; that hop is not counted again. The header is ignored unless the socket peer is loopback (`127.0.0.1` or `::1`), so a visitor cannot send it to skip the limit.
- The page has no file input. `launch(max_file_size="1b")` refuses a larger upload, and Gradio deletes temp files every 5 minutes once they are 30 minutes old (`delete_cache`).
- Text a visitor typed is shown back with Markdown and HTML characters escaped, so it cannot add links, images or markup to the page.
- The buttons are not offered as API endpoints (`api_visibility="private"`). At most 32 requests wait in the queue, and two run at a time per handler (`concurrency_limit=2`).
- The page still says not to type anything private. It is a public server, and a banner is not a control.

## How agents are kept apart (MCP)

`app.launch(..., mcp_server=True)` makes the Space an MCP server at `https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/` (streamable HTTP; Gradio also serves SSE at `/gradio_api/mcp/sse`). Gradio turns every public endpoint into a tool, so the page's buttons stay private and the only public endpoints are the ten functions given to `gr.api`: `start_sandbox`, `remember`, `search_memory`, `add_fact`, `query_facts`, `verify_audit`, `simulate_tamper`, `forget`, `read_vault` and `delete_sandbox`. On the Space Gradio prefixes their names with the Space name (`ompa_demo_start_sandbox` and so on). They return JSON and refuse bad input with an error the agent can read.

- Gradio runs its MCP server without sessions, so `gr.State` is not kept between tool calls. `start_sandbox` therefore makes a sandbox in the same way as the page and returns its id, a random 128-bit hex value made on the server. Every other tool takes that id.
- A tool accepts only an id of exactly 32 lowercase hex characters and opens only `BASE/sandbox-<id>` when that folder exists. It never creates a sandbox from an id, so an unknown or expired id is refused with a message to call `start_sandbox`. The id is the only key: anyone who holds it can use that sandbox, as with a browser tab.
- MCP sandboxes use the same 30-minute sweep, the same 60-sandbox cap (45 of them for agents) and the same limits as browser sandboxes (20 changes, 600 characters), plus the per-minute limits above. The change count of an MCP sandbox is kept in memory; a restart deletes every sandbox anyway.
- Calls on one sandbox run one at a time. `delete_sandbox` removes a sandbox at once.
- No tool takes a file path. `remember` writes to `work/notes/agent-note-NN.md`, and `read_vault` reads only the notes under the sandbox's `work`, `org` and `brain` folders.

Why: the maintainer asked on 2026-12-12 for a way to let any agent try OMPA without installing it. Two ways were weighed: turning on Gradio's built-in MCP server in the existing free Space, or running the full server over HTTP on a host of its own with a sign-in key. The first was chosen because it is free and needs no new host. OMPA writes, so each agent must get its own throwaway vault. Gradio runs its MCP server without sessions, so the browser's `gr.State` cannot keep agents apart; instead `start_sandbox` returns a random 128-bit id that the agent passes to every other tool, and a tool never opens a folder that id does not name. MCP sandboxes share the browser's limits, sweep and cap, so the free Space cannot be filled by agents any faster than by browsers. The page's buttons stay private.

Limits: the free Space sleeps when idle, so the first call after a quiet spell waits for it to wake, and waking deletes every sandbox. Calls go through the page's queue (32 waiting at most, 2 running at a time per tool). There is no sign-in. One caller holds at most 5 sandboxes (see above), so one agent calling `start_sandbox` in a loop only replaces its own.

## Steps

1. Create a Space named for example `ompa-demo`, SDK Gradio, hardware CPU basic. Create it private first if you want to look before others can.
2. Upload the three files `README.md`, `app.py` and `requirements.txt` from this folder to the root of the Space. `DEPLOY.md` is not needed there.
3. Wait for the build. The Space installs OMPA from the line in `requirements.txt`.
4. Open the Space in two different browsers. Add a note in one and search for it in the other: the second must not find it. Then walk the four tabs and compare with `docs/guides/demo.md`.
5. When it looks right, switch the Space to public and add its link to the README.

## Run it locally

```bash
cd space
pip install "gradio[mcp]==6.33.0" -r requirements.txt   # or: pip install "gradio[mcp]==6.33.0" -e ..  from a checkout
python app.py                                      # http://127.0.0.1:7860, MCP at /gradio_api/mcp/
pytest ../tests/test_space.py                      # the page's handlers, without a server
```

`OMPA_DEMO_DIR` moves the sandboxes to another folder. The app deletes every `sandbox-*` folder in it at startup, so point it at a folder used for nothing else.

## Updating a published Space

Upload the changed files to the Space again; it rebuilds by itself. A rebuild after a change to `app.py` alone may keep the OMPA it installed before. To make the Space install a newer OMPA, raise the release in `requirements.txt` (`ompa==<version>`) and upload it; the release must be on PyPI first, or the build fails. To show code that is not released yet, use `ompa @ git+https://github.com/jmiaie/ompa@<commit you tested>` in the Space's copy of that file only. Either way the line says which code the Space runs. To go back, restore the earlier files from the Space's own history (a Space is a git repository). A rebuild or restart removes every visitor's sandbox.

Keep a note here of where the Space lives and what it runs:

- Published at: https://huggingface.co/spaces/jmiaie/ompa-demo (public since 2026-12-12 UTC, free CPU basic hardware)
- What is live: the Space's Files tab shows its `app.py` and its `requirements.txt`. First deployed 2026-12-11 UTC.

## If the page comes up blank

A Space sets `GRADIO_SSR_MODE=true`, which makes Gradio render the page on the server. With Gradio 6.33.0 the Space then showed "Running" with an empty page (only an unstyled footer). `app.py` therefore calls `app.launch(ssr_mode=False)`. Keep that argument unless you have seen the page work on a Space with server-side rendering on.

## Raising the Gradio version

Change `sdk_version` in `README.md` and the version in the `space` job of `.github/workflows/ci.yml`, install that version locally, run `pytest tests/test_space.py`, click through the page in two browsers, then upload. The page relies on Gradio keeping `gr.State` on the server per session; check that first when a major version changes.

## Keeping it working

- `requirements.txt` pins a release (`ompa==1.6.1`; `ompa.demo` arrived in 1.3.1, 1.4.0 adds the demo's fix for forgetting a subject that only facts mention, 1.4.1 caps uploads and requests, 1.5.0 merges inline frontmatter and adds delete by tag, 1.6.0 adds read-only mode, and 1.6.1 syncs the public descriptions). The first deployment, on 2026-12-11, installed OMPA from the `main` branch because that release was not out yet; the Space may keep running that copy until this folder's `requirements.txt` is uploaded to it. Upload it only after the pinned release is on PyPI. `tests/test_demo.py` fails if `README.md`, `app.py` or `requirements.txt` here goes back to installing from GitHub.
- `sdk_version` in `README.md` pins Gradio (6.33.0, the version this was tested with). Raise it on purpose, not by accident.
- `python_version` is set to 3.12; Spaces default to 3.10, which OMPA also supports.
- The steps are the functions of `ompa.demo`, which `tests/test_demo.py` checks in CI. `tests/test_space.py` checks this page's handlers, including that two sessions get separate sandboxes, that visitor text is shown inert and that the sweep never removes a sandbox in use. It needs Gradio, so the main test jobs skip it and the `space` job in CI runs it.
- A free Space sleeps after a period without visitors and takes a short while to wake. Sandboxes do not survive that, by design.

## What was and was not tested

### Per-visitor limit and other fixes after review (2026-12-12)

Why: an independent review of the sandbox code before merging found no way to reach another visitor's data, but found that one caller could take all 150 slots in about 5 seconds (by calling `start_sandbox` in a loop, or a page button's endpoint directly), so the page told everyone else it was full. The maintainer asked for a fix on 2026-12-12. Changes:

- The per-visitor limit above. Removing a visitor's own oldest sandbox was chosen over refusing a sixth, so a visitor who reloads the page or restarts an agent is never locked out by their own earlier sandboxes.
- Yes/no options are read strictly. MCP checks types, but a plain HTTP call could send the text "false", which Python treats as true: `forget` with `confirm` "false" erased instead of doing a dry run. Now only `true` (or the text "true") is yes, for `confirm`, `undo` and `supersede`.
- The cleanup no longer removes a sandbox while a tool call runs in it, and reads its age again just before removing it. Listing sandboxes skips a folder removed meanwhile, and the tables of change counts are tidied under the lock.
- Forget also counts the facts that name the subject. OMPA's dry run counts files only, so a name added only with `add_fact` used to read as "nothing matches" and its facts stayed. A code review on the PR found it.
- The page's buttons are private, so they are not listed and are not MCP tools. A client that copies what the page sends can still call them, as with any Gradio page; they make sandboxes under the same limits.

Tested on a development machine: `tests/test_space.py` (18 passed, including the limit, a forged header, the yes/no options and the cleanup); the 30 MCP checks; and 7 checks over MCP and plain HTTP with `X-Forwarded-For` set: one address keeps only its newest 5, a forged first entry counts to the real address, another address is untouched, a local call has no limit, `confirm` "false" is a dry run, `undo` "false" edits, and 8 direct calls to a button's endpoint hold at most 5 sandboxes. The Forget tab's two buttons were small lambdas that did not receive the request, so calling their endpoints directly made sandboxes counted to no one; they are now named functions that pass it on, and 8 direct calls each to the dry-run and Reset endpoints also held 5.

Review of the same limit in the Locus demo, 2026-12-12 (Copilot): two gaps that this page shared, both fixed. (1) A visitor's sandbox could be replaced by their next start while a page call was still running in it, because page calls take no lock (agent calls do); the call then failed. (2) When all five of a visitor's sandboxes were busy, none could be replaced and a sixth was made anyway, past the limit. Now a visitor's own sandbox used in the last 30 seconds (`OMPA_DEMO_OWN_GRACE`) is never replaced, a new one counts as just used, and when none of the five can make room the sixth is refused with a message that says why. A grace period was chosen over making page calls take the sandbox lock because it needs no change to the handlers. Tested: `tests/test_space.py` (21 passed), including a sixth start refused from an agent, the page and Reset while all five were just used, and the oldest replaced after the grace unless a call holds it.

Tested on a development machine on 2026-12-11 with Gradio 6.33.0: the page starts; every handler returns the expected results; and two clients connected to the running server got separate sandboxes (a note written by one was not found by the other). On the Space on 2026-12-11: the build ran, the page loaded in a desktop browser and the sample search returned the decision note with its line and a matching audit check. On the public Space on 2026-12-12, without a sign-in: a note added on tab 1 was found by a search; tabs 2, 3 and 4 gave the results that `docs/guides/demo.md` describes; a second visit after an erasure got a fresh sandbox in which the erased name was still present; and at 500 pixels wide the page reflowed and the tabs that did not fit moved behind a button at the end of the tab row. Not tested: two visitors at the same moment on the Space itself, a real phone, behavior under many simultaneous visitors, and whether the free tier's memory and disk hold 150 sandboxes at once (each is a few small files and an SQLite database).

MCP server, 2026-12-12. On a development machine with Gradio 6.33.0 and `mcp` 1.30.0, two separate MCP client sessions (the `mcp` Python SDK over streamable HTTP) passed 30 of 30 checks: ten tools listed; each session got its own sandbox; a note one wrote was not found or visible in the other; ids that are malformed, unknown, padded or path-like were refused; the four examples ran through the tools; the 21st change was refused; a deleted sandbox's id was refused. Searches took about 0.07 s. On the public Space: the build ran, Hugging Face's MCP server listed `ompa_demo_remember` with `sandbox_id` and `text` from the live endpoint, and in a browser the sample search on tab 1 still returned the decision note at line 9 with a matching audit check. Not tested: tool calls against the live Space from an outside MCP client (the test machine could not reach `*.hf.space`), cold-start time, and many agents at once.

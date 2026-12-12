# Local models after the path-default fix (2026-12-11 and 12)

A follow-up to [2026-12-11-local-models](../2026-12-11-local-models/README.md). It asks two questions:

1. With the path-default fix on `main` (Locus PR 43, OMPA PR 46), do small local models still do as well as 1.4.0 / 1.3.0 did with the folder workaround?
2. Where they do worse, what brings it back?

Same harness, tasks, fixture notes, pass rules, llama.cpp build and models as the 2026-12-11 test. Every run starts from a fresh store or vault and an empty working directory. CPU only, context 8,192, no system prompt, llama-server's default sampling with a fixed seed per run.

## Short answer

- The fix did not make anything worse with the README's command. Without the folder workaround, 1.4.0 and 1.3.0 did worse than `main` for every model and server tried.
- Against 1.4.0 / 1.3.0 **with** the folder workaround, `main` did worse in two places, over six seeds: Llama 3.2 3B on Locus (21 of 48 against 30 of 48) and Qwen2.5 3B on OMPA (38 of 48 against 43 of 48). Elsewhere it was level or better.
- Llama 3.2 3B on Locus: the status tool's description never said it counts documents, and once `store_path` was gone the model stopped picking it (0 of 6 on "how many documents"). A plain description brought that back (5 of 6) and the total to 26 of 48.
- Listing the path argument again, with the server's own store or vault as its default, gave 28 of 48 and 40 of 48, with no folder workaround and no stray folders. Built into the Locus code together with the new status description, it gave 25 of 48, no better than the description alone (26). The old listing with the folder workaround on the current code gave 29 of 48 and 42 of 48.
- Differences of 2 or 3 passes in 48 runs are close to what changing the seed alone moves. None of the listings tried was clearly better than the new default, so only the status description went into Locus.

## Setups

| Name | What the server lists | How it was started |
|---|---|---|
| 1.4.0 / 1.3.0, README command | released listing (`store_path` default `".locus"`, `vault_path` default `"."`) | README command, from another folder |
| 1.4.0 / 1.3.0, folder workaround | released listing | started from the store's folder / inside the vault |
| main after the fix | core profile does not list the path argument | README command, from another folder |
| D | as main, plus a plain `locus_status` description (`variants/locus-D-status-description.diff`) | README command |
| C+D | D, and `locus_status` keeps `store_path` listed with no default (`variants/locus-C-keep-store-path-on-status.diff`) | README command |
| E | D, and `locus_status` lists an optional `brief` flag that does nothing (`variants/locus-E-status-brief-argument.diff`) | README command |
| opt-in A | current code, listing exactly as the releases (`variants/*-A-legacy-listing.diff`, checked byte for byte against 1.4.0 and 1.3.0) | folder workaround |
| opt-in B | current code, path argument listed with the server's own store or vault (absolute) as its default (`variants/*-B-*.diff`) | README command |
| D + opt-in B | D, with opt-in B built in as a `--list-store-path` option (not merged) | README command, `LOCUS_MCP_LIST_STORE_PATH=1` |

The variant diffs are against `main` at the commits in `results/F-builds.txt`. They are test builds, not part of a release.

## Results

Run `python compare.py` for every count. Passed runs out of runs, each server loaded alone:

| Model | Server | 1.4.0 / 1.3.0, README command | 1.4.0 / 1.3.0, workaround | main after the fix | other setups |
|---|---|---|---|---|---|
| Qwen2.5 7B | Locus | not run | 7/8 | 7/8 | |
| Qwen2.5 7B | OMPA | not run | 7/8 | 7/8 | |
| Qwen2.5 3B | Locus | 7/24 | 15/24 | 19/24 | D 18/24 |
| Qwen2.5 3B | OMPA | 11/24 | 43/48 | 38/48 | opt-in A 42/48, opt-in B 40/48 |
| Llama 3.2 3B | Locus | 8/24 | 30/48 | 21/48 | D 26/48, E 25/48, opt-in A 29/48, opt-in B 28/48, D + opt-in B 25/48 |
| Llama 3.2 3B | OMPA | 11/24 | 18/24 | 17/24 | |
| Qwen2.5 1.5B | Locus | 4/24 | 7/24 | 6/24 | D 7/24 |
| Qwen2.5 1.5B | OMPA | 6/24 | 17/24 | 18/24 | |

Rows with 48 runs used seeds 1 to 6, rows with 24 runs seeds 1 to 3, and the 7B rows seed 1. On `main` no model sent `store_path` or `vault_path` in any of the 272 runs in `F-fixed-documented.jsonl`, `Y-fix.jsonl`, `G-fixed-both-documented.jsonl` and `H-fixed-native-documented.jsonl`.

Both servers loaded together (`G-fixed-both-documented.jsonl`, seed 1): Qwen2.5 7B 12 of 16 and Qwen2.5 3B 11 of 16, against 12 and 12 with the workaround on the releases. llama-server loading the servers itself with no `cwd` key (`H-fixed-native-documented.jsonl`, Qwen2.5 3B, seed 1): Locus 6 of 8, OMPA 6 of 8, both 11 of 16, against 6, 8 and 9 with the workaround on the releases. No run left anything in the folder llama-server was started from.

## Findings

**The status question on Locus.** Asked "How many documents are in my Locus index right now?", Llama 3.2 3B called `locus_status` in 5 of 6 runs on 1.4.0 with the workaround and in 0 of 6 on `main` (it called `locus_inspect` and then said no tool gives the count). The 1.4.0 description was "Full status: corpus, KG, bulletin, budget, resolver." With "Status of the store: how many documents and chunks are indexed, ..." it called `locus_status` in all of 15 runs (`X-status-variant-d.jsonl`, `Y-variant-d.jsonl`). Keeping only `store_path` listed on that tool (C+D) also worked, but Llama then filled it in: with `""` 7 times, once with "path to your locus store" and 3 times with the notes folder, which Locus opens as a store. So a path argument is the wrong way to give the tool something to fill in.

**A llama.cpp error on the index task.** With Llama 3.2 3B, llama-server sometimes failed the request with "Unexpected empty grammar stack after accepting piece" (HTTP 500) before any tool ran: 2 of 6 index runs on `main`, 3 of 6 with D, 2 of 6 with E, 1 of 48 runs with opt-in B, and never with the released listing (120 runs) or with C+D (12 runs). E gave the status tool an argument and still hit it, so an empty argument list is not the whole cause. The cause was not found; it looks like an issue in llama.cpp's grammar for this model's tool calls.

**"Remember this" on OMPA.** The largest part of Qwen2.5 3B's gap on OMPA is task O3 ("Remember this for later: ..."): 2 of 6 with the released listing, 0 of 6 on `main` and with opt-in B. On `main` every failed run stored a fact with `ao_kg_add` instead of writing a note. The local models page already advises "write a note: ...".

**Listing a real path invites made-up ones.** With opt-in B on OMPA, Qwen2.5 3B twice filled in `shared_vault_path` and `personal_vault_path` with folders it made up next to the listed vault path. The server refused both calls (`Invalid vault_path`), as it refuses any folder it was not configured with, so nothing was written outside the vault, but the note was not written either.

## Not tested

LM Studio, Jan, Open WebUI and Ollama; Qwen2.5 7B with D or either opt-in; the opt-ins on the other models.

## Files

- `results/F-fixed-documented.jsonl`, `G-fixed-both-documented.jsonl`, `H-fixed-native-documented.jsonl`: `main` after the fix, seeds 1 to 3 (7B: 1).
- `results/Y-fix.jsonl`, `Y-released-workaround.jsonl`: seeds 4 to 6 for the two cases where the releases led.
- `results/X-status-*.jsonl`: the status question alone, Llama 3.2 3B, seeds 1 to 9.
- `results/Y-variant-*.jsonl`, `Y-optin-*.jsonl`, `Y-branch-optin.jsonl` (D + opt-in B), `Y-fix-workaround.jsonl` (the fix with the folder workaround, which changes nothing once the path is not listed).
- `variants/`: the test builds as diffs.
- `compare.py`: the counts above.

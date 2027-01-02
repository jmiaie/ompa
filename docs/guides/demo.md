# Demo: four worked examples

`ompa demo` builds a throwaway vault next to you and plays an agent that works with a made-up team. It writes five memories, then shows four things OMPA does with them and the command behind each one, so you can run it again with your own words. The same examples run in a browser at the [OMPA demo on Hugging Face](https://huggingface.co/spaces/jmiaie/ompa-demo).

Nothing leaves your machine and no model is called. The demo writes only inside the folder it creates (`./ompa-demo` unless you pass `--dir`). It never touches another vault.

The blocks below show the demo's own output. It prints a shorter view than the commands do, and it adds details that only the Python API and the MCP tools return, such as the line a search result is on. Run a command yourself to see its full output.

## Run it

```bash
ompa demo                  # creates ./ompa-demo and prints the walkthrough
ompa demo --dir ~/try      # use another folder
ompa demo --reset          # rebuild the folder from an earlier run (deletes the notes in it)
```

The `demo` command arrived in release 1.3.1. With [uv](https://docs.astral.sh/uv/) it runs with nothing installed:

```bash
uvx ompa@latest demo
```

`@latest` makes `uvx` fetch the newest release. Plain `uvx ompa demo` reuses a copy of OMPA that `uvx` downloaded earlier, and a copy older than 1.3.1 answers `No such command 'demo'`.

The examples change the vault, so a second run needs `--reset`, which rebuilds the folder and deletes everything the vault holds, including notes you added and the audit log. Keep the demo folder for trying things out, not as a vault an agent keeps using. The demo refuses a folder it did not create, and it refuses to rebuild a folder that holds anything besides the vault.

## The sample memories

Five short notes about Lanternfish, a made-up company that runs a bike rental booking app: two decisions, one incident, one preference and one support case. Every person, date and number in them is invented. The text was written for this demo and is under the repository's MIT license. It lives in `MEMORIES` in [`ompa/demo.py`](https://github.com/jmiaie/ompa/blob/main/ompa/demo.py).

Five notes show how OMPA behaves. They are not evidence about recall on your data; for that see [Benchmarks](../benchmarks.md).

## 1. Remember a decision now, find it in a later session, with a citation

Session one wrote the decision with `ao.write(...)`. The demo then opens the vault again, as a later session would, and asks:

```bash
ompa search "what did we decide about background jobs?" --vault-path ompa-demo
```

```
[1] work/decisions/background-jobs.md, line 9   (keyword match)
    We decided to run background jobs in Postgres instead of a separate queue server. The
    queue server lost jobs twice during restarts, and a job should commit in the same
    transaction as the booking it belongs to.
    note date 2026-03-02, recorded 2026-12-11T19:35:53Z by demo-agent
    sha256 d5d3908059ab5b9e...  matches the audit log: True
```

What to notice: the answer is the stored text, word for word, with the file and line it is on. `recorded` and `by` come from the audit log, OMPA's record of every change to the vault. No model wrote or summarized anything. The recorded time will differ on your run. The line, the fingerprint and the audit check come from the result's citation (`result.citation` in Python, or the `ao_search` MCP tool); the `ompa search` command prints a table of paths and excerpts.

## 2. Keep facts that change over time

```python
ao.kg_add("Checkout", "owned_by", "Sam Okafor", valid_from="2026-03-03")
ao.kg_add("Checkout", "owned_by", "Leo Brandt", valid_from="2026-09-01", supersede=True)
```

```bash
ompa kg-query Checkout --as-of 2026-06-01 --vault-path ompa-demo   # Sam Okafor
ompa kg-query Checkout --vault-path ompa-demo                      # Leo Brandt
```

What to notice: a new value closes the old one instead of overwriting it, so "who owned this in June?" still has an answer. `supersede=True` is what closes the old value; without it both stay current. `kg-query` prints the fact; `ompa kg-timeline Checkout --vault-path ompa-demo` lists both with their start dates.

## 3. Notice when a memory was changed behind the agent's back

The demo edits `work/decisions/background-jobs.md` directly on disk, the way a person or another program could, and reverses what the decision says. Then:

```bash
ompa audit verify --vault-path ompa-demo
```

```
chain: OK, 33 entries
drift: changed outside OMPA: work/decisions/background-jobs.md
```

A search for the decision now returns the edited text with `matches_audit: False` in its citation, so an agent reading it can tell the note is not what was recorded. The demo then puts the note back.

What to notice: the audit log holds a fingerprint of every note OMPA wrote, not its text. It can tell you that a note changed, not what it said before. "chain OK" means the log itself was not altered (each entry carries a hash of the one before it); the changed note is reported separately, as drift. The command's own first line also reads `OK` in this case, followed by a `drift` line, and it exits with status 0.

## 4. Forget a person on request

A customer in the sample memories asked for their data to be deleted.

```bash
ompa forget "Jordan Avery" --dry-run --vault-path ompa-demo   # what would change
ompa forget "Jordan Avery" --yes --vault-path ompa-demo
```

```
work/support/double-charge.md now reads:
    Customer [REDACTED] was charged twice for one booking on 14 February. The refund went out
    the same day. [REDACTED] then asked us to delete their data.
0 results (before: 1)
audit log: tombstone at entry 34, chain OK with 39 entries
```

What to notice: mentions are replaced with `[REDACTED]`, search no longer finds the name, and the audit log keeps a tombstone: an entry that records that an erasure happened, without holding the name. `forget` returns a receipt with a one-time value that lets the requester later show which name a tombstone covers; the demo does not keep it. Without `--yes` the command shows the plan and asks before erasing. Matching is by whole words: "Avery Jordan" would not match.

## What this demo does not show

- Search in this demo is keyword search (BM25). It matches words, not meanings: "task scheduler" does not find the note about background jobs. The optional [semantic extras](semantic-lite.md) add local embeddings on top.
- OMPA stores what it is given. Deciding what is worth remembering is the agent's job.
- The audit log detects changes; it does not prevent them. Someone who can rewrite the whole log can hide a change unless you sign the log or keep a copy of its head somewhere else. See [Audit memory](../AUDIT.md).
- Forget removes the names you give it from this vault. It does not reach backups, other copies, or spellings you did not list.
- The demo uses one vault and one agent. Dual vaults, access control, retention rules and legal holds are not part of it.

## Your turn

1. Search the demo vault: `ompa search "why was checkout down?" --vault-path ompa-demo`
2. Write a memory of your own and search for it: `ompa write-note "We chose weekly releases on Tuesdays." --file-path work/decisions/release-day.md --vault-path ompa-demo`
3. Look at the latest entries of the audit log: `ompa audit log --last 8 --vault-path ompa-demo`. The `note.write` and `forget` rows are the ones to read.
4. Open a note in `ompa-demo/work/` in any editor, change a word, and run `ompa audit verify --vault-path ompa-demo` to see it reported.
5. Give the vault to your agent over MCP. Claude Code: `claude mcp add ompa-demo --env OMPA_VAULT_PATH=/absolute/path/to/ompa-demo -- uvx --from ompa@latest ompa-mcp`. Tell it "Remember that Dana wants pricing changes in writing first." In a new session ask "What does Dana want before a pricing meeting, and where is that written?"

When you are done, delete the `ompa-demo` folder. Running `ompa demo --reset` also removes anything you added to it.

## For maintainers

Each example is a function in `ompa/demo.py` (`recall`, `facts_over_time`, `tamper_check`, `forget_person`) that returns data. The terminal demo prints that data, and `tests/test_demo.py` checks it on every run, including that the erased name is in no file of the vault afterwards and that every command the demo prints runs.

The install lines in this page, the README and `space/` name the released package (`uvx ompa@latest demo`, and `ompa==<version>` in `space/requirements.txt`). `tests/test_demo.py` fails if one of them, or `docs/api/cli.md`, goes back to installing from GitHub.

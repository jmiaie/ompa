# Setup in detail

The longer walkthrough behind the README quick start: install, vault, a session, the Python API and the opt-in ranking switches with their measured effect. Moved here from the README. Back to the [README](https://github.com/jmiaie/ompa/blob/main/README.md).

The [quick start](https://github.com/jmiaie/ompa/blob/main/README.md#quick-start) writes one note and searches it. The same install, with the CLI and the rest of the Python API:

### 1. Install

Pick one installer. `uv tool install` isolates the CLI, so a later `pip install` does not add extras to that `ompa`.

```bash
uv tool install --upgrade ompa                  # CLI on PATH; keyword search
uv tool install --upgrade "ompa[semantic-lite]" # same CLI, hybrid search without PyTorch
pip install -U ompa                             # current Python environment; keyword search
pip install -U "ompa[all]"                      # current Python environment; hybrid search plus tiktoken
uvx ompa@latest --version                       # newest CLI with nothing installed
```

### 2. Initialize a vault

```bash
ompa init              # Create vault structure
ompa status            # Verify everything looks good
```

### 3. Use in a session

```bash
ompa session-start                              # ~2K token context injection
ompa classify "We decided to go with Postgres"  # Routes to right folder automatically
ompa search "authentication decisions"          # Local hybrid search (keyword-only without ompa[semantic])
ompa kg-query Kai                               # Query the knowledge graph
ompa wrap-up                                    # Session summary + save to vault
```

### 4. Python API

```python
from ompa import Ompa

ao = Ompa(vault_path="./workspace")

# Lifecycle
context = ao.session_start().output       # ~2K-token context string (HookResult.output)
hint = ao.handle_message("We won the enterprise deal!")
ao.post_tool("write", {"file_path": "work/active/auth.md"})
ao.stop()

# Search (hybrid BM25 + semantic; BM25 only without ompa[semantic])
results = ao.search("authentication decisions", wing="Orion")

# Knowledge graph
ao.kg.add_triple("Kai", "works_on", "Orion", valid_from="2025-06-01")
triples = ao.kg.query_entity("Kai")
timeline = ao.kg.timeline("Orion")

# Palace navigation
ao.palace.create_wing("Orion", type="project")
ao.palace.create_tunnel("Kai", "Orion", "auth-migration")
```

### 5. Date-aware ranking (opt-in, off by default)

```python
ao.write(content=transcript, file_path="work/chats/2023-05-20.md", date="2023-05-20")  # when it happened (default: today)
ao.search("what did I buy two weeks ago?", temporal=True, reference_date="2023-05-30")
ao = Ompa(vault_path="./workspace", temporal_ranking=True)    # or make it the default
```

Point-in-time phrases ("3 weeks ago", "last Tuesday", "yesterday", "last weekend", "last week", "last month") are resolved against `reference_date` (default: today). Notes whose frontmatter `date` falls in that window are boosted by reciprocal rank fusion. Duration ranges ("past few months") and windows wider than 45 days are ignored. Undated notes are never boosted, and there is no general recency boost. A query without such a phrase returns exactly the normal ranking.

**Measured on LongMemEval-S** (470 questions, session retrieval, paired bootstrap): the overall effect is small and **not significant** (MRR 0.932 → 0.935, +0.003 [−0.006, +0.012]). On **temporal-reasoning questions** (n=127) it is **significant**: 0.893 → 0.918, +0.025 [+0.002, +0.053]. Multi-session (−0.008) and single-session-user (−0.014) dip slightly; neither change is significant. It adds no measurable latency. See [`benchmarks/published/2026-11-12-temporal/`](https://github.com/jmiaie/ompa/blob/main/benchmarks/published/2026-11-12-temporal/README.md).

### 6. Time-aware query expansion and contextual indexing (opt-in, off by default)

```python
ao = Ompa(vault_path="./workspace", contextual_index=True)  # prepend source, title, date before BM25
ao.search("appointments in March", time_expand=True, reference_date="2023-05-30")
ao.retrieve("appointments in March", limit=3, max_chars=1500)  # search, then read a bounded slice
ao.kg_add("Kai", "lives_in", "Berlin", valid_from="2026-02-01", supersede=True)  # close the previous city
```

`time_expand` parses "last week", "in March", "March 2023", "2023-03-15", and before/after/until/since
applied to those, and boosts notes whose frontmatter `date` falls in a window of at most 45 days.
Month names the query does not already contain are appended for keyword matching. A query with no
time reference is ranked exactly as usual. `event_anchors=True` also resolves "before the trip"
against dated notes; that switch is off because it hurt retrieval (below).

`contextual_index` prepends the file name, the first heading (or the file stem), and the frontmatter
date - including the month name - to the keyword index only. The note file is not modified.

`retrieve` reads at most 5 hits, 4000 characters each, 12000 in total. The MCP tool is `ao_retrieve`.
`ao_kg_add(..., supersede=True)` closes other open values of the same subject and predicate.
`ao_kg_query(..., include_superseded=True)` returns those closed intervals with `superseded: true`.
Intervals are whole days and include both ends. A closed value ends on the day before the new value
starts. A value that started on that same day has no day left, so supersede removes it instead of
storing an end date before its start date; the audit log (when on) keeps the original assertion.
Dates (`valid_from`, `as_of`, `valid_at`) must be `YYYY-MM-DD`; any other form is an error.
`ao_kg_query` matches entity names exactly. When no fact names the entity, it tries the name with
letter case ignored, and otherwise lists up to 5 entity names that contain it as `suggestions`.

**Measured** (LongMemEval-S, n=470, keyword only, flags off vs on; hybrid was not re-run). Default
keyword top-10 lists are identical to the pre-change run on all 470 questions. R@5 stays **0.970**.
With session dates in frontmatter, `time_expand` plus contextual indexing moves keyword R@5 from
0.9702 to 0.9766 (+0.0064 [−0.0043, +0.0170], not significant) and temporal-reasoning R@5 from
0.9449 to 0.9843 (**+0.0394 [+0.0079, +0.0709]**, significant; 5 questions gained, 0 lost).
Contextual indexing alone changes no recall or MRR figure. `event_anchors=True` lowers MRR by
0.0127 and R_all@5 by 0.0255 (both significant), so it stays off. See
[`benchmarks/published/2026-12-01-retrieval/`](https://github.com/jmiaie/ompa/blob/main/benchmarks/published/2026-12-01-retrieval/README.md).

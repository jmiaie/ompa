# Changelog

All notable changes to OMPA are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

## [1.6.1] - 2027-01-02

Patch release of the public descriptions, plus the unreleased work that landed on `main` after 1.6.0: `ompa kg-view`, and search excerpts that match the reported content hash. Code and vaults from 1.6.0 keep working.

### Changed
- **Public descriptions match the current release.** The docs site home page, quick start, setup, CLI reference, MCP guide and related pages now use the README tagline ("Give your agent a memory it can write and cite"), the `ompa` / `ompa-mcp` commands, and LongMemEval-S R@5 0.970 keyword / 0.981 semantic. `pyproject.toml` and `mkdocs.yml` use that tagline as the package and site description. MCP setup examples use `uvx --from ompa@latest ompa-mcp` so clients pick up a new release instead of a cached copy; pin `ompa==1.6.1` for a frozen install. The README and docs site have an Install or upgrade section (`uv tool install --upgrade ompa`, `pip install -U ompa`, `uvx ompa@latest`). `space/requirements.txt` pins `ompa==1.6.1`. Release checklist: `docs/RELEASING.md`. `tests/test_distribution.py` fails if the version or those descriptions drift. Python examples keep the `ao` variable name. Dual-vault MCP setup names `shared_vault_path` and `personal_vault_path` for writes; `OMPA_VAULT_ROOTS` only authorizes those paths. `ao_search` takes `vault_path` only, so each vault is searched in its own call. Install docs keep semantic extras on the same installer as the CLI, because `uv tool install` isolates `ompa`. The release checklist says the tag workflow publishes to PyPI after the `pypi` environment is approved.

### Added
- **`ompa kg-view` shows the knowledge graph as a picture.** It writes one HTML page (`.palace/kg-view.html`, or `--out PATH`) and opens it in the browser. You can pick an entity, choose the day, show ended and future facts, search, pan and zoom, by mouse, touch or keyboard, in light or dark. Until now the graph could only be read as text. The vault is opened read-only, an ACL applies, sources are shown as vault paths (a path outside the vault only by its file name), and no dependency is added. In Python, `KnowledgeGraph.all_triples()` returns every fact. Guide: `docs/api/cli.md`. The decisions, each with its reason:
  - *A file, not a server.* Nothing listens on a port, so there is no address to guard from other pages in the browser, nothing to stop afterwards, and the page can be kept. The price is that it shows the graph as it was when the command ran, and it says so.
  - *No graph library.* The drawing code is part of the page (about 1,500 lines). The usual libraries are larger than the whole page, and one loaded from a CDN would break offline use and tell a third party when you look at your graph.
  - *Text from notes is never markup.* It travels as JSON and is shown as text, and a content security policy allows only the page's own script and style, by hash. A note that holds `<script>` shows `<script>`.
  - *The same page file in Locus and OMPA* (`kg_view.html`, `kg_view.py`), so both look and behave alike. It is copied, because neither package should need the other. A change belongs in both.
  - *Ended facts look different from current ones in every view,* and facts that run the same way between two entities share one line and one label, so labels do not print over each other.
  - *No MCP tool.* A picture is for a person; an agent gets the same facts as text from the tools it has.
  - *Whatever erases facts deletes the page in the vault:* `ompa forget`, `ompa retention apply` and `ompa trash empty`. It is a readable copy of facts they may have erased. The deletion sits in `KnowledgeGraph.delete_ids()`, which all of them go through, so a later kind of erasure cannot miss it. A copy saved elsewhere with `--out` is out of their reach, and the guide says so.
  - *Git, rsync and S3 sync leave the page out.* `forget` could not delete a copy on another computer or in a commit.
  - *Folder and date facts start switched off.* They join nearly every note to the same few dots. One tick brings them back.
- **`ompa kg-view` opens a large graph as a map.** With more than 150 entities to show, the page used to start with 150 of them, mixed from everywhere, and could draw 600 at most. It now groups the whole graph, draws each group as one circle (the largest first when there are many), and you go in step by step: from galaxies to systems to planets, in a graph that has them. A path at the top, the browser's Back button and `Escape` lead back up, and search goes to an entity's place on the map. A graph that fits one picture looks as before. The decisions, each with its reason:
  - *Groups come from the links, not from names or folders.* Real notes have no common word for what belongs together. The method is Louvain's, run from fine to coarse, and the page keeps the scale that holds longest. Tested on 576 made-up universes of 3 to 60 galaxies, which suit it better than real notes will: 94 in 100 entities were in a circle made up mostly of their own galaxy, 71 in 100 universes opened as exactly their galaxies, 8 opened one level lower or nearly right, and 21 had galaxies clearly mixed or joined. Small universes with few galaxies did worst. The guide says where the map can differ from what you expect.
  - *A relation that gives each entity one place, shared with a moderate number of others, counts twice.* Without it, a system with one link to its galaxy and one to a system elsewhere is a coin toss, and 19 in 100 universes opened as their galaxies instead of 71. It does not apply above 100 entities per place: with it, a single tag on every note turned a map of topics into a map of tags.
  - *Two names when two entities hold a group together,* because two galaxies joined under one name would mislead.
  - *The page does the grouping, not the command.* The relations you switch off change the groups, so the page needs the method anyway. It makes every page about 30 KB larger.
  - *The same facts give the same map,* in whatever order they are stored: names set the order of work, and ties go to the first.
  - *Dates do not move the map.* Groups and places come from the facts of all dates, so changing the day changes only sizes and lines. The price is that a group can hold together by facts that have ended.
  - *With many lines, each circle keeps its strongest two or three* until you point at it. All of them at once hid the map.
- **Layers: the map regroups around the kind of connection you choose.** One press makes the map from one set of relations (*People*, *Dependencies*, *Part of* and so on), the stars glide to their new circles, and each keeps the color of the circle it was in, so you see what two layers agree on. Each circle now has a color. You can save your own layers in the page. The decisions, each with its reason:
  - *The page suggests layers from relation names.* A list to fill in first would leave most people without any. Names are all it has to go by, and only English ones are known, so any other relation becomes a layer of its own instead of being guessed at.
  - *A press shows one layer, and the tick boxes under Relations combine them.* A row of switches that add up would need two presses for the common case, comparing two layers.
  - *Colors show the layer you came from,* not the first one or the current one. The question after a switch is what changed. The price is that going back shows the colors of the other layer, and *Color these circles instead* is one press.
  - *Six colors that repeat, and never color alone.* More colors are hard to tell apart, and some pairs of these six already are with color blindness. So every old group is also in the list, by name and share, in the order of the slices in the circle.
  - *Each speck is an entity,* or one of a sample that is nearly the same in every layer. It used to stand for a smaller group or an entity, and a group has no single color and cannot fly.
  - *The flight is drawn on a canvas and shows a sample of about 5,000 entities.* It lasts about a second, any press ends it, and it is left out for people who ask their device for less motion.
  - *Your layers are kept in the browser,* because a page cannot write to your store, and an option would have to be typed every time. Only the names of the graph, the layer and its relations are kept: no facts, so nothing that `forget` has to reach.
  - *Back in the browser returns to the layer before,* since a press on a layer changes what you look at as much as going into a group does.
- **`ompa kg-view` adjusts itself to three kinds of graph that it drew badly.** A test with 120 notes found a button that did nothing, a layer that was one big knot, and a group too crowded to read. No option was added, because nobody should have to know which one they need. The decisions, each with its reason:
  - *Layers of the same relations share one button, with both names:* "Default (Links)". An OMPA vault whose notes have links but no tags had this: *Links* was exactly *Default*, so pressing it did nothing. Leaving the second one out without a word would make you look for it.
  - *Folders are drawn as circles, not as dots.* A folder is linked to every note in it, so as an entity it was a hub with a ring of notes around it, and the word `in_folder` on every line. This holds only for a layer of nothing but folder relations. With other relations ticked too, folders are one link among many, as before.
  - *Inside a folder, the names stand in rows, without lines.* The one fact each of them had is where you are. The page does not borrow links from another layer, because a layer shows its own relations and no others.
  - *One folder is one circle.* It says what is true, and the colors still show which groups its notes came from. If there are folders inside it, the map starts with those.
  - *An inner folder is known by its path,* `work/active` in `work`, and not by a fact, because a note can have the name of a folder.
  - *Folders follow the day, and groups of links still do not.* A group is a reading of the links, and it helps when it stays put. "In folder a" is a fact that is true or false on a day.
  - *In a crowded picture, names keep their distance,* from about 30 entities on and fully from 90. In the test, in a window 1920 pixels wide, 89 names and 108 words on lines filled a group of 92 entities. None covered another, and the whole was still hard to read. The best connected get their names first, because they tell you where you are, and the words on lines wait until three names in four have room. Zooming in brings all names back.
  - *No name is out of reach.* Point at a dot to read its name in full. The chosen entity always shows its own, even over other dots, and the list beside the picture has every one.
  - *The nearest dot counts when you press,* in every picture. Dots lie closer together than a finger is wide, and the press could go to the neighbour that was drawn later.
  - *Left as it is:* six colors, so eight groups share some. The reasons are under Layers above, and every group is also named in the list.
- **A link in `ompa kg-view` opens the source note in Obsidian.** It is there only when the note was found in an Obsidian vault as the page was made, so a folder of plain files has no dead links. The vault may be the OMPA vault or a folder above it. The link can do nothing but open a note: its form is fixed, and the names of the vault and the note are encoded. Notes with a `#` in their path have none, because Obsidian reads that as a heading.

### Fixed
- **Search now checks every semantic chunk when merging different paths to the same note.** A higher-ranked keyword hit or a current chunk could hide a stale or unverifiable chunk. The merged hit now reports `stale: true` in either case and uses the current file for its excerpt and hash. Ranking and keyword-only hits are unchanged.
- **An `ao_search` excerpt could be older than the hit's `content_sha256`.** Search excerpts come from the search index, which follows the notes by modification time and size and is checked at most once per refresh interval (1 second by default). After an edit made right after a search, or a same-size edit that kept the old modification time, a hit could show the older excerpt beside the current file's hash, with `stale: false`. This happened in read-only mode and in the default mode when a note was edited outside OMPA. Each hit's note is now read once, the indexed text is compared with it, and when they differ the excerpt is built from the file, in the same form as before (a keyword snippet, or the semantic chunk). The excerpt and `content_sha256` then come from the same bytes, and `stale` is true, because the score may come from the older text. Which notes a search finds still depends on the index: a note changed by a same-size edit that keeps its modification time is found by its old words until its size or modification time changes. A hit with a chunk excerpt (semantic search, or hybrid search found by the semantic side) is checked against the same chunk of the current file, so a semantic index that is behind is caught even when the keyword index is current. The text a keyword excerpt came from is read in the same transaction as the excerpt, so another connection that re-indexes the note in between cannot make an old excerpt look current. If the stored text cannot be checked, the excerpt is built from the file and `stale` is true. A note deleted or unreadable since it was indexed is still returned with its indexed excerpt and no citation, as before.
- **Review follow-ups to the excerpt fix.** An excerpt rebuilt for a note that no longer matches the query no longer asks FTS5 for a snippet without `MATCH`, which raised `MemoryError` on SQLite 3.55. In hybrid search, the excerpt of a keyword-only hit is now built inside the same read transaction as the ranking and the stored text. A note-name match takes its excerpt from the same read as its hash. A semantic hit is checked against a hash of the whole matched chunk, so an edit past the 300 characters shown is caught too (for indexes written before this, which have no such hash, see the next entry).
- **Semantic and hybrid hits from a legacy pre-digest index report `stale: true`.** A semantic index written before the chunk hash was stored keeps only the first 300 characters of each chunk, so an edit later in the chunk could not be seen. A semantic hit, or a hybrid hit found by the semantic side (in the shared or the personal vault), from such an index now reports `stale: true`, because its full-chunk freshness is unverified, even if the keyword index holds the current note. Its excerpt and `content_sha256` are still from the current file. Keyword-only hits are unchanged. An explicit rebuild from a writable instance (`ao rebuild-index`, or `Ompa.rebuild_index()`) stores the chunk hashes and restores full-chunk verification. Read-only mode never rebuilds or writes the index for this.

---

## [1.6.0] - 2026-12-21

Minor release. `--read-only` starts an MCP server that cannot change a note or a fact, with no `acl.json` needed. Code and vaults from 1.5.0 keep working, and nothing changes unless the switch is on. Why 1.6.0: it adds an option and one field in `ao_status`, and removes nothing in `STABILITY.md`.

### Added
- **Read-only mode: `ompa-mcp --read-only`, or `OMPA_MCP_READ_ONLY=1`.** The server lists only the tools that need no more than `read` permission, in whichever profile is active (5 of 9 in `core`, 16 of 28 in `full`), and refuses the others if they are called anyway, with `isError` and `"read_only": true`. No note, fact, palace entry, trash entry or folder is created, changed or removed, in the server's own vault or in one that a call names. `ao_status` reports `read_only`. In Python: `Ompa(path, read_only=True)`, whose writing methods raise the new `ompa.ReadOnlyError` (a subclass of `AccessDeniedError`). Why: a workflow that only needs retrieval could be held to it before, but only by writing an `acl.json` into the vault and pinning `OMPA_PRINCIPAL`, and even then opening the vault created its folders. The default is unchanged. Guide: `docs/guides/mcp.md#read-only-mode`. The decisions, each with its reason:
  - *Same switch as Locus* (`--read-only`, `LOCUS_MCP_READ_ONLY`), with the same accepted values and the same shape of refusal, so a client that uses both servers needs one check.
  - *The flag and the variable each turn it on, and neither turns the other off,* so a client that adds arguments cannot loosen what the operator set.
  - *A misspelled switch stops the server.* Arguments the server does not know are ignored, as before, but one that looks meant as this switch (`--readonly`, `--raed-only`, `--no-write`, a long dash from a pasted command) exits with an error, and so does an unknown value of the variable: ignoring them would start a server that can write for someone who asked for one that cannot. **Versions up to 1.5.0 ignore `--read-only` for the same reason,** so pin the version that has it, and check `ao_status`.
  - *Refused in three layers:* before the tool runs, by the permission check that every writing method already goes through, and by SQLite, which opens the fact store with `mode=ro`. The vault a call names in its own arguments passes through the same place, so an override cannot leave the mode.
  - *`ao_session_start` is served.* It normally fills an empty fact graph from the notes; in this mode it does not, and its `readOnlyHint` is then `true`. A vault whose facts were never built answers `ao_kg_query` with none until `ompa kg-populate` or a normal session start has run once.
  - *The search index is still kept up to date.* `.palace/keyword_index.sqlite3` and `.palace/semantic_index/` hold nothing that is not in the notes, and a search that could not refresh them would miss notes edited since. Locus writes nothing at all in this mode, because its index is the store.
  - *A vault that cannot be written to at all, such as one on a read-only mount, works too:* the keyword index is then built in memory, once per process.
  - *ACLs and the audit log still apply.* The mode narrows an ACL and never widens it. An existing audit log goes on recording exports and refused calls, those that this mode refuses included, so it has to be writable; none is started.
  - *A vault that does not exist, or whose fact store an older OMPA wrote, is an error* at startup, because creating or upgrading it would be a write.

---

## [1.5.0] - 2026-12-13

Minor release. `ao_write` merges a note's own frontmatter block instead of storing a second one, `ao_delete` joins the default `core` profile and can delete by tag, core tool descriptions say which tools need `--profile full`, and the MCP Registry entry installs `ompa[semantic-lite]` with the model loaded in the background. Code and vaults from 1.4.1 keep working. Why 1.5.0: it adds a tool to the default list and new reply and argument fields, and removes nothing in `STABILITY.md`.

The trash entries below (`ao_delete`, `ao_restore`, `ao_trash` and the related changes, PRs 62 to 64) were already in the 1.4.1 package on PyPI, though the 1.4.1 notes did not list them. They are listed here, with what 1.5.0 changes about them.

### Upgrade notes
- **The default `core` profile lists 9 tools:** `ao_delete` was added. A client that counts or pins the core list sees one more tool.
- **`ao_delete` no longer requires `file_path`.** Pass `file_path` or `tag`, exactly one.
- **Content that starts with a YAML frontmatter block is stored differently by `ao_write` / `Ompa.write`:** the block's fields become the note's frontmatter. A note stored before keeps its two blocks until it is written again; search excerpts already skip the inner one.
- **With `ompa[semantic-lite]`, the first searches after the MCP server starts may be keyword-only** (`"search": "keyword"` with a `search_hint`) until the model is loaded, about 0.5 s with the model cached. `OMPA_SEMANTIC_WARMUP=0` restores the 1.4.1 behaviour of loading it during the first search.

### Added
- **`ao_delete` is in the default `core` profile, and deletes by tag.** `ao_delete {"tag": "scratch"}` lists every note whose frontmatter tags hold the tag (case-insensitive, a leading `#` ignored) and deletes nothing; `"dry_run": false` moves them to the trash and returns each `trash_id`, plus `failed` for a note that could not be deleted (a legal hold, for example). By path, `dry_run: true` now previews too. Python: `Ompa.delete_notes_by_tag`. Why `core`: on the default profile an agent had no way to remove a note it wrote by mistake except `ao_forget`, the admin right-to-erasure tool, which is the wrong tool for routine cleanup; the maintainer asked for a lightweight delete in `core` on 2026-12-13. This reverses the "full profile only" decision recorded below for PR 63, because the delete it ships is reversible (nothing leaves the trash until an admin empties it). Why a dry run by default only for a tag: one tag can match many notes, while a path names one. Why the trash stays `.palace/trash/` and not `.trash/`: the existing trash (PR 63) already keeps a restorable record per note, and Obsidian empties `.trash` on its own schedule. A tag on more than `Ompa.DELETE_BY_TAG_MAX` (200) notes is refused whole. A tag call needs write permission on a vault before it scans it, dry run included, because the listing shows note paths and tags; in a dual-vault setup a vault the caller may not write is skipped. `ao_restore` and `ao_trash` stay in `full`. The core profile is now 9 tools.
- **`ompa warmup`** downloads and loads the semantic-lite model ahead of time, for CI, container images, or before going offline.
- **`ao_write` takes `date` and `valid_from`** (both `YYYY-MM-DD`), which `Ompa.write` already had (`date`) or now has (`valid_from`).
- **`ao_status` reports `semantic_warmup`** (`state`: `warming`, `ready`, `unavailable` or `off`; `seconds`; `error`).
- **Delete a note safely, and restore it: `ao_delete`, `ao_restore` and `ao_trash` (full profile), `Ompa.delete_note` / `restore_note` / `list_trash` / `empty_trash`, and `ompa delete`, `ompa restore`, `ompa trash` and `ompa trash empty`.** Why: the 2026-12-11 MCP smoke test found no way to remove one note except `ao_forget`, an admin right-to-erasure tool that redacts a subject everywhere. The maintainer chose a plain delete that cannot lose data, because a delete tool in an agent's hands is a new way to lose it: a note with planted instructions could ask the agent to delete memories. Guide: `docs/guides/delete-and-trash.md`. The decisions, each with its reason:
  - *Full profile only.* The 8-tool `core` list is unchanged (a test checks it), because the small local models were only tested with it and should not see a delete tool; a `core` server refuses the three tools before they run.
  - *Restorable: a delete is a move.* The file goes, bytes and modification time unchanged, to `<vault>/.palace/trash/<trash_id>/<its vault-relative path>`, next to a `trash.json` (when, by whom, SHA-256, size, the palace rooms that held it). `restore_note` moves it back byte for byte, indexes it, derives its facts again and links it into the same palace rooms. Ids are `t-` and 8 hex digits and are checked before any path is built from them.
  - *Where: `.palace/trash/`.* `.palace` is OMPA's own folder in each vault, so the trash moves with the vault, each vault of a dual-vault setup has its own (a personal note never moves into the shared vault), and the folder is created with mode 0700. Obsidian's `.trash` was not used: Obsidian empties it by its own settings and it keeps no record to restore from.
  - *What a delete takes away.* The note leaves the keyword and semantic indexes and its palace drawers (rooms and halls stay). Facts `populate_from_note` derived from it (links, tags, folders, date, recorded with the note as source and its content hash) are closed with `valid_to` the day before, which is what the graph already does when a note stops stating a fact (`_retract_stale`, now reused through `KnowledgeGraph.retract_note`), so point-in-time queries keep them and a restore reopens them. Facts added with `ao_kg_add` stay even when their `source` is the note, following that same existing rule, and so does a fact another note of the same name still states.
  - *Refusals, with nothing changed and `success: false`:* a path outside the vault, a non-`.md` file, a folder, a pattern (`*`, `?`, `[ ]`), a hidden path (any part starting with `.`, which covers `.palace`), a symbolic link, a missing file; in dual-vault mode a path both vaults have unless `vault` names one. Restore is refused when a file or folder now exists at the path; a move never replaces a file (it links, which fails when the target exists).
  - *Permissions:* delete and restore need `write`, because an overwrite, which `write` already allows, loses the old text for good while a delete can be undone; listing needs `read`; emptying needs `admin`, like `forget` and retention, because it cannot be undone. Denials are `access.denied` entries.
  - *Legal holds:* a held note cannot be deleted (`hold.blocked`, `LegalHoldError`). A note deleted before a hold covered it stays in the trash: emptying and retention skip it, `forget` is blocked by it as by a live held note, and it can still be restored.
  - *Audit:* a delete is `note.delete` with the trash id and the note's SHA-256 (after the `fact.invalidate` entries for the closed facts), a restore `note.restore`, emptying or retention `trash.purge`, and the trash part of an erasure `trash.forget` with the tombstone's `subject_commitment`. `ao_audit_verify` drift stays clean across a delete and a restore.
  - *No dry run by default for `ao_delete`,* unlike `ao_forget`: forget is irreversible and its scope (every mention of a subject) cannot be seen from its arguments, while a delete touches the one note named in the call and `ao_restore` undoes it, so a preview would add a call without adding protection (an injected instruction can pass `dry_run: false` as easily). `ao_delete` is `destructiveHint: true`; `ao_restore` is not destructive (it only fills an empty path); `ao_trash` is read-only. All three are `idempotentHint: true`: a second call with the same arguments finds nothing and changes nothing.
  - *A third tool, `ao_trash`,* because a restore needs a trash id and the `ao_delete` result may be out of the agent's context by the next session; listing is read-only, so keeping it out of `ao_restore` keeps that tool's annotations honest. It returns paths and dates, never note text.
  - *No automatic emptying.* `empty_trash` (CLI `ompa trash empty`, which asks first) deletes for good on request only, and there is no MCP tool for it, so an agent cannot destroy what it deleted.
  - *Retention reaches the trash:* `apply_retention` ages a trashed note by its file's modification time and matches it by the path and tags it had, so deleting a note does not keep it past the rule that would have expired it. Held notes are skipped; the receipt's `trash` field lists what went.
  - *Right to erasure reaches the trash* (the smallest change in the forget path: two calls around `forget_vault` in `Ompa.forget`, and the field names of `trash.json` kept like `palace.json`'s). `forget` already rewrote the text of every file in the vault, `.palace/trash/` included; now a trashed note named after the subject is erased with its entry, a path that names it is renamed as a live note's is, the hash and size of the old text are dropped from `trash.json`, and a hold on a trashed note blocks the erasure. A later restore brings back the redacted note. The receipt's `trash` field counts `deleted`, `renamed` and `redacted`, also in a dry run.
  - *Fixes from Copilot's review on 2026-12-12* (each has a test in `tests/test_trash.py`):
    - `forget` wrote a trash entry's record back from a copy read before `forget_vault` scrubbed it, so a forgotten name in its palace rooms (or `deleted_by`) came back, and a restore could recreate the forgotten room. It now starts from the scrubbed `trash.json`, and `Ompa.forget` reloads the palace it rewrote, so a later save does not write the old copy back.
    - Only moving a note into the trash refused a symbolic-link `.palace/trash` or `.palace`; listing, restoring, emptying, retention and forget followed one, so they could remove or move files outside the vault. Every trash operation now refuses such a link (the trash reads as empty).
    - Restore checked only the stored path for hidden parts. When a folder on that path has since become a link into `.palace`, the note would have been put there; it now checks the resolved path, as delete does.
    - Restore missed a dangling symbolic link at the old path (the link was followed to its missing target, which was then created). A link at the path now counts as occupying it.
    - Where hard links are unavailable and the copy fails (a full disk), the partial destination was left behind, so a failed restore exposed a truncated note and blocked the next try. The partial copy is now removed and the note stays in the trash.
    - Retention of a trashed note left the facts sourced from it, which retention of a live note deletes. `trash.json` now records the ids of those facts at delete time and retention deletes them, except a row a live note now states (open, with the content hash of the file at its source), since a new note at the same path written the same day takes over the rows with the same ids. The receipt and the `trash.purge` entry give `facts_deleted`.
    - In a dual-vault MCP call the three tools were first checked against `vault_path`, which then names neither vault, as `ao_write` still is. They now skip that check in such a call and rely on Ompa's own check on the vault they act on; `restore_note` now checks `write` before it says whether a trash id exists, as `delete_note` does for a path.
    - `ao_trash` could not reach entries past the newest 100. It takes `offset` and `path`.
  - *Fixes from an independent review on 2026-12-12* (each has a test in `tests/test_trash.py`):
    - `empty_trash` removed the note's file but kept the facts taken from it (links, tags, folder, date and `kg_add` facts sourced from it) for good, with no way left to remove them, while the old hard delete removed them. It now deletes them as trash retention does, keeping a row a new note at the same path states, and its receipt (dry run too) and `trash.purge` entry give `facts_deleted`. So `empty_trash([trash_id])` after `delete_note` now ends where the old `delete_note` did.
    - Two processes deleting or restoring the same note at once: the data was always safe, but the one that lost could raise `FileNotFoundError` with an absolute path. It now gets the usual `Note not found` or `No trash entry` result (or, when the path was taken meanwhile, the usual `exists again`).
    - The check that refuses a linked `.palace` or trash folder looked for symbolic links only, so a Windows directory junction, which `is_symlink` does not report, was followed. Junctions now count as links (`os.path.isjunction` on Python 3.12+, the junction reparse tag before that); other reparse points, such as cloud-sync placeholders, do not.
- **LongMemEval-S rerun on the 1.4.0 search code.** The 1.4.0 notes say the published LongMemEval-S numbers were measured before its search changes (stopword filter, 0.15 semantic similarity floor, one result per note, excerpts without frontmatter) and were not re-run. They now are: all 470 questions on d88443d, the code released as 1.4.0, with semantic-lite and the same harness and seed as the 2026-12-11 run, compared question by question. Hybrid search scored R@5 0.9830, MRR@10 0.9300 and nDCG@10 0.9274, against 0.9787, 0.9305 and 0.9275 before, and no paired difference was significant. Keyword-only gained 2 questions at R@5. Semantic-only lost 0.0035 nDCG@10 (significant), because the floor drops some low-scoring relevant notes. In hybrid search 5 relevant notes left the top 10, all from ranks 7 to 10, and 5 others entered it. Latency from this run is not comparable (two shards in parallel on another machine). See `benchmarks/published/2026-12-12-after-59/`.

### Changed
- **The MCP Registry entry installs `ompa[semantic-lite]`, and the server warms the model in the background.** `server.json` runs `uvx --from ompa[semantic-lite]==1.5.0 ompa-mcp`, so registry users get hybrid search without PyTorch. Right after start the server loads the model on a daemon thread; the handshake never waits on it. While it loads, or when it cannot be loaded (offline on first use), `ao_search` and `ao_retrieve` return keyword results at once with `"search": "keyword"` and a `search_hint` saying which. Why: in 1.4.1 the first semantic search downloaded and loaded the model while the agent waited (3.2 s cold, measured 2026-12-13); with the warmup that first search took 0.003 s and the model was ready 3.35 s after start (0.51 s with the model cached). `OMPA_SEMANTIC_WARMUP=0` turns it off.
- **`ompa-mcp` keeps stdout for JSON-RPC alone.** Replies go to a private copy of stdout; `sys.stdout` and file descriptor 1 point at stderr while the server runs, and the model download runs with progress bars off. Why: a download progress line or a native library's output on stdout would corrupt the protocol stream.
- **Core tool descriptions mark tools the `core` profile does not list** with "(requires --profile full)": `ao_export` and `ao_import` in `ao_write`, `ao_kg_populate` in `ao_kg_add`, `ao_as_of` in `ao_kg_query`, `ao_kg_stats` in `ao_status`, and `ao_restore` / `ao_trash` in `ao_delete`. Why: a model on the default profile read "use ao_as_of" and called a tool it did not have. A test fails if a core description names a full-only tool without the marker.
- **`ao_forget`'s description points to `ao_delete`** for removing a note; `ao_forget` stays the GDPR subject erasure tool.
- **`Ompa.delete_note` moves the note to the trash instead of deleting it** (see Added). It returns `trash_id` and `facts_retracted` (the facts derived from the note are now closed, logged as `fact.invalidate`, not deleted; the result no longer has `facts_deleted`). `vault` defaults to None, which uses the vault that holds the note; in dual-vault mode a note only the personal vault has used to be "not found" without `vault="personal"`. To delete for good as before, call `empty_trash([trash_id])` (admin). Why: a delete that cannot be undone is how an agent loses data; `delete_note` was not in the stable API list (STABILITY.md).
- **Nothing under `.palace/` is a note any more.** Every walk of a vault (search indexes, knowledge graph, stats, audit baseline and drift, retention) skips `.palace`, whatever exclude patterns are passed (`ompa.vault.ALWAYS_EXCLUDED`). Why: the trash keeps deleted notes there, and they must not come back through search or the graph. OMPA never wrote notes there.

### Fixed
- **`ao_write` merges a leading YAML frontmatter block instead of stacking a second one.** Agents often pass a whole note, header included. The block was stored as body text, so the file had two `---` blocks, the second block's fields were not frontmatter (no date, tags or `valid_from` for search, the graph or citations), and search excerpts showed the raw block. Now the block is read with YAML's safe loader and merged: its fields replace the same fields of an existing note, `date` and `valid_from` arguments win over the block, the block's tags are combined with `tags` (duplicates removed), and `vault` in the block is ignored. The dual-vault classifier still reads the whole content, block included, so a credential in the block routes the note to the personal vault as before. Content whose opening `---` block is not a YAML mapping (a horizontal rule) or does not parse is stored unchanged. Search excerpts also skip such a second block in notes written before this fix.
- **A `forget` dry run reports what the real run will change.** Found by the 2026-12-11 MCP smoke test: `ao_forget` for `Project Falcon` (alias `Falcon`) returned `delete 0, redact 0, rename 1, scrub 0` and no fact counts as a dry run, while the same call with `dry_run: false` also deleted 7 facts and 2 entities and redacted the note's text ("[REDACTED]'s staging deploy window"); and `ao_forget` for `smoke tester`, a name only facts held, reported all zeros as a dry run and then deleted 1 fact and 1 entity. So an agent or admin previewing an erasure could not see what it would do, and the demo had to count facts itself. Two causes. The dry run returned after counting files, before the knowledge-graph step. And `redact` counts notes kept at their path whose text is redacted: a note whose file name holds the subject is counted under `rename` only, although its text is redacted too, so both receipts said `redact: 0`. Now the dry run also returns `facts_deleted`, `entities_deleted` and, with the audit log on, `redacted_entries`, and both receipts have a new `text_redacted` count (every note whose text has the subject replaced: `redact` plus the renamed notes whose text mentioned it) and `dry_run` (true or false). The existing fields keep their names and meanings; `delete`, `redact` and `rename` still never count one note twice, and what each field counts is now written in `Ompa.forget`'s docstring, the `ao_forget` tool description and `docs/AUDIT.md`. Why this approach: the dry run calls the same planning functions as the real run (`plan_forget` for files, a new `_kg_targets` for facts and entities, the same audit-body predicate for audit entries), so the two cannot select differently; `tests/test_forget_receipts.py` checks that for subjects in a note's name and text, in facts only, in an alias, in frontmatter, in a note named after the subject, and in nothing, the dry-run receipt equals the real one on the same vault (single and dual vault, and over MCP), and that the dry run changes no file byte, knowledge-graph row or audit entry. The real run still selects facts and audit entries again when it runs, rather than reusing a dry run's list, so anything added after a preview is erased too. `redact` was not widened to include renamed notes, because the tombstone in the audit chain records it as `notes_redacted` with the old meaning and existing receipts would change meaning silently; a new field was added instead, and the tombstone's fields are unchanged. No per-file path list was added: the receipt deliberately carries no text of the subject (only a commitment), and the paths of deleted and renamed notes contain it. Cost: the dry run now reads every fact and audit entry; on a synthetic vault of 3,000 notes, 15,000 facts and 15,000 audit entries it took 0.56 s instead of 0.16 s (the real run, unchanged, about 0.9 s). `ompa demo`'s `forget_person` now decides whether anything matches from the dry run's counts instead of its own fact lookup.

---

## [1.4.1] - 2026-12-12

Patch release. Security hardening from the review on 2026-12-12. The stable API in `STABILITY.md` is unchanged, and code and vaults from 1.4.0 keep working. A note, a search or one MCP line over the new limits is refused; shorter calls are unchanged.

### Security

- **Space upload cap and cache cleanup.** The demo page has no file input, so `launch` sets `max_file_size` to 1 byte, and Gradio's temp files are deleted every 5 minutes once they are older than a session (`delete_cache`).
- **Proxy-aware visitor rate limiting and sandbox caps, with a loopback MCP queue fix.** A visitor is the last public address in the proxy chain, with IPv6 grouped by /64. When that chain has no public address the app also reads `CF-Connecting-IP`, `True-Client-IP`, `X-Real-IP`, `Forwarded` and Hugging Face's `X-IP-Token`. A page call with none of those is keyed by its Gradio session, and on a Space a call with no identity shares one key, so the per-visitor cap stays on. One visitor is still at most 5 sandboxes. The server holds 60, of which at most 45 are agent sandboxes, and new sandboxes are limited to 20 per minute for everyone together. Each visitor and each browser session is limited to 30 requests a minute, on the page, the MCP tools and the upload and queue routes. Gradio's MCP client also posts `queue/join` to itself on loopback with `x-gradio-user: mcp`; that hop is not counted again, so one tool call is one HTTP hit, and the header is ignored unless the socket peer is loopback. Why: the upload route had no size limit and no cleanup, the per-visitor cap did not engage on the live Space, and one script could keep the queue full.
- **Library input caps.** `Ompa.write` refuses content over 1,000,000 characters and `Ompa.search` refuses a query over 2,000, before either is indexed or matched. `ompa-mcp` reads at most 8,000,000 characters of one stdin line, discards the rest of a longer line, answers with an error and keeps reading. Why: a 10 MB `ao_write` was accepted and the following search with a 250 KB query did not return within 60 seconds.
- **SHA-pinned least-privilege GitHub Actions.** Workflow tokens default to `contents: read`. The docs job keeps `contents: write`. The PyPI publish job keeps `contents: read` and `id-token: write`. `actions/checkout` (v4.4.0), `actions/setup-python` (v5.6.0), `codecov/codecov-action` (v4.6.0) and `pypa/gh-action-pypi-publish` (v1.14.3) are pinned to full commit SHAs.

---

## [1.4.0] - 2026-12-12

Minor release. It fixes the gaps the 2026-12-11 end-to-end MCP smoke test found (knowledge-graph dates, supersede on the same day, searches about things the vault never mentions, entity names that differ in letter case, note names, capped `ao_retrieve` requests, frontmatter in excerpts, duplicate results), turns on hybrid search when `ompa[semantic-lite]` is installed, and makes the browser demo on Hugging Face an MCP server too. Code and vaults from 1.3.1 keep working. Why 1.4.0 and not 1.3.2: under Semantic Versioning a patch release holds only fixes that change nothing a caller relies on, and this release also adds reply fields (`search`, `search_hint`, `note`, `matched_names`, `suggestions`, `replaced_same_day`) and changes three defaults that a caller can see, listed first under Upgrade notes. None of them removes or renames a stable API in `STABILITY.md`, so it is a minor release, not 2.0.0.

### Upgrade notes

- **Installing `ompa[semantic-lite]` now turns on hybrid search by itself.** In 1.3.x it changed nothing unless `OMPA_SEMANTIC_BACKEND=lite` was set. If the extra is installed and sentence-transformers is not, the first search after the upgrade builds the semantic index and, the first time, downloads the 87 MB model. To stay keyword-only, uninstall the extra. `ao_search` and `ao_retrieve` now say which search ran in a `search` field.
- **Knowledge-graph dates must be written `YYYY-MM-DD`.** `ao_kg_add`, `ao_kg_query`, `ao_as_of`, `Ompa.kg_add` and `KnowledgeGraph.add_triple` / `query_entity` refuse any other form with an error that names the field. In 1.3.x such a date was stored as given and the fact then appeared in no query. Facts already stored are not changed.
- **Searches can return fewer results than `limit`.** A note that shares only stopwords with the query is no longer returned, and with all-MiniLM-L6-v2 (the `[semantic]` and `[semantic-lite]` model) a note under cosine similarity 0.15 is not a semantic result. `OMPA_SEMANTIC_MIN_SIMILARITY=-1` turns the floor off. The published LongMemEval-S numbers were measured before this change and were not re-run for it.
- **Replacing a fact on the same day it started removes the old value** instead of storing an interval that ends before it starts. The audit log keeps the original entry and logs the removal. `ao_kg_add` now lists under `superseded` only the values that call closed or removed.

### Added
- Browser demo: the Hugging Face Space is also an MCP server, at `https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/`. An agent calls `start_sandbox` and passes the id to nine more tools (`remember`, `search_memory`, `add_fact`, `query_facts`, `verify_audit`, `simulate_tamper`, `forget`, `read_vault`, `delete_sandbox`). Why: the maintainer asked on 2026-12-12 for a way to let any agent try OMPA without installing it. Two ways were weighed: turning on Gradio's built-in MCP server in the existing free Space, or running the full server over HTTP on a host of its own with a sign-in key. The first was chosen because it is free and needs no new host. OMPA writes, so each agent must get its own throwaway vault. Gradio runs its MCP server without sessions, so the browser's `gr.State` cannot keep agents apart; instead `start_sandbox` returns a random 128-bit id that the agent passes to every other tool, and a tool never opens a folder that id does not name. MCP sandboxes share the browser's limits, sweep and cap, so the free Space cannot be filled by agents any faster than by browsers. The page's buttons stay private. Details in `space/DEPLOY.md`; `tests/test_space.py` checks that two sandboxes are separate, that bad ids are refused, the four examples through the tools, the change budget, and that the buttons stay private.
- Browser demo: one visitor holds at most 5 sandboxes at once (browser and MCP together); starting a sixth replaces that visitor's oldest. Why: a review before merging the MCP endpoint found that one caller could take all 150 slots in seconds and lock everyone else out; the maintainer asked for a fix on 2026-12-12. A visitor is told apart by a salted hash of the address Hugging Face's proxy saw, which a caller cannot forge with its own header; the address itself is not stored. `OMPA_DEMO_PER_VISITOR` changes the number (0 turns it off). The same change reads yes/no options strictly (over plain HTTP, `confirm` "false" used to erase instead of doing a dry run) and keeps the cleanup from removing a sandbox while a tool call runs in it. Details in `space/DEPLOY.md`; `tests/test_space.py` checks the limit, a forged header, the options and the cleanup.

### Fixed
The first eight entries below were found by the 2026-12-11 end-to-end MCP smoke test (ompa 1.3.0 from PyPI, core profile, driven over stdio by the `mcp` Python SDK the way an agent calls it), then checked again on `main`. The maintainer asked on 2026-12-12 to fix what it found. Labels such as O26 refer to calls in that test's log. The browser demo entries after them come from separate demo work.

- **Knowledge-graph dates must be `YYYY-MM-DD`.** `add_triple` (and so `Ompa.kg_add` and the `ao_kg_add` MCP tool) refuses a `valid_from` or `valid_to` in any other form with a `ValueError` that names the field and the expected form, and `query_entity` does the same for `as_of` (so do `ao_kg_query` and `ao_as_of`'s `valid_at`). Over MCP the reply is an error (`isError: true`) like other OMPA errors. Found by the 2026-12-11 MCP smoke test: `ao_kg_add` with `valid_from: "next Tuesday"` returned success and stored the text as given (OE6), and the fact then appeared in no `ao_kg_query` (OE8), because valid time is stored as text and compared as text, so only `YYYY-MM-DD` orders correctly. Why only this form: it is the form the docstrings, the tool schema and `docs/kg-schema-v1.md` already document, and accepting more (`12/11/2026`, a time of day) would need parsing rules that differ by locale or would break the text comparison. A Python `date` or `datetime` is accepted and stored as its day. Two places keep their old behaviour on purpose: a note whose frontmatter `date` is free text still gets its `created_on` fact (valid from the day it is read, as when `valid_from` is omitted) instead of failing the note write, and point-in-time replay of audit entries written before this check stores their dates as they were.
- **Supersede no longer writes an interval that ends before it starts.** Found by the 2026-12-11 MCP smoke test (O26): after `Thursday 3pm` with `valid_from` 2026-12-11 and then `Friday 10am` with the same `valid_from` and `supersede: true`, `ao_kg_query` with `include_superseded` showed the old value valid from 2026-12-11 to 2026-12-10. The rule for `valid_to` is unchanged where it made sense: intervals are whole days including both ends, and a superseded value ends on the day before the new value starts. A value that started on the new value's own start day has no day left. Three ways to store that were weighed. Ending it on its start day (2026-12-11 to 2026-12-11) would make both values valid that day, so the most common case, an agent correcting today a fact it stored today (both `valid_from` omitted), would still list the old value as current until tomorrow. Keeping the inverted interval is what the smoke test flagged. Marking it with a new column would show an interval that `as_of` queries contradict. So supersede now removes that row: it was valid on no date, so no `as_of` query returns anything different, and the stored history no longer holds an impossible interval. The maintainer reviewed this choice on 2026-12-12 and decided to keep the removal ("Keep deleting it"), because a value that was never true for a full day only clutters the history, and the audit log still keeps it. With the audit log on, the original `fact.add` stays in the chain and the removal is logged as `fact.delete` (reason "superseded on its first day"), so point-in-time replay gives the same answer. A legal hold on the subject refuses the removal with `LegalHoldError` (add the new value with a later `valid_from` instead). `ao_kg_add` now lists under `superseded` only the values this call closed or removed (1.3.0 listed every closed value the predicate ever had), adds `replaced_same_day` for removed ones, and says why in `note`. A value that started earlier is closed exactly as before.
- **`ao_kg_query` finds an entity when the name differs only in letter case, and suggests names otherwise.** Found by the 2026-12-11 MCP smoke test (O27): `falcon` returned no facts for `Project Falcon`. Exact names still win: the fallback runs only when no fact, current or closed, names the entity exactly. It then uses the stored names that equal the query with letter case ignored (listed under `matched_names`, with a `note`). If there is none, it returns no facts and up to 5 stored entity names that contain the query, case ignored, under `suggestions` with a `hint`; their facts are not returned unasked, because a partial name match can be a different entity. Names where the query is a whole word come first ("Project Falcon" for "falcon"), then names with a word that starts with it, then other containing names, shorter first. A query of one or two characters is matched only at the start of a word: in the smoke test's vault the one-letter entity "a" otherwise drew five unrelated suggestions ("brain", "distractor", ...). The Python `KnowledgeGraph.query_entity` still matches exactly; the new helpers are `has_entity_facts`, `names_ignoring_case` and `names_containing`.
- **A query about something the vault never mentions returns nothing.** Found by the 2026-12-11 MCP smoke test: "who won the 1998 football world cup final" returned 3 notes in keyword mode with scores around 1e-06 (O10, O19), and with semantic search on the nearest notes always came back (L-O19). Two changes. Keyword search no longer returns a note whose only words in common with the query are stopwords (`ompa.keyword.STOPWORDS`, the usual English function words: articles, pronouns, auxiliaries, prepositions, conjunctions and question words). The FTS query is unchanged and a note must also match one of the other words, so the BM25 score of every note that is returned is exactly what it was, and rankings of real matches do not move; the shortcut that ranks large indexes by their rarer words applies the same filter and still returns the same results as scoring every match (`tests/test_scale.py`). A query made only of stopwords matches as before. Semantic search now has a similarity floor: a note whose best chunk has a cosine similarity under 0.15 is not a semantic result. Measured with all-MiniLM-L6-v2 (lite backend) on the smoke test's six notes: the note each positive query was about scored 0.392 (O15), 0.327 (O16), 0.286 (O17, no word in common) and 0.339 (O18, no word in common); the best note for the negative query (O19) scored -0.006, and for five more unrelated questions written for this check ("what is the capital of Australia", "how do I fix a flat bicycle tire", "explain quantum entanglement", "who wrote Pride and Prejudice", "best hiking trails in Colorado") at most 0.119. One-word queries scored lower than sentences on the note they named ("tea" 0.191 on the grocery list), so the floor was set at 0.15, between the strongest unrelated note (0.119) and the weakest related one (0.191), rather than nearer the positives. Six notes is a small sample, so the floor is configurable: `Ompa(semantic_min_similarity=...)` or `$OMPA_SEMANTIC_MIN_SIMILARITY`, and -1 turns it off. It applies by default only to all-MiniLM-L6-v2 (the `[semantic]` and `[semantic-lite]` model), because other models score on other scales; a custom `embedding_backend` has no floor unless one is set. Both changes can make a search return fewer results than `limit`, and may move the published LongMemEval-S numbers: notes that matched only through stopwords or scored under the floor no longer reach the ranking or add to a hybrid score. That benchmark was not re-run for this change.
- **A note written without `file_path` gets a name that ends on a whole word that carries meaning.** Found by the 2026-12-11 MCP smoke test (O2): `ao_write` named a preference note `Preference-smoke-test-20261211-the.md`, because the name was the first five words of the content after cutting it at 40 characters, so it could end mid-word or on "the". The name is now at most 5 whole words of the content and at most 40 characters (the same bounds as before), with punctuation removed as before, and trailing stopwords (the same list keyword search uses) are dropped: `Preference-smoke-test-20261211.md`. Why this rule: it keeps names as short and as safe as 1.3.0's (the characters allowed and the length are unchanged, and a single word longer than 40 characters is cut as before), it only ever removes words from the end, so names of notes that already ended well do not change, and dropping trailing function words is enough to stop names ending on "the", "is" or "of" without guessing at what the note is about. A name made only of stopwords keeps them, and an empty one is still `note`. Uniqueness is unchanged: a name already taken by a note with different content gets `-2`, `-3` and so on. Notes already written keep their names.
- **`ao_retrieve` (and `Ompa.retrieve`) says when it capped a request.** Found by the 2026-12-11 MCP smoke test (OE5): a call with `limit: 10` returned 5 hits and nothing said why. The bounds are unchanged (5 hits, 4000 characters per hit, 12000 in total, each at least 1); when a requested `limit`, `max_chars` or `budget_chars` was outside them, the result now has a short `note` such as "limit 10 was capped to 5 (the most is 5 hits, 4000 characters per hit, 12000 in total)." There is no `note` when nothing was changed, so existing callers see the same keys as before.
- **Search excerpts leave out the note's YAML frontmatter.** Found by the 2026-12-11 MCP smoke test (O6): an `ao_search` excerpt of a short note was the whole file, `---` fences, `date`, `tags` and `vault` included, while `ao_retrieve` already returned the body only. Excerpts come from the indexed text, which keeps the frontmatter (tags stay searchable), so the fix is applied to the excerpt and not to the index: the part of a keyword snippet that lies in the frontmatter is cut off, a snippet that matched only the frontmatter (a tag, the date) shows the start of the body instead, and a semantic chunk's excerpt is rebuilt from the body words of that chunk. `Ompa.search` does this for every result, so the CLI and the adapters get it too. Citations still come from the file itself: for a semantic hit whose chunk starts in the frontmatter the cited line and byte span now start where the body starts, so the span holds the excerpt that is shown; every other citation is unchanged.
- **Each note comes once in `ao_search` and `ao_retrieve`.** Found by the 2026-12-11 MCP smoke test on 1.3.0 (L-O17, L-O18): with semantic search on, the same note filled two of three result slots. The cause, a second spelling of the note's path in the index, was fixed separately on `main` (see the `rebuild-index` entry below), and the rerun on `main` showed no duplicates; this is the guard behind it. Results are merged by resolved path: the best score is kept, and a note found by keyword in one entry and by meaning in the other is reported as `hybrid`. When that leaves fewer results than asked for, the vaults are asked once more for as many extra results as were merged away.
- Browser demo: a visitor's own sandbox used in the last 30 seconds is no longer replaced by their next one, and when all five of a visitor's sandboxes are in use a sixth is refused instead of going over the limit. Before, a page call could lose its sandbox mid-call, and busy sandboxes let a visitor exceed 5. Found by Copilot's review of the same limit in the Locus demo on 2026-12-12; `tests/test_space.py` checks both.
- Browser demo: a date must be written YYYY-MM-DD. The page and the MCP tools accepted any form Python reads as a date, such as the ISO week date `2026-W25-1` or `20260615`, but the fact graph compares dates as text, so such a date was stored or queried in a form that sorts wrong and could return the wrong value. Found by an automated review of the MCP endpoint PR on 2026-12-12; `tests/test_space.py` checks both forms are refused.
- **`ompa demo` and the browser demo's forget now erase a subject that only facts mention.** OMPA's dry run counts files only, so `demo.forget_person` (and the demo page's Forget and MCP `forget`) treated a name added only with `kg_add` / `add_fact` as "nothing matches" and left its facts queryable. They now also count the facts that name the subject and erase them. Found by a code review of the MCP demo on 2026-12-12. `ompa.forget` itself already removed such facts; only the demo's check was wrong. Its dry-run report still counts files only.

### Changed
- **Installing `ompa[semantic-lite]` is enough to get hybrid search.** The default backend, `"auto"`, now uses the lite (fastembed) backend when sentence-transformers is not installed and fastembed is. Found by the 2026-12-11 MCP smoke test: with `ompa[semantic-lite]` installed and `OMPA_SEMANTIC_BACKEND` unset, search silently stayed keyword-only. The 1.3.0 entry below says the extra changes nothing "unless it is selected"; that was deliberate for a first release, but in practice the only reason to install the extra is to use it, and nothing told an agent that it was not in use. Explicit choices keep their meaning: `semantic_backend="lite"` or `OMPA_SEMANTIC_BACKEND=lite` selects it (and raises an `ImportError` naming the extra when it is missing), and when sentence-transformers is installed `"auto"` still uses it, as before. Which packages are installed is checked with `importlib.util.find_spec`, without importing them, and the lite backend no longer imports fastembed when it is constructed (about 0.4 s) but at the first search that embeds; so a keyword-only install, and every MCP call that does not search, starts exactly as fast as before. If the lite model cannot be loaded (for example no network for the first 87 MB download), the failure is logged once and search stays keyword-only for that process instead of retrying on every call. A keyword-only install is unchanged and never imports fastembed. Users who have both extras, or who relied on `semantic-lite` being installed but unused, should note the switch: the first search after upgrading builds the semantic index.
- **`ao_search` and `ao_retrieve` say which search ran.** Both now return a top-level `search` field: `hybrid` (semantic plus keyword), or `keyword`. When it was keyword only, `search_hint` says why: no embedding package is installed (with `pip install "ompa[semantic-lite]"`), or one is installed but its model could not be loaded (the server log says why). No hint is added when semantic search is available but the vault has nothing indexed yet. The existing `hint` for empty results is unchanged. In Python the same is `Ompa.last_search_mode` and `Ompa.semantic_unavailable_reason()`. Found by the same smoke test: nothing in a reply told the agent that search was keyword only.

---

## [1.3.1] - 2026-12-12

Patch release. It fixes the `vault_path` default in the MCP tool list, which made small local models and clients that fill in schema defaults send calls the server refused, doubled search results after `rebuild-index` on a vault opened by a relative path, and four ways an ordinary `forget` call could damage a vault in 1.3.0: a subject that names nothing, a file extension, a word in the folder that holds the vault, or one of OMPA's own field names. It also adds `ompa demo` and plainer MCP tool descriptions. Code and vaults from 1.3.0 keep working, and for most setups nothing needs to change after an upgrade; see the upgrade note for clients that pick a vault per call.

### Upgrade notes

- **The default tool list no longer shows `vault_path`.** With the `core` profile (the default), the 8 listed tools no longer list the optional `vault_path` argument. It is still accepted on every tool that had it and checked as before, and `--profile full` still lists it, now without a default. A client that builds its calls from the listed schema and needs a different vault per call should start the server with `--profile full`. Restart clients that read the tool list once at startup (`mcpo` does) to get the new list.
- **`forget` writes `REDACTED` without brackets in frontmatter.** A value it erases in a note's frontmatter now reads `REDACTED`, because `[REDACTED]` there is not valid YAML and made the note lose its frontmatter; note text keeps `[REDACTED]`. A number it erases in a JSON file becomes the string `"[REDACTED]"`.
- **`forget` leaves OMPA's own field names, the vault's folder and file extensions alone.** A subject such as `tags`, `rooms`, `md` or a word in the vault's path is now erased only where it is content (a note's name or text, a value, a fact), so such calls erase less than in 1.3.0, which damaged the vault. A subject legal hold on a file extension no longer holds every note.
- **`forget` and legal holds refuse a subject that names nothing.** A subject or alias with no letter or digit, or under 2 characters once spaces, `-` and `_` are left out (so `a-` too), is refused with an error, on a dry run too, and a non-text alias raises `TypeError`. A legal hold already stored with such a value now covers every note and fact until it is released. Details under Fixed.

### Added
- `glama.json` at the repository root (`$schema` plus maintainer `jmiaie`), so the Glama MCP listing can be claimed.
- **`ompa demo`: a one-command walkthrough on a throwaway vault.** It creates `./ompa-demo`, writes five sample memories about a made-up team (text written for the demo, MIT licensed) and runs four worked examples through the public API: finding a decision in a later session with a line citation, a fact that changes over time (`kg_add(..., supersede=True)` and `kg_query(..., as_of=...)`), a note edited on disk that `audit_verify` reports as drift and whose search citation says `matches_audit: False`, and `forget` on a person with the tombstone that remains. Each example prints the command behind it, and the output ends with what the demo does not show. `--dir PATH` picks the folder. The demo writes only inside that folder and refuses one it did not create; a second run needs `--reset`, which rebuilds the folder and refuses if it holds anything besides the vault. The demo prints a shorter view of each command's result. Search in the demo is keyword-only whatever extras are installed. Guide: `docs/guides/demo.md`. The examples are functions in `ompa/demo.py`, checked by `tests/test_demo.py`.
- Browser demo: the same four examples run on a public page, the [OMPA demo on Hugging Face](https://huggingface.co/spaces/jmiaie/ompa-demo), where every visitor gets a private sandbox that is deleted after about 30 minutes without use. Its source is in `space/` and is not part of the package; `tests/test_space.py` checks its handlers in a CI job of its own.

### Changed
- **MCP tool definitions.** Each `tools/list` description now says what the call returns, when to use it, and which other tool to use instead. Every parameter has a type and a description; defaults and caps match the handlers (search `limit`, retrieve character budgets, `dry_run`, `supersede`, and the rest). `vault_path` still has no schema default, and the core profile still omits it. Annotations add `idempotentHint`, false for `ao_write`, `ao_export`, `ao_import`, `ao_kg_add`, and `ao_forget`. Tool names, required parameters, and runtime behavior are unchanged. See `docs/guides/mcp.md#tool-annotations`.
- The MCP Registry description in `server.json` now reads "Memory an agent writes as markdown notes and cites by path and line. Dated facts. No LLM calls."
- Docs only. The related-projects tables on the docs home page and on the "OMPA vs raw Obsidian" page list OMPA and Locus, the two projects a reader can install. The "Locus vs OMPA" page and the PRD are worded to match.
- Docs only. `docs/why-ompa.md` is now a plain "OMPA vs raw Obsidian" page for users: the consulting-leads framing, the engagement table and the upsell line are gone, and it states that OMPA and Locus are MIT licensed and free to use. The README, the docs home page and the docs menu link it as "OMPA vs raw Obsidian".
- Docs only. The README credits now link MemPalace (github.com/MemPalace/mempalace, Milla Jovovich and Ben Sigman) and obsidian-mind (github.com/breferrari/obsidian-mind, Brenno Ferrari); the earlier links and the MemPalace author were wrong. The "Better ranking" bullet now says that Letta's archival-search API is level with OMPA and that the 30-question comparison has low power. `CLAUDE.md` and `docs/why-ompa.md` use the current tool count (25, with 8 listed by default); those two and `docs/ompa-vs-locus.md` use the `ompa` / `ompa-mcp` command names from 1.3.0, and the Locus example in `docs/ompa-vs-locus.md` uses three notes.

### Fixed
- **`forget` no longer damages a vault when the subject is one of OMPA's own field names or a folder above the vault.** The 1.3.1 release was held for this fix, with the two `forget` fixes before it, because in 1.3.0 an ordinary `forget` call can damage a vault. `forget("tags")` (or `date`, `vault` and other frontmatter field names) turned `tags:` into `[REDACTED]:` in every note, so every note lost its tags. `forget("rooms")` (or `wings`, `drawers`, `name` and other palace field names) renamed that field in `.palace/palace.json`, so every wing lost its rooms. In dual-vault mode, `forget` of a word in a folder above the shared vault rewrote the `imported_from` path of every imported personal note. A field name is now kept only where OMPA or Obsidian writes it: a top-level key in a note's frontmatter, or a field at its place in `palace.json` or a session log. The same word anywhere else is redacted: a wing or room named `Hall`, a nested or list frontmatter key, block text, a value, the note body. A value that is a path into a vault (`imported_from`, a drawer path) keeps the vault's folder at its start and its file extension; the same folder anywhere else is redacted. In frontmatter the marker is now the bare word `REDACTED`, because `owner: [REDACTED] Quince` is not valid YAML and made the note lose all its frontmatter, tags included; note text keeps `[REDACTED]`. JSON files are now read as JSON: a name that `palace.json` stores escaped (`Zo\u00eb`) is found, and a number that matches is replaced by the string `"[REDACTED]"` (`forget("40213")` and `"id": 40213`). A file that is not valid JSON, repeats a key or nests too deeply is redacted as plain text, as before. A JSON file that `forget` changes keeps its indentation and non-ASCII characters; its numbers are written back in Python's form (`1.10` becomes `1.1`), and two names that redact alike stay two entries. A file whose only match was a kept field name or vault folder is not counted or rewritten. A note whose search excerpt matched only that way is put back in the keyword index, and in the semantic index when that is loaded; otherwise it returns at the next refresh.
- **`forget` matches a subject against what a note is called, not against where the vault lives or a file's extension.** The 1.3.1 release was held for this fix, because in 1.3.0 both cases below destroy data in a vault that is otherwise in order. `forget("MD")` (any subject equal to a file extension such as `md`, `json` or `txt`) renamed every note to `name.REDACTED`, so the notes left the vault and search, and deleted every fact taken from a note. `forget` of a word that appears in the folder holding the vault, for example `forget("Kai")` on a vault under `/home/kai/`, deleted every fact taken from a note, redacted nearly every audit entry for good, and removed every note from the search indexes until the next search indexed them again. A path is now matched relative to the vault (also when the vault is reached through a symlink), and a match that lies wholly in a file's extension does not count; a renamed note keeps its extension. Knowledge-graph sources, search-index entries and subject legal holds are matched the same way, so a hold on `MD` no longer holds every note. Audit entries are matched on their values, with paths in the same form, and no longer on OMPA's own field names, so `forget("source")` no longer redacts every fact entry. A match that runs into the extension still counts: `forget("acme.md")` still erases `dana@acme.md` and renames `contacts/acme.md`, and a hold on `acme.md` still holds that note. A subject in a note's name, its text, a fact, a nested value of an audit entry or a search index entry is erased as before. `forget` also no longer removes empty folders inside `.git` or `.palace` whose name matches the subject.
- **Search no longer returns each note twice after `ompa rebuild-index` on a vault opened by a relative path.** This includes the default `.` when the command is run inside the vault folder, and `Ompa(vault_path="./vault")` in code. `rebuild_index` walked the vault from the path as given and stored relative paths, while `write()` and search use the absolute path, so the next search added every note a second time. The same happened to the semantic index on first use, and to a note indexed by the `post_tool` hook. Opening the vault through a symlink (for example under `/tmp` on macOS) doubled the index the same way. All of them now use the resolved absolute path. An index that 1.3.0 already doubled repairs itself at the next search: an entry that is a second spelling of a note in the vault is dropped (in the semantic index, only once the note has its own vectors, so a failed embedding does not take the note out of semantic search). Running `ompa rebuild-index` once also clears it. `qmd_query()` now refreshes from the absolute path too. No note is changed by the bug or by the fix; only the search indexes under `.palace/` are affected.
- **`forget` refuses a subject that names nothing, instead of rewriting the vault.** A subject or alias with no letter or digit is now refused with an error before anything is read or changed, on a dry run too. In 1.3.0 and earlier a subject made only of spaces, `-` and `_` (for example `---` or `__`) matched wherever two punctuation or space characters meet: `forget` wrote `[REDACTED]` many times into every note, into `palace.json` and into the session logs, redacted every audit entry, and deleted knowledge-graph facts that had no source note. It was reachable from `Ompa.forget()`, the `ompa forget` command and the `ao_forget` MCP tool, which is in the default tool list (the tool does a dry run unless `dry_run` is false). Other subjects with no letter or digit, such as `...` or emoji only, did not rewrite everything, but replaced those characters wherever they stood alone; they are refused as well. A subject or alias that is not text (for example `null` in the `aliases` of an `ao_forget` call) is refused with a `TypeError`; before, `null` became the word "None" and erased every "none" in the vault. Spaces, `-` and `_` no longer count toward the 2-character minimum, so `a-` is refused like `a`. `ompa forget` reports the refusal as a usage error (exit code 2) and no longer prints a traceback. Names with punctuation in them, such as `C#`, `AT&T` and `R2-D2`, are erased as before.
- A legal hold on a subject must name something too: `add_legal_hold` (and `ompa hold add`, as a usage error) refuses a subject value with no letter or digit or under 2 characters. Holds already stored in `policies.json` match as they did in 1.3.0, with two exceptions. A value under 2 characters, which 1.3.0 accepted and which then made every overwrite, delete, retention run and erasure fail with an unrelated error, and a value with no word at all such as `---`, which 1.3.0 matched almost everywhere, now cover every note and fact, `forget` included, until the hold is released. The refusal is the usual legal-hold error naming the hold, and OMPA logs a warning that says why.
- Browser demo (`space/app.py`), wording only: the tamper check line now reads "Audit log intact (chain OK)", so it matches the note under it, and the introduction says where the other tabs are on a narrow screen.
- Opening several OMPA instances on a new vault at the same moment could fail with `sqlite3.OperationalError: database is locked` while one of them switched a store to WAL mode; SQLite can refuse that switch at once instead of waiting. The keyword index, knowledge graph, audit log and migration now retry the switch for up to 30 seconds (`ompa._sqlite.enable_wal`). In a stress test of 24 threads opening a new keyword index together, 3 of 1,000 rounds failed before and 0 of 1,000 after.
- MCP: the core tool list no longer lists `vault_path`, and no tool advertises `"."` as its default any more. That default was wrong: when a call leaves `vault_path` out, the server uses `OMPA_VAULT_PATH`. Small local models copied `"."` into their calls, and clients that fill in schema defaults (`mcpo`) always sent it, and the server refused those calls with `Invalid vault_path` unless it had been started inside the vault. The argument is still accepted on every tool that had it and checked as before (an empty value is still refused), and `--profile full` still lists it (without a default). Found by the local models test in `benchmarks/published/2026-12-11-local-models/`; with the README's command, Qwen2.5 3B went from 11 of 24 tasks to 18 of 24 (measured on an earlier build of this fix with the same core tool list).

### Documentation

- Local models guide, [docs/guides/local-models.md](https://github.com/jmiaie/ompa/blob/main/docs/guides/local-models.md): setup for llama.cpp, LM Studio, Jan, Open WebUI (through `mcpo`) and Ollama, with what was run and what is only matched to vendor documentation. Includes a tool-calling test of the 8 core tools with four small local models, and a known issue in 1.3.0: the tool list advertises `"."` as the `vault_path` default, which small models and `mcpo` send back, so calls are refused with `Invalid vault_path` unless the server is started from inside the vault. This release fixes it (see Fixed). Scripts and transcripts: `benchmarks/published/2026-12-11-local-models/`.
- Local models guide: new section "After the fix (1.3.1)" with the same test run again on `main` after the `vault_path` fix, and which way did better for which model. With the folder workaround, 1.3.0 still did a little better for Qwen2.5 3B (43 of 48 runs against 38 of 48 over six seeds); test builds that list `vault_path` again got 40 and 42, so none is in a release. Method, transcripts and the test builds: `benchmarks/published/2026-12-12-after-the-fix/`.
- Local models guide: records why no setting brings back the 1.3.0 tool list ("Why there is no switch for the old tool list"): the old list did better only with the folder workaround, and turned on without it calls are refused with `Invalid vault_path` again.

---

## [1.3.0] - 2026-12-11

Feature release. Code written for the 1.2.1 Python API keeps working. Four things behave differently after an upgrade and are listed first.

### Upgrade notes

- **Core is now the default MCP tool profile; add `--profile full` for everything.** The MCP server lists 8 tools unless told otherwise: `ao_session_start`, `ao_search`, `ao_retrieve`, `ao_write`, `ao_kg_query`, `ao_kg_add`, `ao_status` and `ao_forget`. 1.2.1 listed every tool. To get every tool back, start the server with `--profile full` (for example `ompa-mcp --profile full`, or `"args": ["-m", "ompa.mcp_server", "--profile", "full"]`) or set `OMPA_MCP_PROFILE=full`. The server prints this hint on stderr at startup, and a call to a tool outside `core` returns an error that says the same.
- **A call to a tool outside the active profile leaves no audit-log entry.** It is refused before the permission check, so there is no `access.denied` entry for it. Tools that run are checked and logged as before.
- **`OmpaReader` (LlamaIndex) loads more folders by default.** It now also loads notes outside `brain/`, `work/`, `org/` and `perf/`, such as `reference/` and notes at the top level of the vault. Pass `include_other=False` for the 1.2.1 behaviour. `thinking/` and `templates/` are still not loaded.
- **The `langchain` extra needs `langchain-core>=0.3`** (was `>=0.2.0`).

Smaller visible changes: the `ao search` table shows a relative score, the MCP server writes a note on stderr for arguments it does not recognize, and `OmpaVaultRetriever` node ids are note paths. Each is described below.

This release also brings the published package in line with the README's tool count: with `--profile full` the server lists 25 tools. 1.2.1 on PyPI lists 24, because `ao_retrieve` was added after it.

### Added
- **`ompa[semantic-lite]`: semantic search without PyTorch.** A new extra installs fastembed (ONNX Runtime) and runs the same `all-MiniLM-L6-v2` model as `ompa[semantic]`. Select it with `Ompa(semantic_backend="lite")` or `OMPA_SEMANTIC_BACKEND=lite`; nothing changes unless it is selected, and fastembed is not imported otherwise. Selecting it without the extra raises an `ImportError` naming the extra. Measured 2026-12-11 (Linux, Python 3.12, `uv pip install --no-cache`): 41 packages and 203 MB installed, against 68 packages and 5,586 MB for `ompa[semantic]` with default PyPI resolution; 87 MB model download. On LongMemEval-S (470 questions) hybrid search with it scored R@5 0.9787 and MRR@10 0.9305, against 0.9702 and 0.9191 keyword-only, and returned the same top-10 lists as `ompa[semantic]` on all 104 questions where both were run. The model2vec candidates scored below keyword-only on MRR@10 and were not shipped. See `docs/guides/semantic-lite.md` and `benchmarks/published/2026-12-11-semantic-lite/`.
- The semantic index now refuses vectors built by a different model. A backend that names its model (`index_model`, as the lite backend does) tags `index_meta.json`; an index whose tag does not match is not loaded and is rebuilt with the current backend. Backends without `index_model`, including the default and custom backends such as NIM, keep the existing `all-MiniLM-L6-v2` tag, so their indexes load as before.
- `benchmarks/longmemeval_s.py run --semantic-backend {auto,lite}`.
- **MCP tool profiles.** `--profile {core,full}` on `ompa-mcp` / `ao-mcp` / `python -m ompa.mcp_server`, and `$OMPA_MCP_PROFILE`; the flag wins. `core` (the default) lists `ao_session_start`, `ao_search`, `ao_retrieve`, `ao_write`, `ao_kg_query`, `ao_kg_add`, `ao_status` and `ao_forget`. `full` lists every tool. Calling a tool outside the active profile returns a tool error naming the tool and `--profile full`. An unknown profile exits with status 2 and a message on stderr. Unrecognized arguments are still ignored, now with a note on stderr. A profile is not a permission check: ACLs and the audit chain apply to every tool that runs, as before. The Python functions `handle_list_tools()` and `handle_call_tool()` still cover every tool unless given a `profile`. A call to a tool outside the profile is refused before the ACL check, so it leaves no `access.denied` audit entry. The server does not answer `-h`/`--help`: like other unrecognized arguments they are ignored, so stdout stays JSON-RPC only. Measured `tools/list` result as the server sends it: 6,723 bytes for `core`, 16,188 bytes for `full` (about 1,680 and 4,047 tokens by a chars/4 estimate).
- **MCP tool annotations.** Every tool in `tools/list` has `annotations` with `title`, `readOnlyHint` (true for the tools that need `read` permission in `TOOL_PERMS`, except `ao_session_start`, which fills an empty knowledge graph), `destructiveHint` (true for `ao_write`, `ao_export`, `ao_import`, `ao_kg_add`, `ao_sync` and `ao_forget`) and `openWorldHint` (false for every tool). The protocol version the server reports is unchanged (2024-11-05); annotations came in 2025-03-26, so some clients may ignore them. See `docs/guides/mcp.md#tool-annotations`.
- **`ompa` and `ompa-mcp` commands.** The package now installs `ompa` (the same CLI as `ao`) and `ompa-mcp` (the same MCP stdio server as `ao-mcp`), so the commands carry the package name. `uvx ompa --help` works without `--from`; the server is `uvx --from ompa ompa-mcp`, because `uvx` looks for a package named after the command and there is no `ompa-mcp` package on PyPI. `ao` and `ao-mcp` keep working. `server.json` launches `ompa-mcp`; the MCP Registry listing picks this up when 1.3.0 is published there.
- **`--version`.** `ompa --version`, `ao --version`, `ompa-mcp --version` and `ao-mcp --version` print `ompa <version>` and exit 0.
- **First-run hints.** When `ao search` finds nothing it now says why: `No notes in this vault yet. Add one with: ao write-note "..."` for an empty vault, or `No matches. Try fewer or different words.` when the vault has notes. The MCP tools `ao_search` and `ao_retrieve` add an optional `hint` string with the same meaning, only when there are no results. Existing keys are unchanged. `Ompa.has_notes()` tells the two cases apart and stops at the first note.
- `ao_search` results carry a 1-based `rank`. `score` is unchanged.
- **Time-aware query expansion (opt-in, off by default).** `Ompa.search(..., time_expand=True, reference_date=...)` and `Ompa(time_expand=True)` parse "last week", "in March", "March 2023", "2023-03-15", and before/after/until/since applied to those. Notes whose frontmatter `date` falls in a window of at most 45 days are boosted by the same reciprocal-rank fusion as `temporal=True`. Month names the query does not already contain are appended for keyword matching. A query with no time reference returns the normal ranking. `event_anchors=True` also resolves "before the trip" against the earliest dated hit; it is off because on LongMemEval-S it lowered MRR and R_all@5 (see below).
- **Contextual keyword indexing (opt-in, off by default).** `Ompa(contextual_index=True)` prepends the file name, the first heading or file stem, and the frontmatter date (ISO and month name) to each note before BM25 indexing. The note file is not modified. `OMPA_CONTEXTUAL_INDEX=1` and `OMPA_TIME_EXPAND=1` turn the two flags on for the MCP server.
- **Bounded retrieve-then-read.** `Ompa.retrieve` and the MCP tool `ao_retrieve` search and return a slice of each hit: at most 5 hits, 4000 characters each, 12000 in total. `ao_search` accepts `time_expand`, `reference_date`, and `event_anchors`, all off unless the caller sets them.
- **Superseded facts (opt-in).** `KnowledgeGraph.add_triple(..., supersede=True)` and `ao_kg_add` close other open values of the same subject and predicate (`valid_to` is the day before the new fact). `history()` and `ao_kg_query(include_superseded=True)` return closed intervals with `superseded: true`. The default still keeps two current values of one predicate.
- Opening a keyword index records whether contextual indexing is on. Concurrent first opens use `INSERT OR IGNORE`, so one of them no longer fails the unique constraint and drops a write.
- **Framework integrations guide and examples.** New docs page `docs/guides/integrations.md` covers the LangChain, LlamaIndex and OpenAI Agents SDK adapters, with one runnable example each that needs no API key: `examples/langchain_agent/retriever.py` (new), `examples/langchain_agent/ompa_memory.py` (rewritten), `examples/llamaindex/reader_and_retriever.py` and `examples/openai_agents/hooks_demo.py`. Adapter tests in `tests/test_adapters.py` skip when the framework is not installed.
- **`openai-agents` extra.** `pip install "ompa[openai-agents]"` installs `openai-agents>=0.2` for `OmpaAgentHooks`.
- `enable_semantic` argument on `OmpaRetriever` and `OmpaVaultRetriever` (default `True`, as before), and `include_other` on `OmpaReader` (see below).

### Changed
- **README restructure.** The first screen is now the pitch ("Give your agent a memory it can write and cite"), an OMPA-or-Locus chooser, one benchmark line, a `uvx --from ompa ompa-mcp` install, a demo GIF (`docs/assets/demo.gif`) and a "Works with" row. The benchmark lead is LongMemEval-S R@5 0.970 out of the box (keyword, no ML dependencies) and 0.981 with `[semantic]` (hybrid), instead of leading with the hybrid number alone. The Benchmarks table adds the `[semantic-lite]` row (0.9787), and the Install section shows `uvx --from "ompa[semantic-lite]" ompa-mcp` with `OMPA_SEMANTIC_BACKEND=lite` for hybrid search over MCP without PyTorch. A new Install section gives the `uvx` form for Claude Desktop, Claude Code, Cursor, VS Code, Codex and Windsurf. The quick start uses the `ompa` command. The long sections moved to docs pages without losing content: `docs/setup.md` (setup in detail and the opt-in ranking switches), `docs/features.md` (hooks, message types, the MCP tool table, audit memory, dual-vault, CLI reference, framework table, comparison), `docs/architecture.md` and `docs/benchmarks.md`. The README went from 575 lines to about 330. No code behaviour changed.
- `demo.cast` is re-recorded from the current quick start by `docs/assets/make_demo.py`, so its title no longer carries the project's old name.
- Docs: the MCP tool table says what `ao_sync` does over MCP (rebuild the knowledge graph, palace and search index); pushing to git, rsync or S3 is the CLI's `sync`. The "Why OMPA" list says 25-tool MCP server, matching the server.
- **The MCP server serves the `core` profile by default** (8 tools instead of every tool). See the upgrade notes above.
- **Readable scores in the CLI.** The `ao search` table shows `Rel. score`, each hit's score divided by the top hit's (top hit = 1.00), instead of the raw score. A one-note vault used to show `1e-06`, because SQLite FTS5 gives a word found in at least half the notes a tiny IDF. Display only: ranking and the underlying scores are unchanged, and MCP `score` is the raw value as before.
- **No warning for the keyword-only default.** A missing `sentence-transformers` is logged at DEBUG instead of WARNING, so `ao search` and the MCP server no longer print `Semantic search unavailable` on every keyword-only search. A model that is installed but fails to load still logs a warning.
- **`OmpaReader` loads more folders by default.** Notes outside `brain/`, `work/`, `org/` and `perf/` (for example `reference/`, or notes at the top level of the vault) used to be skipped. They are now loaded unless you pass `include_other=False`; `thinking/` and `templates/` are never loaded. The folder flags now look at the path inside the vault, so a vault that itself sits under a folder named `work` is filtered correctly.
- The `langchain` extra now requires `langchain-core>=0.3` (was `>=0.2.0`): `OmpaRetriever` is now a pydantic v2 `BaseRetriever` subclass.
- `OmpaVaultRetriever` node ids are the note path instead of a random id, and node metadata includes `score`.

### Fixed
- **`OmpaAgentHooks` works with current OpenAI Agents SDK releases.** It is now an `agents.AgentHooks` subclass; `openai-agents` 0.27 rejected it with `TypeError: Agent hooks must be an AgentHooks instance`. Tool calls now reach `Ompa.post_tool` through the SDK's `on_tool_end` hook (the old `on_tool_call_result` was never called by the SDK and stays as an alias), with the call's arguments when the SDK provides them. Running the same `Agent` again replaces the injected vault context instead of appending another copy, and callable (dynamic) instructions are left alone.
- **`OmpaRetriever` is a real LangChain `BaseRetriever`** when `langchain-core` is installed, so it is a Runnable and works in LCEL pipes (`retriever | format_docs`), `batch` and `ainvoke`. `get_relevant_documents` / `aget_relevant_documents` keep working, including on `langchain-core` 1.x, which removed them from `BaseRetriever`. Without LangChain it still returns dicts.
- **`OmpaVaultRetriever` is a real LlamaIndex `BaseRetriever`** when `llama-index-core` is installed; `retrieve` and `aretrieve` accept a string or a `QueryBundle`.
- **Wrap-up with a relative vault path.** `Ompa(vault_path="some/relative/dir").stop()` (and the adapters, whose default vault path is `"."`) logged `StopHook failed: ... is not in the subpath of ...` and returned an empty wrap-up. The stop hook now resolves the vault path first. `OmpaReader` had the same problem and returned absolute `source` paths for a relative vault path; it now returns paths inside the vault.
- **Token counting offline.** With `tiktoken` installed but its encoding file not downloadable (no network), every `count_tokens` call, which the lifecycle hooks make often, tried the download again and waited on it before falling back to the word heuristic. A failed encoding is now remembered for the process, and loaded encodings are reused.

### Measured
On LongMemEval-S (n=470, keyword only, 2026-12-01) the default keyword top-10 is identical to the pre-change run on every question (R@5 0.9702). `time_expand` plus contextual indexing: R@5 0.9766 (+0.0064 [−0.0043, +0.0170], not significant); temporal-reasoning R@5 0.9449 → 0.9843 (+0.0394 [+0.0079, +0.0709], significant). Contextual indexing alone does not change R@5 or MRR. `event_anchors=True` changes MRR by −0.0127 [−0.0257, −0.0012] and R_all@5 by −0.0255 [−0.0426, −0.0106]. Hybrid was not re-run. See `benchmarks/published/2026-12-01-retrieval/`.

---

## [1.2.1] — 2026-11-18

Follows 1.1.1 directly: there is no 1.2.0 release.

Security and correctness release, with faster MCP calls on large vaults. Three changes alter existing behaviour and are marked **Upgrade note** below: the MCP server only opens vaults it was configured for, retention ages notes by write time, and the knowledge graph closes facts a note no longer states.

Measured on 10,000 notes (`benchmarks/README.md` section 5; 4 vCPU). Keyword-only: `ao_session_start` 1,769 → 308 ms, `ao_status` 906 → 268 ms, `ao_search` 128 → 14 ms for searches within a second of each other and 132 → 53 ms otherwise. With `ompa[semantic]`: `ao_search` 253 → 26 ms and 174 → 67 ms.

### Security
- **The MCP server only opens vaults its operator configured.** Every tool took `vault_path` from the client and the only check rejected `..` and the exact string `/`, so a tool call could name any directory: `ao_write` would write a file there and `ao_search` would return the text of every markdown file under it. The server now opens only its default vault (`OMPA_VAULT_PATH`, else the working directory) and directories under the new `OMPA_VAULT_ROOTS` (a list separated by `:` on POSIX, `;` on Windows). Paths are compared after resolving symlinks, a filesystem root is never accepted (`//` and `/.` used to pass), and the same check covers `shared_vault_path` and `personal_vault_path`. **Upgrade note:** if your client passes a `vault_path` other than the server's default vault, set `OMPA_VAULT_PATH` to it or add its parent directory to `OMPA_VAULT_ROOTS`.
- The `ao_write` MCP tool only writes markdown notes (`*.md`) outside hidden folders, so it can no longer replace `.palace/acl.json`, `.palace/policies.json` or files under `.git/`. `Ompa.write()` is unchanged.
- `export_to_shared()` checks `read` on the personal vault before returning its preview. The check ran only on the export itself, so a principal denied `search` on the personal vault could still read the first 500 characters of a note through the preview.
- The export sanitizer recognises current credential formats: `sk-proj-` and `sk-ant-` keys, GitHub tokens, Slack tokens, AWS and Google key ids, JWTs, bearer tokens, PEM private keys and `name = value` pairs such as `aws_secret_access_key`. It caught 1 of 8 of these before. Frontmatter is now sanitised too; it was exported untouched. Redaction is still best effort.
- `post_tool()` only indexes notes that are inside one of the instance's vaults. It used to add whatever path the tool call named to the vault's knowledge graph and search index, so a file elsewhere on disk became searchable. In dual-vault mode a note in the personal vault is now indexed there rather than into the shared vault. A vault-relative path is accepted.
- **`ao_write` checks where a name leads, not only how it is spelled.** `work/note.md` could be a symlink to a hidden or non-markdown file inside the vault and was written through.
- **A null or non-string `vault_path` is refused.** It skipped the vault check and was then opened as the working directory.
- **Note saves use an exclusively created temporary file.** The name was predictable (`.<note>.<pid>.tmp`), so a symlink left under it was written through to its target.
- **The export sanitizer redacts a credential whatever YAML made of it.** `password: 123456` is an integer and was exported unchanged.

### Changed
- **Retention ages notes by when they were written, not by their frontmatter `date`.** The date is part of the note, so the writer decided when the note expired: a note dated 2099 was never deleted, and a back-dated note (which `write(date=...)` creates on purpose) was deleted on the next run. Age is now the file's modification time, or the last write recorded in the audit log when that is earlier. Facts were already aged by recorded time. **Upgrade note:** notes imported with an old `date` but a recent mtime now expire later than before.

### Performance
- **Session start, wrap-up, status and orphans read each note once.** They parsed every note's YAML frontmatter, twice for session start and wrap-up, to count notes, orphans and brain notes. Statistics now parse YAML only for notes whose frontmatter can change the answer (it mentions `wing`, or holds a `[[`), and the file listing reads no notes at all. Results are identical; 3.4–6.3× faster at 1,000 and 10,000 notes. New `Vault.note_paths()` and `Vault.orphan_paths()` for callers that need paths only; `find_orphans()` still returns notes.
- **The MCP server checks a vault for outside edits at most once a second, not before every search.** Each tool call builds its own `Ompa`, so every `ao_search` began with a walk of the whole vault: a 132 ms call around a 23 ms search at 10,000 notes. The time of the last check is now kept for the life of the server process. Notes written through OMPA are still searchable at once, and with `ompa[semantic]` a write, edit or delete through OMPA makes the next search check the vault first, so the note's embedding is never behind. A note edited in another program can take up to `OMPA_INDEX_REFRESH_SECONDS` (default `1`) to appear. Set it to `0` for a check on every search, as before. `Ompa(refresh_clock=...)` gives library code the same sharing; without it an instance behaves as it did.
- **Keyword search no longer scores every note that a question's common words match.** A question is mostly words found in most notes ("what", "did", "the"), so every note matched and SQLite scored each one: 19 of the 21.6 ms that ranking took at 10,000 notes. FTS5 gives a word found in at least half the notes a weight of one millionth. On an index of 2,000 notes or more the notes are therefore ranked by the query's rarer words first, and only those that could still reach the results are scored by the whole query. Rankings, scores and excerpts are identical, and the search scores every match as before whenever that cannot be shown (too few notes match a rare word, or too many are left in the running). Ranking at 10,000 notes: 21.6 → 7.3 ms; the whole keyword search on a resident `Ompa`: 23 → 7.8 ms. Smaller vaults take the same path as before.
- **The MCP server keeps each vault's loaded semantic index between calls** (up to four vaults). Every search by a new `Ompa` read and parsed the whole index again: 32 ms at 10,000 notes, as long as the search. A kept index is reused only while it still holds exactly what the files on disk hold, so a change made by another process is loaded before it is searched; `forget()`, retention and `delete_note()` also drop the kept copy, so no erased text stays in memory. With `ompa[semantic]` at 10,000 notes, this and the change above take `ao_search` from 67 to 25 ms and the same search on a resident `Ompa` from 38 to 19 ms (253 → 26 ms and 40 → 22 ms against 1.1.1). `Ompa(semantic_cache=...)` gives library code the same sharing; `SemanticIndex.in_step_with_disk()` is new.
- **Walking a vault is about 3× faster** (10,000 notes: 90 → 28 ms; 50,000: 482 → 152 ms). New `ompa.vault.walk_notes()` never enters an excluded folder and builds no `Path` object per file. It returns the same notes in the same order as the `rglob` it replaces.
- **Keyword search ranks before it builds excerpts when notes are long.** One statement did both, so SQLite built a snippet for every note that was in the top results at any point of the scan, and a snippet re-reads its whole note. For 5 results from 50 notes of 1,700 words: 4.0 → 1.7 ms. Hybrid search ranks the keyword side without excerpts and builds them only for the results it returns (ranking 20 of those notes: 7 → 0.4 ms). Rankings and scores are unchanged, and vaults of short notes take the same path as before. `KeywordIndex.search(..., excerpts=False)` and `KeywordIndex.fill_excerpts()` are new.
- `Vault.search_by_name()` loads only the notes whose names match; it loaded every note first.
- New `benchmarks/mcp_latency.py` measures whole MCP tool calls on a reference vault (roadmap item L3).

### Fixed
- **A note stored without a `file_path` can be found again.** `write()` asked the classifier where the note belongs, and the classifier answers `thinking/` for anything it cannot place, which is most plain statements ("Alice prefers morning meetings"). `thinking/` is scratch space that search, the knowledge graph and note listings leave out, so a memory stored through `ao_write` without a path was never returned by `ao_search`. Such notes now go to `brain/`; notes the classifier can place still go to their folder, and the classifier's own answer is unchanged. A note written to `thinking/` by an explicit `file_path` is still written there and is no longer added to the search index by the write (it used to be found until the next check of the vault and then not). **Upgrade note:** notes that earlier versions filed under `thinking/` are still there; move the ones you want searchable to `brain/`.
- **`Ompa.write()` without a `file_path` no longer replaces a different note.** The file name comes from the note's first five words, so two notes that opened the same way ("Summary of the conversation with ...") landed on one file and the first was lost. A name already taken by different content now gets a numeric suffix (`-2`, `-3`, ...); identical content reuses the file, so a retried write does not duplicate.
- **The knowledge graph follows the vault.** `populate_from_note()` only ever added facts, so a link or tag removed from a note stayed a current fact for ever. When a note is re-read, facts derived from it (`links_to`, `has_tag`, `in_folder`, `in_subfolder`, `created_on`) that it no longer states are closed: `valid_to` is set to the day before the note last changed and the row is kept, so point-in-time queries for earlier dates are unchanged. Facts added with `add_triple()` are never touched. With auditing on, each closure is logged as `fact.invalidate`. **Upgrade note:** readers of the graph should see `docs/kg-schema-v1.md`: a fact added and withdrawn within a day has `valid_to` earlier than `valid_from`.
- **`forget()` no longer merges notes.** Two notes whose paths redact to the same name (`ada-lovelace review.md` and `Ada Lovelace review.md`) were written to one file and the first note's content was lost; the same happened when the redacted name already existed. The later file now gets a numeric suffix.
- `search(wing=..., room=...)` is a filter. When nothing matched it returned the unfiltered results, and it matched against the absolute path, so a vault stored under a folder with the wing's name matched every note. It now matches the path inside the vault, case-insensitively, looks further down the ranking before filtering, and returns an empty list when nothing matches.
- `write()` to an existing note keeps the frontmatter it does not set. `description`, `status`, `owner` and the original `date` were dropped on every rewrite.
- Notes are saved atomically (temporary file, then rename), so an interrupted write leaves the previous version rather than a truncated file.
- MCP server: `ping` and unknown methods are answered (they got no reply, so a client waited), failed tool calls set `isError` and include the error message, and `ao_write` accepts `tags` as an array as well as a comma-separated string.
- `RsyncBackend` passes `--update`, so `pull` no longer replaces notes that are newer locally. The documented "pull, then push" overwrote local edits with the remote's older copies. `update=False` restores the old behaviour.
- `RsyncBackend` counts files. `files_changed` counted rsync's header and summary lines, so a sync that sent nothing reported changes and every count was a few too high, and `status()` left out any note whose name began with "sent", "total" or "sending". Counts now come from rsync's itemized output: files sent and files deleted, not folders.
- **Folder exclusions match path components.** `.git`, `.claude` and `thinking` were matched as substrings of the absolute path, so a vault stored under `~/.claude/`, `.github/` or any directory containing "thinking" indexed no notes at all (empty search, empty knowledge graph, empty audit baseline), and a note named `Rethinking auth.md` was skipped. New helper `ompa.vault.is_excluded()`; a pattern may also name a folder path such as `work/archive`.
- `search(wing=…)` and `search(room=…)` look as far down the ranking as it takes. With a hundred better-ranked notes elsewhere, a match in the wing asked for was never reached.
- Two writers whose auto-named notes open the same way no longer land on one file: the name is claimed before the note is written.
- `write(tags=[])` clears a note's tags; `tags=None` (and an MCP call without `tags`) keeps them. An empty list used to keep them too.
- Graph retraction only closes facts that were read from a note (they carry the hash of what was read). A fact an agent added with the note as its `source` was closed as well. Facts read by versions before 1.1.0 carry no hash and are left as they are until a note states them again.
- A fact that two notes with the same name both state stays current until both withdraw it.
- A relative path given to `post_tool()` finds the note in the vault that has it, not the first vault it could belong to.
- The refresh clock and the index cache treat one vault as one vault, however its path is spelled (relative, absolute, through a symlink), and an edit made without the embedding model always makes the next search check the vault.

---

## [1.1.1] — 2026-11-12

Backwards-compatible release. New ranking features are opt-in; default search results are unchanged from 1.1.0.

### Added
- **Date-aware ranking (opt-in, off by default):** `Ompa.search(..., temporal=True, reference_date=...)` and `Ompa(temporal_ranking=True, temporal_depth=100)`, in the new module `ompa/temporal.py` (standard library only). Notes whose frontmatter `date` falls in the window a point-in-time phrase refers to ("3 weeks ago", "last Tuesday", ...) are boosted by RRF. Duration ranges are ignored, and there is no recency prior. On LongMemEval-S (n=470) the overall change is +0.003 MRR (not significant); temporal-reasoning gains +0.025 (significant). See `benchmarks/published/2026-11-12-temporal/`.
- `Ompa.write(..., date="YYYY-MM-DD")`: set the note's frontmatter date explicitly (the default is still today).
- **KG schema contract v1** (`docs/kg-schema-v1.md`, `ompa/kg_schema.py`): documented triple/entity tables, provenance columns, reserved predicates, versioning and migration rules. New and existing knowledge graphs are stamped `PRAGMA user_version = 1`; a newer version logs a warning.
- MCP Registry manifest `server.json` (version 1.1.1) and the `mcp-name` ownership marker in the README.
- The MCP server reads `OMPA_VAULT_PATH` as the default vault when a tool call omits `vault_path` (already documented in `docs/guides/mcp.md`, previously ignored). The same traversal checks apply.
- Bundle docs: `docs/PRD.md`, `docs/ROADMAP.md`.

### Changed
- Documentation URL in package metadata now points to the docs site (https://jmiaie.github.io/ompa/) now that GitHub Pages is live. PyPI shows it from 1.1.1 on (1.1.0 links to the repo `docs/` folder).
- README: added a docs-site badge.
- README: Graphiti on Gemini, reasoning high (n=30, 0 ingest errors, $0), beside the existing minimal-reasoning Gemini row. Label: `gemini-3.5-flash-lite, reasoning high; different LLM setting, not directly comparable`. Default R@5 0.500, MRR 0.467 (1/30 empty searches; minimal was 19/30); cosine floor removed R@5 0.633, MRR 0.539. Paired bootstrap (B=10,000, seed 20261020) vs Graphiti `gpt-4o-mini`: MRR p=0.7622 default and p=0.9324 floor removed (no significant difference, and not evidence of equivalence). Vs minimal Gemini: MRR p=0.0026 and p=0.0054 (significant).

---

## [1.1.0] — 2026-10-24

First PyPI release built from this repository (`jmiaie/ompa`); 1.0.4–1.0.8 on PyPI were built from the
`ompa/` folder of `jmiaie/MicapAiLabs`. Everything below ships in 1.1.0. The public API is backwards
compatible; new features are opt-in except content keyword search, which replaces file-name matching
when `ompa[semantic]` is not installed.

Measured results (all in `benchmarks/README.md`, with method, machine and caveats):
- Search is 8–24× faster at 1k–50k notes (hybrid p50 17.4 → 2.1 ms at 1k, 185 → 9.4 ms at 10k, 1,061 → 44 ms at 50k; synthetic corpus, stub embedder).
- Temporal KG point-in-time accuracy 0.895 → 1.000 (20-seed Monte Carlo).
- LongMemEval-S (n=470) R@5: hybrid 0.979, keyword-only 0.970 (no ML dependencies).
- Audit tamper Monte Carlo: 24,998/24,998 effective tampers detected unsigned and 25,000/25,000 with HMAC, 0 false positives. A full consistent chain rewrite by an attacker without a key is detected only against an externally anchored head (1,500/1,500 with an anchor, 0/1,500 without).
- Python classifiers now list 3.10–3.13, the versions CI tests.

### Added

- **Tamper-evident audit memory (opt-in, stdlib-only).** See `docs/AUDIT.md`.
  - `ompa.audit.AuditLog`: append-only, hash-chained log in `.palace/audit.sqlite3`. It records every memory mutation: note write/edit/delete/observed, fact add/merge/invalidate/delete, forget, retention, policy and ACL changes, and denied attempts. Entries are canonical JSON with prev-hash + SHA-256 and salted body commitments. RFC 6962 Merkle checkpoints are taken every 1000 entries, and a head file detects truncation.
  - Optional signing: Ed25519 (`pip install ompa[audit]`) or HMAC-SHA256 (stdlib). Keys come from `ao audit keygen`, `audit_key=` or `$OMPA_AUDIT_KEY_FILE`.
  - `verify` detects any edit, deletion, reorder, insertion, truncation or checkpoint tamper, plus note drift (files edited outside OMPA). It is available as `Ompa.audit_verify()`, `ao audit verify [--key] [--anchor]` (exit 1 on failure) and the MCP tool `ao_audit_verify`.
  - Evidence bundles (JSON, sealed, with optional Merkle inclusion proofs): `ao audit export` / `ao audit verify-bundle`, MCP `ao_audit_export`.
- **Provenance and citations.** `SearchResult.citation` and `Triple.citation` give the source path, line and byte span, `content_sha256`, author/agent id, recorded time, valid-from/to, staleness and whether the note matches its audited hash. `search(citations=False)` opts out. The KG gains nullable `agent`, `source_line` and `source_sha256` columns (added in place).
- **Point-in-time view.** `Ompa.as_of(t)` / `ao audit as-of` / MCP `ao_as_of` replay the audit chain up to `t` ("what did the agent know at time T"), bitemporally via `valid_at`.
- **Data policies.**
  - Retention TTL rules by tag, folder, fact predicate or the whole vault: `add_retention_rule`, `apply_retention`, `ao retention …`.
  - Legal holds by subject, path or tag block delete, overwrite, expiry and erasure: `add_legal_hold`, `ao hold …`.
  - Right-to-erasure `forget(subject, aliases)` / `ao forget` / MCP `ao_forget` (dry run by default). It deletes or redacts note text, KG facts, index entries and audit bodies, and vacuums every database. A tombstone with a nonce-salted subject commitment stays in the chain.
- **Vault access control.** `.palace/acl.json` grants read/write/admin to principals, teams or `*`, per vault (private vs shared). Checks are enforced in the `Ompa` API, the KG and the MCP dispatcher (`principal` argument, pinnable via `$OMPA_PRINCIPAL`). Every denial is written to the audit chain, even when the surrounding transaction rolls back. A malformed ACL fails closed.
- New methods `Ompa.delete_note()`, `enable_audit()`, `audit_head()`, `audit_export()`, `set_acl()`, `policies()` and `remove_policy()`. New `ao audit enable` migrates an existing vault (baseline snapshot).
- `benchmarks/audit_overhead.py` (write latency, verify at 10k/100k, citation cost) and `benchmarks/audit_tamper_mc.py` (randomized tamper Monte Carlo). Tamper, erasure-grep, ACL, concurrency and Hypothesis property tests are in `tests/test_audit*.py`.

- **Keyword search over note content, no extra required.** `ompa.keyword.KeywordIndex` is a BM25 index built on the SQLite FTS5 extension that ships with Python, stored in `.palace/keyword_index.sqlite3`. Before this, `Ompa.search()` without `ompa[semantic]` matched only *file names*. It now ranks notes by their content. The index stays fresh the same way the semantic index does: notes are indexed on `write()`, and an `[mtime_ns, size]` refresh catches edits made outside OMPA. Query text is quoted token by token, so FTS5 syntax in a query can't cause an error.
- **Hybrid search.** With `ompa[semantic]`, `search(hybrid=True)` (the default) fuses the semantic and BM25 rankings with reciprocal rank fusion (k=60). `hybrid=False` gives pure semantic search.
- **Reproducible benchmarks**, each documented in `benchmarks/README.md` (method, machine, results):
  - `benchmarks/longmemeval_s.py`: full LongMemEval-S, n=470, bootstrap CIs.
  - `benchmarks/search_latency.py`: 1k/10k/50k notes.
  - `benchmarks/temporal_mc.py`: 20-seed temporal KG Monte Carlo.
- **Why OMPA vs raw Obsidian?** consulting one-pager (`docs/why-ompa.md`) — agent-memory wedge, dual-vault hygiene, Locus + CognitionOS companion stack.
- README + docs home cross-links to [Locus](https://github.com/jmiaie/locus) (vectorless retrieval) and [CognitionOS](https://github.com/jmiaie/cognition-os) (compliance productization).

### Changed

- README: MCP tool table corrected (24 tools; removed the non-existent `ao_stop`), CLI reference lists the new `audit`/`forget`/`retention`/`hold`/`acl` commands (40 commands in total).
- **Resident, compact semantic index.** The index loads once into a single matrix: float16 on disk, float32 in memory. A query is one SIMD matrix-vector pass, replacing a Python loop over every chunk. Search at 50k notes went from 1.06 s to 44 ms (hybrid) or 3 ms (semantic only).
- **New on-disk format.** The index is now `index_meta.json` + `index_vectors.f16`, replacing the JSON-float `semantic_index.json`. At 50k notes that is 411 MB → 60 MB, and a fresh-process cold start went from 6.8 s to 0.5 s.
- **Incremental updates.** Adding or removing a note costs O(that note's chunks), with no full-matrix copies.
- **Automatic migration.** An existing v1 `semantic_index.json` is converted on load, rewritten in the new format on the next save, and then deleted.
- Bulk (re)indexing embeds in batches. It uses the backend's `encode_batch()` if present, or sentence-transformers' batched `encode`.
- The SentenceTransformer model loads once per process and model name, not once per `Ompa`/`SemanticIndex`.
- Semantic search falls back to pure Python when numpy is missing, for custom or NIM backends.
- **Score scale changed.** Hybrid `SearchResult.score` is now an RRF score (≈0.01–0.035), and keyword results score `-bm25`. Only compare scores within one mode. `ao search` now prints 4 significant digits.
- Note-name matching is now only a last resort, used when content search finds nothing.
- `ao rebuild-index` / `rebuild_index()` rebuild the keyword index too.
- rsync and S3 sync skip `keyword_index.sqlite3*`, like `semantic_index/`.
- **README/docs:** removed the "96.6% R@5 on LongMemEval" claim. That is MemPalace's figure for a different pipeline and was never measured on OMPA. The README now publishes OMPA's own measured numbers: hybrid R@5 0.979 [0.964, 0.991] and keyword-only 0.970 on LongMemEval-S (n=470). Also:
  - Removed the stale "MCP 15 tools" badge.
  - Corrected counts to 19 MCP tools and 23 CLI commands.
  - Marked competitor comparison columns as not re-verified.
- `benchmarks/longmemeval.py` (20 hand-written items) is now `benchmarks/smoke_sample.py`, clearly labelled as a smoke test.
- Pin `ruff==0.11.13` in `pyproject.toml` optional `dev` deps; per-file ignore `B008` on `ompa/cli.py` (typer.Option defaults).
- Apply `ruff format` + autofix/`B904`/`E741`/`F841`/`SIM102` cleanups across `ompa/` so CI Lint & Format can go green (pairs with PR #12 CI pin/split).

### Fixed

- **Temporal KG history (#16).** Re-asserting a fact no longer overwrites its earlier validity intervals. In the 20-seed Monte Carlo, point-in-time accuracy went from 0.895 to 1.000 and the share of intervals lost from 36% to 0%.
- **Index freshness (#16).** New and edited notes become searchable without `rebuild_index()`.
- Property test `test_brain_note_roundtrip`: assert against strip-on-read content so Hypothesis examples with leading/trailing spaces do not flake (`Note.from_file` normalizes with `str.strip()`).

---

## [1.0.8] — 2026-05-09

### Fixed

- Sync git history with PyPI: versions 1.0.4–1.0.8 were published manually without corresponding git tags; this commit restores alignment.
- `fix: annotation NameError on Python 3.10–3.13` — forward-reference in type annotations caused `NameError` on Python 3.10/3.11; resolved by quoting annotations or using `from __future__ import annotations`.
- pip-audit added to CI security job for ongoing dependency vulnerability scanning.

---

## [1.0.0] — 2026-05-07

First stable release. Semver commitment begins here — no breaking public API changes without a major version bump.

### Added

- **`ao doctor` command**: rich health check table — vault structure, KG, palace, semantic index, orphans
- **MkDocs Material documentation site** (`docs/`) deployed to GitHub Pages; guides for hooks, MCP, dual-vault, message types; full API reference
- **LongMemEval benchmark** (`benchmarks/longmemeval.py`) — reproducible R@5 measurement with 20-item built-in dataset
- **Framework adapters** (`ompa/adapters/`):
  - `OmpaMemory` + `OmpaRetriever` — LangChain `BaseChatMemory`-compatible components (`ompa[langchain]`)
  - `OmpaReader` + `OmpaVaultRetriever` — LlamaIndex reader + retriever (`ompa[llamaindex]`)
  - `OmpaAgentHooks` — OpenAI Agents SDK `AgentHooks` integration
  - `NIMEmbeddingBackend` — NVIDIA NIM API embeddings, drop-in for sentence-transformers (`ompa[nim]`)
  - `FAISSSemanticIndex` — sub-millisecond ANN search via FAISS flat/IVF index (`ompa[faiss]`)
- **`AsyncOmpa`** (`ompa/async_api.py`): full async-native API backed by `ThreadPoolExecutor`; `async with AsyncOmpa(...) as ao:` context manager; safe for concurrent multi-agent workloads
- **Token counting** (`ompa/token_counter.py`): tiktoken-precise counting with word-count heuristic fallback; `tokens_hint` in `HookResult` is now accurate (`ompa[tiktoken]`)
- **Pluggable embedding backend**: `SemanticIndex` and `Ompa` accept `embedding_backend=` — swap sentence-transformers for NIM or any `encode(text) -> list[float]` implementation
- **Multi-node vault sync** (`ompa/sync/`):
  - `SyncBackend` ABC + `SyncResult` dataclass
  - `GitSyncBackend` — add → commit → push / pull --rebase
  - `S3SyncBackend` — S3/R2/MinIO sync via boto3 (`ompa[s3]`)
  - `RsyncBackend` — rsync over SSH, Tailscale-ready (excludes semantic index)
  - `ao sync --backend git|s3|rsync --remote <target>` CLI option
- **Vault migration tooling** (`ompa/migration.py`): `VaultMigrator.check()` + `.run()` with dry-run; schema versioned via `.palace/schema_version`; three migrations: init palace, composite KG indexes, WAL mode
- **`ao migrate-vault` CLI command** with `--dry-run` and `--force` flags
- **Property-based tests** (`tests/test_properties.py`): 15 hypothesis-driven invariant tests across KG, classifier, token counter, vault, and sync
- **`STABILITY.md`**: documents the stable public API contract and deprecation policy
- Optional dep groups: `ompa[langchain]`, `ompa[llamaindex]`, `ompa[nim]`, `ompa[tiktoken]`, `ompa[s3]`, `ompa[faiss]`, `ompa[docs]`
- `ompa[all]` now includes `ompa[semantic]` + `ompa[tiktoken]`
- GitHub scaffolding: issue templates, PR template, `CONTRIBUTING.md`
- `.markdownlint.json`: project-wide markdown lint config
- CI: `Security Audit` job (bandit + pip-audit) on every push; `Deploy Docs` workflow for GitHub Pages

### Changed

- `__version__` → `1.0.0`; `Development Status` classifier → `Production/Stable`
- `KnowledgeGraph`: WAL mode + `PRAGMA synchronous=NORMAL`; thread-local connection cache; three new composite indexes (`subject_date`, `object_pred`, `validity`)
- `SemanticIndex` cosine similarity moved to pure numpy — removes `sentence_transformers.util` from hot path
- `ao sync` CLI: added `--backend`, `--remote`, `--message`, `--push` options
- `hooks.py`: `tokens_hint` computed via `count_tokens()` (tiktoken when available, heuristic otherwise)
- `pyproject.toml`: `Documentation` URL → `https://jmiaie.github.io/ompa`; `mypy`, `hypothesis`, `bandit`, `pip-audit` added to dev deps

### Security

- All 26 source files pass mypy with 0 errors
- bandit SAST: clean (exit 0, no medium/high findings)
- pip-audit added to CI for ongoing dependency vulnerability scanning
- See `SECURITY_AUDIT.md` for full report

---

## [0.4.2] — 2026-05-07

### Added

- Python 3.14 classifier and CI matrix support
- `pytest-cov` dev dependency for coverage reporting
- Codecov integration in CI workflow
- `mypy` dev dependency for type checking
- `[tool.ruff]`, `[tool.pytest.ini_options]`, `[tool.mypy]` config sections in `pyproject.toml`

### Changed

- CI workflow: added `fail-fast: false`, pip caching, explicit job names, and `--tb=short`
- CI lint job: replaced `black --check` with `ruff format --check`
- README: complete restructure — hero section, 8 badges, comparison table above the fold, CLI reference table, dual-vault section

### Removed

- Internal build/prompt files removed from public repo root (`CLAUDE_CODE_PROMPT.md`, `AGNOSTIC_OBSIDIAN_CLAUDE_CODE_PROMPT.md`, `PUSH.md`, `RELEASE.md`)

---

## [0.4.1] — 2026-04-11

### Fixed

- **Path traversal hardening**: all vault file operations now resolve and boundary-check paths against the vault root before proceeding
- **Semantic lazy-init**: `SemanticIndex._model` deferred until first access — import no longer triggers model download
- Brain note names with path separators now rejected at the API boundary

### Security

- Full security audit completed: 8/10 rating, 2 low-severity bandit findings (acceptable subprocess usage for git)
- 59/59 unit tests passing at audit time

---

## [0.4.0] — 2026-04-10

### Added

- **Dual-vault architecture**: `DualVaultConfig` + `IsolationMode` for shared/personal vault separation
- `IsolationMode.AUTO` — content auto-classified to shared or personal vault based on message type
- `IsolationMode.MANUAL` — explicit `VaultTarget` routing per operation
- Export/import between vaults with sanitization (strips personal identifiers before sharing)
- `ao_dual_vault_*` MCP tools for shared vault operations
- `DualVaultConfig`, `IsolationMode`, `VaultTarget` exported from public API

### Changed

- `Ompa` constructor accepts either `vault_path: str` or `config: DualVaultConfig`

---

## [0.3.1] — 2026-04-09

### Fixed

- Orphan detection: notes with broken wikilinks now correctly flagged
- Brain note counting: `ao status` count was off-by-one in nested structures
- Wikilink resolution: `[[Note Name]]` now resolves case-insensitively across the vault

---

## [0.3.0] — 2026-04-08

### Added

- **Auto-populate KG from vault**: `KnowledgeGraph.populate_from_vault()` scans existing notes, extracts entities from frontmatter tags, folder paths, and `[[wikilinks]]`
- **Incremental semantic index**: `SemanticIndex` tracks file modification times and only re-embeds changed notes
- **Brain note sync**: `ao session-start` now syncs the brain note list against actual vault contents

### Changed

- `ao rebuild-index` now skips unchanged files (was full rebuild previously)

---

## [0.2.2] — 2026-04-07

### Security

- Resolved all `bandit` scan issues: B110 (bare except), B404 (subprocess import), B603 (subprocess call)
- Added `usedforsecurity=False` to MD5 hash usage

### Changed

- PyPI publishing switched to **trusted publishing** (OIDC) — no more long-lived tokens

---

## [0.2.1] — 2026-04-06

### Added

- Expanded test suite: 59 test cases across 10 test classes
- `TestDualVault` with 18 test cases covering shared/personal isolation
- `TestKGPopulation` with 5 test cases for vault-to-KG auto-population
- `TestOrphanAndBrainFixes` with 6 regression test cases

### Fixed

- Reliability fixes for vault note CRUD under concurrent access
- `ao orphans` false-positive rate reduced by improved wikilink normalization
- UTF-8 encoding explicitly enforced for all vault file writes

### Security

- Path traversal protection added to all `vault.py` file operations

---

## [0.2.0] — 2026-04-05

### Changed

- **Complete rename**: `AgnosticObsidian` → `Ompa`, `agnostic_obsidian` → `ompa` throughout
- Backward compatibility alias: `AgnosticObsidian = Ompa` preserved in `__init__.py`
- Package published to PyPI as `ompa`

### Added

- Asciinema demo recording (`demo.cast`)
- PyPI version, Python version, and License shields in README
- `SECURITY_AUDIT.md`

### Fixed

- All ruff lint errors resolved
- All black formatting issues resolved

---

## [0.1.2] — 2026-04-04

### Fixed

- Import resolution: all internal imports updated from `agnostic_obsidian` to `ompa`
- CI: workflow now triggers correctly on `v*` version tags
- Build: setuptools package discovery config added

---

## [0.1.1] — 2026-04-03

### Changed

- Rebrand: **AgnosticObsidian → OMPA** (Obsidian-MemPalace-Agnostic)
- Credits section added to README acknowledging MemPalace, obsidian-mind, Claude Code, OpenClaw

---

## [0.1.0] — 2026-04-02

### Added

- Initial release as **AgnosticObsidian**
- **Three-layer memory architecture**: Vault (markdown) + Palace (metadata) + Knowledge Graph (SQLite)
- **5 lifecycle hooks**: `session_start`, `user_message`, `post_tool`, `pre_compact`, `stop`
- **15 message types** with auto-routing: DECISION, INCIDENT, WIN, LOSS, BLOCKER, QUESTION, SUGGESTION, REVIEW, BUG, FEATURE, LEARN, RETROSPECTIVE, ALERT, STATUS, CHORE
- **MCP server** with 14 tools via Model Context Protocol
- **CLI** with 14 commands (`ao init`, `ao session-start`, `ao classify`, etc.)
- **Local semantic search** using `sentence-transformers` (all-MiniLM-L6-v2), zero API cost
- **Temporal knowledge graph**: SQLite triples with validity windows, `query_entity`, `timeline`
- **Palace navigation**: wings, rooms, drawers, halls, tunnels
- GitHub Actions CI/CD with matrix testing (Python 3.10–3.13)

[Unreleased]: https://github.com/jmiaie/ompa/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/jmiaie/ompa/compare/v0.4.2...v1.0.0
[0.4.2]: https://github.com/jmiaie/ompa/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/jmiaie/ompa/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/jmiaie/ompa/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/jmiaie/ompa/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/jmiaie/ompa/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/jmiaie/ompa/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/jmiaie/ompa/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/jmiaie/ompa/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/jmiaie/ompa/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/jmiaie/ompa/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/jmiaie/ompa/releases/tag/v0.1.0

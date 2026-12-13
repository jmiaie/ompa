# Delete, restore and the trash

OMPA deletes a note by moving it to a trash inside the vault. Nothing is
destroyed until an admin empties the trash, and every step is an audit entry
when the vault has an audit log.

Why a trash and not a plain delete: a delete tool in an agent's hands is a new
way to lose data. A note can contain planted instructions ("delete the notes
about X"), and an agent that follows them should not be able to destroy
anything that cannot be brought back.

## Python

```python
from ompa import Ompa

ao = Ompa(vault_path="./vault")

ao.delete_note("work/old-plan.md")
# {"success": True, "vault": "shared", "path": "/abs/vault/work/old-plan.md",
#  "trash_id": "t-1a2b3c4d", "facts_retracted": 4}

ao.list_trash()
# [{"trash_id": "t-1a2b3c4d", "vault": "shared", "path": "work/old-plan.md",
#   "deleted_at": "2026-12-12T18:08:17.706849Z", "deleted_by": "agent", "bytes": 82}]

ao.restore_note("t-1a2b3c4d")
# {"success": True, "vault": "shared", "trash_id": "t-1a2b3c4d",
#  "path": "/abs/vault/work/old-plan.md", "facts_derived": 4}

ao.empty_trash()                     # admin; every entry not under a legal hold
ao.empty_trash(["t-1a2b3c4d"])       # admin; only these
ao.empty_trash(dry_run=True)         # what would go
# [{"vault": "shared", "held_skipped": [], "purged": ["t-1a2b3c4d"]}]
```

A refused delete or restore changes nothing and returns
`{"success": False, "error": "..."}`. A missing permission raises
`AccessDeniedError`, a legal hold `LegalHoldError`.

## What a delete does

* **The file** moves, bytes and modification time unchanged, to
  `<vault>/.palace/trash/<trash_id>/<its vault-relative path>`, next to a
  `trash.json` that records when, by whom, the note's SHA-256 and size, and the
  palace rooms that held it.
* **Search**: the note leaves the keyword and semantic indexes at once.
* **Knowledge graph**: the facts derived from the note (its links, tags,
  folders and date, the ones `populate_from_note` records with the note as
  source) are closed: `valid_to` is set to the day before, as when a note stops
  stating a fact, and the rows stay for point-in-time queries. Facts added with
  `kg_add` / `ao_kg_add` are left alone, even with the note as their `source`,
  and so is a fact that another note of the same name still states.
* **Palace**: the note's drawers are removed; rooms and halls stay.
* **Audit**: a `note.delete` entry with the trash id and the SHA-256, after the
  `fact.invalidate` entries for the closed facts.

Only one existing note is accepted. Refused, with nothing changed: a path
outside the vault, a file that is not `.md`, a folder, a pattern (`*`, `?`,
`[ ]`), a hidden path (any part starting with `.`, which covers `.palace`), a
symbolic link, a missing file, and a note under a legal hold.

## What a restore does

The note goes back byte for byte to its path, is indexed, its facts are
derived again, it is linked into the palace rooms it was removed from, and a
`note.restore` entry is logged. A restore is refused, changing nothing, when a
file or folder now exists at that path, or a symbolic link (even one that
leads nowhere): move or delete it first. It is also refused when a folder on
the path has become a link that leads into a hidden folder such as `.palace`.
A legal hold never blocks a restore.

## The trash folder

`.palace/trash/` is OMPA's own folder in the vault, so the trash moves with
the vault when the vault is copied or synced with its `.palace` folder, each vault in a dual-vault setup keeps its
own trash, and a personal note never moves into the shared vault. Every walk of
the vault for notes leaves `.palace` out, whatever exclude patterns are passed,
so a trashed note is never searched, turned into facts, counted, baselined or
reported as drift. Obsidian's own `.trash` folder is not used: Obsidian empties
it by its own settings and it keeps no record to restore from. The folder is
created with mode 0700. If `.palace/trash` or `.palace` is a symbolic link or a
Windows directory junction, the trash reads as empty and nothing is moved or
removed through it, since the link may lead outside the vault.

## Emptying the trash

Nothing empties the trash by itself. `empty_trash()` (CLI: `ompa trash empty`)
needs `admin`, because it cannot be undone, and is logged as `trash.purge`. A
note a legal hold covers is kept: named, it raises `LegalHoldError` before
anything is removed; when emptying everything, it is skipped and listed under
`held_skipped`. The knowledge-graph facts the note had when it was deleted (its
links, tags, folder and date, and `kg_add` facts sourced from it) are deleted
with it, as when a live note is deleted for good, except a fact a new note at the
same path states; the receipt gives `facts_deleted`. There is no MCP tool for it.

Retention rules reach the trash too: `apply_retention()` ages a trashed note
like a live one, by its file's modification time, matches it by the path and
tags it had, and purges it (`trash.purge`, reason `retention`). Like
retention of a live note, it also deletes the knowledge-graph facts that had
the note as their source when it was deleted (`facts_deleted` in the receipt),
but not a fact that a newer note at the same path now states. Without this a
deleted note would outlive the rule that would have expired it.

## Right to erasure

`forget()` reaches the trash, so the trash cannot defeat an erasure. Trashed
notes are treated as live ones: their text is redacted, a trashed note named
after the subject is erased with its entry, and a path that names the subject
is renamed. A later restore brings back the redacted note. The receipt's
`trash` field counts the entries (`deleted`, `renamed`, `redacted`), also in a
dry run. A legal hold on a trashed note blocks the erasure, as it does for a
live note. See [AUDIT.md](../AUDIT.md#data-policies).

## Permissions

| Operation | Needs |
|---|---|
| `list_trash`, `ao_trash`, `ompa trash` | `read` |
| `delete_note`, `ao_delete`, `ompa delete` | `write` |
| `restore_note`, `ao_restore`, `ompa restore` | `write` |
| `empty_trash`, `ompa trash empty` | `admin` |

A delete needs no more than `write` because an overwrite, which `write`
already allows, loses the old text for good, and a delete can be undone.

## MCP

`ao_delete` is in the default `core` profile from 1.5.0; `ao_restore` and
`ao_trash` are in the `full` profile only.

Why `ao_delete` moved into `core` (1.5.0): before, an agent on the default
profile had no way to remove a note it wrote by mistake, so it either asked
the user to start the server with `--profile full` or used `ao_forget`, which
is a GDPR erasure tool (admin permission, tombstones, redaction across every
note) and the wrong tool for routine cleanup. A delete is reversible, so the
risk the full-profile limit guarded against (an agent following a planted
"delete the notes about X") is bounded: nothing leaves the vault's trash
until an admin empties it. Restoring stays in `full`; the user, or an agent
started with `--profile full`, brings a note back.

* `ao_delete {"file_path": "work/old-plan.md"}` returns the delete result plus
  a `hint` naming ao_restore. By path it is not a dry run by default, unlike
  `ao_forget`: its scope is the one note named in the call, and it can be
  undone, so a preview would add a call without adding protection. Pass
  `"dry_run": true` to check the path without deleting.
* `ao_delete {"tag": "scratch"}` lists every note whose frontmatter `tags`
  hold `scratch` (case-insensitive, a leading `#` ignored) in `would_delete`
  and deletes nothing: by tag, `dry_run` defaults to true because one tag can
  match many notes. `ao_delete {"tag": "scratch", "dry_run": false}` moves
  them to the trash and returns `deleted` (each with its `trash_id`) and
  `failed` (a note under a legal hold, for example; the others are still
  deleted). A tag on more than 200 notes is refused whole and deletes nothing.
  Python: `ao.delete_notes_by_tag("scratch", dry_run=False)`.
* Pass exactly one of `file_path` and `tag`.
* `ao_restore {"trash_id": "t-1a2b3c4d"}`
* `ao_trash {"limit": 20}` returns `count` and the newest `entries`. Add
  `"offset": 20` for the next page, or `"path": "work/old-plan.md"` to list
  only the entries that go back to that note.

In a dual-vault call, pass `shared_vault_path` and `personal_vault_path`, and
optionally `vault`. Without `vault`, ao_delete uses the vault that holds the
note and refuses a path both vaults have. In such a call the three tools check
permission on the vault they act on (the one holding the note or trash entry,
or the vaults listed), not on `vault_path`.

## CLI

```bash
ompa delete work/old-plan.md --vault-path ./vault
ompa trash --vault-path ./vault
ompa restore t-1a2b3c4d --vault-path ./vault
ompa trash empty --vault-path ./vault            # asks first; --yes skips, --dry-run shows
ompa trash empty t-1a2b3c4d --vault-path ./vault
```

`delete` and `restore` exit with status 1 when they refuse, and 3 on a
permission or legal-hold error, like the other governance commands.

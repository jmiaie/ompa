# CLI Reference

All CLI commands are available via `ao <command>`. Releases from 1.3.0 also install `ompa`, the same CLI under the package name (`ompa <command>`).

```bash
ao --help       # List all commands
ao <cmd> --help # Help for a specific command
ao --version    # Print the installed version (1.3.0 and later)
```

The MCP server is a separate command, `ao-mcp`, also installed as `ompa-mcp` from 1.3.0. See the [MCP guide](../guides/mcp.md).

## Demo

### `ao demo`
Build a throwaway vault in `./ompa-demo` and run four worked examples: recall with a citation, facts over time, tamper detection and forget. Added in 1.3.1. See the [demo guide](../guides/demo.md).

```bash
ao demo
ao demo --dir ~/try   # another folder
ao demo --reset       # rebuild the folder from an earlier run (deletes the notes in it)
```

## Vault management

### `ao init`
Initialize a new vault at the current directory (or a specified path).

```bash
ao init
ao init --vault-path ./my-vault
ao init --shared-vault ./team --personal-vault ~/.private  # Dual-vault
```

### `ao status`
Show vault, palace, and KG overview.

```bash
ao status
ao status --vault-path ./my-vault
```

### `ao doctor`
Full health check — vault structure, KG, palace, semantic index, orphans.

```bash
ao doctor
ao doctor --vault-path ./my-vault
```

Output: rich table with OK / WARN / ERROR / INFO rows for each check.

### `ao validate`
Validate all notes in the vault for frontmatter and wikilink issues.

```bash
ao validate
```

### `ao orphans`
Detect orphaned notes (no incoming or outgoing wikilinks).

```bash
ao orphans
```

## Session hooks

### `ao session-start`
Run the session start hook. Outputs ~2K tokens of context.

```bash
ao session-start
```

### `ao wrap-up`
Run the stop/wrap-up hook. Saves session summary.

```bash
ao wrap-up
```

## Memory operations

### `ao classify`
Classify a message and show routing hints.

```bash
ao classify "We decided to use Postgres"
ao classify "The API went down for 20 minutes"
```

### `ao search`
Semantic search across the vault.

```bash
ao search "authentication decisions"
ao search "postgres" --limit 10
ao search "decisions" --vault shared          # Dual-vault
ao search "drafts" --vault personal
```

### `ao write-note`
Write content to the vault with auto-classification.

```bash
ao write-note "We won the Acme contract" --tags win,enterprise
ao write-note "Private notes" --vault personal  # Dual-vault
```

### `ao delete`
Move one note to the vault's trash. `ao restore` undoes it.

```bash
ao delete work/old-plan.md
ao delete brain/diary.md --vault personal --shared-vault ./team --personal-vault ~/.private
```

### `ao restore`
Put a deleted note back where it was. Refused when something now exists at that path.

```bash
ao restore t-1a2b3c4d
```

### `ao trash`
List deleted notes, newest first. `ao trash empty` deletes them for good (admin; asks first,
`--yes` skips the question, `--dry-run` only reports; notes under a legal hold are kept).

```bash
ao trash
ao trash empty --dry-run
ao trash empty t-1a2b3c4d --yes
```

See [Delete, restore and the trash](../guides/delete-and-trash.md).

## Knowledge graph

### `ao kg-query`
Query the knowledge graph for an entity.

```bash
ao kg-query Kai
ao kg-query Kai --as-of 2025-12-31
```

### `ao kg-timeline`
Get the full timeline of events for an entity.

```bash
ao kg-timeline auth-service
```

### `ompa kg-view`
See the knowledge graph as a picture (`ao kg-view` is the same command).

```bash
ompa kg-view                     # the whole graph
ompa kg-view Leo Brandt          # start at one entity
ompa kg-view --out ../graph.html # write it somewhere else
```

The command writes one HTML page, `.palace/kg-view.html`, and opens it in your browser. `--no-open` skips that, and so do SSH sessions and computers without a desktop. The address is printed either way.

![The graph page: entities as dots, labelled arrows for facts, and the chosen entity's facts beside them](https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/kg-view.png)

- **Pick an entity** in the picture or in the list to see its facts, their dates and the notes they came from. Then *1 step around* and *2 steps around* draw only its surroundings.
- **Facts true on** chooses the day. Solid lines are true on that day. Tick *Also show ended and future facts* to add ended ones (dashed) and ones that have not started (dotted). Without dated facts these controls are hidden.
- **Move around** by dragging, and zoom with the wheel, a pinch or the buttons. Zooming in makes room for more labels. With the keyboard, focus the picture and use the arrow keys, `+`, `-` and `0`. The list beside it gives the facts of any entity as text.
- **Large graphs** open with 150 entities: the best connected one, then its best connected neighbours, and so on. *Show more* goes up to 600, and the search box finds any of the others.
- **Relations** chooses which kinds of fact to draw. `in_folder`, `in_subfolder` and `created_on` start switched off, because they join nearly every note to the same few dots.

The page is a copy of the graph from when you ran the command: run it again for newer facts. It works offline and contacts nothing. It does hold facts from your notes, so share it with the same care. `ompa forget`, `ompa retention apply` and `ompa trash empty` delete the page in the vault, because it may show what they erase, and `ompa sync` never sends it anywhere. A page saved elsewhere with `--out` is yours to delete.

If your browser cannot open the file (browsers installed as a Linux snap cannot read hidden folders such as `.palace`), use `--out` with a normal folder.

### `ao kg-stats`
Show knowledge graph statistics.

```bash
ao kg-stats
```

### `ao kg-populate`
Populate the KG from all vault notes (wikilinks, tags, folders).

```bash
ao kg-populate
```

## Palace

### `ao wings`
List all palace wings.

```bash
ao wings
```

### `ao rooms`
List rooms in a wing.

```bash
ao rooms Orion
```

### `ao tunnel`
Find tunnels between two wings.

```bash
ao tunnel Kai Orion
```

## Index and sync

### `ao rebuild-index`
Rebuild the semantic search index.

```bash
ao rebuild-index
```

### `ao sync`
Full sync: rebuild KG, palace, and semantic index from vault.

```bash
ao sync
ao sync --shared-vault ./team --personal-vault ~/.private
```

## Dual-vault operations

### `ao export`
Export a note from personal vault to shared vault.

```bash
# Preview first
ao export work/decisions/postgres.md --shared-vault ./team --personal-vault ~/.private

# Confirm export
ao export work/decisions/postgres.md --shared-vault ./team --personal-vault ~/.private --confirm
```

### `ao import-note`
Import a note from shared vault to personal vault.

```bash
ao import-note team/decisions/postgres.md --shared-vault ./team --personal-vault ~/.private
```

### `ao migrate`
Migrate a single vault to dual-vault architecture.

```bash
ao migrate --shared-path ./team-vault --personal-path ~/.ompa-personal
ao migrate --shared-path ./team --personal-path ~/.private --rules all-shared
```

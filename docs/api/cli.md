# CLI Reference

All CLI commands are available via `ompa <command>`. `ao` is the same CLI under its older name.

```bash
ompa --help       # List all commands
ompa <cmd> --help # Help for a specific command
ompa --version    # Print the installed version (1.3.0 and later)
```

The MCP server is a separate command, `ompa-mcp`. `ao-mcp` is the same server under its older name. See the [MCP guide](../guides/mcp.md).

## Demo

### `ompa demo`
Build a throwaway vault in `./ompa-demo` and run four worked examples: recall with a citation, facts over time, tamper detection and forget. Added in 1.3.1. See the [demo guide](../guides/demo.md).

```bash
ompa demo
ompa demo --dir ~/try   # another folder
ompa demo --reset       # rebuild the folder from an earlier run (deletes the notes in it)
```

## Vault management

### `ompa init`
Initialize a new vault at the current directory (or a specified path).

```bash
ompa init
ompa init --vault-path ./my-vault
ompa init --shared-vault ./team --personal-vault ~/.private  # Dual-vault
```

### `ompa status`
Show vault, palace, and KG overview.

```bash
ompa status
ompa status --vault-path ./my-vault
```

### `ompa doctor`
Full health check — vault structure, KG, palace, semantic index, orphans.

```bash
ompa doctor
ompa doctor --vault-path ./my-vault
```

Output: rich table with OK / WARN / ERROR / INFO rows for each check.

### `ompa validate`
Validate all notes in the vault for frontmatter and wikilink issues.

```bash
ompa validate
```

### `ompa orphans`
Detect orphaned notes (no incoming or outgoing wikilinks).

```bash
ompa orphans
```

## Session hooks

### `ompa session-start`
Run the session start hook. Outputs ~2K tokens of context.

```bash
ompa session-start
```

### `ompa wrap-up`
Run the stop/wrap-up hook. Saves session summary.

```bash
ompa wrap-up
```

## Memory operations

### `ompa classify`
Classify a message and show routing hints.

```bash
ompa classify "We decided to use Postgres"
ompa classify "The API went down for 20 minutes"
```

### `ompa search`
Semantic search across the vault.

```bash
ompa search "authentication decisions"
ompa search "postgres" --limit 10
ompa search "decisions" --vault shared          # Dual-vault
ompa search "drafts" --vault personal
```

### `ompa write-note`
Write content to the vault with auto-classification.

```bash
ompa write-note "We won the Acme contract" --tags win,enterprise
ompa write-note "Private notes" --vault personal  # Dual-vault
```

### `ompa delete`
Move one note to the vault's trash. `ompa restore` undoes it.

```bash
ompa delete work/old-plan.md
ompa delete brain/diary.md --vault personal --shared-vault ./team --personal-vault ~/.private
```

### `ompa restore`
Put a deleted note back where it was. Refused when something now exists at that path.

```bash
ompa restore t-1a2b3c4d
```

### `ompa trash`
List deleted notes, newest first. `ompa trash empty` deletes them for good (admin; asks first,
`--yes` skips the question, `--dry-run` only reports; notes under a legal hold are kept).

```bash
ompa trash
ompa trash empty --dry-run
ompa trash empty t-1a2b3c4d --yes
```

See [Delete, restore and the trash](../guides/delete-and-trash.md).

## Knowledge graph

### `ompa kg-query`
Query the knowledge graph for an entity.

```bash
ompa kg-query Kai
ompa kg-query Kai --as-of 2025-12-31
```

### `ompa kg-timeline`
Get the full timeline of events for an entity.

```bash
ompa kg-timeline auth-service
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
- **Move around** by dragging, and zoom with the wheel, a pinch or the buttons. With more than about 30 entities in one picture, only a part of the names shows at first, the best connected ones, so that they stay readable. Zooming in brings the others, and then the words on the lines. Point at a dot to read its name at any time, or press it: the chosen entity always shows its name. With the keyboard, focus the picture and use the arrow keys, `+`, `-` and `0`. The list beside it gives the facts of any entity as text.
- **Large graphs**, with more than 150 entities to show, open as a map. See below.
- **Relations** chooses which kinds of fact to draw. `in_folder`, `in_subfolder` and `created_on` start switched off, because they join nearly every note to the same few dots.

The page is a copy of the graph from when you ran the command: run it again for newer facts. It works offline and contacts nothing. Only a link to Obsidian leads out of it, to the app on your computer, when you press it. It does hold facts from your notes, so share it with the same care. `ompa forget`, `ompa retention apply` and `ompa trash empty` delete the page in the vault, because it may show what they erase, and `ompa sync` never sends it anywhere. A page saved elsewhere with `--out` is yours to delete.

If your browser cannot open the file (browsers installed as a Linux snap cannot read hidden folders such as `.palace`), use `--out` with a normal folder.

#### Map of a large graph

![The map: forty circles, one for each galaxy, with lines between them](https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/kg-map.png)

The map shows the whole graph as groups of entities that belong together. Each circle is a group, sized by how many entities it holds. Each speck in it is an entity, and in a large circle the specks are a sample. Each line stands for the facts between two groups.

- **Go in** by pressing a circle, or its name in the list. Inside are its own groups, and at the bottom a picture of single entities, as on a small graph. A dot between the circles is an entity that links most of them.
- **Go back up** with the path at the top left, the *Up to* button, `Escape` or the browser's Back button. The group you just left gets a ring.
- **Search** tells which group each entity is in. Picking one goes to its place on the map.
- **Linked to**, in the list, says where the facts that leave a group lead.
- **The day** changes the sizes and the lines, and nothing moves. A group with no fact on that day is left out, and the page says how many are.
- **Relations** decide the groups. Press a [layer](#layers), or switch one relation off or on, and the map is made again. Switch off a relation that gives nearly everything one of a few values, such as `status` or `type`: it pulls the map towards those values. With `in_folder` on, the groups follow your folders more closely.
- **Show** switches between the map, *single entities* (150 at first, up to 600) and the surroundings of one entity.

**How it is grouped.** By the links alone: entities with more links among themselves than chance would give form a group. The page tries fine and coarse groupings and keeps the one that changes least from one to the next. A relation that gives each entity one place, shared with a moderate number of others, counts twice: `orbits` and `member_of` do, a tag on half of your notes does not. Names and dates play no part, and folders only in the [folder layer](#folders-as-circles). The same facts always give the same map.

**Where it can differ from what you expect:**

- A group is named after the entity that links most of it, which may not be the name you would give it. A name such as *Galaxy 1 + Galaxy 6* means that two entities hold it together, and often that two groups came out as one.
- With only a few large groups, the map can also open one level lower, with the systems of all galaxies side by side.
- Something linked as strongly to two groups lands in one of them.
- A graph whose links are spread evenly is still cut into groups, and these mean little.
- When there are no groups, such as one entity with a thousand others around it, the page opens with single entities.

**How large.** A made-up universe of 40 galaxies with 102,040 entities and 200,315 facts gives a page of 7.6 MB. It opens in 1 to 2 seconds in desktop Chrome, and in 4 to 5 seconds with the processor slowed down six times, as a stand-in for a phone. Going into a group takes less than a tenth of a second on the desktop. A tangled graph of that size needs about 2.5 seconds more, and one with a million facts can hold the page still for 20 seconds while it opens. Changing to a layer for the first time takes as long as its map needs: half a second to 3 seconds on a desktop with 102,040 entities and 402,245 facts, and up to 12 with the processor slowed down six times. Going back to one of the last six is quicker. The flight shows a sample of about 5,000 entities.

### Layers

![The same made-up universe under two layers. On the left, twelve galaxies in one color each. On the right, five trading ports, each holding the colors of several galaxies](https://raw.githubusercontent.com/jmiaie/ompa/main/docs/assets/kg-layers.png)

A layer is a set of relations. Press one above the picture, and the map is made from those relations alone: entities grouped by what they are part of, by who works with whom, or by what depends on what. Entities without such a fact are left out, and a layer that fits one picture opens as single entities. The stars glide to their new circles, and each keeps the color of the circle it was in, so a circle of one color stayed together and a circle of many colors did not.

- **Suggested layers** come from the names of your relations: *People* for `leads` and `member_of`, *Dependencies* for `depends_on` and `uses`, *Part of*, *Links*, *Tags* and a few more. The words are English. A relation that none of them fits is a layer of its own. With more than seven, the smallest share one called *Other*. The page opens with *Default*, which leaves out folders and dates, and both are a layer of their own.
- **Two layers of the same relations share one button,** which gives both names: *Default (Links)* when your default view holds nothing but links. A second button would show the same map.
- **Combine layers** under *Relations*, where the same sets have a tick box each. Any mix works, and the map follows.
- **Make your own** there too: tick what belongs in it, type a name and press *Save as layer*. Your browser keeps it for the next page of this graph. It keeps the name of the graph, of the layer and of its relations, and no fact. Two graphs with one name share their layers. Some browsers do not let a page opened from a file save anything: the layer then lasts until you close the page, and the page says so. To remove a layer, press it, then *Remove layer* under *Relations*.
- **The colors** show the layer you came from, after a switch. *Color these circles instead* gives each circle its own color again. Gray means that the entity was in none of the circles shown before. There are six colors, so with more circles than that they repeat. The list beside the picture gives the same as names and shares, and inside a group it names every old group, in the order of the slices: clockwise from the top, the largest first.
- **Back** in the browser returns to the layer before.

The map follows your device's setting for less motion: the circles then change without the flight. A graph that fits one picture has no layers, and neither has one with a single relation.

#### Folders as circles

A layer that only says which folder a note is in (`in_folder`, `in_subfolder` and the like) is not worked out from links. Each folder is a circle with its notes in it.

- **Go in** to see the folders inside, or the names of the notes, in rows. With notes beside inner folders, those notes have a circle too: *work itself*.
- **With one folder around everything,** the map starts with the folders inside it. If there are none, it is a single circle, and the page says so.
- **The day** counts here: each note is in the folder it was in on that day.
- **A line between two folders** stands for a note that is in both. Notes are known by name, so two files called `README.md` are one entity. It is drawn in one of its folders, and its list of facts gives the others.
- **Tick another relation** as well, and the map is made from links again, with the folders as part of them.

### Open a note in Obsidian

When a note lies in an Obsidian vault and is the source of a fact, its name in the list of facts has a link, *Open in Obsidian*, and so has the entity that is the note itself. The page looks for the vault's `.obsidian` folder when it is made, and adds a link only for a Markdown note that was there. That can be your OMPA vault or a folder above it. Without Obsidian on the computer, pressing the link does nothing or brings up a message from your browser. Obsidian finds a vault by its name: with two vaults of one name, it may open the other. The page holds the name of the vault and the path of the note inside it, and not where the vault is.

### `ompa kg-stats`
Show knowledge graph statistics.

```bash
ompa kg-stats
```

### `ompa kg-populate`
Populate the KG from all vault notes (wikilinks, tags, folders).

```bash
ompa kg-populate
```

## Palace

### `ompa wings`
List all palace wings.

```bash
ompa wings
```

### `ompa rooms`
List rooms in a wing.

```bash
ompa rooms Orion
```

### `ompa tunnel`
Find tunnels between two wings.

```bash
ompa tunnel Kai Orion
```

## Index and sync

### `ompa rebuild-index`
Rebuild the semantic search index.

```bash
ompa rebuild-index
```

### `ompa sync`
Full sync: rebuild KG, palace, and semantic index from vault.

```bash
ompa sync
ompa sync --shared-vault ./team --personal-vault ~/.private
```

## Dual-vault operations

### `ompa export`
Export a note from personal vault to shared vault.

```bash
# Preview first
ompa export work/decisions/postgres.md --shared-vault ./team --personal-vault ~/.private

# Confirm export
ompa export work/decisions/postgres.md --shared-vault ./team --personal-vault ~/.private --confirm
```

### `ompa import-note`
Import a note from shared vault to personal vault.

```bash
ompa import-note team/decisions/postgres.md --shared-vault ./team --personal-vault ~/.private
```

### `ompa migrate`
Migrate a single vault to dual-vault architecture.

```bash
ompa migrate --shared-path ./team-vault --personal-path ~/.ompa-personal
ompa migrate --shared-path ./team --personal-path ~/.private --rules all-shared
```

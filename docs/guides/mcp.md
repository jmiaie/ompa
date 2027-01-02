# MCP Server

OMPA exposes all of its capabilities as an MCP (Model Context Protocol) server with 28 tools. This lets Claude Desktop, Cursor, Windsurf, and any MCP-compatible client access your vault directly, with no code changes.

## Setup

Every client can run `uvx --from ompa@latest ompa-mcp`. `@latest` asks `uvx` to check PyPI for a newer release; pin `ompa==1.6.1` when you need a frozen install. After `pip install ompa` or `uv tool install ompa`, the same server is `ompa-mcp`.

### Claude Desktop

```bash
claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/your/vault -- uvx --from ompa@latest ompa-mcp
```

Or add manually to `~/.claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp"],
      "env": {
        "OMPA_VAULT_PATH": "/path/to/your/vault"
      }
    }
  }
}
```

Restart Claude Desktop. OMPA tools appear in the tool list automatically.

### Cursor

Add to `.cursor/mcp.json` in your project root:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp"],
      "env": {
        "OMPA_VAULT_PATH": "${workspaceFolder}/.ompa-vault"
      }
    }
  }
}
```

### Local models

llama.cpp, LM Studio, Jan, Open WebUI and Ollama are covered in [Local models](local-models.md), with what was run and how small models did.

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `OMPA_VAULT_PATH` | `.` (current directory) | Path to the vault |
| `OMPA_MCP_PROFILE` | `core` | Which tools the server lists: `core` or `full`. The `--profile` flag overrides it. See [Tool profiles](#tool-profiles) |
| `OMPA_MCP_READ_ONLY` | `0` | `1` serves only the tools that change nothing, like the `--read-only` flag. See [Read-only mode](#read-only-mode) |
| `OMPA_VAULT_ROOTS` | unset | Extra directories under which a tool call may name a vault, separated by `:` (`;` on Windows). Needed for dual-vault calls and for serving several vaults |
| `OMPA_INDEX_REFRESH_SECONDS` | `1` | How often, at most, a search checks the vault for notes edited outside OMPA. `0` checks on every search |
| `OMPA_ENABLE_SEMANTIC` | `false` | Enable semantic search |
| `OMPA_AGENT_NAME` | `agent` | Agent name for session hooks |
| `OMPA_SEMANTIC_WARMUP` | `1` | With `ompa[semantic-lite]`, load the embedding model in the background at startup; searches are keyword-only until it is ready. `0` turns it off. See [background warmup](semantic-lite.md#background-warmup-in-the-mcp-server-150) |

### Which directories the server will open

Tool arguments come from the model, so the server does not let a tool call choose
an arbitrary directory. It opens its default vault (`OMPA_VAULT_PATH`, or the
working directory when unset) and any directory under `OMPA_VAULT_ROOTS`. A
`vault_path`, `shared_vault_path` or `personal_vault_path` outside those returns
`{"error": "Invalid vault_path"}` and creates nothing. Paths are compared after
resolving symlinks, and a filesystem root is never accepted.

### How fresh search results are

Notes written through OMPA (`ao_write`, hooks) are searchable at once. Notes you
edit in another program are picked up by a check that walks the vault and
re-indexes what changed. The server runs that check before a search if it has
not run in the last `OMPA_INDEX_REFRESH_SECONDS` (default 1), so an outside edit
can take up to that long to appear. Before 1.2.1 the check ran before every
search, which on a 10,000-note vault made the call more than five times as long
as the search itself. Set the variable to `0` to get that behaviour back.

With `ompa[semantic]`, a write, edit or delete through OMPA makes the next
search run that check first, whatever the interval, because the write tool does
not load the embedding model and cannot update the semantic index itself. The
server also keeps the loaded semantic index of up to four vaults between calls
and reuses it only while it still matches the files on disk, so a change made
by another process, or by `ao_forget`, is always loaded before it is searched.

### Where `ao_write` puts a note

With a `file_path`, there. Without one, in the folder the classifier picks from
the text (a decision goes to `work/active/`, an incident to `work/incidents/`),
and in `brain/` when the classifier cannot place it. `thinking/` is scratch
space that search leaves out, so `ao_write` never chooses it; before 1.2.1 it
did, for most plain statements, and those notes could not be found again.

## Available tools

The server registers 28 tools; the default `core` profile lists 9 of them (see [Tool profiles](#tool-profiles)). Names and descriptions are in the [feature reference](../features.md#mcp-server-28-tools). Session end is `ao_wrap_up` (in the `full` profile). `ao_retrieve` searches and then reads a bounded slice of each hit (at most 5 hits, 4000 characters each, 12000 in total). `ao_search` and `ao_retrieve` take `time_expand` (default false). Set `OMPA_TIME_EXPAND=1` or `OMPA_CONTEXTUAL_INDEX=1` on the server to opt in for every call.

## Tool profiles

The server lists one of two tool sets:

| Profile | Tools | What it is for |
|---------|-------|----------------|
| `core` (default) | `ao_session_start`, `ao_search`, `ao_retrieve`, `ao_write`, `ao_kg_query`, `ao_kg_add`, `ao_status`, `ao_forget`, `ao_delete` | Memory your agent writes and cites: start a session, find and read notes, write a note, record and look up facts, check the vault, erase on request, and move notes to the trash |
| `full` | All tools | Everything in `core`, plus the palace, audit, dual-vault, sync and maintenance tools, and restoring deleted notes (`ao_restore`, `ao_trash`; see [Delete, restore and the trash](delete-and-trash.md)) |

A smaller list means fewer tool descriptions in the model's context on every turn. Measured on 2026-12-11, the `tools/list` result as the server sends it was 6,723 bytes for `core` and 16,188 bytes for `full`. The three trash tools added later (`ao_delete`, `ao_restore`, `ao_trash`) make the `full` list about 5.9 KB longer (measured as the JSON of `handle_list_tools("full")`: 36,347 to 42,208 bytes) and leave `core` unchanged.

Pick the profile with a flag or an environment variable. The flag wins:

```bash
ompa-mcp                       # core
ompa-mcp --profile full        # every tool
OMPA_MCP_PROFILE=full ompa-mcp # every tool
```

In a client config, add the flag to `args`:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp", "--profile", "full"]
    }
  }
}
```

When no profile is chosen, the server writes one line to stderr at startup saying it is serving `core` and how to get the rest. Calling a tool that is not in the active profile returns a tool error that names the tool and `--profile full`. An unknown profile name stops the server with an error on stderr. Arguments the server does not recognize are ignored, as before.

A profile only changes which tools are listed and callable. It is not a permission check: `acl.json` and the audit chain apply to every tool that runs, exactly as they do without a profile. A call to a tool outside the profile is refused before it runs, so it is not checked against `acl.json` and leaves no `access.denied` entry in the audit chain.

### Read-only mode

From 1.6.0. Start the server with `--read-only`, or set `OMPA_MCP_READ_ONLY=1`, when an agent or a workflow should find and cite notes and never change them. It needs no `acl.json`:

```bash
claude mcp add ompa --env OMPA_VAULT_PATH=/path/to/vault -- uvx --from "ompa>=1.6.0" ompa-mcp --read-only
# or, with the environment
OMPA_MCP_READ_ONLY=1 OMPA_VAULT_PATH=/path/to/vault ompa-mcp
```

- **Listed and allowed:** the tools that need only `read` permission, within the active profile. In `core` those are `ao_session_start`, `ao_search`, `ao_retrieve`, `ao_kg_query` and `ao_status`. Calling any other tool returns an error with `isError: true` and `"read_only": true`.
- **Never changed:** notes, facts, the palace, the trash, policies and the vault's folders. A plain folder of notes gets none of OMPA's folders, only `.palace/` with the search index. This holds for every vault a call names, too.
- **Still written, under `.palace/`:** the search index, which has to follow the notes for a search to find an edited one, and an audit log the vault already has, which records exports and refused calls, those this mode refuses included. SQLite may leave `-shm` and `-wal` files next to a database it read; they hold nothing new. If the vault cannot be written to at all, for example on a read-only mount, the keyword index is kept in memory and nothing is written. A vault with an audit log needs that log to be writable.
- **`ao_session_start` does not fill an empty fact graph** in this mode. If `ao_kg_query` finds nothing in a vault you never used with OMPA, run `ompa kg-populate` in it once (that is a normal write, so it also adds OMPA's folders).
- **Either the flag or the variable turns it on, and neither turns the other off.** A misspelled flag such as `--readonly`, or a value that is not a yes or a no, stops the server instead of starting one that can write. So does a vault that does not exist.

Check it from the client: `ao_status` returns `"read_only": true`. **Versions up to 1.5.0 ignore the flag and the variable, and can write,** so ask for `ompa>=1.6.0` if you rely on this.

Each search hit's `citation` holds the note's path, line numbers and `content_sha256`, so a workflow's log can show later what was read. The hash is of the note file as it is when the call ran. The excerpt of an ao_search hit describes the same file as that hash: when the search index still holds older text for a note, the excerpt is built from the note file instead, and `stale` is true because the score may come from the older text. (In 1.6.0, the excerpt could be older than the hash: in read-only mode, and in the default mode when a note was edited outside OMPA.) Which notes match still depends on the index, which follows the notes by size and modification time, so a note changed by a same-size edit that keeps its modification time is still found by its old words, not its new ones, until its size or modification time changes. For a semantic hit, `stale` is about the matched chunk, checked by a hash of the whole chunk. A semantic index written before that hash was stored (a legacy pre-digest index) cannot show that the whole chunk is unchanged, so its semantic hits, and its hybrid hits found by the semantic side, report `stale: true`; an explicit rebuild from a writable instance (`ao rebuild-index`) stores the chunk hashes and restores that check, and read-only mode never rebuilds or writes the index for this. A note deleted since it was indexed can still be returned, with its indexed excerpt and no citation. `ao_retrieve` reads the current file. To detect edits, compare hashes. A Locus citation has the same `path`, `line_start`, `line_end` and `content_sha256`, but describes the version Locus indexed (`"basis": "indexed"`).

Read-only mode is a permission check, unlike a profile. It covers this server only: another program with access to the folder can still change the notes. In Python, `Ompa(path, read_only=True)` raises `ReadOnlyError` for the same operations.

### Tool annotations

Every tool in `tools/list` carries MCP `annotations`. Annotations were added to MCP in protocol version 2025-03-26, and this server still reports 2024-11-05, so some clients may ignore them. Clients that read them can, for example, auto-approve read-only tools:

- `readOnlyHint: true` for every tool that needs `read` permission (`TOOL_PERMS` in `ompa/mcp_server.py`) except `ao_session_start`, which fills an empty knowledge graph from the vault's notes (in [read-only mode](#read-only-mode) it does not, and is marked read-only). The read-only tools never change a note or a fact. They may build or refresh the search index, and `ao_audit_export` records the export in the audit chain.
- `destructiveHint: true` for the write tools that can replace or remove existing data: `ao_write` (it rewrites a note when `file_path` names an existing one), `ao_export` and `ao_import` (they replace a note of the same name in the other vault), `ao_kg_add` (with `supersede: true` it closes the subject's other current values; `ao_kg_query` with `include_superseded` still shows them), `ao_sync` (rebuilding the palace resets the rooms of each wing it finds), `ao_forget`, and `ao_delete` (it takes a note out of the vault, into the trash). `ao_session_start`, `ao_kg_populate`, `ao_palace_tunnel`, `ao_wrap_up`, `ao_init` and `ao_restore` (it puts a note back only where nothing is in its way) carry `destructiveHint: false`.
- `idempotentHint: false` for `ao_write`, `ao_export`, `ao_import`, `ao_kg_add` and `ao_forget`. The same arguments are not a no-op: a write replaces the note, an export or import replaces the copy in the other vault, `ao_kg_add` with `valid_from` omitted starts the fact today (a later call opens another interval), and `ao_forget` erases. Every other tool, including `ao_sync`, converges: calling it again leaves notes and current facts as the first call left them. A second `ao_delete` of the same path, or `ao_restore` of the same trash id, finds nothing and changes nothing.
- `openWorldHint: false` for every tool. The MCP tools work on the local vault only; `ao_sync` over MCP rebuilds local indexes and does not push to a remote.
- `title`: a short display name, longer than the tool's name.

## Usage in Claude Desktop

Once connected, Claude can use OMPA tools naturally in conversation. `ao_classify` is in the `full` profile; under `core`, `ao_write` classifies the note itself when it picks the folder:

> "Start a memory session for this project"
> → Claude calls `ao_session_start`, injects your vault context

> "Remember that we decided to use Postgres for the main database"
> → Claude calls `ao_classify` (DECISION), then saves to vault

> "What database decisions have we made?"
> → Claude calls `ao_search` with query "database decisions"

## Running the server manually

```bash
# Start MCP server directly (for testing); serves the core profile
ompa-mcp
# Every tool
ompa-mcp --profile full
# Same server under its older name, or as a module
ao-mcp
python -m ompa.mcp_server

# With a specific vault
OMPA_VAULT_PATH=/path/to/vault ompa-mcp
```

The server communicates over stdio (standard MCP transport).

# MCP Desktop Setup

Step-by-step guide for connecting OMPA to Claude Desktop, Cursor, or Windsurf via MCP.

The current client commands are also in the [README](https://github.com/jmiaie/ompa/blob/main/README.md#install) and the [MCP guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/mcp.md).

## Prerequisites

[uv](https://docs.astral.sh/uv/) so `uvx` is on the path. The vault folder is created on first write; `ompa init` is optional.

```bash
uv tool install --upgrade ompa     # optional: put ompa-mcp on PATH
# or
pip install -U ompa
```

## Claude Desktop

### Option 1: CLI (easiest)

```bash
claude mcp add ompa --env OMPA_VAULT_PATH=/absolute/path/to/your/vault -- uvx --from ompa@latest ompa-mcp
```

### Option 2: Manual config

Edit `~/.claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp"],
      "env": {
        "OMPA_VAULT_PATH": "/absolute/path/to/your/vault"
      }
    }
  }
}
```

Restart Claude Desktop. You'll see OMPA tools in the MCP panel.

## Cursor

Create `.cursor/mcp.json` in your project root:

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

## Windsurf

Same as Cursor. Add to the Windsurf MCP config file:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp"],
      "env": {
        "OMPA_VAULT_PATH": "/path/to/vault"
      }
    }
  }
}
```

## With semantic search

Hybrid search without PyTorch:

```bash
uvx --from "ompa[semantic-lite]@latest" ompa-mcp
```

Or install the extra, then start `ompa-mcp`:

```bash
pip install -U "ompa[semantic-lite]"
```

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `OMPA_VAULT_PATH` | `.` | Absolute path to vault |
| `OMPA_MCP_PROFILE` | `core` | `core` (9 tools) or `full` (28 tools) |
| `OMPA_MCP_READ_ONLY` | `0` | `1` serves only tools that change nothing |
| `OMPA_VAULT_ROOTS` | unset | Extra directories a tool call may open |

## Dual-vault with MCP

`OMPA_VAULT_ROOTS` only authorizes extra directories. Dual-vault mode starts when a tool call supplies both `shared_vault_path` and `personal_vault_path`. Start the server with `--profile full` so `ao_export` and `ao_import` are listed, and include both vaults in `OMPA_VAULT_ROOTS`:

```json
{
  "mcpServers": {
    "ompa": {
      "command": "uvx",
      "args": ["--from", "ompa@latest", "ompa-mcp", "--profile", "full"],
      "env": {
        "OMPA_VAULT_PATH": "/path/to/personal-vault",
        "OMPA_VAULT_ROOTS": "/path/to/shared-vault:/path/to/personal-vault"
      }
    }
  }
}
```

A dual-vault write passes both paths, for example `ao_write` with `"shared_vault_path": "/path/to/shared-vault"` and `"personal_vault_path": "/path/to/personal-vault"`. `ao_search` and `ao_retrieve` take only `vault_path`, so search each vault in a separate call (`"vault_path": "/path/to/shared-vault"`, then `"vault_path": "/path/to/personal-vault"`). See the [dual-vault guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/dual-vault.md) and [which directories the server will open](https://github.com/jmiaie/ompa/blob/main/docs/guides/mcp.md#which-directories-the-server-will-open).

## Verifying the connection

Once connected, ask Claude:

> "Use the ao_status tool to check my OMPA vault health"

Claude should respond with your vault stats. If it can't find the tool, restart the desktop app and check the vault path is absolute.

## Troubleshooting

**Tool not appearing:** Restart the desktop app after config changes.

**"Vault not found" error:** Make sure `OMPA_VAULT_PATH` is an absolute path.

**Cached copy:** Plain `uvx --from ompa ompa-mcp` can reuse a copy `uvx` downloaded earlier. Use `ompa@latest`, or pin `ompa==1.6.1`.

**Slow first run with a semantic extra:** The first run downloads the `all-MiniLM-L6-v2` model (~90MB). Subsequent runs reuse it.

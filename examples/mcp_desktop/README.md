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

List both vaults in `OMPA_VAULT_ROOTS`. See the [dual-vault guide](https://github.com/jmiaie/ompa/blob/main/docs/guides/dual-vault.md).

## Verifying the connection

Once connected, ask Claude:

> "Use the ao_status tool to check my OMPA vault health"

Claude should respond with your vault stats. If it can't find the tool, restart the desktop app and check the vault path is absolute.

## Troubleshooting

**Tool not appearing:** Restart the desktop app after config changes.

**"Vault not found" error:** Make sure `OMPA_VAULT_PATH` is an absolute path.

**Cached copy:** Plain `uvx --from ompa ompa-mcp` can reuse a copy `uvx` downloaded earlier. Use `ompa@latest`, or pin `ompa==1.6.0`.

**Slow first run with a semantic extra:** The first run downloads the `all-MiniLM-L6-v2` model (~90MB). Subsequent runs reuse it.

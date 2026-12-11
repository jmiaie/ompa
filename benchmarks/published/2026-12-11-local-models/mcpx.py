"""Small helpers: open a stdio MCP server with the documented command and call tools."""
import os
from contextlib import asynccontextmanager
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def server_params(kind: str, path: str, cwd: str | None = None, pinned: bool = False) -> StdioServerParameters:
    """Documented command by default. pinned=True is the working-directory workaround:
    the server is started through `sh -c "cd DIR && exec ..."` so that the path default
    a model may copy from the tool schema (".locus" for Locus, "." for OMPA) points at
    the configured store or vault."""
    # optional override used to test an unreleased build: a path to the console script
    alt = os.environ.get("MCPX_LOCUS_CMD" if kind == "locus" else "MCPX_OMPA_CMD")
    if alt and not pinned:
        if kind == "locus":
            return StdioServerParameters(command=alt, args=["mcp", "--store", path], env=dict(os.environ), cwd=cwd)
        return StdioServerParameters(command=alt, args=[], env={**os.environ, "OMPA_VAULT_PATH": path}, cwd=cwd)
    if kind == "locus":
        if pinned:
            base = os.path.dirname(path)  # path is BASE/.locus
            return StdioServerParameters(command="sh", args=["-c", f"cd {base} && exec uvx locus-rag mcp --store .locus"], env=dict(os.environ), cwd=cwd)
        return StdioServerParameters(command="uvx", args=["locus-rag", "mcp", "--store", path], env=dict(os.environ), cwd=cwd)
    if kind == "ompa":
        if pinned:
            return StdioServerParameters(command="sh", args=["-c", f"cd {path} && exec uvx --from ompa ompa-mcp"], env={**os.environ, "OMPA_VAULT_PATH": path}, cwd=cwd)
        return StdioServerParameters(command="uvx", args=["--from", "ompa", "ompa-mcp"], env={**os.environ, "OMPA_VAULT_PATH": path}, cwd=cwd)
    raise ValueError(kind)


@asynccontextmanager
async def open_server(kind: str, path: str, cwd: str | None = None, pinned: bool = False):
    devnull = open(os.devnull, "w")
    async with stdio_client(server_params(kind, path, cwd, pinned), errlog=devnull) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            yield s


def result_text(res) -> str:
    return "\n".join(getattr(c, "text", "") or "" for c in (res.content or []))


async def call(s, name, args):
    res = await s.call_tool(name, args)
    return bool(res.is_error), result_text(res)

"""Consistency checks for distribution metadata (server.json) and README benchmark claims."""

import json
import re
from pathlib import Path

import ompa
from ompa import mcp_server

ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)


def _server_json() -> dict:
    return json.loads((ROOT / "server.json").read_text(encoding="utf-8"))


def test_server_json_versions_match_package():
    data = _server_json()
    version = _pyproject_version()
    assert data["version"] == version == ompa.__version__
    (pkg,) = data["packages"]
    assert pkg["version"] == version
    assert pkg["registryType"] == "pypi" and pkg["identifier"] == "ompa"
    # 1.5.0: the registry entry installs the semantic-lite extra, so hybrid
    # search works without PyTorch; the server warms the model in the background.
    assert any(a.get("value") == f"ompa[semantic-lite]=={version}" for a in pkg["runtimeArguments"])


def test_server_json_points_at_real_entry_point():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    # ompa-mcp is the registry launch name; ao-mcp stays as a backwards-compatible alias.
    assert 'ompa-mcp = "ompa.mcp_server:main"' in pyproject
    assert 'ao-mcp = "ompa.mcp_server:main"' in pyproject
    (pkg,) = _server_json()["packages"]
    assert {"type": "positional", "value": "ompa-mcp"} in pkg["runtimeArguments"]
    assert pkg["transport"] == {"type": "stdio"}


def test_server_json_env_vars_are_read_by_server(monkeypatch, tmp_path):
    (pkg,) = _server_json()["packages"]
    names = [e["name"] for e in pkg.get("environmentVariables", [])]
    assert names == ["OMPA_VAULT_PATH"]
    monkeypatch.setenv("OMPA_VAULT_PATH", str(tmp_path))
    assert mcp_server.default_vault_path() == str(tmp_path)


def test_glama_json_names_the_maintainer():
    data = json.loads((ROOT / "glama.json").read_text(encoding="utf-8"))
    assert set(data) == {"$schema", "maintainers"}
    assert data["$schema"] == "https://glama.ai/mcp/schemas/server.json"
    assert data["maintainers"] == ["jmiaie"]


def test_registry_name_and_readme_ownership_marker():
    data = _server_json()
    assert data["name"] == "io.github.jmiaie/ompa"
    assert len(data["description"]) <= 100
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"mcp-name: {data['name']}" in readme


def test_longmemeval_number_is_attributed_not_claimed():
    """Every mention of 96.6% must sit next to MemPalace attribution (README fix)."""
    for rel in ("README.md", "docs/index.md", "docs/why-ompa.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for para in re.split(r"\n\s*\n", text):
            for line in para.splitlines():
                if "96.6%" in line:
                    assert "MemPalace" in para, f"{rel}: unattributed 96.6% in {line!r}"
            assert "proven 96.6%" not in para


def test_handle_call_tool_uses_ompa_vault_path_when_omitted(monkeypatch, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("OMPA_VAULT_PATH", str(vault))
    monkeypatch.delenv("OMPA_PRINCIPAL", raising=False)
    result = mcp_server.handle_call_tool("ao_kg_stats", {})
    assert "error" not in result and result["triple_count"] == 0
    assert (vault / ".palace" / "knowledge_graph.sqlite3").exists()


def test_ompa_vault_path_traversal_rejected(monkeypatch):
    monkeypatch.setenv("OMPA_VAULT_PATH", "../outside")
    assert mcp_server.handle_call_tool("ao_kg_stats", {}) == {"error": "Invalid vault_path"}


# The README and the docs pages it hands its long sections to.
README_PAGES = (
    "README.md",
    "docs/setup.md",
    "docs/architecture.md",
    "docs/features.md",
    "docs/benchmarks.md",
    "docs/guides/mcp.md",
    "docs/guides/demo.md",
    "docs/api/cli.md",
)


def _md_without_fences(path: Path) -> str:
    lines, fenced = [], False
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            lines.append(line)
    return "\n".join(lines)


def _md_anchors(path: Path) -> set:
    """GitHub-style heading anchors of a Markdown file."""
    seen, anchors = {}, set()
    for line in _md_without_fences(path).split("\n"):
        m = re.match(r"#{1,6}\s+(.*)", line)
        if not m:
            continue
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m.group(1).strip()).replace("`", "")
        slug = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        anchors.add(slug if n == 0 else f"{slug}-{n}")
    return anchors


def test_readme_links_into_the_repo_resolve():
    broken = []
    for rel in README_PAGES:
        page = ROOT / rel
        for target in re.findall(r"\]\(([^)\s]+)\)", _md_without_fences(page)):
            own = re.match(r"https://github\.com/jmiaie/ompa/(?:blob|tree)/main/(.*)", target)
            if own:  # the README links to its own repo by full URL so the links also work on PyPI
                file_part, _, anchor = own.group(1).partition("#")
                dest = ROOT / file_part
            elif re.match(r"[a-z][a-z0-9+.-]*:", target):
                continue  # other http(s) links and mailto: are not checked here
            else:
                file_part, _, anchor = target.partition("#")
                dest = (page.parent / file_part).resolve() if file_part else page
            if not dest.exists():
                broken.append(f"{rel}: {target} (no such file)")
            elif anchor and dest.suffix == ".md" and anchor not in _md_anchors(dest):
                broken.append(f"{rel}: {target} (no such heading)")
    assert broken == []


def test_readme_mcp_server_anchor_matches_tool_count():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    count = len(mcp_server.TOOLS)
    anchor = f"mcp-server-{count}-tools"
    links = set(re.findall(r"\]\(#(mcp-server-[\w-]*)\)", readme))
    assert links == {anchor}
    assert anchor in _md_anchors(ROOT / "README.md")
    assert anchor in _md_anchors(ROOT / "docs" / "features.md")
    table = (ROOT / "docs" / "features.md").read_text(encoding="utf-8")
    listed = set(
        re.findall(
            r"`(ao_\w+)`", table.split("### MCP Server", 1)[1].split("### Audit Memory", 1)[0]
        )
    )
    assert listed == set(mcp_server.TOOLS)


def test_readme_first_screen_and_install_table():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("<!-- mcp-name: io.github.jmiaie/ompa -->")
    first_screen, rest = readme.split("## Quick start", 1)
    quick_start = rest.split("\n## ", 1)[0]
    lead = "**0.970** out of the box (keyword, no ML dependencies); **0.981** with `[semantic]`"
    for needle in (
        "Give your agent a memory it can write and cite.",
        "docs/ompa-vs-locus.md",
        lead,
        "uvx --from ompa@latest ompa-mcp",
        "docs/assets/demo.gif",
        "Works with",
        "pypi.org/project/ompa",
        "License",
        "MCP%20Registry",
    ):
        assert needle in first_screen, needle
    assert (
        "**R@5 0.970** out of the box" in quick_start
        and "**R@5 0.981** with `[semantic]`" in quick_start
    )
    assert (ROOT / "docs" / "assets" / "demo.gif").stat().st_size < 1_500_000
    assert "AgnosticObsidian" not in (ROOT / "demo.cast").read_text(encoding="utf-8")
    install = readme.split("\n## Install\n", 1)[1].split("\n## ", 1)[0]
    for client in ("Claude Desktop", "Claude Code", "Cursor", "VS Code", "Codex", "Windsurf"):
        assert client in install, client
    # uvx resolves a package from the command name, and there is no "ompa-mcp" package: --from is required.
    assert "uvx ompa-mcp" not in readme
    args = ["--from", "ompa@latest", "ompa-mcp"]
    server = {"command": "uvx", "args": args, "env": {"OMPA_VAULT_PATH": "/path/to/vault"}}
    blocks = re.findall(r"```json\n(.*?)```", install, re.S)
    assert len(blocks) == 2
    assert json.loads(blocks[0])["mcpServers"]["ompa"] == server
    assert json.loads(blocks[1])["servers"]["ompa"] == {"type": "stdio", **server}
    (add_mcp,) = re.findall(r"code --add-mcp '(\{.*\})'", install)
    assert json.loads(add_mcp) == {"name": "ompa", "type": "stdio", **server}
    (toml_block,) = re.findall(r"```toml\n(.*?)```", install, re.S)
    try:
        import tomllib
    except ImportError:  # Python 3.10
        assert 'args = ["--from", "ompa@latest", "ompa-mcp"]' in toml_block
    else:
        assert tomllib.loads(toml_block)["mcp_servers"]["ompa"] == server


TAGLINE = "Give your agent a memory it can write and cite"
STALE_TAGLINE = "Universal AI agent memory layer"


def _pyproject_description() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^description = "([^"]+)"', text, re.M).group(1)


def test_public_descriptions_match_readme_tagline():
    """pyproject, mkdocs, docs home and the README must keep the same public pitch."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    mkdocs = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    pyproject_description = _pyproject_description()
    assert TAGLINE in readme
    assert TAGLINE in index
    assert f"site_description: {TAGLINE}" in mkdocs
    assert pyproject_description == TAGLINE
    for rel in (
        "README.md",
        "docs/index.md",
        "docs/quickstart.md",
        "mkdocs.yml",
        "pyproject.toml",
        "ompa/__init__.py",
        "ompa/cli.py",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert STALE_TAGLINE.lower() not in text.lower(), rel
    server = _server_json()
    assert server["description"]
    assert len(server["description"]) <= 100
    assert "cite" in server["description"].lower()


def test_docs_home_and_quickstart_use_current_commands_and_numbers():
    index = (ROOT / "docs" / "index.md").read_text(encoding="utf-8")
    quickstart = (ROOT / "docs" / "quickstart.md").read_text(encoding="utf-8")
    for text in (index, quickstart):
        assert "ompa init" in text
        assert "ao init" not in text
        assert "pip install ompa[all]" not in text
    assert "0.970" in index and "0.981" in index
    assert "0.979" not in index
    for needle in (
        "uv tool install --upgrade ompa",
        "pip install -U ompa",
        "uvx ompa@latest",
    ):
        assert needle in (ROOT / "README.md").read_text(encoding="utf-8"), needle
        assert needle in index, needle
        assert needle in quickstart, needle
    setup = (ROOT / "docs" / "setup.md").read_text(encoding="utf-8")
    for text in (quickstart, setup, (ROOT / "README.md").read_text(encoding="utf-8")):
        assert 'uv tool install --upgrade "ompa[semantic-lite]"' in text
    assert 'pip install -U "ompa[semantic]"' in quickstart
    assert "isolates" in index
    for rel in (
        "docs/setup.md",
        "docs/features.md",
        "docs/AUDIT.md",
        "docs/guides/dual-vault.md",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "ompa = Ompa(" not in text, rel
        assert "ao = Ompa(" in text, rel
    desktop = (ROOT / "examples" / "mcp_desktop" / "README.md").read_text(encoding="utf-8")
    assert "shared_vault_path" in desktop and "personal_vault_path" in desktop
    assert "ao_search" in desktop and "vault_path" in desktop
    assert "write or search that should use both vaults" not in desktop
    releasing = (ROOT / "docs" / "RELEASING.md").read_text(encoding="utf-8")
    for needle in (
        "server.json",
        "mcp-publisher",
        "CHANGELOG.md",
        "PyPI",
        "Hugging Face",
        "Locus",
        "uv tool install --upgrade ompa",
        "tests/test_distribution.py",
        "Publish to PyPI",
        "pypi",
        "trusted publishing",
    ):
        assert needle in releasing, needle
    assert "this repository cannot do them" not in releasing
    assert "Publish the package" not in releasing

"""The package installs `ompa` / `ompa-mcp` next to `ao` / `ao-mcp`, and every CLI has --version."""

import json
import os
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from typer.testing import CliRunner

import ompa
from ompa.cli import app

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_SCRIPTS = {
    "ao": "ompa.cli:main",
    "ompa": "ompa.cli:main",
    "ao-mcp": "ompa.mcp_server:main",
    "ompa-mcp": "ompa.mcp_server:main",
}


def _pyproject_scripts() -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        pytest.skip("tomllib needs Python 3.11+")
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["project"]["scripts"]


def test_pyproject_declares_all_four_scripts():
    scripts = _pyproject_scripts()
    for name, target in EXPECTED_SCRIPTS.items():
        assert scripts.get(name) == target


def test_installed_console_scripts_point_at_expected_targets():
    eps = {ep.name: ep.value for ep in entry_points(group="console_scripts")}
    if "ompa" not in eps:
        pytest.skip("package metadata predates the ompa script; reinstall with pip install -e .")
    for name, target in EXPECTED_SCRIPTS.items():
        assert eps.get(name) == target


def test_version_flag_prints_package_version():
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"ompa {ompa.__version__}"


def test_no_command_still_errors_as_before():
    result = CliRunner().invoke(app, [])
    assert result.exit_code == 2
    assert "Missing command" in result.output


def test_python_dash_m_ompa_version():
    proc = subprocess.run(
        [sys.executable, "-m", "ompa", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == f"ompa {ompa.__version__}"


def test_mcp_server_version_flag():
    proc = subprocess.run(
        [sys.executable, "-m", "ompa.mcp_server", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == f"ompa {ompa.__version__}"


def test_mcp_server_still_serves_without_flags(tmp_path):
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"},
            },
        },
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in requests)
    proc = subprocess.run(
        [sys.executable, "-m", "ompa.mcp_server"],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "OMPA_MCP_PROFILE"},
    )
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert lines[0]["result"]["protocolVersion"] == "2024-11-05"
    from ompa.mcp_server import CORE_TOOLS

    # With no flag the server serves the core profile (see test_mcp_profiles.py).
    assert len(lines[1]["result"]["tools"]) == len(CORE_TOOLS)

# Releasing OMPA

Short checklist for each release. The README and the tagged package are the source of truth for wording and numbers. Do not invent new benchmark figures.

Run `pytest tests/test_distribution.py` before tagging. That file fails if the version or the key descriptions drift between `pyproject.toml`, `server.json`, `ompa.__version__`, the README and the docs site source.

## In this repository

1. **Version fields.** Bump `version` in `pyproject.toml`, `__version__` in `ompa/__init__.py`, and both `version` fields in `server.json` (top level and `packages[0]`). Keep `packages[0].runtimeArguments` on `ompa[semantic-lite]==<version>` and the `ompa-mcp` entry point.
2. **Descriptions.** Keep the README tagline (`Give your agent a memory it can write and cite.`), `pyproject.toml` `description`, `mkdocs.yml` `site_description`, `docs/index.md`, and the `server.json` description aligned with the current release. The MCP Registry description must stay at most 100 characters.
3. **README.** Update the first screen, Install or upgrade (`uv tool install --upgrade ompa`, `pip install -U ompa`, `uvx ompa@latest …`), MCP examples (`uvx --from ompa@latest ompa-mcp`, or a pin when documenting a frozen install), CLI names (`ompa` / `ompa-mcp`), and the LongMemEval-S numbers the README already documents.
4. **Docs site source.** Update `docs/index.md`, `docs/quickstart.md`, `docs/setup.md`, `docs/features.md`, `docs/api/cli.md`, `docs/guides/mcp.md` and any other page that still shows old commands, tool counts or benchmark leads. Historical release notes and published benchmark reports stay as written.
5. **CHANGELOG.md.** Move `[Unreleased]` notes under the new version and date. Add `docs/releases/vX.Y.Z.md`.
6. **Hugging Face demo Space source.** Raise the pin in `space/requirements.txt` to the new version. Keep `space/README.md` and `space/app.py` on the released install lines (`uvx ompa@latest demo`).
7. **Install docs.** Re-check the Install or upgrade commands against PyPI after the new version is published, then keep them in the README and on the docs site. Keep extras on the same installer as the CLI: `uv tool install` isolates `ompa`, so a later `pip install` does not add semantic packages to that executable.
8. **Drift check.** `pytest tests/test_distribution.py` must pass.

## After the tag

9. **PyPI.** Pushing a `v*` tag starts `.github/workflows/ci.yml`. After the required checks, the **Publish to PyPI** job uploads the package with trusted publishing. That job uses the `pypi` environment, which waits for owner approval: monitor the workflow and approve the deployment. Do not upload a second copy by hand. The PyPI summary is `pyproject.toml` `description`; it changes only when a new version is uploaded.
10. **Docs site.** GitHub Pages at https://jmiaie.github.io/ompa/ updates when the Deploy Docs workflow runs on `main`. Confirm the live home page shows the current tagline, `ompa` commands and README benchmark numbers.

## After the tag (owner actions outside this repository)

11. **MCP Registry.** Republish with `mcp-publisher` (`mcp-publisher login github` as the owner, then `mcp-publisher publish`) so `io.github.jmiaie/ompa` lists the new `server.json`.
12. **Hugging Face Space.** Upload `space/README.md`, `space/app.py` and `space/requirements.txt` to https://huggingface.co/spaces/jmiaie/ompa-demo after the pin is on PyPI. See `space/DEPLOY.md`.
13. **GitHub repository About.** Update the description if it no longer matches the README.
14. **Companion Locus repo.** Check cross-links in https://github.com/jmiaie/locus (`README.md`, `docs/locus-vs-ompa.md`) so they still name the current OMPA commands, docs URL and LongMemEval-S numbers.

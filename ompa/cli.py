"""
CLI for OMPA.
Run with: ompa <command> or ao <command> (the same CLI).
The MCP stdio server is a separate command: ompa-mcp (alias ao-mcp).
"""

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from ompa import Ompa
from ompa.config import make_ompa

app = typer.Typer(help="OMPA — Give your agent a memory it can write and cite")
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        from ompa import __version__

        typer.echo(f"ompa {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        False,
        "--version",
        help="Show the installed OMPA version and exit.",
        callback=_version_callback,
        is_eager=True,
    ),
) -> None:
    """OMPA — Give your agent a memory it can write and cite."""


@app.command()
def init(
    vault_path: Path = Path("."),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path"),
):
    """Initialize vault + palace structure."""
    from ompa import Vault

    if shared_vault and personal_vault:
        # Dual-vault init
        Vault(shared_vault)
        Vault(personal_vault)
        ao = make_ompa(
            shared_vault_path=shared_vault,
            personal_vault_path=personal_vault,
            enable_semantic=False,
        )
        shared_stats = ao.get_stats()
        console.print("[green]Dual-vault initialized![/green]")
        console.print(f"  Shared: {shared_vault.absolute()}")
        console.print(f"  Personal: {personal_vault.absolute()}")
        console.print(f"  Shared notes: {shared_stats['total_notes']}")
    else:
        vault = Vault(vault_path)
        stats = vault.get_stats()
        ao = Ompa(vault_path, enable_semantic=False)
        palace_count = ao.palace_build()
        console.print(f"[green]Initialized at {vault_path.absolute()}[/green]")
        console.print(f"  Notes: {stats['total_notes']}")
        console.print(f"  Brain notes: {stats['brain_notes']}")
        console.print(f"  Palace wings built: {palace_count}")


@app.command()
def demo(
    dir: Path = typer.Option(
        Path("ompa-demo"),
        "--dir",
        help="Folder to create for the demo vault (default ./ompa-demo).",
    ),
    reset: bool = typer.Option(
        False,
        "--reset",
        help="Rebuild a folder left by an earlier run. Deletes the notes in it.",
    ),
):
    """Try OMPA on a throwaway vault: four worked examples, nothing leaves your machine."""
    from ompa.demo import run_cli

    raise typer.Exit(run_cli(dir, reset=reset))


@app.command()
def status(
    vault_path: Path = Path("."),
):
    """Show vault + palace + KG overview."""
    ao = Ompa(vault_path, enable_semantic=False)

    vault_stats = ao.get_stats()
    palace_stats = ao.palace.stats()
    kg_stats = ao.kg.stats()

    console.print("[bold]Vault[/bold]")
    console.print(f"  Total notes: {vault_stats['total_notes']}")
    console.print(f"  Brain notes: {vault_stats['brain_notes']}")
    console.print(f"  Orphans: {vault_stats['orphans']}")
    console.print("[bold]Palace[/bold]")
    console.print(f"  Wings: {palace_stats['wing_count']}")
    console.print(f"  Rooms: {palace_stats['room_count']}")
    console.print(f"  Drawers: {palace_stats['drawer_count']}")
    console.print("[bold]Knowledge Graph[/bold]")
    console.print(f"  Entities: {kg_stats['entity_count']}")
    console.print(f"  Current facts: {kg_stats['current_facts']}")


@app.command()
def warmup():
    """Download and load the semantic-lite model now (for CI, images, or before going offline).

    The MCP server does this in the background when it starts.  Running it
    once ahead of time means the server's first searches are semantic at
    once, and that the model is cached for HF_HUB_OFFLINE=1.  Exits 1 if the
    model cannot be loaded, 2 if the semantic-lite extra is not installed.
    """
    from ompa.semantic_lite import INSTALL_HINT, Warmup, _cache_dir, installed

    if not installed("fastembed"):
        typer.echo(INSTALL_HINT, err=True)
        raise typer.Exit(2)
    w = Warmup()
    state = w.run()
    if state != "ready":
        typer.echo(f"Model not loaded after {w.seconds()} s: {w.error}", err=True)
        raise typer.Exit(1)
    typer.echo(f"Semantic model ready in {w.seconds()} s (cache: {_cache_dir()})")


@app.command()
def session_start(
    vault_path: Path = Path("."),
):
    """Run session start hook."""
    ao = Ompa(vault_path, enable_semantic=False)
    result = ao.session_start()
    console.print(result.output)


@app.command()
def classify(
    message: str,
    vault_path: Path = Path("."),
):
    """Classify a message."""
    ao = Ompa(vault_path, enable_semantic=False)
    c = ao.classify(message)
    console.print(f"[bold]Type:[/bold] {c.message_type.value.upper()}")
    console.print(f"[bold]Confidence:[/bold] {c.confidence:.0%}")
    console.print(f"[bold]Action:[/bold] {c.suggested_action}")
    if c.routing_hints:
        console.print("[bold]Hints:[/bold]")
        for hint in c.routing_hints:
            console.print(f"  - {hint}")


@app.command()
def search(
    query: str,
    vault_path: Path = Path("."),
    limit: int = 5,
    vault: str | None = typer.Option(None, help="Which vault: shared, personal, or both"),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path"),
    time_expand: bool = typer.Option(
        False, "--time-expand", help="Boost notes matching dates in the query"
    ),
    reference_date: str | None = typer.Option(
        None, "--reference-date", help="YYYY-MM-DD for relative dates"
    ),
):
    """Search the vault (hybrid BM25 + semantic; keyword-only without ompa[semantic])."""
    ao = make_ompa(vault_path, shared_vault, personal_vault, enable_semantic=True)
    vaults = [vault] if vault and vault != "both" else None
    if vault == "both":
        vaults = ["shared", "personal"]
    results = ao.search(
        query,
        limit=limit,
        vaults=vaults,
        time_expand=time_expand,
        reference_date=reference_date,
    )

    table = Table(title=f"Search: {query}")
    table.add_column("Rel. score")
    table.add_column("Type")
    table.add_column("Path")
    table.add_column("Excerpt")

    top = max((r.score for r in results), default=0.0)
    for r in results:
        excerpt = (
            r.content_excerpt[:80] + "..." if len(r.content_excerpt) > 80 else r.content_excerpt
        )
        table.add_row(_relative_score(r.score, top), r.match_type, r.path, excerpt)

    console.print(table)
    if not results:
        if ao.has_notes(vaults):
            console.print(NO_MATCH_HINT, markup=False)
        else:
            target = (
                "" if shared_vault or vault_path == Path(".") else f" --vault-path {vault_path}"
            )
            console.print(_empty_vault_hint(target), markup=False)


NO_MATCH_HINT = "No matches. Try fewer or different words."


def _empty_vault_hint(vault_arg: str = "") -> str:
    return (
        f'No notes in this vault yet. Add one with: ao write-note "..."{vault_arg}  '
        "(or save a .md file under work/, brain/, org/ or perf/; the next search picks it up)"
    )


def _relative_score(score: float, top: float) -> str:
    """Score as a fraction of the best hit in this result set (top hit = 1.00).

    Display only: ranking and the underlying scores are unchanged.  Raw BM25
    scores on a small vault can be as low as 1e-06 (FTS5 gives terms found in
    half the notes a tiny IDF), which reads as "no match" in a table.
    """
    if top <= 0:
        return f"{score:.4g}"
    return f"{score / top:.2f}"


@app.command()
def orphans(
    vault_path: Path = Path("."),
):
    """Find orphan notes (no wikilinks)."""
    ao = Ompa(vault_path, enable_semantic=False)
    orphan_notes = ao.vault.orphan_paths()
    if not orphan_notes:
        console.print("[green]No orphan notes found![/green]")
    else:
        console.print(f"[yellow]Found {len(orphan_notes)} orphan notes:[/yellow]")
        for path in orphan_notes:
            rel = path.relative_to(vault_path) if path.is_relative_to(vault_path) else path
            console.print(f"  - {rel}")


@app.command()
def wrap_up(
    vault_path: Path = Path("."),
):
    """Run wrap-up (stop) hook."""
    ao = Ompa(vault_path, enable_semantic=False)
    result = ao.stop()
    console.print(result.output)


@app.command()
def wings(
    vault_path: Path = Path("."),
):
    """List palace wings."""
    ao = Ompa(vault_path, enable_semantic=False)
    wing_list = ao.palace.list_wings()

    table = Table(title="Palace Wings")
    table.add_column("Name")
    table.add_column("Type")
    table.add_column("Keywords")

    for w in wing_list:
        table.add_row(w["name"], w["type"], ", ".join(w.get("keywords", [])))

    console.print(table)


@app.command()
def rooms(
    wing: str,
    vault_path: Path = Path("."),
):
    """List rooms in a wing."""
    ao = Ompa(vault_path, enable_semantic=False)
    room_list = ao.palace.list_rooms(wing)
    if not room_list:
        console.print(f"[yellow]No rooms found in wing '{wing}'[/yellow]")
    else:
        console.print(f"[bold]Rooms in {wing}:[/bold]")
        for r in room_list:
            drawers = ao.palace.get_drawers(wing, r)
            console.print(f"  - {r} ({len(drawers)} drawers)")


@app.command()
def tunnel(
    wing_a: str,
    wing_b: str,
    vault_path: Path = Path("."),
):
    """Find tunnels between two wings."""
    ao = Ompa(vault_path, enable_semantic=False)
    tunnels = ao.palace.find_tunnels(wing_a, wing_b)
    if not tunnels:
        console.print(f"[yellow]No tunnels between {wing_a} and {wing_b}[/yellow]")
    else:
        console.print(f"[bold]Tunnels between {wing_a} and {wing_b}:[/bold]")
        for t in tunnels:
            console.print(f"  - {t['wing_a']}/{t['room']} <-> {t['wing_b']}/{t['room']}")


@app.command()
def kg_query(
    entity: str,
    as_of: str = None,
    vault_path: Path = Path("."),
):
    """Query the knowledge graph."""
    ao = Ompa(vault_path, enable_semantic=False)
    triples = ao.kg.query_entity(entity, as_of=as_of)

    if not triples:
        console.print(f"[yellow]No facts found for '{entity}'[/yellow]")
        return

    console.print(f"[bold]Facts about {entity}:[/bold]")
    if as_of:
        console.print(f"  (as of {as_of})")
    for t in triples:
        console.print(f"  {t.subject} --{t.predicate}--> {t.object}")


@app.command()
def kg_timeline(
    entity: str,
    vault_path: Path = Path("."),
):
    """Get entity timeline."""
    ao = Ompa(vault_path, enable_semantic=False)
    timeline = ao.kg.timeline(entity)

    if not timeline:
        console.print(f"[yellow]No timeline for '{entity}'[/yellow]")
        return

    console.print(f"[bold]Timeline: {entity}[/bold]")
    for event in timeline:
        date_str = event.get("date", "unknown")
        console.print(f"  [{date_str}] {event['label']}")


@app.command()
def kg_view(
    entity: list[str] | None = typer.Argument(
        None, help="Start at this entity (default: the whole graph)"
    ),
    vault_path: Path = Path("."),
    out: Path | None = typer.Option(
        None, help="Where to write the page (default: kg-view.html in the vault's .palace folder)"
    ),
    no_open: bool = typer.Option(
        False, "--no-open", help="Write the page without opening a browser"
    ),
):
    """See the knowledge graph as a picture: one offline page in your browser."""
    from ompa.kg_schema import KG_RELATIVE_PATH
    from ompa.kg_view import PAGE_NAME, KGViewError, build_page, open_page, write_page
    from ompa.knowledge_graph import AccessDeniedError

    try:
        root = vault_path.expanduser().resolve()
        if not (root / KG_RELATIVE_PATH).exists():
            raise KGViewError(
                f"No OMPA vault at {root}. Pass --vault-path with your vault's folder."
            )
        ao = Ompa(root, enable_semantic=False, read_only=True)
        facts = [
            (t.subject, t.predicate, t.object, t.valid_from, t.valid_to, _fact_source(t, root))
            for t in ao.kg.all_triples()
        ]
        if not facts:
            raise KGViewError(
                "The graph has no facts yet. Run: ompa kg-populate, with the same --vault-path"
            )
        page = build_page(
            facts,
            title=root.name or "OMPA",
            command="ompa kg-view",
            focus=" ".join(entity) if entity else None,
            hide=("in_folder", "in_subfolder", "created_on"),
            notes=[root],
        )
        path = write_page(out or root / ".palace" / PAGE_NAME, page).resolve()
    except (KGViewError, AccessDeniedError) as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1) from None
    opened = not no_open and open_page(path)
    typer.echo(f"Graph page: {path}")
    typer.echo("Opened in your browser." if opened else f"Open it in any browser: {path.as_uri()}")


def _fact_source(t, vault: Path) -> str | None:
    """Where a fact came from: the note's path in the vault, and the line."""
    if not t.source_file:
        return None
    path = Path(t.source_file)
    if path.is_relative_to(vault):
        path = path.relative_to(vault)
    elif not path.is_absolute() and vault.name in path.parts[:-1] and ".." not in path.parts:
        # A vault opened by a relative path: what leads to the vault is part of the source.
        inside = Path(*path.parts[path.parts.index(vault.name) + 1 :])
        if not (vault / path).is_file() and (vault / inside).is_file():
            path = inside
    return f"{path.as_posix()}:{t.source_line}" if t.source_line else path.as_posix()


@app.command()
def kg_stats(
    vault_path: Path = Path("."),
):
    """Show KG statistics."""
    ao = Ompa(vault_path, enable_semantic=False)
    stats = ao.kg.stats()
    console.print("[bold]Knowledge Graph Stats[/bold]")
    for k, v in stats.items():
        console.print(f"  {k}: {v}")


@app.command()
def validate(
    vault_path: Path = Path("."),
):
    """Validate all notes in the vault."""
    ao = Ompa(vault_path, enable_semantic=False)
    from ompa import Vault

    vault = Vault(vault_path)
    notes = vault.list_notes()

    total = 0
    warnings_list = []
    for note in notes:
        result = ao.validate_write(str(note.path))
        if result["warnings"]:
            total += 1
            for w in result["warnings"]:
                rel = (
                    note.path.relative_to(vault_path)
                    if note.path.is_relative_to(vault_path)
                    else note.path
                )
                warnings_list.append(f"  {rel}: {w}")

    if warnings_list:
        console.print(f"[yellow]Found {total} notes with warnings:[/yellow]")
        for w in warnings_list:
            console.print(w)
    else:
        console.print("[green]All notes valid![/green]")


@app.command()
def rebuild_index(
    vault_path: Path = Path("."),
):
    """Rebuild the search indexes (keyword, plus semantic when available)."""
    ao = Ompa(vault_path, enable_semantic=True)
    count = ao.rebuild_index()
    console.print(f"[green]Rebuilt index: {count} files indexed[/green]")


@app.command()
def kg_populate(
    vault_path: Path = Path("."),
):
    """Populate KG from vault notes (wikilinks, tags, folders)."""
    ao = Ompa(vault_path, enable_semantic=False)
    count = ao.kg_populate()
    stats = ao.kg.stats()
    console.print(f"[green]KG populated: {count} triples added[/green]")
    console.print(f"  Entities: {stats['entity_count']}")
    console.print(f"  Total facts: {stats['triple_count']}")
    console.print(f"  Current facts: {stats['current_facts']}")


@app.command()
def sync(
    vault_path: Path = Path("."),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path"),
    backend: str | None = typer.Option(
        None,
        help="Sync backend: git | s3 | rsync. Omits remote push if not set.",
    ),
    remote: str | None = typer.Option(
        None, help="Remote target (git remote, S3 bucket, rsync host)"
    ),
    message: str = typer.Option("chore: vault sync", help="Commit/sync message"),
    push: bool = typer.Option(True, help="Push to remote after local sync"),
):
    """Full sync: rebuild KG + palace + index, then optionally push to remote."""
    ao = make_ompa(vault_path, shared_vault, personal_vault, enable_semantic=True)
    result = ao.sync()
    console.print("[green]Local sync complete![/green]")
    console.print(f"  KG triples: {result['kg_triples']}")
    console.print(f"  Palace wings: {result['palace_wings']}")
    console.print(f"  Indexed files: {result['indexed_files']}")
    if "personal_kg_triples" in result:
        console.print(f"  Personal KG triples: {result['personal_kg_triples']}")
        console.print(f"  Personal palace wings: {result['personal_palace_wings']}")

    if backend and push:
        _sync_remote(vault_path, backend, remote, message)


@app.command()
def write_note(
    content: str,
    vault: str | None = typer.Option(None, help="Target vault: shared or personal"),
    tags: str | None = typer.Option(None, help="Comma-separated tags"),
    file_path: str | None = typer.Option(None, help="Target file path"),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path"),
    vault_path: Path = Path("."),
):
    """Write content to the appropriate vault (auto-classifies in dual mode)."""
    ao = make_ompa(vault_path, shared_vault, personal_vault, enable_semantic=False)
    tag_list = [t.strip() for t in tags.split(",")] if tags else []
    result = ao.write(content, file_path=file_path, tags=tag_list, vault=vault)
    console.print(f"[green]Written to {result['vault']} vault[/green]")
    console.print(f"  Path: {result['path']}")
    console.print(f"  Classified as: {result['classified_as']}")


@app.command()
def export(
    note_path: str,
    shared_vault: Path = typer.Option(..., help="Shared vault path"),
    personal_vault: Path = typer.Option(..., help="Personal vault path"),
    sanitize: bool = typer.Option(True, help="Remove personal markers"),
    confirm: bool = typer.Option(False, help="Skip confirmation, export directly"),
):
    """Export a note from personal vault to shared vault."""
    ao = make_ompa(shared_vault_path=shared_vault, personal_vault_path=personal_vault)
    result = ao.export_to_shared(note_path, confirm=not confirm, sanitize=sanitize)
    if result.get("action") == "preview":
        console.print("[yellow]Preview (run with --confirm to export):[/yellow]")
        console.print(f"  From: {result['source']}")
        console.print(f"  To: {result['target']}")
        console.print(f"  Content: {result['preview'][:200]}...")
    elif result.get("success"):
        console.print("[green]Exported to shared vault[/green]")
        console.print(f"  {result['source']} -> {result['target']}")
    else:
        console.print(f"[red]Export failed: {result.get('error')}[/red]")


@app.command()
def import_note(
    note_path: str,
    shared_vault: Path = typer.Option(..., help="Shared vault path"),
    personal_vault: Path = typer.Option(..., help="Personal vault path"),
    link_back: bool = typer.Option(True, help="Maintain reference to original"),
):
    """Import a note from shared vault to personal vault."""
    ao = make_ompa(shared_vault_path=shared_vault, personal_vault_path=personal_vault)
    result = ao.import_to_personal(note_path, link_back=link_back)
    if result.get("success"):
        console.print("[green]Imported to personal vault[/green]")
        console.print(f"  {result['source']} -> {result['target']}")
    else:
        console.print(f"[red]Import failed: {result.get('error')}[/red]")


@app.command()
def migrate(
    shared_path: Path = typer.Option(..., help="New shared vault path"),
    personal_path: Path = typer.Option(..., help="New personal vault path"),
    vault_path: Path = Path("."),
    rules: str = typer.Option("auto", help="Classification: auto or all-shared"),
):
    """Migrate single vault to dual-vault architecture."""
    ao = Ompa(vault_path, enable_semantic=False)
    result = ao.migrate_to_dual_vault(shared_path, personal_path, rules)
    console.print("[green]Migration complete![/green]")
    console.print(f"  Shared notes: {result['shared_notes']}")
    console.print(f"  Personal notes: {result['personal_notes']}")
    console.print(f"  Config saved: {result['config_saved']}")


def _sync_remote(vault_path: Path, backend: str, remote: str | None, message: str) -> None:
    """Push vault to a remote backend and print the result."""
    from ompa.sync import GitSyncBackend, RsyncBackend, S3SyncBackend, SyncBackend

    b = backend.lower()
    syncer: SyncBackend | None = None
    try:
        if b == "git":
            parts = (remote or "origin/main").split("/", 1)
            git_remote, branch = (parts[0], parts[1]) if len(parts) == 2 else (parts[0], "main")
            syncer = GitSyncBackend(remote=git_remote, branch=branch)
        elif b == "s3":
            if not remote:
                console.print("[red]--remote required for S3 backend (bucket name)[/red]")
                return
            syncer = S3SyncBackend(bucket=remote)
        elif b == "rsync":
            if not remote:
                console.print("[red]--remote required for rsync backend (user@host:/path)[/red]")
                return
            syncer = RsyncBackend(remote=remote)
        else:
            console.print(f"[red]Unknown backend: {backend!r}. Choose git | s3 | rsync[/red]")
            return

        if syncer is None:
            return
        result = syncer.push(vault_path, message=message)
        if result.success:
            console.print(f"[green]Remote push ({b}): {result.message}[/green]")
        else:
            console.print(f"[red]Remote push ({b}) failed: {result.error}[/red]")
    except Exception as e:
        console.print(f"[red]Sync error: {e}[/red]")


@app.command()
def doctor(
    vault_path: Path = Path("."),
):
    """Check vault health — structure, KG, palace, semantic index, orphans."""
    from rich import box

    ao = Ompa(vault_path, enable_semantic=False)
    checks: list[tuple[str, str, str]] = []

    # Vault root
    if vault_path.exists():
        checks.append(("OK", "Vault root", str(vault_path.absolute())))
    else:
        checks.append(("ERROR", "Vault root", f"Not found: {vault_path.absolute()}"))

    # Folder structure
    for folder in ["brain", "work", "org", "perf"]:
        fp = vault_path / folder
        if fp.exists():
            note_count = len(list(fp.rglob("*.md")))
            checks.append(("OK", f"{folder}/", f"{note_count} notes"))
        else:
            checks.append(("WARN", f"{folder}/", "Missing — run `ompa init` to create"))

    # Palace metadata
    palace_dir = vault_path / ".palace"
    if palace_dir.exists():
        ps = ao.palace.stats()
        checks.append(("OK", ".palace/", f"{ps['wing_count']} wings, {ps['room_count']} rooms"))
    else:
        checks.append(("WARN", ".palace/", "Not built — run `ompa init`"))

    # Knowledge graph
    kg_db = vault_path / ".palace" / "knowledge_graph.sqlite3"
    if kg_db.exists():
        ks = ao.kg.stats()
        if ks["triple_count"] > 0:
            checks.append(
                (
                    "OK",
                    "Knowledge Graph",
                    f"{ks['entity_count']} entities, {ks['triple_count']} triples",
                )
            )
        else:
            checks.append(("WARN", "Knowledge Graph", "Empty — run `ompa kg-populate` to fill"))
    else:
        checks.append(("WARN", "Knowledge Graph", "Not initialized — run `ompa init`"))

    # Semantic index
    index_path = vault_path / ".palace" / "semantic_index"
    if index_path.exists() and any(index_path.iterdir()):
        checks.append(("OK", "Semantic Index", "Present"))
    else:
        checks.append(("INFO", "Semantic Index", "Not built — run `ompa rebuild-index` (optional)"))

    # Orphans
    try:
        orphan_list = ao.vault.orphan_paths()
        if not orphan_list:
            checks.append(("OK", "Orphan notes", "None"))
        else:
            checks.append(("WARN", "Orphan notes", f"{len(orphan_list)} notes with no wikilinks"))
    except Exception:
        checks.append(("WARN", "Orphan notes", "Check failed"))

    # Total notes
    try:
        vs = ao.get_stats()
        checks.append(("OK", "Total notes", str(vs["total_notes"])))
    except Exception:
        checks.append(("WARN", "Total notes", "Could not read vault"))

    # Render
    styles = {"OK": "green", "WARN": "yellow", "ERROR": "red", "INFO": "blue"}
    table = Table(title="OMPA Health Check", box=box.ROUNDED)
    table.add_column("Status", width=8)
    table.add_column("Check", min_width=22)
    table.add_column("Detail")

    for status, check, detail in checks:
        s = styles.get(status, "white")
        table.add_row(f"[{s}]{status}[/{s}]", check, detail)

    console.print(table)

    errors = sum(1 for s, _, _ in checks if s == "ERROR")
    warns = sum(1 for s, _, _ in checks if s == "WARN")

    if errors:
        console.print(f"\n[red]✗ {errors} error(s), {warns} warning(s)[/red]")
    elif warns:
        console.print(f"\n[yellow]⚠ {warns} warning(s) — vault operational but incomplete[/yellow]")
    else:
        console.print("\n[green]✓ Vault is healthy[/green]")


@app.command()
def migrate_vault(
    vault_path: Path = Path("."),
    dry_run: bool = typer.Option(False, help="Show what would change without applying"),
    force: bool = typer.Option(False, help="Re-run all migrations from scratch"),
):
    """Apply pending schema migrations to the vault (.palace/ indexes, WAL mode)."""
    from ompa.migration import VaultMigrator

    migrator = VaultMigrator()
    report = migrator.check(vault_path)
    console.print(str(report))

    if report.is_current and not force:
        console.print("[green]✓ Vault is up to date — nothing to migrate[/green]")
        return

    if dry_run:
        console.print("\n[yellow]Dry run — no changes will be made[/yellow]")

    result = migrator.run(vault_path, dry_run=dry_run, force=force)
    console.print()
    console.print(str(result))

    if result.success:
        console.print(
            "[green]✓ Migration complete[/green]"
            if not dry_run
            else "[yellow]Dry run complete — re-run without --dry-run to apply[/yellow]"
        )
    else:
        console.print(f"[red]✗ {len(result.errors)} migration error(s)[/red]")


# ---------------------------------------------------------------------------
# Audit memory: audit chain, erasure, retention, legal holds, ACL
# ---------------------------------------------------------------------------

audit_app = typer.Typer(help="Tamper-evident audit log (hash chain + Merkle checkpoints)")
app.add_typer(audit_app, name="audit")

_PRINCIPAL_HELP = "Principal (user/agent id) to act as; default $OMPA_PRINCIPAL"


def _gov_ompa(vault_path: Path, principal: str | None, key: Path | None = None, **kw) -> Ompa:
    return make_ompa(vault_path, enable_semantic=False, principal=principal, audit_key=key, **kw)


def _load_verifier(key: Path | None):
    if key is None:
        return None
    from ompa.audit import load_key

    return load_key(key)


def _dump(obj) -> None:
    import json

    console.print_json(json.dumps(obj, default=str))


@audit_app.command("enable")
def audit_enable(
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
    key: Path | None = typer.Option(None, help="Signing key file (see `ao audit keygen`)"),
):
    """Enable the audit log on an existing vault and record a baseline snapshot."""
    ao = make_ompa(
        vault_path, enable_semantic=False, principal=principal, audit=False, audit_key=key
    )
    _dump(ao.enable_audit())


@audit_app.command("verify")
def audit_verify(
    vault_path: Path = Path("."),
    key: Path | None = typer.Option(None, help="Public key (Ed25519 PEM) or HMAC key file"),
    anchor: list[Path] = typer.Option(None, help="Head JSON saved earlier by `ao audit head`"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
    as_json: bool = typer.Option(False, "--json", help="Print the full report as JSON"),
):
    """Verify the chain, checkpoints, head, signatures and note drift (exit 1 on failure)."""
    import json

    ao = _gov_ompa(vault_path, principal)
    anchors = [json.loads(p.read_text()) for p in anchor or []]
    rep = ao.audit_verify(verifier=_load_verifier(key), anchors=anchors or None)
    if as_json:
        _dump(rep)
    else:
        for name, r in rep.items():
            if name == "ok":
                continue
            if not r.get("enabled", True):
                console.print(f"[yellow]{name}: audit not enabled[/yellow]")
                continue
            mark = "[green]OK[/green]" if r["ok"] else "[red]FAILED[/red]"
            console.print(
                f"{name}: {mark}  entries={r['entries']} checkpoints={r['checkpoints']} "
                f"signatures={r['signatures_checked']} redacted={r['redacted_entries']} "
                f"({r['seconds']:.3f}s)"
            )
            for i in r["issues"][:20]:
                console.print(f"  [red]{i['kind']}[/red] seq={i['seq']} {i['detail']}")
            for w in r["warnings"][:5]:
                console.print(f"  [yellow]warning[/yellow] {w}")
            d = r.get("drift") or {}
            if any(d.values()):
                console.print(f"  [yellow]drift[/yellow] {d}")
    raise typer.Exit(0 if rep["ok"] else 1)


@audit_app.command("head")
def audit_head(
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Print the chain head; store it outside the vault to anchor later verification."""
    _dump(_gov_ompa(vault_path, principal).audit_head())


@audit_app.command("log")
def audit_log(
    vault_path: Path = Path("."),
    last: int = typer.Option(20, help="Show the last N entries"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Show recent audit entries."""
    ao = _gov_ompa(vault_path, principal)
    ao.gov.require("read", "audit.log")
    log = ao.gov.audit
    if log is None:
        console.print("[yellow]audit not enabled[/yellow]")
        raise typer.Exit(1)
    start = max(1, log.head().get("seq", 0) - last + 1)
    table = Table(title="Audit log")
    for col in ("seq", "ts (UTC)", "actor", "action", "body"):
        table.add_column(col)
    for e in log.entries(start):
        body = (
            "[redacted]"
            if e.redacted
            else str({k: v for k, v in (e.body or {}).items() if k != "_salt"})
        )
        table.add_row(str(e.seq), e.ts, e.actor, e.action, body[:80])
    console.print(table)


@audit_app.command("export")
def audit_export(
    out: Path,
    vault_path: Path = Path("."),
    start: int = 1,
    end: int | None = None,
    proof: list[int] = typer.Option(None, help="Include Merkle inclusion proofs for these seqs"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Write an evidence bundle (JSON) for entries START..END."""
    import json

    bundle = _gov_ompa(vault_path, principal).audit_export(
        start=start, end=end, proofs_for=proof or None
    )
    out.write_text(json.dumps(bundle, indent=1, sort_keys=True), encoding="utf-8")
    console.print(f"[green]wrote {out}[/green] ({len(bundle['entries'])} entries)")


@audit_app.command("verify-bundle")
def audit_verify_bundle(
    bundle: Path,
    key: Path | None = typer.Option(None, help="Public key / HMAC key to check signatures"),
):
    """Verify an exported evidence bundle offline (exit 1 on failure)."""
    import json

    from ompa.audit import verify_bundle

    rep = verify_bundle(json.loads(bundle.read_text(encoding="utf-8")), _load_verifier(key))
    _dump(rep.to_dict())
    raise typer.Exit(0 if rep.ok else 1)


@audit_app.command("keygen")
def audit_keygen(
    path: Path,
    alg: str = typer.Option("ed25519", help="ed25519 (needs ompa[audit]) or hmac"),
):
    """Generate a signing key (file mode 0600; never overwrites)."""
    from ompa.audit import generate_key

    out = generate_key(path, alg=alg)
    console.print(f"[green]key written: {out}[/green]")
    if alg == "ed25519":
        console.print(f"public key: {out.with_suffix(out.suffix + '.pub')}")


@audit_app.command("as-of")
def audit_as_of(
    when: str,
    entity: str,
    vault_path: Path = Path("."),
    valid_at: str | None = typer.Option(None, help="Valid-time date (default: date of WHEN)"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """What did the agent know about ENTITY at time WHEN (ISO, UTC if no offset)?"""
    with _gov_ompa(vault_path, principal).as_of(when) as view:
        facts = view.facts(entity, valid_at=valid_at)
        _dump(
            {
                "stats": view.stats(),
                "facts": [
                    {"s": f.subject, "p": f.predicate, "o": f.object, "citation": f.citation}
                    for f in facts
                ],
            }
        )


@app.command()
def forget(
    subject: str,
    alias: list[str] = typer.Option(None, help="Additional names for the same subject"),
    vault_path: Path = Path("."),
    dry_run: bool = typer.Option(False, help="Only report what would be erased"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Right to erasure: delete/redact SUBJECT everywhere, keep a tombstone in the chain."""
    from ompa.governance import _subjects

    subjects = [subject, *(alias or [])]
    try:
        _subjects(subjects)
    except ValueError as e:
        raise typer.BadParameter(str(e), param_hint="SUBJECT / --alias") from None
    ao = _gov_ompa(vault_path, principal)
    if not dry_run and not yes:
        plan = ao.forget(subjects, dry_run=True)
        _dump(plan)
        typer.confirm("Erase permanently?", abort=True)
    _dump(ao.forget(subjects, dry_run=dry_run))


@app.command()
def delete(
    file_path: str = typer.Argument(..., help="Vault-relative path of the note to delete"),
    vault_path: Path = Path("."),
    vault: str | None = typer.Option(None, help="shared or personal (dual-vault only)"),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path (dual-vault)"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path (dual-vault)"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Move one note to the vault's trash (undo with `ompa restore TRASH_ID`)."""
    ao = _gov_ompa(
        vault_path, principal, shared_vault_path=shared_vault, personal_vault_path=personal_vault
    )
    result = ao.delete_note(file_path, vault=vault)
    _dump(result)
    if not result.get("success"):
        raise typer.Exit(1)


@app.command()
def restore(
    trash_id: str = typer.Argument(..., help="Trash id from `ompa delete` or `ompa trash`"),
    vault_path: Path = Path("."),
    vault: str | None = typer.Option(None, help="shared or personal (dual-vault only)"),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path (dual-vault)"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path (dual-vault)"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Put a deleted note back where it was."""
    ao = _gov_ompa(
        vault_path, principal, shared_vault_path=shared_vault, personal_vault_path=personal_vault
    )
    result = ao.restore_note(trash_id, vault=vault)
    _dump(result)
    if not result.get("success"):
        raise typer.Exit(1)


trash_app = typer.Typer(
    help="Deleted notes: `ompa trash` lists them, `ompa trash empty` deletes them for good",
    invoke_without_command=True,
)
app.add_typer(trash_app, name="trash")


@trash_app.callback()
def trash_list(
    ctx: typer.Context,
    vault_path: Path = Path("."),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path (dual-vault)"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path (dual-vault)"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """List deleted notes, newest first."""
    if ctx.invoked_subcommand is not None:
        return
    ao = _gov_ompa(
        vault_path, principal, shared_vault_path=shared_vault, personal_vault_path=personal_vault
    )
    _dump(ao.list_trash())


@trash_app.command("empty")
def trash_empty(
    trash_id: list[str] = typer.Argument(None, help="Entries to delete (default: every one)"),
    vault_path: Path = Path("."),
    shared_vault: Path | None = typer.Option(None, help="Shared vault path (dual-vault)"),
    personal_vault: Path | None = typer.Option(None, help="Personal vault path (dual-vault)"),
    dry_run: bool = typer.Option(False, help="Only report what would be deleted"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Delete trashed notes for good (admin; legal holds are kept)."""
    ao = _gov_ompa(
        vault_path, principal, shared_vault_path=shared_vault, personal_vault_path=personal_vault
    )
    ids = list(trash_id) if trash_id else None
    if not dry_run and not yes:
        _dump(ao.empty_trash(ids, dry_run=True))
        typer.confirm("Delete these notes permanently?", abort=True)
    _dump(ao.empty_trash(ids, dry_run=dry_run))


retention_app = typer.Typer(help="Retention rules (TTL per vault, tag, folder or predicate)")
app.add_typer(retention_app, name="retention")


@retention_app.command("add")
def retention_add(
    ttl_days: float,
    vault_path: Path = Path("."),
    tag: str | None = None,
    folder: str | None = None,
    predicate: str | None = None,
    all_notes: bool = typer.Option(False, "--all", help="Apply to every note in the vault"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Add a retention rule (exactly one of --tag/--folder/--predicate/--all)."""
    scope = {k: v for k, v in (("tag", tag), ("folder", folder), ("predicate", predicate)) if v}
    if all_notes:
        scope["all"] = True
    _dump(_gov_ompa(vault_path, principal).add_retention_rule(ttl_days, **scope))


@retention_app.command("list")
def retention_list(
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Show retention rules and legal holds."""
    _dump(_gov_ompa(vault_path, principal).policies())


@retention_app.command("apply")
def retention_apply(
    vault_path: Path = Path("."),
    dry_run: bool = typer.Option(False, help="Only report what would expire"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Delete expired notes/facts (legal holds are skipped)."""
    _dump(_gov_ompa(vault_path, principal).apply_retention(dry_run=dry_run))


@retention_app.command("remove")
def retention_remove(
    policy_id: str,
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Remove a retention rule (or release a hold) by id."""
    _dump(_gov_ompa(vault_path, principal).remove_policy(policy_id))


hold_app = typer.Typer(help="Legal holds (block deletion, overwrite, expiry and erasure)")
app.add_typer(hold_app, name="hold")


@hold_app.command("add")
def hold_add(
    value: str,
    kind: str = typer.Option("subject", help="subject | path | tag"),
    reason: str = "",
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Place a legal hold."""
    ao = _gov_ompa(vault_path, principal)
    try:
        hold = ao.add_legal_hold(value, kind=kind, reason=reason)
    except ValueError as e:
        raise typer.BadParameter(str(e), param_hint="VALUE") from None
    _dump(hold)


@hold_app.command("release")
def hold_release(
    hold_id: str,
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Release a legal hold by id."""
    _dump(_gov_ompa(vault_path, principal).remove_policy(hold_id))


acl_app = typer.Typer(help="Vault access control (read / write / admin)")
app.add_typer(acl_app, name="acl")


@acl_app.command("init")
def acl_init(
    owner: str,
    vault_path: Path = Path("."),
    reader: list[str] = typer.Option(None, help="Grant read (principal, team:<name> or *)"),
    writer: list[str] = typer.Option(None, help="Grant write"),
    team: list[str] = typer.Option(None, help="Define a team: name=alice,bob"),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Make the vault private to OWNER (plus explicit grants).  Enables audit."""
    from ompa.governance import AccessPolicy

    teams = {}
    for t in team or []:
        name, _, members = t.partition("=")
        teams[name] = [m for m in members.split(",") if m]
    acl = AccessPolicy.template(owner, readers=reader, writers=writer, teams=teams)
    _dump(_gov_ompa(vault_path, principal or owner).set_acl(acl))


@acl_app.command("show")
def acl_show(
    vault_path: Path = Path("."),
    principal: str | None = typer.Option(None, help=_PRINCIPAL_HELP),
):
    """Print the vault ACL."""
    ao = _gov_ompa(vault_path, principal)
    ao.gov.require("read", "acl.show")
    _dump(ao.gov.acl.data if ao.gov.acl else {"acl": None, "note": "open vault"})


def main():
    from ompa.governance import AccessDeniedError, LegalHoldError

    try:
        app()
    except (AccessDeniedError, LegalHoldError) as e:
        console.print(f"[red]{type(e).__name__}: {e}[/red]")
        raise SystemExit(3) from None


if __name__ == "__main__":
    main()

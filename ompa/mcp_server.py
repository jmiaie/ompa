"""
OMPA MCP Server
Provides 28 tools via the Model Context Protocol (9 listed by default; --profile full
lists all of them).
Works with Claude Desktop, Cursor, Windsurf, and any MCP-compatible client.

Usage:
    # Claude Desktop
    claude mcp add ompa -- python -m ompa.mcp_server

    # Then in any Claude session, use the tools:
    # - ao_session_start: Start a session, load context
    # - ao_classify: Classify a message
    # - ao_search: Search the vault
    # - ao_kg_query: Query the knowledge graph
    # - ao_palace_wings: List palace wings
    # - etc.
"""

import argparse
import contextlib
import contextvars
import difflib
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from ompa import Ompa as _Ompa
from ompa import __version__
from ompa.config import make_ompa
from ompa.governance import AccessDeniedError, AccessPolicy, LegalHoldError
from ompa.knowledge_graph import ReadOnlyError, check_date
from ompa.semantic_lite import WARMUP, start_warmup

# One JSON-RPC line. A max-size note (Ompa.MAX_NOTE_CHARS) of characters that
# JSON escapes as ``\uXXXX`` is about 6 MB; 8 MB leaves room for the envelope
# and still refuses the 10 MB line that a confused agent can send.
MAX_STDIN_CHARS = 8_000_000

# Principal for the tool call being handled.  If the server operator pins one
# with $OMPA_PRINCIPAL, a client-supplied ``principal`` argument that differs is
# rejected (MCP stdio has no authentication; see docs/AUDIT.md threat model).
_PRINCIPAL: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ompa_principal", default=None
)


# True while a call to a read-only server is handled (see handle_call_tool).
# Every vault a tool opens goes through Ompa() or _make_ompa() below, which read
# it, so a vault named in the call's own arguments is opened read-only too.
_READ_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar("ompa_read_only", default=False)

# When each vault was last checked for notes edited outside OMPA.  Every tool
# call builds its own Ompa, so without a clock that outlives the call each
# search began with a walk of the whole vault, which made the call four times as
# long as the search at 10,000 notes.  Only the time of the check is shared;
# nothing about a principal is.
_REFRESH_CLOCK: dict = {}

# The loaded semantic index of each vault this server has searched (at most
# Ompa.SEMANTIC_CACHE_VAULTS of them).  Without it every search read and parsed
# the whole index again, which at 10,000 notes took as long as the search.  A
# call reuses an index only while it still matches the files on disk, and each
# call's own Ompa still decides what its principal may read.
_SEMANTIC_CACHE: dict = {}


def _refresh_interval() -> float:
    """Seconds between those checks: $OMPA_INDEX_REFRESH_SECONDS, default 1."""
    try:
        return max(0.0, float(os.environ.get("OMPA_INDEX_REFRESH_SECONDS", "1")))
    except ValueError:
        return 1.0


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def Ompa(*args, **kwargs) -> _Ompa:  # noqa: N802 - drop-in for the class inside tools
    """Construct :class:`ompa.Ompa` acting as the current call's principal.

    ``OMPA_CONTEXTUAL_INDEX=1`` and ``OMPA_TIME_EXPAND=1`` turn those opt-in
    features on for every tool call. Unset, both stay off.
    """
    kwargs.setdefault("principal", _PRINCIPAL.get())
    kwargs.setdefault("read_only", _READ_ONLY.get())
    kwargs.setdefault("refresh_clock", _REFRESH_CLOCK)
    kwargs.setdefault("semantic_cache", _SEMANTIC_CACHE)
    kwargs.setdefault("index_refresh_interval", _refresh_interval())
    if _env_flag("OMPA_CONTEXTUAL_INDEX"):
        kwargs.setdefault("contextual_index", True)
    if _env_flag("OMPA_TIME_EXPAND"):
        kwargs.setdefault("time_expand", True)
    return _Ompa(*args, **kwargs)


def _make_ompa(arguments: dict, enable_semantic: bool = False) -> _Ompa:
    return make_ompa(
        vault_path=arguments.get("vault_path", "."),
        shared_vault_path=arguments.get("shared_vault_path"),
        personal_vault_path=arguments.get("personal_vault_path"),
        enable_semantic=enable_semantic,
        principal=_PRINCIPAL.get(),
        read_only=_READ_ONLY.get(),
        refresh_clock=_REFRESH_CLOCK,
        semantic_cache=_SEMANTIC_CACHE,
        index_refresh_interval=_refresh_interval(),
    )


def _resolve_principal(arguments: dict) -> str | None:
    pinned = os.environ.get("OMPA_PRINCIPAL")
    asked = arguments.get("principal")
    if pinned and asked and asked != pinned:
        raise AccessDeniedError(f"principal {asked!r} does not match the server's pinned principal")
    return pinned or asked


# Permission each tool needs on its vault when the vault has an acl.json.
# Dual-vault tools (ao_write / ao_export / ao_import) are checked per vault by
# Ompa itself.  Denials are recorded in the vault's audit chain.
TOOL_PERMS = {
    "ao_session_start": "read",
    "ao_search": "read",
    "ao_retrieve": "read",
    "ao_kg_query": "read",
    "ao_kg_stats": "read",
    "ao_palace_wings": "read",
    "ao_palace_rooms": "read",
    "ao_validate": "read",
    "ao_status": "read",
    "ao_orphans": "read",
    "ao_classify": "read",
    "ao_audit_verify": "read",
    "ao_audit_head": "read",
    "ao_audit_export": "read",
    "ao_as_of": "read",
    "ao_write": "write",
    "ao_export": "write",
    "ao_import": "write",
    "ao_kg_add": "write",
    "ao_kg_populate": "write",
    "ao_palace_tunnel": "write",
    "ao_wrap_up": "write",
    "ao_sync": "write",
    "ao_init": "write",
    "ao_forget": "admin",
    # A delete goes to the trash and ao_restore undoes it, so it is less than an
    # overwrite (ao_write), which loses the old text for good with write alone.
    # Emptying the trash cannot be undone and is not an MCP tool (ompa trash empty).
    "ao_delete": "write",
    "ao_restore": "write",
    "ao_trash": "read",
}


# In a dual-vault call these check permission themselves, on the vault(s) they
# select (Ompa.delete_note / restore_note / list_trash), before they read or
# change anything there.  _enforce_acl would instead check vault_path, which
# then names neither of the two vaults.
OMPA_CHECKS_DUAL_VAULT = frozenset({"ao_delete", "ao_restore", "ao_trash"})


def _is_dual_vault_call(arguments: dict) -> bool:
    # the condition make_ompa() opens two vaults on
    return bool(arguments.get("shared_vault_path") and arguments.get("personal_vault_path"))


def _enforce_acl(name: str, vault_path: str) -> None:
    perm = TOOL_PERMS.get(name)
    if perm is None or not (Path(vault_path) / ".palace" / "acl.json").exists():
        return
    policy = AccessPolicy.load(Path(vault_path) / ".palace" / "acl.json")
    if policy is not None and policy.allows(_PRINCIPAL.get() or "", perm):
        return
    # logs access.denied to the chain, then raises
    Ompa(vault_path=vault_path, enable_semantic=False).gov.require(perm, "mcp:" + name)


# ---------------------------------------------------------------------------
# Tool Implementations
# ---------------------------------------------------------------------------


def ao_session_start(vault_path: str = ".") -> dict:
    """
    Start a session. Loads vault context: file listing, North Star,
    active work, palace wings, KG stats. ~2K tokens.
    """
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    result = ao.session_start()
    return {
        "success": result.success,
        "output": result.output,
        "tokens": result.tokens_hint,
    }


def ao_classify(message: str, vault_path: str = ".") -> dict:
    """Classify a user message into one of 15 types."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    c = ao.classify(message)
    return {
        "message_type": c.message_type.value,
        "confidence": c.confidence,
        "action": c.suggested_action,
        "routing_hints": c.routing_hints,
    }


def ao_search(
    query: str,
    vault_path: str = ".",
    limit: int = 5,
    time_expand: bool | None = None,
    reference_date: str | None = None,
    event_anchors: bool = False,
) -> dict:
    """Search the vault with hybrid semantic + keyword search."""
    hint = _warmup_hint()
    ao = Ompa(vault_path=vault_path, enable_semantic=hint is None)
    results = ao.search(
        query,
        limit=limit,
        time_expand=time_expand,
        reference_date=reference_date,
        event_anchors=event_anchors,
    )
    out = {
        "results": [
            {
                "path": r.path,
                "excerpt": r.content_excerpt,
                "score": r.score,
                "rank": i,
                "type": r.match_type,
                "citation": r.citation,
            }
            for i, r in enumerate(results, start=1)
        ]
    }
    out.update(_search_info(ao))
    _apply_warmup_hint(out, hint)
    if not results:
        out["hint"] = _empty_result_hint(ao)
    return out


KEYWORD_ONLY_HINT = (
    "Keyword search only: no embedding backend is installed, so notes are matched by "
    'their words, not their meaning. For hybrid search: pip install "ompa[semantic-lite]"'
)
MODEL_FAILED_HINT = (
    "Keyword search only: semantic search is installed but its embedding model could "
    "not be loaded (the server log on stderr says why)."
)


WARMING_HINT = (
    "Keyword search only for now: the semantic model is still loading in the background "
    "(ao_status shows semantic_warmup). Searches use it once it is ready."
)
OFFLINE_HINT = (
    "Keyword search only: the semantic model could not be downloaded or loaded (offline "
    "on first use?). Run `ompa warmup` once with network access, then restart the server."
)


def _warmup_hint() -> str | None:
    """Why this call must not wait for the embedding model, or None.

    While the server's background warmup is loading the lite model, a search
    that asked for it would wait on the model's lock (the first download is
    about 90 MB).  Search and retrieve run keyword-only instead and say so.
    """
    state = WARMUP.state
    if state == "warming":
        return WARMING_HINT
    if state == "unavailable":
        return OFFLINE_HINT
    return None


def _apply_warmup_hint(out: dict, hint: str | None) -> dict:
    if hint is not None:
        out["search"] = "keyword"
        out["search_hint"] = hint
    return out


def _search_info(ao: _Ompa) -> dict:
    """``search``: which search ran; ``search_hint`` when it was keyword only.

    Found by the 2026-12-11 smoke test: with no embedding backend working,
    search fell back to keyword only and nothing told the agent.
    """
    mode = ao.last_search_mode or "keyword"
    info: dict = {"search": mode}
    if mode in ("keyword", "name"):
        why = ao.semantic_unavailable_reason()
        if why == "not_installed":
            info["search_hint"] = KEYWORD_ONLY_HINT
        elif why == "model_failed":
            info["search_hint"] = MODEL_FAILED_HINT
    return info


EMPTY_VAULT_HINT = (
    "No notes in this vault yet. Add one with the ao_write tool, "
    "or save a .md file in the vault folder; the next search picks it up."
)
EMPTY_VAULT_HINT_READ_ONLY = (
    "No notes in this vault yet. This server is read-only; save a .md file in the vault "
    "folder and the next search picks it up."
)
NO_MATCH_HINT = "No matches. Try fewer or different words."


def _empty_result_hint(ao: _Ompa) -> str:
    """Why a search came back empty: an empty vault, or nothing matched."""
    if ao.has_notes():
        return NO_MATCH_HINT
    return EMPTY_VAULT_HINT_READ_ONLY if ao.read_only else EMPTY_VAULT_HINT


def _fact_dict(t, with_flag: bool) -> dict:
    row = {
        "subject": t.subject,
        "predicate": t.predicate,
        "object": t.object,
        "valid_from": t.valid_from,
        "valid_to": t.valid_to,
        "citation": t.citation,
    }
    if with_flag:
        row["superseded"] = t.superseded
    return row


def ao_kg_query(
    entity: str,
    vault_path: str = ".",
    as_of: str | None = None,
    include_superseded: bool = False,
) -> dict:
    """Query the knowledge graph for an entity.

    Names are matched exactly first.  When no fact names the entity at all,
    names that differ only in letter case are used instead (and listed under
    ``matched_names``).  When there is none of those either, up to 5 entity
    names that contain the query come back as ``suggestions``, without their
    facts.  Found by the 2026-12-11 smoke test: "falcon" returned nothing for
    "Project Falcon".
    """
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    kg = ao.kg
    as_of = check_date(as_of, "as_of")

    def facts_for(name: str) -> list:
        return kg.history(name) if include_superseded else kg.query_entity(name, as_of=as_of)

    out: dict = {"entity": entity}
    if kg.has_entity_facts(entity):
        names = [entity]
    else:
        names = kg.names_ignoring_case(entity)
        if names:
            out["matched_names"] = names
            out["note"] = (
                f"No entity is named {entity!r} exactly; these names match it "
                "when letter case is ignored."
            )
    triples, seen = [], set()
    for name in names:
        for t in facts_for(name):
            key = (t.subject, t.predicate, t.object, t.valid_from)
            if key not in seen:  # a fact between two of the names comes once
                seen.add(key)
                triples.append(t)
    out["facts"] = [_fact_dict(t, include_superseded) for t in triples]
    if not names:
        suggestions = kg.names_containing(entity, limit=KG_SUGGESTIONS)
        if suggestions:
            out["suggestions"] = suggestions
            out["hint"] = (
                f"No entity is named {entity!r}. Suggestions are entity names that "
                "contain it; their facts are not included. Query one by its exact name."
            )
    return out


KG_SUGGESTIONS = 5


def ao_audit_verify(vault_path: str = ".", key_path: str | None = None) -> dict:
    """Verify the vault's tamper-evident audit chain (+ note drift)."""
    verifier = None
    if key_path:
        from ompa.audit import load_key

        verifier = load_key(key_path)
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    return ao.audit_verify(verifier=verifier)


def ao_audit_head(vault_path: str = ".") -> dict:
    """Current chain head (store it elsewhere to anchor future verification)."""
    return Ompa(vault_path=vault_path, enable_semantic=False).audit_head()


def ao_audit_export(vault_path: str = ".", start: int = 1, end: int | None = None) -> dict:
    """Evidence bundle for entries start..end (capped at 10k entries per call)."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    if end is None or end - start + 1 > 10000:
        end = start + 9999
    return ao.audit_export(start=start, end=end)


def ao_forget(
    subject: str, vault_path: str = ".", aliases: list | None = None, dry_run: bool = True
) -> dict:
    """Right to erasure.  Defaults to a dry run; pass dry_run=false to erase."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    return {"receipts": ao.forget([subject, *(aliases or [])], dry_run=dry_run)}


def ao_as_of(when: str, entity: str, vault_path: str = ".", valid_at: str | None = None) -> dict:
    """What did the agent know about an entity at transaction time `when`?"""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    with ao.as_of(when) as view:
        return {
            "stats": view.stats(),
            "facts": [
                {
                    "subject": f.subject,
                    "predicate": f.predicate,
                    "object": f.object,
                    "citation": f.citation,
                }
                for f in view.facts(entity, valid_at=valid_at)
            ],
        }


def ao_kg_add(
    subject: str,
    predicate: str,
    object_: str,
    valid_from: str = None,
    source: str = None,
    vault_path: str = ".",
    supersede: bool = False,
) -> dict:
    """
    Add a fact to the knowledge graph.
    """
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    ao.kg.add_triple(
        subject,
        predicate,
        object_,
        valid_from=valid_from,
        source=source,
        supersede=supersede,
    )
    result = {"success": True, "added": f"{subject} --{predicate}--> {object_}"}
    if supersede:
        done = ao.kg.last_supersede
        # The values this call closed or removed (1.3.0 listed every closed
        # value the predicate ever had).
        result["superseded"] = [o for o, _ in done["closed"]] + list(done["replaced"])
        if done["replaced"]:
            result["replaced_same_day"] = list(done["replaced"])
            result["note"] = (
                "Values that started on the same day as the new one were removed, not "
                "closed: they were valid on no date."
            )
    return result


def ao_retrieve(
    query: str,
    vault_path: str = ".",
    limit: int = 3,
    max_chars: int = 1500,
    budget_chars: int = 4000,
    time_expand: bool | None = None,
    reference_date: str | None = None,
    event_anchors: bool = False,
) -> dict:
    """Search, then read a bounded slice of each hit. Caps are enforced in ``Ompa.retrieve``."""
    hint = _warmup_hint()
    ao = Ompa(vault_path=vault_path, enable_semantic=hint is None)
    out = ao.retrieve(
        query,
        limit=limit,
        max_chars=max_chars,
        budget_chars=budget_chars,
        time_expand=time_expand,
        reference_date=reference_date,
        event_anchors=event_anchors,
    )
    out.update(_search_info(ao))
    _apply_warmup_hint(out, hint)
    if not out["hits"]:
        out["hint"] = _empty_result_hint(ao)
    return out


def ao_kg_stats(vault_path: str = ".") -> dict:
    """Get knowledge graph statistics."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    return ao.kg.stats()


def ao_palace_wings(vault_path: str = ".") -> dict:
    """List all palace wings."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    return {"wings": ao.palace.list_wings()}


def ao_palace_rooms(wing: str, vault_path: str = ".") -> dict:
    """List rooms in a wing."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    rooms = ao.palace.list_rooms(wing)
    return {"wing": wing, "rooms": rooms}


def ao_palace_tunnel(wing_a: str, wing_b: str, room: str, vault_path: str = ".") -> dict:
    """Create a tunnel between two wings."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    ao.palace.create_tunnel(wing_a, wing_b, room)
    return {"success": True, "tunnel": f"{wing_a} <-> {wing_b} via {room}"}


def ao_validate(file_path: str, vault_path: str = ".") -> dict:
    """Validate a markdown file."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    return ao.validate_write(file_path)


def ao_wrap_up(vault_path: str = ".") -> dict:
    """Run session wrap-up."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    result = ao.stop()
    return {"success": result.success, "output": result.output}


def ao_status(vault_path: str = ".") -> dict:
    """Get full status (vault + palace + KG)."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    return {
        "vault": ao.get_stats(),
        "palace": ao.palace.stats(),
        "kg": ao.kg.stats(),
        "semantic_warmup": WARMUP.as_dict(),
        "read_only": ao.read_only,
    }


def ao_orphans(vault_path: str = ".") -> dict:
    """Find orphan notes."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    orphans = ao.vault.orphan_paths()
    return {
        "orphan_count": len(orphans),
        "orphans": [str(path) for path in orphans[:20]],
    }


def ao_kg_populate(vault_path: str = ".") -> dict:
    """
    Populate the knowledge graph from all vault notes.
    Extracts wikilinks, tags, folder structure, and dates into triples.
    """
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    count = ao.kg_populate()
    stats = ao.kg.stats()
    return {
        "success": True,
        "triples_added": count,
        "total_entities": stats["entity_count"],
        "total_facts": stats["triple_count"],
    }


def ao_sync(vault_path: str = ".") -> dict:
    """
    Full sync: rebuild KG, palace, and search index from vault.
    """
    ao = Ompa(vault_path=vault_path, enable_semantic=True)
    result = ao.sync()
    return {"success": True, **result}


def ao_write(arguments: dict) -> dict:
    """Write content to the appropriate vault (auto-classifies in dual mode)."""
    file_path = arguments.get("file_path")
    if file_path is not None:
        # The model picks this name.  Notes are markdown; anything else in a
        # vault is configuration or an index (.palace/acl.json, .git/...).
        target = Path(str(file_path))
        if target.suffix.lower() != ".md" or any(p.startswith(".") for p in target.parts):
            return {
                "error": "Invalid file_path",
                "detail": "ao_write writes markdown notes (*.md) outside hidden folders.",
            }
    ao = _make_ompa(arguments, enable_semantic=False)
    if file_path is not None:
        # The same rule for where the name leads: "work/note.md" may be a
        # symlink to .palace/acl.json, which is inside the vault and so passes
        # the vault-boundary check in write().
        roots = [ao.vault.vault_path]
        if ao.personal_vault is not None:
            roots.append(ao.personal_vault.vault_path)
        for root in roots:
            try:
                inside = (root / str(file_path)).resolve().relative_to(root.resolve())
            except (ValueError, OSError):
                continue  # outside this vault: write() refuses it
            if inside.suffix.lower() != ".md" or any(p.startswith(".") for p in inside.parts):
                return {
                    "error": "Invalid file_path",
                    "detail": "ao_write writes markdown notes (*.md) outside hidden folders.",
                }
    content = arguments.get("content", "")
    # Absent (or null) tags leave an existing note's tags alone; an empty list
    # or empty string clears them.
    tags_raw = arguments.get("tags")
    tags: list[str] | None = None
    if tags_raw is not None:
        if isinstance(tags_raw, str):  # documented form: comma-separated
            tags_raw = tags_raw.split(",")
        tags = [str(t).strip() for t in tags_raw if str(t).strip()]
    return ao.write(
        content,
        file_path=arguments.get("file_path"),
        tags=tags,
        vault=arguments.get("vault"),
        date=arguments.get("date") or None,
        valid_from=arguments.get("valid_from") or None,
    )


def ao_export(arguments: dict) -> dict:
    """Export a note from personal vault to shared vault."""
    ao = _make_ompa(arguments, enable_semantic=False)
    return ao.export_to_shared(
        note_path=arguments["note_path"],
        confirm=arguments.get("confirm", True),
        sanitize=arguments.get("sanitize", True),
    )


def ao_import(arguments: dict) -> dict:
    """Import a note from shared vault to personal vault."""
    ao = _make_ompa(arguments, enable_semantic=False)
    return ao.import_to_personal(
        note_path=arguments["note_path"],
        link_back=arguments.get("link_back", True),
    )


def ao_delete(arguments: dict) -> dict:
    """Move one note, or every note with a tag, to the vault's trash.

    By path: ``Ompa.delete_note`` (``dry_run`` defaults to false).  By tag:
    ``Ompa.delete_notes_by_tag``, which only lists the matches unless
    ``dry_run`` is false.
    """
    file_path = arguments.get("file_path")
    tag = arguments.get("tag")
    if bool(file_path) == bool(tag):
        return {
            "success": False,
            "error": "Pass exactly one of file_path (one note) or tag (every note with it).",
        }
    if file_path is not None:
        # Same rule as ao_write, before any vault is opened: notes are .md
        # files outside hidden folders, and '..' never leaves the vault.
        # Absolute paths are checked against the vault in Ompa._note_to_delete:
        # a vault may itself live under a hidden folder (~/.claude/vault).
        given = Path(str(file_path))
        parts = given.parts
        if ".." in parts or (not given.is_absolute() and any(p.startswith(".") for p in parts)):
            return {
                "success": False,
                "error": "file_path must be a .md note outside hidden folders, without '..'.",
            }
    ao = _make_ompa(arguments, enable_semantic=False)
    vault = arguments.get("vault")
    restore = "ao_restore (requires --profile full) with a trash_id puts a note back."
    if tag:
        dry_run = arguments.get("dry_run", True)
        result = ao.delete_notes_by_tag(str(tag), vault=vault, dry_run=dry_run is not False)
        if result.get("dry_run") and result.get("success"):
            result["hint"] = "Nothing was deleted. Call again with dry_run false to delete these."
        elif result.get("deleted"):
            result["hint"] = restore
        return result
    if arguments.get("dry_run") is True:
        target = ao._note_to_delete(str(file_path), vault)
        if isinstance(target, str):
            return {"success": False, "error": target}
        name, _, rel = target
        return {
            "success": True,
            "dry_run": True,
            "would_delete": [{"vault": name, "path": rel}],
            "hint": "Nothing was deleted. Call again without dry_run to delete it.",
        }
    result = ao.delete_note(str(file_path), vault=vault)
    if result.get("success"):
        result["hint"] = restore
    return result


def ao_restore(arguments: dict) -> dict:
    """Put a deleted note back (``Ompa.restore_note``)."""
    ao = _make_ompa(arguments, enable_semantic=False)
    return ao.restore_note(arguments["trash_id"], vault=arguments.get("vault"))


TRASH_LIST_MAX = 100


def ao_trash(arguments: dict) -> dict:
    """List deleted notes, newest first (``Ompa.list_trash``)."""
    ao = _make_ompa(arguments, enable_semantic=False)
    entries = ao.list_trash(vault=arguments.get("vault"))
    path = arguments.get("path")
    if path:
        entries = [e for e in entries if e["path"] == str(path).strip().strip("/")]
    limit = max(0, min(int(arguments.get("limit", 20)), TRASH_LIST_MAX))
    offset = max(0, int(arguments.get("offset", 0)))
    return {"count": len(entries), "entries": entries[offset : offset + limit]}


def ao_init(vault_path: str = ".") -> dict:
    """
    Initialize a new vault + palace structure.
    Creates all folders and essential brain notes.
    """
    from ompa import Vault

    vault = Vault(vault_path)
    stats = vault.get_stats()
    return {
        "success": True,
        "initialized": str(Path(vault_path).absolute()),
        "notes": stats["total_notes"],
        "brain_notes": stats["brain_notes"],
    }


# ---------------------------------------------------------------------------
# Tool Definitions
# ---------------------------------------------------------------------------

# Descriptions say what the call returns, when to use it, and which sibling
# tool to use instead.  Every property has a description and a type, and the
# same default the handler applies, except vault_path.  That property has no
# default: advertising "." made schema-filling clients and small models send
# the working directory, which the server refuses unless it was started there.
# The core profile omits vault_path from the listed schema.  It is still
# accepted on every tool.  Tool names and required property names match the
# handlers above; unknown properties are still ignored at call time.


def _prop(type_: str, description: str, **extra) -> dict:
    prop = {"type": type_, "description": description}
    prop.update(extra)
    return prop


def _vault_path() -> dict:
    return _prop(
        "string",
        "Another vault for this call. Omit it to use the server's vault "
        "($OMPA_VAULT_PATH, or the working directory when that is unset). "
        "A path outside that vault and $OMPA_VAULT_ROOTS is rejected, as is "
        "a path containing '..' or a filesystem root.",
    )


def _date(description: str) -> dict:
    return _prop("string", description, format="date")


def _bool(description: str, default: bool) -> dict:
    return _prop("boolean", description, default=default)


def _int(description: str, default: int, minimum: int, maximum: int) -> dict:
    return _prop("integer", description, default=default, minimum=minimum, maximum=maximum)


def _time_expand() -> dict:
    return _bool(
        "When true, parse dates in the query ('in March', 'before March', 'last week') "
        "into ranking boosts. Off unless set. $OMPA_TIME_EXPAND=1 turns it on for every call.",
        False,
    )


def _reference_date() -> dict:
    return _date(
        "YYYY-MM-DD that relative dates in the query are resolved against. "
        "Omit to use today. Ignored unless time_expand is true."
    )


def _event_anchors() -> dict:
    return _bool(
        "When true together with time_expand, resolve 'before <event>' against the "
        "earliest dated note that matches the event. Off unless set.",
        False,
    )


# What ao_session_start's description says of an empty knowledge graph, and what
# it says instead when the server is read-only.
_SESSION_START_FILLS = (
    "When the knowledge graph has no facts yet, this call fills it from "
    "the notes; a later call leaves those facts in place. "
)
_SESSION_START_READ_ONLY = (
    "This server is read-only, so a knowledge graph with no facts stays empty. "
)

TOOLS = {
    "ao_session_start": {
        "description": (
            "Load session context (about 2K tokens): file listing, North Star, active work, "
            "palace wings, and knowledge-graph counts. Call it once at the start of a "
            "conversation. For counts only use ao_status; to find notes use ao_search or "
            "ao_retrieve. " + _SESSION_START_FILLS + "Returns success, output, "
            "and tokens."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_classify": {
        "description": (
            "Label one message with a message type, confidence, suggested action, and routing "
            "hints. Use it to see where a message would be filed before saving it. It does not "
            "write a note; to store the message use ao_write, which picks the folder itself "
            "when file_path is omitted. Returns message_type, confidence, action, and "
            "routing_hints."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "message": _prop("string", "The user message to classify. It is not stored."),
                "vault_path": _vault_path(),
            },
            "required": ["message"],
        },
    },
    "ao_search": {
        "description": (
            "Rank vault notes for a query and return each hit's path, excerpt (note body, "
            "without YAML frontmatter), score, 1-based rank, match type, and citation. Each "
            "note appears once. Use it to see what matches. To read note text use "
            "ao_retrieve; for a named entity's stored facts use ao_kg_query. No hits adds hint "
            "(the vault is empty, or nothing matched). Keyword search always runs; semantic "
            "ranking is included when an embedding backend is installed. search says which "
            "ran (hybrid or keyword); when keyword only, search_hint says why."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _prop("string", "Words or phrase to match against vault notes."),
                "vault_path": _vault_path(),
                "limit": _int(
                    "Maximum hits to return. Values above 100 are capped at 100; "
                    "0 returns no hits.",
                    default=5,
                    minimum=0,
                    maximum=100,
                ),
                "time_expand": _time_expand(),
                "reference_date": _reference_date(),
                "event_anchors": _event_anchors(),
            },
            "required": ["query"],
        },
    },
    "ao_retrieve": {
        "description": (
            "Search, then return a slice of each hit's note body with YAML frontmatter "
            "removed (path, score, type, date, text, truncated, citation). Use it when the "
            "reply must quote a note. For a ranked excerpt list use ao_search; for an entity's "
            "facts use ao_kg_query. No hits adds hint. truncated is true when text was cut to "
            "fit the character budget. A limit or character budget outside the bounds below "
            "is capped, and note says so. search says which search ran (hybrid or keyword); "
            "when keyword only, search_hint says why."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _prop("string", "Words or phrase to search for before reading hits."),
                "vault_path": _vault_path(),
                "limit": _int(
                    "How many hits to read. Values above 5 are treated as 5; values below 1 "
                    "are treated as 1.",
                    default=3,
                    minimum=1,
                    maximum=5,
                ),
                "max_chars": _int(
                    "Maximum characters of note body per hit, after frontmatter is removed. "
                    "Values above 4000 are treated as 4000.",
                    default=1500,
                    minimum=1,
                    maximum=4000,
                ),
                "budget_chars": _int(
                    "Maximum characters of note body across all hits in this call. "
                    "Values above 12000 are treated as 12000. Later hits are dropped once "
                    "the budget is spent.",
                    default=4000,
                    minimum=1,
                    maximum=12000,
                ),
                "time_expand": _time_expand(),
                "reference_date": _reference_date(),
                "event_anchors": _event_anchors(),
            },
            "required": ["query"],
        },
    },
    "ao_kg_query": {
        "description": (
            "Return knowledge-graph facts about one entity (subject, predicate, object, "
            "valid_from, valid_to, citation). Use it for a named person, project, or note. "
            "To read the note that stated a fact use ao_retrieve; to replay what the audit "
            "log knew at a past transaction time use ao_as_of (requires --profile full). Names match exactly; when no "
            "fact names the entity, names that differ only in letter case are used "
            "(matched_names), and otherwise facts is [] with up to 5 suggestions: entity "
            "names that contain the query, without their facts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": _prop(
                    "string",
                    "Entity name to look up, matched as stored (for example a person, "
                    "project, or note title); letter case is ignored only when no exact "
                    "name has facts.",
                ),
                "as_of": _date(
                    "YYYY-MM-DD. Return facts valid on this date. Omit for facts valid today. "
                    "Any other form is an error. Ignored when include_superseded is true."
                ),
                "include_superseded": _bool(
                    "When true, return every interval, including closed ones with "
                    "superseded: true, and ignore as_of. When false, closed intervals are "
                    "omitted and the superseded field is absent.",
                    False,
                ),
                "vault_path": _vault_path(),
            },
            "required": ["entity"],
        },
    },
    "ao_kg_add": {
        "description": (
            "Record one subject-predicate-object fact in the knowledge graph. Use it for a "
            "single fact the user just stated. To extract facts from notes already in the "
            "vault use ao_kg_populate (requires --profile full). An overlapping open fact merges; with valid_from "
            "omitted, a later day opens another interval. With supersede true, other "
            "current values of that subject and predicate are "
            "closed (ao_kg_query can still show them); a value that started on the same "
            "day is removed instead, because it was valid on no date. Returns success and "
            "added; when supersede ran, also superseded."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": _prop("string", "Entity the fact is about, for example 'Kai'."),
                "predicate": _prop(
                    "string",
                    "Relationship verb, for example 'works_on' or 'decided'.",
                ),
                "object": _prop("string", "The other entity or value, for example 'Orion'."),
                "valid_from": _date(
                    "First day the fact is valid, as YYYY-MM-DD (any other form is an "
                    "error). Omit to start today. The same subject, predicate, object, and "
                    "open interval merge; a later day opens a new interval."
                ),
                "source": _prop(
                    "string",
                    "Optional note path or drawer the fact came from. Stored on the fact; "
                    "it does not have to exist.",
                ),
                "supersede": _bool(
                    "When true, close this subject's other current values of the same "
                    "predicate (valid_to is the day before valid_from; a value that started "
                    "on valid_from itself is removed). When false, those values stay current "
                    "beside the new one.",
                    False,
                ),
                "vault_path": _vault_path(),
            },
            "required": ["subject", "predicate", "object"],
        },
    },
    "ao_kg_stats": {
        "description": (
            "Return knowledge-graph counts only: entity_count, triple_count, current_facts, "
            "expired_facts, oldest_fact, and newest_fact. Use it to see whether the graph "
            "has data. For vault and palace counts together use ao_status; for the facts "
            "themselves use ao_kg_query."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_palace_wings": {
        "description": (
            "List palace wings (name, type, keywords), the top-level memory categories. "
            "Use it to see which wings exist. For the rooms inside one wing use "
            "ao_palace_rooms. An empty palace returns wings: []."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_palace_rooms": {
        "description": (
            "List room names in one palace wing. Use it after ao_palace_wings, once the "
            "wing name is known. An unknown wing returns rooms: [] and does not create the "
            "wing. To connect two wings use ao_palace_tunnel."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "wing": _prop("string", "Wing name, as returned by ao_palace_wings."),
                "vault_path": _vault_path(),
            },
            "required": ["wing"],
        },
    },
    "ao_palace_tunnel": {
        "description": (
            "Link two palace wings through one shared room name. Use it when two wings are "
            "about the same topic. The same wing_a, wing_b, and room a second time do nothing. It "
            "does not move or rewrite notes; to file a note use ao_write. Returns success "
            "and tunnel."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "wing_a": _prop("string", "Name of the first wing to connect."),
                "wing_b": _prop("string", "Name of the second wing to connect."),
                "room": _prop(
                    "string",
                    "Room name the tunnel passes through. Omit to use 'shared'.",
                    default="shared",
                ),
                "vault_path": _vault_path(),
            },
            "required": ["wing_a", "wing_b"],
        },
    },
    "ao_validate": {
        "description": (
            "Check one markdown note for YAML frontmatter (date, description, tags) and, "
            "on notes longer than 300 characters, at least one wikilink. Returns valid and "
            "warnings. Use it before trusting a note's metadata. It does not edit the note. "
            "For vault-wide counts use ao_status; for notes nothing links to use ao_orphans. "
            "A missing file or a path outside the vault returns valid: false."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": _prop(
                    "string",
                    "Note path relative to the vault, or an absolute path inside the vault.",
                ),
                "vault_path": _vault_path(),
            },
            "required": ["file_path"],
        },
    },
    "ao_wrap_up": {
        "description": (
            "Return the end-of-session checklist: orphan count, whether North Star exists, "
            "and knowledge-graph counts. Call it when the conversation is finished. The "
            "opening context is ao_session_start. This call does not file a summary note. "
            "Returns success and output."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_status": {
        "description": (
            "Return three count blocks: vault (notes, orphans, folders, brain notes), palace "
            "(wings, rooms, drawers, tunnels), and kg (the fields of ao_kg_stats, which "
            "requires --profile full). Use it for a "
            "health check. For the session narrative use ao_session_start; for one entity's "
            "facts use ao_kg_query."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_orphans": {
        "description": (
            "Find notes that no other note links to with a wikilink. Returns orphan_count "
            "for every orphan and orphans with at most 20 paths. Use it to find notes that "
            "following links will not reach. To check one note's frontmatter use ao_validate. "
            "The list is truncated; the count is not."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_kg_populate": {
        "description": (
            "Scan vault notes and record wikilinks, tags, folders, and dates as "
            "knowledge-graph facts, closing facts a note no longer states. Use it after "
            "notes changed and the graph should catch up. For one hand-entered fact use "
            "ao_kg_add; to rebuild the palace and the search index as well use ao_sync. "
            "Returns triples_added, total_entities, and total_facts. Running it again on "
            "unchanged notes leaves current facts as they are."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_sync": {
        "description": (
            "Rebuild the knowledge graph, the palace, and the search index from the notes "
            "already in the vault. Use it when those indexes are stale. For facts only, use "
            "ao_kg_populate. It does not copy notes to git, rsync, or S3; that is the ompa "
            "sync command. Rebuilding a wing replaces that wing's rooms, then links the "
            "notes that are there now, so a "
            "second call on the same notes ends in the same palace. Returns kg_triples, "
            "palace_wings, and indexed_files."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_write": {
        "description": (
            "Save a markdown note into the vault and index it. Use it when the user asks "
            "to remember something. To copy a note between a personal vault and a shared "
            "vault use ao_export or ao_import (both require --profile full). Omit file_path to let the classifier pick "
            "the folder (text it cannot place goes to brain/, never thinking/). An existing "
            "file_path is replaced, and frontmatter fields this call does not set are kept. "
            "Content may start with its own YAML frontmatter block (--- ... ---): its fields "
            "are merged into the note's frontmatter, not stored as text; date and valid_from "
            "arguments win over the block, and its tags are combined with tags. "
            "A path that is not a .md file outside hidden folders returns an error and "
            "writes nothing. Returns vault, path, and classified_as."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "content": _prop(
                    "string",
                    "Markdown body to store. The classifier reads it when file_path or "
                    "vault is omitted.",
                ),
                "vault": _prop(
                    "string",
                    "Which vault to write in a dual-vault setup: 'shared' or 'personal'. "
                    "Omit to let the content classifier choose. Ignored when only one vault "
                    "is configured.",
                    enum=["shared", "personal"],
                ),
                "tags": _prop(
                    "string",
                    "Comma-separated tags stored in frontmatter. Omit to keep an existing "
                    "note's tags; pass an empty string to clear them. Tags in a frontmatter "
                    "block at the start of content are added to these.",
                ),
                "date": _date(
                    "Frontmatter date, YYYY-MM-DD: when the recorded event happened. Omit "
                    "for today (or the date in content's frontmatter block, or the date an "
                    "existing note has). Date-aware search uses it."
                ),
                "valid_from": _date(
                    "Optional frontmatter valid_from, YYYY-MM-DD: when the note's content "
                    "became true, if that differs from date. Citations report it."
                ),
                "file_path": _prop(
                    "string",
                    "Vault-relative note path to create or replace. Must end in .md and must "
                    "not enter a hidden folder (a name starting with '.'). Omit to choose a "
                    "new path from the text.",
                ),
                "vault_path": _vault_path(),
                "shared_vault_path": _prop(
                    "string",
                    "Shared vault directory for a dual-vault write. Must be the server's "
                    "default vault or a directory under $OMPA_VAULT_ROOTS. '~' is expanded.",
                ),
                "personal_vault_path": _prop(
                    "string",
                    "Personal vault directory for a dual-vault write. Same path rules as "
                    "shared_vault_path. '~' is expanded.",
                ),
            },
            "required": ["content"],
        },
    },
    "ao_export": {
        "description": (
            "Copy one note from the personal vault to the same relative path in the shared "
            "vault. Use it to publish a personal note to the team vault. The reverse copy "
            "is ao_import. In strict isolation, confirm true (the default) returns a preview "
            "and does not write; call again with confirm false to write. sanitize true "
            "redacts credentials. A setup that is not dual-vault returns success: false. "
            "A note of the same name in the shared vault is replaced."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "note_path": _prop(
                    "string",
                    "Path of the note relative to the personal vault root. The same relative "
                    "path is used in the shared vault.",
                ),
                "confirm": _bool(
                    "In strict isolation, true returns a preview and does not write; false "
                    "writes the note. Outside strict isolation the note is written either way.",
                    True,
                ),
                "sanitize": _bool(
                    "When true, redact credential-shaped text and private markers before the "
                    "note is written to the shared vault.",
                    True,
                ),
                "shared_vault_path": _prop(
                    "string",
                    "Shared (team) vault directory. Must be the server's default vault or a "
                    "directory under $OMPA_VAULT_ROOTS. '~' is expanded.",
                ),
                "personal_vault_path": _prop(
                    "string",
                    "Personal vault directory the note is read from. Same path rules as "
                    "shared_vault_path. '~' is expanded.",
                ),
            },
            "required": ["note_path", "shared_vault_path", "personal_vault_path"],
        },
    },
    "ao_import": {
        "description": (
            "Copy one note from the shared vault into the personal vault at the same "
            "relative path. Use it to pull a team note into the private vault. The reverse "
            "copy is ao_export. link_back true appends a wikilink to the shared original. "
            "An existing personal note at that path is replaced. A setup that is not "
            "dual-vault returns success: false. Returns success, source, and target."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "note_path": _prop(
                    "string",
                    "Path of the note relative to the shared vault root. The same relative "
                    "path is written in the personal vault.",
                ),
                "link_back": _bool(
                    "When true, append a wikilink pointing at the shared original onto the "
                    "imported note.",
                    True,
                ),
                "shared_vault_path": _prop(
                    "string",
                    "Shared vault directory the note is read from. Must be the server's "
                    "default vault or a directory under $OMPA_VAULT_ROOTS. '~' is expanded.",
                ),
                "personal_vault_path": _prop(
                    "string",
                    "Personal vault directory the note is written to. Same path rules as "
                    "shared_vault_path. '~' is expanded.",
                ),
            },
            "required": ["note_path", "shared_vault_path", "personal_vault_path"],
        },
    },
    "ao_audit_verify": {
        "description": (
            "Check the audit hash chain and whether note files still match what was logged. "
            "Use it after a suspected edit, deletion, reorder, or truncation, and before "
            "trusting ao_as_of. To read the entries use ao_audit_export; to copy the latest "
            "hash out of the vault use ao_audit_head. Returns ok plus a per-vault report. "
            "A vault with no audit log reports enabled: false and does not fail ok by itself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _vault_path(),
                "key_path": _prop(
                    "string",
                    "Optional PEM public key or HMAC key file. When set, signatures on the "
                    "chain are checked. Omit to verify hashes and note drift only.",
                ),
            },
        },
    },
    "ao_audit_head": {
        "description": (
            "Return the current audit-chain head as seq, hash, and ts, or {} when the vault "
            "has no audit log. Use it to store an anchor outside the vault. To test that "
            "the chain still matches later history use ao_audit_verify. It does not return "
            "the entries; that is ao_audit_export."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _vault_path()},
        },
    },
    "ao_audit_export": {
        "description": (
            "Return a JSON evidence bundle of audit entries from start through end. Use it "
            "to hand a reviewer a slice of the log. To check integrity use ao_audit_verify; "
            "for only the latest hash use ao_audit_head. A missing end is capped at 10000 "
            "entries from start. Does not modify notes or facts. A vault with audit off "
            "returns an error."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _vault_path(),
                "start": _prop(
                    "integer",
                    "First audit sequence number to include. 1 is the oldest entry.",
                    default=1,
                    minimum=1,
                ),
                "end": _prop(
                    "integer",
                    "Last sequence number to include. Omit to take at most 10000 entries "
                    "starting at start. A span longer than 10000 entries is truncated.",
                    minimum=1,
                ),
            },
        },
    },
    "ao_forget": {
        "description": (
            "Erase one subject from notes, facts, indexes, and audit bodies, leaving a "
            "tombstone receipt. Use it only for a right-to-erasure request, not to edit a "
            "note (that is ao_write) or to remove a note (that is ao_delete, which moves "
            "it to a restorable trash). dry_run true, the default, reports what would change "
            "and writes nothing; pass false to erase. Erasure needs admin permission and "
            "is blocked by a legal hold. Returns receipts, one per vault, with the same "
            "counts for a dry run and a real one: delete (notes named after the subject), "
            "redact (notes edited in place), rename (notes moved to a redacted path, text "
            "redacted too), text_redacted (every note whose text is redacted: redact plus "
            "those renamed), scrub (other files such as palace.json), facts_deleted, "
            "entities_deleted, redacted_entries (audit entries, when the audit log is on) "
            "and protected_matches. A real run adds the tombstone and a nonce to keep."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": _prop(
                    "string",
                    "Name to erase. Matched whole-word and case-insensitive, including note "
                    "titles and fact subjects. It must contain a letter or a digit and at "
                    "least 2 characters, not counting spaces, '-' and '_'. A subject that "
                    "does not is refused and nothing is changed.",
                ),
                "aliases": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Extra names erased in the same call, each under the same rules as "
                        "subject. Omit to erase subject only. A value that is not text is refused."
                    ),
                },
                "dry_run": _bool(
                    "When true, return the deletion plan and change nothing. When false, "
                    "perform the erasure and append a tombstone.",
                    True,
                ),
                "vault_path": _vault_path(),
            },
            "required": ["subject"],
        },
    },
    "ao_as_of": {
        "description": (
            "Replay the audit log and return what was known about an entity at transaction "
            "time when: stats for the graph at that time, and facts with subject, predicate, "
            "object, and citation. Use it for a point-in-time question that must follow the "
            "log. For the knowledge graph's own validity windows use ao_kg_query with as_of. "
            "The vault needs an audit log; without one the call returns an error."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "when": _prop(
                    "string",
                    "Transaction time to replay up to, ISO 8601. A value with no timezone "
                    "offset is treated as UTC.",
                ),
                "entity": _prop(
                    "string",
                    "Entity whose facts are returned from the replayed graph.",
                ),
                "valid_at": _date(
                    "Optional valid-time date (YYYY-MM-DD). When set, only facts valid on "
                    "this date are returned from the replay. Omit for every fact known at when."
                ),
                "vault_path": _vault_path(),
            },
            "required": ["when", "entity"],
        },
    },
    "ao_delete": {
        "description": (
            "Move notes to the vault's trash, so search, ao_retrieve and the palace no "
            "longer return them and the facts derived from their links, tags, folder and "
            "date are closed. Facts recorded with ao_kg_add stay. Use it when the user "
            "asks to delete a note (file_path) or every note with a tag (tag). By tag, "
            "dry_run defaults to true: the first call only lists the matches; call again "
            "with dry_run false to delete them. Deleting is reversible: ao_restore (requires "
            "--profile full) with a returned trash_id puts a note back unchanged, and "
            "ao_trash (requires --profile full) lists what can be restored. To remove a "
            "person or subject from every note's text use ao_forget instead; to change a "
            "note use ao_write. A path must be one existing .md note outside hidden "
            "folders, without '..': a folder, a pattern such as *.md, another file type or "
            "a missing note returns success: false and changes nothing. A legal hold or no "
            "write permission returns an error. By path returns success, vault, path, "
            "trash_id, and facts_retracted; by tag returns matched and would_delete, or "
            "deleted (each with trash_id) and failed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": _prop(
                    "string",
                    "Path of the one note to delete, relative to the vault (for example "
                    "'work/old-plan.md'), as ao_search or ao_write returned it. An absolute "
                    "path inside the vault is also accepted. Give this or tag, not both.",
                ),
                "tag": _prop(
                    "string",
                    "Delete every note whose frontmatter tags include this tag (case does "
                    "not matter; a leading '#' is ignored). Give this or file_path, not both. "
                    f"At most {_Ompa.DELETE_BY_TAG_MAX} notes per call.",
                ),
                "dry_run": _prop(
                    "boolean",
                    "When true, list what would be deleted and change nothing. Defaults to "
                    "true with tag and false with file_path.",
                ),
                "vault": _prop(
                    "string",
                    "Dual-vault setup only: 'shared' or 'personal'. Omit to use the vault "
                    "that holds the note (by tag: both vaults); a note in both vaults is "
                    "refused until you pick one. Each vault keeps its own trash.",
                    enum=["shared", "personal"],
                ),
                "vault_path": _vault_path(),
                "shared_vault_path": _prop(
                    "string",
                    "Shared vault directory for a dual-vault call. Must be the server's "
                    "default vault or a directory under $OMPA_VAULT_ROOTS. '~' is expanded.",
                ),
                "personal_vault_path": _prop(
                    "string",
                    "Personal vault directory for a dual-vault call. Same path rules as "
                    "shared_vault_path. '~' is expanded.",
                ),
            },
        },
    },
    "ao_restore": {
        "description": (
            "Put a note deleted with ao_delete back at its old path, byte for byte, and "
            "index it again, derive its facts again and link it into its palace rooms. "
            "Use it when the user wants a deleted note back. Find the trash_id in the "
            "ao_delete result or with ao_trash. When a note or folder now exists at that "
            "path, it returns success: false and changes nothing (move or delete that "
            "note first). Returns success, vault, trash_id, path, and facts_derived."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "trash_id": _prop(
                    "string",
                    "Id of the trash entry, 't-' and 8 hex digits, as ao_delete or ao_trash "
                    "returned it.",
                ),
                "vault": _prop(
                    "string",
                    "Dual-vault setup only: 'shared' or 'personal'. Omit to look in both "
                    "vaults' trash.",
                    enum=["shared", "personal"],
                ),
                "vault_path": _vault_path(),
                "shared_vault_path": _prop(
                    "string",
                    "Shared vault directory for a dual-vault call. Same rules as in ao_delete.",
                ),
                "personal_vault_path": _prop(
                    "string",
                    "Personal vault directory for a dual-vault call. Same rules as in ao_delete.",
                ),
            },
            "required": ["trash_id"],
        },
    },
    "ao_trash": {
        "description": (
            "List notes deleted with ao_delete that ao_restore can bring back, newest "
            "first: trash_id, vault, path (where it would be restored), deleted_at, "
            "deleted_by, and bytes. It does not return note text and changes nothing. "
            "Use it to find a trash_id. The trash is never emptied by itself; emptying it "
            "is an admin command (ompa trash empty), not a tool. Returns count (every "
            "matching entry) and entries (at most limit, after skipping offset). To page "
            "through more than limit entries, call again with offset increased by limit."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": _int(
                    f"Maximum entries to return, newest first. Values above "
                    f"{TRASH_LIST_MAX} are treated as {TRASH_LIST_MAX}.",
                    default=20,
                    minimum=0,
                    maximum=TRASH_LIST_MAX,
                ),
                "offset": _prop(
                    "integer",
                    "Number of entries, newest first, to skip before the ones returned. "
                    "0 starts at the newest.",
                    default=0,
                    minimum=0,
                ),
                "path": _prop(
                    "string",
                    "Only entries that would be restored to this vault-relative note path, "
                    "for example 'work/plan.md'. Omit to list every entry.",
                ),
                "vault": _prop(
                    "string",
                    "Dual-vault setup only: 'shared' or 'personal'. Omit to list both.",
                    enum=["shared", "personal"],
                ),
                "vault_path": _vault_path(),
                "shared_vault_path": _prop(
                    "string",
                    "Shared vault directory for a dual-vault call. Same rules as in ao_delete.",
                ),
                "personal_vault_path": _prop(
                    "string",
                    "Personal vault directory for a dual-vault call. Same rules as in ao_delete.",
                ),
            },
        },
    },
    "ao_init": {
        "description": (
            "Create the vault folder tree (brain, work, org, perf, and the standard "
            "subfolders) when those folders are missing. Use it on a new directory before "
            "the first ao_write. Existing notes are left in place, and calling it again "
            "does not remove them. To rebuild indexes from notes already there use ao_sync. "
            "Returns success, the absolute path initialized, notes, and brain_notes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _prop(
                    "string",
                    "Folder to initialize as a vault. Omit to use the server's vault. "
                    "A path outside that vault and $OMPA_VAULT_ROOTS is rejected.",
                ),
            },
        },
    },
}

# ---------------------------------------------------------------------------
# Tool profiles
# ---------------------------------------------------------------------------

# "Memory your agent writes and cites": start a session, find and read notes,
# write a note, record and look up facts, check the vault, and erase on request.
# A profile only hides tools from tools/list.  It is not a permission check:
# acl.json and the audit chain decide what a principal may do, as before.
CORE_TOOLS = (
    "ao_session_start",
    "ao_search",
    "ao_retrieve",
    "ao_write",
    "ao_kg_query",
    "ao_kg_add",
    "ao_status",
    "ao_forget",
    "ao_delete",
)

PROFILES = {
    "core": CORE_TOOLS,
    "full": tuple(TOOLS),
}

# The server starts with this profile unless --profile or $OMPA_MCP_PROFILE
# names another.  Use --profile full (or OMPA_MCP_PROFILE=full) for every tool.
DEFAULT_PROFILE = "core"
PROFILE_ENV = "OMPA_MCP_PROFILE"

# --read-only, or this variable set to 1, serves only the tools that change
# nothing, in whichever profile is active.
READ_ONLY_ENV = "OMPA_MCP_READ_ONLY"

# Write tools that can replace or remove what is already there: ao_write
# rewrites a note when file_path names an existing one, ao_export and
# ao_import replace a note of the same name in the other vault, ao_kg_add
# with supersede=true closes the subject's other current values, ao_sync
# rebuilds the palace (which resets the rooms of each wing it finds), and
# ao_forget erases, and ao_delete takes a note out of the vault (into the
# trash).  The other write tools add facts, tunnels or folders, run the wrap-up
# hook, or (ao_restore) put back a deleted note only where nothing is in its
# way, and leave existing data as it is.
DESTRUCTIVE_TOOLS = frozenset(
    {"ao_write", "ao_export", "ao_import", "ao_kg_add", "ao_sync", "ao_forget", "ao_delete"}
)

# Tools that need only read permission but can still change stored data, so
# they are not marked read-only: ao_session_start fills an empty knowledge
# graph from the vault's notes, and those facts are then returned by
# ao_kg_query and ao_as_of.
NOT_READ_ONLY = frozenset({"ao_session_start"})

# Tools that reach beyond the local vault.  None do: ao_sync rebuilds local
# indexes and does not push anywhere.
OPEN_WORLD_TOOLS: frozenset = frozenset()

# Same arguments are not safe to retry as a no-op: ao_write replaces a note,
# ao_export and ao_import replace the copy in the other vault, ao_kg_add can
# open a new interval when valid_from is omitted (it defaults to today), and
# ao_forget erases.  Every other tool converges: a second call leaves notes
# and current facts as the first call left them (a second ao_delete or
# ao_restore of the same note or trash id finds nothing and changes nothing).  ao_audit_export appends an
# audit row but does not change notes or facts, same as its readOnlyHint.
NOT_IDEMPOTENT = frozenset({"ao_write", "ao_export", "ao_import", "ao_kg_add", "ao_forget"})

_TITLES = {
    "ao_session_start": "Start a memory session",
    "ao_classify": "Classify a user message",
    "ao_search": "Search the vault",
    "ao_retrieve": "Search and read notes",
    "ao_kg_query": "Query the knowledge graph",
    "ao_kg_add": "Add a knowledge-graph fact",
    "ao_kg_stats": "Knowledge graph statistics",
    "ao_kg_populate": "Populate the knowledge graph",
    "ao_palace_wings": "List all palace wings",
    "ao_palace_rooms": "List rooms in a palace wing",
    "ao_palace_tunnel": "Create a palace tunnel",
    "ao_validate": "Validate a vault note",
    "ao_wrap_up": "Wrap up the session",
    "ao_status": "Vault health status",
    "ao_orphans": "Find orphan notes",
    "ao_sync": "Rebuild vault indexes",
    "ao_write": "Write a vault note",
    "ao_export": "Export a note to the shared vault",
    "ao_import": "Import a note to the personal vault",
    "ao_init": "Initialize a vault",
    "ao_audit_verify": "Verify the audit chain",
    "ao_audit_head": "Read the audit chain head",
    "ao_audit_export": "Export audit evidence",
    "ao_forget": "Forget a subject",
    "ao_as_of": "Facts known at a time",
    "ao_delete": "Delete a note (to the trash)",
    "ao_restore": "Restore a deleted note",
    "ao_trash": "List deleted notes",
}


def read_only_tool(name: str) -> bool:
    """True if a read-only server serves ``name``: the tool needs only ``read`` permission.

    That includes ao_session_start, which leaves the knowledge graph as it is
    when the server is read-only.
    """
    return TOOL_PERMS[name] == "read"


def resolve_read_only(flag: bool = False, env: Mapping[str, str] | None = None) -> bool:
    """True if ``--read-only`` was given or $OMPA_MCP_READ_ONLY says so.

    Either one turns it on and neither turns the other off, so a client that
    adds arguments cannot loosen what the environment fixed.  Raises
    ``ValueError`` for a value that is not a yes or a no: a typo must not
    start a server that can write.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    raw = (environ.get(READ_ONLY_ENV) or "").strip().lower()
    if raw not in {"", "0", "false", "no", "off", "1", "true", "yes", "on"}:
        raise ValueError(f"unknown {READ_ONLY_ENV} value {raw!r}; use 1 or 0")
    return bool(flag) or raw in {"1", "true", "yes", "on"}


def tool_annotations(name: str, read_only: bool = False) -> dict:
    """MCP tool annotations for ``name``, derived from :data:`TOOL_PERMS`.

    ``read`` tools are read-only, except those in :data:`NOT_READ_ONLY`.  A
    read-only tool may build or refresh the search index, and ao_audit_export
    records the export in the audit chain, but none changes a note or a fact.
    ``idempotentHint`` is false only for :data:`NOT_IDEMPOTENT`.

    ``read_only`` describes the tool on a read-only server, where
    ao_session_start is read-only as well.
    """
    read_only = read_only_tool(name) and (read_only or name not in NOT_READ_ONLY)
    return {
        "title": _TITLES[name],
        "readOnlyHint": read_only,
        "destructiveHint": (not read_only) and name in DESTRUCTIVE_TOOLS,
        "idempotentHint": name not in NOT_IDEMPOTENT,
        "openWorldHint": name in OPEN_WORLD_TOOLS,
    }


class ProfileError(ValueError):
    """A profile name that is not ``core`` or ``full``."""


def resolve_profile(
    flag: str | None = None, env: Mapping[str, str] | None = None
) -> tuple[str, bool]:
    """``(profile, chosen)``: the ``--profile`` flag, else $OMPA_MCP_PROFILE, else core.

    ``chosen`` is False when neither named a profile.  Raises
    :class:`ProfileError` for a name that is not a profile.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    if flag is not None:
        source, raw = "--profile", flag
    elif (environ.get(PROFILE_ENV) or "").strip():
        source, raw = PROFILE_ENV, environ[PROFILE_ENV]
    else:
        return DEFAULT_PROFILE, False
    name = raw.strip().lower()
    if name not in PROFILES:
        choices = ", ".join(PROFILES)
        raise ProfileError(f"{source}: unknown profile {raw!r}. Choose one of: {choices}.")
    return name, True


def _check_profile(profile: str | None) -> None:
    if profile is not None and profile not in PROFILES:
        choices = ", ".join(PROFILES)
        raise ProfileError(f"unknown profile {profile!r}. Choose one of: {choices}.")


def handle_list_tools(profile: str | None = None, read_only: bool = False):
    """Handle tool list request.

    ``profile`` limits the list to that profile's tools.  ``None`` lists every
    tool (what the Python API has always returned); the server passes the
    profile it was started with.  ``read_only`` leaves out every tool that can
    change something.
    """
    _check_profile(profile)
    names = PROFILES[profile] if profile is not None else tuple(TOOLS)
    tools = []
    for name in names:
        if read_only and not read_only_tool(name):
            continue
        spec = TOOLS[name]
        description = str(spec["description"])
        if read_only:
            description = description.replace(_SESSION_START_FILLS, _SESSION_START_READ_ONLY)
        schema = json.loads(json.dumps(spec["input_schema"]))
        if profile == "core":
            # The core profile serves the configured vault.  Listing the
            # per-call override invited small models to fill it in (usually
            # with "."), which the server then refuses.  Still accepted.
            schema.get("properties", {}).pop("vault_path", None)
        schema.setdefault("properties", {})["principal"] = {
            "type": "string",
            "description": "User or agent id for the ACL check and the audit actor. "
            "When $OMPA_PRINCIPAL is set, this value must match it or be omitted; "
            "a different id is rejected.",
        }
        tools.append(
            {
                "name": name,
                "description": description,
                "inputSchema": schema,
                "annotations": tool_annotations(name, read_only),
            }
        )
    return {"tools": tools}


def _hidden_tool_error(name: str, profile: str) -> dict:
    return {
        "error": "Tool not in this profile",
        "detail": f"{name} is not in the {profile} profile this server was started with. "
        f"Restart the server with --profile full (or set {PROFILE_ENV}=full) to use it.",
    }


def _read_only_error(name: str) -> dict:
    # Same shape as Locus's --read-only, so one client check covers both servers.
    return {
        "error": f"{name} is not available: this OMPA MCP server is read-only. "
        f"To allow changes, restart it without --read-only and without {READ_ONLY_ENV}.",
        "tool": name,
        "read_only": True,
    }


def _log_refusal(name: str, arguments: dict) -> None:
    """Record a call refused by read-only mode, where the vault keeps an audit log.

    The call is refused whether or not it can be recorded.
    """
    mode = _READ_ONLY.set(True)
    try:
        arguments = {"vault_path": default_vault_path(), **arguments}
        for key in ("vault_path", "shared_vault_path", "personal_vault_path"):
            raw = arguments.get(key)
            if raw is not None and _vault_path_error(str(raw), expand_user=key != "vault_path"):
                return
        _PRINCIPAL.set(_resolve_principal(arguments))
        _make_ompa(arguments).gov.require(TOOL_PERMS[name], "mcp:" + name)
    except Exception as e:
        # ReadOnlyError is the expected way out: require() logs, then raises it.
        if not isinstance(e, ReadOnlyError):
            sys.stderr.write(f"ompa-mcp: refused {name}, not recorded: {type(e).__name__}\n")
    finally:
        _READ_ONLY.reset(mode)


def default_vault_path() -> str:
    """Vault used when a tool call omits vault_path: $OMPA_VAULT_PATH, else ".".

    MCP clients launch the server from an arbitrary working directory, so a
    registry install needs a way to point the server at a vault.
    """
    return os.environ.get("OMPA_VAULT_PATH") or "."


def vault_roots() -> list[Path]:
    """Directories under which a client may name vaults: ``$OMPA_VAULT_ROOTS``.

    A list separated by ``os.pathsep`` (``:`` on POSIX, ``;`` on Windows).
    Empty by default, which limits the server to its one default vault.
    """
    roots = []
    for item in os.environ.get("OMPA_VAULT_ROOTS", "").split(os.pathsep):
        if item.strip():
            roots.append(Path(item.strip()).expanduser().resolve())
    return roots


def _vault_path_error(raw: str, expand_user: bool = False) -> dict | None:
    """An error result if the server may not use ``raw`` as a vault, else None.

    Tool arguments are chosen by the model, and a memory server replays stored
    text into the model's context, so a prompt injection in any note could ask
    for a vault somewhere else on disk.  Opening a vault creates folders and
    SQLite files there, ``ao_write`` then writes any file name inside it and
    ``ao_search`` returns the text of every markdown file under it.  So the
    server only opens directories its operator named: the default vault
    (``$OMPA_VAULT_PATH``, else the working directory) and anything under
    ``$OMPA_VAULT_ROOTS``.  The path is compared after resolving symlinks.
    """
    if ".." in raw:
        return {"error": "Invalid vault_path"}
    path = Path(raw).expanduser() if expand_user else Path(raw)
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return {"error": "Invalid vault_path"}
    if resolved.parent == resolved:  # a filesystem root is never a vault
        return {"error": "Invalid vault_path"}
    if resolved == Path(default_vault_path()).resolve():
        return None
    if any(resolved == root or root in resolved.parents for root in vault_roots()):
        return None
    return {
        "error": "Invalid vault_path",
        "detail": "This directory is not a vault the server was configured to use. "
        "Set OMPA_VAULT_PATH to the vault, or list allowed parent directories "
        "in OMPA_VAULT_ROOTS.",
    }


def handle_call_tool(
    name: str, arguments: dict, profile: str | None = None, read_only: bool = False
) -> dict:
    """Handle tool call request.

    With ``profile`` set, a tool outside that profile is refused before it
    runs.  ``None`` allows every tool, as the Python API always has.

    With ``read_only``, a tool that can change something is refused before it
    runs, and every vault the call names is opened read-only.
    """
    _check_profile(profile)
    if name not in TOOLS:
        return {"error": f"Unknown tool: {name}"}
    if read_only and not read_only_tool(name):
        # Before the profile check: "start with --profile full" would not help.
        _log_refusal(name, arguments)
        return _read_only_error(name)
    if profile is not None and name not in PROFILES[profile]:
        return _hidden_tool_error(name, profile)

    mode = _READ_ONLY.set(bool(read_only))
    try:
        # Extract and validate vault_path ($OMPA_VAULT_PATH when omitted)
        if "vault_path" not in arguments:
            arguments = {**arguments, "vault_path": default_vault_path()}
        if not isinstance(arguments["vault_path"], str | os.PathLike) or not str(
            arguments["vault_path"]
        ):
            # An explicit null skipped the check below and was then opened as
            # the working directory (ao_write) or as a folder named "None".
            return {"error": "Invalid vault_path", "detail": "vault_path must be a path string."}
        vault_path = str(arguments["vault_path"])
        for key in ("vault_path", "shared_vault_path", "personal_vault_path"):
            if arguments.get(key) is None:
                continue
            # Ompa expands "~" for the dual-vault paths only; check what it will open.
            error = _vault_path_error(str(arguments[key]), expand_user=key != "vault_path")
            if error is not None:
                return error
        # Cap limit parameters
        if "limit" in arguments:
            arguments = {**arguments, "limit": min(int(arguments["limit"]), 100)}
        _PRINCIPAL.set(_resolve_principal(arguments))
        if not (name in OMPA_CHECKS_DUAL_VAULT and _is_dual_vault_call(arguments)):
            _enforce_acl(name, vault_path)

        if name == "ao_session_start":
            result = ao_session_start(vault_path)
        elif name == "ao_classify":
            result = ao_classify(
                message=arguments["message"],
                vault_path=vault_path,
            )
        elif name == "ao_search":
            result = ao_search(
                query=arguments["query"],
                vault_path=vault_path,
                limit=arguments.get("limit", 5),
                time_expand=arguments.get("time_expand"),
                reference_date=arguments.get("reference_date"),
                event_anchors=bool(arguments.get("event_anchors", False)),
            )
        elif name == "ao_retrieve":
            result = ao_retrieve(
                query=arguments["query"],
                vault_path=vault_path,
                limit=arguments.get("limit", 3),
                max_chars=arguments.get("max_chars", 1500),
                budget_chars=arguments.get("budget_chars", 4000),
                time_expand=arguments.get("time_expand"),
                reference_date=arguments.get("reference_date"),
                event_anchors=bool(arguments.get("event_anchors", False)),
            )
        elif name == "ao_kg_query":
            result = ao_kg_query(
                entity=arguments["entity"],
                vault_path=vault_path,
                as_of=arguments.get("as_of"),
                include_superseded=bool(arguments.get("include_superseded", False)),
            )
        elif name == "ao_kg_add":
            result = ao_kg_add(
                subject=arguments["subject"],
                predicate=arguments["predicate"],
                object_=arguments["object"],
                valid_from=arguments.get("valid_from"),
                source=arguments.get("source"),
                vault_path=vault_path,
                supersede=bool(arguments.get("supersede", False)),
            )
        elif name == "ao_kg_stats":
            result = ao_kg_stats(vault_path)
        elif name == "ao_palace_wings":
            result = ao_palace_wings(vault_path)
        elif name == "ao_palace_rooms":
            result = ao_palace_rooms(
                wing=arguments["wing"],
                vault_path=vault_path,
            )
        elif name == "ao_palace_tunnel":
            result = ao_palace_tunnel(
                wing_a=arguments["wing_a"],
                wing_b=arguments["wing_b"],
                room=arguments.get("room", "shared"),
                vault_path=vault_path,
            )
        elif name == "ao_validate":
            result = ao_validate(
                file_path=arguments["file_path"],
                vault_path=vault_path,
            )
        elif name == "ao_wrap_up":
            result = ao_wrap_up(vault_path)
        elif name == "ao_status":
            result = ao_status(vault_path)
        elif name == "ao_orphans":
            result = ao_orphans(vault_path)
        elif name == "ao_kg_populate":
            result = ao_kg_populate(vault_path)
        elif name == "ao_sync":
            result = ao_sync(vault_path)
        elif name == "ao_write":
            result = ao_write(arguments)
        elif name == "ao_export":
            result = ao_export(arguments)
        elif name == "ao_import":
            result = ao_import(arguments)
        elif name == "ao_init":
            result = ao_init(vault_path)
        elif name == "ao_audit_verify":
            result = ao_audit_verify(vault_path, arguments.get("key_path"))
        elif name == "ao_audit_head":
            result = ao_audit_head(vault_path)
        elif name == "ao_audit_export":
            result = ao_audit_export(
                vault_path, int(arguments.get("start", 1)), arguments.get("end")
            )
        elif name == "ao_forget":
            result = ao_forget(
                arguments["subject"],
                vault_path,
                arguments.get("aliases"),
                bool(arguments.get("dry_run", True)),
            )
        elif name == "ao_delete":
            result = ao_delete(arguments)
        elif name == "ao_restore":
            result = ao_restore(arguments)
        elif name == "ao_trash":
            result = ao_trash(arguments)
        elif name == "ao_as_of":
            result = ao_as_of(
                arguments["when"], arguments["entity"], vault_path, arguments.get("valid_at")
            )
        else:
            result = {"error": f"Unhandled tool: {name}"}

        return result
    except (AccessDeniedError, LegalHoldError) as e:
        return {"error": type(e).__name__, "detail": str(e)}
    except KeyError as e:
        return {"error": f"Missing required argument: {e}"}
    except Exception as e:
        # The message lets the model correct its call ("date must be 'YYYY-MM-DD'").
        return {"error": type(e).__name__, "detail": str(e)[:300]}
    finally:
        _READ_ONLY.reset(mode)


# ---------------------------------------------------------------------------
# MCP Protocol — JSON-RPC over stdin/stdout
# ---------------------------------------------------------------------------


def _means_read_only(arg: str) -> bool:
    """True if an argument the server does not know looks meant as ``--read-only``."""
    name = re.sub(r"[^a-z]+", " ", arg.split("=")[0].lower()).split()
    if not re.match(
        r"[-\u2010-\u2015\u2212]", arg
    ):  # no dash of any kind: only the switch itself, not a path or a word that has it in
        return "".join(name) == "readonly"
    if difflib.SequenceMatcher(None, "".join(name), "readonly").ratio() >= 0.75:
        return True
    return any(w.startswith(("read", "writ")) or w in {"ro", "rdonly"} for w in name)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ompa-mcp",
        description="OMPA MCP server (JSON-RPC over stdin/stdout).",
        allow_abbrev=False,
        # No -h/--help: stdout carries JSON-RPC, and a client's stray -h was
        # always ignored.  The flags are documented in docs/guides/mcp.md.
        add_help=False,
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument(
        "--profile",
        metavar="{" + ",".join(PROFILES) + "}",
        help=f"tools to serve: core (the default, {len(CORE_TOOLS)} memory tools) or full "
        f"(all {len(TOOLS)}). Overrides ${PROFILE_ENV}.",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help=f"serve only the tools that change nothing. Same as {READ_ONLY_ENV}=1.",
    )
    # A client may launch the server with arguments of its own.  Those are
    # ignored, as they always were, rather than stopping the server.
    args, unknown = parser.parse_known_args(argv)
    for arg in unknown:
        # "--readonly" ignored like the rest would start a server that can write
        # for someone who asked for one that cannot.
        if _means_read_only(arg):
            parser.error(f"unrecognized argument {arg}; did you mean --read-only?")
    if unknown:
        sys.stderr.write(f"ompa-mcp: ignoring unrecognized arguments: {' '.join(unknown)}\n")
    return args


def _read_stdin_line(stream, limit: int | None = None) -> str | None:
    """One line from *stream*, or None at EOF.

    Raises ValueError when the line is longer than *limit* characters (default
    ``MAX_STDIN_CHARS``). The rest of that line is discarded so the next read
    starts at the next request.
    """
    if limit is None:
        limit = MAX_STDIN_CHARS
    line = stream.readline(limit + 1)
    if not line:
        return None
    if line.endswith(("\n", "\r")):
        if len(line.rstrip("\r\n")) > limit:
            raise ValueError("request line exceeds the maximum length")
        return line
    if len(line) > limit:
        while True:
            extra = stream.readline(65536)
            if not extra or extra.endswith(("\n", "\r")):
                break
        raise ValueError("request line exceeds the maximum length")
    return line


# The JSON-RPC output stream, set by main().  Only _send writes to it.
_RPC_OUT = None


def _send(message: dict) -> None:
    out = _RPC_OUT if _RPC_OUT is not None else sys.stdout
    out.write(json.dumps(message) + "\n")
    out.flush()


def _claim_stdout():
    """Keep stdout for JSON-RPC alone; returns a function that undoes this.

    Anything else that prints (a library's download progress, a warning
    written with print, a native library writing to file descriptor 1) would
    corrupt the protocol stream.  The server writes its replies to a private
    copy of stdout, and stdout itself, both ``sys.stdout`` and descriptor 1,
    is pointed at stderr.  Under a test harness whose stdout is not a real
    file, only ``sys.stdout`` is swapped.
    """
    global _RPC_OUT
    original = sys.stdout
    saved_fd = None
    try:
        fd = original.fileno()
    except (AttributeError, OSError, ValueError):
        fd = None
    if fd == 1:
        original.flush()
        saved_fd = os.dup(1)
        _RPC_OUT = os.fdopen(os.dup(saved_fd), "w", encoding="utf-8", newline="\n")
        os.dup2(sys.stderr.fileno(), 1)
    else:
        _RPC_OUT = original
    sys.stdout = sys.stderr

    def restore() -> None:
        global _RPC_OUT
        sys.stdout = original
        if saved_fd is not None:
            with contextlib.suppress(OSError, AttributeError):
                _RPC_OUT.close()  # type: ignore[union-attr]
            os.dup2(saved_fd, 1)
            os.close(saved_fd)
        _RPC_OUT = None

    return restore


def main(argv: list[str] | None = None):
    """
    MCP server main loop.
    Reads JSON-RPC requests from stdin, writes responses to stdout.
    Installed as ``ompa-mcp`` and ``ao-mcp``. ``--version`` prints the version and exits.
    ``--profile {core,full}`` (or ``$OMPA_MCP_PROFILE``) picks the tools served;
    the default is ``core``.  ``--read-only`` (or ``$OMPA_MCP_READ_ONLY=1``) serves
    only the tools that change nothing.
    """
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.version:
        sys.stdout.write(f"ompa {__version__}\n")
        sys.stdout.flush()
        return
    try:
        profile, chosen = resolve_profile(args.profile)
    except ProfileError as e:
        sys.stderr.write(f"ompa-mcp: {e}\n")
        sys.stderr.flush()
        sys.exit(2)
    try:
        read_only = resolve_read_only(args.read_only)
        if read_only:
            # Now, not on the first call: the vault is there and can be read as it is.
            _Ompa(default_vault_path(), enable_semantic=False, read_only=True)
    except (ValueError, ReadOnlyError) as e:
        sys.stderr.write(f"ompa-mcp: {e}\n")
        sys.stderr.flush()
        sys.exit(2)
    if not chosen and len(PROFILES[profile]) < len(TOOLS):
        # stderr only: stdout carries the JSON-RPC stream.
        sys.stderr.write(
            f"ompa-mcp: serving the {profile} profile ({len(PROFILES[profile])} of "
            f"{len(TOOLS)} tools). Start with --profile full or set {PROFILE_ENV}=full "
            "for all of them.\n"
        )
        sys.stderr.flush()
    if read_only:
        served = sum(read_only_tool(name) for name in PROFILES[profile])
        sys.stderr.write(
            f"ompa-mcp: read-only mode; {served} of the {profile} profile's "
            f"{len(PROFILES[profile])} tools are served.\n"
        )
        sys.stderr.flush()
    restore_stdout = _claim_stdout()
    try:
        # After the stream is claimed, so nothing the model download prints
        # can reach it, and before the first read, so the handshake never
        # waits on it: the warmup runs on a daemon thread.
        start_warmup()
        _serve(profile, read_only)
    finally:
        restore_stdout()


def _serve(profile: str, read_only: bool = False) -> None:
    request = None  # Initialize to prevent NameError on malformed JSON
    while True:
        try:
            line = _read_stdin_line(sys.stdin)
            if not line:
                break

            request = json.loads(line.strip())
            method = request.get("method", "")
            request_id = request.get("id")

            if method == "initialize":
                response = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {
                            "name": "ompa",
                            "version": __version__,
                        },
                    },
                }
                _send(response)

            elif method == "tools/list":
                response = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": handle_list_tools(profile, read_only),
                }
                _send(response)

            elif method == "tools/call":
                name = request["params"]["name"]
                arguments = request["params"].get("arguments", {})
                result = handle_call_tool(name, arguments, profile, read_only)
                payload: dict = {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, indent=2, default=str),
                        }
                    ]
                }
                if isinstance(result, dict) and "error" in result:
                    payload["isError"] = True  # MCP: the call ran and failed
                response = {"jsonrpc": "2.0", "id": request_id, "result": payload}
                _send(response)

            elif method == "ping":
                # Clients ping to check the server is alive; no answer reads as a hang.
                response = {"jsonrpc": "2.0", "id": request_id, "result": {}}
                _send(response)

            elif method in ("shutdown", "exit"):
                break

            elif request_id is not None:
                # A request (it has an id) must get a reply, or the client waits
                # for ever.  Notifications (no id) are ignored, as JSON-RPC requires.
                response = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
                _send(response)

        except Exception as e:
            req_id = None
            if request is not None:
                req_id = request.get("id") if isinstance(request, dict) else None
            error_response = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": type(e).__name__},
            }
            _send(error_response)
            request = None  # Reset for next iteration


if __name__ == "__main__":
    main()

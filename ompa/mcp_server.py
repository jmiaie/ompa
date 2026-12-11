"""
OMPA MCP Server
Provides 15+ tools via the Model Context Protocol.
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
import contextvars
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from ompa import Ompa as _Ompa
from ompa import __version__
from ompa.config import make_ompa
from ompa.governance import AccessDeniedError, AccessPolicy, LegalHoldError

# Principal for the tool call being handled.  If the server operator pins one
# with $OMPA_PRINCIPAL, a client-supplied ``principal`` argument that differs is
# rejected (MCP stdio has no authentication; see docs/AUDIT.md threat model).
_PRINCIPAL: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ompa_principal", default=None
)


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
}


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
    ao = Ompa(vault_path=vault_path, enable_semantic=True)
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
    if not results:
        out["hint"] = _empty_result_hint(ao)
    return out


EMPTY_VAULT_HINT = (
    "No notes in this vault yet. Add one with the ao_write tool, "
    "or save a .md file in the vault folder; the next search picks it up."
)
NO_MATCH_HINT = "No matches. Try fewer or different words."


def _empty_result_hint(ao: _Ompa) -> str:
    """Why a search came back empty: an empty vault, or nothing matched."""
    return NO_MATCH_HINT if ao.has_notes() else EMPTY_VAULT_HINT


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
    as_of: str = None,
    include_superseded: bool = False,
) -> dict:
    """Query the knowledge graph for an entity."""
    ao = Ompa(vault_path=vault_path, enable_semantic=False)
    if include_superseded:
        triples = ao.kg.history(entity)
    else:
        triples = ao.kg.query_entity(entity, as_of=as_of)
    return {
        "entity": entity,
        "facts": [_fact_dict(t, include_superseded) for t in triples],
    }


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
        closed = [
            t.object
            for t in ao.kg.history(subject, predicate)
            if t.superseded and t.object != object_
        ]
        result["superseded"] = closed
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
    ao = Ompa(vault_path=vault_path, enable_semantic=True)
    out = ao.retrieve(
        query,
        limit=limit,
        max_chars=max_chars,
        budget_chars=budget_chars,
        time_expand=time_expand,
        reference_date=reference_date,
        event_anchors=event_anchors,
    )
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
    result = ao.write(
        content,
        file_path=arguments.get("file_path"),
        tags=tags,
        vault=arguments.get("vault"),
    )
    return result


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

# Shared schema for the optional per-call vault override.  It carries no
# ``default``: when the argument is omitted the server uses $OMPA_VAULT_PATH,
# so advertising "." made schema-filling clients and models send the working
# directory, which the server then refuses.
_VAULT_PATH = {
    "type": "string",
    "description": "Another vault to use for this call. Omit to use the server's vault.",
}

TOOLS = {
    "ao_session_start": {
        "description": "Start a session. Loads vault context (~2K tokens): file listing, North Star goals, active work, palace wings, KG stats.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_classify": {
        "description": "Classify a user message into one of 15 types (DECISION, INCIDENT, WIN, etc.) with routing hints.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "The message to classify.",
                },
                "vault_path": _VAULT_PATH,
            },
            "required": ["message"],
        },
    },
    "ao_search": {
        "description": "Search the vault with hybrid semantic + keyword search. Returns scored results with excerpts.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query."},
                "vault_path": _VAULT_PATH,
                "limit": {"type": "integer", "default": 5},
                "time_expand": {
                    "type": "boolean",
                    "default": False,
                    "description": "Parse dates in the query (in March, before March, last week) "
                    "into ranking boosts. Off by default.",
                },
                "reference_date": {
                    "type": "string",
                    "description": "YYYY-MM-DD the query's relative dates are resolved against.",
                },
                "event_anchors": {
                    "type": "boolean",
                    "default": False,
                    "description": "With time_expand, resolve 'before <event>' against dated notes.",
                },
            },
            "required": ["query"],
        },
    },
    "ao_retrieve": {
        "description": "Retrieve then read. Searches the vault and returns a bounded slice of "
        "each hit (default 3 hits, 1500 characters each, 4000 total) so the agent can read "
        "the memory without pulling the whole note. time_expand is off unless set.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query."},
                "vault_path": _VAULT_PATH,
                "limit": {
                    "type": "integer",
                    "default": 3,
                    "description": "Hits to read, at most 5.",
                },
                "max_chars": {
                    "type": "integer",
                    "default": 1500,
                    "description": "Characters of body per hit, at most 4000.",
                },
                "budget_chars": {
                    "type": "integer",
                    "default": 4000,
                    "description": "Characters across all hits, at most 12000.",
                },
                "time_expand": {"type": "boolean", "default": False},
                "reference_date": {"type": "string"},
                "event_anchors": {"type": "boolean", "default": False},
            },
            "required": ["query"],
        },
    },
    "ao_kg_query": {
        "description": "Query the knowledge graph for all facts about an entity. Supports temporal queries with as_of date.",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Entity name to query."},
                "as_of": {
                    "type": "string",
                    "description": "Historical date (YYYY-MM-DD).",
                },
                "include_superseded": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also return closed intervals, each flagged superseded.",
                },
                "vault_path": _VAULT_PATH,
            },
            "required": ["entity"],
        },
    },
    "ao_kg_add": {
        "description": "Add a fact (triple) to the knowledge graph. Subject-predicate-object with optional validity window.",
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "description": "Subject entity."},
                "predicate": {"type": "string", "description": "Relationship verb."},
                "object": {"type": "string", "description": "Object entity."},
                "valid_from": {
                    "type": "string",
                    "description": "Start date (YYYY-MM-DD).",
                },
                "source": {
                    "type": "string",
                    "description": "Source file or drawer reference.",
                },
                "supersede": {
                    "type": "boolean",
                    "default": False,
                    "description": "Close other open values of this subject and predicate.",
                },
                "vault_path": _VAULT_PATH,
            },
            "required": ["subject", "predicate", "object"],
        },
    },
    "ao_kg_stats": {
        "description": "Get knowledge graph statistics.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_palace_wings": {
        "description": "List all palace wings (top-level memory categories).",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_palace_rooms": {
        "description": "List rooms in a palace wing.",
        "input_schema": {
            "type": "object",
            "properties": {
                "wing": {"type": "string", "description": "Wing name."},
                "vault_path": _VAULT_PATH,
            },
            "required": ["wing"],
        },
    },
    "ao_palace_tunnel": {
        "description": "Create a tunnel (cross-wing connection) between two wings via a shared room.",
        "input_schema": {
            "type": "object",
            "properties": {
                "wing_a": {"type": "string"},
                "wing_b": {"type": "string"},
                "room": {"type": "string"},
                "vault_path": _VAULT_PATH,
            },
            "required": ["wing_a", "wing_b"],
        },
    },
    "ao_validate": {
        "description": "Validate a markdown file for frontmatter (date, description, tags) and wikilinks.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Path to the file to validate.",
                },
                "vault_path": _VAULT_PATH,
            },
            "required": ["file_path"],
        },
    },
    "ao_wrap_up": {
        "description": "Run session wrap-up: orphan check, North Star check, KG stats.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_status": {
        "description": "Get full status: vault stats, palace stats, KG stats.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_orphans": {
        "description": "Find orphan notes (notes with no wikilinks pointing to them).",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_kg_populate": {
        "description": "Populate the knowledge graph from all vault notes. Extracts wikilinks, tags, folder structure, and dates into triples.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_sync": {
        "description": "Full sync: rebuild knowledge graph, palace metadata, and search index from vault notes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
            },
        },
    },
    "ao_write": {
        "description": "Write content to the appropriate vault. Auto-classifies in dual-vault mode (shared vs personal).",
        "input_schema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Note content."},
                "vault": {
                    "type": "string",
                    "description": "Target vault: shared or personal.",
                },
                "tags": {
                    "type": "string",
                    "description": "Comma-separated tags.",
                },
                "file_path": {
                    "type": "string",
                    "description": "Target file path.",
                },
                "vault_path": _VAULT_PATH,
                "shared_vault_path": {
                    "type": "string",
                    "description": "Shared vault path (for dual mode).",
                },
                "personal_vault_path": {
                    "type": "string",
                    "description": "Personal vault path (for dual mode).",
                },
            },
            "required": ["content"],
        },
    },
    "ao_export": {
        "description": "Export a note from personal vault to shared vault. Sanitizes credentials by default.",
        "input_schema": {
            "type": "object",
            "properties": {
                "note_path": {
                    "type": "string",
                    "description": "Path relative to personal vault.",
                },
                "confirm": {"type": "boolean", "default": True},
                "sanitize": {"type": "boolean", "default": True},
                "shared_vault_path": {"type": "string"},
                "personal_vault_path": {"type": "string"},
            },
            "required": [
                "note_path",
                "shared_vault_path",
                "personal_vault_path",
            ],
        },
    },
    "ao_import": {
        "description": "Import a note from shared vault to personal vault.",
        "input_schema": {
            "type": "object",
            "properties": {
                "note_path": {
                    "type": "string",
                    "description": "Path relative to shared vault.",
                },
                "link_back": {"type": "boolean", "default": True},
                "shared_vault_path": {"type": "string"},
                "personal_vault_path": {"type": "string"},
            },
            "required": [
                "note_path",
                "shared_vault_path",
                "personal_vault_path",
            ],
        },
    },
    "ao_audit_verify": {
        "description": "Verify the tamper-evident audit log: hash chain, Merkle checkpoints, "
        "head, signatures (with key_path) and note drift. Detects edits, deletions, "
        "reorders, insertions and truncation.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
                "key_path": {"type": "string", "description": "Public/HMAC key file"},
            },
        },
    },
    "ao_audit_head": {
        "description": "Current audit chain head {seq, hash}; store it outside the vault "
        "as an anchor.",
        "input_schema": {
            "type": "object",
            "properties": {"vault_path": _VAULT_PATH},
        },
    },
    "ao_audit_export": {
        "description": "Export an evidence bundle (JSON) of audit entries start..end.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _VAULT_PATH,
                "start": {"type": "integer", "default": 1},
                "end": {"type": "integer"},
            },
        },
    },
    "ao_forget": {
        "description": "Right to erasure (admin): delete/redact a subject from notes, "
        "facts, indexes and audit bodies, keeping a tombstone. dry_run defaults to true.",
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "aliases": {"type": "array", "items": {"type": "string"}},
                "dry_run": {"type": "boolean", "default": True},
                "vault_path": _VAULT_PATH,
            },
            "required": ["subject"],
        },
    },
    "ao_as_of": {
        "description": "Point-in-time view: facts known about an entity at time `when` "
        "(ISO 8601, UTC if no offset), replayed from the audit log.",
        "input_schema": {
            "type": "object",
            "properties": {
                "when": {"type": "string"},
                "entity": {"type": "string"},
                "valid_at": {"type": "string", "description": "Valid-time date"},
                "vault_path": _VAULT_PATH,
            },
            "required": ["when", "entity"],
        },
    },
    "ao_init": {
        "description": "Initialize a new vault + palace structure with folders and brain notes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": {
                    "type": "string",
                    "description": "Folder to initialize as a vault. Omit to use the server's vault.",
                },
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
)

PROFILES = {
    "core": CORE_TOOLS,
    "full": tuple(TOOLS),
}

# The server starts with this profile unless --profile or $OMPA_MCP_PROFILE
# names another.  Use --profile full (or OMPA_MCP_PROFILE=full) for every tool.
DEFAULT_PROFILE = "core"
PROFILE_ENV = "OMPA_MCP_PROFILE"

# Write tools that can replace or remove what is already there: ao_write
# rewrites a note when file_path names an existing one, ao_export and
# ao_import replace a note of the same name in the other vault, ao_kg_add
# with supersede=true closes the subject's other current values, ao_sync
# rebuilds the palace (which resets the rooms of each wing it finds), and
# ao_forget erases.  The other write tools add facts, tunnels or folders, or
# run the wrap-up hook, and leave existing data as it is.
DESTRUCTIVE_TOOLS = frozenset(
    {"ao_write", "ao_export", "ao_import", "ao_kg_add", "ao_sync", "ao_forget"}
)

# Tools that need only read permission but can still change stored data, so
# they are not marked read-only: ao_session_start fills an empty knowledge
# graph from the vault's notes, and those facts are then returned by
# ao_kg_query and ao_as_of.
NOT_READ_ONLY = frozenset({"ao_session_start"})

# Tools that reach beyond the local vault.  None do: ao_sync rebuilds local
# indexes and does not push anywhere.
OPEN_WORLD_TOOLS: frozenset = frozenset()

_TITLES = {
    "ao_session_start": "Start session",
    "ao_classify": "Classify message",
    "ao_search": "Search vault",
    "ao_retrieve": "Search and read notes",
    "ao_kg_query": "Query knowledge graph",
    "ao_kg_add": "Add fact",
    "ao_kg_stats": "Knowledge graph stats",
    "ao_kg_populate": "Populate knowledge graph",
    "ao_palace_wings": "List palace wings",
    "ao_palace_rooms": "List palace rooms",
    "ao_palace_tunnel": "Create palace tunnel",
    "ao_validate": "Validate note",
    "ao_wrap_up": "Wrap up session",
    "ao_status": "Vault status",
    "ao_orphans": "Find orphan notes",
    "ao_sync": "Rebuild indexes",
    "ao_write": "Write note",
    "ao_export": "Export note to shared vault",
    "ao_import": "Import note to personal vault",
    "ao_init": "Initialize vault",
    "ao_audit_verify": "Verify audit chain",
    "ao_audit_head": "Audit chain head",
    "ao_audit_export": "Export audit evidence",
    "ao_forget": "Forget subject",
    "ao_as_of": "Facts as of a time",
}


def tool_annotations(name: str) -> dict:
    """MCP tool annotations for ``name``, derived from :data:`TOOL_PERMS`.

    ``read`` tools are read-only, except those in :data:`NOT_READ_ONLY`.  A
    read-only tool may build or refresh the search index, and ao_audit_export
    records the export in the audit chain, but none changes a note or a fact.
    """
    read_only = TOOL_PERMS[name] == "read" and name not in NOT_READ_ONLY
    return {
        "title": _TITLES[name],
        "readOnlyHint": read_only,
        "destructiveHint": (not read_only) and name in DESTRUCTIVE_TOOLS,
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


def handle_list_tools(profile: str | None = None):
    """Handle tool list request.

    ``profile`` limits the list to that profile's tools.  ``None`` lists every
    tool (what the Python API has always returned); the server passes the
    profile it was started with.
    """
    _check_profile(profile)
    names = PROFILES[profile] if profile is not None else tuple(TOOLS)
    tools = []
    for name in names:
        spec = TOOLS[name]
        schema = json.loads(json.dumps(spec["input_schema"]))
        if profile == "core":
            # The core profile serves the configured vault.  Listing the
            # per-call override invited small models to fill it in (usually
            # with "."), which the server then refuses.  Still accepted.
            schema.get("properties", {}).pop("vault_path", None)
        schema.setdefault("properties", {})["principal"] = {
            "type": "string",
            "description": "User/agent id to act as (ACL + audit actor); ignored "
            "if the server pins $OMPA_PRINCIPAL",
        }
        tools.append(
            {
                "name": name,
                "description": spec["description"],
                "inputSchema": schema,
                "annotations": tool_annotations(name),
            }
        )
    return {"tools": tools}


def _hidden_tool_error(name: str, profile: str) -> dict:
    return {
        "error": "Tool not in this profile",
        "detail": f"{name} is not in the {profile} profile this server was started with. "
        f"Restart the server with --profile full (or set {PROFILE_ENV}=full) to use it.",
    }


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


def handle_call_tool(name: str, arguments: dict, profile: str | None = None) -> dict:
    """Handle tool call request.

    With ``profile`` set, a tool outside that profile is refused before it
    runs.  ``None`` allows every tool, as the Python API always has.
    """
    _check_profile(profile)
    if name not in TOOLS:
        return {"error": f"Unknown tool: {name}"}
    if profile is not None and name not in PROFILES[profile]:
        return _hidden_tool_error(name, profile)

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


# ---------------------------------------------------------------------------
# MCP Protocol — JSON-RPC over stdin/stdout
# ---------------------------------------------------------------------------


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
    # A client may launch the server with arguments of its own.  Those are
    # ignored, as they always were, rather than stopping the server.
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        sys.stderr.write(f"ompa-mcp: ignoring unrecognized arguments: {' '.join(unknown)}\n")
    return args


def main(argv: list[str] | None = None):
    """
    MCP server main loop.
    Reads JSON-RPC requests from stdin, writes responses to stdout.
    Installed as ``ompa-mcp`` and ``ao-mcp``. ``--version`` prints the version and exits.
    ``--profile {core,full}`` (or ``$OMPA_MCP_PROFILE``) picks the tools served;
    the default is ``core``.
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
    if not chosen and len(PROFILES[profile]) < len(TOOLS):
        # stderr only: stdout carries the JSON-RPC stream.
        sys.stderr.write(
            f"ompa-mcp: serving the {profile} profile ({len(PROFILES[profile])} of "
            f"{len(TOOLS)} tools). Start with --profile full or set {PROFILE_ENV}=full "
            "for all of them.\n"
        )
        sys.stderr.flush()
    request = None  # Initialize to prevent NameError on malformed JSON
    while True:
        try:
            line = sys.stdin.readline()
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
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

            elif method == "tools/list":
                response = {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": handle_list_tools(profile),
                }
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

            elif method == "tools/call":
                name = request["params"]["name"]
                arguments = request["params"].get("arguments", {})
                result = handle_call_tool(name, arguments, profile)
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
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

            elif method == "ping":
                # Clients ping to check the server is alive; no answer reads as a hang.
                response = {"jsonrpc": "2.0", "id": request_id, "result": {}}
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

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
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()

        except Exception as e:
            req_id = None
            if request is not None:
                req_id = request.get("id") if isinstance(request, dict) else None
            error_response = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": type(e).__name__},
            }
            sys.stdout.write(json.dumps(error_response) + "\n")
            sys.stdout.flush()
            request = None  # Reset for next iteration


if __name__ == "__main__":
    main()

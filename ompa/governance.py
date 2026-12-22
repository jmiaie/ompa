"""
Governance for OMPA vaults: access control, data policies, right-to-erasure
and point-in-time views, all recorded in the tamper-evident audit chain
(:mod:`ompa.audit`).

Files (per vault, under ``<vault>/.palace/``):

* ``audit.sqlite3`` (+ ``.head.json``): the hash-chained audit log.
* ``acl.json``: access control.  Absent = open vault (legacy behaviour).
* ``policies.json``: retention rules and legal holds.

See docs/AUDIT.md for the threat model and what is / is not guaranteed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ._sqlite import can_write
from .audit import AuditLog, sha256_hex, utc_now
from .knowledge_graph import AccessDeniedError, KnowledgeGraph, ReadOnlyError
from .palace import HALL_TYPES

logger = logging.getLogger(__name__)

AUDIT_FILE = "audit.sqlite3"
ACL_FILE = "acl.json"
POLICY_FILE = "policies.json"
PERMS = ("read", "write", "admin")  # each level implies the ones before it
REDACTION = "[REDACTED]"
# Text files scrubbed by forget() besides notes (palace.json, session logs, ...)
TEXT_SUFFIXES = {".md", ".json", ".jsonl", ".txt", ".yaml", ".yml", ".csv"}
# Never rewritten by forget(): security config and the audit head (integrity data)
_PROTECTED = {ACL_FILE, POLICY_FILE, AUDIT_FILE + ".head.json"}

__all__ = [
    "AccessDeniedError",
    "AccessPolicy",
    "LegalHoldError",
    "Policies",
    "PointInTimeView",
    "VaultGovernance",
]


class LegalHoldError(PermissionError):
    """Raised when a deletion/erasure would touch data under legal hold."""


def _atomic_json(path: Path, data: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(tmp, path)


# What may stand between the words of a subject ("Ada Lovelace" = "ada-lovelace")
_SEPARATORS = r"[\s_\-]+"


def _subjects(subject: str | list[str], what: str = "forget() subject(s)") -> list[str]:
    """The subject and its aliases, checked: each must name something.

    A subject is matched as whole words, so each one needs a letter or a
    digit, and two characters besides the separators.  Up to 1.3.0 "---" was
    accepted: it has no words, the pattern built from it was empty, and an
    empty pattern matches wherever two punctuation or space characters meet.
    ``forget("---")`` wrote the redaction marker all through every note and
    metadata file, redacted every audit entry and deleted unrelated facts.
    """
    items = [subject] if isinstance(subject, str) else list(subject)
    if not all(isinstance(x, str) for x in items):
        # str(None) is "None": an alias of null erased every "none" in the vault
        raise TypeError(f"{what} must be text")
    items = [x.strip() for x in items if x.strip()]
    if not items:
        raise ValueError(f"{what} must be at least 2 characters")
    if not all(re.search(r"[^\W_]", x) for x in items):
        raise ValueError(f"{what} must contain a letter or a digit")
    if any(len(re.sub(_SEPARATORS, "", x)) < 2 for x in items):
        raise ValueError(f"{what} must be at least 2 characters, not counting spaces, - and _")
    return items


def subject_regex(subject: str | list[str]) -> re.Pattern:
    """Case-insensitive whole-word matcher for an erasure subject (or aliases).

    Words may be separated by any run of whitespace, ``-`` or ``_``, so
    "Ada Lovelace" also matches "ada-lovelace" and "Ada_Lovelace".  Letters
    and digits delimit words; ``_`` counts as a separator.
    """
    alts = []
    for item in _subjects(subject):
        words = [re.escape(w) for w in re.split(_SEPARATORS, item) if w]
        if not words:  # never compile an empty alternative: it matches everywhere
            raise ValueError("forget() subject(s) must contain a letter or a digit")
        alts.append(_SEPARATORS.join(words))
    return re.compile(r"(?<![^\W_])(?:" + "|".join(alts) + r")(?![^\W_])", re.IGNORECASE)


def _matchable_path(path: str, root: Path | None = None, resolve: bool = False) -> str:
    """A path relative to the vault when it lies inside ``root``, with ``/`` separators.

    ``resolve`` also places a relative or symlinked spelling under ``root``
    (index keys and fact sources may be spelled either way).
    """
    s = str(path)
    if root is not None:
        prefix = str(root) + os.sep
        if s.startswith(prefix):
            s = s[len(prefix) :]
        elif resolve:
            with contextlib.suppress(ValueError, OSError):
                s = str(Path(s).resolve().relative_to(root))
    return s.replace(os.sep, "/")


def _extension_start(name: str) -> int:
    """Where a note's or metadata file's extension begins in ``name`` (its length if none)."""
    stem, dot, suffix = name.rpartition(".")
    if dot and stem and "." + suffix.lower() in TEXT_SUFFIXES:
        return len(stem)
    return len(name)


def _path_hit(rx: re.Pattern, path: str, root: Path | None = None, resolve: bool = False) -> bool:
    """Does forget's subject appear in ``path``, as forget() matches paths?

    The path is taken relative to the vault, and a match that lies wholly in
    the file extension does not count.  Up to 1.3.0 forget matched the whole
    path, so a word in the folder that holds the vault ("/home/kai/vault/...")
    or the ".md" extension counted as a mention: forget("Kai") on that vault
    deleted every fact derived from a note and redacted nearly every audit
    entry, and forget("MD") renamed every note to "name.REDACTED".  A match
    that runs into the extension still counts ("dana@acme.md").
    """
    s = _matchable_path(path, root, resolve)
    head = s.rpartition("/")[0]
    cut = len(head) + bool(head) + _extension_start(s.rpartition("/")[2])
    return any(m.start() < cut for m in rx.finditer(s))


def _body_mentions(rx: re.Pattern, root: Path | None):
    """Predicate for audit bodies: does the subject appear in a value?

    Bodies are canonical JSON.  Their top-level keys are OMPA's own field
    names ("source", "confidence", "_salt"), so they are not searched; paths
    among the values are matched in :func:`_matchable_path` form.  Up to 1.3.0
    the raw JSON text was searched, so the vault's folder or a field name
    matched nearly every entry.
    """

    def found(value: Any, top: bool) -> bool:
        if isinstance(value, str):
            # only an absolute path is resolved: free text never meets the working directory
            return _path_hit(rx, value, root, resolve=os.path.isabs(value))
        if isinstance(value, dict):
            return any((not top and found(k, False)) or found(v, False) for k, v in value.items())
        if isinstance(value, list):
            return any(found(v, False) for v in value)
        return False

    def predicate(text: str) -> bool:
        try:
            body = json.loads(text)
        except ValueError:
            return bool(rx.search(text))
        return found(body, True)

    return predicate


def parse_time(t: str | datetime) -> str:
    """Normalise a time to the audit log's UTC ``...Z`` microsecond format.

    A bare date ``YYYY-MM-DD`` means the *end* of that day (UTC); a naive
    datetime is taken as UTC.
    """
    if isinstance(t, datetime):
        dt = t
    else:
        s = str(t).strip()
        if len(s) == 10:
            s += "T23:59:59.999999"
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------


class AccessPolicy:
    """Per-vault ACL.

    ``acl.json``::

        {"version": 1,
         "owner": "alice",
         "teams": {"eng": ["alice", "bob"]},
         "read":  ["team:eng"],
         "write": ["alice"],
         "admin": ["alice"]}

    Entries are a principal id, ``team:<name>`` or ``*`` (anyone).
    ``admin`` implies ``write`` implies ``read``.  A malformed file fails
    closed (raises), it never silently opens the vault.
    """

    def __init__(self, data: dict, path: Path | None = None):
        if not isinstance(data, dict):
            raise ValueError("acl.json must be a JSON object")
        for k in PERMS:
            v = data.get(k, [])
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ValueError(f"acl.json: '{k}' must be a list of strings")
        teams = data.get("teams", {})
        if not isinstance(teams, dict) or not all(
            isinstance(m, list) and all(isinstance(x, str) for x in m) for m in teams.values()
        ):
            raise ValueError("acl.json: 'teams' must map names to lists of principals")
        self.data = data
        self.path = path

    @classmethod
    def load(cls, path: Path) -> AccessPolicy | None:
        path = Path(path)
        if not path.exists():
            return None
        return cls(json.loads(path.read_text(encoding="utf-8")), path)

    @staticmethod
    def template(
        owner: str,
        readers: list[str] | None = None,
        writers: list[str] | None = None,
        admins: list[str] | None = None,
        teams: dict[str, list[str]] | None = None,
    ) -> dict:
        """A private vault for ``owner`` (plus any explicit grants)."""
        return {
            "version": 1,
            "owner": owner,
            "teams": teams or {},
            "read": list(readers or []),
            "write": list(writers or []),
            "admin": sorted({owner, *(admins or [])}),
        }

    def _match(self, principal: str, entry: str) -> bool:
        if entry == "*" or entry == principal:
            return True
        if entry.startswith("team:"):
            return principal in self.data.get("teams", {}).get(entry[5:], [])
        return False

    def allows(self, principal: str, perm: str) -> bool:
        if perm not in PERMS:
            raise ValueError(f"unknown permission {perm!r}")
        for level in PERMS[PERMS.index(perm) :]:
            if any(self._match(principal, e) for e in self.data.get(level, [])):
                return True
        return False

    def save(self, path: Path | None = None) -> None:
        _atomic_json(Path(path or self.path), self.data)


# ---------------------------------------------------------------------------
# Data policies: retention + legal holds
# ---------------------------------------------------------------------------


class Policies:
    """Retention rules and legal holds for one vault (``policies.json``).

    Retention rule: ``{"id", "ttl_days", "scope": {...}}`` where scope is one of
    ``{"tag": t}``, ``{"folder": "work/"}``, ``{"predicate": p}`` (KG facts,
    by recorded time) or ``{"all": true}`` (every note).  Notes are aged by
    when they were last written (file mtime, or the audited write if that is
    earlier), never by a date stored in the note itself.

    Legal hold: ``{"id", "kind": "subject"|"path"|"tag", "value", "reason"}``.
    A held note cannot be deleted, overwritten, expired or erased.
    """

    def __init__(self, data: dict | None = None, path: Path | None = None):
        self.data = data or {"version": 1, "retention": [], "holds": []}
        self.data.setdefault("retention", [])
        self.data.setdefault("holds", [])
        self.path = path

    @classmethod
    def load(cls, path: Path) -> Policies:
        path = Path(path)
        if path.exists():
            return cls(json.loads(path.read_text(encoding="utf-8")), path)
        return cls(None, path)

    def save(self) -> None:
        _atomic_json(self.path, self.data)

    @property
    def retention(self) -> list[dict]:
        return self.data["retention"]

    @property
    def holds(self) -> list[dict]:
        return self.data["holds"]

    def add_retention(self, ttl_days: float, **scope) -> dict:
        if (
            not scope
            or len(scope) != 1
            or next(iter(scope))
            not in (
                "tag",
                "folder",
                "predicate",
                "all",
            )
        ):
            raise ValueError("scope must be exactly one of tag=, folder=, predicate=, all=True")
        if float(ttl_days) <= 0:
            raise ValueError("ttl_days must be > 0")
        rule = {
            "id": "r-" + secrets.token_hex(4),
            "ttl_days": float(ttl_days),
            "scope": scope,
            "created": utc_now(),
        }
        self.retention.append(rule)
        return rule

    def add_hold(self, kind: str, value: str, reason: str = "") -> dict:
        if kind not in ("subject", "path", "tag"):
            raise ValueError("hold kind must be subject, path or tag")
        if not value:
            raise ValueError("hold value required")
        if kind == "subject":
            _subjects(value, "hold subject")
        hold = {
            "id": "h-" + secrets.token_hex(4),
            "kind": kind,
            "value": value,
            "reason": reason,
            "created": utc_now(),
        }
        self.holds.append(hold)
        return hold

    def remove(self, rid: str) -> dict | None:
        for lst in (self.retention, self.holds):
            for i, r in enumerate(lst):
                if r["id"] == rid:
                    return lst.pop(i)
        return None

    def hold_for(self, rel_path: str, tags: list[str] | None = None, text: str = "") -> dict | None:
        """The first hold covering a note (by path prefix, tag or subject mention)."""
        tags = [str(t).lower() for t in (tags or [])]
        for h in self.holds:
            v = h["value"]
            if h["kind"] == "path" and (rel_path == v or rel_path.startswith(v.rstrip("/") + "/")):
                return h
            if h["kind"] == "tag" and v.lower() in tags:
                return h
            if h["kind"] == "subject":
                rx = _hold_regex(v)
                if rx is None or _path_hit(rx, rel_path) or rx.search(text):
                    return h
        return None

    def fact_held(self, *terms: str) -> dict | None:
        for h in self.holds:
            if h["kind"] == "subject":
                rx = _hold_regex(h["value"])
                if rx is None or any(t and rx.search(t) for t in terms):
                    return h
        return None


def _hold_regex(value: str) -> re.Pattern | None:
    """Matcher for a stored subject hold, or None: the hold then covers everything.

    A stored hold matches as it did when it was placed.  ``add_hold`` refuses
    a subject that names nothing now, but a policies file written by 1.3.0 or
    earlier may hold one: "!!!" or "a-" still match literally, as they did.
    A value with no word at all ("---") or under 2 characters cannot be
    matched as a word; 1.3.0 matched the first almost everywhere and failed
    with an unrelated error on the second.  Such a hold covers every note and
    fact, so nothing it may have been meant to protect is lost, and the
    refusal names it so that an admin can release it.
    """
    value = str(value).strip()
    words = [re.escape(w) for w in re.split(_SEPARATORS, value) if w]
    if len(value) < 2 or not words:
        logger.warning(
            "legal hold on subject %r names nothing that can be matched: it covers every "
            "note and fact until it is released",
            value,
        )
        return None
    return re.compile(r"(?<![^\W_])(?:" + _SEPARATORS.join(words) + r")(?![^\W_])", re.IGNORECASE)


def _note_tags(text: str) -> list[str]:
    try:
        import frontmatter as fm

        tags = fm.loads(text).metadata.get("tags", [])
    except Exception:
        return []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    return [str(t) for t in tags if t] if isinstance(tags, list) else []


def _note_recorded(gov: VaultGovernance, rel: str, path: Path) -> datetime:
    """When a note was last written, for retention: never a date taken from the note.

    Retention used to age a note by its frontmatter ``date``.  That field is
    part of the note, so whoever wrote the note decided when it expired: a
    future date kept it for ever, and a past date (which ``write(date=...)``
    sets on purpose, to record when a conversation happened) deleted it on the
    next run.  Age is now transaction time, as it already was for facts: the
    file's modification time, or the last write recorded in the audit log
    when that is earlier (so re-touching a file does not restart its clock).
    """
    recorded = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    if gov.audit is not None:
        entry = gov.audit.index_get("note", rel)
        if entry and entry.get("ts"):
            with contextlib.suppress(ValueError):
                recorded = min(
                    recorded, datetime.fromisoformat(parse_time(entry["ts"])[:-1] + "+00:00")
                )
    return recorded


# ---------------------------------------------------------------------------
# Per-vault governance context
# ---------------------------------------------------------------------------


class VaultGovernance:
    """Audit log + ACL + policies for one vault, acting as ``principal``."""

    def __init__(
        self,
        vault_path: Path,
        principal: str,
        audit: bool | None = None,
        signer=None,
        name: str = "shared",
        read_only: bool = False,
    ):
        self.vault_path = Path(vault_path).resolve()
        self._root_prefix = str(self.vault_path) + os.sep
        self.palace = self.vault_path / ".palace"
        self.principal = principal
        self.name = name
        self.read_only = bool(read_only)
        self.acl = AccessPolicy.load(self.palace / ACL_FILE)
        db = self.palace / AUDIT_FILE
        head = db.with_name(db.name + ".head.json")
        # a head file without its DB means the log was deleted: open it so that
        # AuditLog refuses loudly instead of silently running unaudited
        exists = db.exists() or head.exists()
        want = audit if audit is not None else (exists or self.acl is not None)
        if self.read_only:
            # An existing log still records exports and denials.  A new one is
            # not started: its baseline is written from every note and fact.
            want = exists and (want or self.acl is not None)
            if want and not can_write(db):
                raise ReadOnlyError(
                    f"{db} cannot be written. A vault with an audit log records denied calls "
                    "and exports in it, in read-only mode as well."
                )
        elif not want and self.acl is not None:
            logger.warning("acl.json present: audit forced on for %s (denials are logged)", name)
            want = True
        self.created = bool(want) and not db.exists()
        self.audit: AuditLog | None = AuditLog(db, signer=signer, actor=principal) if want else None
        self.policies = Policies.load(self.palace / POLICY_FILE)

    # ---------------------------------------------------------------- helpers

    def rel(self, path: Path | str) -> str:
        """Vault-relative POSIX path (fast prefix path; resolve() only if needed)."""
        s = str(path)
        root = self._root_prefix
        if s.startswith(root):
            return s[len(root) :].replace(os.sep, "/")
        p = Path(path)
        with contextlib.suppress(ValueError, OSError):
            return p.resolve().relative_to(self.vault_path).as_posix()
        return p.as_posix()

    def txn(self):
        return self.audit.transaction() if self.audit is not None else contextlib.nullcontext()

    def log(self, action: str, body: dict, index=None):
        if self.audit is not None:
            return self.audit.append(action, body, actor=self.principal, index=index)
        return None

    def log_durable(self, action: str, body: dict) -> None:
        """Log an event that must persist even if the surrounding transaction rolls back."""
        if self.audit is not None:
            self.audit.append_durable(action, body, actor=self.principal)

    def require(self, perm: str, op: str, target: str | Path | None = None) -> None:
        """Raise AccessDeniedError (after logging ``access.denied``) unless allowed.

        Read-only mode allows ``read`` alone, whatever the ACL grants, and
        raises :class:`ReadOnlyError`.
        """
        refused = self.read_only and perm != "read"
        if not refused and (self.acl is None or self.acl.allows(self.principal, perm)):
            return
        if isinstance(target, Path):
            target = self.rel(target)
        self.log_durable(
            "access.denied", {"perm": perm, "op": op, "vault": self.name, "target": target}
        )
        if refused:
            raise ReadOnlyError(f"the {self.name} vault was opened read-only ({op})")
        raise AccessDeniedError(f"{self.principal!r} lacks {perm!r} on {self.name} vault ({op})")

    def kg_guard(self, op: str) -> None:
        self.require(op, "kg." + op)

    def check_hold_note(self, path: Path, op: str) -> None:
        if not self.policies.holds or not path.exists():
            return
        text = path.read_text(encoding="utf-8", errors="replace")
        h = self.policies.hold_for(self.rel(path), _note_tags(text), text)
        if h is not None:
            self.log_durable("hold.blocked", {"op": op, "hold": h["id"], "path": self.rel(path)})
            raise LegalHoldError(f"{self.rel(path)} is under legal hold {h['id']} ({op} blocked)")

    def check_hold_fact(self, subject: str, obj: str) -> None:
        """Raise LegalHoldError if a subject hold covers this fact (before removing it)."""
        if not self.policies.holds:
            return
        h = self.policies.fact_held(subject, obj)
        if h is not None:
            self.log_durable("hold.blocked", {"op": "supersede", "hold": h["id"], "s": subject})
            raise LegalHoldError(
                f"the fact {subject!r} -> {obj!r} is under legal hold {h['id']} "
                "(removing a value replaced on its first day is blocked); "
                "add the new value with a later valid_from instead"
            )

    def log_note(self, action: str, path: Path, extra: dict | None = None) -> None:
        if self.audit is None:
            return
        rel = self.rel(path)
        if action == "note.delete":
            body: dict[str, Any] = {"path": rel, "vault": self.name}
            body.update(extra or {})
            self.log(action, body, index=("note", rel, None))
            return
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        body = {"path": rel, "vault": self.name, "sha256": sha, "bytes": len(raw)}
        body.update(extra or {})
        self.log(action, body, index=("note", rel, sha))

    # ------------------------------------------------------------- migration

    def baseline(self, kg: KnowledgeGraph | None, exclude: list | None = None) -> dict:
        """Record the current notes and facts as the audited starting state."""
        from .semantic import scan_vault

        if self.audit is None:
            raise RuntimeError("audit is not enabled for this vault")
        notes = sorted(scan_vault(self.vault_path, exclude))
        n_facts = 0
        with self.txn():
            for p in notes:
                self.log_note("note.baseline", Path(p))
            if kg is not None:
                with kg._conn() as conn:
                    rows = conn.execute(
                        "SELECT id, subject, predicate, object, valid_from, valid_to, "
                        "confidence, source_file, extracted_at, agent, source_line, "
                        "source_sha256 FROM triples ORDER BY rowid"
                    ).fetchall()
                for r in rows:
                    self.log("fact.baseline", dict(zip(r.keys(), tuple(r), strict=True)))
                    n_facts += 1
            self.log("audit.baseline", {"vault": self.name, "notes": len(notes), "facts": n_facts})
        return {"notes": len(notes), "facts": n_facts}

    # ---------------------------------------------------------------- drift

    def drift(self, exclude: list | None = None) -> dict:
        """Compare files on disk with the latest audited state (from the chain)."""
        from .semantic import scan_vault

        state: dict[str, str | None] = {}
        if self.audit is not None:
            for e in self.audit.entries():
                if e.body is None or not e.action.startswith("note."):
                    continue
                rel = e.body.get("path")
                if rel is None:
                    continue
                state[rel] = None if e.action == "note.delete" else e.body.get("sha256")
        changed, unaudited = [], []
        seen = set()
        for p in scan_vault(self.vault_path, exclude):
            rel = self.rel(p)
            seen.add(rel)
            sha = hashlib.sha256(Path(p).read_bytes()).hexdigest()
            if rel not in state or state[rel] is None:
                unaudited.append(rel)
            elif state[rel] != sha:
                changed.append(rel)
        missing = [r for r, s in state.items() if s is not None and r not in seen]
        return {
            "changed_outside_audit": sorted(changed),
            "unaudited": sorted(unaudited),
            "missing": sorted(missing),
        }


# ---------------------------------------------------------------------------
# Right to erasure
# ---------------------------------------------------------------------------


def _iter_text_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        dirnames[:] = [x for x in dirnames if x not in (".git", "semantic_index")]
        for fn in filenames:
            p = d / fn
            # never follow symlinks: a link could point outside the vault
            if p.suffix.lower() in TEXT_SUFFIXES and fn not in _PROTECTED and not p.is_symlink():
                yield p


def _resolved(p) -> str:
    try:
        return str(Path(p).resolve())
    except OSError:
        return str(p)


def purge_index_paths(
    keyword, sem, targets: set[str], rx: re.Pattern | None = None, root: Path | None = None
) -> int:
    """Drop index entries whose path resolves into ``targets`` (or matches ``rx``).

    Index keys may be relative or absolute depending on how the vault path was
    given, so entries are matched by resolved path, never by string equality.
    ``rx`` is matched against the path inside the vault ``root``.
    """
    n = 0

    def hit(path: str) -> bool:
        return _resolved(path) in targets or (
            rx is not None and _path_hit(rx, path, root, resolve=True)
        )

    if keyword is not None and getattr(keyword, "_conn", None) is not None:
        with keyword._lock:
            keys = [r[0] for r in keyword._conn.execute("SELECT path FROM files")]
        for k in keys:
            if hit(k):
                n += bool(keyword.remove_file(k))
    if sem is not None:
        with sem._lock:
            paths = set(sem.file_mtimes) | {m["path"] for m in sem._store.meta}
            for k in paths:
                if hit(k):
                    sem._store.remove_path(k)
                    sem.file_mtimes.pop(k, None)
                    sem._dirty = True
                    n += 1
    return n


def _tool_dir(d: Path, vault: Path) -> bool:
    """A folder inside ``.git`` or ``.palace``: never removed by forget(), even when empty."""
    return bool({".git", ".palace"} & set(d.relative_to(vault).parts))


def _redact_path(rel: str, rx: re.Pattern) -> str:
    """``rel`` with the subject replaced in each folder and in the file name.

    A match that lies wholly in the extension is left, so the note stays a note.
    """
    *folders, name = rel.split("/")
    cut = _extension_start(name)
    name = rx.sub(lambda m: "REDACTED" if m.start() < cut else m.group(0), name)
    return "/".join([*(rx.sub("REDACTED", f) for f in folders), name])


def _free_path(path: Path) -> Path:
    """``path``, or ``name-2.ext``, ``name-3.ext``, ... if something is already there."""
    candidate, n = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        n += 1
    return candidate


# Field names that forget() leaves in place, with their values redacted.  Up
# to 1.3.0 forget replaced every match in a file's raw text: forget("tags")
# turned every note's "tags:" into "[REDACTED]:", which dropped its tags, and
# forget("rooms") renamed palace.json's "rooms" field, which emptied every
# wing.  A name is kept only where OMPA or Obsidian writes it as a field: a
# top-level frontmatter key, or a field at its place in palace.json or a
# session log.  The same word anywhere else (a wing named "Hall", a nested
# frontmatter key, a value) is data and is redacted.
_FRONTMATTER_FIELDS = frozenset(
    {
        "date", "tags", "vault", "wing", "room", "description", "imported_from",
        "title", "aliases", "alias", "cssclasses", "type", "source", "created", "updated",
    }
)  # fmt: skip

# JSON schemas: a dict maps each field name to the schema of its value; MAP
# marks a dict whose keys are names (data) and LIST a list, each with the
# schema of their items; None means no known structure below.
_MAP, _LIST = "map", "list"
_ROOM = {"name": None, "drawers": None, "halls": {h: None for h in HALL_TYPES}}
_WING = {"name": None, "type": None, "keywords": None, "rooms": (_MAP, _ROOM)}
_TUNNEL = {k: None for k in ("id", "wing_a", "wing_b", "room", "hall_a", "hall_b")}
_PALACE = {"wings": (_MAP, _WING), "tunnels": (_LIST, _TUNNEL)}
_SESSION_LOG = {
    k: None for k in ("session_id", "timestamp", "agent", "transcript_length", "transcript_excerpt")
}
# The record of a deleted note in the trash (ompa/trash.py)
_TRASH_ENTRY = {
    k: None
    for k in (
        "id", "vault", "deleted_at", "deleted_by", "sha256", "bytes", "drawers", "facts_retracted",
    )
}  # fmt: skip

# In frontmatter the marker is a bare word: "[REDACTED]" is YAML flow syntax, and
# "owner: [REDACTED] Quince" made the whole frontmatter (tags included) unreadable.
_YAML_MARKER = "REDACTED"
# a top-level key: not indented, not a list item, not quoted or flow style
_TOP_KEY = re.compile(r"^([^\s:#'\"\[{\-][^:\n]*?)(\s*:)(?=\s|$)(.*)$")
_BLOCK_SCALAR = re.compile(r"^\s*[|>][+-]?\d*\s*(#.*)?$")
_TEXT_EXTENSION_PATH = re.compile(r"[^\s]*[/\\][^\s]*\.[A-Za-z]+")


def _root_prefixes(roots) -> list[str]:
    """Each vault root as text may hold it: as given and resolved, with a trailing separator."""
    out: set[str] = set()
    for r in roots:
        for spelling in (Path(r), Path(r).resolve()):
            out.add(str(spelling).rstrip(os.sep) + os.sep)
    return sorted(out, key=len, reverse=True)


def _sub_text(
    rx: re.Pattern,
    text: str,
    prefixes: list[str] = (),
    whole_path: bool = False,
    marker: str = REDACTION,
) -> str:
    """``text`` with the subject redacted, except inside the folder that holds a vault.

    Used for a value (a frontmatter value, a JSON string): a value that is a
    path into a vault (a drawer path, ``imported_from``) starts with the folder
    that holds the vault, which names where the vault lives, not the subject.
    The same folder anywhere else in the text is redacted.  With
    ``whole_path``, a value that is a file path also keeps its file extension.
    """
    keep: list[tuple[int, int]] = []
    lead = len(text) - len(text.lstrip(" \t-'\""))
    for prefix in prefixes:
        if text.startswith(prefix, lead):
            keep.append((lead, lead + len(prefix)))
            break
    bare = text.strip("'\" \t")
    if whole_path and bare and _TEXT_EXTENSION_PATH.fullmatch(bare):
        end = text.rfind(bare) + len(bare)
        name_at = max(bare.rfind("/"), bare.rfind("\\")) + 1
        cut = end - len(bare) + name_at + _extension_start(bare[name_at:])
        keep.append((cut, end))
    if not keep:
        return rx.sub(marker, text)
    return rx.sub(
        lambda m: m.group(0) if any(a <= m.start() < b for a, b in keep) else marker, text
    )


def _frontmatter_span(text: str) -> tuple[int, int] | None:
    """Start and end of the frontmatter lines (between the two ``---`` lines), if any."""
    if not text.startswith("---"):
        return None
    lines = text.split("\n")
    if lines[0].rstrip("\r \t") != "---":
        return None
    offset = len(lines[0]) + 1
    for line in lines[1:]:
        if line.rstrip("\r \t") == "---":
            return len(lines[0]) + 1, offset
        offset += len(line) + 1
    return None


def _redact_note_text(text: str, rx: re.Pattern, prefixes: list[str]) -> str:
    """A note with the subject redacted: top-level frontmatter field names stay."""
    span = _frontmatter_span(text)
    if span is None:
        return rx.sub(REDACTION, text)
    start, end = span
    lines, in_block = [], False
    for line in text[start:end].split("\n"):
        k = _TOP_KEY.match(line)
        if k is None:
            # an indented line: a list item, a nested key or block-scalar text
            lines.append(
                rx.sub(_YAML_MARKER, line)
                if in_block
                else _sub_text(rx, line, prefixes, marker=_YAML_MARKER)
            )
            continue
        key, colon, value = k.groups()
        in_block = bool(_BLOCK_SCALAR.match(value))
        if key not in _FRONTMATTER_FIELDS:
            key = rx.sub(_YAML_MARKER, key)
        value = _sub_text(rx, value, prefixes, whole_path=True, marker=_YAML_MARKER)
        lines.append(key + colon + value)
    return text[:start] + "\n".join(lines) + rx.sub(REDACTION, text[end:])


class _Int(int):
    text: str


class _Float(float):
    text: str


def _number(kind):
    def parse(text: str):
        n = kind(text)
        n.text = text
        return n

    return parse


def _no_duplicate_keys(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        # json.loads keeps only the last of them, so a subject in another would be missed
        raise ValueError("duplicate key")
    return dict(pairs)


def _loads(text: str):
    return json.loads(
        text,
        parse_int=_number(_Int),
        parse_float=_number(_Float),
        object_pairs_hook=_no_duplicate_keys,
    )


def _redact_json(obj: Any, rx: re.Pattern, prefixes: list[str], schema: Any = None) -> Any:
    if isinstance(obj, str):
        return _sub_text(rx, obj, prefixes, whole_path=True)
    if isinstance(obj, _Int | _Float):
        return REDACTION if rx.search(obj.text) else obj
    if isinstance(obj, list):
        item = schema[1] if isinstance(schema, tuple) and schema[0] == _LIST else None
        return [_redact_json(v, rx, prefixes, item) for v in obj]
    if not isinstance(obj, dict):
        return obj
    names = isinstance(schema, tuple) and schema[0] == _MAP  # keys are names: data
    fields = schema if isinstance(schema, dict) else {}
    new_keys = {}
    for k in obj:
        if not names and k in fields:
            new_keys[k] = k
        else:
            new_keys[k] = rx.sub(REDACTION, k)
    # two keys that redact alike stay two entries; keys left as they were keep their names
    taken = {k for k, n in new_keys.items() if k == n}
    out = {}
    for k, v in obj.items():
        n = new_keys[k]
        if n != k:
            base, i = n, 2
            while n in taken:
                n, i = f"{base} {i}", i + 1
            taken.add(n)
        child = schema[1] if names else fields.get(k) if k in fields else None
        out[n] = _redact_json(v, rx, prefixes, child)
    return out


def _json_dumps(obj: Any, like: str) -> str:
    """``obj`` as JSON, written in the style of ``like`` (indentation, escaping)."""
    ascii_only = like.isascii()
    lines = like.splitlines()
    if len(lines) < 2:
        spaced = '": ' in like or ', "' in like
        seps = (", ", ": ") if spaced else (",", ":")
        return json.dumps(obj, ensure_ascii=ascii_only, separators=seps)
    second = lines[1]
    indent = second[: len(second) - len(second.lstrip())] or 2
    return json.dumps(obj, indent=indent, ensure_ascii=ascii_only)


def _redact_json_text(text: str, rx: re.Pattern, prefixes: list[str], schema: Any) -> str:
    """A JSON value as text with the subject redacted, or raw text redaction if it is not JSON."""
    try:
        data = _loads(text)
        new = _redact_json(data, rx, prefixes, schema)
    except (ValueError, RecursionError):
        return rx.sub(REDACTION, text)
    if new == data:
        return text
    trailing = text[len(text.rstrip()) :]
    return _json_dumps(new, text.strip()) + trailing


def _redact_file_text(path: Path, rel: str, text: str, rx: re.Pattern, prefixes: list[str]) -> str:
    """What forget() writes for a note, a JSON or JSONL file, or other text."""
    suffix = path.suffix.lower()
    if suffix == ".md":
        return _redact_note_text(text, rx, prefixes)
    if suffix == ".json":
        schema = (
            _PALACE
            if rel == ".palace/palace.json"
            else _SESSION_LOG
            if rel.startswith("thinking/session-logs/")
            else _TRASH_ENTRY
            if rel.startswith(".palace/trash/") and rel.endswith("/trash.json")
            else None
        )
        return _redact_json_text(text, rx, prefixes, schema)
    if suffix == ".jsonl":
        return "".join(
            _redact_json_text(line, rx, prefixes, None) if line.strip() else line
            for line in text.splitlines(keepends=True)
        )
    return rx.sub(REDACTION, text)


def plan_forget(gov: VaultGovernance, subject: str, roots=()) -> dict:
    """What forget() would touch in one vault (no changes).

    ``roots`` are the vault folders (this one and, in dual-vault mode, the
    other) whose own paths are not mentions of the subject.
    """
    rx = subject_regex(subject)
    prefixes = _root_prefixes([gov.vault_path, *roots])
    delete, redact, rename, scrub, unchanged = [], [], [], [], set()
    rename_text: list[Path] = []  # renamed notes whose text is redacted too
    for p in _iter_text_files(gov.vault_path):
        rel = gov.rel(p)
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if p.suffix == ".md" and not rel.startswith(".palace/"):
            if rx.fullmatch(p.stem):
                delete.append(p)
                continue
            if _path_hit(rx, rel):
                rename.append(p)
                if _redact_file_text(p, rel, text, rx, prefixes) != text:
                    rename_text.append(p)
            elif _redact_file_text(p, rel, text, rx, prefixes) != text:
                redact.append(p)
            else:
                unchanged.add(_resolved(p))
        elif _redact_file_text(p, rel, text, rx, prefixes) != text:
            scrub.append(p)
    protected = [
        n
        for n in _PROTECTED
        if (gov.palace / n).exists() and rx.search((gov.palace / n).read_text())
    ]
    return {
        "rx": rx,
        "prefixes": prefixes,
        # notes read and left as they were: safe to put back in the search indexes
        "unchanged": unchanged,
        "delete": delete,
        "redact": redact,
        "rename": rename,
        "rename_text": rename_text,
        "scrub": scrub,
        "protected_matches": protected,
    }


def _plan_counts(plan: dict) -> dict[str, int]:
    """The file counts of a forget receipt, the same for a dry run and a real one.

    ``delete``, ``redact`` and ``rename`` split the notes forget touches into
    three groups that do not overlap: notes named after the subject (deleted),
    notes kept at their path whose text is redacted, and notes whose path
    holds the subject (moved to a redacted path, their text redacted too).
    ``scrub`` counts other text files whose text is redacted (palace.json,
    session logs).  ``text_redacted`` counts every note whose text has the
    subject replaced, kept in place or renamed: ``redact`` plus the renamed
    notes whose text also mentioned it.
    """
    counts = {k: len(plan[k]) for k in ("delete", "redact", "rename", "scrub")}
    counts["text_redacted"] = len(plan["redact"]) + len(plan["rename_text"])
    return counts


def _removed_paths(gov: VaultGovernance, plan: dict) -> list[Path]:
    """The notes whose old path forget removes (deleted or renamed), as index keys."""
    return [gov.vault_path / gov.rel(p) for p in plan["delete"] + plan["rename"]]


def _kg_targets(
    kg, rx: re.Pattern, vault: Path, removed: list[Path]
) -> tuple[list[str], list[str]]:
    """What forget deletes from a knowledge graph: (fact ids, entity names).

    A fact goes when the subject is in its subject, its object or the path of
    its source note, or when its source note is deleted or renamed
    (``removed``).  Entity names that mention the subject are passed to
    :meth:`KnowledgeGraph.delete_entities`, which keeps a row that a remaining
    fact still names.  No remaining fact can name one (such a fact mentions
    the subject, so it is deleted first), so every row listed goes: a dry run
    reports ``len(names)`` as ``entities_deleted``.  Reads only.
    """
    with kg._conn() as conn:
        rows = conn.execute("SELECT id, subject, object, source_file FROM triples").fetchall()
        names = [r[0] for r in conn.execute("SELECT name FROM entities")]
    ids = [
        r["id"]
        for r in rows
        if rx.search(r["subject"])
        or rx.search(r["object"])
        or _path_hit(rx, r["source_file"] or "", vault, resolve=True)
    ]
    removed_strs = {_resolved(p) for p in removed}
    have = set(ids)
    ids += [
        r["id"]
        for r in rows
        if r["source_file"] and r["id"] not in have and _resolved(r["source_file"]) in removed_strs
    ]
    return ids, [n for n in names if rx.search(n)]


def forget_vault(
    ao, gov: VaultGovernance, kg, keyword, semantic_attr: str, subject: str, dry_run: bool = False
) -> dict:
    """Erase ``subject`` from one vault.  See :meth:`ompa.Ompa.forget`."""
    gov.require("admin", "forget")
    roots = [v.vault_path for v in (ao.vault, getattr(ao, "personal_vault", None)) if v is not None]
    plan = plan_forget(gov, subject, roots)
    rx, prefixes = plan["rx"], plan["prefixes"]
    nonce = secrets.token_hex(16)
    primary = _subjects(subject)[0]
    commitment = sha256_hex(nonce + "\0" + primary.casefold())

    # Legal holds: the subject itself, or any note we would touch.
    hold = gov.policies.fact_held(*_subjects(subject))
    if hold is None:
        for p in plan["delete"] + plan["redact"] + plan["rename"]:
            text = p.read_text(encoding="utf-8", errors="replace")
            hold = gov.policies.hold_for(gov.rel(p), _note_tags(text), text)
            if hold is not None:
                break
    if hold is not None:
        gov.log_durable("forget.blocked", {"subject_commitment": commitment, "hold": hold["id"]})
        raise LegalHoldError(f"erasure blocked by legal hold {hold['id']}")

    counts = _plan_counts(plan)
    vault = gov.vault_path
    removed = _removed_paths(gov, plan)
    if dry_run:
        # The same planning functions as the real run below, read-only, so the
        # two receipts report the same numbers (see tests/test_forget_receipts.py).
        receipt: dict[str, Any] = {"vault": gov.name, "dry_run": True}
        if gov.audit is not None:
            receipt["redacted_entries"] = len(gov.audit.find(_body_mentions(rx, vault)))
        fact_ids, entity_names = _kg_targets(kg, rx, vault, removed) if kg is not None else ([], [])
        receipt.update(
            {
                **counts,
                "facts_deleted": len(fact_ids),
                "entities_deleted": len(entity_names),
                "protected_matches": plan["protected_matches"],
            }
        )
        return receipt

    key = lambda p: vault / gov.rel(p)  # noqa: E731 - index key form
    reindex: list[Path] = []
    # 1. files
    for p in plan["delete"]:
        p.unlink()
    for p in plan["redact"] + plan["scrub"]:
        text = p.read_text(encoding="utf-8")
        p.write_text(_redact_file_text(p, gov.rel(p), text, rx, prefixes), encoding="utf-8")
        if p in plan["redact"]:
            reindex.append(key(p))
    for p in plan["rename"]:
        # Two notes can redact to one name ("ada-lovelace review.md" and
        # "Ada Lovelace review.md"); the second must not replace the first.
        new = _free_path(vault / _redact_path(gov.rel(p), rx))
        new.parent.mkdir(parents=True, exist_ok=True)
        text = _redact_file_text(p, gov.rel(p), p.read_text(encoding="utf-8"), rx, prefixes)
        p.unlink()
        new.write_text(text, encoding="utf-8")
        reindex.append(new)
    # remove now-empty directories whose names carried the subject
    for dirpath, _dirs, _files in sorted(os.walk(vault), key=lambda t: -len(t[0])):
        d = Path(dirpath)
        if d != vault and rx.search(d.name) and not any(d.iterdir()) and not _tool_dir(d, vault):
            d.rmdir()

    # 2. search indexes (keyword: FTS5; semantic: vectors + excerpts)
    targets = {_resolved(p) for p in removed + reindex}
    sem = getattr(ao, semantic_attr, None)
    sem_dir = vault / ".palace" / "semantic_index"
    if sem is None and (sem_dir / "index_meta.json").exists():
        from .semantic import SemanticIndex

        sem = SemanticIndex(sem_dir, embedding_backend=getattr(ao, "_embedding_backend", None))
        sem.load_index()
    if sem is not None:
        # also drop any chunk whose excerpt still mentions the subject
        with sem._lock:
            for m in list(sem._store.meta):
                if rx.search(m.get("text", "")):
                    targets.add(_resolved(m["path"]))
    purge_index_paths(keyword, sem, targets, rx, vault)
    # A note forget read and left as it was (its excerpt matched only a field
    # name such as "tags:") goes back into the indexes now, rather than missing
    # from search until the next refresh.  Nothing forget did not read (a
    # symlinked note, a stale key from another folder) is put back.
    rewritten = {_resolved(p) for p in reindex}
    to_index = reindex + [key(Path(t)) for t in sorted((targets - rewritten) & plan["unchanged"])]
    if keyword is not None:
        for p in to_index:
            keyword.update_file(p)
        keyword.compact()
    if sem is not None:
        if getattr(ao, semantic_attr, None) is not None and sem._model is not None:
            for p in to_index:
                sem.index_file(p)
        sem.save_index()

    # 3. knowledge graph
    facts_deleted = entities_deleted = 0
    if kg is not None:
        # Selected when the deletion runs, so a fact added since a dry run is erased too.
        ids, entity_names = _kg_targets(kg, rx, vault, removed)
        facts_deleted = kg.delete_ids(ids)
        entities_deleted = kg.delete_entities(entity_names)

    # 4. audit chain: redact matching bodies + tombstone, then re-record new state
    receipt = {"vault": gov.name, "dry_run": False}
    if gov.audit is not None:
        audit = gov.audit
        with audit.transaction():
            seqs = audit.find(_body_mentions(rx, vault))
            audit.redact(seqs)
            stale_keys = [k for k in audit.index_all("note") if _path_hit(rx, k)]
            audit.index_delete("note", stale_keys)
            tomb = audit.append(
                "forget",
                {
                    "subject_commitment": commitment,
                    "redacted_seqs": seqs,
                    "notes_deleted": counts["delete"],
                    "notes_redacted": counts["redact"],
                    "notes_renamed": counts["rename"],
                    "files_scrubbed": counts["scrub"],
                    "facts_deleted": facts_deleted,
                    "entities_deleted": entities_deleted,
                    "vault": gov.name,
                },
                actor=gov.principal,
            )
            for p in reindex:
                gov.log_note("note.edit", p, {"reason": "forget"})
        receipt.update(
            {"tombstone_seq": tomb.seq, "tombstone_hash": tomb.hash, "redacted_entries": len(seqs)}
        )
    # re-derive facts for the rewritten notes (now without the subject)
    if kg is not None:
        for p in reindex:
            kg.populate_from_note(p, vault)

    # 5. physically purge freed pages (SQLite) so nothing is recoverable from the files
    if kg is not None:
        kg.compact()
    if gov.audit is not None:
        gov.audit.compact()

    receipt.update(
        {
            **counts,
            "facts_deleted": facts_deleted,
            "entities_deleted": entities_deleted,
            "subject_commitment": commitment,
            # The nonce is NOT stored anywhere: keep it to later prove which
            # subject this tombstone refers to (sha256(nonce + "\\0" + subject)).
            "nonce": nonce,
            "protected_matches": plan["protected_matches"],
        }
    )
    return receipt


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


def apply_retention_vault(
    ao,
    gov: VaultGovernance,
    kg,
    keyword,
    semantic_attr: str,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict:
    from .semantic import scan_vault

    gov.require("admin", "retention.apply")
    now = now or datetime.now(timezone.utc)
    notes_del: dict[str, Path] = {}
    held: list[str] = []
    fact_ids: list[str] = []
    fact_spo: set[tuple[str, str, str]] = set()
    applied = []
    for rule in gov.policies.retention:
        cutoff = now - timedelta(days=float(rule["ttl_days"]))
        scope = rule["scope"]
        applied.append({"id": rule["id"], "cutoff": cutoff.isoformat(timespec="seconds")})
        if "predicate" in scope and kg is not None:
            cut_sql = cutoff.strftime("%Y-%m-%d %H:%M:%S")
            with kg._conn() as conn:
                rows = conn.execute(
                    "SELECT id, subject, predicate, object FROM triples "
                    "WHERE predicate = ? AND extracted_at < ?",
                    (scope["predicate"], cut_sql),
                ).fetchall()
            for r in rows:
                if gov.policies.fact_held(r["subject"], r["object"]):
                    held.append(f"fact:{r['id']}")
                    continue
                fact_ids.append(r["id"])
                fact_spo.add((r["subject"], r["predicate"], r["object"]))
            continue
        for p in map(Path, scan_vault(gov.vault_path)):
            rel = gov.rel(p)
            if rel in notes_del:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            tags = _note_tags(text)
            if "tag" in scope and scope["tag"].lower() not in [t.lower() for t in tags]:
                continue
            if "folder" in scope and not rel.startswith(scope["folder"].rstrip("/") + "/"):
                continue
            if _note_recorded(gov, rel, p) >= cutoff:
                continue
            if gov.policies.hold_for(rel, tags, text) is not None:
                held.append(rel)
                continue
            notes_del[rel] = p
    if dry_run:
        return {
            "vault": gov.name,
            "dry_run": True,
            "notes": sorted(notes_del),
            "facts": len(fact_ids),
            "held_skipped": held,
            "rules": applied,
        }

    sem = getattr(ao, semantic_attr, None)
    srcs = {_resolved(p) for p in notes_del.values()}
    for p in notes_del.values():
        p.unlink()
    purge_index_paths(keyword, sem, srcs)
    if sem is not None:
        sem.save_index()
    elif notes_del:
        ao._changed_behind_semantic(sem, keyword, gov.vault_path)
    if kg is not None:
        if notes_del:
            with kg._conn() as conn:
                rows = conn.execute(
                    "SELECT id, subject, predicate, object, source_file FROM triples"
                ).fetchall()
            for r in rows:
                if r["source_file"] and _resolved(r["source_file"]) in srcs:
                    fact_ids.append(r["id"])
                    fact_spo.add((r["subject"], r["predicate"], r["object"]))
        n_facts = kg.delete_ids(sorted(set(fact_ids)))
    else:
        n_facts = 0
    receipt: dict[str, Any] = {
        "vault": gov.name,
        "notes_deleted": len(notes_del),
        "facts_deleted": n_facts,
        "held_skipped": held,
        "rules": applied,
    }
    if gov.audit is not None and (notes_del or n_facts):
        paths = set(notes_del)

        def expired(body: str) -> bool:
            b = json.loads(body)
            if b.get("path") in paths:
                return True
            return (b.get("s"), b.get("p"), b.get("o")) in fact_spo

        with gov.audit.transaction():
            seqs = gov.audit.find(expired)
            gov.audit.redact(seqs)
            gov.audit.index_delete("note", sorted(paths))
            tomb = gov.audit.append(
                "retention.apply",
                {
                    "rules": [a["id"] for a in applied],
                    "notes_deleted": len(notes_del),
                    "facts_deleted": n_facts,
                    "redacted_seqs": seqs,
                    "vault": gov.name,
                },
                actor=gov.principal,
            )
        receipt.update({"tombstone_seq": tomb.seq, "redacted_entries": len(seqs)})
        if keyword is not None:
            keyword.compact()
        if kg is not None:
            kg.compact()
        gov.audit.compact()
    return receipt


# ---------------------------------------------------------------------------
# Point-in-time view ("what did the agent know at time T")
# ---------------------------------------------------------------------------


_BASELINE_COLS = (
    "id",
    "subject",
    "predicate",
    "object",
    "valid_from",
    "valid_to",
    "confidence",
    "source_file",
    "extracted_at",
    "agent",
    "source_line",
    "source_sha256",
)


class PointInTimeView:
    """Replay of the audit chain up to transaction time ``t``.

    ``facts(entity)`` answers from the knowledge graph *as recorded by* ``t``
    (bitemporal: pass ``valid_at`` to also pick the valid-time instant; it
    defaults to the date of ``t``).  ``notes()`` lists note versions
    (path -> sha256/ts/actor) that existed at ``t``.  Redacted (erased/expired)
    entries are skipped by design: erased data is not reconstructable.
    """

    def __init__(self, audit: AuditLog, t: str | datetime):
        self.t = parse_time(t)
        self._tmp = tempfile.mkdtemp(prefix="ompa-asof-")
        self.kg = KnowledgeGraph(db_path=str(Path(self._tmp) / "kg.sqlite3"))
        self._notes: dict[str, dict] = {}
        self.entries_replayed = 0
        self.redacted_skipped = 0
        self.last_seq = 0
        for e in audit.entries(until_ts=self.t):
            self.last_seq = e.seq
            if e.redacted or e.body is None:
                self.redacted_skipped += 1
                continue
            self._apply(e)
        self.kg.agent = None

    def _apply(self, e) -> None:
        b, a = e.body, e.action
        if a in ("fact.add", "fact.merge"):
            # Entries written before dates were checked replay as they were stored.
            self.kg.add_triple(
                b["s"],
                b["p"],
                b["o"],
                valid_from=b.get("valid_from"),
                valid_to=b.get("valid_to"),
                confidence=b.get("confidence", 1.0),
                source=b.get("source"),
                source_line=b.get("source_line"),
                source_sha256=b.get("source_sha256"),
                agent=e.actor,
                recorded_at=e.ts,
                validate=False,
            )
        elif a == "fact.invalidate":
            self.kg.invalidate(b["s"], b["p"], b["o"], ended=b.get("ended"))
        elif a == "fact.baseline":
            cols = [k for k in _BASELINE_COLS if k in b]
            with self.kg._conn() as conn:
                conn.execute(
                    f"INSERT OR REPLACE INTO triples ({', '.join(cols)}) "  # nosec B608
                    f"VALUES ({', '.join('?' * len(cols))})",
                    [b[c] for c in cols],
                )
        elif a == "fact.delete":
            self.kg.delete_ids(list(b.get("ids", [])))
        elif a.startswith("note.") and "path" in b:
            if a == "note.delete":
                self._notes.pop(b["path"], None)
            else:
                self._notes[b["path"]] = {
                    "sha256": b.get("sha256"),
                    "ts": e.ts,
                    "actor": e.actor,
                    "seq": e.seq,
                }
        else:
            return
        self.entries_replayed += 1

    def facts(self, entity: str, valid_at: str | None = None):
        return self.kg.query_entity(entity, as_of=valid_at or self.t[:10])

    def timeline(self, entity: str) -> list[dict]:
        return self.kg.timeline(entity)

    def notes(self) -> dict[str, dict]:
        return dict(self._notes)

    def stats(self) -> dict:
        return {
            "as_of": self.t,
            "last_seq": self.last_seq,
            "entries_replayed": self.entries_replayed,
            "redacted_skipped": self.redacted_skipped,
            "notes": len(self._notes),
            **self.kg.stats(),
        }

    def close(self) -> None:
        self.kg.close()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def __enter__(self) -> PointInTimeView:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

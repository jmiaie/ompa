"""
OMPA browser demo (a Gradio app, written for a free Hugging Face Space).

Every visitor gets a private, throwaway vault seeded with the five sample
memories of ``ompa demo``. Nothing is shared between visitors:

* the vault folder name is a random id made on the server, never visitor input;
* a visitor's handle to it lives in their own browser session (``gr.State``),
  which Gradio keeps on the server, so a browser cannot supply another path;
* a sandbox is deleted about 30 minutes after its last use by a sweep that
  runs every few minutes, at once on Reset, and at startup.

The page is also an MCP server (``launch(mcp_server=True)``) at
``https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/``. Gradio runs that
server without sessions, so an agent cannot use the browser's ``gr.State``.
Instead the agent calls ``start_sandbox``, which makes the same kind of
throwaway sandbox and returns its id, and passes that id to every other tool.
The id is a random 128-bit value made on the server and is the only way to
reach a sandbox. A tool refuses an id that does not name a live sandbox; it
never creates or opens any other folder. MCP sandboxes share the limits and
the sweep with browser visitors. At most 60 sandboxes exist at once, and at
most 45 of them belong to agents, so the page keeps a share.

So that one caller cannot take every slot, a visitor (told apart by a salted
hash of their IP address, never the address itself) holds at most 5
sandboxes at once, browser and MCP together; starting a sixth removes that
visitor's oldest, unless every one of the five was used in the last 30
seconds (``OMPA_DEMO_OWN_GRACE``), in which case the sixth is refused.
``OMPA_DEMO_PER_VISITOR`` changes the number (0 turns the
limit off). IPv6 addresses in one /64 count as one visitor. When no public
address can be read, a page call is keyed by its Gradio session, and on a
Space (``SPACE_ID`` set) a call with no identity at all still shares one key,
so the cap is not turned off. New sandboxes are also limited for the whole
server (``OMPA_DEMO_CREATE_RATE``, 20 per minute), and each visitor and
session is limited to 30 requests a minute. The page takes no files:
uploads are capped at 1 byte and Gradio's cache is deleted on a timer.

The steps are the functions of ``ompa.demo``, so this page and the terminal
demo cannot drift apart. No model is called and nothing is sent anywhere.

Run it locally:  pip install "gradio[mcp]==6.33.0" -r requirements.txt && python app.py
"""

from __future__ import annotations

import base64
import functools
import hashlib
import inspect
import ipaddress
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import date
from pathlib import Path

import gradio as gr

from ompa import demo

# Limits that keep one visitor from filling the free tier's disk or CPU.
BASE = Path(os.environ.get("OMPA_DEMO_DIR", Path(tempfile.gettempdir()) / "ompa-space-sandboxes"))
SESSION_TTL = 30 * 60  # seconds a sandbox lives after its last use
SWEEP_EVERY = 5 * 60  # seconds between sweeps
MAX_SANDBOXES = 60  # beyond this an idle sandbox makes room; if none is idle, new visitors wait
PAGE_RESERVE = 15  # sandboxes kept for the page when the rest are agent (MCP) sandboxes
MAX_MCP_SANDBOXES = MAX_SANDBOXES - PAGE_RESERVE
BUSY_GRACE = 5 * 60  # a sandbox used this recently is never removed to make room
# New sandboxes per minute, all callers together. 0 turns it off.
CREATE_LIMIT = int(os.environ.get("OMPA_DEMO_CREATE_RATE", "20"))
CREATE_WINDOW = 60
# Requests per minute for one visitor and, separately, one browser session. 0 turns it off.
CALL_LIMIT = int(os.environ.get("OMPA_DEMO_CALL_RATE", "30"))
HTTP_LIMIT = int(os.environ.get("OMPA_DEMO_HTTP_RATE", "30"))
CALL_WINDOW = 60
# The page has no file input. 1 byte is the smallest size Gradio's "1b" unit accepts.
MAX_UPLOAD = "1b"
PER_VISITOR = int(
    os.environ.get("OMPA_DEMO_PER_VISITOR", "5")
)  # live sandboxes per visitor; 0 = no limit
# A visitor's own sandbox used this recently is not replaced by their next one, so a page call
# that is still running in it (page calls take no lock) never loses its sandbox mid-call.
OWN_GRACE = int(os.environ.get("OMPA_DEMO_OWN_GRACE", "30"))  # seconds
MAX_WRITES = 20  # notes, facts and erasures one sandbox may make
MAX_TEXT = 600  # characters per note or query
_ID = "sandbox-"
_lock = threading.Lock()  # creating, sweeping and deleting sandboxes
_SALT = os.urandom(16)  # per process, so the visitor keys below mean nothing outside it
_owners: dict[str, str] = {}  # sandbox folder name -> visitor key
_kinds: dict[str, str] = {}  # sandbox folder name -> "page" or "mcp"
_creates: deque[float] = deque()  # times a sandbox was created, for the global rate
_call_hits: dict[str, deque[float]] = {}
_http_hits: dict[str, deque[float]] = {}
_rate_lock = threading.Lock()
_caller = threading.local()  # the visitor key of the page call running on this thread

BUSY = "The demo is full right now: every sandbox is in use. Please try again in a few minutes."
MCP_FULL = (
    "The demo is full right now: too many agent sandboxes are in use. "
    "Please try again in a few minutes."
)
CREATE_FULL = "Too many new sandboxes were started just now. Please try again in a minute."
SLOW = "Too many requests. Please wait a minute and try again."
VISITOR_FULL = (
    f"You already have {PER_VISITOR} sandboxes, all used in the last {OWN_GRACE} seconds. "
    "Wait a little and try again."
)
LIMIT = f"This sandbox has reached its limit of {MAX_WRITES} changes. Use Reset (on the last tab) to start over."
EXPIRED = "*Your earlier sandbox had expired, so this is a fresh one.*\n\n"


class Busy(Exception):
    """Every sandbox slot is in recent use."""


# ---------------------------------------------------------------------------
# Sandboxes
# ---------------------------------------------------------------------------


def _on_space() -> bool:
    """True when Hugging Face is running this app (it sets SPACE_ID)."""
    return bool(os.environ.get("SPACE_ID"))


def _header_map(request) -> dict[str, str]:
    """Request headers as a lowercase dict. Gradio's queued request stores them as an object."""
    raw = getattr(request, "headers", None)
    if not raw:
        return {}
    try:
        pairs = list(raw.items())
    except Exception:
        return {}
    out = {}
    for key, value in pairs:
        if value is None:
            continue
        out[str(key).lower()] = value if isinstance(value, str) else str(value)
    return out


def _client_host(request) -> str | None:
    try:
        client = getattr(request, "client", None)
    except Exception:
        return None
    if client is None:
        return None
    host = client.get("host") if isinstance(client, dict) else getattr(client, "host", None)
    return str(host) if host else None


def _parse_ip(value: str):
    """An IP address, or None. A port, brackets and an IPv4-mapped IPv6 form are accepted."""
    value = value.strip().strip('"').strip("'")
    if not value or value.lower() in {"unknown", "_hidden"}:
        return None
    if value.startswith("[") and "]" in value:
        value = value[1 : value.index("]")]
    elif value.count(":") == 1 and "." in value:
        left, right = value.rsplit(":", 1)
        if right.isdigit():
            value = left
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return None
    mapped = getattr(addr, "ipv4_mapped", None)
    return mapped if mapped is not None else addr


def _bucket(addr) -> bytes:
    """IPv4 unchanged; IPv6 as its /64, so one host cannot rotate through a prefix."""
    if addr.version == 6:
        return addr.packed[:8]
    return addr.packed


def _key_for(material: bytes) -> str:
    return hashlib.sha256(_SALT + material).hexdigest()[:16]


def _public_from(values) -> list:
    found = []
    for value in values:
        addr = _parse_ip(value)
        if addr is not None and addr.is_global:
            found.append(addr)
    return found


def _forwarded_hops(header: str) -> list[str]:
    hops = []
    for segment in header.split(","):
        for piece in segment.split(";"):
            piece = piece.strip()
            if piece.lower().startswith("for="):
                hops.append(piece[4:].strip())
    return hops


def _token_material(token: str) -> bytes | None:
    """Identity bytes from Hugging Face's ``X-IP-Token`` (an unverified JWT payload).

    Used only when the proxy chain has no public address. The signature is not
    checked: a forged token can claim a new id, and the global creation cap
    still applies. The ``ip`` claim is bucketed like any other address, so it
    matches the key that same address would get from ``X-Forwarded-For``.
    """
    parts = token.split(".")
    if len(parts) < 2 or len(token) > 8192:
        return None
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    addr = _parse_ip(str(data.get("ip") or ""))
    if addr is not None and addr.is_global:
        return _bucket(addr)
    for field in ("uuid", "user"):
        uid = data.get(field)
        if isinstance(uid, str) and uid.strip():
            return b"id:" + uid.strip().encode("utf-8", "replace")[:128]
    return None


def _owner(request, *, allow_session: bool = False) -> str | None:
    """Who is calling: a salted hash, or None when a local call has no identity.

    The address is the last public one in the chain of proxies: the hop the
    platform appended, which a caller cannot forge by sending its own
    ``X-Forwarded-For`` first. IPv6 is grouped by /64. When that chain has no
    public address, ``CF-Connecting-IP``, ``True-Client-IP``, ``X-Real-IP`` and
    ``Forwarded`` are tried, then Hugging Face's ``X-IP-Token``. A page call
    (``allow_session``) with none of those is keyed by its Gradio session. On
    a Space, a call that still cannot be told apart shares one key, so the
    per-visitor cap stays on. Locally, with no public address and no session,
    there is no key.
    """
    if request is None:
        return None
    headers = _header_map(request)
    hops = [h.strip() for h in headers.get("x-forwarded-for", "").split(",") if h.strip()]
    host = _client_host(request)
    public = _public_from([*hops, *([host] if host else [])])
    if not public:
        for name in ("cf-connecting-ip", "true-client-ip", "x-real-ip", "x-client-ip"):
            public = _public_from(
                [h.strip() for h in headers.get(name, "").split(",") if h.strip()]
            )
            if public:
                break
    if not public:
        public = _public_from(_forwarded_hops(headers.get("forwarded", "")))
    if public:
        return _key_for(_bucket(public[-1]))
    token = headers.get("x-ip-token", "").strip()
    if token:
        material = _token_material(token)
        if material is not None:
            return _key_for(material)
    session = getattr(request, "session_hash", None) if allow_session else None
    if session:
        return _key_for(b"session:" + str(session).encode("utf-8", "replace")[:128])
    if _on_space():
        return _key_for(b"unidentified")
    return None


def _limit_keys(request, owner: str | None, allow_session: bool) -> list[str]:
    """Rate-limit buckets for this call: the visitor, and the browser session when it has one."""
    keys = []
    if owner:
        keys.append("v:" + owner)
    session = getattr(request, "session_hash", None) if request is not None and allow_session else None
    if not session and request is not None and hasattr(request, "query_params"):
        session = request.query_params.get("session_hash")
    if session:
        keys.append("s:" + str(session))
    if not keys and request is not None and _on_space():
        keys.append("anon")
    return keys


def _admit(table: dict[str, deque], limit: int, window: float, keys: list[str]) -> bool:
    """True if every *key* is under *limit* hits in the last *window* seconds. A hit is recorded."""
    if limit <= 0 or not keys:
        return True
    now = time.monotonic()
    with _rate_lock:
        if len(table) > 4096:
            for stale in [k for k, hits in table.items() if not hits or now - hits[-1] >= window]:
                table.pop(stale, None)
        for key in keys:
            hits = table.get(key)
            if not hits:
                continue
            while hits and now - hits[0] >= window:
                hits.popleft()
            if len(hits) >= limit:
                return False
        for key in keys:
            table.setdefault(key, deque()).append(now)
        return True


def _call_allowed(request, allow_session: bool) -> tuple[bool, str | None]:
    """Charge one handler or tool call. Returns whether it is allowed, and the visitor key."""
    owner = _owner(request, allow_session=allow_session)
    keys = _limit_keys(request, owner, allow_session)
    return _admit(_call_hits, CALL_LIMIT, CALL_WINDOW, keys), owner


def _allow_create_locked() -> bool:
    """Caller holds ``_lock``. True if the server may start another sandbox right now."""
    if CREATE_LIMIT <= 0:
        return True
    now = time.monotonic()
    while _creates and now - _creates[0] >= CREATE_WINDOW:
        _creates.popleft()
    if len(_creates) >= CREATE_LIMIT:
        return False
    _creates.append(now)
    return True


def _yes(value) -> bool:
    """A yes/no option.  Only true (or the text "true") is yes, so a "false" sent as text is no."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _remove(path: Path) -> None:
    """Delete one sandbox folder.  Only ever a direct child of BASE made by this app."""
    path = Path(path)
    if path.parent == BASE and path.name.startswith(_ID) and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    _owners.pop(path.name, None)
    _kinds.pop(path.name, None)
    _mcp_writes.pop(path.name[len(_ID) :], None)


def _retire(path: Path, idle_for: float | None = None) -> bool:
    """Remove a sandbox unless a tool call is running in it, or (with *idle_for*) it was
    used in the last *idle_for* seconds.  The age is read again here, just before removing.
    True if the sandbox is gone."""
    lock = _box_locks.get(path.name[len(_ID) :])
    if lock is not None and not lock.acquire(blocking=False):
        return False
    try:
        if idle_for is not None:
            try:
                if time.time() - path.stat().st_mtime < idle_for:
                    return False
            except OSError:  # already gone
                _remove(path)
                return True
        _remove(path)
        return True
    finally:
        if lock is not None:
            lock.release()


def _boxes() -> list[Path]:
    """Sandbox folders, least recently used first.  A folder removed meanwhile is skipped."""
    if not BASE.exists():
        return []
    found = []
    for p in BASE.iterdir():
        try:
            if p.is_dir() and not p.is_symlink() and p.name.startswith(_ID):
                found.append((p.stat().st_mtime, p))
        except OSError:
            continue
    return [p for _, p in sorted(found, key=lambda pair: pair[0])]


def _sweep(everything: bool = False) -> None:
    """Remove sandboxes not used for SESSION_TTL seconds (or all of them)."""
    for p in _boxes():
        if everything:
            _remove(p)
        else:
            _retire(p, idle_for=SESSION_TTL)


def _sweep_forever() -> None:
    while True:
        time.sleep(SWEEP_EVERY)
        try:
            with _lock:
                _sweep()
        except OSError:
            pass


def _new_sandbox(owner: str | None = None, via: str = "page") -> dict:
    """Make a sandbox for *owner* (by default, the visitor of the page call on this thread).

    *via* is ``"page"`` or ``"mcp"``. Agent sandboxes stop at ``MAX_MCP_SANDBOXES``
    so the page keeps ``PAGE_RESERVE`` slots.
    """
    owner = owner or getattr(_caller, "owner", None)
    with _lock:
        BASE.mkdir(parents=True, exist_ok=True)
        _sweep()
        boxes = _boxes()
        if owner and PER_VISITOR > 0:
            # This visitor's oldest sandboxes make room for the new one.
            mine = [p for p in boxes if _owners.get(p.name) == owner]
            for p in list(mine):
                if len(mine) < PER_VISITOR:
                    break
                if _retire(p, idle_for=OWN_GRACE):
                    mine.remove(p)
                    boxes.remove(p)
            if len(mine) >= PER_VISITOR:  # all in use: refuse rather than go over the limit
                raise Busy(VISITOR_FULL)
        if via == "mcp" and MAX_MCP_SANDBOXES > 0:
            mcp_boxes = [p for p in boxes if _kinds.get(p.name) == "mcp"]
            if len(mcp_boxes) >= MAX_MCP_SANDBOXES:
                for p in list(mcp_boxes):
                    if _retire(p, idle_for=BUSY_GRACE):
                        mcp_boxes.remove(p)
                        boxes.remove(p)
                        break
                else:
                    raise Busy(MCP_FULL)
        if len(boxes) >= MAX_SANDBOXES:
            for p in boxes:  # the least recently used one that has been idle long enough
                if _retire(p, idle_for=BUSY_GRACE):
                    break
            else:
                raise Busy
        if not _allow_create_locked():
            raise Busy(CREATE_FULL)
        path = BASE / f"{_ID}{uuid.uuid4().hex}"
        demo.prepare(path)
        demo.seed(demo.open_vault(path))
        _kinds[path.name] = via
        if owner:
            _owners[path.name] = owner
    return {"path": str(path), "writes": 0, "fresh": False}


def _drop(session: dict | None) -> None:
    if session and session.get("path"):
        with _lock:
            _remove(Path(session["path"]))


def _open(session: dict | None):
    """Return ``(session, vault)``, making a fresh sandbox if this one is gone."""
    if not session or not Path(session.get("path", "")).is_dir():
        expired = bool(session)
        session = _new_sandbox()
        session["fresh"] = expired
    path = Path(session["path"])
    os.utime(path)  # mark it as in use for the sweep
    return session, demo.open_vault(path)


def handler(fn):
    """Page handler wrapper: report a full server, and say when a sandbox was replaced."""

    @functools.wraps(fn)
    def run(session, *args):
        # Gradio passes the request as the last argument (see the signature below).
        request = args[-1] if args and isinstance(args[-1], gr.Request) else None
        args = args[:-1] if request is not None else args
        allowed, owner = _call_allowed(request, allow_session=True)
        if not allowed:
            return session, SLOW
        _caller.owner = owner
        try:
            session, text = fn(session, *args)
        except Busy as exc:
            return session, str(exc) or BUSY
        finally:
            _caller.owner = None
        if session.get("fresh"):
            text = EXPIRED + text
        session["fresh"] = False
        return session, text

    # Ask Gradio for the request, so a sandbox made on the way is counted to its visitor.
    params = list(inspect.signature(fn).parameters.values())
    params.append(
        inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=gr.Request)
    )
    run.__signature__ = inspect.Signature(params)
    run.__annotations__ = {**fn.__annotations__, "request": gr.Request}
    del run.__wrapped__
    return run


def _spend(session: dict) -> bool:
    """Count one change against the sandbox's budget.  False when the budget is used up."""
    if session["writes"] >= MAX_WRITES:
        return False
    session["writes"] += 1
    return True


# ---------------------------------------------------------------------------
# Visitor text
# ---------------------------------------------------------------------------


def _clip(text: str | None, limit: int = MAX_TEXT) -> str:
    """Visitor text as one line, at most *limit* characters."""
    return " ".join((text or "").split())[:limit]


def _code(text: str) -> str:
    """Text for display inside a code span."""
    return "`" + text.replace("`", "'") + "`"


def _quote(text: str) -> str:
    """Stored text shown as a quotation, with Markdown and HTML characters made inert."""
    return "> " + re.sub(r"([\\`*_\[\]<>!#|])", r"\\\1", text.replace("\n", " "))


def _bad_date(value: str) -> bool:
    """True unless *value* is empty or a calendar date written YYYY-MM-DD.  The fact graph
    compares dates as text, so other forms that Python reads as dates (2026-W25-1, 20260615)
    are refused rather than stored in a form that sorts wrong."""
    if not value:
        return False
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return True
    try:
        date.fromisoformat(value)
    except ValueError:
        return True
    return False


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


def _vault_text(ao) -> str:
    root = Path(ao.vault.vault_path)
    parts = []
    for folder in ("work", "org", "brain"):
        for note in sorted((root / folder).rglob("*.md")) if (root / folder).exists() else []:
            rel = note.relative_to(root).as_posix()
            body = note.read_text(encoding="utf-8").strip().replace("`" * 3, "'" * 3)
            parts.append(f"**{rel}**\n\n```\n{body}\n```")
    return "\n\n".join(parts) or "The vault is empty."


@handler
def vault_view(session):
    session, ao = _open(session)
    return session, _vault_text(ao)


def reset(session, request: gr.Request = None):
    allowed, owner = _call_allowed(request, allow_session=True)
    if not allowed:
        return session, SLOW, ""
    _drop(session)
    try:
        session = _new_sandbox(owner, via="page")
    except Busy as exc:
        return None, str(exc) or BUSY, ""
    return (
        session,
        "A fresh sandbox with the five sample memories is ready.",
        _vault_text(_open(session)[1]),
    )


# ---------------------------------------------------------------------------
# 1. Remember and recall
# ---------------------------------------------------------------------------


@handler
def remember(session, text):
    session, ao = _open(session)
    text = _clip(text)
    if not text:
        return session, "Type something to remember first."
    if not _spend(session):
        return session, LIMIT
    result = ao.write(text, file_path=f"work/notes/visitor-note-{session['writes']:02d}.md")
    rel = Path(result["path"]).relative_to(Path(ao.vault.vault_path)).as_posix()
    return (
        session,
        f"Stored as `{rel}` (as one line, at most {MAX_TEXT} characters). Now search for it.",
    )


@handler
def search(session, question):
    session, ao = _open(session)
    question = _clip(question)
    if not question:
        return session, "Type a question first."
    hits = demo.recall(ao, question, limit=3)
    if not hits:
        return session, (
            "No results. Search here is keyword search: it matches words, not meanings. "
            "Try words that appear in a note."
        )
    out = []
    for i, h in enumerate(hits, 1):
        check = {
            True: "yes",
            False: "**no, the file was changed outside OMPA**",
            None: "not recorded",
        }[h["matches_audit"]]
        end = h["line_end"]
        lines = (
            f"lines {h['line_start']} to {end}"
            if end and end != h["line_start"]
            else f"line {h['line_start']}"
        )
        out.append(
            f"**{i}. `{h['path']}`, {lines}** ({h['match_type']} match)\n\n"
            f"{_quote(h['cited_text'] or h['text'])}\n\n"
            f"note date {h['note_date']} · recorded {h['recorded_at'][:19]}Z by `{h['author']}` · "
            f"sha256 `{h['sha256'][:16]}...` · matches the audit log: {check}"
        )
    return session, "\n\n".join(out)


# ---------------------------------------------------------------------------
# 2. Facts over time
# ---------------------------------------------------------------------------


def _facts_text(ao, entity: str, as_of: str) -> str:
    found = ao.kg_query(entity, as_of=as_of or None)
    if not found:
        return f"No facts about {_code(entity)}" + (f" as of {as_of}." if as_of else ".")
    lines = [
        "- "
        + _code(f"{t.subject} --{t.predicate}--> {t.object}")
        + f" (from {t.valid_from or 'unknown'}"
        + (f" to {t.valid_to})" if t.valid_to else ", current)")
        for t in found
    ]
    return (f"As of {as_of}:\n\n" if as_of else "Now:\n\n") + "\n".join(lines)


@handler
def sample_facts(session):
    """Record the two owners of the worked example and show both answers."""
    session, ao = _open(session)
    if any(t.predicate == "owned_by" for t in ao.kg_query("Checkout")):
        lead = "The sample facts are already recorded."
    elif not _spend(session):
        return session, LIMIT
    else:
        demo.facts_over_time(ao)
        lead = "Recorded two facts: Sam Okafor owned Checkout from 2026-03-03, Leo Brandt from 2026-09-01."
    return (
        session,
        f"{lead}\n\n{_facts_text(ao, 'Checkout', '2026-06-01')}\n\n{_facts_text(ao, 'Checkout', '')}",
    )


@handler
def add_fact(session, subject, predicate, obj, valid_from, supersede):
    session, ao = _open(session)
    subject, predicate, obj, valid_from = (
        _clip(v, 80) for v in (subject, predicate, obj, valid_from)
    )
    if not (subject and predicate and obj):
        return session, "Fill in who or what, the relation and the value."
    if _bad_date(valid_from):
        return session, "Write the date as YYYY-MM-DD, for example 2026-03-03."
    if not _spend(session):
        return session, LIMIT
    try:
        ao.kg_add(subject, predicate, obj, valid_from=valid_from or None, supersede=_yes(supersede))
    except Exception as exc:
        return session, f"OMPA refused that fact: {_code(str(exc)[:200])}"
    fact = f"{subject} --{predicate}--> {obj}" + (f" from {valid_from}" if valid_from else "")
    return session, f"Recorded: {_code(fact)}"


@handler
def ask_fact(session, entity, as_of):
    session, ao = _open(session)
    entity, as_of = _clip(entity, 80), _clip(as_of, 10)
    if not entity:
        return session, "Type a name first."
    if _bad_date(as_of):
        return session, "Write the date as YYYY-MM-DD, or leave it empty for now."
    try:
        return session, _facts_text(ao, entity, as_of)
    except Exception as exc:
        return session, f"OMPA refused that question: {_code(str(exc)[:200])}"


# ---------------------------------------------------------------------------
# 3. Tamper check
# ---------------------------------------------------------------------------


def _audit_text(ao) -> str:
    s = demo.audit_state(ao)
    drift = ", ".join(f"`{p}`" for p in s["drift"]) or "none"
    seen = {True: "yes", False: "**no**", None: "note not found"}[s["search_matches_audit"]]
    return (
        f"Audit log intact (chain OK): {'yes' if s['chain_ok'] else 'NO'} ({s['entries']} entries)\n\n"
        f"Notes changed outside OMPA: {drift}\n\n"
        f"A search for the decision returns:\n\n{_quote(s['search_text'] or '(not found)')}\n\n"
        f"Matches the audit log: {seen}"
    )


@handler
def do_tamper(session):
    session, ao = _open(session)
    changed = demo.tamper(ao)
    lead = (
        f"Edited `{demo.TAMPERED_NOTE}` directly on disk. The decision now says the opposite."
        if changed
        else "The note is already edited (or was erased). Put it back or reset the sandbox."
    )
    return session, f"{lead}\n\n{_audit_text(ao)}"


@handler
def do_restore(session):
    session, ao = _open(session)
    lead = "Put the note back as OMPA wrote it." if demo.restore(ao) else "Nothing to put back."
    return session, f"{lead}\n\n{_audit_text(ao)}"


# ---------------------------------------------------------------------------
# 4. Forget
# ---------------------------------------------------------------------------


_PLAN_KEYS = ("redact", "delete", "rename", "scrub")


def _forget_plan(ao, name: str) -> dict:
    """What forget would change.  OMPA's dry run counts files only, so the facts that name the
    subject are counted from the graph too; otherwise a name known only from add_fact would
    read as "nothing matches" and never be erased."""
    plan = ao.forget(name, dry_run=True)[0]
    plan = {k: plan.get(k, 0) for k in _PLAN_KEYS}
    plan["facts"] = len(ao.kg.timeline(name))
    return plan


def _erase(ao, name: str, plan: dict) -> dict:
    """Erase *name*.  demo.forget_person skips a name no note mentions, so for a name known
    only from facts OMPA's forget is called directly (it removes the facts and writes a tombstone)."""
    if any(plan[k] for k in _PLAN_KEYS):
        g = demo.forget_person(ao, name)
    else:
        receipt = ao.forget(name)[0]
        verify = ao.audit_verify()["shared"]
        g = {
            "found_before": [],
            "found_after": [],
            "notes_after": {},
            "receipt": receipt,
            "chain_ok": bool(verify["ok"]),
            "entries": verify["entries"],
        }
    g["plan"] = plan
    g["facts_after"] = len(ao.kg.timeline(name))
    return g


@handler
def forget(session, name, really):
    session, ao = _open(session)
    name = _clip(name, 80)
    # OMPA matches whole words; a name without letters or digits has no words to match.
    if len(re.findall(r"[^\W_]", name)) < 3:
        return session, "Type the name to forget: at least three letters or digits."
    shown = _code(name)
    try:
        plan = _forget_plan(ao, name)
        if not any(plan.values()):
            return (
                session,
                f"Nothing in this vault matches {shown} as whole words. Nothing was changed.",
            )
        if not really:
            return session, (
                f"Dry run for {shown}: would redact {plan['redact']} note(s), delete {plan['delete']}, "
                f"rename {plan['rename']} and remove {plan['facts']} fact(s). Nothing was changed."
            )
        if not _spend(session):
            return session, LIMIT
        g = _erase(ao, name, plan)
    except Exception as exc:
        return session, f"OMPA refused: {_code(str(exc)[:200])}"
    notes = "\n\n".join(f"`{p}` now reads:\n\n{_quote(t)}" for p, t in g["notes_after"].items())
    return session, (
        f"Erased {shown}. Search results for the name: {len(g['found_after'])} "
        f"(before: {len(g['found_before'])}). Facts about it: {g['facts_after']} "
        f"(before: {plan['facts']}).\n\n{notes}\n\n"
        f"Audit log: tombstone at entry {g['receipt'].get('tombstone_seq')}, log intact: "
        f"{'yes' if g['chain_ok'] else 'NO'} ({g['entries']} entries). "
        "The tombstone records that an erasure happened, without holding the name."
    )


def forget_dry_run(session, name, request: gr.Request = None):
    return forget(session, name, False, *([request] if request is not None else []))


def forget_for_real(session, name, request: gr.Request = None):
    return forget(session, name, True, *([request] if request is not None else []))


# ---------------------------------------------------------------------------
# MCP tools.  Gradio lists each function given to gr.api as a tool, with the
# docstring as its description, so the docstrings are written for an agent
# that has never seen this page.  Gradio's MCP server keeps no session, so a
# sandbox is named by the id start_sandbox returns (see the module docstring).
# ---------------------------------------------------------------------------

_SID = re.compile(r"\A[0-9a-f]{32}\Z")
# Changes made by each MCP sandbox.  Kept in memory: a restart deletes every sandbox anyway.
_mcp_writes: dict[str, int] = {}
_box_locks: dict[str, threading.Lock] = {}  # one call at a time per sandbox

NO_SANDBOX = (
    "No live sandbox has that id. Sandboxes are deleted about 30 minutes after their last use, "
    "when the same caller starts more than 5, and all of them when the server restarts. "
    "Call start_sandbox for a new one."
)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _sid_path(sandbox_id: str | None) -> tuple[str, Path]:
    sid = (sandbox_id or "").strip().lower()
    if not _SID.match(sid):
        raise gr.Error("sandbox_id must be the 32-character id that start_sandbox returned.")
    path = BASE / f"{_ID}{sid}"
    if not path.is_dir() or path.is_symlink():
        _mcp_writes.pop(sid, None)
        raise gr.Error(NO_SANDBOX)
    return sid, path


def _in_sandbox(fn):
    """Run *fn(sid, ao, ...)* in the caller's sandbox, one call at a time per sandbox."""

    @functools.wraps(fn)
    def run(sandbox_id, *args, **kwargs):
        request = kwargs.pop("request", None)
        # Gradio appends the request after the tool's own arguments. No tool argument is a request.
        if args and isinstance(args[-1], gr.Request):
            request = args[-1]
            args = args[:-1]
        elif len(args) > n_user:
            args = args[:n_user]
        allowed, _owner_key = _call_allowed(request, allow_session=False)
        if not allowed:
            raise gr.Error(SLOW)
        sid, path = _sid_path(sandbox_id)
        with _box_locks.setdefault(sid, threading.Lock()):
            if not path.is_dir():
                raise gr.Error(NO_SANDBOX)
            os.utime(path)  # mark it as in use for the sweep
            return fn(sid, demo.open_vault(path), *args, **kwargs)

    # Gradio builds the tool's input schema from the signature: show sandbox_id, not (sid, ao).
    # The request is last so Gradio injects it and leaves it out of the tool schema.
    params = list(inspect.signature(fn).parameters.values())[2:]
    n_user = len(params)
    sandbox = inspect.Parameter(
        "sandbox_id", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=str
    )
    request_param = inspect.Parameter(
        "request",
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        default=None,
        annotation=gr.Request,
    )
    run.__signature__ = inspect.Signature(
        [sandbox, *params, request_param], return_annotation=str
    )
    run.__annotations__ = {
        "sandbox_id": str,
        **{k: v for k, v in fn.__annotations__.items() if k not in ("sid", "ao")},
        "request": gr.Request,
    }
    del run.__wrapped__
    return run


def _mcp_spend(sid: str) -> None:
    used = _mcp_writes.get(sid, 0)
    if used >= MAX_WRITES:
        raise gr.Error(
            f"This sandbox has used its {MAX_WRITES} changes. Call start_sandbox for a fresh one."
        )
    _mcp_writes[sid] = used + 1


def _left(sid: str) -> int:
    return MAX_WRITES - _mcp_writes.get(sid, 0)


def tool_start_sandbox(request: gr.Request = None) -> str:
    """Start a private, throwaway OMPA memory vault for this agent and return its sandbox_id. Call this first: every other tool needs the id. The vault starts with five sample memories about a made-up team (two decisions, an incident, a person and a customer's support case). Nobody else can see it. It is deleted about 30 minutes after its last use, or at once with delete_sandbox; one caller holds at most 5 sandboxes, and starting another removes that caller's oldest. It takes at most 20 changes and 600 characters per text. This is a public demo: do not store anything private.

    Returns:
        JSON with "sandbox_id", the sample notes, the limits and a few things to try.
    """
    allowed, owner = _call_allowed(request, allow_session=False)
    if not allowed:
        raise gr.Error(SLOW)
    try:
        session = _new_sandbox(owner, via="mcp")
    except Busy as exc:
        raise gr.Error(str(exc) or BUSY) from None
    path = Path(session["path"])
    sid = path.name[len(_ID) :]
    with _lock:  # tidy the tables of sandboxes that are gone; copy the keys before changing them
        for gone in [k for k in list(_mcp_writes) if not (BASE / f"{_ID}{k}").is_dir()]:
            _mcp_writes.pop(gone, None)
            _box_locks.pop(gone, None)
        _mcp_writes[sid] = 0
    notes = sorted(
        q.relative_to(path).as_posix() for q in path.rglob("*.md") if "/." not in q.as_posix()
    )
    return _json(
        {
            "sandbox_id": sid,
            "notes": notes,
            "limits": {
                "deleted_after_idle_minutes": SESSION_TTL // 60,
                "max_changes": MAX_WRITES,
                "max_text_characters": MAX_TEXT,
                "max_sandboxes_per_caller": PER_VISITOR or None,
            },
            "try": [
                f'search_memory with question "{demo.QUESTION}" (the answer cites a file and line)',
                'add_fact Checkout owned_by "Sam Okafor" from 2026-03-03, then Checkout owned_by '
                '"Leo Brandt" from 2026-09-01 with supersede, then query_facts Checkout as_of 2026-06-01',
                "simulate_tamper, then verify_audit (the edited note is reported)",
                f'forget "{demo.CUSTOMER}" with confirm false (dry run), then confirm true',
            ],
        }
    )


@_in_sandbox
def tool_remember(sid, ao, text: str) -> str:
    """Store a new memory (a short note) in the sandbox. It is saved as a Markdown note under work/notes/ and indexed, so search_memory finds it at once. Counts as one of the sandbox's 20 changes.

    Args:
        sandbox_id: The id that start_sandbox returned.
        text: The memory to store, as one line of at most 600 characters (longer text is cut).

    Returns:
        JSON with the note's path and the changes left.
    """
    text = _clip(text)
    if not text:
        raise gr.Error("text is empty.")
    _mcp_spend(sid)
    n = MAX_WRITES - _left(sid)
    result = ao.write(text, file_path=f"work/notes/agent-note-{n:02d}.md")
    rel = Path(result["path"]).relative_to(Path(ao.vault.vault_path)).as_posix()
    return _json({"stored_as": rel, "changes_left": _left(sid)})


@_in_sandbox
def tool_search_memory(sid, ao, question: str, limit: int = 3) -> str:
    """Search the sandbox's memories and return each hit with a citation: the file, the line numbers, the cited line, the note's date, who recorded it and when, a sha256 of the content, and whether the note still matches the audit log (false means it was edited outside OMPA). Keyword search (BM25): use words that appear in the notes.

    Args:
        sandbox_id: The id that start_sandbox returned.
        question: What to look for, for example "what did we decide about background jobs?".
        limit: How many hits to return, 1 to 10.

    Returns:
        JSON with "hits".
    """
    question = _clip(question)
    if not question:
        raise gr.Error("question is empty.")
    try:
        limit = max(1, min(10, int(limit)))
    except (TypeError, ValueError):
        limit = 3
    hits = demo.recall(ao, question, limit=limit)
    out = {"question": question, "hits": hits}
    if not hits:
        out["hint"] = (
            "No results. Search here matches words, not meanings. Try words that appear in a note."
        )
    return _json(out)


@_in_sandbox
def tool_add_fact(
    sid, ao, subject: str, predicate: str, value: str, valid_from: str = "", supersede: bool = False
) -> str:
    """Record a dated fact in the sandbox's knowledge graph, as subject, predicate, value (for example Checkout, owned_by, Leo Brandt, from 2026-09-01). With supersede true the new value closes the current one on valid_from instead of overwriting it, so query_facts with an earlier as_of still returns the old value. Counts as one of the sandbox's 20 changes.

    Args:
        sandbox_id: The id that start_sandbox returned.
        subject: Who or what the fact is about, for example "Checkout".
        predicate: The relation, for example "owned_by".
        value: The value, for example "Leo Brandt".
        valid_from: Optional date YYYY-MM-DD from which the fact holds.
        supersede: True if this value replaces the subject's current value for the same predicate.

    Returns:
        JSON with the recorded fact and the changes left.
    """
    subject, predicate, value, valid_from = (
        _clip(v, 80) for v in (subject, predicate, value, valid_from)
    )
    if not (subject and predicate and value):
        raise gr.Error("subject, predicate and value are all needed.")
    if _bad_date(valid_from):
        raise gr.Error("valid_from must be a date written YYYY-MM-DD, or empty.")
    _mcp_spend(sid)
    try:
        ao.kg_add(
            subject, predicate, value, valid_from=valid_from or None, supersede=_yes(supersede)
        )
    except Exception as exc:
        raise gr.Error(f"OMPA refused that fact: {str(exc)[:200]}") from None
    fact = {
        "subject": subject,
        "predicate": predicate,
        "object": value,
        "valid_from": valid_from or None,
    }
    return _json({"recorded": fact, "supersede": _yes(supersede), "changes_left": _left(sid)})


@_in_sandbox
def tool_query_facts(sid, ao, entity: str, as_of: str = "") -> str:
    """List the facts the sandbox's knowledge graph holds about a subject, either now or as they stood on a date. Each fact has valid_from and valid_to (null while it is current).

    Args:
        sandbox_id: The id that start_sandbox returned.
        entity: The subject to ask about, for example "Checkout".
        as_of: Optional date YYYY-MM-DD. Empty for the facts that hold now.

    Returns:
        JSON with "facts".
    """
    entity, as_of = _clip(entity, 80), _clip(as_of, 10)
    if not entity:
        raise gr.Error("entity is empty.")
    if _bad_date(as_of):
        raise gr.Error("as_of must be a date written YYYY-MM-DD, or empty.")
    try:
        found = ao.kg_query(entity, as_of=as_of or None)
    except Exception as exc:
        raise gr.Error(f"OMPA refused that question: {str(exc)[:200]}") from None
    facts = [
        {
            "subject": t.subject,
            "predicate": t.predicate,
            "object": t.object,
            "valid_from": t.valid_from,
            "valid_to": t.valid_to,
        }
        for t in found
    ]
    return _json({"entity": entity, "as_of": as_of or None, "facts": facts})


@_in_sandbox
def tool_verify_audit(sid, ao) -> str:
    """Check the sandbox's audit log: whether its hash chain is intact, how many entries it has, which notes were changed on disk outside OMPA, and whether a search for the sample decision still matches the log. Read-only.

    Args:
        sandbox_id: The id that start_sandbox returned.

    Returns:
        JSON with chain_ok, entries, changed_outside_ompa, and the sample search's text and match.
    """
    st = demo.audit_state(ao)
    return _json(
        {
            "chain_ok": st["chain_ok"],
            "entries": st["entries"],
            "changed_outside_ompa": st["drift"],
            "sample_decision_search_text": st["search_text"],
            "sample_decision_matches_audit": st["search_matches_audit"],
        }
    )


@_in_sandbox
def tool_simulate_tamper(sid, ao, undo: bool = False) -> str:
    """For the demo of OMPA's tamper check: edit the sample decision note (work/decisions/background-jobs.md) directly on disk, as a person or another program could, so it says the opposite. OMPA is not told. Then call verify_audit or search_memory to see the change reported. With undo true, put the note back as OMPA wrote it.

    Args:
        sandbox_id: The id that start_sandbox returned.
        undo: False to edit the note behind OMPA's back, true to put it back.

    Returns:
        JSON saying whether anything changed, and the audit state after.
    """
    undo = _yes(undo)
    changed = demo.restore(ao) if undo else demo.tamper(ao)
    st = demo.audit_state(ao)
    return _json(
        {
            "action": "restore" if undo else "tamper",
            "note": demo.TAMPERED_NOTE,
            "changed": bool(changed),
            "chain_ok": st["chain_ok"],
            "changed_outside_ompa": st["drift"],
            "sample_decision_matches_audit": st["search_matches_audit"],
        }
    )


@_in_sandbox
def tool_forget(sid, ao, name: str, confirm: bool = False) -> str:
    """Erase a person or other subject from the sandbox on request: notes that mention the name are redacted, notes about it are deleted, its facts are removed, and the audit log keeps a tombstone that records the erasure without the name. With confirm false (the default) it is a dry run that only reports what would change. Matches whole words. An erasure counts as one of the sandbox's 20 changes.

    Args:
        sandbox_id: The id that start_sandbox returned.
        name: The name to forget, at least three letters or digits, for example "Jordan Avery".
        confirm: False for a dry run, true to erase.

    Returns:
        JSON with the plan (dry run) or what was erased and what search finds afterwards.
    """
    name = _clip(name, 80)
    if len(re.findall(r"[^\W_]", name)) < 3:
        raise gr.Error("name needs at least three letters or digits.")
    try:
        plan = _forget_plan(ao, name)
        if not any(plan.values()):
            return _json({"name": name, "matched": False, "changed": False, "plan": plan})
        if not _yes(confirm):
            return _json({"name": name, "matched": True, "dry_run": True, "plan": plan})
        _mcp_spend(sid)
        g = _erase(ao, name, plan)
    except gr.Error:
        raise
    except Exception as exc:
        raise gr.Error(f"OMPA refused: {str(exc)[:200]}") from None
    return _json(
        {
            "name": name,
            "erased": True,
            "plan": g["plan"],
            "search_hits_before": len(g["found_before"]),
            "search_hits_after": len(g["found_after"]),
            "facts_before": plan["facts"],
            "facts_after": g["facts_after"],
            "notes_after": g["notes_after"],
            "tombstone_entry": g["receipt"].get("tombstone_seq"),
            "chain_ok": g["chain_ok"],
            "changes_left": _left(sid),
        }
    )


@_in_sandbox
def tool_read_vault(sid, ao) -> str:
    """Read every note in the sandbox as the Markdown files on disk (work/, org/ and brain/ folders), frontmatter included. Read-only.

    Args:
        sandbox_id: The id that start_sandbox returned.

    Returns:
        JSON with "notes", each with path and text.
    """
    root = Path(ao.vault.vault_path)
    notes = []
    for folder in ("work", "org", "brain"):
        base = root / folder
        for note in sorted(base.rglob("*.md")) if base.is_dir() else []:
            if note.is_symlink():
                continue
            notes.append(
                {
                    "path": note.relative_to(root).as_posix(),
                    "text": note.read_text(encoding="utf-8"),
                }
            )
    return _json({"notes": notes})


def tool_delete_sandbox(sandbox_id: str, request: gr.Request = None) -> str:
    """Delete a sandbox and everything in it now, instead of waiting for the 30-minute cleanup. The id stops working.

    Args:
        sandbox_id: The id that start_sandbox returned.

    Returns:
        JSON saying it was deleted.
    """
    allowed, _owner_key = _call_allowed(request, allow_session=False)
    if not allowed:
        raise gr.Error(SLOW)
    sid, path = _sid_path(sandbox_id)
    with _box_locks.setdefault(sid, threading.Lock()), _lock:
        _remove(path)
    _mcp_writes.pop(sid, None)
    _box_locks.pop(sid, None)
    return _json({"deleted": True})


# Python names carry tool_ so they cannot clash with the page's handlers (remember, forget, ...);
# the MCP tool names are without it.
MCP_TOOLS = (
    tool_start_sandbox,
    tool_remember,
    tool_search_memory,
    tool_add_fact,
    tool_query_facts,
    tool_verify_audit,
    tool_simulate_tamper,
    tool_forget,
    tool_read_vault,
    tool_delete_sandbox,
)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

INTRO = """
# OMPA demo: a memory an agent can write to, cite, check and erase

[OMPA](https://github.com/jmiaie/ompa) gives an AI agent a memory made of plain Markdown notes, a
graph of dated facts and an audit log. This page runs OMPA on a small sandbox so you can try the
four things below without installing anything. No model is called. Each numbered tab is one
example. On a narrow screen the tabs that do not fit are behind the button at the end of the tab row.

**Your sandbox is private and temporary.** It starts with five sample memories about a made-up
team. Other visitors cannot see it. It is deleted about 30 minutes after you last use it, or at
once when you press Reset. This is a public demo server, so please do not type anything private.

**For agents:** this page is also an MCP server, where each agent gets its own sandbox.
See "Connect an agent" at the bottom of the page.
"""

OUTRO = (
    """
### What this demo does not show

"""
    + "\n".join(f"- {line}" for line in demo.LIMITS)
    + """

### Connect an agent (MCP)

This page is also an MCP server, at `https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/` (streamable
HTTP). An agent calls `start_sandbox` first and passes the `sandbox_id` it gets to the other tools:
`remember`, `search_memory`, `add_fact`, `query_facts`, `verify_audit`, `simulate_tamper`,
`forget`, `read_vault` and `delete_sandbox` (on the Space their names start with `ompa_demo_`).
Each sandbox is private to whoever holds its id and has the same limits as yours. For Claude Code:

```bash
claude mcp add --transport http ompa-demo https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/
```

The free Space sleeps when nobody has used it for a while, so the first call after that can take
a minute while it wakes. A restart deletes every sandbox.

### Run it yourself

```bash
uvx ompa@latest demo                                           # the same four examples in your terminal
claude mcp add ompa --env OMPA_VAULT_PATH=$HOME/ompa-vault -- uvx --from ompa@latest ompa-mcp   # give it to an agent
```

Source for this page: [`space/app.py`](https://github.com/jmiaie/ompa/blob/main/space/app.py). MIT licensed.
The sample memories are invented and were written for this demo.
"""
)


def build() -> gr.Blocks:
    # Buttons are not offered as API endpoints.  OMPA_DEMO_API=undocumented opens them for a local test.
    quiet = {
        "api_visibility": os.environ.get("OMPA_DEMO_API", "private"),
        "concurrency_limit": 2,
    }
    # delete_cache=(frequency, age) in seconds: sweep every 5 minutes, drop files older than a session.
    with gr.Blocks(
        title="OMPA demo",
        analytics_enabled=False,
        delete_cache=(SWEEP_EVERY, SESSION_TTL),
    ) as page:
        session = gr.State(None, time_to_live=SESSION_TTL, delete_callback=_drop)
        # The agent tools.  They are the only public endpoints, so they are the MCP server's only tools.
        # The buttons' endpoints are private (not listed), but a client that copies what the page
        # sends can still call them, as with any Gradio page; they get the same limits.
        # Registered before the buttons so they get the plain endpoint names (remember, not remember_1).
        # Gradio names each tool after the function's __name__, so tool_remember is listed as remember.
        for fn in MCP_TOOLS:
            fn.__name__ = name = fn.__name__.removeprefix("tool_")
            gr.api(fn, api_name=name)
        gr.Markdown(INTRO)
        with gr.Tabs():
            with gr.Tab("1. Remember and recall"):
                gr.Markdown(
                    demo.EXAMPLES[0][2] + " Here the first session already happened: ask about it."
                )
                question = gr.Textbox(
                    label="Ask the memory", value=demo.QUESTION, max_length=MAX_TEXT
                )
                ask_btn = gr.Button("Search", variant="primary")
                answer = gr.Markdown()
                note = gr.Textbox(
                    label="Or add a memory of your own, then search for it",
                    value="We chose weekly releases on Tuesdays.",
                    max_length=MAX_TEXT,
                )
                note_btn = gr.Button("Remember this")
                note_out = gr.Markdown()
                gr.Markdown("**What to notice:** " + demo.EXAMPLES[0][3])
            with gr.Tab("2. Facts over time"):
                gr.Markdown(demo.EXAMPLES[1][2])
                sample_btn = gr.Button("Record the two sample facts and ask", variant="primary")
                fact_answer = gr.Markdown()
                gr.Markdown("**What to notice:** " + demo.EXAMPLES[1][3])
                with gr.Accordion("Add a fact of your own", open=False):
                    with gr.Row():
                        subject = gr.Textbox(label="Who or what", value="Search", max_length=80)
                        predicate = gr.Textbox(label="Relation", value="owned_by", max_length=80)
                        obj = gr.Textbox(label="Value", value="Dana Whitfield", max_length=80)
                        valid_from = gr.Textbox(
                            label="From (YYYY-MM-DD)", value="2026-03-03", max_length=10
                        )
                    supersede = gr.Checkbox(label="This replaces the current value", value=False)
                    fact_btn = gr.Button("Add fact")
                    fact_out = gr.Markdown()
                    with gr.Row():
                        entity = gr.Textbox(label="Ask about", value="Search", max_length=80)
                        as_of = gr.Textbox(
                            label="As of (YYYY-MM-DD, empty for now)", value="", max_length=10
                        )
                    fact_ask = gr.Button("Ask")
                    fact_own = gr.Markdown()
            with gr.Tab("3. Tamper check"):
                gr.Markdown(
                    "The button edits the decision note directly on disk, the way a person or another "
                    "program could, and reverses what it says. OMPA is not told."
                )
                with gr.Row():
                    tamper_btn = gr.Button("Edit the note behind OMPA's back", variant="primary")
                    restore_btn = gr.Button("Put it back")
                tamper_out = gr.Markdown()
                gr.Markdown("**What to notice:** " + demo.EXAMPLES[2][3])
            with gr.Tab("4. Forget"):
                gr.Markdown(demo.EXAMPLES[3][2] + " Try the dry run first.")
                name = gr.Textbox(label="Name to forget", value=demo.CUSTOMER, max_length=80)
                with gr.Row():
                    dry_btn = gr.Button("Dry run")
                    forget_btn = gr.Button("Forget", variant="stop")
                forget_out = gr.Markdown()
                gr.Markdown("**What to notice:** " + demo.EXAMPLES[3][3])
            with gr.Tab("The vault"):
                gr.Markdown(
                    "The notes in your sandbox, as the files on disk. This is all OMPA stores as text."
                )
                with gr.Row():
                    view_btn = gr.Button("Show the notes")
                    reset_btn = gr.Button("Reset my sandbox")
                reset_out = gr.Markdown()
                vault_out = gr.Markdown()
        gr.Markdown(OUTRO)

        ask_btn.click(search, [session, question], [session, answer], **quiet)
        question.submit(search, [session, question], [session, answer], **quiet)
        note_btn.click(remember, [session, note], [session, note_out], **quiet)
        sample_btn.click(sample_facts, [session], [session, fact_answer], **quiet)
        fact_btn.click(
            add_fact,
            [session, subject, predicate, obj, valid_from, supersede],
            [session, fact_out],
            **quiet,
        )
        fact_ask.click(ask_fact, [session, entity, as_of], [session, fact_own], **quiet)
        tamper_btn.click(do_tamper, [session], [session, tamper_out], **quiet)
        restore_btn.click(do_restore, [session], [session, tamper_out], **quiet)
        dry_btn.click(forget_dry_run, [session, name], [session, forget_out], **quiet)
        forget_btn.click(forget_for_real, [session, name], [session, forget_out], **quiet)
        view_btn.click(vault_view, [session], [session, vault_out], **quiet)
        reset_btn.click(reset, [session], [session, reset_out, vault_out], **quiet)
    page.queue(max_size=32, default_concurrency_limit=2)
    return page


_sweep(everything=True)  # a restarted server starts with no sandboxes left over
threading.Thread(target=_sweep_forever, daemon=True, name="sandbox-sweep").start()
app = build()

def _mcp_loopback_join(request) -> bool:
    """True for Gradio's own MCP hop: ``queue/join`` from loopback with ``x-gradio-user: mcp``.

    The MCP server already counted the call on ``/mcp``. It then posts ``queue/join``
    to itself, copying the visitor's ``X-Forwarded-For`` and setting ``x-gradio-user``.
    Counting that hop again halved the agent's HTTP budget. The header is trusted
    only from a loopback socket peer, so a visitor cannot send it to skip the limit.
    """
    addr = _parse_ip(_client_host(request) or "")
    if addr is None or not addr.is_loopback:
        return False
    return _header_map(request).get("x-gradio-user", "").strip().lower() == "mcp"


def _http_limited(path: str, method: str, request=None) -> bool:
    """Routes that are not queued, or that admit work into the queue, so one script can fill them.

    A ``queue/join`` from Gradio's MCP client on loopback (see :func:`_mcp_loopback_join`)
    is the same tool call already counted on ``/mcp``, so it is not counted again.
    """
    if method.upper() != "POST":
        return False
    path = path.rstrip("/") or "/"
    if path.endswith("/queue/join") and request is not None and _mcp_loopback_join(request):
        return False
    if path.endswith("/upload") or path.endswith("/queue/join") or path.endswith("/mcp"):
        return True
    return "/mcp/" in path or "/call/" in path


def _install_http_limits(fastapi_app):
    """Rate-limit upload, queue admission and MCP before a request is queued."""
    if getattr(fastapi_app.state, "ompa_http_limited", False):
        return fastapi_app
    fastapi_app.state.ompa_http_limited = True
    from starlette.responses import JSONResponse

    @fastapi_app.middleware("http")
    async def ompa_demo_http_limit(request, call_next):
        if _http_limited(request.url.path, request.method, request):
            owner = _owner(request, allow_session=False)
            keys = _limit_keys(request, owner, allow_session=False)
            if not keys:
                host = _client_host(request)
                if host:
                    keys = ["peer:" + host]
            if not _admit(_http_hits, HTTP_LIMIT, CALL_WINDOW, keys):
                return JSONResponse({"error": SLOW}, status_code=429)
        return await call_next(request)

    return fastapi_app


def _launch_guarded(*args, **kwargs):
    """The Space's launch: no server rendering, MCP on, and uploads of at most one byte.

    Hugging Face may call ``launch`` itself. These three are set here so a caller
    that omits them does not reopen the upload endpoint or the blank SSR page.
    """
    kwargs["ssr_mode"] = False
    kwargs["mcp_server"] = True
    kwargs["max_file_size"] = MAX_UPLOAD
    original = gr.routes.App.create_app

    def create_app(*a, **kw):
        fastapi_app = original(*a, **kw)
        return _install_http_limits(fastapi_app)

    gr.routes.App.create_app = create_app
    try:
        return gr.Blocks.launch(app, *args, **kwargs)
    finally:
        gr.routes.App.create_app = original


app.launch = _launch_guarded

if __name__ == "__main__":
    # A Space turns Gradio's server-side rendering on.  With it this page came up blank on the
    # Space (Gradio 6.33.0), so the page is rendered in the browser instead.
    # mcp_server=True serves the gr.api functions above as MCP tools at /gradio_api/mcp/.
    # max_file_size is applied by _launch_guarded; the call keeps the two flags visible here.
    app.launch(ssr_mode=False, mcp_server=True)

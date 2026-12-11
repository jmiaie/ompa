"""
``ompa demo``: a throwaway vault and four worked examples.

The demo plays an agent that works with a made-up team over two sessions. In
the first session it writes five memories. Then it shows four things OMPA does
with them, each through the public API (``write``, ``search``, ``kg_add``,
``kg_query``, ``audit_verify``, ``forget``), so the output is what the CLI and
the MCP tools return for the same calls. No network, no model.

Everything is written inside one folder the demo creates (``./ompa-demo``
unless told otherwise). It never touches another vault.

The people, the company and every event in ``MEMORIES`` are invented. The text
was written for this demo and is covered by the repository's MIT license.

The examples are plain functions that return data, so the terminal demo, the
hosted demo in ``space/`` and the tests all run the same steps.
"""

from __future__ import annotations

import re
import shlex
import shutil
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "MARKER",
    "DEFAULT_DIR",
    "AGENT",
    "Memory",
    "MEMORIES",
    "EXAMPLES",
    "LIMITS",
    "QUESTION",
    "CUSTOMER",
    "TAMPERED_NOTE",
    "prepare",
    "open_vault",
    "seed",
    "recall",
    "facts_over_time",
    "tamper",
    "restore",
    "audit_state",
    "tamper_check",
    "forget_person",
    "run_cli",
]

MARKER = ".ompa-demo"
DEFAULT_DIR = "ompa-demo"
AGENT = "demo-agent"

QUESTION = "what did we decide about background jobs?"
CUSTOMER = "Jordan Avery"
TAMPERED_NOTE = "work/decisions/background-jobs.md"
_ORIGINAL = "in Postgres instead of a separate queue server"
_TAMPERED = "in a separate queue server instead of Postgres"


@dataclass(frozen=True)
class Memory:
    path: str
    text: str
    date: str
    tags: tuple[str, ...] = ()


# What the agent writes in its first session.
MEMORIES: tuple[Memory, ...] = (
    Memory(
        "work/decisions/background-jobs.md",
        "We decided to run background jobs in Postgres instead of a separate queue server. "
        "The queue server lost jobs twice during restarts, and a job should commit in the same "
        "transaction as the booking it belongs to.",
        "2026-03-02",
        ("decision", "architecture"),
    ),
    Memory(
        "work/decisions/friday-deploys.md",
        "We agreed not to deploy after 16:00 on a Friday unless the deploy fixes an outage.",
        "2026-03-09",
        ("decision", "release"),
    ),
    Memory(
        "work/incidents/checkout-outage.md",
        "Checkout was down for 52 minutes on 14 February because the payment provider secret "
        "had expired. It was fixed by rotating the secret. Expiry dates are now on the shared "
        "calendar.",
        "2026-02-14",
        ("incident", "payments"),
    ),
    Memory(
        "org/people/dana-whitfield.md",
        "Dana Whitfield prefers a written proposal before any meeting about pricing.",
        "2026-03-03",
        ("preference",),
    ),
    Memory(
        "work/support/double-charge.md",
        f"Customer {CUSTOMER} was charged twice for one booking on 14 February. The refund went "
        f"out the same day. {CUSTOMER} then asked us to delete their data.",
        "2026-02-16",
        ("support",),
    ),
)

# key, title, what it shows, what to notice
EXAMPLES: tuple[tuple[str, str, str, str], ...] = (
    (
        "recall",
        "Remember a decision now, find it in a later session, with a citation",
        "Session one wrote the decision. A new session asks about it and gets the note, the line "
        "and a fingerprint of the file.",
        "The answer is the stored text, word for word, with the file and line it is on. "
        "'recorded' and 'by' come from the audit log. No model wrote or summarized anything.",
    ),
    (
        "facts",
        "Keep facts that change over time",
        "Who owns checkout changed in September. The graph keeps both answers with their dates.",
        "A new value closes the old one instead of overwriting it, so 'who owned this in June?' "
        "still has an answer.",
    ),
    (
        "tamper",
        "Notice when a memory was changed behind the agent's back",
        "The demo edits a note directly on disk, the way a person or another program could, and "
        "reverses what the decision says.",
        "The audit log holds a fingerprint of every note OMPA wrote, not its text. It can tell "
        "you that a note changed, not what it said before. The chain check stays OK because the "
        "log itself was not touched; the changed note is reported as drift.",
    ),
    (
        "forget",
        "Forget a person on request",
        f"The customer {CUSTOMER} asked for their data to be deleted.",
        "Mentions are replaced with [REDACTED], search no longer finds the name, and the audit "
        "log keeps a tombstone that proves the erasure without holding the name.",
    ),
)

# What the demo does not show.  Printed at the end and repeated in the guide.
LIMITS: tuple[str, ...] = (
    "Search in this demo is keyword search (BM25). It matches words, not meanings. The optional "
    "semantic extras add local embeddings on top.",
    "OMPA stores what it is given. Deciding what is worth remembering is the agent's job.",
    "The audit log detects changes; it does not prevent them. Someone who can rewrite the whole "
    "log can hide a change unless you sign the log or keep a copy of its head somewhere else. "
    "See docs/AUDIT.md.",
    "Forget removes the names you give it from this vault. It does not reach backups, other "
    "copies, or spellings you did not list.",
    "Five short notes show how OMPA behaves. They say nothing about recall on your own data; "
    "the benchmark numbers and their caveats are in the README.",
)


# ---------------------------------------------------------------------------
# Folder and vault
# ---------------------------------------------------------------------------


def prepare(target: str | Path = DEFAULT_DIR) -> tuple[Path, bool]:
    """Create an empty demo folder.  Returns ``(folder, created)``.

    A folder made by an earlier run (it holds the marker file) is emptied and
    rebuilt, because the examples change the vault and must start from the
    same state.  Any other non-empty folder is refused, so the demo cannot
    delete or write into a directory it does not own.
    """
    target = Path(target).expanduser()
    marker = target / MARKER
    created = not marker.exists()
    if target.exists() and created and (not target.is_dir() or any(target.iterdir())):
        raise FileExistsError(
            f"{target} exists and was not made by 'ompa demo'. "
            "Pick another folder with --dir, or remove it."
        )
    if not created:
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    marker.write_text("Made by `ompa demo`. Safe to delete this folder.\n", encoding="utf-8")
    return target, created


def open_vault(path: str | Path, agent: str = AGENT):
    """Open the demo vault: keyword search only, audit log on."""
    from ompa import Ompa

    # An absolute path, so that every index key has one spelling whatever the caller passed.
    return Ompa(
        vault_path=str(Path(path).expanduser().resolve()),
        agent_name=agent,
        enable_semantic=False,
        audit=True,
        principal=agent,
        index_refresh_interval=0,
    )


def _rel(ao, path: str | Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(ao.vault.vault_path).resolve()).as_posix()
    except ValueError:
        return str(path)


def _body(text: str) -> str:
    """Note text without its frontmatter block, as one line."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    return " ".join(text.split())


def seed(ao) -> list[str]:
    """Session one: write ``MEMORIES``.  Returns the note paths, relative to the vault."""
    written = []
    for m in MEMORIES:
        result = ao.write(m.text, file_path=m.path, tags=list(m.tags), date=m.date)
        written.append(_rel(ao, result["path"]))
    return written


# ---------------------------------------------------------------------------
# The four examples
# ---------------------------------------------------------------------------


def recall(ao, question: str = QUESTION, limit: int = 3) -> list[dict[str, Any]]:
    """Search and return each hit with its citation and the line the citation points at."""
    hits = []
    for r in ao.search(question, limit=limit):
        cite = r.citation or {}
        cited = ""
        start, end = cite.get("line_start"), cite.get("line_end")
        if start:
            try:
                lines = Path(r.path).read_text(encoding="utf-8").splitlines()
                cited = " ".join(lines[start - 1 : (end or start)]).strip()
            except OSError:
                cited = ""
        hits.append(
            {
                "path": _rel(ao, r.path),
                "match_type": r.match_type,
                "score": float(r.score),
                "text": _body(r.content_excerpt),
                "line_start": start,
                "line_end": end,
                "cited_text": cited,
                "sha256": cite.get("content_sha256") or "",
                "recorded_at": cite.get("recorded_at") or "",
                "author": cite.get("author") or "",
                "note_date": cite.get("valid_from") or "",
                "matches_audit": cite.get("matches_audit"),
            }
        )
    return hits


def _fact(t) -> dict[str, Any]:
    return {
        "subject": t.subject,
        "predicate": t.predicate,
        "object": t.object,
        "valid_from": t.valid_from,
        "valid_to": t.valid_to,
    }


def facts_over_time(
    ao,
    entity: str = "Checkout",
    predicate: str = "owned_by",
    first: tuple[str, str] = ("Sam Okafor", "2026-03-03"),
    second: tuple[str, str] = ("Leo Brandt", "2026-09-01"),
    as_of: str = "2026-06-01",
) -> dict[str, Any]:
    """Record a fact, replace it later, and ask what was true on a date in between."""
    ao.kg_add(entity, predicate, first[0], valid_from=first[1])
    ao.kg_add(entity, predicate, second[0], valid_from=second[1], supersede=True)

    def owned(found) -> list[dict[str, Any]]:
        return [_fact(t) for t in found if t.predicate == predicate]

    return {
        "entity": entity,
        "predicate": predicate,
        "as_of": as_of,
        "then": owned(ao.kg_query(entity, as_of=as_of)),
        "now": owned(ao.kg_query(entity)),
    }


def tamper(ao, note: str = TAMPERED_NOTE) -> bool:
    """Reverse the decision in *note* by editing the file directly, outside OMPA.

    Returns False (and changes nothing) when the note no longer holds the
    sentence this example edits, for instance because it was already edited.
    """
    path = Path(ao.vault.vault_path) / note
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if _ORIGINAL not in text:
        return False
    path.write_text(text.replace(_ORIGINAL, _TAMPERED), encoding="utf-8")
    return True


def restore(ao, note: str = TAMPERED_NOTE) -> bool:
    """Undo :func:`tamper` and rebuild the search index, so search shows the stored text again."""
    path = Path(ao.vault.vault_path) / note
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if _TAMPERED not in text:
        return False
    path.write_text(text.replace(_TAMPERED, _ORIGINAL), encoding="utf-8")
    ao.rebuild_index()
    return True


def audit_state(ao, note: str = TAMPERED_NOTE, question: str = QUESTION) -> dict[str, Any]:
    """What the audit log and a search say about *note* right now."""
    report = ao.audit_verify()["shared"]
    hit = next((h for h in recall(ao, question) if h["path"] == note), None)
    return {
        "chain_ok": bool(report["ok"]),
        "entries": report["entries"],
        "drift": report["drift"]["changed_outside_audit"],
        "search_text": hit["text"] if hit else "",
        "search_matches_audit": hit["matches_audit"] if hit else None,
    }


def tamper_check(ao, note: str = TAMPERED_NOTE, question: str = QUESTION) -> dict[str, Any]:
    """Edit a note on disk behind OMPA's back, show what the audit log reports, then undo it."""
    before = audit_state(ao, note, question)
    if not tamper(ao, note):
        raise ValueError(f"{note} does not hold the sentence this example edits")
    try:
        during = audit_state(ao, note, question)
    finally:
        restore(ao, note)
    after = audit_state(ao, note, question)
    return {
        "note": note,
        "original": _ORIGINAL,
        "tampered": _TAMPERED,
        "chain_ok": during["chain_ok"],
        "entries": during["entries"],
        "drift_before": before["drift"],
        "drift_during": during["drift"],
        "drift_after": after["drift"],
        "search_text": during["search_text"],
        "search_matches_audit": during["search_matches_audit"],
    }


def forget_person(ao, subject: str = CUSTOMER) -> dict[str, Any]:
    """Dry run, erase, then show what search, the note and the audit log say afterwards."""
    found_before = list(dict.fromkeys(h["path"] for h in recall(ao, subject)))
    plan = ao.forget(subject, dry_run=True)[0]
    receipt = ao.forget(subject)[0]
    found_after = list(dict.fromkeys(h["path"] for h in recall(ao, subject)))
    notes_after = {
        p: _body((Path(ao.vault.vault_path) / p).read_text(encoding="utf-8"))
        for p in found_before
        if (Path(ao.vault.vault_path) / p).exists()
    }
    verify = ao.audit_verify()["shared"]
    return {
        "subject": subject,
        "found_before": found_before,
        "plan": {k: plan.get(k, 0) for k in ("delete", "redact", "rename", "scrub")},
        "receipt": {
            k: receipt.get(k)
            for k in ("tombstone_seq", "redact", "delete", "facts_deleted", "entities_deleted")
        },
        "found_after": found_after,
        "notes_after": notes_after,
        "chain_ok": bool(verify["ok"]),
        "entries": verify["entries"],
        "drift": verify["drift"]["changed_outside_audit"],
    }


# ---------------------------------------------------------------------------
# Text output
# ---------------------------------------------------------------------------


def cli_name() -> str:
    """How the reader can call OMPA again: the installed command, or uvx when it is not on PATH."""
    return "ompa" if shutil.which("ompa") else "uvx ompa"


def _q(text: str | Path) -> str:
    """Quote for a command line the reader may paste into bash, zsh, PowerShell or cmd."""
    text = str(text)
    if re.fullmatch(r"[A-Za-z0-9_./:~\\-]+", text):
        return text
    if not re.search(r'["$`!]', text):
        return f'"{text}"'
    return shlex.quote(text)


def _wrap(text: str, indent: str = "", width: int = 96) -> str:
    return "\n".join(
        textwrap.wrap(text, width=width, initial_indent=indent, subsequent_indent=indent)
    )


def run_cli(target: str | Path = DEFAULT_DIR, out=None) -> int:
    """The ``ompa demo`` command.  Returns the process exit status."""
    out = out or sys.stdout

    def say(text: str = "") -> None:
        print(text, file=out)

    def head(number: int) -> None:
        _, title, shows, _ = EXAMPLES[number - 1]
        line = f"{number}. {title}"
        say()
        say(line)
        say("=" * len(line))
        say(_wrap(shows))
        say()

    def notice(number: int) -> None:
        say()
        say(_wrap(f"What to notice: {EXAMPLES[number - 1][3]}"))

    try:
        folder, created = prepare(target)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    cli, vault = cli_name(), _q(folder)

    say("OMPA demo: a memory an agent can write to, cite, check and erase")
    say()
    say(f"{'Created' if created else 'Rebuilt'} {folder}/ (a vault of plain Markdown notes)")
    say("Nothing leaves your machine. No model is called. Delete the folder when you are done.")
    say()
    say("Session one: the agent writes five memories about a made-up team")
    say("=================================================================")
    ao = open_vault(folder)
    for m, path in zip(MEMORIES, seed(ao), strict=True):
        say(f"   {path}  ({m.date})")
        say(_wrap(m.text, "       "))
    ao.stop()

    # A new object stands in for a later session: nothing is carried over in memory.
    ao = open_vault(folder)

    head(1)
    say(f'   Question: "{QUESTION}"')
    say(f"   $ {cli} search {_q(QUESTION)} --vault-path {vault}")
    hits = recall(ao)
    if not hits:
        say("   (no results)")
    for i, h in enumerate(hits[:1], 1):
        say(f"   [{i}] {h['path']}, line {h['line_start']}   ({h['match_type']} match)")
        say(_wrap(h["cited_text"] or h["text"], "       "))
        say(
            f"       note date {h['note_date']}, recorded {h['recorded_at'][:19]}Z by {h['author']}"
        )
        say(f"       sha256 {h['sha256'][:16]}...  matches the audit log: {h['matches_audit']}")
    for i, h in enumerate(hits[1:], 2):
        say(f"   [{i}] {h['path']}, line {h['line_start']}")
    notice(1)

    head(2)
    facts = facts_over_time(ao)
    say('   ao.kg_add("Checkout", "owned_by", "Sam Okafor", valid_from="2026-03-03")')
    say(
        '   ao.kg_add("Checkout", "owned_by", "Leo Brandt", valid_from="2026-09-01", supersede=True)'
    )
    say()
    say(f"   $ {cli} kg-query Checkout --as-of {facts['as_of']} --vault-path {vault}")
    for f in facts["then"]:
        say(
            f"   {f['subject']} --{f['predicate']}--> {f['object']}"
            f"   (from {f['valid_from']} to {f['valid_to']})"
        )
    say(f"   $ {cli} kg-query Checkout --vault-path {vault}")
    for f in facts["now"]:
        say(f"   {f['subject']} --{f['predicate']}--> {f['object']}   (from {f['valid_from']})")
    notice(2)

    head(3)
    t = tamper_check(ao)
    say(f"   Edited {t['note']} on disk:")
    say(f'       "...{t["original"]}..."')
    say(f'    -> "...{t["tampered"]}..."')
    say()
    say(f"   $ {cli} audit verify --vault-path {vault}")
    say(f"   chain: {'OK' if t['chain_ok'] else 'FAILED'}, {t['entries']} entries")
    say(f"   drift: changed outside OMPA: {', '.join(t['drift_during']) or 'none'}")
    say()
    say("   The same search now carries a warning in its citation:")
    say(f"   matches the audit log: {t['search_matches_audit']}")
    say()
    say(f"   The demo put the note back. Drift now: {', '.join(t['drift_after']) or 'none'}")
    notice(3)

    head(4)
    say(f"   $ {cli} forget {_q(CUSTOMER)} --dry-run --vault-path {vault}")
    g = forget_person(ao)
    plan = g["plan"]
    say(
        f"   would redact {plan['redact']} note(s), delete {plan['delete']}, "
        f"rename {plan['rename']}"
    )
    say(f"   $ {cli} forget {_q(CUSTOMER)} --yes --vault-path {vault}")
    for path, text in g["notes_after"].items():
        say(f"   {path} now reads:")
        say(_wrap(text, "       "))
    say(f"   $ {cli} search {_q(CUSTOMER)} --vault-path {vault}")
    say(f"   {len(g['found_after'])} results (before: {len(g['found_before'])})")
    say(
        f"   audit log: tombstone at entry {g['receipt']['tombstone_seq']}, "
        f"chain {'OK' if g['chain_ok'] else 'FAILED'} with {g['entries']} entries"
    )
    notice(4)
    ao.stop()

    say()
    say("What this demo does not show")
    say("============================")
    for line in LIMITS:
        say("\n".join(textwrap.wrap(line, width=96, initial_indent="- ", subsequent_indent="  ")))
    say()
    say("Your turn")
    say("=========")
    say("Search the demo vault yourself:")
    say(f'   $ {cli} search "why was checkout down?" --vault-path {vault}')
    say("Write a memory of your own, then search for it:")
    say(
        f'   $ {cli} write-note "We chose weekly releases on Tuesdays." '
        f"--file-path work/decisions/release-day.md --vault-path {vault}"
    )
    say("See every change the audit log recorded:")
    say(f"   $ {cli} audit log --vault-path {vault}")
    say("Give this vault to your agent over MCP (Claude Code shown):")
    say(
        f"   $ claude mcp add ompa-demo --env OMPA_VAULT_PATH={_q(folder.resolve())} "
        "-- uvx --from ompa ompa-mcp"
    )
    say('   Then tell it: "Remember that Dana wants pricing changes in writing first."')
    say(
        '   In a new session ask: "What does Dana want before a pricing meeting, and where is that written?"'
    )
    return 0

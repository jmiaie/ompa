"""
OMPA browser demo (a Gradio app, written for a free Hugging Face Space).

Every visitor gets a private, throwaway vault seeded with the five sample
memories of ``ompa demo``. Nothing is shared between visitors:

* the vault folder name is a random id made on the server, never visitor input;
* a visitor's handle to it lives in their own browser session (``gr.State``),
  which Gradio keeps on the server, so a browser cannot supply another path;
* a sandbox is deleted about 30 minutes after its last use by a sweep that
  runs every few minutes, at once on Reset, and at startup.

The steps are the functions of ``ompa.demo``, so this page and the terminal
demo cannot drift apart. No model is called and nothing is sent anywhere.

Run it locally:  pip install "gradio==6.33.0" -r requirements.txt && python app.py
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from datetime import date
from pathlib import Path

import gradio as gr

from ompa import demo

# Limits that keep one visitor from filling the free tier's disk or CPU.
BASE = Path(os.environ.get("OMPA_DEMO_DIR", Path(tempfile.gettempdir()) / "ompa-space-sandboxes"))
SESSION_TTL = 30 * 60  # seconds a sandbox lives after its last use
SWEEP_EVERY = 5 * 60  # seconds between sweeps
MAX_SANDBOXES = 150  # beyond this an idle sandbox makes room; if none is idle, new visitors wait
BUSY_GRACE = 5 * 60  # a sandbox used this recently is never removed to make room
MAX_WRITES = 20  # notes, facts and erasures one sandbox may make
MAX_TEXT = 600  # characters per note or query
_ID = "sandbox-"
_lock = threading.Lock()

BUSY = "The demo is full right now: every sandbox is in use. Please try again in a few minutes."
LIMIT = f"This sandbox has reached its limit of {MAX_WRITES} changes. Use Reset (on the last tab) to start over."
EXPIRED = "*Your earlier sandbox had expired, so this is a fresh one.*\n\n"


class Busy(Exception):
    """Every sandbox slot is in recent use."""


# ---------------------------------------------------------------------------
# Sandboxes
# ---------------------------------------------------------------------------


def _remove(path: Path) -> None:
    """Delete one sandbox folder.  Only ever a direct child of BASE made by this app."""
    path = Path(path)
    if path.parent == BASE and path.name.startswith(_ID) and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)


def _boxes() -> list[Path]:
    """Sandbox folders, least recently used first."""
    if not BASE.exists():
        return []
    found = [
        p for p in BASE.iterdir() if p.is_dir() and not p.is_symlink() and p.name.startswith(_ID)
    ]
    return sorted(found, key=lambda p: p.stat().st_mtime)


def _sweep(everything: bool = False) -> None:
    """Remove sandboxes not used for SESSION_TTL seconds (or all of them)."""
    now = time.time()
    for p in _boxes():
        if everything or now - p.stat().st_mtime > SESSION_TTL:
            _remove(p)


def _sweep_forever() -> None:
    while True:
        time.sleep(SWEEP_EVERY)
        try:
            with _lock:
                _sweep()
        except OSError:
            pass


def _new_sandbox() -> dict:
    with _lock:
        BASE.mkdir(parents=True, exist_ok=True)
        _sweep()
        boxes = _boxes()
        if len(boxes) >= MAX_SANDBOXES:
            if time.time() - boxes[0].stat().st_mtime < BUSY_GRACE:
                raise Busy
            _remove(boxes[0])
        path = BASE / f"{_ID}{uuid.uuid4().hex}"
        demo.prepare(path)
        demo.seed(demo.open_vault(path))
    return {"path": str(path), "writes": 0, "fresh": False}


def _drop(session: dict | None) -> None:
    if session and session.get("path"):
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
        try:
            session, text = fn(session, *args)
        except Busy:
            return session, BUSY
        if session.get("fresh"):
            text = EXPIRED + text
        session["fresh"] = False
        return session, text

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
    if not value:
        return False
    try:
        return not (value.isascii() and len(value) == 10 and date.fromisoformat(value))
    except ValueError:
        return True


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


def reset(session):
    _drop(session)
    try:
        session = _new_sandbox()
    except Busy:
        return None, BUSY, ""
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
        ao.kg_add(subject, predicate, obj, valid_from=valid_from or None, supersede=bool(supersede))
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


@handler
def forget(session, name, really):
    session, ao = _open(session)
    name = _clip(name, 80)
    # OMPA matches whole words; a name without letters or digits has no words to match.
    if len(re.findall(r"[^\W_]", name)) < 3:
        return session, "Type the name to forget: at least three letters or digits."
    shown = _code(name)
    try:
        plan = ao.forget(name, dry_run=True)[0]
        touched = sum(plan.get(k, 0) for k in ("redact", "delete", "rename", "scrub"))
        if not touched:
            return (
                session,
                f"Nothing in this vault matches {shown} as whole words. Nothing was changed.",
            )
        if not really:
            return session, (
                f"Dry run for {shown}: would redact {plan['redact']} note(s), delete {plan['delete']} "
                f"and rename {plan['rename']}. Nothing was changed."
            )
        if not _spend(session):
            return session, LIMIT
        g = demo.forget_person(ao, name)
    except Exception as exc:
        return session, f"OMPA refused: {_code(str(exc)[:200])}"
    notes = "\n\n".join(f"`{p}` now reads:\n\n{_quote(t)}" for p, t in g["notes_after"].items())
    return session, (
        f"Erased {shown}. Search results for the name: {len(g['found_after'])} "
        f"(before: {len(g['found_before'])}).\n\n{notes}\n\n"
        f"Audit log: tombstone at entry {g['receipt'].get('tombstone_seq')}, log intact: "
        f"{'yes' if g['chain_ok'] else 'NO'} ({g['entries']} entries). "
        "The tombstone records that an erasure happened, without holding the name."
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
"""

OUTRO = (
    """
### What this demo does not show

"""
    + "\n".join(f"- {line}" for line in demo.LIMITS)
    + """

### Run it yourself

```bash
uvx --from git+https://github.com/jmiaie/ompa ompa demo        # the same four examples in your terminal
claude mcp add ompa --env OMPA_VAULT_PATH=$HOME/ompa-vault -- uvx --from ompa ompa-mcp   # give it to an agent
```

Source for this page: [`space/app.py`](https://github.com/jmiaie/ompa/blob/main/space/app.py). MIT licensed.
The sample memories are invented and were written for this demo.
"""
)


def build() -> gr.Blocks:
    # Buttons are not offered as API endpoints.  OMPA_DEMO_API=undocumented opens them for a local test.
    quiet = {"api_visibility": os.environ.get("OMPA_DEMO_API", "private")}
    with gr.Blocks(title="OMPA demo", analytics_enabled=False) as page:
        session = gr.State(None, time_to_live=SESSION_TTL, delete_callback=_drop)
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
        dry_btn.click(
            lambda s, n: forget(s, n, False), [session, name], [session, forget_out], **quiet
        )
        forget_btn.click(
            lambda s, n: forget(s, n, True), [session, name], [session, forget_out], **quiet
        )
        view_btn.click(vault_view, [session], [session, vault_out], **quiet)
        reset_btn.click(reset, [session], [session, reset_out, vault_out], **quiet)
    page.queue(max_size=32, default_concurrency_limit=2)
    return page


_sweep(everything=True)  # a restarted server starts with no sandboxes left over
threading.Thread(target=_sweep_forever, daemon=True, name="sandbox-sweep").start()
app = build()

if __name__ == "__main__":
    # A Space turns Gradio's server-side rendering on.  With it this page came up blank on the
    # Space (Gradio 6.33.0), so the page is rendered in the browser instead.
    app.launch(ssr_mode=False)

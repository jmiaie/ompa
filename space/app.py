"""
OMPA browser demo (a Gradio app, written for a free Hugging Face Space).

Every visitor gets a private, throwaway vault seeded with the five sample
memories of ``ompa demo``. Nothing is shared between visitors:

* the vault folder name is a random id made on the server, never visitor input;
* a visitor's handle to it lives in their own browser session (``gr.State``);
* the folder is deleted when the session state expires or the tab closes, and
  again by a sweep at startup and whenever a new sandbox is made.

The steps are the functions of ``ompa.demo``, so this page and the terminal
demo cannot drift apart. No model is called and nothing is sent anywhere.

Run it locally:  pip install -r requirements.txt && python app.py
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

import gradio as gr

from ompa import __version__, demo

# Limits that keep one visitor from filling the free tier's disk or CPU.
BASE = Path(os.environ.get("OMPA_DEMO_DIR", Path(tempfile.gettempdir()) / "ompa-space-sandboxes"))
SESSION_TTL = 30 * 60  # seconds a sandbox lives after its last use
MAX_SANDBOXES = 150  # oldest sandboxes are removed beyond this
MAX_WRITES = 20  # notes and facts one sandbox may add
MAX_TEXT = 600  # characters per note or query
_ID = "sandbox-"
_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Sandboxes
# ---------------------------------------------------------------------------


def _remove(path: Path) -> None:
    """Delete one sandbox folder.  Only ever a direct child of BASE made by this app."""
    path = Path(path)
    if path.parent == BASE and path.name.startswith(_ID):
        shutil.rmtree(path, ignore_errors=True)


def _sweep(everything: bool = False) -> None:
    """Remove expired sandboxes, and the oldest ones beyond MAX_SANDBOXES."""
    if not BASE.exists():
        return
    now = time.time()
    boxes = sorted(
        (p for p in BASE.iterdir() if p.is_dir() and p.name.startswith(_ID)),
        key=lambda p: p.stat().st_mtime,
    )
    keep = []
    for p in boxes:
        if everything or now - p.stat().st_mtime > SESSION_TTL:
            _remove(p)
        else:
            keep.append(p)
    for p in keep[: max(0, len(keep) - MAX_SANDBOXES)]:
        _remove(p)


def _new_sandbox() -> dict:
    with _lock:
        BASE.mkdir(parents=True, exist_ok=True)
        _sweep()
        path = BASE / f"{_ID}{uuid.uuid4().hex}"
        demo.prepare(path)
        ao = demo.open_vault(path)
        demo.seed(ao)
    return {"path": str(path), "writes": 0}


def _drop(session: dict | None) -> None:
    if session and session.get("path"):
        _remove(Path(session["path"]))


def _open(session: dict | None):
    """Return ``(session, vault)``, making a fresh sandbox if this one is gone."""
    if not session or not Path(session.get("path", "")).is_dir():
        session = _new_sandbox()
    path = Path(session["path"])
    os.utime(path)  # mark it as in use for the sweep
    return session, demo.open_vault(path)


def _clip(text: str | None) -> str:
    return " ".join((text or "").split())[:MAX_TEXT]


def _bad_date(value: str) -> bool:
    return bool(value) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)


def _quote(text: str) -> str:
    return "> " + text.replace("\n", " ")


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


def vault_view(session):
    session, ao = _open(session)
    root = Path(ao.vault.vault_path)
    parts = []
    for folder in ("work", "org", "brain"):
        for note in sorted((root / folder).rglob("*.md")) if (root / folder).exists() else []:
            rel = note.relative_to(root).as_posix()
            parts.append(f"**{rel}**\n\n```\n{note.read_text(encoding='utf-8').strip()}\n```")
    return session, "\n\n".join(parts) or "The vault is empty."


def reset(session):
    _drop(session)
    session = _new_sandbox()
    return (session, "A fresh sandbox with the five sample memories is ready.") + vault_view(
        session
    )[1:]


# ---------------------------------------------------------------------------
# 1. Remember and recall
# ---------------------------------------------------------------------------


def remember(session, text):
    session, ao = _open(session)
    text = _clip(text)
    if not text:
        return session, "Type something to remember first."
    if session["writes"] >= MAX_WRITES:
        return (
            session,
            f"This sandbox has reached its limit of {MAX_WRITES} additions. Use Reset to start over.",
        )
    session["writes"] += 1
    result = ao.write(text, file_path=f"work/notes/visitor-note-{session['writes']:02d}.md")
    rel = Path(result["path"]).relative_to(Path(ao.vault.vault_path)).as_posix()
    return session, f"Stored word for word as `{rel}`. Now search for it."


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
        out.append(
            f"**{i}. `{h['path']}`, line {h['line_start']}** ({h['match_type']} match)\n\n"
            f"{_quote(h['cited_text'] or h['text'])}\n\n"
            f"note date {h['note_date']} · recorded {h['recorded_at'][:19]}Z by `{h['author']}` · "
            f"sha256 `{h['sha256'][:16]}...` · matches the audit log: {check}"
        )
    return session, "\n\n".join(out)


# ---------------------------------------------------------------------------
# 2. Facts over time
# ---------------------------------------------------------------------------


def add_fact(session, subject, predicate, obj, valid_from, supersede):
    session, ao = _open(session)
    subject, predicate, obj, valid_from = (
        _clip(v)[:80] for v in (subject, predicate, obj, valid_from)
    )
    if not (subject and predicate and obj):
        return session, "Fill in who or what, the relation and the value."
    if _bad_date(valid_from):
        return session, "Write the date as YYYY-MM-DD, for example 2026-03-03."
    if session["writes"] >= MAX_WRITES:
        return (
            session,
            f"This sandbox has reached its limit of {MAX_WRITES} additions. Use Reset to start over.",
        )
    try:
        ao.kg_add(subject, predicate, obj, valid_from=valid_from or None, supersede=bool(supersede))
    except Exception as exc:  # a bad date, for example
        return session, f"OMPA refused that fact: {exc}"
    session["writes"] += 1
    return session, f"Recorded: {subject} --{predicate}--> {obj}" + (
        f" from {valid_from}" if valid_from else ""
    )


def ask_fact(session, entity, as_of):
    session, ao = _open(session)
    entity, as_of = _clip(entity)[:80], _clip(as_of)[:10]
    if not entity:
        return session, "Type a name first."
    if _bad_date(as_of):
        return session, "Write the date as YYYY-MM-DD, or leave it empty for now."
    try:
        found = ao.kg_query(entity, as_of=as_of or None)
    except Exception as exc:
        return session, f"OMPA refused that question: {exc}"
    if not found:
        return session, f"No facts about {entity}" + (f" as of {as_of}." if as_of else ".")
    lines = [
        f"- {t.subject} --{t.predicate}--> {t.object}  (from {t.valid_from or 'unknown'}"
        + (f" to {t.valid_to})" if t.valid_to else ", current)")
        for t in found
    ]
    return session, (f"As of {as_of}:\n\n" if as_of else "Now:\n\n") + "\n".join(lines)


# ---------------------------------------------------------------------------
# 3. Tamper check
# ---------------------------------------------------------------------------


def _audit_text(ao) -> str:
    s = demo.audit_state(ao)
    drift = ", ".join(f"`{p}`" for p in s["drift"]) or "none"
    seen = {True: "yes", False: "**no**", None: "note not found"}[s["search_matches_audit"]]
    return (
        f"Audit chain: {'OK' if s['chain_ok'] else 'FAILED'}, {s['entries']} entries\n\n"
        f"Changed outside OMPA: {drift}\n\n"
        f"A search for the decision returns:\n\n{_quote(s['search_text'] or '(not found)')}\n\n"
        f"Matches the audit log: {seen}"
    )


def do_tamper(session):
    session, ao = _open(session)
    changed = demo.tamper(ao)
    lead = (
        f"Edited `{demo.TAMPERED_NOTE}` directly on disk. The decision now says the opposite."
        if changed
        else "The note is already edited (or was erased). Put it back or reset the sandbox."
    )
    return session, f"{lead}\n\n{_audit_text(ao)}"


def do_restore(session):
    session, ao = _open(session)
    lead = "Put the note back as OMPA wrote it." if demo.restore(ao) else "Nothing to put back."
    return session, f"{lead}\n\n{_audit_text(ao)}"


# ---------------------------------------------------------------------------
# 4. Forget
# ---------------------------------------------------------------------------


def forget(session, name, really):
    session, ao = _open(session)
    name = _clip(name)[:80]
    if len(name) < 3:
        return session, "Type the name to forget (at least three characters)."
    try:
        if not really:
            plan = ao.forget(name, dry_run=True)[0]
            return session, (
                f"Dry run for **{name}**: would redact {plan['redact']} note(s), delete {plan['delete']} "
                f"and rename {plan['rename']}. Nothing was changed."
            )
        g = demo.forget_person(ao, name)
    except Exception as exc:
        return session, f"OMPA refused: {exc}"
    notes = "\n\n".join(f"`{p}` now reads:\n\n{_quote(t)}" for p, t in g["notes_after"].items())
    return session, (
        f"Erased **{name}**. Search results for the name: {len(g['found_after'])} "
        f"(before: {len(g['found_before'])}).\n\n{notes}\n\n"
        f"Audit log: tombstone at entry {g['receipt']['tombstone_seq']}, chain "
        f"{'OK' if g['chain_ok'] else 'FAILED'} with {g['entries']} entries. "
        "The tombstone proves the erasure without holding the name."
    )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

INTRO = f"""
# OMPA demo: a memory an agent can write to, cite, check and erase

[OMPA](https://github.com/jmiaie/ompa) gives an AI agent a memory made of plain Markdown notes, a
graph of dated facts and an audit log. This page runs OMPA {__version__} on a small sandbox so you
can try the four things below without installing anything. No model is called.

**Your sandbox is private and temporary.** It starts with five sample memories about a made-up
team. Other visitors cannot see it. It is deleted when you close the tab, or after 30 minutes
without use. This is a public demo server, so please do not type anything private.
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
                gr.Markdown(
                    demo.EXAMPLES[1][2]
                    + " Add the first owner, then the second with the box ticked, then ask."
                )
                with gr.Row():
                    subject = gr.Textbox(label="Who or what", value="Checkout", max_length=80)
                    predicate = gr.Textbox(label="Relation", value="owned_by", max_length=80)
                    obj = gr.Textbox(label="Value", value="Sam Okafor", max_length=80)
                    valid_from = gr.Textbox(
                        label="From (YYYY-MM-DD)", value="2026-03-03", max_length=10
                    )
                supersede = gr.Checkbox(label="This replaces the current value", value=False)
                fact_btn = gr.Button("Add fact")
                fact_out = gr.Markdown()
                gr.Markdown(
                    "Second fact to try: value `Leo Brandt`, from `2026-09-01`, with the box ticked."
                )
                with gr.Row():
                    entity = gr.Textbox(label="Ask about", value="Checkout", max_length=80)
                    as_of = gr.Textbox(
                        label="As of (YYYY-MM-DD, empty for now)", value="2026-06-01", max_length=10
                    )
                fact_ask = gr.Button("Ask", variant="primary")
                fact_answer = gr.Markdown()
                gr.Markdown("**What to notice:** " + demo.EXAMPLES[1][3])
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
        fact_btn.click(
            add_fact,
            [session, subject, predicate, obj, valid_from, supersede],
            [session, fact_out],
            **quiet,
        )
        fact_ask.click(ask_fact, [session, entity, as_of], [session, fact_answer], **quiet)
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
app = build()

if __name__ == "__main__":
    app.launch()

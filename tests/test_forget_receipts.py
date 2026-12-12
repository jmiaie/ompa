"""A forget dry run reports what the real run changes, and changes nothing.

Found by the 2026-12-11 MCP smoke test: ``ao_forget`` with the default dry run
returned file counts only (no ``facts_deleted`` or ``entities_deleted``), so a
subject known only from facts read as "nothing to erase" while the real run
deleted its facts; and both receipts said ``redact: 0`` for a note whose name
and text held the subject, because such a note is counted under ``rename``.
The dry run now counts with the same planning functions as the real run, and
``text_redacted`` counts every note whose text is redacted.
"""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from ompa import Ompa
from ompa import mcp_server as mcp
from ompa.governance import REDACTION

# Fields only an erasure can have: the tombstone and the commitment to the subject.
REAL_ONLY = {"tombstone_seq", "tombstone_hash", "subject_commitment", "nonce"}

FALCON_NOTE = "smoke-test/2026-12-11-falcon-deploy-window.md"


def _open(root: Path, **kw) -> Ompa:
    return Ompa(vault_path=root, enable_semantic=False, audit=True, principal="dpo", **kw)


def _build(root: Path) -> Ompa:
    """A vault where each test subject appears in one kind of place."""
    ao = _open(root)
    root = ao.vault.vault_path
    # in a note's file name and its text (the smoke test's note)
    ao.write("Project Falcon's staging deploy window is Thursday 3pm.", file_path=FALCON_NOTE)
    ao.kg_add("Project Falcon", "deploy_window", "Thursday 3pm", valid_from="2026-12-11")
    ao.kg_add("Project Falcon", "owner", "Platform team", valid_from="2026-12-11")
    # only in knowledge-graph facts
    ao.kg_add("smoke tester", "ran", "MCP smoke test", valid_from="2026-12-11")
    ao.kg_add("Release review", "attended_by", "smoke tester", valid_from="2026-12-11")
    # only under an alias, in a note's text
    ao.write("Zee Quince approved the invoice run.", file_path="work/active/invoices.md")
    # only in frontmatter (a value and a tag), not in the body; facts derived from its tags
    budget = root / "work/active/budget.md"
    budget.write_text(
        "---\nowner: Marrow Dunst\ntags:\n- marrow-dunst\n- finance\n---\n\n"
        "Quarterly budget figures.\n",
        encoding="utf-8",
    )
    ao.kg.populate_from_note(budget, root)
    # a note named after the subject, and a palace wing that names it
    ao.write("Notes on the analytical engine.", file_path="org/people/Ada Lovelace.md")
    ao.write("Met Ada Lovelace about the engine.", file_path="work/active/engine.md")
    ao.palace.create_wing("Engines", keywords=["ada lovelace", "babbage"])
    # mentions nothing below
    ao.write("Buy tea and oat milk.", file_path="brain/grocery.md")
    return ao


SUBJECTS = [
    pytest.param(["Project Falcon", "Falcon"], id="note-name-and-body"),
    pytest.param(["smoke tester"], id="facts-only"),
    pytest.param(["Zorblatt Quince", "Zee Quince"], id="alias"),
    pytest.param(["Marrow Dunst"], id="frontmatter"),
    pytest.param(["Ada Lovelace"], id="deleted-note-and-palace"),
    pytest.param(["Nobody Atall"], id="no-match"),
]


def _files(root: Path) -> dict[str, str]:
    """Every file under the vault, as a digest of its bytes.

    SQLite's ``-shm`` file is left out: it is the shared-memory index of the
    write-ahead log, rewritten by readers too, and holds no data.  So is an
    empty ``-wal`` file, which opening a database creates (an MCP call opens
    the vault afresh) and which holds nothing.
    """
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and not p.name.endswith("-shm")
        and not (p.name.endswith("-wal") and p.stat().st_size == 0)
    }


def _rows(db: Path) -> dict[str, list]:
    with sqlite3.connect(db) as conn:
        return {
            t: sorted(map(tuple, conn.execute(f"SELECT * FROM {t}")))  # nosec B608 - fixed names
            for t in ("triples", "entities")
        }


def _audit_rows(ao: Ompa) -> list:
    return [(e.seq, e.action, json.dumps(e.body), e.redacted) for e in ao.gov.audit.entries()]


def _comparable(receipt: dict) -> dict:
    return {k: v for k, v in receipt.items() if k not in REAL_ONLY and k != "dry_run"}


@pytest.mark.parametrize("subject", SUBJECTS)
def test_dry_run_receipt_equals_the_real_receipt(tmp_path, subject):
    ao = _build(tmp_path / "vault")
    root = ao.vault.vault_path
    kg_db = root / ".palace" / "knowledge_graph.sqlite3"
    files, rows, audit = _files(root), _rows(kg_db), _audit_rows(ao)

    [dry] = ao.forget(subject, dry_run=True)

    assert _files(root) == files  # no note, palace.json, index, KG or audit byte changed
    assert _rows(kg_db) == rows and _audit_rows(ao) == audit
    assert dry["dry_run"] is True and not REAL_ONLY & set(dry)

    [real] = ao.forget(subject)

    assert real["dry_run"] is False and set(real) >= REAL_ONLY
    assert _comparable(dry) == _comparable(real)


def test_the_smoke_test_receipts(tmp_path):
    """The two calls the smoke test made, over MCP, on the same vault."""
    root = tmp_path / "vault"
    _build(root).gov.audit.close()
    vp = str(root)

    falcon = {"subject": "Project Falcon", "aliases": ["Falcon"]}
    files = _files(root)
    [dry] = mcp.ao_forget(vault_path=vp, **falcon)["receipts"]
    assert _files(root) == files
    [real] = mcp.ao_forget(vault_path=vp, dry_run=False, **falcon)["receipts"]
    assert _comparable(dry) == _comparable(real)
    assert dry["rename"] == 1 and dry["redact"] == 0 and dry["text_redacted"] == 1
    assert dry["facts_deleted"] > 0 and dry["entities_deleted"] > 0
    renamed = root / "smoke-test/2026-12-11-REDACTED-deploy-window.md"
    assert f"{REDACTION}'s staging deploy window" in renamed.read_text(encoding="utf-8")

    [dry] = mcp.ao_forget(vault_path=vp, subject="smoke tester")["receipts"]
    [real] = mcp.ao_forget(vault_path=vp, subject="smoke tester", dry_run=False)["receipts"]
    assert _comparable(dry) == _comparable(real)
    # 1.3.0 reported all zeros here and the real run deleted the facts
    assert dry["facts_deleted"] == 2 and dry["entities_deleted"] == 1
    assert dry["delete"] == dry["redact"] == dry["rename"] == dry["text_redacted"] == 0


def test_dual_vault_dry_run_receipts_equal_the_real_ones(tmp_path):
    shared, personal = tmp_path / "shared", tmp_path / "personal"
    ao = Ompa(shared_vault_path=shared, personal_vault_path=personal, enable_semantic=False)
    ao.write("Review of Zorblatt Quince.", file_path="perf/brag/zorblatt quince.md", vault="shared")
    ao.import_to_personal("perf/brag/zorblatt quince.md")
    ao.write("Lunch with Zorblatt Quince.", file_path="brain/lunch.md", vault="personal")
    ao.kg_add("Zorblatt Quince", "works_on", "Billing", valid_from="2026-12-01")
    before = {root: _files(root) for root in (shared, personal)}

    dry = ao.forget("Zorblatt Quince", dry_run=True)

    assert {root: _files(root) for root in (shared, personal)} == before
    real = ao.forget("Zorblatt Quince")
    assert [_comparable(r) for r in dry] == [_comparable(r) for r in real]
    assert [r["vault"] for r in dry] == ["shared", "personal"]


# --- what each count means ------------------------------------------------------


def test_text_redacted_counts_notes_redacted_in_place_and_renamed(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.write("Kept: Zorblatt Quince signed off.", file_path="work/active/kept.md")
    ao.write("Moved: Zorblatt Quince's plan.", file_path="work/active/zorblatt quince plan.md")
    ao.write("Moved, text has no mention.", file_path="work/active/zorblatt quince misc.md")
    ao.write("Deleted.", file_path="org/people/Zorblatt Quince.md")

    [dry] = ao.forget("Zorblatt Quince", dry_run=True)
    [real] = ao.forget("Zorblatt Quince")

    for r in (dry, real):
        assert (r["delete"], r["redact"], r["rename"]) == (1, 1, 2)
        # kept.md and the plan note: the renamed note with no mention in its text is not counted
        assert r["text_redacted"] == 2
    root = ao.vault.vault_path
    plan = root / "work/active/REDACTED plan.md"
    assert f"Moved: {REDACTION}'s plan." in plan.read_text(encoding="utf-8")


def test_redact_counts_a_note_edited_in_place_only(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.write("Met Zorblatt Quince twice.", file_path="work/active/meeting.md")

    [receipt] = ao.forget("Zorblatt Quince")

    assert (receipt["redact"], receipt["text_redacted"], receipt["rename"]) == (1, 1, 0)


def test_redacted_entries_is_reported_by_the_dry_run(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.write("Met Zorblatt Quince.", file_path="work/active/meeting.md")
    ao.kg_add("Zorblatt Quince", "works_on", "Billing", valid_from="2026-12-01")

    [dry] = ao.forget("Zorblatt Quince", dry_run=True)
    [real] = ao.forget("Zorblatt Quince")

    assert dry["redacted_entries"] == real["redacted_entries"] > 0


def test_no_audit_log_no_redacted_entries(tmp_path):
    ao = Ompa(vault_path=tmp_path / "vault", enable_semantic=False)
    ao.write("Met Zorblatt Quince.", file_path="work/active/meeting.md")

    [dry] = ao.forget("Zorblatt Quince", dry_run=True)
    [real] = ao.forget("Zorblatt Quince")

    assert "redacted_entries" not in dry and "redacted_entries" not in real
    assert _comparable(dry) == _comparable(real)

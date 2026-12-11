"""`ompa demo`: the throwaway vault, the four worked examples and the command itself."""

import io
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ompa import demo
from ompa.cli import app
from ompa.demo import CUSTOMER, EXAMPLES, LIMITS, MARKER, MEMORIES, TAMPERED_NOTE


@pytest.fixture
def vault(tmp_path):
    folder, created = demo.prepare(tmp_path / "ompa-demo")
    assert created and (folder / MARKER).exists()
    ao = demo.open_vault(folder)
    written = demo.seed(ao)
    assert written == [m.path for m in MEMORIES]
    ao.stop()
    return demo.open_vault(folder)  # a later session


def test_demo_text_has_no_long_dashes():
    text = " ".join([m.text for m in MEMORIES] + [" ".join(e) for e in EXAMPLES] + list(LIMITS))
    assert not re.search("[–—]", text)


def test_recall_returns_the_decision_with_a_line_citation(vault):
    hits = demo.recall(vault)
    top = hits[0]
    assert top["path"] == "work/decisions/background-jobs.md"
    assert top["match_type"] == "keyword"
    assert top["cited_text"].startswith("We decided to run background jobs in Postgres")
    assert top["text"] == MEMORIES[0].text
    assert top["note_date"] == "2026-03-02" and top["author"] == demo.AGENT
    assert len(top["sha256"]) == 64 and top["matches_audit"] is True
    note = Path(vault.vault.vault_path) / top["path"]
    assert note.read_text(encoding="utf-8").splitlines()[top["line_start"] - 1] == MEMORIES[0].text


def test_facts_over_time_keeps_both_owners(vault):
    facts = demo.facts_over_time(vault)
    assert [(f["object"], f["valid_from"], f["valid_to"]) for f in facts["then"]] == [
        ("Sam Okafor", "2026-03-03", "2026-08-31")
    ]
    assert [(f["object"], f["valid_to"]) for f in facts["now"]] == [("Leo Brandt", None)]


def test_tamper_check_reports_drift_and_restores_the_note(vault):
    note = Path(vault.vault.vault_path) / TAMPERED_NOTE
    before = note.read_bytes()
    t = demo.tamper_check(vault)
    assert (
        t["drift_before"] == [] and t["drift_during"] == [TAMPERED_NOTE] and t["drift_after"] == []
    )
    assert t["chain_ok"] is True
    assert t["search_matches_audit"] is False and t["tampered"] in t["search_text"]
    assert note.read_bytes() == before
    top = demo.recall(vault)[0]
    assert top["path"] == TAMPERED_NOTE and top["matches_audit"] is True
    assert top["text"] == MEMORIES[0].text
    assert [h["path"] for h in demo.recall(vault)].count(TAMPERED_NOTE) == 1


def test_forget_person_redacts_and_keeps_a_verifiable_log(vault):
    g = demo.forget_person(vault)
    assert g["found_before"] == ["work/support/double-charge.md"]
    assert g["plan"]["redact"] == 1 and g["plan"]["delete"] == 0
    assert g["found_after"] == []
    text = g["notes_after"]["work/support/double-charge.md"]
    assert "[REDACTED]" in text and CUSTOMER not in text
    assert g["chain_ok"] is True and g["receipt"]["tombstone_seq"] and g["drift"] == []
    root = Path(vault.vault.vault_path)
    for path in root.rglob("*"):
        if path.is_file():
            assert CUSTOMER.encode() not in path.read_bytes(), path


def test_stated_keyword_limit_is_true_for_the_demo_vault(vault):
    assert "keyword search" in LIMITS[0]
    assert demo.recall(vault, "task scheduler") == []  # a paraphrase with none of the note's words
    assert demo.recall(vault, "background jobs")


def test_prepare_refuses_a_folder_it_did_not_make(tmp_path):
    (tmp_path / "mine.txt").write_text("keep me")
    with pytest.raises(FileExistsError):
        demo.prepare(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mine.txt"]
    target = tmp_path / "a-file"
    target.write_text("x")
    with pytest.raises(FileExistsError):
        demo.prepare(target)


def test_prepare_rebuilds_only_its_own_folder(tmp_path):
    folder, created = demo.prepare(tmp_path / "d")
    (folder / "left-over.md").write_text("from an earlier run")
    again, created_again = demo.prepare(folder)
    assert created and not created_again
    assert sorted(p.name for p in again.iterdir()) == [MARKER]


def test_run_cli_prints_every_example_and_can_run_twice(tmp_path):
    for expected in ("Created", "Rebuilt"):
        out = io.StringIO()
        assert demo.run_cli(tmp_path / "d", out=out) == 0
        text = out.getvalue()
        assert expected in text
        for number, (_, title, _, _) in enumerate(EXAMPLES, 1):
            assert f"{number}. {title}" in text
        assert "What this demo does not show" in text and "Your turn" in text
        assert "matches the audit log: False" in text and "[REDACTED]" in text
        assert "chain FAILED" not in text and "chain: FAILED" not in text
        assert not re.search("[–—]", text)


def test_cli_demo_command_writes_only_inside_its_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["demo"])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ompa-demo"]
    assert "1. Remember a decision now" in result.output


def test_cli_demo_refuses_a_foreign_folder(tmp_path):
    (tmp_path / "notes.md").write_text("# mine\n")
    result = CliRunner().invoke(app, ["demo", "--dir", str(tmp_path)])
    assert result.exit_code == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["notes.md"]

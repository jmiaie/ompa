"""forget() only takes a subject that names something.

Up to 1.3.0 a subject made only of separators ("---", "__", "- -") was
accepted.  It has no words, so the pattern built from it was empty, and an
empty pattern matches wherever two punctuation or space characters meet:
``forget("---")`` wrote ``[REDACTED]`` all through every note and metadata
file, redacted every audit entry and deleted facts that had nothing to do with
anything.  ``ao_forget`` is one of the eight MCP tools listed by default.
"""

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ompa import Ompa, mcp_server
from ompa.cli import app
from ompa.governance import REDACTION, LegalHoldError, subject_regex

# No letter or digit: separators only, or other punctuation only
NO_WORDS = ["---", "--", "__", "- -", " _ - ", "...", "!!!", "***", "```", "| |"]
# One letter or digit once the separators are taken away
ONE_CHARACTER = ["a-", "-a", "_x_", "- 7 -"]

NOTE = "work/active/background-jobs.md"
BODY = (
    "We chose Celery for background jobs. Kai (owner) agreed - see [[Orion]].\n\n"
    "- retries: 3\n- queue: default\n\nOpen question... who is on call?\n"
)


def _vault(tmp_path: Path) -> Ompa:
    ao = Ompa(vault_path=tmp_path / "vault", enable_semantic=False, audit=True, principal="dpo")
    ao.write(BODY, file_path=NOTE, tags=["decision"])
    ao.write("Zorblatt Quince asked about the invoice.", file_path="work/active/invoice.md")
    ao.kg_add("Kai", "works_on", "Orion")  # a fact with no source note
    ao.pre_compact("Kai said the queue is fine.")  # session log
    ao.search("celery")
    return ao


def _state(ao: Ompa) -> dict:
    """Everything forget() may touch: files, audit entries, facts, index rows."""
    root = ao.vault.vault_path
    files = {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
        and p.suffix in {".md", ".json", ".jsonl", ".txt", ".yaml", ".yml", ".csv"}
        # the head of the audit log moves with every entry, refused calls included
        and not p.name.endswith(".head.json")
    }
    entries = [(e.seq, e.action, e.body is None) for e in ao.gov.audit.entries()]
    with sqlite3.connect(str(root / ".palace" / "knowledge_graph.sqlite3")) as conn:
        facts = sorted(conn.execute("SELECT subject, predicate, object FROM triples"))
    return {
        "files": files,
        "redacted_audit_entries": [e for e in entries if e[2]],
        "writes_and_edits": [e for e in entries if e[1].startswith("note.")],
        "facts": facts,
        "indexed": len(ao.keyword),
    }


@pytest.mark.parametrize("subject", NO_WORDS)
@pytest.mark.parametrize("dry_run", [True, False])
def test_forget_refuses_a_subject_with_no_letter_or_digit(tmp_path, subject, dry_run):
    ao = _vault(tmp_path)
    before = _state(ao)

    with pytest.raises(ValueError, match="must contain a letter or a digit"):
        ao.forget(subject, dry_run=dry_run)

    assert _state(ao) == before
    assert ao.audit_verify()["ok"]


@pytest.mark.parametrize("subject", ONE_CHARACTER)
def test_separators_do_not_count_toward_the_two_character_minimum(tmp_path, subject):
    ao = _vault(tmp_path)
    before = _state(ao)

    with pytest.raises(ValueError, match="at least 2 characters"):
        ao.forget(subject)

    assert _state(ao) == before


def test_separators_only_no_longer_rewrites_the_vault(tmp_path):
    """What 1.3.0 did, spelled out: none of it may happen."""
    ao = _vault(tmp_path)
    root = ao.vault.vault_path
    note = (root / NOTE).read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        ao.forget("---")

    assert (root / NOTE).read_text(encoding="utf-8") == note
    assert REDACTION not in note
    assert all(e.body is not None for e in ao.gov.audit.entries())
    assert not [e for e in ao.gov.audit.entries() if e.action == "forget"]
    assert any(t.object == "Orion" for t in ao.kg.query_entity("Kai"))


def test_one_bad_alias_refuses_the_whole_call(tmp_path):
    ao = _vault(tmp_path)
    before = _state(ao)

    with pytest.raises(ValueError):
        ao.forget(["Zorblatt Quince", "---"])

    assert _state(ao) == before
    assert "Zorblatt" in (ao.vault.vault_path / "work/active/invoice.md").read_text()


@pytest.mark.parametrize("subject", ["C#", "AT&T", "R2-D2", "x1", "Zoë", "李雷", "J."])
def test_short_and_unusual_names_are_still_erased(tmp_path, subject):
    ao = _vault(tmp_path)
    ao.write(f"Met with {subject} about the renewal.", file_path="work/active/renewal.md")
    untouched = (ao.vault.vault_path / NOTE).read_bytes()

    [receipt] = ao.forget(subject)

    renewal = (ao.vault.vault_path / "work/active/renewal.md").read_text(encoding="utf-8")
    assert receipt["redact"] == 1
    assert subject not in renewal and f"Met with {REDACTION}" in renewal
    assert (ao.vault.vault_path / NOTE).read_bytes() == untouched
    assert ao.audit_verify()["ok"]


def test_subject_regex_never_matches_the_empty_string():
    for subject in NO_WORDS + ONE_CHARACTER + ["", " ", "a"]:
        with pytest.raises(ValueError):
            subject_regex(subject)
    with pytest.raises(ValueError):
        subject_regex(["Ada Lovelace", "__"])
    rx = subject_regex(["Ada Lovelace", "C#"])
    assert not rx.search("") and not rx.search("a - b") and not rx.search("---\ntitle: x\n---")


def test_mcp_forget_reports_the_refusal_and_changes_nothing(tmp_path):
    ao = _vault(tmp_path)
    before = _state(ao)
    vault_path = str(ao.vault.vault_path)

    for arguments in (
        {"subject": "---", "dry_run": False},
        {"subject": "Zorblatt Quince", "aliases": ["__"], "dry_run": False},
        {"subject": "---"},
    ):
        reply = mcp_server.handle_call_tool(
            "ao_forget", {"vault_path": vault_path, "principal": "dpo", **arguments}
        )
        assert reply["error"] == "ValueError" and "letter or a digit" in reply["detail"]

    assert _state(ao) == before


@pytest.mark.parametrize(
    "arguments",
    [
        ["forget", "__", "--yes"],
        ["forget", "--yes", "--", "---"],
        ["forget", "Zorblatt Quince", "--alias", "- -", "--yes"],
        ["forget", "__", "--dry-run"],
    ],
)
def test_cli_forget_refuses_before_asking_or_erasing(tmp_path, arguments):
    ao = _vault(tmp_path)
    before = _state(ao)
    options = ["--vault-path", str(ao.vault.vault_path), "--principal", "dpo"]
    at = arguments.index("--") if "--" in arguments else len(arguments)

    result = CliRunner().invoke(app, arguments[:at] + options + arguments[at:])

    assert result.exit_code == 2
    shown = " ".join(result.output.replace("\u2502", " ").split())  # the error box wraps lines
    assert "letter or a digit" in shown and "Traceback" not in shown
    assert _state(ao) == before


def test_a_hold_on_a_subject_with_no_words_is_refused(tmp_path):
    ao = _vault(tmp_path)

    for value in ("---", "!!!", "x"):
        with pytest.raises(ValueError, match="hold subject"):
            ao.add_legal_hold(value, kind="subject")

    assert ao.policies()["holds"] == []
    assert ao.add_legal_hold("---", kind="tag")["value"] == "---"  # tags and paths are literal


def _store_hold(ao: Ompa, value: str) -> Ompa:
    hold = {"id": "h-old", "kind": "subject", "value": value, "reason": "", "created": ""}
    ao.gov.policies.holds.append(hold)
    ao.gov.policies.save()
    return Ompa(vault_path=ao.vault.vault_path, enable_semantic=False, audit=True, principal="dpo")


@pytest.mark.parametrize("value", ["---", "x"])
def test_a_stored_hold_that_names_nothing_blocks_and_can_be_released(tmp_path, value):
    """A policies file from 1.3.0 may hold one: it must fail closed, by name."""
    ao = _store_hold(_vault(tmp_path), value)

    with pytest.raises(LegalHoldError, match="h-old"):
        ao.write("changed", file_path=NOTE)
    with pytest.raises(LegalHoldError, match="h-old"):
        ao.forget("Zorblatt Quince")
    with pytest.raises(LegalHoldError, match="h-old"):
        ao.forget("Nobody Mentioned")  # no note to check: the subject itself is held

    assert ao.remove_policy("h-old")["value"] == value
    assert ao.forget("Zorblatt Quince")[0]["redact"] == 1


def test_a_stored_hold_that_1_3_0_matched_literally_still_does(tmp_path):
    ao = _vault(tmp_path)
    ao.write("Launch!!! moved to May !!! see budget", file_path="work/active/launch.md")
    ao = _store_hold(ao, "!!!")

    with pytest.raises(LegalHoldError, match="h-old"):
        ao.write("changed", file_path="work/active/launch.md")
    ao.write("changed", file_path=NOTE)  # a note without "!!!" is not held
    assert ao.forget("Zorblatt Quince")[0]["redact"] == 1


@pytest.mark.parametrize("alias", [None, True, 42, b"--", ["Kai"]])
def test_a_subject_or_alias_that_is_not_text_is_refused(tmp_path, alias):
    ao = _vault(tmp_path)
    before = _state(ao)

    with pytest.raises(TypeError, match="must be text"):
        ao.forget(["Zorblatt Quince", alias])
    reply = mcp_server.handle_call_tool(
        "ao_forget",
        {
            "vault_path": str(ao.vault.vault_path),
            "principal": "dpo",
            "subject": "Zorblatt Quince",
            "aliases": [alias] if not isinstance(alias, bytes) else [None],
            "dry_run": False,
        },
    )

    assert reply["error"] == "TypeError"
    assert _state(ao) == before


def test_cli_hold_add_refuses_a_subject_that_names_nothing(tmp_path):
    ao = _vault(tmp_path)
    options = ["--vault-path", str(ao.vault.vault_path), "--principal", "dpo"]

    result = CliRunner().invoke(app, ["hold", "add", *options, "--", "---"])

    assert result.exit_code == 2 and "Traceback" not in result.output
    assert ao.policies()["holds"] == []

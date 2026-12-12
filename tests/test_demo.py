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
    assert not re.search("[\u2013\u2014]", text)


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


def test_prepare_rebuilds_only_on_reset_and_only_its_own_files(tmp_path):
    folder, created = demo.prepare(tmp_path / "d")
    ao = demo.open_vault(folder)
    demo.seed(ao)
    with pytest.raises(FileExistsError, match="--reset"):
        demo.prepare(folder)
    assert (folder / "work" / "decisions" / "background-jobs.md").exists()  # nothing was removed
    again, created_again = demo.prepare(folder, reset=True)
    assert created and not created_again
    assert sorted(p.name for p in again.iterdir()) == [MARKER]
    # A file the demo did not create stops the rebuild before anything is deleted.
    demo.seed(demo.open_vault(folder))
    (folder / "thesis.md").write_text("mine")
    with pytest.raises(FileExistsError, match="did not create"):
        demo.prepare(folder, reset=True)
    assert (folder / "thesis.md").read_text() == "mine"
    assert (folder / "work" / "decisions" / "background-jobs.md").exists()


def test_prepare_refuses_a_symlink(tmp_path):
    real, _ = demo.prepare(tmp_path / "real")
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not available here")
    with pytest.raises(FileExistsError, match="not a plain folder"):
        demo.prepare(link, reset=True)
    assert (real / MARKER).exists()


def test_run_cli_prints_every_example_and_reruns_only_with_reset(tmp_path, capsys):
    for reset, expected in ((False, "Created"), (True, "Rebuilt")):
        out = io.StringIO()
        assert demo.run_cli(tmp_path / "d", reset=reset, out=out) == 0
        text = out.getvalue()
        assert expected in text
        for number, (_, title, _, _) in enumerate(EXAMPLES, 1):
            assert f"{number}. {title}" in text
        assert "What this demo does not show" in text and "Your turn" in text
        assert "matches the audit log: False" in text and "[REDACTED]" in text
        assert "chain FAILED" not in text and "chain: FAILED" not in text
        assert not re.search("[\u2013\u2014]", text)
    assert demo.run_cli(tmp_path / "d", out=io.StringIO()) == 2
    assert "--reset" in capsys.readouterr().err


def test_forget_person_reports_no_match_without_erasing(vault):
    g = demo.forget_person(vault, "Avery Jordan")  # the words in another order
    assert g["matched"] is False and g["receipt"]["tombstone_seq"] is None
    assert (
        demo.CUSTOMER
        in (Path(vault.vault.vault_path) / "work/support/double-charge.md").read_text()
    )


def test_printed_paths_and_command_name(monkeypatch):
    from pathlib import PureWindowsPath

    assert demo._q(Path("ompa-demo") / "sub") == "ompa-demo/sub"
    assert demo._q(str(PureWindowsPath("C:/Users/me/ompa demo"))) == '"C:\\Users\\me\\ompa demo"'
    monkeypatch.setattr(
        demo.shutil, "which", lambda name: "/home/u/.cache/uv/archive-v0/x/bin/ompa"
    )
    assert demo.cli_name() == "uvx ompa"
    monkeypatch.setattr(demo.shutil, "which", lambda name: "/usr/local/bin/ompa")
    assert demo.cli_name() == "ompa"


def test_every_printed_command_runs(tmp_path, monkeypatch):
    """The `$ ...` lines are advice to the reader: each one must be a command that works."""
    import shlex

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(demo, "cli_name", lambda: "ompa")
    out = io.StringIO()
    assert demo.run_cli("ompa-demo", out=out) == 0
    lines = [ln.strip()[2:] for ln in out.getvalue().splitlines() if ln.strip().startswith("$ ")]
    ours = [ln for ln in lines if ln.startswith("ompa ")]
    assert len(ours) >= 9
    runner = CliRunner()
    for line in ours:
        result = runner.invoke(app, shlex.split(line)[1:])
        assert result.exit_code == 0, (line, result.output)


def test_prerelease_wording_is_removed_at_the_next_release():
    """Docs say the demo came after 1.3.0 and install it from git.  That must change with the version."""
    import ompa

    if ompa.__version__ == "1.3.0":
        pytest.skip("still the release the wording refers to")
    root = Path(__file__).resolve().parent.parent
    stale = []
    for rel in (
        "README.md",
        "docs/guides/demo.md",
        "docs/api/cli.md",
        "space/README.md",
        "space/app.py",
        "space/requirements.txt",
    ):
        path = root / rel
        if path.exists() and re.search(
            r"after (release )?1\.3\.0|git\+https://github\.com/jmiaie/ompa",
            path.read_text(encoding="utf-8"),
        ):
            stale.append(rel)
    assert not stale, f"update the demo's install lines for {ompa.__version__} in: {stale}"


def test_cli_demo_command_writes_only_inside_its_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["demo"])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ompa-demo"]
    assert "1. Remember a decision now" in result.output
    assert CliRunner().invoke(app, ["demo"]).exit_code == 2  # a second run needs --reset
    assert CliRunner().invoke(app, ["demo", "--reset"]).exit_code == 0


def test_cli_demo_refuses_a_foreign_folder(tmp_path):
    (tmp_path / "notes.md").write_text("# mine\n")
    result = CliRunner().invoke(app, ["demo", "--dir", str(tmp_path)])
    assert result.exit_code == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["notes.md"]


def test_forget_person_erases_a_subject_known_only_from_facts(vault):
    vault.kg_add("Zed Quill", "works_on", "Payments")
    g = demo.forget_person(vault, "Zed Quill")
    assert g["matched"]
    assert g["receipt"]["facts_deleted"] == 1
    assert vault.kg_query("Zed Quill") == []
    assert g["chain_ok"]

"""forget() matches a subject against what a note is called, not where the vault lives.

Up to 1.3.0 forget matched paths in full: the folder that holds the vault and
each file's extension counted as mentions.  forget("MD") renamed every note to
"name.REDACTED" and deleted every fact taken from a note; forget("Kai") on a
vault kept under a folder named "kai" deleted every fact taken from a note and
redacted nearly every audit entry.  The audit log was also searched as raw
JSON, so a field name such as "source" counted as a mention.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from ompa import Ompa
from ompa.governance import LegalHoldError


def _open(root: Path) -> Ompa:
    return Ompa(vault_path=root, enable_semantic=False, audit=True, principal="dpo")


def _seed(ao: Ompa) -> None:
    ao.write(
        "Kai owns the Orion launch. See [[Roadmap]].",
        file_path="work/active/orion.md",
        tags=["launch"],
    )
    ao.write(
        "Quarterly roadmap. Priya reviews it.", file_path="work/active/roadmap.md", tags=["plan"]
    )
    ao.write("Notes about the MD of Acme, Dana Cole.", file_path="org/people/dana.md")
    ao.kg_add("Priya", "works_on", "Roadmap")
    ao.kg_populate()
    ao.search("roadmap")


def _notes(ao: Ompa) -> list[str]:
    root = ao.vault.vault_path
    return sorted(
        p.relative_to(root).as_posix() for p in root.rglob("*.md") if ".palace" not in p.parts
    )


def _facts(ao: Ompa) -> set[tuple]:
    with sqlite3.connect(str(ao.vault.vault_path / ".palace" / "knowledge_graph.sqlite3")) as conn:
        return set(conn.execute("SELECT subject, predicate, object FROM triples"))


def _redacted(ao: Ompa) -> list[int]:
    return [e.seq for e in ao.gov.audit.entries() if e.body is None]


@pytest.mark.parametrize("subject", ["MD", "md"])
def test_the_md_extension_is_not_a_mention(tmp_path, subject):
    ao = _open(tmp_path / "vault")
    _seed(ao)
    notes, facts = _notes(ao), _facts(ao)

    [receipt] = ao.forget(subject)

    assert _notes(ao) == notes  # 1.3.0: every note renamed to "name.REDACTED"
    assert receipt["rename"] == 0 and receipt["facts_deleted"] == 0
    assert _facts(ao) >= {f for f in facts if "md" not in " ".join(f).lower().split()}
    dana = (ao.vault.vault_path / "org/people/dana.md").read_text(encoding="utf-8")
    assert "the [REDACTED] of Acme" in dana  # the word itself is still erased
    assert [Path(r.path).name for r in ao.search("Orion launch")] == ["orion.md"]
    assert ao.audit_verify()["ok"]


def test_a_renamed_note_keeps_its_extension(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.write("Sync with Kai about the launch.", file_path="work/1-1/kai notes.md")

    [receipt] = ao.forget("Kai")

    assert receipt["rename"] == 1
    assert _notes(ao) == ["work/1-1/REDACTED notes.md"]


def test_a_word_in_the_vaults_folder_is_not_a_mention(tmp_path):
    ao = _open(tmp_path / "kai" / "vault")  # e.g. /home/kai/vault
    _seed(ao)
    ao.kg_add("Kai", "works_on", "Orion")
    unrelated = {f for f in _facts(ao) if "kai" not in " ".join(f).lower()}
    entries = len(list(ao.gov.audit.entries()))
    indexed = len(ao.keyword)

    [receipt] = ao.forget("Kai")

    assert _facts(ao) >= unrelated  # 1.3.0: every fact taken from a note was deleted
    assert not any("kai" in " ".join(f).lower() for f in _facts(ao))
    assert ao.kg.query_entity("Kai") == []
    # only the kg_add entry names Kai; 1.3.0 redacted 24 of 30 here
    assert len(_redacted(ao)) == 1 and entries > 10
    assert receipt["redact"] == 1  # orion.md mentions Kai
    assert len(ao.keyword) == indexed
    assert ao.audit_verify()["ok"]


def test_a_subject_in_a_note_name_is_still_erased_everywhere(tmp_path):
    """Matching names without the extension must not miss the subject itself."""
    ao = _open(tmp_path / "vault")
    ao.write("Background on Kai Moreno.", file_path="org/people/Kai Moreno.md", tags=["person"])
    ao.write("Kai Moreno review: strong quarter.", file_path="perf/brag/kai-moreno review.md")
    ao.write("Unrelated note about pasta.", file_path="brain/pasta.md")
    ao.kg_populate()
    ao.search("Kai")

    [receipt] = ao.forget("Kai Moreno")

    assert receipt["delete"] == 1 and receipt["rename"] == 1
    assert _notes(ao) == ["brain/pasta.md", "perf/brag/REDACTED review.md"]
    assert not any("moreno" in " ".join(f).lower() for f in _facts(ao))
    for e in ao.gov.audit.entries():
        if e.body is not None and e.action != "forget":
            assert "moreno" not in json.dumps(e.body).lower(), e.action
    with ao.keyword._lock:
        keys = [r[0] for r in ao.keyword._conn.execute("SELECT path FROM files")]
    assert not any("moreno" in k.lower() for k in keys)
    assert ao.search("Moreno") == []
    assert ao.audit_verify()["ok"]


@pytest.mark.parametrize("subject", ["source", "confidence", "salt", "vault", "path"])
def test_an_audit_field_name_is_not_a_mention(tmp_path, subject):
    ao = _open(tmp_path / "vault")
    _seed(ao)

    ao.forget(subject)

    assert _redacted(ao) == []


def test_a_subject_in_a_nested_key_or_list_is_still_redacted(tmp_path):
    ao = _open(tmp_path / "vault")
    _seed(ao)
    ao.set_acl({"version": 1, "owner": "dpo", "teams": {"zorblatt": ["dpo"]}, "admin": ["dpo"]})
    ao.set_acl(
        {"version": 1, "owner": "dpo", "teams": {"eng": ["dpo", "zorblatt"]}, "admin": ["dpo"]}
    )
    changes = [e.seq for e in ao.gov.audit.entries() if e.action == "acl.change"]

    ao.forget("Zorblatt")

    assert set(changes) <= set(_redacted(ao))


def test_a_hold_on_md_does_not_hold_every_note(tmp_path):
    ao = _open(tmp_path / "vault")
    _seed(ao)
    ao.add_legal_hold("MD", kind="subject")

    ao.write("Roadmap moved to Q3.", file_path="work/active/roadmap.md")  # 1.3.0: blocked
    with pytest.raises(LegalHoldError):
        ao.write("changed", file_path="org/people/dana.md")  # mentions "MD"


def test_a_name_that_runs_into_the_extension_is_still_erased(tmp_path):
    """Only a match wholly inside the extension is ignored: "acme.md" is a name."""
    ao = _open(tmp_path / "vault")
    ao.write("Invoices go to dana@acme.md every month.", file_path="vendors/billing.md")
    ao.write("Acme contact sheet.", file_path="contacts/acme.md")
    ao.kg_add("Dana", "email", "dana@acme.md")
    ao.kg_populate()

    [receipt] = ao.forget("acme.md")

    assert receipt["rename"] == 1 and "contacts/acme.md" not in _notes(ao)
    assert "acme.md" not in (ao.vault.vault_path / "vendors/billing.md").read_text(encoding="utf-8")
    assert not any("acme.md" in " ".join(f) for f in _facts(ao))
    for e in ao.gov.audit.entries():
        if e.body is not None and e.action != "forget":
            assert "acme.md" not in json.dumps(e.body), e.action


def test_a_hold_on_a_name_that_runs_into_the_extension_still_holds(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.write("Acme contract terms.", file_path="vendors/acme.md")
    ao.add_legal_hold("acme.md", kind="subject")

    with pytest.raises(LegalHoldError):
        ao.delete_note("vendors/acme.md")


def test_a_word_in_the_folder_of_a_symlinked_vault_is_not_a_mention(tmp_path):
    real = tmp_path / "store" / "vault"
    real.mkdir(parents=True)
    link = tmp_path / "kai"
    try:
        link.symlink_to(real.parent, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not available")
    ao = _open(link / "vault")  # sources are stored as /.../kai/vault/...
    _seed(ao)
    facts = _facts(ao)

    ao.forget("Kai")

    assert _facts(ao) >= {f for f in facts if "kai" not in " ".join(f).lower()}
    assert _redacted(ao) == []


def test_forget_leaves_empty_folders_inside_git_alone(tmp_path):
    ao = _open(tmp_path / "vault")
    _seed(ao)
    refs = ao.vault.vault_path / ".git" / "refs" / "tags"
    refs.mkdir(parents=True)

    ao.forget("tags")

    assert refs.is_dir()

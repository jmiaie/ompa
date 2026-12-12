"""forget() redacts what a vault holds about a subject, not the names of OMPA's own fields.

Up to 1.3.0 forget replaced every match in a file's raw text.  forget("tags")
turned "tags:" into "[REDACTED]:" in every note, which dropped every note's
tags; forget("rooms") renamed palace.json's "rooms" field, which emptied every
wing; and in dual-vault mode forget("Kai") rewrote a personal note's
imported_from path when "kai" was only a folder above the shared vault.
"""

import json
from pathlib import Path

import pytest

from ompa import Ompa
from ompa.governance import REDACTION
from ompa.palace import HALL_TYPES


def _open(root: Path, **kw) -> Ompa:
    return Ompa(vault_path=root, enable_semantic=False, audit=True, principal="dpo", **kw)


def _palace(ao: Ompa) -> dict:
    return json.loads((ao.vault.vault_path / ".palace" / "palace.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("field", ["tags", "date", "vault", "Tags"])
def test_a_frontmatter_field_name_is_not_a_mention(tmp_path, field):
    ao = _open(tmp_path / "vault")
    ao.write("Launch plan for Orion.", file_path="work/active/orion.md", tags=["launch", "q3"])
    note = ao.vault.vault_path / "work/active/orion.md"
    before = note.read_text(encoding="utf-8")

    [receipt] = ao.forget(field)

    assert note.read_text(encoding="utf-8") == before  # 1.3.0: "[REDACTED]:" in place of the key
    assert receipt["redact"] == 0
    tags = [t.object for t in ao.kg.query_entity("orion") if t.predicate == "has_tag"]
    assert sorted(tags) == ["launch", "q3"]


def test_a_frontmatter_value_and_a_custom_key_are_still_redacted(tmp_path):
    ao = _open(tmp_path / "vault")
    path = ao.vault.vault_path / "org/people/notes.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\ntags:\n- zorblatt\nowner: Zorblatt Quince\nzorblatt_rating: 5\n---\n\nMet Zorblatt.\n",
        encoding="utf-8",
    )

    [receipt] = ao.forget("Zorblatt")

    text = path.read_text(encoding="utf-8")
    assert receipt["redact"] == 1 and "zorblatt" not in text.lower()
    assert text.startswith("---\ntags:\n- [REDACTED]\nowner: [REDACTED] Quince\n")
    assert f"{REDACTION}_rating: 5" in text and f"Met {REDACTION}." in text


@pytest.mark.parametrize("field", ["rooms", "wings", "drawers", "halls", "name", "keywords"])
def test_a_palace_field_name_is_not_a_mention(tmp_path, field):
    ao = _open(tmp_path / "vault")
    ao.palace.create_wing("Orion", keywords=["auth"])
    ao.palace.create_room("Orion", "auth-migration")
    ao.palace.add_hall("Orion", "auth-migration", HALL_TYPES[0], "decided to rotate tokens")
    before = _palace(ao)

    [receipt] = ao.forget(field)

    assert _palace(ao) == before and receipt["scrub"] == 0  # 1.3.0: "rooms" became "[REDACTED]"
    assert _open(tmp_path / "vault").palace.list_rooms("Orion") == ["auth-migration"]


def test_a_subject_in_palace_names_and_values_is_still_redacted(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.palace.create_wing("Zorblatt", keywords=["zorblatt", "billing"])
    ao.palace.create_room("Zorblatt", "zorblatt-onboarding")
    ao.palace.create_wing("Orion")

    ao.forget("Zorblatt")

    raw = (ao.vault.vault_path / ".palace" / "palace.json").read_text(encoding="utf-8")
    assert "zorblatt" not in raw.lower()
    data = json.loads(raw)
    assert set(data["wings"]) == {REDACTION, "Orion"}
    assert list(data["wings"][REDACTION]["rooms"]) == [f"{REDACTION}-onboarding"]


def test_a_non_ascii_name_stored_escaped_in_json_is_redacted(tmp_path):
    """palace.json escapes non-ASCII text, which a search of the raw file missed."""
    ao = _open(tmp_path / "vault")
    ao.palace.create_wing("Zoë Quince")
    assert "\\u00eb" in (ao.vault.vault_path / ".palace" / "palace.json").read_text()

    ao.forget("Zoë Quince")

    assert list(_palace(ao)["wings"]) == [REDACTION]


def test_two_names_that_redact_alike_stay_two_wings(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.palace.create_wing("Kai", keywords=["a"])
    ao.palace.create_wing("kai", keywords=["b"])

    ao.forget("Kai")

    wings = _palace(ao)["wings"]
    assert len(wings) == 2 and sorted(w["keywords"][0] for w in wings.values()) == ["a", "b"]


def test_a_session_log_keeps_its_fields(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.pre_compact("Zorblatt asked about the agent transcript.")
    log = next((ao.vault.vault_path / "thinking" / "session-logs").glob("*.json"))
    keys = set(json.loads(log.read_text(encoding="utf-8")))

    ao.forget("agent")
    ao.forget("Zorblatt")

    data = json.loads(log.read_text(encoding="utf-8"))
    assert set(data) == keys
    assert (
        "Zorblatt" not in data["transcript_excerpt"] and "agent" not in data["transcript_excerpt"]
    )


def test_the_shared_vaults_folder_is_not_a_mention_in_an_imported_note(tmp_path):
    shared, personal = tmp_path / "kai" / "shared", tmp_path / "personal"
    ao = Ompa(shared_vault_path=shared, personal_vault_path=personal, enable_semantic=False)
    ao.write("Team roadmap for Q3.", file_path="work/active/roadmap.md", vault="shared")
    ao.import_to_personal("work/active/roadmap.md")
    note = next(personal.rglob("roadmap.md"))
    before = note.read_text(encoding="utf-8")
    assert "/kai/shared/" in before

    [receipt] = ao.forget("Kai", vaults=["personal"])

    assert note.read_text(encoding="utf-8") == before  # 1.3.0: ".../[REDACTED]/shared/..."
    assert receipt["redact"] == 0


def test_an_imported_note_from_a_subjects_note_is_still_redacted(tmp_path):
    shared, personal = tmp_path / "shared", tmp_path / "personal"
    ao = Ompa(shared_vault_path=shared, personal_vault_path=personal, enable_semantic=False)
    ao.write("Review of Zorblatt Quince.", file_path="perf/brag/zorblatt quince.md", vault="shared")
    ao.import_to_personal("perf/brag/zorblatt quince.md")
    note = next(p for p in personal.rglob("*.md") if "quince" in p.name.lower())

    ao.forget("Zorblatt Quince", vaults=["personal"])

    assert not note.exists()  # the note named after the subject goes
    for p in personal.rglob("*.md"):
        assert "zorblatt" not in p.read_text(encoding="utf-8").lower()

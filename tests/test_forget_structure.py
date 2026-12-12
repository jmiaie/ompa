"""forget() redacts what a vault holds about a subject, not the names of OMPA's own fields.

Up to 1.3.0 forget replaced every match in a file's raw text.  forget("tags")
turned "tags:" into "[REDACTED]:" in every note, which dropped every note's
tags; forget("rooms") renamed palace.json's "rooms" field, which emptied every
wing; and in dual-vault mode forget("Kai") rewrote a personal note's
imported_from path when "kai" was only a folder above the shared vault.
"""

import json
from pathlib import Path

import frontmatter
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
    # a bare marker in frontmatter, so the YAML (and the note's tags) still parse
    assert text.startswith("---\ntags:\n- REDACTED\nowner: REDACTED Quince\n")
    assert "REDACTED_rating: 5" in text and f"Met {REDACTION}." in text
    meta = frontmatter.loads(text).metadata
    assert meta == {"tags": ["REDACTED"], "owner": "REDACTED Quince", "REDACTED_rating": 5}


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


# --- review findings: what must still be erased ---------------------------------


def test_a_number_in_json_is_still_redacted(tmp_path):
    ao = _open(tmp_path / "vault")
    root = ao.vault.vault_path
    (root / "brain" / "hr.json").write_text('{"employee_id": 40213, "rate": 1.10}\n')
    (root / "brain" / "ids.jsonl").write_text('{"id": 40213}\n{"id": 7}\n')

    [receipt] = ao.forget("40213")

    assert receipt["scrub"] == 2
    assert json.loads((root / "brain" / "hr.json").read_text())["employee_id"] == REDACTION
    lines = (root / "brain" / "ids.jsonl").read_text().splitlines()
    assert [json.loads(x)["id"] for x in lines] == [REDACTION, 7]


@pytest.mark.parametrize("name", ["Hall", "Title", "Rooms", "Name"])
def test_a_wing_or_room_that_equals_a_field_name_is_still_redacted(tmp_path, name):
    ao = _open(tmp_path / "vault")
    ao.palace.create_wing(name, keywords=["x"])
    ao.palace.create_room(name, name.lower())
    ao.palace.create_wing("Orion")

    ao.forget(name)

    data = _palace(ao)
    assert set(data["wings"]) == {REDACTION, "Orion"}
    assert list(data["wings"][REDACTION]["rooms"]) == [REDACTION]
    assert set(data["wings"]["Orion"]) == {"name", "type", "keywords", "rooms"}


def test_a_field_name_is_kept_only_as_a_top_level_frontmatter_key(tmp_path):
    ao = _open(tmp_path / "vault")
    path = ao.vault.vault_path / "org/people/team.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\ntitle: Team with Hall\nhall: lead\npeople:\n  Hall: designer\n"
        "notes: |\n  title: Hall joined\nlinks:\n- title: Hall bio\n---\n\nTitle of Hall's talk.\n",
        encoding="utf-8",
    )

    ao.forget("Hall")
    ao.forget("title")

    text = path.read_text(encoding="utf-8")
    assert "hall" not in text.lower()
    assert text.startswith("---\ntitle: Team with REDACTED\nREDACTED: lead\n")
    assert "  REDACTED: designer" in text and "  REDACTED: REDACTED joined" in text
    assert "- REDACTED: REDACTED bio" in text and "\n[REDACTED] of [REDACTED]'s talk." in text
    assert frontmatter.loads(text).metadata["title"] == "Team with REDACTED"


def test_a_json_file_with_a_duplicate_key_is_redacted_as_text(tmp_path):
    ao = _open(tmp_path / "vault")
    path = ao.vault.vault_path / "brain" / "dup.json"
    path.write_text('{"a": "Zorblatt", "a": "keep-me", "x": "first"}\n')

    [receipt] = ao.forget("Zorblatt")

    assert receipt["scrub"] == 1
    text = path.read_text()
    assert "Zorblatt" not in text and '"keep-me"' in text and '"first"' in text


def test_a_deeply_nested_json_file_does_not_block_forget(tmp_path):
    ao = _open(tmp_path / "vault")
    _seed_note = ao.vault.vault_path / "org/people/zorblatt.md"
    ao.write("Background.", file_path="org/people/zorblatt.md")
    deep = "[" * 5000 + '"Zorblatt"' + "]" * 5000
    (ao.vault.vault_path / "brain" / "deep.json").write_text(deep)

    [receipt] = ao.forget("Zorblatt")

    assert receipt["delete"] == 1 and not _seed_note.exists()
    assert "Zorblatt" not in (ao.vault.vault_path / "brain" / "deep.json").read_text()


def test_a_body_mention_of_the_vault_folder_is_redacted(tmp_path):
    ao = _open(tmp_path / "kai" / "vault")
    root = ao.vault.vault_path
    ao.write(f"Backups of {root}/ go to the NAS.", file_path="brain/backup.md")

    [receipt] = ao.forget("Kai")

    assert receipt["redact"] == 1
    assert "kai" not in (root / "brain/backup.md").read_text(encoding="utf-8").split("---")[-1]


def test_a_relative_drawer_path_keeps_its_extension(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.palace.create_wing("Orion")
    ao.palace.create_room("Orion", "auth")
    ao.palace.link_drawer("Orion", "auth", "work/active/md-notes.md")

    ao.forget("md")

    drawers = _palace(ao)["wings"]["Orion"]["rooms"]["auth"]["drawers"]
    assert [d if isinstance(d, str) else d.get("path") for d in drawers] == [
        "work/active/[REDACTED]-notes.md"
    ]


def test_an_existing_key_is_not_renamed_by_a_collision(tmp_path):
    ao = _open(tmp_path / "vault")
    path = ao.vault.vault_path / "brain" / "keys.json"
    path.write_text(json.dumps({"[REDACTED]": 1, "Kai": 2, "[REDACTED] 2": 3}, indent=2))

    ao.forget("Kai")

    assert json.loads(path.read_text()) == {"[REDACTED]": 1, "[REDACTED] 3": 2, "[REDACTED] 2": 3}


def test_a_field_name_subject_keeps_notes_in_search(tmp_path):
    class HashEmb:
        def encode(self, text):
            out = [0.0] * 32
            for w in text.lower().split():
                out[sum(map(ord, w)) % 32] += 1.0
            return out

    ao = Ompa(
        vault_path=tmp_path / "vault", embedding_backend=HashEmb(), audit=True, principal="dpo",
        index_refresh_interval=3600,
    )  # fmt: skip
    ao.write("Launch plan for Orion.", file_path="work/active/orion.md", tags=["launch"])
    ao.search("orion")
    indexed, embedded = len(ao.keyword), len(ao.semantic.file_mtimes)
    assert indexed and embedded

    ao.forget("tags")  # every excerpt holds "tags:"

    assert len(ao.keyword) == indexed
    assert len(ao.semantic.file_mtimes) == embedded


def test_non_ascii_text_and_indentation_are_kept_when_json_is_rewritten(tmp_path):
    ao = _open(tmp_path / "vault")
    path = ao.vault.vault_path / "brain" / "people.json"
    path.write_text('{\n\t"café": "Zorblatt",\n\t"note": "☕ ok"\n}\n', encoding="utf-8")

    ao.forget("Zorblatt")

    assert path.read_text(encoding="utf-8") == (
        '{\n\t"café": "[REDACTED]",\n\t"note": "☕ ok"\n}\n'
    )


def test_a_redacted_note_keeps_readable_frontmatter_and_its_tags(tmp_path):
    ao = _open(tmp_path / "vault")
    ao.write("Zorblatt Quince owns billing.", file_path="work/active/billing.md", tags=["billing"])
    path = ao.vault.vault_path / "work/active/billing.md"
    text = path.read_text(encoding="utf-8").replace("vault: shared", "owner: Zorblatt Quince")
    path.write_text(text, encoding="utf-8")

    ao.forget("Zorblatt Quince")

    meta = frontmatter.loads(path.read_text(encoding="utf-8")).metadata
    assert meta["owner"] == "REDACTED" and meta["tags"] == ["billing"]
    ao.kg_populate()
    assert [t.object for t in ao.kg.query_entity("billing") if t.predicate == "has_tag"] == [
        "billing"
    ]


def test_a_vault_path_is_kept_only_at_the_start_of_a_value(tmp_path):
    ao = _open(tmp_path / "Kai Lee" / "vault")
    root = ao.vault.vault_path
    path = root / "brain" / "paths.md"
    path.write_text(
        f"---\nsource: {root}/brain/x.md\nnote: copied from {root}/brain/x.md\n---\n\nBody.\n",
        encoding="utf-8",
    )

    ao.forget("Kai Lee")

    meta = frontmatter.loads(path.read_text(encoding="utf-8")).metadata
    assert meta["source"] == f"{root}/brain/x.md"
    assert "Kai Lee" not in meta["note"] and meta["note"].startswith("copied from ")


def test_forget_does_not_put_a_symlinked_note_back_in_search(tmp_path):
    class HashEmb:
        def encode(self, text):
            out = [0.0] * 32
            for w in text.lower().split():
                out[sum(map(ord, w)) % 32] += 1.0
            return out

    outside = tmp_path / "outside" / "linked.md"
    outside.parent.mkdir()
    outside.write_text("Zorblatt Quince called about the invoice.\n", encoding="utf-8")
    ao = Ompa(vault_path=tmp_path / "vault", embedding_backend=HashEmb(), index_refresh_interval=0)
    link = ao.vault.vault_path / "work" / "linked.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not available")
    ao.search("invoice")
    assert any("Zorblatt" in m["text"] for m in ao.semantic._store.meta)

    ao = Ompa(
        vault_path=tmp_path / "vault", embedding_backend=HashEmb(), index_refresh_interval=3600
    )
    assert ao.semantic is not None  # loaded, as a later process would
    ao.forget("Zorblatt Quince")

    assert not any("zorblatt" in m["text"].lower() for m in ao.semantic._store.meta)
    with ao.keyword._lock:
        bodies = [r[0] for r in ao.keyword._conn.execute("SELECT body FROM notes_fts")]
    assert not any("zorblatt" in b.lower() for b in bodies)


def test_empty_frontmatter_does_not_shield_the_body(tmp_path):
    ao = _open(tmp_path / "vault")
    path = ao.vault.vault_path / "brain" / "empty.md"
    path.write_text("---\n---\ntitle: talk by Title Smith\n---\n", encoding="utf-8")

    ao.forget("Title")

    assert "title" not in path.read_text(encoding="utf-8").lower()

"""Delete, restore and the trash (Ompa.delete_note / restore_note / list_trash /
empty_trash, the ao_delete / ao_restore / ao_trash MCP tools and the CLI).

Every vault here is under tmp_path.
"""

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ompa import AccessDeniedError, AccessPolicy, LegalHoldError, Ompa
from ompa.cli import app
from ompa.mcp_server import (
    CORE_TOOLS,
    TOOL_PERMS,
    TOOLS,
    handle_call_tool,
    handle_list_tools,
    tool_annotations,
)
from ompa.trash import TRASH_ID


class HashEmb:
    """Deterministic bag-of-words embedding (no model download)."""

    def encode(self, text):
        out = [0.0] * 64
        for w in text.lower().split():
            out[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0  # nosec B324
        return out


def _open(vault, **kw):
    kw.setdefault("enable_semantic", False)
    kw.setdefault("audit", True)
    return Ompa(vault_path=str(vault), **kw)


def _facts(ao, entity):
    return sorted((t.predicate, t.object) for t in ao.kg_query(entity))


def _actions(ao):
    return [e.action for e in ao.gov.audit.entries()]


def _grep(root: Path, word: str) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file() and word.lower().encode() in p.read_bytes().lower():
            hits.append(p.relative_to(root).as_posix())
    return hits


# ---------------------------------------------------------------------------
# Round trip
# ---------------------------------------------------------------------------


def test_delete_and_restore_round_trip(tmp_path):
    ao = _open(tmp_path, principal="alice")
    ao.write("Kai leads [[Orion]] on the zeppelin launch", file_path="work/orion.md", tags=["proj"])
    ao.kg_add("Kai", "works_on", "Orion", source=str(tmp_path / "work" / "orion.md"))
    ao.post_tool("write", {"file_path": "work/orion.md"})  # palace drawer
    note = tmp_path / "work" / "orion.md"
    raw, mtime = note.read_bytes(), note.stat().st_mtime_ns
    derived = _facts(ao, "orion")
    assert ("links_to", "Orion") in derived and ("has_tag", "proj") in derived
    assert [Path(r.path).name for r in ao.search("zeppelin")] == ["orion.md"]
    assert ao.palace.get_drawers("work", "orion")

    r = ao.delete_note("work/orion.md")
    assert r["success"] and TRASH_ID.match(r["trash_id"])
    assert r["vault"] == "shared" and r["facts_retracted"] == len(derived)
    assert not note.exists()
    kept = tmp_path / ".palace" / "trash" / r["trash_id"] / "work" / "orion.md"
    assert kept.read_bytes() == raw
    assert ao.search("zeppelin") == []
    assert Ompa(vault_path=str(tmp_path), enable_semantic=False).search("zeppelin") == []
    assert _facts(ao, "orion") == []  # derived facts closed
    assert _facts(ao, "Kai") == [("works_on", "Orion")]  # a kg_add fact is left alone
    assert ao.palace.get_drawers("work", "orion") == []
    assert [e["trash_id"] for e in ao.list_trash()] == [r["trash_id"]]
    assert ao.list_trash()[0]["path"] == "work/orion.md"
    assert ao.list_trash()[0]["deleted_by"] == "alice"

    back = ao.restore_note(r["trash_id"])
    assert back["success"] and back["path"] == str(note.resolve())
    assert note.read_bytes() == raw and note.stat().st_mtime_ns == mtime
    assert [Path(r.path).name for r in ao.search("zeppelin")] == ["orion.md"]
    assert _facts(ao, "orion") == derived
    assert back["facts_derived"] == len(derived)
    assert ao.palace.get_drawers("work", "orion") == [str(note.resolve())]
    assert ao.list_trash() == []
    assert not (tmp_path / ".palace" / "trash" / r["trash_id"]).exists()

    report = ao.audit_verify()
    assert report["ok"]
    assert report["shared"]["drift"] == {
        "changed_outside_audit": [],
        "unaudited": [],
        "missing": [],
    }


def test_delete_and_restore_are_audit_entries(tmp_path):
    ao = _open(tmp_path, principal="alice")
    ao.write("plan [[Orion]]", file_path="work/plan.md")
    sha = hashlib.sha256((tmp_path / "work" / "plan.md").read_bytes()).hexdigest()
    tid = ao.delete_note("work/plan.md")["trash_id"]
    entries = list(ao.gov.audit.entries())
    delete = [e for e in entries if e.action == "note.delete"][-1]
    assert {k: v for k, v in delete.body.items() if k != "_salt"} == {
        "path": "work/plan.md",
        "vault": "shared",
        "trash_id": tid,
        "sha256": sha,
    }
    assert delete.actor == "alice"
    closed = [e for e in entries if e.action == "fact.invalidate"]
    assert closed and all(e.body["reason"] == "source note deleted" for e in closed)
    ao.restore_note(tid)
    restore = [e for e in ao.gov.audit.entries() if e.action == "note.restore"][-1]
    assert restore.body["path"] == "work/plan.md" and restore.body["trash_id"] == tid
    assert restore.body["sha256"] == sha
    with ao.as_of(datetime.now(timezone.utc) + timedelta(seconds=1)) as view:
        assert "work/plan.md" in view.notes()
    assert ao.audit_verify()["ok"]


def test_semantic_index_drops_and_regains_the_note(tmp_path):
    ao = _open(tmp_path, enable_semantic=True, embedding_backend=HashEmb())
    ao.write("The zeppelin manifest lists the cargo.", file_path="work/ship.md")
    ao.write("Unrelated note about tea.", file_path="work/tea.md")
    assert any(Path(p).name == "ship.md" for p in ao.semantic.file_mtimes)
    tid = ao.delete_note("work/ship.md")["trash_id"]
    assert not any(Path(p).name == "ship.md" for p in ao.semantic.file_mtimes)
    fresh = _open(tmp_path, enable_semantic=True, embedding_backend=HashEmb())
    assert "ship.md" not in [Path(r.path).name for r in fresh.search("zeppelin manifest")]
    ao.restore_note(tid)
    again = _open(tmp_path, enable_semantic=True, embedding_backend=HashEmb())
    assert Path(again.search("zeppelin manifest")[0].path).name == "ship.md"


def test_the_trash_is_not_a_note_anywhere(tmp_path):
    ao = _open(tmp_path)
    ao.write("Quince harvest plan [[Orchard]]", file_path="work/quince.md")
    ao.delete_note("work/quince.md")
    # a full rebuild walks the vault: the trashed copy must not come back
    ao.sync()
    assert ao.search("quince harvest") == []
    assert _facts(ao, "quince") == []
    assert ao.get_stats()["total_notes"] == 0
    assert not ao.has_notes()
    assert ao.audit_verify()["shared"]["drift"]["unaudited"] == []


def test_a_namesake_keeps_the_facts_it_still_states(tmp_path):
    ao = _open(tmp_path)
    ao.write("see [[Orion]]", file_path="brain/plan.md")
    ao.write("also [[Orion]]", file_path="work/plan.md")
    ao.delete_note("brain/plan.md")
    assert ("links_to", "Orion") in _facts(ao, "plan")


def test_delete_without_audit_works_and_logs_nothing(tmp_path):
    ao = _open(tmp_path, audit=False)
    ao.write("short note", file_path="brain/x.md")
    tid = ao.delete_note("brain/x.md")["trash_id"]
    assert ao.gov.audit is None
    assert ao.restore_note(tid)["success"]


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "says"),
    [
        ("../outside.md", "outside the vault"),
        ("work/../../outside.md", "outside the vault"),
        ("brain/*.md", "pattern"),
        ("brain/x?.md", "pattern"),
        ("brain/[ab].md", "pattern"),
        ("brain", "not a note"),
        ("brain/notes.txt", "not a note"),
        (".palace/acl.json", "hidden"),
        (".palace/trash/t-00000000/brain/x.md", "hidden"),
        (".obsidian/x.md", "hidden"),
        ("brain/.secret.md", "hidden"),
        ("brain/missing.md", "not found"),
        ("folder.md", "folder"),
        ("", "one note"),
    ],
)
def test_delete_refuses_anything_but_one_note(tmp_path, path, says):
    ao = _open(tmp_path)
    ao.write("keep me", file_path="brain/x.md")
    (tmp_path / "brain" / "notes.txt").write_text("not a note")
    (tmp_path / "folder.md").mkdir()
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "x.md").write_text("hidden")
    (tmp_path / "brain" / ".secret.md").write_text("hidden")
    before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
    r = ao.delete_note(path)
    assert r["success"] is False and says in r["error"], r
    after = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))
    assert before == after  # nothing moved, no trash folder made
    assert ao.list_trash() == []


def test_delete_refuses_an_absolute_path_outside_the_vault(tmp_path):
    vault = tmp_path / "vault"
    other = tmp_path / "other.md"
    other.write_text("not in the vault")
    ao = _open(vault)
    assert "outside the vault" in ao.delete_note(str(other))["error"]
    assert other.exists()


def test_delete_accepts_an_absolute_path_inside_the_vault(tmp_path):
    ao = _open(tmp_path)
    ao.write("x", file_path="brain/x.md")
    assert ao.delete_note(str(tmp_path / "brain" / "x.md"))["success"]


def test_delete_refuses_symbolic_links(tmp_path):
    ao = _open(tmp_path)
    ao.write("real", file_path="brain/real.md")
    acl_like = tmp_path / ".palace" / "secret.md"
    acl_like.write_text("not a note")
    try:
        (tmp_path / "brain" / "link.md").symlink_to(tmp_path / "brain" / "real.md")
        (tmp_path / "brain" / "sneaky.md").symlink_to(acl_like)
    except OSError:
        pytest.skip("symlinks not available")
    assert "symbolic link" in ao.delete_note("brain/link.md")["error"]
    assert "hidden" in ao.delete_note("brain/sneaky.md")["error"]
    assert (tmp_path / "brain" / "real.md").exists() and acl_like.exists()


def test_restore_refuses_when_the_path_is_taken_and_changes_nothing(tmp_path):
    ao = _open(tmp_path)
    ao.write("first version", file_path="brain/x.md")
    tid = ao.delete_note("brain/x.md")["trash_id"]
    ao.write("a new note at the same path", file_path="brain/x.md")
    r = ao.restore_note(tid)
    assert r["success"] is False and "exists again" in r["error"]
    assert "a new note" in (tmp_path / "brain" / "x.md").read_text()
    assert [e["trash_id"] for e in ao.list_trash()] == [tid]
    (tmp_path / "brain" / "x.md").unlink()
    (tmp_path / "brain" / "x.md").mkdir()
    assert ao.restore_note(tid)["success"] is False


@pytest.mark.parametrize("bad", ["", "t-123", "../../etc", "t-ZZZZZZZZ", None, 7, "t-00000000"])
def test_restore_refuses_unknown_or_malformed_ids(tmp_path, bad):
    ao = _open(tmp_path)
    r = ao.restore_note(bad)
    assert r["success"] is False


# ---------------------------------------------------------------------------
# Legal holds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "value"), [("subject", "Acme"), ("path", "work/"), ("tag", "legal")]
)
def test_a_legal_hold_blocks_delete(tmp_path, kind, value):
    ao = _open(tmp_path)
    ao.write("Acme litigation memo", file_path="work/memo.md", tags=["legal"])
    ao.add_legal_hold(value, kind=kind)
    with pytest.raises(LegalHoldError):
        ao.delete_note("work/memo.md")
    assert (tmp_path / "work" / "memo.md").exists() and ao.list_trash() == []
    blocked = [e for e in ao.gov.audit.entries() if e.action == "hold.blocked"]
    assert blocked and blocked[-1].body["op"] == "delete"


def test_a_hold_placed_after_the_delete_keeps_the_note_in_the_trash(tmp_path):
    admin = _open(tmp_path)
    admin.write("Acme litigation memo", file_path="work/memo.md")
    admin.write("scratch", file_path="brain/scratch.md")
    held = admin.delete_note("work/memo.md")["trash_id"]
    loose = admin.delete_note("brain/scratch.md")["trash_id"]
    admin.add_legal_hold("Acme")
    with pytest.raises(LegalHoldError):
        admin.empty_trash([held])
    assert {e["trash_id"] for e in admin.list_trash()} == {held, loose}  # nothing purged
    receipt = admin.empty_trash()[0]
    assert receipt["purged"] == [loose] and receipt["held_skipped"] == [held]
    assert [e["trash_id"] for e in admin.list_trash()] == [held]
    with pytest.raises(LegalHoldError):
        admin.forget("Acme")
    assert "Acme" in next((tmp_path / ".palace" / "trash" / held).rglob("*.md")).read_text()
    assert admin.restore_note(held)["success"]  # a hold never blocks bringing a note back


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------


def test_acl_write_deletes_and_restores_read_lists_admin_empties(tmp_path):
    owner = _open(tmp_path, principal="alice")
    owner.write("team roadmap", file_path="work/roadmap.md")
    owner.write("old plan", file_path="work/old.md")
    owner.set_acl(AccessPolicy.template("alice", writers=["carol"], readers=["bob"]))
    bob = _open(tmp_path, principal="bob")  # read
    carol = _open(tmp_path, principal="carol")  # write
    with pytest.raises(AccessDeniedError):
        bob.delete_note("work/roadmap.md")
    tid = carol.delete_note("work/old.md")["trash_id"]
    assert [e["trash_id"] for e in bob.list_trash()] == [tid]
    with pytest.raises(AccessDeniedError):
        bob.restore_note(tid)
    with pytest.raises(AccessDeniedError):
        carol.empty_trash()
    eve = _open(tmp_path, principal="eve")
    with pytest.raises(AccessDeniedError):
        eve.list_trash()
    assert carol.restore_note(tid)["success"]
    carol.delete_note("work/old.md")
    assert owner.empty_trash()[0]["purged"]
    denied = [e for e in owner.gov.audit.entries() if e.action == "access.denied"]
    assert [e.body["op"] for e in denied] == [
        "delete_note",
        "restore_note",
        "trash.empty",
        "trash.list",
    ]
    assert (tmp_path / "work" / "roadmap.md").exists()
    assert "trash.purge" in _actions(owner)
    assert owner.audit_verify()["ok"]


# ---------------------------------------------------------------------------
# Emptying the trash, retention
# ---------------------------------------------------------------------------


def test_empty_trash_named_all_and_dry_run(tmp_path):
    ao = _open(tmp_path)
    ids = []
    for n in ("a", "b", "c"):
        ao.write(f"note {n}", file_path=f"brain/{n}.md")
        ids.append(ao.delete_note(f"brain/{n}.md")["trash_id"])
    dry = ao.empty_trash([ids[0], "t-00000000"], dry_run=True)[0]
    assert dry["would_purge"] == [ids[0]] and dry["not_found"] == ["t-00000000"]
    assert len(ao.list_trash()) == 3
    assert ao.empty_trash([ids[0]])[0]["purged"] == [ids[0]]
    assert sorted(ao.empty_trash()[0]["purged"]) == sorted(ids[1:])
    assert ao.list_trash() == []
    purge = [e for e in ao.gov.audit.entries() if e.action == "trash.purge"]
    assert [sorted(e.body["ids"]) for e in purge] == [[ids[0]], sorted(ids[1:])]
    assert ao.audit_verify()["ok"]


def test_retention_reaches_the_trash(tmp_path):
    ao = _open(tmp_path)
    ao.write("scratch thought", file_path="brain/s1.md", tags=["scratch"])
    ao.write("held scratch", file_path="brain/s2.md", tags=["scratch", "legal"])
    ao.write("keeper", file_path="brain/k.md", tags=["keep"])
    t1 = ao.delete_note("brain/s1.md")["trash_id"]
    t2 = ao.delete_note("brain/s2.md")["trash_id"]
    t3 = ao.delete_note("brain/k.md")["trash_id"]
    ao.add_retention_rule(30, tag="scratch")
    ao.add_legal_hold("legal", kind="tag")
    assert ao.apply_retention(dry_run=True)[0]["trash"]["would_purge"] == []
    later = datetime.now(timezone.utc) + timedelta(days=60)
    dry = ao.apply_retention(dry_run=True, now=later)[0]["trash"]
    assert dry == {"would_purge": [t1], "held_skipped": [t2]}
    assert len(ao.list_trash()) == 3
    done = ao.apply_retention(now=later)[0]["trash"]
    assert done == {"purged": [t1], "held_skipped": [t2], "facts_deleted": 3}
    assert ao.kg_timeline("s1") == []  # its facts went with it
    assert ao.kg_timeline("s2") and ao.kg_timeline("k")  # held and unmatched keep theirs
    assert {e["trash_id"] for e in ao.list_trash()} == {t2, t3}


# ---------------------------------------------------------------------------
# Right to erasure reaches the trash
# ---------------------------------------------------------------------------


def test_forget_reaches_trashed_notes(tmp_path):
    ao = _open(tmp_path)
    ao.write("Ada Lovelace wrote the first program", file_path="org/people/Ada Lovelace.md")
    ao.post_tool("write", {"file_path": "org/people/Ada Lovelace.md"})  # wing "Ada Lovelace"
    ao.write("Met Ada Lovelace about engines", file_path="work/memo.md")
    ao.write("Review notes", file_path="work/ada-lovelace review.md")
    ao.write("Nothing to see", file_path="work/other.md")
    named = ao.delete_note("org/people/Ada Lovelace.md")["trash_id"]
    memo = ao.delete_note("work/memo.md")["trash_id"]
    review = ao.delete_note("work/ada-lovelace review.md")["trash_id"]
    other = ao.delete_note("work/other.md")["trash_id"]
    trash = tmp_path / ".palace" / "trash"
    assert json.loads((trash / named / "trash.json").read_text())["drawers"] == [
        ["Ada Lovelace", "context"]
    ]
    before = {p: p.read_bytes() for p in trash.rglob("*") if p.is_file()}

    plan = ao.forget("Ada Lovelace", dry_run=True)[0]
    assert plan["trash"] == {"deleted": 1, "renamed": 1, "redacted": 2}
    assert {p: p.read_bytes() for p in trash.rglob("*") if p.is_file()} == before

    receipt = ao.forget("Ada Lovelace")[0]
    assert receipt["trash"] == {"deleted": 1, "renamed": 1, "redacted": 2}
    assert _grep(tmp_path, "lovelace") == []
    listed = {e["trash_id"]: e["path"] for e in ao.list_trash()}
    assert listed == {
        memo: "work/memo.md",
        review: "work/REDACTED review.md",
        other: "work/other.md",
    }
    # the record keeps its field names; the text and its hash are gone
    meta = json.loads((trash / memo / "trash.json").read_text())
    assert "sha256" not in meta and meta["vault"] == "shared"
    other_meta = json.loads((trash / other / "trash.json").read_text())
    assert "sha256" in other_meta  # untouched entries keep theirs
    tomb = [e for e in ao.gov.audit.entries() if e.action == "trash.forget"][-1]
    assert tomb.body["entries_deleted"] == 1 and tomb.body["entries_renamed"] == 1
    assert tomb.body["subject_commitment"] == receipt["subject_commitment"]

    # what comes back is the redacted note
    assert ao.restore_note(memo)["success"]
    assert "[REDACTED]" in (tmp_path / "work" / "memo.md").read_text()
    assert ao.restore_note(review)["success"]
    assert (tmp_path / "work" / "REDACTED review.md").exists()
    assert ao.audit_verify()["ok"]


def test_forget_with_nothing_in_the_trash_reports_zero(tmp_path):
    ao = _open(tmp_path)
    ao.write("Met Ada Lovelace", file_path="work/memo.md")
    assert ao.forget("Ada Lovelace")[0]["trash"] == {"deleted": 0, "renamed": 0, "redacted": 0}
    assert "trash.forget" not in _actions(ao)


# ---------------------------------------------------------------------------
# Dual vault
# ---------------------------------------------------------------------------


def _dual(tmp_path, **kw):
    return Ompa(
        shared_vault_path=str(tmp_path / "shared"),
        personal_vault_path=str(tmp_path / "personal"),
        enable_semantic=False,
        audit=True,
        **kw,
    )


def test_dual_vault_each_vault_keeps_its_own_trash(tmp_path):
    ao = _dual(tmp_path)
    ao.write("team plan", file_path="work/team.md", vault="shared")
    ao.write("my diary", file_path="brain/diary.md", vault="personal")
    ao.write("shared copy", file_path="brain/both.md", vault="shared")
    ao.write("personal copy", file_path="brain/both.md", vault="personal")

    p = ao.delete_note("brain/diary.md")  # found in the personal vault only
    assert p["vault"] == "personal"
    assert (tmp_path / "personal" / ".palace" / "trash" / p["trash_id"]).is_dir()
    assert not (tmp_path / "shared" / ".palace" / "trash").exists()
    s = ao.delete_note("work/team.md")
    assert s["vault"] == "shared"

    both = ao.delete_note("brain/both.md")
    assert both["success"] is False and "both vaults" in both["error"]
    assert ao.delete_note("brain/both.md", vault="personal")["vault"] == "personal"
    assert (tmp_path / "shared" / "brain" / "both.md").exists()
    assert ao.delete_note("work/team.md", vault="personal")["success"] is False
    assert "unknown vault" in ao.delete_note("work/team.md", vault="team")["error"]

    listed = {(e["vault"], e["path"]) for e in ao.list_trash()}
    assert listed == {
        ("personal", "brain/diary.md"),
        ("shared", "work/team.md"),
        ("personal", "brain/both.md"),
    }
    assert {e["path"] for e in ao.list_trash(vault="shared")} == {"work/team.md"}
    # restore finds the entry in either vault, and only in the vault named
    assert ao.restore_note(p["trash_id"], vault="shared")["success"] is False
    assert ao.restore_note(p["trash_id"])["vault"] == "personal"
    assert (tmp_path / "personal" / "brain" / "diary.md").read_text().endswith("my diary")
    assert not (tmp_path / "shared" / "brain" / "diary.md").exists()
    assert ao.audit_verify()["ok"]


def test_dual_vault_permission_is_checked_on_the_vault_that_has_the_note(tmp_path):
    owner = _dual(tmp_path, principal="alice")
    owner.write("my diary", file_path="brain/diary.md", vault="personal")
    owner.write("team plan", file_path="work/team.md", vault="shared")
    owner.set_acl(AccessPolicy.template("alice", readers=["bob"]), vault="shared")
    owner.set_acl(AccessPolicy.template("alice", writers=["bob"]), vault="personal")
    bob = _dual(tmp_path, principal="bob")
    assert bob.delete_note("brain/diary.md")["vault"] == "personal"
    with pytest.raises(AccessDeniedError):
        bob.delete_note("work/team.md")
    with pytest.raises(AccessDeniedError):
        bob.delete_note("brain/missing.md")  # no "not found" for a non-writer of shared
    with pytest.raises(AccessDeniedError):
        bob.empty_trash()  # admin in neither vault
    assert len(owner.list_trash()) == 1


def test_single_vault_refuses_the_personal_vault(tmp_path):
    ao = _open(tmp_path)
    ao.write("x", file_path="brain/x.md")
    assert ao.delete_note("brain/x.md", vault="personal")["success"] is False


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------

NEW_TOOLS = ("ao_delete", "ao_restore", "ao_trash")


def test_core_profile_lists_delete_but_not_restore_or_trash(tmp_path):
    # 1.5.0: ao_delete joined the core profile (routine note removal);
    # ao_restore and ao_trash stay full-profile only.
    listed = {t["name"] for t in handle_list_tools("core")["tools"]}
    assert listed == set(CORE_TOOLS) and len(CORE_TOOLS) == 9
    assert "ao_delete" in CORE_TOOLS
    ao = _open(tmp_path)
    ao.write("x", file_path="brain/x.md")
    for name in ("ao_restore", "ao_trash"):
        assert name not in CORE_TOOLS
        args = {"vault_path": str(tmp_path), "trash_id": "t-00000000"}
        r = handle_call_tool(name, args, profile="core")
        assert r["error"] == "Tool not in this profile", r
    assert (tmp_path / "brain" / "x.md").exists()


def test_full_profile_lists_them_with_permissions_and_annotations():
    listed = {t["name"]: t for t in handle_list_tools("full")["tools"]}
    for name in NEW_TOOLS:
        assert name in listed
        for prop in listed[name]["inputSchema"]["properties"].values():
            assert prop.get("description"), name
    assert (TOOL_PERMS["ao_delete"], TOOL_PERMS["ao_restore"], TOOL_PERMS["ao_trash"]) == (
        "write",
        "write",
        "read",
    )
    delete, restore, trash = (tool_annotations(n) for n in NEW_TOOLS)
    assert delete["destructiveHint"] is True and delete["readOnlyHint"] is False
    assert restore["destructiveHint"] is False and restore["readOnlyHint"] is False
    assert trash["readOnlyHint"] is True and trash["destructiveHint"] is False
    assert all(tool_annotations(n)["idempotentHint"] for n in NEW_TOOLS)
    assert "required" not in listed["ao_delete"]["inputSchema"]  # file_path or tag
    assert listed["ao_restore"]["inputSchema"]["required"] == ["trash_id"]
    assert listed["ao_delete"]["inputSchema"]["properties"]["dry_run"]["type"] == "boolean"


def test_mcp_round_trip(tmp_path):
    vp = str(tmp_path)
    ao = _open(tmp_path)
    ao.write("The zeppelin manifest", file_path="work/ship.md")
    raw = (tmp_path / "work" / "ship.md").read_bytes()
    r = handle_call_tool("ao_delete", {"vault_path": vp, "file_path": "work/ship.md"}, "full")
    assert r["success"] and "ao_restore" in r["hint"]
    listed = handle_call_tool("ao_trash", {"vault_path": vp}, "full")
    assert listed["count"] == 1 and listed["entries"][0]["trash_id"] == r["trash_id"]
    assert handle_call_tool("ao_trash", {"vault_path": vp, "limit": 0}, "full")["entries"] == []
    again = handle_call_tool("ao_delete", {"vault_path": vp, "file_path": "work/ship.md"}, "full")
    assert again["success"] is False  # a second call finds nothing and changes nothing
    bad = handle_call_tool("ao_delete", {"vault_path": vp, "file_path": "work/*.md"}, "full")
    assert bad["success"] is False and "pattern" in bad["error"]
    back = handle_call_tool("ao_restore", {"vault_path": vp, "trash_id": r["trash_id"]}, "full")
    assert back["success"] and (tmp_path / "work" / "ship.md").read_bytes() == raw
    search = handle_call_tool("ao_search", {"vault_path": vp, "query": "zeppelin"}, "full")
    assert search["results"]
    missing = handle_call_tool("ao_restore", {"vault_path": vp}, "full")
    assert "Missing required argument" in missing["error"]


def test_mcp_reports_a_hold_and_an_acl_denial_as_errors(tmp_path):
    vp = str(tmp_path)
    owner = _open(tmp_path, principal="alice")
    owner.write("Acme memo", file_path="work/memo.md")
    owner.write("free note", file_path="work/free.md")
    owner.add_legal_hold("Acme")
    held = handle_call_tool(
        "ao_delete", {"vault_path": vp, "file_path": "work/memo.md", "principal": "alice"}, "full"
    )
    assert held["error"] == "LegalHoldError"
    owner.set_acl(AccessPolicy.template("alice", readers=["bob"]))
    denied = handle_call_tool(
        "ao_delete", {"vault_path": vp, "file_path": "work/free.md", "principal": "bob"}, "full"
    )
    assert denied["error"] == "AccessDeniedError"
    listed = handle_call_tool("ao_trash", {"vault_path": vp, "principal": "bob"}, "full")
    assert listed == {"count": 0, "entries": []}
    assert (tmp_path / "work" / "free.md").exists()


def test_mcp_dual_vault_delete(tmp_path):
    shared, personal = tmp_path / "shared", tmp_path / "personal"
    _dual(tmp_path).write("my diary", file_path="brain/diary.md", vault="personal")
    args = {
        "shared_vault_path": str(shared),
        "personal_vault_path": str(personal),
        "file_path": "brain/diary.md",
    }
    r = handle_call_tool("ao_delete", args, "full")
    assert r["success"] and r["vault"] == "personal"
    listed = handle_call_tool("ao_trash", {k: args[k] for k in list(args)[:2]}, "full")
    assert listed["entries"][0]["vault"] == "personal"


def test_every_new_tool_is_in_the_registry():
    for name in NEW_TOOLS:
        assert name in TOOLS and name in TOOL_PERMS


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_delete_trash_restore_and_empty(tmp_path):
    ao = _open(tmp_path)
    ao.write("hello [[x]]", file_path="brain/h.md")
    runner = CliRunner()
    vp = ["--vault-path", str(tmp_path)]

    out = runner.invoke(app, ["delete", "brain/h.md", *vp])
    assert out.exit_code == 0, out.output
    tid = json.loads(out.output)["trash_id"]
    listed = runner.invoke(app, ["trash", *vp])
    assert listed.exit_code == 0 and tid in listed.output
    assert runner.invoke(app, ["delete", "brain/h.md", *vp]).exit_code == 1  # gone now
    assert runner.invoke(app, ["restore", tid, *vp]).exit_code == 0
    assert (tmp_path / "brain" / "h.md").exists()
    assert runner.invoke(app, ["restore", tid, *vp]).exit_code == 1

    runner.invoke(app, ["delete", "brain/h.md", *vp])
    refused = runner.invoke(app, ["trash", "empty", *vp], input="n\n")
    assert refused.exit_code != 0 and len(ao.list_trash()) == 1
    emptied = runner.invoke(app, ["trash", "empty", "--yes", *vp])
    assert emptied.exit_code == 0 and ao.list_trash() == []


# ---------------------------------------------------------------------------
# Odds and ends
# ---------------------------------------------------------------------------


def test_trash_folder_is_private(tmp_path):
    ao = _open(tmp_path)
    ao.write("x", file_path="brain/x.md")
    tid = ao.delete_note("brain/x.md")["trash_id"]
    if os.name == "posix":
        mode = (tmp_path / ".palace" / "trash" / tid).stat().st_mode & 0o777
        assert mode & 0o077 == 0


def test_no_trash_entry_is_left_when_the_move_fails(tmp_path, monkeypatch):
    ao = _open(tmp_path)
    ao.write("x", file_path="brain/x.md")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("ompa.trash.move_no_clobber", boom)
    with pytest.raises(OSError):
        ao.delete_note("brain/x.md")
    assert (tmp_path / "brain" / "x.md").exists()
    assert list((tmp_path / ".palace" / "trash").iterdir()) == []


# ---------------------------------------------------------------------------
# Findings from Copilot's review on 2026-12-12
# ---------------------------------------------------------------------------


def _symlink_or_skip(link: Path, target: Path, **kw) -> None:
    try:
        link.symlink_to(target, **kw)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")


def test_forget_does_not_write_forgotten_values_back_into_trash_json(tmp_path):
    ao = _open(tmp_path)
    ao.write("Met Ada Lovelace about engines", file_path="work/memo.md")
    memo = str(tmp_path / "work" / "memo.md")
    ao.palace.link_drawer("Ada Lovelace", "context", memo)
    ao.palace.link_drawer("Engines", "Ada Lovelace notes", memo)
    tid = ao.delete_note("work/memo.md")["trash_id"]
    entry = tmp_path / ".palace" / "trash" / tid / "trash.json"
    assert "Ada Lovelace" in entry.read_text()

    ao.forget("Ada Lovelace")
    assert _grep(tmp_path / ".palace" / "trash", "lovelace") == []
    meta = json.loads(entry.read_text())
    assert "sha256" not in meta and "bytes" not in meta
    assert meta["drawers"] and all("Ada" not in w + r for w, r in meta["drawers"])

    # restoring, in this instance or a new one, brings back no forgotten room
    assert ao.restore_note(tid)["success"]
    assert "lovelace" not in (tmp_path / ".palace" / "palace.json").read_text().lower()
    assert "Ada Lovelace" not in {w["name"] for w in ao.palace.list_wings()}


@pytest.mark.parametrize("linked", [".palace/trash", ".palace"])
def test_a_symlinked_trash_or_palace_folder_is_never_read_emptied_or_restored(tmp_path, linked):
    vault, outside = tmp_path / "vault", tmp_path / "outside"
    vault.mkdir()
    if linked == ".palace":
        (outside / "palace").mkdir(parents=True)
        _symlink_or_skip(vault / ".palace", outside / "palace", target_is_directory=True)
        ext_trash = outside / "palace" / "trash"
    else:
        (vault / ".palace").mkdir()
        ext_trash = outside / "trash"
        ext_trash.mkdir(parents=True)
        _symlink_or_skip(vault / ".palace" / "trash", ext_trash, target_is_directory=True)
    victim = ext_trash / "t-12345678" / "work" / "victim.md"
    victim.parent.mkdir(parents=True)
    victim.write_text("a file outside the vault")
    (ext_trash / "t-12345678" / "trash.json").write_text('{"deleted_at": "2026-01-01"}')

    ao = _open(vault, audit=False)
    assert ao.list_trash() == []
    assert ao.restore_note("t-12345678")["success"] is False
    assert not (vault / "work" / "victim.md").exists()
    assert ao.empty_trash() == [
        {"vault": "shared", "held_skipped": [], "purged": [], "facts_deleted": 0}
    ]
    ao.empty_trash(["t-12345678"])
    ao.add_retention_rule(1, folder="work")
    ao.apply_retention(now=datetime.now(timezone.utc) + timedelta(days=60))
    ao.forget("victim")
    assert victim.read_text() == "a file outside the vault"


def test_restore_refuses_a_path_that_now_leads_into_a_hidden_folder(tmp_path):
    ao = _open(tmp_path)
    ao.write("memo text", file_path="work/memo.md")
    tid = ao.delete_note("work/memo.md")["trash_id"]
    import shutil

    shutil.rmtree(tmp_path / "work")
    _symlink_or_skip(tmp_path / "work", tmp_path / ".palace", target_is_directory=True)
    r = ao.restore_note(tid)
    assert r["success"] is False and "hidden" in r["error"]
    assert not (tmp_path / ".palace" / "memo.md").exists()
    assert [e["trash_id"] for e in ao.list_trash()] == [tid]


def test_restore_refuses_a_dangling_symlink_at_the_old_path(tmp_path):
    ao = _open(tmp_path)
    ao.write("x text", file_path="work/x.md")
    tid = ao.delete_note("work/x.md")["trash_id"]
    _symlink_or_skip(tmp_path / "work" / "x.md", tmp_path / "work" / "y.md")
    r = ao.restore_note(tid)
    assert r["success"] is False and "exists again" in r["error"]
    assert not (tmp_path / "work" / "y.md").exists()
    assert [e["trash_id"] for e in ao.list_trash()] == [tid]


@pytest.mark.parametrize("failing", ["copyfileobj", "copystat"])
def test_a_failed_copy_leaves_no_partial_note_and_keeps_the_entry(tmp_path, monkeypatch, failing):
    ao = _open(tmp_path)
    ao.write("the whole note, every byte of it", file_path="work/x.md")
    raw = (tmp_path / "work" / "x.md").read_bytes()
    tid = ao.delete_note("work/x.md")["trash_id"]

    def no_hard_links(*a, **k):
        raise OSError("hard links not supported")

    def disk_full(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("ompa.trash.os.link", no_hard_links)
    monkeypatch.setattr(f"ompa.trash.shutil.{failing}", disk_full)
    with pytest.raises(OSError, match="disk full"):
        ao.restore_note(tid)
    assert not (tmp_path / "work" / "x.md").exists()
    assert [e["trash_id"] for e in ao.list_trash()] == [tid]
    monkeypatch.undo()
    assert ao.restore_note(tid)["success"]
    assert (tmp_path / "work" / "x.md").read_bytes() == raw


def _plan_rows(ao):
    with ao.kg._conn() as conn:
        rows = conn.execute(
            "SELECT predicate, object, valid_to FROM triples WHERE subject = 'plan'"
        ).fetchall()
    return sorted((r["predicate"], r["object"], r["valid_to"] is None) for r in rows)


def test_retention_of_a_trashed_note_deletes_its_facts_but_not_a_newer_notes(tmp_path):
    ao = _open(tmp_path)
    ao.write("Old plan [[Orion]]", file_path="scratch/plan.md", tags=["draft"])
    note = tmp_path / "scratch" / "plan.md"
    ao.kg_add("plan", "owned_by", "Kai", source=str(note))  # stays current after the delete
    old = ao.delete_note("scratch/plan.md")["trash_id"]
    stored = next((tmp_path / ".palace" / "trash" / old).rglob("plan.md"))
    long_ago = (datetime.now(timezone.utc) - timedelta(days=90)).timestamp()
    os.utime(stored, (long_ago, long_ago))
    assert ("owned_by", "Kai", True) in _plan_rows(ao)
    assert ("links_to", "Orion", False) in _plan_rows(ao)

    # a new note at the same path, stating one fact the old one stated too
    ao.write("New plan [[Vega]]", file_path="scratch/plan.md", tags=["draft"])
    newer = _plan_rows(ao)
    assert ("links_to", "Vega", True) in newer and ("has_tag", "draft", True) in newer

    ao.add_retention_rule(30, folder="scratch")
    done = ao.apply_retention()[0]
    assert done["notes_deleted"] == 0  # the new note is recent
    # links_to Orion (closed at the delete) and owned_by Kai (added with kg_add);
    # the new note, written the same day, took over the other rows' ids
    assert done["trash"]["purged"] == [old] and done["trash"]["facts_deleted"] == 2
    left = _plan_rows(ao)
    assert ("links_to", "Orion", False) not in left
    assert ("owned_by", "Kai", True) not in left
    assert ("has_tag", "draft", False) not in left
    # the new note's facts stay
    assert ("links_to", "Vega", True) in left and ("has_tag", "draft", True) in left
    purge = [e for e in ao.gov.audit.entries() if e.action == "trash.purge"][-1]
    assert purge.body["facts_deleted"] == done["trash"]["facts_deleted"]


def test_mcp_dual_vault_trash_tools_check_the_vault_they_touch(tmp_path):
    shared, personal, other = tmp_path / "shared", tmp_path / "personal", tmp_path / "other"
    owner = _dual(tmp_path, principal="alice")
    owner.write("my diary", file_path="brain/diary.md", vault="personal")
    owner.write("team plan", file_path="work/team.md", vault="shared")
    owner.set_acl(AccessPolicy.template("alice", readers=["bob"]), vault="shared")
    owner.set_acl(AccessPolicy.template("alice", writers=["bob"]), vault="personal")
    third = _open(other, principal="alice")
    third.set_acl(AccessPolicy.template("alice"))  # bob has nothing in the default vault

    def call(name, principal, **kw):
        args = {
            "vault_path": str(other),
            "shared_vault_path": str(shared),
            "personal_vault_path": str(personal),
            "principal": principal,
            **kw,
        }
        return handle_call_tool(name, args, "full")

    r = call("ao_delete", "bob", file_path="brain/diary.md")
    assert r.get("success") and r["vault"] == "personal", r
    listed = call("ao_trash", "bob", vault="personal")
    assert [e["trash_id"] for e in listed["entries"]] == [r["trash_id"]]
    assert call("ao_restore", "bob", trash_id=r["trash_id"]).get("success")
    assert (personal / "brain" / "diary.md").exists()

    # still denied where the caller lacks the permission on the vault touched
    assert call("ao_delete", "bob", file_path="work/team.md")["error"] == "AccessDeniedError"
    assert call("ao_delete", "eve", file_path="brain/diary.md")["error"] == "AccessDeniedError"
    assert call("ao_restore", "eve", trash_id="t-00000000")["error"] == "AccessDeniedError"
    assert call("ao_trash", "eve", vault="personal")["error"] == "AccessDeniedError"
    assert call("ao_trash", "bob") == {"count": 0, "entries": []}  # reader of both
    assert (shared / "work" / "team.md").exists()


def test_mcp_trash_pages_with_offset_and_filters_by_path(tmp_path):
    vp = str(tmp_path)
    ao = _open(tmp_path)
    ids = []
    for i in range(5):
        ao.write(f"note {i}", file_path=f"brain/n{i}.md")
        ids.append(ao.delete_note(f"brain/n{i}.md")["trash_id"])
    newest_first = ids[::-1]

    def page(**kw):
        r = handle_call_tool("ao_trash", {"vault_path": vp, **kw}, "full")
        assert r["count"] == (1 if "path" in kw else 5), r
        return [e["trash_id"] for e in r["entries"]]

    assert page(limit=2) == newest_first[:2]
    assert page(limit=2, offset=2) == newest_first[2:4]
    assert page(limit=2, offset=4) == newest_first[4:]
    assert page(offset=10) == []
    assert page(path="brain/n1.md") == [ids[1]]
    props = {t["name"]: t for t in handle_list_tools("full")["tools"]}["ao_trash"]["inputSchema"][
        "properties"
    ]
    assert props["offset"]["minimum"] == 0 and props["offset"]["description"]
    assert props["path"]["description"]


# ---------------------------------------------------------------------------
# Independent review, 2026-12-12
# ---------------------------------------------------------------------------


def test_empty_trash_deletes_the_facts_the_note_had(tmp_path):
    """Emptying the trash deletes the note's facts, as the old hard delete did."""
    ao = _open(tmp_path)
    ao.write("Plan [[Orion]]", file_path="scratch/plan.md", tags=["draft"])
    note = tmp_path / "scratch" / "plan.md"
    ao.kg_add("plan", "owned_by", "Kai", source=str(note))
    ao.write("Other [[Orion]]", file_path="scratch/other.md")
    tid = ao.delete_note("scratch/plan.md")["trash_id"]
    before = _plan_rows(ao)
    assert ("links_to", "Orion", False) in before and ("owned_by", "Kai", True) in before

    dry = ao.empty_trash([tid], dry_run=True)[0]
    assert dry["would_purge"] == [tid] and dry["facts_deleted"] == len(before)
    assert _plan_rows(ao) == before  # a dry run changes nothing

    done = ao.empty_trash([tid])[0]
    assert done["purged"] == [tid] and done["facts_deleted"] == len(before)
    assert _plan_rows(ao) == []
    # another note's facts stay
    assert ("links_to", "Orion") in _facts(ao, "other")
    purge = [e for e in ao.gov.audit.entries() if e.action == "trash.purge"][-1]
    assert purge.body["facts_deleted"] == len(before) and purge.body["reason"] == "emptied"


def test_empty_trash_keeps_facts_a_new_note_at_the_same_path_states(tmp_path):
    ao = _open(tmp_path)
    ao.write("Old [[Orion]]", file_path="scratch/plan.md", tags=["draft"])
    tid = ao.delete_note("scratch/plan.md")["trash_id"]
    ao.write("New [[Vega]]", file_path="scratch/plan.md", tags=["draft"])
    done = ao.empty_trash([tid])[0]
    left = _plan_rows(ao)
    assert ("links_to", "Orion", False) not in left
    assert ("links_to", "Vega", True) in left and ("has_tag", "draft", True) in left
    assert done["facts_deleted"] >= 1


def test_a_delete_that_loses_a_race_gets_the_usual_error(tmp_path, monkeypatch):
    """Another process moved the note away between the checks and the move."""
    import ompa.trash as trash_mod

    ao = _open(tmp_path)
    ao.write("x", file_path="work/a.md")
    note = tmp_path / "work" / "a.md"
    real = trash_mod.move_no_clobber

    def gone_first(src, dst):
        os.unlink(src)  # the other process wins
        return real(src, dst)

    monkeypatch.setattr(trash_mod, "move_no_clobber", gone_first)
    r = ao.delete_note("work/a.md")
    assert r == {"success": False, "error": "Note not found: work/a.md"}
    assert not note.exists() and ao.list_trash() == []
    assert "note.delete" not in _actions(ao)


def test_a_delete_whose_note_vanished_before_reading_gets_the_usual_error(tmp_path, monkeypatch):
    ao = _open(tmp_path)
    ao.write("x", file_path="work/a.md")
    note = tmp_path / "work" / "a.md"
    real = Path.read_bytes

    def vanish(self):
        if self == note:
            os.unlink(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", vanish)
    assert ao.delete_note("work/a.md") == {"success": False, "error": "Note not found: work/a.md"}


@pytest.mark.parametrize("winner", ["restore", "empty", "occupy"])
def test_a_restore_that_loses_a_race_gets_a_clean_error(tmp_path, monkeypatch, winner):
    import ompa.trash as trash_mod

    ao = _open(tmp_path)
    ao.write("x", file_path="work/a.md")
    tid = ao.delete_note("work/a.md")["trash_id"]
    stored = next((tmp_path / ".palace" / "trash" / tid).rglob("a.md"))
    dest = tmp_path / "work" / "a.md"
    real = trash_mod.move_no_clobber

    def other_first(src, dst):
        if winner == "occupy":
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("someone else's note")
        else:
            os.unlink(src)  # restored or emptied by the other process
        return real(src, dst)

    monkeypatch.setattr(trash_mod, "move_no_clobber", other_first)
    r = ao.restore_note(tid)
    assert r["success"] is False
    if winner == "occupy":
        assert "exists again" in r["error"]
        assert dest.read_text() == "someone else's note" and stored.exists()
    else:
        assert r["error"] == f"No trash entry {tid}"
    assert "note.restore" not in _actions(ao)


def test_a_junction_counts_as_a_link(tmp_path, monkeypatch):
    """os.path.isjunction (Python 3.12+) is honoured on every platform."""
    import ompa.trash as trash_mod

    ao = _open(tmp_path)
    ao.write("x", file_path="work/a.md")
    tid = ao.delete_note("work/a.md")["trash_id"]
    trash_dir = (tmp_path / ".palace" / "trash").resolve()
    monkeypatch.setattr(
        trash_mod.os.path,
        "isjunction",
        lambda p: Path(p).resolve() == trash_dir if Path(p).exists() else False,
        raising=False,
    )
    assert ao.list_trash() == []
    assert ao.restore_note(tid)["success"] is False
    ao.write("y", file_path="work/b.md")
    with pytest.raises(OSError, match="junction"):
        ao.delete_note("work/b.md")
    assert (tmp_path / "work" / "b.md").exists()


def test_junction_fallback_reads_the_reparse_tag(tmp_path, monkeypatch):
    """Before Python 3.12 the Windows reparse tag decides; other tags are not links."""
    import types

    import ompa.trash as trash_mod

    monkeypatch.delattr(trash_mod.os.path, "isjunction", raising=False)
    d = tmp_path / "d"
    d.mkdir()
    real = trash_mod.os.lstat

    def fake(tag):
        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            return types.SimpleNamespace(st_mode=st.st_mode, st_reparse_tag=tag)

        return lstat

    monkeypatch.setattr(trash_mod.os, "lstat", fake(0xA0000003))
    assert trash_mod.is_link(d) is True
    monkeypatch.setattr(trash_mod.os, "lstat", fake(0x9000001A))  # a cloud placeholder
    assert trash_mod.is_link(d) is False


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions exist only on Windows")
def test_a_real_junction_trash_is_never_read_or_emptied(tmp_path):
    import _winapi  # type: ignore[import-not-found]

    vault, outside = tmp_path / "vault", tmp_path / "outside"
    (vault / ".palace").mkdir(parents=True)
    victim = outside / "t-12345678" / "work" / "victim.md"
    victim.parent.mkdir(parents=True)
    victim.write_text("a file outside the vault")
    _winapi.CreateJunction(str(outside), str(vault / ".palace" / "trash"))
    ao = _open(vault, audit=False)
    assert ao.list_trash() == []
    ao.empty_trash(["t-12345678"])
    ao.empty_trash()
    assert victim.read_text() == "a file outside the vault"

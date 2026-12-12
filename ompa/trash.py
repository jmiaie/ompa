"""
Trash for deleted notes.

``Ompa.delete_note`` does not destroy a note: it moves the file, bytes and
modification time unchanged, into ``<vault>/.palace/trash/<trash id>/``, under
the same vault-relative path it had (``work/plan.md`` becomes
``.palace/trash/t-1a2b3c4d/work/plan.md``).  Next to it, ``trash.json``
records when and by whom it was deleted and which palace drawers held it.
``Ompa.restore_note`` moves it back.

Why ``.palace``: it is OMPA's own folder in each vault, so the trash travels
with the vault (sync, backup), a personal vault's deleted notes stay in the
personal vault, and every walk of the vault for notes already leaves it out
(:data:`ompa.vault.ALWAYS_EXCLUDED`), so a trashed note is never searched,
turned into facts, baselined or expired as a live note.  Obsidian's own
``.trash`` folder was not used: Obsidian may empty it by its own settings, and
it has no record to restore from.

Nothing here empties the trash by itself; ``Ompa.empty_trash`` does, on
request, and retention rules and ``forget`` reach into it (see ``core.py``).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TRASH_DIR = "trash"  # under .palace
ENTRY_FILE = "trash.json"
TRASH_ID = re.compile(r"t-[0-9a-f]{8}\Z")


def note_path_problem(rel: str) -> str | None:
    """Why ``rel`` (vault-relative, ``/`` separators) cannot be a note OMPA deletes, or None."""
    parts = [p for p in rel.split("/") if p]
    if not parts:
        return "no note path given"
    if ".." in parts:
        return f"{rel!r} is outside the vault"
    if any(p.startswith(".") for p in parts):
        return f"{rel!r} is in a hidden folder or is a hidden file; only notes can be deleted"
    if not parts[-1].lower().endswith(".md") or len(parts[-1]) <= 3:
        return f"{rel!r} is not a note (a .md file)"
    return None


def move_no_clobber(src: Path, dst: Path) -> None:
    """Move a file to ``dst``, which must not exist; bytes and mtime are kept.

    A hard link fails when ``dst`` exists, so an existing file is never
    replaced, even by a writer that appears between a check and the move.
    Where the file system has no hard links, the file is copied to a file
    created exclusively, then removed.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        with open(src, "rb") as f, open(dst, "xb") as g:
            try:
                shutil.copyfileobj(f, g)
                g.close()
                shutil.copystat(src, dst)
            except BaseException:
                # The copy is partial or lacks its mtime: remove it (it was
                # created here, exclusively) and keep the source.
                g.close()
                os.unlink(dst)
                raise
    os.unlink(src)


@dataclass
class TrashEntry:
    """One deleted note in a vault's trash."""

    id: str
    vault: str
    dir: Path
    note: Path | None  # the note file, or None if forget() erased it
    rel: str | None  # its vault-relative path, as it will be restored
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "trash_id": self.id,
            "vault": self.vault,
            "path": self.rel,
            "deleted_at": self.meta.get("deleted_at"),
            "deleted_by": self.meta.get("deleted_by"),
            "bytes": self.note.stat().st_size if self.note is not None else None,
        }


# A Windows directory junction (NTFS mount point), as ``os.lstat`` reports it.
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def is_link(p: Path) -> bool:
    """True if ``p`` is a symbolic link or a Windows directory junction.

    A junction can lead outside the vault like a symbolic link, but
    ``Path.is_symlink`` is False for it.  Python 3.12 has
    ``os.path.isjunction``; before that, on Windows, the reparse tag of
    ``os.lstat`` tells.  Only the junction tag counts, so other reparse
    points (cloud placeholders, for example) are not refused.
    """
    if p.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return bool(isjunction(p))
    try:
        tag = getattr(os.lstat(p), "st_reparse_tag", 0)
    except OSError:
        return False
    return tag == _IO_REPARSE_TAG_MOUNT_POINT


class Trash:
    """The trash folder of one vault: ``<vault>/.palace/trash/``."""

    def __init__(self, vault_path: Path | str, vault: str = "shared"):
        self.root = Path(vault_path).resolve()
        self.dir = self.root / ".palace" / TRASH_DIR
        self.vault = vault

    def _linked(self) -> bool:
        """True if the trash folder or ``.palace`` is a symbolic link or junction.

        Such a link may lead outside the vault, so nothing reads, moves or
        removes through it: the trash then reads as empty and writes raise.
        """
        return is_link(self.dir) or is_link(self.dir.parent)

    def _check_not_linked(self) -> None:
        if self._linked():
            raise OSError(
                f"{self.dir} is a symbolic link or junction; refusing to move a note through it"
            )

    # ----------------------------------------------------------------- read

    def _entry(self, d: Path) -> TrashEntry:
        meta: dict[str, Any] = {}
        try:
            loaded = json.loads((d / ENTRY_FILE).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta = loaded
        except (OSError, ValueError):
            pass
        notes = []
        for dirpath, dirnames, filenames in os.walk(d):
            dirnames.sort()
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                if p.parent == d and fn == ENTRY_FILE:
                    continue
                notes.append(p)
        note = rel = None
        if len(notes) == 1 and not notes[0].is_symlink():
            note = notes[0]
            rel = note.relative_to(d).as_posix()
        return TrashEntry(d.name, self.vault, d, note, rel, meta)

    def entries(self) -> list[TrashEntry]:
        """Every entry, newest first."""
        if self._linked() or not self.dir.is_dir():
            return []
        found = [
            self._entry(d)
            for d in self.dir.iterdir()
            if d.is_dir() and not is_link(d) and TRASH_ID.match(d.name)
        ]
        return sorted(
            found, key=lambda e: (str(e.meta.get("deleted_at") or ""), e.id), reverse=True
        )

    def get(self, trash_id: str) -> TrashEntry | None:
        if not isinstance(trash_id, str) or not TRASH_ID.match(trash_id):
            return None
        d = self.dir / trash_id
        if self._linked() or not d.is_dir() or is_link(d):
            return None
        return self._entry(d)

    # ---------------------------------------------------------------- write

    def put(self, note: Path, rel: str, meta: dict) -> TrashEntry:
        """Move ``note`` into a new entry, recording ``meta``."""
        self._check_not_linked()
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        while True:
            trash_id = "t-" + secrets.token_hex(4)
            d = self.dir / trash_id
            try:
                d.mkdir(mode=0o700)
                break
            except FileExistsError:
                continue
        entry = TrashEntry(trash_id, self.vault, d, d / rel, rel, {"id": trash_id, **meta})
        try:
            self.write_meta(entry)
            move_no_clobber(note, d / rel)
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return entry

    def write_meta(self, entry: TrashEntry) -> None:
        path = entry.dir / ENTRY_FILE
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entry.meta, f, indent=2, sort_keys=True)
        os.replace(tmp, path)

    def take(self, entry: TrashEntry, dest: Path) -> None:
        """Move the entry's note to ``dest`` (which must not exist) and drop the entry."""
        if entry.note is None:
            raise FileNotFoundError(f"trash entry {entry.id} holds no note")
        self._check_not_linked()
        move_no_clobber(entry.note, dest)
        self.purge(entry)

    def purge(self, entry: TrashEntry) -> None:
        """Remove the entry for good."""
        self._check_not_linked()
        shutil.rmtree(entry.dir)

    def rename(self, entry: TrashEntry, new_rel: str) -> None:
        """Move the entry's note to another path inside the entry (used by forget)."""
        if entry.note is None or new_rel == entry.rel:
            return
        self._check_not_linked()
        move_no_clobber(entry.note, entry.dir / new_rel)
        # drop the folders the old path left empty
        parent = entry.note.parent
        while parent != entry.dir and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
        entry.note, entry.rel = entry.dir / new_rel, new_rel

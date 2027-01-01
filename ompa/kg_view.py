"""
Draw a knowledge graph as one HTML page that works offline.

The page is a file, not a server: nothing listens on a port, nothing is
fetched, and it can be kept or deleted like any other file. Everything in it
that came from notes is carried as JSON and shown as text. A content security
policy allows only this page's own script and style, each by its hash, so text
from a note cannot run or load anything.

This module and ``kg_view.html`` are the same in jmiaie/locus and jmiaie/ompa,
so the two tools look and behave alike: change both. Each tool's CLI supplies
the facts.
"""

from __future__ import annotations

import base64
import contextlib
import difflib
import hashlib
import html
import json
import logging
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

logger = logging.getLogger(__name__)

#: The page's file name in the tool's own folder, beside the graph. Files being
#: written have the same start, so a rule for ``kg-view.html*`` covers every copy made there.
PAGE_NAME = "kg-view.html"

_MARK = '<meta name="generator" content="kg-view">'

#: (subject, relation, object, valid_from, valid_to, source)
Fact = tuple[str, str, str, "str | None", "str | None", "str | None"]


class KGViewError(ValueError):
    """The page cannot be made; the message says what to do instead."""


def _hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def _plain(name: str) -> str:
    """A name as it is safe to print in a terminal: one line, no control codes, not too long."""
    text = "".join(c if c.isprintable() else " " for c in name[:80])
    return " ".join(text.split()) + ("..." if len(name) > 80 else "")


def pick_entity(names: Iterable[str], wanted: str) -> str:
    """The entity called ``wanted``: exactly, else the only one that differs in letter case."""
    names = set(names)
    if wanted in names:
        return wanted
    folded: dict[str, list[str]] = {}
    for name in names:
        folded.setdefault(name.casefold().strip(), []).append(name)
    want = wanted.casefold().strip()
    same = folded.get(want, [])
    if len(same) == 1:
        return same[0]
    near = same or [n for f, group in folded.items() if want and want in f for n in group]
    near = sorted(near, key=lambda n: (len(n), n))[:5]
    if not near:
        near = [n for f in difflib.get_close_matches(want, folded, 3, 0.7) for n in folded[f]]
    hint = f" Did you mean: {', '.join(map(_plain, near))}?" if near else ""
    raise KGViewError(
        f"No entity called '{_plain(wanted)}' in the graph.{hint} "
        "Leave the name out to see the whole graph."
    )


def _source(text: str) -> str:
    """A source to show: an absolute path would tell a reader about this computer, so only its end."""
    if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
        return PureWindowsPath(text).name
    return text


def build_page(
    facts: Iterable[Fact],
    *,
    title: str,
    command: str,
    focus: str | None = None,
    hide: Sequence[str] = (),
) -> str:
    """The page as text. ``hide`` names relations that start switched off."""
    names: dict[str, int] = {}
    relations: dict[str, int] = {}
    sources: dict[str, int] = {}
    merged: dict[tuple, dict[int, None]] = {}
    for subject, relation, obj, start, end, source in facts:
        key = (
            names.setdefault(subject, len(names)),
            relations.setdefault(relation, len(relations)),
            names.setdefault(obj, len(names)),
            start or None,
            end or None,
        )
        seen = merged.setdefault(key, {})
        if source:
            seen[sources.setdefault(_source(source), len(sources))] = None
    if not merged:
        raise KGViewError("The graph has no facts yet.")
    title = title.encode("utf-8", "replace").decode()
    picked = None if focus is None else names[pick_entity(names, focus)]
    hidden = [i for name, i in relations.items() if name in hide]
    data = {
        "title": title,
        "command": command,
        "made": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "focus": picked,
        # A graph made of nothing else would open empty.
        "hide": hidden if len(hidden) < len(relations) else [],
        "names": list(names),
        "relations": list(relations),
        "sources": list(sources),
        "facts": [[*key, list(seen)] for key, seen in merged.items()],
    }
    # ASCII only, and no "<": nothing in a note can close the script element.
    text = json.dumps(data, separators=(",", ":"))
    for char in "<>&":
        text = text.replace(char, f"\\u{ord(char):04x}")

    page = Path(__file__).with_name("kg_view.html").read_text(encoding="utf-8")
    (style,) = re.findall(r"<style>(.*?)</style>", page, re.S)
    (script,) = re.findall(r"<script>(.*?)</script>", page, re.S)
    policy = (
        f"default-src 'none'; script-src {_hash(script)}; style-src {_hash(style)}; "
        "base-uri 'none'; form-action 'none'"
    )
    fill = {"__CSP__": policy, "__TITLE__": html.escape(title), "__DATA__": text}
    return re.sub("__(CSP|TITLE|DATA)__", lambda m: fill[m.group()], page)


def write_page(path: str | Path, page: str) -> Path:
    """Write the page, readable by this user only. Never replaces a file it did not make."""
    path = Path(path)
    temp = None
    try:
        if path.exists():
            # Closed again before the replace: Windows does not replace an open file.
            with path.open("rb") as f:
                ours = _MARK.encode() in f.read(2000)
            if not ours:
                raise KGViewError(
                    f"{path} exists and is not a graph page. Pass another path to --out."
                )
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(page)
        os.replace(temp, path)
        temp = None
    except OSError as e:
        raise KGViewError(f"Cannot write {path} ({e.strerror}). Pass another path to --out.") from e
    finally:
        if temp is not None:
            with contextlib.suppress(OSError):
                os.unlink(temp)
    return path


def remove_page(folder: str | Path) -> None:
    """Delete the page drawn in ``folder``, with anything a stopped run left beside it.

    Called when facts are erased, because the page is a readable copy of them.
    A page that cannot be deleted is reported and does not stop the erasure.
    """
    for path in Path(folder).glob(f"{PAGE_NAME}*"):
        try:
            path.unlink()
        except OSError as e:
            logger.warning("Delete %s yourself: it may show erased facts (%s)", path, e.strerror)


def open_page(path: Path) -> bool:
    """Open the page in the user's browser, if this computer has a desktop to show it on.

    Without one, ``webbrowser`` would start a text browser in the terminal, and
    over SSH the page would open on a screen that nobody is looking at.
    """
    desktop = sys.platform in ("win32", "darwin") or any(
        os.environ.get(v) for v in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER")
    )
    if not desktop or os.environ.get("SSH_CONNECTION"):
        return False
    import webbrowser

    try:
        return webbrowser.open(path.resolve().as_uri())
    except (webbrowser.Error, OSError):
        return False

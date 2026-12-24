"""
Provenance / citations for retrieval results (audit-memory).

A citation pins a search hit to *exact bytes*: the note path, the line and
byte span of the matched chunk, the SHA-256 of the note content the span was
read from, and author / time metadata.  Citations are computed when a result
is returned, from the note file itself, so they always describe the content a
reader can open and re-hash.  ``stale=True`` means the note changed after it
was indexed (the score may describe older text; the span describes the
current file).  A search excerpt comes from the search index, which can lag
behind the file; ``Ompa.search`` compares the indexed text of each hit with the
file and builds the excerpt from the file when they differ, so the excerpt
and ``content_sha256`` describe the same content.

Times: ``recorded_at`` is transaction time (when the content was written, from
the audit log when enabled, else the file mtime); ``valid_from`` /
``valid_to`` are valid time from the note's frontmatter (``date`` /
``valid_from`` and ``valid_to`` / ``expires``).
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .semantic import CHUNK_WORDS

_FM_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)
_WORD_RE = re.compile(r"\S+")
# A frontmatter block that opens a note's body (matched at a position, not \A).
_INNER_FM_RE = re.compile(r"---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


def _frontmatter_fields(text: str) -> tuple[dict, int]:
    """Cheap scalar frontmatter read (no YAML dependency).  Returns (fields, body_offset)."""
    m = _FM_RE.match(text)
    if not m:
        return {}, 0
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line or line.startswith((" ", "\t", "-")):
            continue
        k, _, v = line.partition(":")
        v = v.strip().strip("'\"")
        if v:
            out[k.strip().lower()] = v
    return out, m.end()


def _past_inner_block(text: str, body_off: int) -> int:
    """``body_off`` moved past a second frontmatter block that opens the body.

    ``ao_write`` before 1.5.0 stored content that began with its own
    ``---`` block as body text, so such notes have two blocks.  Excerpts skip
    the inner one too, when YAML's safe loader reads it as a mapping.
    """
    if not body_off:
        return body_off
    m = _INNER_FM_RE.match(text, _body_start(text, body_off))
    if not m:
        return body_off
    # Skipped only when it reads as a YAML mapping, as Ompa.write decides
    # (a block that does not parse, or a horizontal rule, is body text).
    import yaml

    try:
        fields = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return body_off
    return m.end() if isinstance(fields, dict) else body_off


def _span(text: str, start: int, end: int) -> dict:
    return {
        "line_start": text.count("\n", 0, start) + 1,
        "line_end": text.count("\n", 0, max(start, end - 1)) + 1,
        "byte_start": len(text[:start].encode("utf-8")),
        "byte_end": len(text[:end].encode("utf-8")),
    }


def _chunk_span(text: str, chunk_index: int) -> tuple[int, int] | None:
    """Char span of the chunk starting at word ``chunk_index`` (CHUNK_WORDS-word chunks)."""
    start = end = None
    last = chunk_index + CHUNK_WORDS - 1
    for n, m in enumerate(_WORD_RE.finditer(text)):
        if n == chunk_index:
            start = m.start()
        if n >= chunk_index:
            end = m.end()
        if n >= last:
            break
    return (start, end) if start is not None else None


def _body_start(text: str, body_off: int) -> int:
    """Offset of the first non-blank character of the body (``body_off`` if none)."""
    i = body_off
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i if i < len(text) else body_off


def body_excerpt(
    path: str | Path,
    excerpt: str,
    chunk_index: int | None = None,
    *,
    text: str | None = None,
) -> str:
    """``excerpt`` without the note's YAML frontmatter.

    ``text`` is the note as ``Path.read_text`` returns it, when the caller has
    already read it; otherwise the note is read here.

    Search excerpts come from the indexed text, which includes the
    frontmatter: a keyword snippet of a short note was the whole file, fence
    and tags included (2026-12-11 smoke test, O6), and a semantic chunk starts
    with the frontmatter's words.  ``ao_retrieve`` already returned the body
    only; this gives search the same.  The excerpt is unchanged when the note
    has no frontmatter, when it does not overlap it, or when it cannot be
    found in the file (for example a contextual-index prefix, see below).
    """
    if text is None:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return excerpt
    _, body_off = _frontmatter_fields(text)
    body_off = _past_inner_block(text, body_off)
    if body_off == 0 or not excerpt:
        return excerpt
    start = _body_start(text, body_off)
    if chunk_index is not None:
        # A semantic chunk: words chunk_index .. chunk_index + CHUNK_WORDS of
        # the whole file, joined by spaces (see semantic._chunk_texts).
        fm_words = len(text[:body_off].split())
        if chunk_index >= fm_words:
            return excerpt
        if chunk_index + CHUNK_WORDS <= fm_words:
            # The whole chunk is frontmatter (a long YAML header).  Its
            # citation points into the frontmatter, so show that text: a
            # negative slice bound below would pick unrelated body words.
            return excerpt
        words = text[body_off:].split()[: chunk_index + CHUNK_WORDS - fm_words]
        joined = " ".join(words)
        return joined[:300] + "..." if len(joined) > 300 else joined
    lead, trail = excerpt.startswith("..."), excerpt.endswith("...")
    core = excerpt[3 if lead else 0 : len(excerpt) - 3 if trail else None]
    i = text.find(core) if core.strip() else -1
    if i >= 0:
        end = i + len(core)
        if i >= body_off:
            return excerpt
        if end <= start:  # the match was in the frontmatter only (a tag, the date)
            body = text[start:]
            return body[:300] + "..." if len(body) > 300 else body
        return text[start:end] + ("..." if trail else "")
    # Not found as one piece (a contextual-index prefix comes first): keep
    # what follows the body's first words if the frontmatter fence precedes them.
    probe = text[start : start + 40].split("\n", 1)[0]
    j = excerpt.find(probe) if probe else -1
    if j > 0 and "---" in excerpt[:j]:
        return excerpt[j:]
    return excerpt


def _query_span(text: str, body_off: int, excerpt: str | None, query: str | None):
    """Char span of the line with the most query words (else the excerpt's line)."""
    words = {w.lower() for w in re.findall(r"\w+", query or "") if len(w) > 2}
    if words:
        best, best_n, pos = None, 0, 0
        for line in text[body_off:].splitlines(keepends=True):
            low = line.lower()
            n = sum(1 for w in words if w in low)
            if n > best_n:
                s = body_off + pos
                best, best_n = (s, s + len(line.rstrip("\r\n"))), n
                if n == len(words):
                    break
            pos += len(line)
        if best is not None:
            return best
    probe = (excerpt or "").replace("...", " ").strip()
    frag = " ".join(probe.split()[:6])
    i = text.find(frag, body_off) if frag else -1
    if i >= 0:
        ls = text.rfind("\n", 0, i) + 1
        le = text.find("\n", i)
        return ls, (le if le >= 0 else len(text))
    return body_off, len(text)


def read_note(path: str | Path) -> tuple[bytes, os.stat_result]:
    """The bytes of the note at ``path`` and the ``stat`` of the file they came from.

    One open, so the two describe the same file even if it is replaced meanwhile.
    Raises ``OSError`` if the note cannot be read.
    """
    with open(path, "rb") as f:
        raw = f.read()
        st = os.fstat(f.fileno())
    return raw, st


def cite(
    path: str | Path,
    *,
    chunk_index: int | None = None,
    excerpt: str | None = None,
    query: str | None = None,
    indexed_sig: list[int] | None = None,
    recorded: dict | None = None,
    raw: bytes | None = None,
    stat_result: os.stat_result | None = None,
) -> dict | None:
    """Build a citation for a hit in ``path`` (None if the file is unreadable).

    ``recorded`` is the latest audit record for the note (``{"ts", "actor", "digest"}``).
    ``raw`` and ``stat_result`` are the note's bytes and ``os.stat`` result when
    the caller has already read them; otherwise the note is read here.
    """
    p = Path(path)
    if raw is None or stat_result is None:
        try:
            raw, stat_result = read_note(p)
        except OSError:
            return None
    st = stat_result
    text = raw.decode("utf-8", errors="replace")
    fields, body_off = _frontmatter_fields(text)
    span = _chunk_span(text, chunk_index) if chunk_index is not None else None
    if span is not None and body_off and span[0] < body_off < span[1]:
        # The excerpt shown is the body part of the chunk (body_excerpt), so
        # the span starts where the body does.
        span = (_body_start(text, body_off), span[1])
    if span is None:
        span = _query_span(text, body_off, excerpt, query)
    sha = hashlib.sha256(raw).hexdigest()
    cit = {
        "path": str(p),
        **_span(text, *span),
        "content_sha256": sha,
        "author": fields.get("author") or fields.get("agent"),
        "recorded_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(
            timespec="seconds"
        ),
        "recorded_source": "mtime",
        "valid_from": fields.get("valid_from") or fields.get("date"),
        "valid_to": fields.get("valid_to") or fields.get("expires"),
        "stale": bool(indexed_sig) and list(indexed_sig) != [st.st_mtime_ns, st.st_size],
    }
    if recorded:
        cit["recorded_at"] = recorded.get("ts")
        cit["recorded_source"] = "audit"
        cit["recorded_by"] = recorded.get("actor")
        cit["author"] = cit["author"] or recorded.get("actor")
        cit["audited_sha256"] = recorded.get("digest")
        cit["matches_audit"] = recorded.get("digest") == sha
    return cit

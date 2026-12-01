"""
Date-aware ranking (opt-in) — relative-date parser + time-window boost.

Pure standard library.  Used by ``Ompa.search(..., temporal=True)``.

The parser recognises **point-in-time** references only ("two weeks ago",
"last Tuesday", "yesterday", "last weekend", "last week", "last month") and
turns them into inclusive ``(start, end)`` date windows relative to a
reference date.

Narrowing vs. the research prototype (decided post-hoc, after the prototype
showed small losses on multi-session / single-session-user questions with
broad ranges):

* Duration ranges are **not** recognised: "past/last N days|weeks|months|
  years", "past few months", "last two months", "past month", "past year",
  "over the past few weeks" etc. produce no window.
* Any window wider than ``MAX_WINDOW_DAYS`` (end - start) is dropped, which
  removes e.g. "two years ago".

The ranking stage fuses the normal ranked document list with the sub-list of
documents dated inside a window (reciprocal rank fusion, k=60, equal
weights).  Undated documents are never boosted, and there is deliberately no
general recency prior (measured as strongly harmful).
"""

from __future__ import annotations

import calendar
import contextlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

__all__ = [
    "MAX_WINDOW_DAYS",
    "RRF_K",
    "NoteDateCache",
    "TimeQuery",
    "anchor_window",
    "parse_date_prefix",
    "parse_reference_date",
    "parse_relative_windows",
    "parse_time_query",
    "read_frontmatter_date",
    "rerank_by_time",
]

MAX_WINDOW_DAYS = 45
RRF_K = 60

_UNIT = {"day": 1, "week": 7, "month": 30, "year": 365}
_TOL = {"day": 1, "week": 3, "month": 10, "year": 45}
_NUM = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "a couple of": 2,
    "couple of": 2,
    "a few": 3,
    "few": 3,
}
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

_AGO_RE = re.compile(
    r"\b(\d+|a couple of|couple of|a few|few|an|a|one|two|three|four|five|six|seven|"
    r"eight|nine|ten)\s+(day|week|month|year)s?\s+ago\b",
    re.IGNORECASE,
)
_LAST_WEEKDAY_RE = re.compile(r"\blast\s+(" + "|".join(_WEEKDAYS) + r")\b", re.IGNORECASE)
_YESTERDAY_RE = re.compile(r"\byesterday\b", re.IGNORECASE)
_LAST_WEEKEND_RE = re.compile(r"\blast\s+weekend\b", re.IGNORECASE)
_LAST_WEEK_RE = re.compile(r"\blast\s+week\b", re.IGNORECASE)
_LAST_MONTH_RE = re.compile(r"\blast\s+month\b", re.IGNORECASE)
_DATE_PREFIX_RE = re.compile(r"(\d{4})[-/](\d{2})[-/](\d{2})")


def _days(n: int) -> timedelta:
    return timedelta(days=n)


def parse_relative_windows(query: str, reference: date) -> list[tuple[date, date]]:
    """Return inclusive ``(start, end)`` windows for point-in-time references.

    Rules (case-insensitive, word boundaries; ``n`` from digits or words):

    1. ``N (day|week|month|year)s? ago`` -> centre ``ref - n*UNIT``,
       half-width ``min(TOL * (n if unit != day else 1), 2*TOL)``.
    2. ``last <weekday>`` -> the most recent such weekday strictly before
       ``ref``, +/- 1 day.
    3. ``yesterday`` -> ``(ref - 2, ref)``.
    4. ``last weekend`` -> the most recent Saturday strictly before ``ref``,
       ``(sat - 1, sat + 2)``.
    5. ``last week`` -> ``(ref - 11, ref - 3)``.
    6. ``last month`` -> ``(ref - 45, ref - 15)``.

    Windows wider than ``MAX_WINDOW_DAYS`` are dropped.  Returns ``[]`` when
    nothing matches; never raises.
    """
    try:
        if not isinstance(query, str) or not query:
            return []
        if isinstance(reference, datetime):
            reference = reference.date()
        if not isinstance(reference, date):
            return []
        ref = reference
        windows: list[tuple[date, date]] = []

        def add(start_off: int, end_off: int) -> None:
            # Offsets in days relative to ref; out-of-range dates are skipped.
            with contextlib.suppress(OverflowError, ValueError):
                windows.append((ref + _days(start_off), ref + _days(end_off)))

        for m in _AGO_RE.finditer(query):
            word = m.group(1).lower()
            n = int(word) if word.isdigit() else _NUM[word]
            unit = m.group(2).lower()
            centre = -n * _UNIT[unit]
            half = min(_TOL[unit] * (n if unit != "day" else 1), 2 * _TOL[unit])
            add(centre - half, centre + half)

        for m in _LAST_WEEKDAY_RE.finditer(query):
            wd = _WEEKDAYS.index(m.group(1).lower())
            delta = (ref.weekday() - wd) % 7 or 7
            add(-delta - 1, -delta + 1)

        if _YESTERDAY_RE.search(query):
            add(-2, 0)

        if _LAST_WEEKEND_RE.search(query):
            delta = (ref.weekday() - 5) % 7 or 7
            add(-delta - 1, -delta + 2)

        if _LAST_WEEK_RE.search(query):
            add(-11, -3)

        if _LAST_MONTH_RE.search(query):
            add(-45, -15)

        return [(a, b) for a, b in windows if (b - a).days <= MAX_WINDOW_DAYS]
    except Exception:  # the parser must never break search
        return []


def parse_date_prefix(value: Any) -> date | None:
    """Parse a leading ``YYYY-MM-DD`` or ``YYYY/MM/DD``; ``None`` if absent/invalid."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    m = _DATE_PREFIX_RE.match(value.strip().strip("'\""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_reference_date(value: str | date | datetime | None) -> date:
    """Normalise a ``reference_date`` argument (default: today).

    Accepts ``"YYYY-MM-DD"``, ``"YYYY/MM/DD"``, :class:`date` or
    :class:`datetime`.  Raises ``ValueError`` for anything else.
    """
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\s*\d{4}[-/]\d{2}[-/]\d{2}\s*", value):
        parsed = parse_date_prefix(value)
        if parsed is not None:
            return parsed
    raise ValueError(f"Invalid reference_date {value!r}: expected YYYY-MM-DD, YYYY/MM/DD or a date")


# Frontmatter is read line by line and only up to these limits.
_MAX_FM_LINES = 200
_MAX_FM_BYTES = 64 * 1024
_FM_DATE_RE = re.compile(r"^date\s*:\s*(.*?)\s*$")


def read_frontmatter_date(path: str | Path) -> date | None:
    """Return the note's YAML frontmatter ``date`` (leading date only), or ``None``.

    Reads only the frontmatter block (bounded), never the whole note.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            first = f.readline(_MAX_FM_BYTES)
            if first.lstrip("﻿").rstrip() != "---":
                return None
            read = len(first)
            for _ in range(_MAX_FM_LINES):
                line = f.readline(_MAX_FM_BYTES)
                if not line:
                    return None
                read += len(line)
                if read > _MAX_FM_BYTES:
                    return None
                stripped = line.rstrip("\r\n")
                if stripped.rstrip() in ("---", "..."):
                    return None
                m = _FM_DATE_RE.match(stripped)
                if m:
                    return parse_date_prefix(m.group(1))
    except (OSError, ValueError):
        return None
    return None


class NoteDateCache:
    """Frontmatter-date lookup cached by ``(path, mtime_ns)``.

    Only paths that resolve inside one of ``roots`` are read; anything else
    is treated as undated.
    """

    def __init__(self, roots: Sequence[str | Path] = (), max_entries: int = 50_000):
        self._roots = [Path(r).resolve() for r in roots]
        self._max = max_entries
        self._cache: dict[str, tuple[int, date | None]] = {}

    def _inside(self, p: Path) -> bool:
        return any(p == r or p.is_relative_to(r) for r in self._roots)

    def get(self, path: str | Path) -> date | None:
        try:
            p = Path(path).resolve()
            if not self._inside(p) or not p.is_file():
                return None
            mtime = p.stat().st_mtime_ns
        except (OSError, ValueError, RuntimeError):
            return None
        key = str(p)
        hit = self._cache.get(key)
        if hit is not None and hit[0] == mtime:
            return hit[1]
        value = read_frontmatter_date(p)
        if len(self._cache) >= self._max:
            self._cache.clear()
        self._cache[key] = (mtime, value)
        return value

    __call__ = get


def rerank_by_time(
    head: Sequence[Any],
    pool: Sequence[Any],
    windows: Sequence[tuple[date, date]],
    date_of: Callable[[str], date | None],
    limit: int,
    k: int = RRF_K,
) -> list[Any]:
    """Time-window boost over search results (objects with ``path``/``score``).

    ``head`` is the normal top-``limit`` result list, ``pool`` the same search
    run deeper.  Base document order = distinct paths of ``head``, then
    distinct paths of ``pool`` not in head.  If no base document is dated
    inside a window, ``head`` is returned unchanged (same list object).
    Otherwise documents are ordered by RRF over ``[base, in_window]`` (ties by
    base position); each document contributes its head entries if present,
    else its pool entries; the output is truncated to ``limit`` and each
    result's ``score`` is set to its document's fused score.
    """
    if not windows:
        return list(head) if not isinstance(head, list) else head

    groups: dict[str, list[Any]] = {}
    base: list[str] = []
    for r in head:
        if r.path not in groups:
            groups[r.path] = []
            base.append(r.path)
        groups[r.path].append(r)
    in_head = set(base)
    for r in pool:
        if r.path in in_head:
            continue
        if r.path not in groups:
            groups[r.path] = []
            base.append(r.path)
        groups[r.path].append(r)

    inw = []
    for p in base:
        d = date_of(p)
        if d is not None and any(a <= d <= b for a, b in windows):
            inw.append(p)
    if not inw:
        return head if isinstance(head, list) else list(head)

    fused = {p: 1.0 / (k + rank + 1) for rank, p in enumerate(base)}
    for rank, p in enumerate(inw):
        fused[p] += 1.0 / (k + rank + 1)
    position = {p: i for i, p in enumerate(base)}
    order = sorted(base, key=lambda p: (-fused[p], position[p]))

    out: list[Any] = []
    for p in order:
        for r in groups[p]:
            if len(out) >= limit:
                return out
            r.score = fused[p]
            out.append(r)
    return out


# ---------------------------------------------------------------------------
# Time-aware query expansion (opt-in; search(..., time_expand=True))
# ---------------------------------------------------------------------------

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_MONTH_NUM = {name.lower(): i for i, name in enumerate(_MONTHS, start=1)}
_MONTH_ALT = "|".join(_MONTHS)
_IN_MONTH_RE = re.compile(
    rf"\b(?:in|during|for)\s+(?:the\s+month\s+of\s+)?({_MONTH_ALT})(?:\s+(\d{{4}}))?\b",
    re.IGNORECASE,
)
_MONTH_OF_RE = re.compile(
    rf"\bthe\s+month\s+of\s+({_MONTH_ALT})(?:\s+(\d{{4}}))?\b",
    re.IGNORECASE,
)
_MDY_RE = re.compile(
    rf"\b({_MONTH_ALT})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_MY_RE = re.compile(rf"\b({_MONTH_ALT})\s+(\d{{4}})\b", re.IGNORECASE)
_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_BARE_MONTH_RE = re.compile(rf"({_MONTH_ALT})\b", re.IGNORECASE)
_MODIFIER_RE = re.compile(r"\b(before|after|until|since)\b", re.IGNORECASE)
_EVENT_WORD = re.compile(r"[A-Za-z][\w']*")
_EVENT_LEADING = {"the", "a", "an", "my", "our"}
_EVENT_REJECT = {"i", "we", "it", "that", "this", "today", "now", "then", "ago"}


@dataclass(frozen=True)
class TimeQuery:
    """What :func:`parse_time_query` found in one question.

    ``windows`` are inclusive date ranges to boost (already capped at
    ``MAX_WINDOW_DAYS``). ``expansions`` are month names to append to the
    keyword query. ``anchors`` are unresolved ``(kind, phrase)`` pairs such
    as ``("before", "the doctor's appointment")``; the caller resolves the
    phrase against dated notes.
    """

    windows: tuple[tuple[date, date], ...] = ()
    expansions: tuple[str, ...] = ()
    anchors: tuple[tuple[str, str], ...] = ()


def _month_span(month: int, year: int, day: int | None = None) -> tuple[date, date] | None:
    try:
        if day is not None:
            d = date(year, month, day)
            return d, d
        last = calendar.monthrange(year, month)[1]
        return date(year, month, 1), date(year, month, last)
    except (OverflowError, ValueError):
        return None


def _year_for_month(month: int, ref: date, explicit: int | None) -> int:
    """A month named without a year is the latest one that is not after ``ref``."""
    if explicit is not None:
        return explicit
    if month > ref.month:
        return ref.year - 1
    return ref.year


def _cap(windows: list[tuple[date, date]]) -> list[tuple[date, date]]:
    return [(a, b) for a, b in windows if a <= b and (b - a).days <= MAX_WINDOW_DAYS]


def anchor_window(kind: str, anchor: date) -> tuple[date, date] | None:
    """Bounded window on one side of an anchor date.

    ``before`` / ``until`` cover the ``MAX_WINDOW_DAYS`` ending the day before
    the anchor (``until`` includes the anchor day). ``after`` / ``since`` cover
    the ``MAX_WINDOW_DAYS`` starting the day after (``since`` includes it).
    Open-ended ranges stay capped: boosting every older note was measured as
    harmful on LongMemEval-S.
    """
    try:
        kind = kind.lower()
        if kind == "before":
            end = anchor - _days(1)
            start = end - _days(MAX_WINDOW_DAYS)
        elif kind == "until":
            end = anchor
            start = end - _days(MAX_WINDOW_DAYS)
        elif kind == "after":
            start = anchor + _days(1)
            end = start + _days(MAX_WINDOW_DAYS)
        elif kind == "since":
            start = anchor
            end = start + _days(MAX_WINDOW_DAYS)
        else:
            return None
        if end < start or (end - start).days > MAX_WINDOW_DAYS:
            return None
        return start, end
    except (OverflowError, ValueError):
        return None


def _windows_from_match(kind: str, windows: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Turn the period a modifier points at into one capped side-window."""
    if not windows:
        return []
    start, end = windows[0][0], windows[-1][1]
    if kind == "before":
        found = anchor_window("before", start)
    elif kind == "until":
        found = anchor_window("until", end)
    elif kind == "after":
        found = anchor_window("after", end)
    else:
        found = anchor_window("since", start)
    return [found] if found else []


def _leading_calendar(text: str, ref: date) -> tuple[int, list[tuple[date, date]]] | None:
    """A time expression at the start of ``text`` -> (chars consumed, windows)."""
    stripped = text.lstrip()
    pad = len(text) - len(stripped)
    if not stripped:
        return None

    def hit(consumed: int, found: list[tuple[date, date]]) -> tuple[int, list] | None:
        kept = _cap(found)
        if not kept:
            return None
        return pad + consumed, kept

    relative = (
        _AGO_RE,
        _LAST_WEEKEND_RE,
        _LAST_WEEK_RE,
        _LAST_MONTH_RE,
        _LAST_WEEKDAY_RE,
        _YESTERDAY_RE,
    )
    for rx in relative:
        m = rx.match(stripped)
        if not m:
            continue
        parsed = hit(m.end(), parse_relative_windows(m.group(0), ref))
        if parsed:
            return parsed

    m = _ISO_RE.match(stripped)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            d = None
        if d is not None:
            parsed = hit(m.end(), [(d, d)])
            if parsed:
                return parsed

    m = _MDY_RE.match(stripped)
    if m:
        span = _month_span(_MONTH_NUM[m.group(1).lower()], int(m.group(3)), int(m.group(2)))
        parsed = hit(m.end(), [span] if span else [])
        if parsed:
            return parsed

    m = _MY_RE.match(stripped)
    if m:
        span = _month_span(_MONTH_NUM[m.group(1).lower()], int(m.group(2)))
        parsed = hit(m.end(), [span] if span else [])
        if parsed:
            return parsed

    m = _IN_MONTH_RE.match(stripped) or _MONTH_OF_RE.match(stripped)
    if m:
        month = _MONTH_NUM[m.group(1).lower()]
        year = _year_for_month(month, ref, int(m.group(2)) if m.group(2) else None)
        span = _month_span(month, year)
        parsed = hit(m.end(), [span] if span else [])
        if parsed:
            return parsed

    m = _BARE_MONTH_RE.match(stripped)
    if m:
        month = _MONTH_NUM[m.group(1).lower()]
        span = _month_span(month, _year_for_month(month, ref, None))
        parsed = hit(m.end(), [span] if span else [])
        if parsed:
            return parsed
    return None


def _event_phrase(rest: str) -> tuple[str, int] | None:
    """A short event phrase after ``before``/``after``, and how much of ``rest`` it used."""
    m = re.match(r"\s*((?:[\w']+\s+){0,7}[\w']+)", rest)
    if not m:
        return None
    words = m.group(1).split()
    while words and words[0].lower() in _EVENT_LEADING:
        words.pop(0)
    if not words:
        return None
    if words[0].lower() in _EVENT_REJECT and len(words) < 3:
        return None
    if words[0].lower() in _MONTH_NUM:
        return None
    phrase = " ".join(words[:6])
    if len(phrase) < 4 or not _EVENT_WORD.search(phrase):
        return None
    return phrase, m.end()


def _explicit_windows(text: str, ref: date) -> list[tuple[date, date]]:
    """Month and calendar-date ranges anywhere in ``text`` (modifiers already removed)."""
    taken: list[tuple[int, int]] = []
    found: list[tuple[date, date]] = []

    def free(span: tuple[int, int]) -> bool:
        return all(span[1] <= a or span[0] >= b for a, b in taken)

    def add(match: re.Match[str], window: tuple[date, date] | None) -> None:
        if window is None or not free(match.span()):
            return
        taken.append(match.span())
        found.append(window)

    for rx in (_IN_MONTH_RE, _MONTH_OF_RE):
        for m in rx.finditer(text):
            month = _MONTH_NUM[m.group(1).lower()]
            year = _year_for_month(month, ref, int(m.group(2)) if m.group(2) else None)
            add(m, _month_span(month, year))
    for m in _MDY_RE.finditer(text):
        add(m, _month_span(_MONTH_NUM[m.group(1).lower()], int(m.group(3)), int(m.group(2))))
    for m in _ISO_RE.finditer(text):
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        add(m, (d, d))
    for m in _MY_RE.finditer(text):
        add(m, _month_span(_MONTH_NUM[m.group(1).lower()], int(m.group(2))))
    return _cap(found)


def _expansion_tokens(windows: Sequence[tuple[date, date]], query: str) -> tuple[str, ...]:
    """Month names the windows name and the query does not already contain."""
    have = {w.lower() for w in re.findall(r"\w+", query)}
    out: list[str] = []
    for start, end in windows:
        months = [start.month]
        if end.month != start.month or end.year != start.year:
            months.append(end.month)
        for month in months[:2]:
            name = _MONTHS[month - 1]
            if name.lower() in have or name in out:
                continue
            out.append(name)
            if len(out) >= 2:
                return tuple(out)
    return tuple(out)


def parse_time_query(
    query: str,
    reference: date | datetime | str | None,
    *,
    event_anchors: bool = False,
) -> TimeQuery:
    """Parse relative and explicit time references, plus ``before``/``after``.

    Recognises everything :func:`parse_relative_windows` does, and also
    ``in March``, ``in March 2023``, ``March 15, 2023``, ``2023-03-15``,
    ``the month of February``, and ``before``/``after``/``until``/``since``
    applied to one of those. ``before <event>`` is returned in
    ``TimeQuery.anchors`` only when ``event_anchors`` is true; it is not
    guessed into a window here. ``how many weeks ago`` (no number) is left
    alone. Never raises.
    """
    try:
        if not isinstance(query, str) or not query:
            return TimeQuery()
        ref: date | datetime | str | None = reference
        if not isinstance(ref, date):
            ref = parse_reference_date(reference)
        if isinstance(ref, datetime):
            ref = ref.date()

        windows: list[tuple[date, date]] = []
        anchors: list[tuple[str, str]] = []
        consumed: list[tuple[int, int]] = []
        cursor = 0
        for m in _MODIFIER_RE.finditer(query):
            if m.start() < cursor:
                continue
            kind = m.group(1).lower()
            rest = query[m.end() :]
            lead = _leading_calendar(rest, ref)
            if lead is not None:
                used, period = lead
                windows.extend(_windows_from_match(kind, period))
                consumed.append((m.start(), m.end() + used))
                cursor = m.end() + used
                continue
            if event_anchors:
                phrase = _event_phrase(rest)
                if phrase is not None:
                    text, used = phrase
                    anchors.append((kind, text))
                    consumed.append((m.start(), m.end() + used))
                    cursor = m.end() + used

        masked = list(query)
        for start, end in consumed:
            for i in range(start, min(end, len(masked))):
                masked[i] = " "
        residual = "".join(masked)
        windows.extend(parse_relative_windows(residual, ref))
        windows.extend(_explicit_windows(residual, ref))
        uniq: list[tuple[date, date]] = []
        for w in windows:
            if w not in uniq:
                uniq.append(w)
        return TimeQuery(tuple(uniq), _expansion_tokens(uniq, query), tuple(anchors))
    except Exception:
        return TimeQuery()

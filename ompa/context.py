"""Extractive context prepended to a note before keyword indexing.

Opt-in via ``KeywordIndex(contextual=True)`` or ``Ompa(contextual_index=True)``.
The note on disk is not modified, and nothing is generated: the prefix is the
file name, the first heading (or the file stem) as a title, and the frontmatter
``date`` written as an ISO date and as a month name. Keyword search can then
match "March" against a note that only records the date.
"""

from __future__ import annotations

import re
from pathlib import Path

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
_FM_DATE = re.compile(r"^date\s*:\s*['\"]?(\d{4})[-/](\d{2})[-/](\d{2})", re.MULTILINE)
_HEADING = re.compile(r"^#{1,3}\s+(\S.*?)\s*$", re.MULTILINE)


def extractive_context(path: Path | str, text: str) -> str:
    """A short prefix for ``text`` of the note at ``path``. Always ends with a blank line."""
    path = Path(path)
    title = path.stem.replace("_", " ").replace("-", " ")
    body = text
    stripped = text.lstrip("\ufeff")
    if stripped.startswith("---"):
        end = stripped.find("\n---", 3)
        if end != -1:
            body = stripped[end + 4 :]
    heading = _HEADING.search(body)
    if heading:
        title = heading.group(1).strip()[:120]
    lines = [f"source: {path.name}", f"title: {title}"]
    found = _FM_DATE.search(text[:8192])
    if found:
        year, month_s, day_s = int(found.group(1)), int(found.group(2)), int(found.group(3))
        if 1 <= month_s <= 12 and 1 <= day_s <= 31:
            month = _MONTHS[month_s - 1]
            lines.append(f"date: {year:04d}-{month_s:02d}-{day_s:02d} {month} {day_s}, {year}")
    return "\n".join(lines) + "\n\n"

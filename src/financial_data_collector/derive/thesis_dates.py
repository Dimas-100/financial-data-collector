"""The day each thesis was last reviewed, read off the investing repo's thesis frontmatter (read-only).

`read(content_dir)` gives {ticker: last_reviewed} from `theses/*.md` of the investing folder
(`[sources.investing] content_dir`), going over the files as `universe.read_investing_tickers` does: every `*.md`,
sorted, a name starting with `_` (the templates, the index) and README left out, each read as UTF-8 with bad bytes
replaced. A file is a name's only when a ticker names it (`symbols.ticker_stem` of the file stem, the one rule:
`BRK.B.md` is BRK.B, `lower.md` is no name). `last_reviewed` is read from the frontmatter only (the block between a
first line `---` and the next `---`), a YAML comment after it and quotes round it allowed, and kept only when it is a
real day spelled `YYYY-MM-DD`. A missing folder, a file that cannot be read, no frontmatter, no field or a bad date
gives no entry, never an error. Of a thesis nothing else is read: no reason, no conviction, no word of it.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from ..symbols import ticker_stem

FOLDER = "theses"
FIELD = "last_reviewed"
_LINE = re.compile(rf"^{FIELD}:(.*)$")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _frontmatter(text: str) -> list[str] | None:
    """The lines between the opening `---` and the closing one, or None when the file has no closed frontmatter."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return lines[1:i]
    return None


def _day(raw: str) -> str | None:
    """A `last_reviewed` value as an ISO day, or None: a trailing ` # comment` and one pair of quotes are taken off."""
    value = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1].strip()
    if not _DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def reviewed(text: str) -> str | None:
    """The `last_reviewed` day of one thesis's text, or None."""
    for line in _frontmatter(text) or []:
        m = _LINE.match(line)
        if m:
            return _day(m.group(1))
    return None


def read(content_dir: Path | None) -> dict[str, str]:
    """{ticker: last_reviewed} of every thesis that names one; {} without the folder. Never raises on a file."""
    if not content_dir:
        return {}
    folder = Path(content_dir) / FOLDER
    if not folder.is_dir():
        return {}
    out: dict[str, str] = {}
    for p in sorted(folder.glob("*.md")):
        if p.name.startswith("_") or p.name.upper() == "README.MD":
            continue
        symbol = ticker_stem(p.stem)
        if symbol is None or symbol in out:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        day = reviewed(text)
        if day is not None:
            out[symbol] = day
    return out

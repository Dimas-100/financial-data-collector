"""The long market record: S&P 500 closes since 1927, FRED's rates and recessions, Robert Shiller's monthly file.

Three feeds, each on its own. Nothing here stores anything: the `market` sync step writes what these return."""
from __future__ import annotations

import html
import math
import re
from datetime import date, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urljoin, urlsplit

from ..http import Fetch
from ..models import IndexClose, MacroObservation, ShillerMonth
from . import macro

# ---- S&P 500 closes (the price index as traded, no dividends) ----

INDEX = "^GSPC"
# The index's first close at Yahoo. The statistics begin with 1950; the closes before it are what an all-time
# high is measured against (1929's was not passed until 1954) and give 1950 a prior year-end.
INDEX_START = "1927-12-30"
INDEX_REFRESH_DAYS = 30      # later runs re-read this far back


def index_start(last_date: str | None, today: date, first_date: str | None = None) -> str:
    """Where the next fetch of closes starts: the whole record when none is stored, or when what is stored begins
    after the index's first close (`first_date`, the oldest stored close: an all-time high is one only against
    every close since 1927, so a record that begins later is read whole again); else the last 30 days, or from the
    newest stored close (`last_date`) when that is older: a stretch of more than 30 days with no fetch leaves no
    hole, since the next one reaches back to where the record stops."""
    if last_date is None or (first_date is not None and first_date > INDEX_START):
        return INDEX_START
    return min(last_date, (today - timedelta(days=INDEX_REFRESH_DAYS)).isoformat())


def index_closes(start: str, yf=None) -> list[IndexClose]:
    """The index's daily closes from `start`. `yf` is the yfinance module (tests pass a stand-in)."""
    if yf is None:
        import yfinance as yf  # imported lazily: slow, and tests never need it

    hist = yf.Ticker(INDEX).history(start=start, auto_adjust=False)
    closes: list[IndexClose] = []
    for idx, row in hist.iterrows():
        close = row.get("Close")
        if close is None or (isinstance(close, float) and math.isnan(close)):
            continue
        closes.append(IndexClose(idx.strftime("%Y-%m-%d"), float(close)))
    return closes


# ---- FRED history series: its own tuple and its own start, apart from macro.SERIES ----

# The 10-year yield and the 3-month bill (monthly), their spread (daily), NBER recession months.
HISTORY_SERIES = ("GS10", "TB3MS", "T10Y3M", "USREC")
HISTORY_START = "1919-01-01"   # FRED answers from each series' own first month
HISTORY_REFRESH_DAYS = 400     # later runs re-read this far back, which picks up FRED's revisions


def series_start(last_date: str | None, today: date) -> str:
    """Where one series' next fetch starts: the whole record when it has no rows (`last_date`, its newest stored
    observation, is None); else the last 400 days, or from that newest observation when it is older, so a series
    not fetched for longer than that has no hole."""
    if last_date is None:
        return HISTORY_START
    return min(last_date, (today - timedelta(days=HISTORY_REFRESH_DAYS)).isoformat())


def history_series(api_key: str, fetch: Callable[[str], dict], starts: dict[str, str]) -> list[MacroObservation]:
    """Every history series, each from its own start in `starts` (the whole record for one not named there).
    `fetch(url) -> dict` is the parsed JSON. A series that fails does not stop the others: after all are tried,
    any failure raises MacroError (key scrubbed) carrying what did arrive, as macro.collect_series does it."""
    return macro.collect_series(api_key, fetch, {s: starts.get(s, HISTORY_START) for s in HISTORY_SERIES})


# ---- Shiller's file ----

# His page, not the file: each monthly upload gets a new address, and the old ones keep answering with the old
# file (so does http://www.econ.yale.edu/~shiller/data/ie_data.xls, which stopped in October 2023).
SHILLER_URL = "https://shillerdata.com/"
SHILLER_GLOB = "ie_data*.xls"
SHILLER_NAME = "ie_data.xls"   # the name his own upload has; a browser's second copy is "ie_data (1).xls"
SHILLER_EVERY_DAYS = 25      # he publishes monthly
SHILLER_SHEET = "Data"
# Our field -> his column header, matched case-insensitively after stripping.
_SHILLER_COLUMNS = {"price": "P", "dividend": "D", "earnings": "E", "cpi": "CPI", "cape": "CAPE"}
_HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)


def is_shiller_file(path: Path) -> bool:
    """A file the inbox leaves for the market step: his file under the name it downloads as."""
    return fnmatchcase(Path(path).name.lower(), SHILLER_GLOB.lower())


def shiller_link(page: bytes) -> str:
    """The address of his file, read off the page at SHILLER_URL: an https link whose file name is his file's
    (`is_shiller_file`). Of several, the one named exactly `ie_data.xls` is taken before any other (an older copy
    kept beside it, "ie_data (1).xls"), else the first. A link that is not https is never followed."""
    found: list[tuple[str, str]] = []                # (the file's name, its address), in the page's order
    for href in _HREF.findall(page.decode("utf-8", errors="replace")):
        link = urljoin(SHILLER_URL, html.unescape(href))
        parts = urlsplit(link)
        name = Path(unquote(parts.path)).name
        if parts.scheme == "https" and is_shiller_file(Path(name)):
            found.append((name.lower(), link))
    if not found:
        raise ValueError(f"no https link to {SHILLER_GLOB} on {SHILLER_URL}")
    return next((link for name, link in found if name == SHILLER_NAME), found[0][1])


def shiller_file(fetch: Fetch) -> bytes:
    """His newest file as bytes: the page, then the file it links to."""
    return fetch(shiller_link(fetch(SHILLER_URL, None)), None)


def xls_rows(data: bytes) -> list[list]:
    """Every row of the file's data sheet, cells as xlrd gives them (a number is a float, an empty cell '')."""
    import xlrd  # imported lazily: only his file needs it

    sheet = xlrd.open_workbook(file_contents=data).sheet_by_name(SHILLER_SHEET)
    return [sheet.row_values(i) for i in range(sheet.nrows)]


def _text(cell: object) -> str:
    return cell.strip().lower() if isinstance(cell, str) else ""


def _number(cell: object) -> float | None:
    """A cell's number; None for a blank, a text such as "NA", or a NaN."""
    if isinstance(cell, bool) or not isinstance(cell, (int, float)) or math.isnan(cell):
        return None
    return float(cell)


def _cell(row: list, col: int) -> float | None:
    return _number(row[col]) if col < len(row) else None


def shiller_rows(rows: list[list]) -> list[ShillerMonth]:
    """His months, in the file's order and units. The header row is the one whose first cell is "Date"; the
    columns are found by their header text; every later row whose Date is a number is a month. A cell he leaves
    blank (his newest months have a price and no dividend or earnings yet) is None, never zero."""
    head = next((i for i, row in enumerate(rows) if row and _text(row[0]) == "date"), None)
    if head is None:
        raise ValueError('no header row (first cell "Date")')
    names = [_text(c) for c in rows[head]]
    missing = [h for h in _SHILLER_COLUMNS.values() if h.lower() not in names]
    if missing:
        raise ValueError(f"no column {', '.join(missing)} in the header row")
    cols = {field: names.index(h.lower()) for field, h in _SHILLER_COLUMNS.items()}   # the first with that text
    months: list[ShillerMonth] = []
    for row in rows[head + 1:]:
        stamp = _number(row[0]) if row else None
        if stamp is None:
            continue
        year = int(stamp)
        month = round((stamp - year) * 100)    # he writes 1871.01 for January and 1871.1 for October
        if not 1 <= month <= 12:
            continue
        months.append(ShillerMonth(f"{year:04d}-{month:02d}", **{f: _cell(row, c) for f, c in cols.items()}))
    return months

"""The workbooks: one Excel file per name, `<SYMBOL>.xlsx`, rebuilt by the sync's last step (`workbook`).

A workbook is a view. It is built from the warehouse and from files of the investing folder the collector already
reads, written whole (`xlsx.write`: a temporary file, then one replace) to the `[workbook] dir` folder, which is
outside every repo, and never read back. A name that cannot be built or written is one note of the run and never
stops the others: a file open in Excel refuses the replace, so the old file stays and the next sync writes it.

Names (`names`): every name at the primer stage or later. Those with a primer that landed
(`research/primers/<T>.json` at stage `primed`), a figures ledger (`tracking/<T>/metrics.json`, a JSON object), a
call of his in the picks journal, a place in his plan (a gated brokerage entry of the targets file now, when
checkpoints began, or at an `enrolled` / `rescore` checkpoint) or a position in the account named `brokerage` in
`[allocation.accounts]` (its money market fund left out). No other account is ever read: not for a name, a trade or
a weight. A file or folder of the investing repo is a name's only when a ticker names it, in upper case
(`symbols.ticker_stem`): a close run's `<T>-close.json`, a primer's `<T>.data.json` and a stray folder are no name.
A ticker spelled like a Windows device (`xlsx.device_name`: PRN) gets no file, and one note.

Nine sheets, each one header row and a table under it (SHEETS):

  Summary        the day it was built, the newest close, its 52-week range, the band, the tracked figures (no
                 stage: where a name stands is Claude OS's to say, from its own rules)
  Statements Q   the newest 12 quarters of `statement_lines`, one row a period, oldest first; margins and growth on
  Statements FY  the same period a year earlier are Excel FORMULAS over the value cells (the 5 newest years likewise)
  Figures        the company's own figures, one column a period: the ledger, or the primer's checked block (below)
  Guidance       each range the company gave: the primer's block, and after his call the ledger's rows
  Market         a row a month: the month's last close as traded, the 52-week range of that day (`price_range_52w`:
                 the newest row on or before it), `P/E (close day)` (`valuation_daily` of that close: its whole
                 history), and from the band record's newest day of that month the band and `P/E percentile (as
                 recorded)` (both blank before the record began: nothing is worked out for a day it did not record)
  Events         checkpoints, earnings reports with the day's move, Primary filings and releases, his fills
  News           the news log, newest first
  My record      his call (its date, add or pass, and the band and close he saw), his buys and sells, each review's
                 verdict word

Decision D8 (his own call comes before the system's argument) is kept here by `shown_from`, not left to a reader
(the rule itself is `derive/his_call.py`'s, which the published ledger asks too, so the two cannot part):
until the picks journal has a line for the name, Figures holds only the primer's checked block (the one document he
may read before his call), My record is one line saying why it is empty, the tracked figures of a checkpoint are
left out, and no review's verdict is shown. After it, a checkpoint or review dated before his call still shows
neither. A name in his plan (a gated brokerage entry of the targets file now, when checkpoints began, or at an
`enrolled` / `rescore` checkpoint) with no journal line is past its call: enrolling takes his add, and the names of
the plan the journal found were his already. A name he merely holds is not. Nothing of a thesis, a brief, a
red-team report or a suggested score is read by this module at all: of a research status file only its history
and verdict word (one of VERDICTS, else dropped), of the journal only what `outcomes.read_journal` keeps (never his
own words or his two scores).

Privacy: no account's name or number is written; his share count and cost are on Events and My record only; a
transaction's description never leaves the warehouse. A close the checker holds is not shown, nor a held P/E.
Data only: no colour, no verdict of this module's own, no wording beyond fixed labels.
"""
from __future__ import annotations

import json
import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from ..config import Config
from ..derive import checkpoints as checkpoints_mod
from ..derive import figures as figures_mod
from ..derive import his_call
from ..derive.adjust import traded_closes
from ..derive.engine import apply_holds, held_bars, statement_holds
from ..derive.figures import METRICS_FILE, TRACKING, YEAR_AGO_DAYS
from ..models import JournalCall
from ..store import Store
from . import xlsx
from .xlsx import Sheet

SHEETS = ("Summary", "Statements Q", "Statements FY", "Figures", "Guidance", "Market", "Events", "News", "My record")
ACCOUNT_KEY = "brokerage"            # the [allocation.accounts] name whose positions and trades are read; no other
QUARTERS, YEARS = 12, 5              # the periods the two statement sheets show
VERDICTS = ("intact", "strike", "broken")     # a review's verdict word; anything else in the file is not shown
DEVICE_NOTE = "a Windows device name, no file is written"
PRIMED = checkpoints_mod.PRIMED
DATA_SUFFIX = ".data.json"           # research/primers/<T>.data.json: the primer's checked block
NOTES_SAID = 5                       # the step's message names this many notes, then counts the rest
# The statement lines a sheet shows, in order, with the column's title; FLOWS are the ones a period needs one of.
LINES = (("revenue", "Revenue"), ("operating_income", "Operating income"),
         ("operating_expenses", "Operating expenses"), ("ocf", "Operating cash flow"),
         ("capex", "Capital expenditure"), ("fcf", "Free cash flow"), ("cash", "Cash"),
         ("long_term_debt", "Long-term debt"))
FLOWS = ("revenue", "operating_income", "operating_expenses", "ocf", "capex")
_SYMBOL = re.compile(r"[A-Z0-9]+(\.[A-Z0-9]+)?")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_EVENT_ORDER = {"earnings": 0, "filing": 1, "release": 2, "checkpoint": 3, "fill": 4}


@dataclass(frozen=True)
class WorkbookReport:
    """What one run did: workbooks `written`, names `left` (not built, or not put in place: the file that was there
    stays), one note per name left (the symbol and why, never a path) and, when the run did nothing at all, why."""
    written: int
    left: int
    notes: list[str]
    skipped: str | None = None


@dataclass(frozen=True)
class Context:
    """What a run reads once for every name: the brokerage's label (None when `[allocation.accounts]` names none)
    and the symbols it holds; the journal's calls; the research status files by symbol; the symbols with a primer
    that landed, with a ledger, and in his plan (`planned`: a gated brokerage entry of the targets file now, when
    checkpoints began, or at an `enrolled` / `rescore` checkpoint); and the investing folder."""
    label: str | None
    held: frozenset[str]
    calls: tuple[JournalCall, ...]
    statuses: dict[str, object]
    primed: frozenset[str]
    ledgers: frozenset[str]
    planned: frozenset[str]
    folder: Path | None


# ---- small readers ----------------------------------------------------------------------------------------------

def _day(value: object) -> date | None:
    """A YYYY-MM-DD text as a date, for a date cell; None for anything else."""
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _num(value: object) -> float | None:
    """A finite number as a float; None for anything else (a bool, a text, NaN)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _word(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _ledger_names(tracking: Path) -> set[str]:
    """The symbols with a figures ledger: each folder of `tracking` named by a ticker (`figures.folders`, the rule
    the published ledger reads by) whose metrics file is a JSON object. A folder with no such file, or one that is
    not JSON or not an object, is no ledger. Never raises."""
    out: set[str] = set()
    try:
        found = figures_mod.folders(tracking) if tracking.is_dir() else {}
    except OSError:
        return out
    for symbol, folders in found.items():
        for folder in folders:
            try:
                doc = json.loads((folder / METRICS_FILE).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError, RecursionError):
                continue
            if isinstance(doc, dict):
                out.add(symbol)
    return out


def read_context(store: Store, cfg: Config) -> Context:
    """Read what every name of a run needs, once. Without an investing folder there are no primers, ledgers, status
    files or calls; without a brokerage in `[allocation.accounts]` no name is held and no trade is read."""
    label = cfg.allocation.accounts.get(ACCOUNT_KEY)
    held = store.news_log_held(label) if label else set()
    statuses: dict[str, object] = {}
    primers: dict[str, object] = {}
    ledgers: set[str] = set()
    folder = cfg.investing_dir
    if folder is not None:
        # `status_files` reads by the one ticker rule: `<T>-close.json` and the primer's `<T>.data.json` are no name's.
        statuses = checkpoints_mod.status_files(folder.joinpath(*checkpoints_mod.PIPELINE))
        primers = checkpoints_mod.status_files(folder.joinpath(*checkpoints_mod.PRIMERS))
        ledgers = _ledger_names(folder / TRACKING)
    primed = {s for s, doc in primers.items() if isinstance(doc, dict) and doc.get("stage") == PRIMED}
    gate = his_call.read_gate(store, cfg)
    return Context(label, frozenset(held), gate.calls, statuses, frozenset(primed), frozenset(ledgers),
                   gate.planned, folder)


def _names(context: Context) -> list[str]:
    called = {call.symbol for call in context.calls}
    return sorted(s for s in context.primed | context.ledgers | context.held | context.planned | called
                  if _SYMBOL.fullmatch(s))


def names(store: Store, cfg: Config) -> list[str]:
    """The names a workbook is written for, in symbol order: every name at the primer stage or later. A primer that
    landed, a ledger, a call of his in the journal, a place in his plan (`Context.planned`) or a brokerage position.
    A symbol that is not a plain ticker (it could not name a file) is left out."""
    return _names(read_context(store, cfg))


def shown_from(context: Context, symbol: str, today: str) -> str | None:
    """The day from which what waits for his call may be shown (decision D8, by `his_call.shown_from`, the one rule):
    the date of his first journal call on the name (one dated after `today` does not count yet); "" (from the start)
    for a name of his plan with no journal line; None while his call is still owed, and then none of it is shown at
    all."""
    return his_call.shown_from(context.calls, context.planned, symbol, today)


# ---- the primer's checked block ---------------------------------------------------------------------------------

def primer_block(context: Context, symbol: str) -> dict:
    """The primer's data block (`research/primers/<T>.data.json`) of a name whose primer landed, as parsed; {} when
    there is none, the primer has not landed or the file is not a JSON object. Its shape is investing's to check
    (`scripts/primer_data.py`); what is not in that shape is passed over here, never raised."""
    if context.folder is None or symbol not in context.primed:
        return {}
    path = context.folder.joinpath(*checkpoints_mod.PRIMERS, symbol + DATA_SUFFIX)
    try:
        block = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    return block if isinstance(block, dict) else {}


def _listed(block: dict, key: str) -> list[dict]:
    value = block.get(key)
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _series(item: dict) -> list[tuple[str, float | None]]:
    periods, values = item.get("periods"), item.get("values")
    if not isinstance(periods, list) or not isinstance(values, list):
        return []
    return [(_word(period), _num(value)) for period, value in zip(periods, values) if _word(period)]


def primer_figures(block: dict) -> list[tuple[str, str, str, str, float | None]]:
    """The block's figures as (figure, kind, unit, period, value): each revenue line (`line`), each of the company's
    own measures (`metric`) and each named competitor's revenue and size (`peer`). A period with no value is kept
    (None), so a line the company reported for one period of two still has its row."""
    out: list[tuple[str, str, str, str, float | None]] = []
    for table in _listed(block, "revenue_lines"):
        unit = _word(table.get("unit"))
        for line in _listed(table, "lines"):
            name = _word(line.get("name"))
            out += [(name, "line", unit, period, value)
                    for period, value in _series({"periods": table.get("periods"), "values": line.get("values")})
                    if name]
    for metric in _listed(block, "metrics"):
        name = _word(metric.get("name"))
        out += [(name, "metric", _word(metric.get("unit")), period, value)
                for period, value in _series(metric) if name]
    for peer in _listed(block, "peers"):
        name, period = _word(peer.get("name")), _word(peer.get("revenue_period"))
        if not name or not period:
            continue
        out.append((f"{name}: revenue", "peer", _word(peer.get("unit")), period, _num(peer.get("revenue"))))
        size = peer.get("size")
        if isinstance(size, dict) and _word(size.get("name")):
            out.append((f"{name}: {_word(size.get('name'))}", "peer", _word(size.get("unit")), period,
                        _num(size.get("value"))))
    return out


def primer_latest(block: dict) -> list[list]:
    """Each of the block's measures as a Summary row: its name, newest value, that value's period, its unit."""
    out: list[list] = []
    for metric in _listed(block, "metrics"):
        known = [(period, value) for period, value in _series(metric) if value is not None]
        if known and _word(metric.get("name")):
            out.append([_word(metric.get("name")), known[-1][1], known[-1][0], _word(metric.get("unit"))])
    return out


# ---- the sheets (each pure: rows in, a Sheet out) ---------------------------------------------------------------

def range_on(ranges: dict[str, tuple], day: str) -> tuple[str, float | None, float | None] | None:
    """(its day, high, low) of the newest 52-week range dated on or before `day`; None when there is none. The
    engine builds a day's range, so a close newer than its last run has none of its own yet: the one before it is
    shown, under its own day."""
    days = sorted(ranges)
    i = bisect_right(days, day) - 1
    return None if i < 0 else (days[i], *ranges[days[i]])


def summary_sheet(symbol: str, today: str, close: tuple[str, float] | None,
                  span: tuple[str, float | None, float | None] | None, band: tuple[str, str | None] | None,
                  tracked: list[list]) -> Sheet:
    """`close` is (day, close), `span` (day, high, low) of the newest 52-week range on or before that close, `band`
    (day, band) of the newest recorded band day, `tracked` rows of [figure, value, period, unit]. Each row says the
    day its value is of. No stage: this module does not say where a name stands."""
    spanned = _day(span[0]) if span else None
    rows: list[list] = [["Symbol", symbol], ["As of", _day(today)],
                        ["Latest close", close[1] if close else None, _day(close[0]) if close else None],
                        ["52-week high", span[1] if span else None, spanned],
                        ["52-week low", span[2] if span else None, spanned],
                        ["Band", band[1] if band else None, _day(band[0]) if band else None]]
    return Sheet("Summary", ["Item", "Value", "Date or period", "Unit"], rows + tracked)


def _year_before(periods: list[dict], i: int, annual: bool) -> int | None:
    """The index of the period a year before `periods[i]`: the same fiscal quarter of the year before (a year: the
    fiscal year before) when both are numbered, else the period ending a year earlier give or take YEAR_AGO_DAYS."""
    now = periods[i]
    for j in range(i - 1, -1, -1):
        was = periods[j]
        if now["year"] is not None and was["year"] == now["year"] - 1 and (annual or now["quarter"] is not None) \
                and was["quarter"] == now["quarter"]:
            return j
    end = date.fromisoformat(now["end"])
    for j in range(i - 1, -1, -1):
        if abs((end - date.fromisoformat(periods[j]["end"])).days - 365) <= YEAR_AGO_DAYS:
            return j
    return None


def statements_sheet(name: str, lines: list[dict], keep: int, annual: bool) -> Sheet:
    """A statement sheet from `statement_lines` rows of one period kind: the newest `keep` periods that have a flow
    line (FLOWS; all of them when none does), oldest first, one column a line of LINES. The last four columns are
    formulas over the row's own value cells and the year-earlier row's: operating margin, free cash flow margin,
    revenue growth and operating income growth. Each formula shows nothing when an input is missing or the divisor
    is not above zero (a margin: is zero); the value Python works out the same way is kept beside it."""
    by_end: dict[str, dict] = {}
    for r in lines:
        period = by_end.setdefault(r["period_end"], {"end": r["period_end"], "year": None, "quarter": None,
                                                     "filed": None, "lines": {}})
        period["lines"][r["line_item"]] = _num(r["value"])
        for key, column in (("year", "fiscal_year"), ("quarter", "fiscal_quarter")):
            if period[key] is None and r[column] is not None:
                period[key] = int(r[column])
        if r["filed"] and (period["filed"] is None or r["filed"] > period["filed"]):
            period["filed"] = r["filed"]
    ends = sorted(end for end, p in by_end.items() if any(line in p["lines"] for line in FLOWS)) or sorted(by_end)
    periods = [by_end[end] for end in ends[-keep:]]
    header = (["Period end", "Fiscal year", "Fiscal quarter", "Filed"] + [title for _, title in LINES]
              + ["Operating margin", "Free cash flow margin", "Revenue growth, year over year",
                 "Operating income growth, year over year"])
    at = {line: 4 + i for i, (line, _) in enumerate(LINES)}
    margin, fcf_margin, growth, income_growth = (4 + len(LINES) + i for i in range(4))
    rows: list[list] = []
    formulas: dict[tuple[int, int], str] = {}

    def ratio(i: int, column: int, top: str) -> float | None:
        a, b = xlsx.ref(i, at[top]), xlsx.ref(i, at["revenue"])
        formulas[(i, column)] = f'IF(AND(ISNUMBER({b}),ISNUMBER({a}),{b}<>0),{a}/{b},"")'
        over, under = periods[i]["lines"].get(top), periods[i]["lines"].get("revenue")
        return None if over is None or under is None or under == 0 else over / under

    def change(i: int, j: int | None, column: int, line: str) -> float | None:
        if j is None:
            return None
        a, b = xlsx.ref(i, at[line]), xlsx.ref(j, at[line])
        formulas[(i, column)] = f'IF(AND(ISNUMBER({a}),ISNUMBER({b}),{b}>0),{a}/{b}-1,"")'
        now, was = periods[i]["lines"].get(line), periods[j]["lines"].get(line)
        return None if now is None or was is None or was <= 0 else now / was - 1

    for i, period in enumerate(periods):
        before = _year_before(periods, i, annual)
        rows.append([_day(period["end"]), period["year"], period["quarter"], _day(period["filed"])]
                    + [period["lines"].get(line) for line, _ in LINES]
                    + [ratio(i, margin, "operating_income"), ratio(i, fcf_margin, "fcf"),
                       change(i, before, growth, "revenue"), change(i, before, income_growth, "operating_income")])
    formats = {column: "integer" for column in at.values()}
    formats.update({column: "percent" for column in (margin, fcf_margin, growth, income_growth)})
    return Sheet(name, header, rows, formats, formulas)


def list_mark(ledger: list[dict]) -> str | None:
    """What to say of a ledger's metric list on its Figures rows: `proposed` while the owner has not confirmed it,
    `archived` once it is, both when both; None for a confirmed, active list (and for no ledger)."""
    said = [word for word, on in (("archived", any(r["status"] == "archived" for r in ledger)),
                                  ("proposed", any(not r["confirmed"] for r in ledger))) if on]
    return ", ".join(said) or None


def figures_sheet(cells: list[tuple[str, str, str, str, float | None]], source: str,
                  mark: str | None = None) -> Sheet:
    """The Figures sheet from (figure, kind, unit, period, value) cells: a row for each figure in the unit it was
    reported in, by first appearance, and a column for each period, by first appearance. `source` (`ledger` or
    `primer`) says on every row where it came from, and `mark` (`list_mark`) what stands against the ledger's list:
    blank for a list he confirmed that is still active."""
    periods: list[str] = []
    rows: dict[tuple[str, str, str], dict[str, float | None]] = {}
    for figure, kind, unit, period, value in cells:
        if period not in periods:
            periods.append(period)
        row = rows.setdefault((figure, kind, unit), {})
        if value is not None:
            row[period] = value
    return Sheet("Figures", ["Figure", "Kind", "Unit", "Source", "List"] + periods,
                 [[figure, kind, unit, source, mark] + [values.get(period) for period in periods]
                  for (figure, kind, unit), values in rows.items()])


def guidance_sheet(block: dict, ledger: list[dict]) -> Sheet:
    """Each range the company gave, by date: the primer block's (the day it was given, `Source` primer) and the
    ledger's guidance rows passed in (no day given is kept there: the day the fact-check verified the row, and its
    filing as the source)."""
    rows: list[tuple[str, list]] = []
    for g in _listed(block, "guidance"):
        given = g.get("given") if _day(g.get("given")) else None
        rows.append((given or "", [_day(given), _word(g.get("measure")), _word(g.get("covers")), _num(g.get("low")),
                                   _num(g.get("high")), _word(g.get("unit")), "primer", None]))
    for r in ledger:
        rows.append((r["checked"] or "", [None, r["label"], r["period"], r["low"], r["high"], r["unit"],
                                          r["source"], _day(r["checked"])]))
    rows.sort(key=lambda pair: pair[0])
    return Sheet("Guidance", ["Given", "Measure", "Covers", "Low", "High", "Unit", "Source", "Checked"],
                 [row for _, row in rows])


def market_sheet(bars: list[tuple], ranges: dict[str, tuple], bands: list[dict], valuations: dict[str, dict],
                 today: str) -> Sheet:
    """A row a month, oldest first, at the month's last close of `bars` (final bars no hold covers, ascending, not
    after `today`): the close as traded, the newest 52-week range on or before that day (`range_on`), and two things
    kept apart by their columns' names. `P/E (close day)` is the `valuation_daily` P/E of that close (`valuations`,
    by date, a held value already None): the warehouse keeps its history, so every month has it. `Band` and `P/E
    percentile (as recorded)` are the band record's, from its newest day of that month on or before the close, which
    `Band as of` names: a month the record has no day in has neither, and nothing is worked out for it. So the
    percentile is of the P/E the record saw on its own day, which is the close day's only when the two days agree."""
    last: dict[str, tuple] = {}
    for bar in bars:
        if bar[0] <= today:
            last[bar[0][:7]] = bar
    rows: list[list] = []
    for month, bar in sorted(last.items()):
        day = bar[0]
        recorded = [b for b in bands if b["date"][:7] == month and b["date"] <= day]
        band = recorded[-1] if recorded else None
        try:
            measures = json.loads(band["measures"]) if band else {}
        except ValueError:
            measures = {}
        pe = measures.get("pe") if isinstance(measures, dict) else None
        span = range_on(ranges, day)
        rows.append([_day(day), float(bar[1]), span[1] if span else None, span[2] if span else None,
                     band["band"] if band else None, _day(band["date"]) if band else None,
                     _num((valuations.get(day) or {}).get("pe")),
                     _num(pe.get("percentile_5y")) if isinstance(pe, dict) else None])
    return Sheet("Market", ["Month end", "Close", "52-week high", "52-week low", "Band", "Band as of",
                            "P/E (close day)", "P/E percentile (as recorded)"], rows,
                 {1: "number", 2: "number", 3: "number", 6: "number", 7: "number"})


def _tracked_text(metrics: object) -> str | None:
    """A checkpoint's tracked figures on one line: `seats 432 (Q4 FY2026); ...`, by metric id."""
    try:
        metrics = json.loads(metrics) if isinstance(metrics, str) else metrics
    except ValueError:
        return None
    if not isinstance(metrics, dict):
        return None
    parts = [f"{name} {value['value']:g} ({value.get('period', '')})" for name, value in sorted(metrics.items())
             if isinstance(value, dict) and _num(value.get("value")) is not None]
    return "; ".join(parts) or None


def _amount(trade: dict) -> float | None:
    """What a trade cost or brought in, as a positive number of dollars: the feed's amount, else units x price."""
    amount, units, price = _num(trade["amount"]), _num(trade["units"]), _num(trade["price"])
    if amount is not None:
        return abs(amount)
    return None if units is None or price is None else abs(units * price)


EVENT_HEADER = ["Date", "Kind", "Event", "Close", "52-week high", "52-week low", "Band", "P/E", "Weight %",
                "Target %", "Maximum %", "Tier", "Tracked figures", "Move", "Market move", "Reaction day", "Shares",
                "Price", "Amount", "Outlet", "Link"]


def events_sheet(checkpoints: list[dict], reactions: list[dict], news: list[dict], trades: list[dict],
                 since: str | None) -> Sheet:
    """One list by date: checkpoints (kind `checkpoint`: the event's name and what the collector showed that day),
    earnings reports with the day's move and the market's (`earnings`), the Primary rows of the news log (`filing`
    for the company's 8-K, `release` for its own release on a wire) and his brokerage buys and sells (`fill`). A
    checkpoint's tracked figures are shown only when it is dated on or after `since` (his call; None: never)."""
    at = {title: i for i, title in enumerate(EVENT_HEADER)}
    rows: list[tuple[tuple, list]] = []

    def add(day: object, kind: str, event: str, **cells) -> None:
        when = _day(day)
        if when is None:
            return
        row: list = [None] * len(EVENT_HEADER)
        row[0], row[1], row[2] = when, kind, event
        for title, value in cells.items():
            row[at[title]] = value
        rows.append(((day, _EVENT_ORDER[kind], len(rows)), row))

    for c in checkpoints:
        open_ = since is not None and c["event_date"] >= since
        add(c["event_date"], "checkpoint", c["event"], **{
            "Close": c["close"], "52-week high": c["high_52w"], "52-week low": c["low_52w"], "Band": c["band"],
            "P/E": c["pe"], "Weight %": c["weight"], "Target %": c["target"], "Maximum %": c["maximum"],
            "Tier": c["tier"], "Tracked figures": _tracked_text(c["metrics"]) if open_ else None})
    for r in reactions:
        add(r["report_date"], "earnings",
            "earnings report" + (f", {r['time_of_day']}" if r["time_of_day"] else ""),
            **{"Move": r["move"], "Market move": r["market_move"], "Reaction day": _day(r["reaction_date"])})
    for n in news:
        if n["tier"] == "primary":
            add(n["date"], "filing" if n["kind"] == "filing" else "release", n["headline"],
                **{"Outlet": n["outlet"], "Link": n["url"] or None})
    for t in trades:
        add(t["trade_date"], "fill", t["type"], **{"Shares": t["units"], "Price": t["price"], "Amount": _amount(t)})
    rows.sort(key=lambda pair: pair[0])
    formats = {at[t]: "number" for t in ("Close", "52-week high", "52-week low", "P/E", "Weight %", "Target %",
                                         "Maximum %", "Price", "Amount")}
    formats.update({at["Move"]: "percent", at["Market move"]: "percent"})
    return Sheet("Events", EVENT_HEADER, [row for _, row in rows], formats)


def news_sheet(news: list[dict]) -> Sheet:
    """The news log's rows as they come (newest first): a headline is text and is written as text."""
    return Sheet("News", ["Date", "Tier", "Kind", "Outlet", "Headline", "Link", "Items", "Amended"],
                 [[_day(n["date"]), n["tier"], n["kind"], n["outlet"], n["headline"], n["url"] or None,
                   n["items"] or None, True if n["amended"] else None] for n in news])


RECORD_HEADER = ["Date", "Record", "Call", "Band", "Close", "Shares", "Price", "Amount", "Verdict"]


def reviews(status: object) -> list[tuple[str, str | None]]:
    """(day, verdict word) of each finished review in a research status file's history, oldest first. The file keeps
    one verdict, the newest review's, so only the last carries it, and only when it is one of VERDICTS."""
    days = [day for event, day in checkpoints_mod.status_events(status) if event == "review"]
    verdict = status.get("verdict") if isinstance(status, dict) else None
    word = verdict if isinstance(verdict, str) and verdict in VERDICTS else None
    return [(day, word if i == len(days) - 1 else None) for i, day in enumerate(days)]


def record_sheet(symbol: str, since: str | None, calls: list[JournalCall], trades: list[dict],
                 reviewed: list[tuple[str, str | None]], today: str) -> Sheet:
    """His record, by date: each journal call (its date, add or pass, the band and the close he saw), each brokerage
    buy and sell (shares, price, amount) and each review dated on or after `since` with its verdict word. While his
    call is owed (`since` None) the sheet is one line saying so."""
    if since is None:
        return Sheet("My record", RECORD_HEADER,
                     [[f"No call on the journal for {symbol} yet: this sheet stays empty until there is one."]],
                     widths={0: 14.0})
    rows: list[tuple[tuple, list]] = []
    for call in calls:
        if call.date <= today:
            rows.append(((call.date, 0, call.line_no),
                         [_day(call.date), "call", call.call, call.band, call.close, None, None, None, None]))
    for i, t in enumerate(trades):
        rows.append(((t["trade_date"], 1, i), [_day(t["trade_date"]), t["type"], None, None, None, t["units"],
                                               t["price"], _amount(t), None]))
    for i, (day, word) in enumerate(reviewed):
        if since <= day <= today:
            rows.append(((day, 2, i), [_day(day), "review", None, None, None, None, None, None, word]))
    rows.sort(key=lambda pair: pair[0])
    return Sheet("My record", RECORD_HEADER, [row for _, row in rows], {4: "number", 6: "number", 7: "number"})


# ---- one name ---------------------------------------------------------------------------------------------------

def build(store: Store, cfg: Config, symbol: str, today: str, *, context: Context | None = None) -> list[Sheet]:
    """The nine sheets of one name as of `today` (a YYYY-MM-DD day), in SHEETS order. `context` is what a run read
    once for all its names; without one it is read here. Nothing is written."""
    context = context or read_context(store, cfg)
    since = shown_from(context, symbol, today)
    block = primer_block(context, symbol)
    holds = store.open_holds(symbol)
    traded = traded_closes(store.final_bars(symbol), store.splits_of(symbol))                   # as traded
    bars = [b for b in held_bars(traded, holds) if b[0] <= today]
    valuations = {r["date"]: r for r in apply_holds(store.valuation_rows(symbol), statement_holds(holds), ("pe",))}
    ranges, bands = store.workbook_ranges(symbol), store.workbook_bands(symbol)
    news = store.workbook_news(symbol)
    trades = store.workbook_trades(context.label, symbol) if context.label else []
    trades = [t for t in trades if t["trade_date"] <= today]
    ledger = store.workbook_figures(symbol) if since is not None else []      # before his call: never the ledger

    figures = [(r["label"], r["kind"], r["unit"], r["period"], r["value"]) for r in ledger if r["kind"] != "guidance"]
    if figures:
        latest = checkpoints_mod.latest_metrics([r for r in ledger if r["value"] is not None
                                                 and r["period_end"] <= today])
        named = {r["metric"]: (r["label"], r["unit"]) for r in ledger}
        tracked = [[named[m][0], v["value"], v["period"], named[m][1]] for m, v in latest.items()]
        figure_sheet = figures_sheet(figures, "ledger", list_mark(ledger))
    else:
        tracked, figure_sheet = primer_latest(block), figures_sheet(primer_figures(block), "primer")
    recorded = [b for b in bands if b["date"] <= today]
    calls = [c for c in context.calls if c.symbol == symbol]
    return [
        summary_sheet(symbol, today, (bars[-1][0], float(bars[-1][1])) if bars else None,
                      range_on(ranges, bars[-1][0]) if bars else None,
                      (recorded[-1]["date"], recorded[-1]["band"]) if recorded else None, tracked),
        statements_sheet("Statements Q", store.workbook_statements(symbol, "quarter"), QUARTERS, annual=False),
        statements_sheet("Statements FY", store.workbook_statements(symbol, "annual"), YEARS, annual=True),
        figure_sheet,
        guidance_sheet(block, [r for r in ledger if r["kind"] == "guidance"]),
        market_sheet(bars, ranges, bands, valuations, today),
        events_sheet(store.workbook_checkpoints(symbol), store.workbook_reactions(symbol), news, trades, since),
        news_sheet(news),
        record_sheet(symbol, since, calls, trades, reviews(context.statuses.get(symbol)), today),
    ]


# ---- the run ----------------------------------------------------------------------------------------------------

def run(store: Store, cfg: Config, *, now: datetime) -> WorkbookReport:
    """Write every name's workbook to `[workbook] dir` as of the New York day of `now`. Nothing at all when the
    setting is off, no folder is set or the folder cannot be made (`skipped` says which). A name that cannot be
    built, or whose file cannot be put in place, whatever the fault, is counted in `left` with one note (the symbol
    and the kind of error, never its text) and its old file stays; the others are written. A name spelled like a
    Windows device (`xlsx.device_name`) is left the same way before anything is built: no file can carry it. A
    workbook of a name no longer listed is left where it is: nothing here deletes a file."""
    settings = cfg.workbook
    if not settings.enabled:
        return WorkbookReport(0, 0, [], "disabled in config.toml")
    if settings.dir is None:
        return WorkbookReport(0, 0, [], "no folder set")
    try:
        settings.dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return WorkbookReport(0, 0, [], "the folder cannot be made")
    today = checkpoints_mod.new_york_day(now)
    context = read_context(store, cfg)
    written, notes = 0, []
    for symbol in _names(context):
        path = settings.dir / f"{symbol}.xlsx"
        if xlsx.device_name(path.name):
            notes.append(f"{symbol}: {DEVICE_NOTE}")
            continue
        try:
            sheets = build(store, cfg, symbol, today, context=context)
        except Exception as e:      # one name's fault is one note: the symbol and the error's kind, never its text
            notes.append(f"{symbol}: not built ({type(e).__name__})")
            continue
        try:
            xlsx.write(path, sheets)
        except PermissionError as e:
            notes.append(f"{symbol}: open in another program, the old file is kept" if path.is_file()
                         else f"{symbol}: not written ({type(e).__name__})")
        except Exception as e:
            notes.append(f"{symbol}: not written ({type(e).__name__})")
        else:
            written += 1
    return WorkbookReport(written, len(notes), notes)


def message(report: WorkbookReport) -> str:
    """The run as the `workbook` step says it: `workbooks: <n> written, <m> left`, the first NOTES_SAID notes in
    brackets after it; or `workbooks: <why nothing ran>`."""
    if report.skipped:
        return f"workbooks: {report.skipped}"
    text = f"workbooks: {report.written} written, {report.left} left"
    if report.notes:
        said = report.notes[:NOTES_SAID]
        more = len(report.notes) - len(said)
        text += " (" + "; ".join(said) + (f"; and {more} more" if more else "") + ")"
    return text

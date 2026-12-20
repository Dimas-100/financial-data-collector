"""Pick outcomes: every call of the owner's picks journal, add or pass, against the scoreboard's benchmark.

The journal is the investing repo's `journal/picks.jsonl` (one JSON object per line; its contract is investing's
`scripts/picks_journal.py`), read through the configured investing content folder. Each call is scored at 6 and 12
months on a total-return basis: adjusted final closes (dividends and splits inside), the checker's open price holds
read as missing. A line typed wrong is named by its line number and the field at fault, and skipped: never fatal,
and never quoted (the reason is his own words). Data only: no verdict, no wording beyond the field names.

`read_journal`, `add_months` and `pick_outcomes` are pure; `run` is the only part that reads or writes, from the
`engine` step, under its gate.
"""
from __future__ import annotations

import calendar
import json
import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from ..config import Config
from ..models import JournalCall, PickOutcomeRow
from ..store import Store
from ..symbols import canonical
from . import sources
from .adjust import traded_closes
from .engine import held_adjusted_bars

JOURNAL = ("journal", "picks.jsonl")
HORIZONS = (6, 12)
BANDS = ("cheap", "usual", "premium", "not_scored")
CALLS = ("add", "pass")
_CALENDAR_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")      # date.fromisoformat alone also takes week dates


@dataclass(frozen=True)
class OutcomesReport:
    calls: int          # calls read from the journal
    scored: int         # calls with at least one horizon scored
    problems: int       # journal lines skipped
    skipped: str | None


def add_months(day: str, months: int) -> str:
    """The same day `months` calendar months later, clamped to the month's end (31 August + 6 = 28 February)."""
    d = date.fromisoformat(day)
    years, month0 = divmod(d.month - 1 + months, 12)
    year, month = d.year + years, month0 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1])).isoformat()


def _is_date(value: object) -> bool:
    if not isinstance(value, str) or not _CALENDAR_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _faults(line: dict) -> list[str]:
    """What is wrong with one journal object, each naming its field and never its value."""
    out: list[str] = []
    if "date" not in line:
        out.append("date missing")
    elif not _is_date(line["date"]):
        out.append("date must be a date written YYYY-MM-DD")
    if "ticker" not in line:
        out.append("ticker missing")
    elif not isinstance(line["ticker"], str) or not canonical(line["ticker"]):
        out.append("ticker must be a symbol")
    if "call" not in line:
        out.append("call missing")
    elif line["call"] not in CALLS:
        out.append("call must be add or pass")
    if "seen_summary" not in line:
        out.append("seen_summary missing")
    elif not isinstance(line["seen_summary"], bool):
        out.append("seen_summary must be true or false")
    return out


def read_journal(path: Path) -> tuple[list[JournalCall], list[tuple[int, str]]]:
    """The journal's calls in file order, and a (line number, problem) for every line skipped.

    A call needs only `date` (YYYY-MM-DD), `ticker` (a symbol, canonicalised), `call` (`add` or `pass`) and
    `seen_summary` true or false (a call made after reading the thesis counts); `band` is kept when it is one of BANDS, else None, and `close` when it is a finite
    number above zero, else None (a whole number too large to be a float is a problem of its line, which is skipped).
    No other key of a line is looked at. A blank line is skipped quietly.
    A problem reads "line N: <field> ..." and never quotes the line or any of its values. A file that cannot be read
    as UTF-8 text is one problem at line 0."""
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], [(0, "line 0: file is not UTF-8 text")]
    except OSError:
        return [], [(0, "line 0: file cannot be read")]
    calls: list[JournalCall] = []
    problems: list[tuple[int, str]] = []
    for n, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
        except (ValueError, RecursionError):
            problems.append((n, f"line {n}: not JSON"))
            continue
        if not isinstance(line, dict):
            problems.append((n, f"line {n}: not a JSON object"))
            continue
        faults = _faults(line)
        if faults:
            problems.append((n, f"line {n}: " + "; ".join(faults)))
            continue
        band, close = line.get("band"), line.get("close")
        try:        # a whole number too large to be a float raises here; it is a fault of its line, never of the run
            seen = (isinstance(close, (int, float)) and not isinstance(close, bool) and math.isfinite(close)
                    and close > 0)
            price = float(close) if seen else None
        except OverflowError:
            problems.append((n, f"line {n}: close must be a number a price could be"))
            continue
        calls.append(JournalCall(n, line["date"], canonical(line["ticker"]), line["call"],
                                 band if isinstance(band, str) and band in BANDS else None, price))
    return calls, problems


def _on_or_before(series: list[tuple[str, float]], day: str) -> tuple[str, float] | None:
    """The newest (date, close) of an ascending series dated on or before `day`."""
    i = bisect_right(series, (day, float("inf"))) - 1
    return series[i] if i >= 0 else None


def pick_outcomes(calls: list[JournalCall], closes_of: Callable[[str], list[tuple[str, float]]], benchmark: str,
                  horizons: tuple[int, ...] = HORIZONS) -> list[PickOutcomeRow]:
    """Each call at each horizon (pure; rows in call order, then horizon). `closes_of(symbol)` gives the symbol's
    ascending adjusted final closes as (date, close).

    The start is the name's newest close on or before the call's date; the benchmark is measured from its newest
    close on or before that same start date (no close for either: `no_prices`). The horizon is `add_months(call date,
    h)`; until both the name and the benchmark have a close on or after it the row is `not_yet`. Then the end is the
    name's newest close on or before the horizon and the benchmark's newest on or before that same end date, and each
    return is end / start - 1: the benchmark's covers the same two dates as the name's. An add and a pass are scored
    alike."""
    cache: dict[str, list[tuple[str, float]]] = {}

    def series(symbol: str) -> list[tuple[str, float]]:
        if symbol not in cache:
            cache[symbol] = [(str(d), float(c)) for d, c in closes_of(symbol) if c is not None]
        return cache[symbol]

    bench = series(benchmark)
    config = sources.config("[scoreboard] benchmark", benchmark)
    out: list[PickOutcomeRow] = []
    for call in calls:
        name = series(call.symbol)
        start = _on_or_before(name, call.date)
        bstart = _on_or_before(bench, start[0]) if start else None
        journal = sources.feed(JOURNAL[1], None, f"line {call.line_no}")
        for h in horizons:
            target = add_months(call.date, h)

            def row(status, start_date=None, end_date=None, ret=None, benchmark_ret=None, src=()) -> PickOutcomeRow:
                return PickOutcomeRow(call.line_no, call.date, call.symbol, call.call, call.band, h, start_date,
                                      end_date, ret, benchmark, benchmark_ret, status, (journal, *src, config))

            if start is None or bstart is None or start[1] <= 0 or bstart[1] <= 0:
                out.append(row("no_prices"))
                continue
            began = (sources.derived("adjusted close", call.symbol, start[0]),
                     sources.derived("adjusted close", benchmark, bstart[0]))
            if not (name[-1][0] >= target and bench[-1][0] >= target):
                out.append(row("not_yet", start[0], src=began))
                continue
            end = _on_or_before(name, target)
            bend = _on_or_before(bench, end[0])
            out.append(row("scored", start[0], end[0], end[1] / start[1] - 1, bend[1] / bstart[1] - 1,
                           began + (sources.derived("adjusted close", call.symbol, end[0]),
                                    sources.derived("adjusted close", benchmark, bend[0]))))
    return out


def journal_path(cfg: Config) -> Path | None:
    """Where the picks journal is: `<investing content_dir>/journal/picks.jsonl`; None without a content folder."""
    return cfg.investing_dir.joinpath(*JOURNAL) if cfg.investing_dir is not None else None


def run(store: Store, cfg: Config) -> OutcomesReport:
    """Rebuild pick_outcomes_raw and pick_problems_raw from the journal (rows already right are not rewritten).
    Skipped, both kept as they are, with no `[scoreboard] benchmark` or no journal file."""
    benchmark = cfg.scoreboard.benchmark
    if not benchmark:
        return OutcomesReport(0, 0, 0, "no [scoreboard] benchmark")
    path = journal_path(cfg)
    if path is None or not path.is_file():
        return OutcomesReport(0, 0, 0, "no journal file")
    calls, problems = read_journal(path)

    def closes_of(symbol: str) -> list[tuple[str, float]]:
        bars = traded_closes(store.final_bars(symbol), store.splits_of(symbol))
        return [(b[0], b[1]) for b in held_adjusted_bars(bars, store.open_holds(symbol))]

    rows = pick_outcomes(calls, closes_of, benchmark)
    store.replace_pick_outcomes(rows)
    store.replace_pick_problems(problems)
    scored = {r.line_no for r in rows if r.status == "scored"}
    return OutcomesReport(len(calls), len(scored), len(problems), None)

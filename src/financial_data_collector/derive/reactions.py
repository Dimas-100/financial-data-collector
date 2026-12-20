"""Earnings-day reactions: how a name's close moved on the session that first traded on each earnings report, and how
the market fund's did between the same two days (pure; no store). The engine step publishes `build` as
`earnings_reactions_raw` (migration 0041), which the `earnings_reactions` view serves beside every report.

The session (`reaction_date`):
  time_of_day before_open or during   the report day itself, when the name has a final close that day
  time_of_day after_close or None     the name's first final close dated after the report day (a report with only
                                      its day known is read as after the close)
The move is that close over the name's final close before it, less one, on the reaction day's share basis (the earlier
close divided by a split on the later bar; dividends are not taken out). It is None when there is no such session
yet, no close before it, or an open price hold covers either close: a held close is never moved from or to, and
an older close is not put in its place. The market's move is between the SAME two days, on the market fund's closes,
None when the fund lacks either close or a hold covers one. Every report gets a row; nothing here says what a move
means.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Iterable, Sequence

SAME_DAY = ("before_open", "during")     # the times of day whose report the day's own close already reflects
PLACES = 6                               # a move is kept to six places (0.012346 = +1.2346%)


def reaction_date(dates: Sequence[str], report_date: str, time_of_day: str | None) -> str | None:
    """The day of `dates` (a name's final-close dates, ascending) that first traded on a report: `report_date`
    itself for a SAME_DAY time when it is one of them, else the first date after it; None when there is none."""
    if time_of_day in SAME_DAY:
        i = bisect_left(dates, report_date)
        return report_date if i < len(dates) and dates[i] == report_date else None
    i = bisect_right(dates, report_date)
    return dates[i] if i < len(dates) else None


def move_between(bars: Sequence[tuple], dates: Sequence[str], start: str, end: str,
                 held: Iterable[str] = ()) -> float | None:
    """The close on `end` over the close on `start`, less one, on `end`'s share basis (the start close divided by
    every split dated after it up to `end`). `bars` are final bars, ascending, each (date, close, dividend,
    split_factor, ...), `dates` their dates. None when either day has no bar, either is in `held`, or the start close
    is zero."""
    i, j = bisect_left(dates, start), bisect_left(dates, end)
    if i >= len(dates) or j >= len(dates) or dates[i] != start or dates[j] != end or i >= j:
        return None
    if start in held or end in held:
        return None
    factor = 1.0
    for b in bars[i + 1:j + 1]:
        split = b[3]
        if split and split > 0 and split != 1:
            factor *= split
    base = float(bars[i][1]) / factor
    if not base:
        return None
    return round(float(bars[j][1]) / base - 1, PLACES)


def build(reports: Iterable[tuple[str, str | None]], bars: Sequence[tuple], held: Iterable[str] = (),
          market_bars: Sequence[tuple] = (), market_held: Iterable[str] = ()
          ) -> list[tuple[str, str | None, str | None, float | None, float | None]]:
    """(report_date, time_of_day, reaction_date, move, market_move) for each of `reports` ((report_date,
    time_of_day)), in their order. `bars` / `held` are the name's final bars and the dates an open price hold covers;
    `market_bars` / `market_held` the market fund's."""
    held, market_held = set(held), set(market_held)
    dates = [b[0] for b in bars]
    market_dates = [b[0] for b in market_bars]
    out = []
    for report_date, time_of_day in reports:
        day = reaction_date(dates, report_date, time_of_day)
        move = market = None
        if day is not None:
            j = bisect_left(dates, day)
            if j > 0:                    # the close it is measured from: the name's final close before the day
                start = dates[j - 1]
                move = move_between(bars, dates, start, day, held)
                market = move_between(market_bars, market_dates, start, day, market_held)
        out.append((report_date, time_of_day, day, move, market))
    return out

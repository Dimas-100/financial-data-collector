"""A symbol's move against its sector fund and the market fund, by window (pure; no SQL, no store).

Every return is on the closes `shape.py` reads: the engine's held-adjusted final closes (`engine.held_adjusted_bars`:
adjusted for splits and dividends over every final bar, then the dates a price hold covers dropped), the symbol's and
each fund's own. A window ends at the symbol's last such close and starts either a number of the symbol's own closes
back (`WINDOWS`: 1 for a day, 5 for a week, ... 252 for a year, as `shape.py` counts its week) or at its last close on
or before a day: `YTD` from the last close of the calendar year before the end's (`window_starts` names its 31
December, so a year whose last session was the 30th starts there), `SINCE_REVIEW` from the last close on or before the
thesis's `last_reviewed` (a review on the last close or after it gives a window of no length, a return of 0). Each fund
is measured between the same two dates. A window whose start or end close is missing, or not above zero, for any
symbol present (the symbol, the market fund, the sector fund when there is one) is left out, and so is one with too
few closes or no close on or before its day.

Returns are fractions kept to six places (`PLACES`), and the three parts are taken from those: `market_part` the
market fund's return, `sector_part` the sector fund's less the market's, `company_part` the symbol's less the sector
fund's, so the three add up to the return. With no sector fund (a fund, an unclassified company) the sector columns
are NULL and `company_part` is the symbol's return less the market's. Data only: no wording, no verdict.
"""
from __future__ import annotations

from bisect import bisect_right

WINDOWS: dict[str, int] = {"1D": 1, "1W": 5, "1M": 21, "3M": 63, "6M": 126, "1Y": 252}    # closes back
YTD = "YTD"
SINCE_REVIEW = "SINCE_REVIEW"
PLACES = 6


def window_starts(end: str, last_reviewed: str | None = None) -> dict[str, int | str]:
    """Every window of a symbol whose last close is on `end` (YYYY-MM-DD): WINDOWS (closes back), then YTD (from the
    last close on or before 31 December of the year before) and, with a review day, SINCE_REVIEW (from the last close
    on or before it). A str is a day, an int a count of closes."""
    out: dict[str, int | str] = dict(WINDOWS)
    out[YTD] = f"{int(end[:4]) - 1:04d}-12-31"
    if last_reviewed:
        out[SINCE_REVIEW] = last_reviewed
    return out


def _start(dates: list[str], start: int | str) -> int | None:
    """The index the window starts at: `start` closes before the last, or the last close on or before the day."""
    i = len(dates) - 1 - start if isinstance(start, int) else bisect_right(dates, start) - 1
    return i if i >= 0 else None


def _ret(closes: dict[str, float], start: str, end: str) -> float | None:
    a, b = closes.get(start), closes.get(end)
    if a is None or b is None or not a > 0 or not b > 0:
        return None
    return round(b / a - 1, PLACES)


def _fund(fund: tuple[str, dict[str, float]] | None, start: str, end: str) -> tuple[str | None, float | None]:
    """(fund symbol, its return between the two dates) of a fund present, (None, None) of none."""
    return (None, None) if fund is None else (fund[0], _ret(fund[1], start, end))


def moves(adj, market_adj: tuple[str, list] | None, sector_adj: tuple[str, list] | None,
          windows: dict[str, int | str]) -> list[tuple]:
    """One row per window measured, in `windows` order: (window, start_date, end_date, ret, sector_fund, sector_ret,
    market_fund, market_ret, market_part, sector_part, company_part).

    `adj` is the symbol's held-adjusted final closes, ascending, each (date, close, ...): only the first two are read,
    so the engine's bars and bare (date, close) pairs both do. `market_adj` / `sector_adj` are (fund symbol, its
    closes in the same shape), or None when there is none."""
    own = [(b[0], b[1]) for b in adj]
    if not own:
        return []
    dates = [d for d, _ in own]
    closes = dict(own)
    end = dates[-1]
    funds = [(f[0], {b[0]: b[1] for b in f[1]}) if f is not None else None for f in (market_adj, sector_adj)]
    out: list[tuple] = []
    for window, start in windows.items():
        i = _start(dates, start)
        if i is None:
            continue
        begin = dates[i]
        ret = _ret(closes, begin, end)
        if ret is None:
            continue
        (mfund, mret), (sfund, sret) = (_fund(f, begin, end) for f in funds)
        if (mfund is not None and mret is None) or (sfund is not None and sret is None):
            continue            # a fund present with no close on one of the two dates: the window is left out
        market_part = mret
        sector_part = round(sret - mret, PLACES) if sret is not None and mret is not None else None
        base = sret if sret is not None else mret
        company_part = round(ret - base, PLACES) if base is not None else None
        out.append((window, begin, end, ret, sfund, sret, mfund, mret, market_part, sector_part, company_part))
    return out

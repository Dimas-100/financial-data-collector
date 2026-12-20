"""The 52-week range of a close: the highest and lowest final close of the year ending a day (pure; no store).

`range_52w` is the range of one day, what a checkpoint keeps (`checkpoints.py`). `series` is the same range for every
day a symbol has a final bar, what the engine step publishes as `price_range_52w` (migration 0041): each of its rows
is `range_52w` of that day, by the same arithmetic, so the chart's two lines and a checkpoint's two numbers can never
disagree on the same bars and holds.

Two things keep the range from being a plain MAX and MIN over a year of `prices`, which is why it is built here and
not written as a view: a close before a split inside the year is put on the day's share basis (a product of the
split factors after it, which SQLite cannot aggregate without its optional math functions, and then not exactly),
and a close the checker holds is left out while its split still counts (the engine's rule for every price window,
`engine.price_holds`, which a view would have to restate). Data only.
"""
from __future__ import annotations

from collections import deque
from datetime import date, timedelta
from typing import Iterable

RANGE_DAYS = 365                     # the 52-week range: the final closes of the 365 calendar days ending the day


def range_52w(bars: list[tuple], day: str, held: Iterable[str] = ()) -> tuple[float | None, float | None]:
    """(highest, lowest) close of `bars` over the RANGE_DAYS calendar days ending `day`, on the share basis of the
    newest of them: a close before a split inside the window is divided by the split's factor, so the range and
    `close_on` are on one scale (dividends are not taken out). A close dated in `held` is left out, its split still
    applied to the closes before it (the engine's rule for every price window: adjust over all the bars, then
    drop the held dates). (None, None) with no close left in the window. `bars` are a symbol's final bars,
    ascending, each (date, close, dividend, split_factor, ...)."""
    start = (date.fromisoformat(day) - timedelta(days=RANGE_DAYS)).isoformat()
    held = set(held)
    factor, closes = 1.0, []
    for b in reversed([b for b in bars if b[0] <= day]):
        if b[0] < start:
            break
        if b[0] not in held:
            closes.append(float(b[1]) / factor)
        split = b[3]
        if split and split > 0 and split != 1:
            factor *= split
    if not closes:
        return None, None
    return round(max(closes), 6), round(min(closes), 6)


def series(bars: list[tuple], held: Iterable[str] = ()) -> list[tuple[str, float | None, float | None]]:
    """(date, highest, lowest) for every one of `bars` (a symbol's final bars, ascending, one per date), each
    `range_52w(bars, date, held)`: a held day keeps its row, with the range of the other closes of its year, and a
    day with no close left in its year has (date, None, None).

    One pass. A day whose year holds no split that changes an older close's basis has the plain highest and lowest
    of its kept closes (the same numbers `range_52w` gives: it divides each by 1.0), read off two sliding windows; a
    day whose year does hold one is handed to `range_52w` itself over that year's bars, so no second way of taking
    a split out exists."""
    held = set(held)
    closes = [float(b[1]) for b in bars]
    year = timedelta(days=RANGE_DAYS)
    out: list[tuple[str, float | None, float | None]] = []
    oldest = 0                       # the index of the oldest bar inside the day's year
    last_split = -1                  # the index of the newest split bar up to the day
    highs: deque[int] = deque()      # indexes of kept closes inside the year, closes falling: the first is the highest
    lows: deque[int] = deque()       # ... their closes rising: the first is the lowest
    for i, b in enumerate(bars):
        day = b[0]
        start = (date.fromisoformat(day) - year).isoformat()
        while bars[oldest][0] < start:
            oldest += 1
        split = b[3]
        if split and split > 0 and split != 1:
            last_split = i
        if day not in held:
            close = closes[i]
            while highs and closes[highs[-1]] <= close:
                highs.pop()
            highs.append(i)
            while lows and closes[lows[-1]] >= close:
                lows.pop()
            lows.append(i)
        while highs and highs[0] < oldest:
            highs.popleft()
        while lows and lows[0] < oldest:
            lows.popleft()
        if last_split > oldest:      # a split after the year's oldest bar: some close of the year is on another basis
            high, low = range_52w(bars[oldest:i + 1], day, held)
        elif highs:
            high, low = round(closes[highs[0]], 6), round(closes[lows[0]], 6)
        else:
            high = low = None
        out.append((day, high, low))
    return out

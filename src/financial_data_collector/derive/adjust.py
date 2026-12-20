"""Split- and dividend-adjusted closes computed locally from stored bars.

Providers re-base their whole adjusted series on every dividend or split, but an
incremental fetch only sees new bars, so the stored adj_close column is spliced.
This recomputes the adjustment the way Tiingo does: walking backwards, every bar
before an ex-dividend date is scaled by (prior close - dividend) / prior close, and
every bar before a split is divided by the split factor.

That arithmetic needs each stored close to be the TRADED close of its day, as Tiingo's is. A yfinance close is
not: `history(auto_adjust=False)` states its closes and dividends split-adjusted as of the fetch, so a row fetched
after a split already carries it. `traded_closes` puts such a row back on its traded basis; every reader of `prices`
closes in `derive/` and `export/` passes its bars through it once, first, so a split is taken out once.

A reader of final bars only also passes the symbol's splits from EVERY stored bar (`Store.splits_of`): a daytime sync
on an ex-date re-fetches the days before it already split-adjusted, and those are final while the ex-date's own bar,
the one carrying the split, is not yet.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

YFINANCE = "yfinance"        # the one source whose stored closes are split-adjusted as of their fetch
NEW_YORK = ZoneInfo("America/New_York")


def _is_split(factor) -> bool:
    return bool(factor) and factor > 0 and factor != 1


def _new_york_day(fetched: str) -> str | None:
    """The New York calendar day of an ISO fetch time (taken as UTC when it names no zone); None when it cannot be
    read, which is treated as no fetch time."""
    try:
        at = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(NEW_YORK).date().isoformat()


def traded_closes(bars: list[tuple], splits: Iterable[tuple[str, float]] | None = None) -> list[tuple]:
    """`bars` (ascending, each (date, close, dividend, split_factor, source, fetched_at, *rest)) with every yfinance
    bar put back on its traded basis: its close and its dividend multiplied by the product of the split factors dated
    after it and on or before its fetch day (the New York calendar day of `fetched_at`: an evening fetch after 20:00
    there is already the next day in UTC), the splits yfinance had already taken out of it. `splits` ((date, factor),
    the symbol's splits from every stored bar, final or not: `Store.splits_of`) are the ones counted; without it, the
    split factors of `bars` themselves. Every other bar (Tiingo's, a yfinance bar fetched before every later split,
    one with no fetch time, which is read as fetched before every split) comes back as it is. The same shape, a new
    list; pure."""
    found = [(d, float(f)) for d, f in splits if _is_split(f)] if splits is not None else \
        [(b[0], float(b[3])) for b in bars if _is_split(b[3])]
    if not found:
        return list(bars)
    days: dict[str, str | None] = {}         # fetch time -> its New York day: a fetch writes many rows with one stamp
    out: list[tuple] = []
    for b in bars:
        day, close, dividend, _, source, fetched = b[:6]
        factor = 1.0
        if source == YFINANCE and fetched:
            if fetched not in days:
                days[fetched] = _new_york_day(fetched)
            fetch_day = days[fetched]
            for split_day, split in found:
                if fetch_day is not None and day < split_day <= fetch_day:
                    factor *= split
        if factor == 1.0:
            out.append(b)
        else:
            out.append((day, close * factor, dividend * factor if dividend else dividend, *b[3:]))
    return out


def adjusted_closes(bars: list[tuple]) -> list[tuple[str, float]]:
    """bars: ascending (date, close, dividend, split_factor, ...), each close the traded close of its day (pass
    yfinance bars through `traded_closes` first). Returns ascending (date, adj_close)."""
    out: list[tuple[str, float]] = []
    factor = 1.0
    for i in range(len(bars) - 1, -1, -1):
        d, close, dividend, split = bars[i][:4]
        out.append((d, round(close * factor, 4)))
        if i > 0:
            prev_close = bars[i - 1][1]
            if dividend and prev_close:
                factor *= (prev_close - dividend) / prev_close
            if _is_split(split):
                factor /= split
    out.reverse()
    return out

"""The checker's own reading of a stored close on its traded basis.

yfinance's `history(auto_adjust=False)` states its closes split-adjusted as of the fetch: a row fetched after a split
already has that split taken out, while a row fetched before it, and every Tiingo row, is the close the day traded at.
A history that mixes the two steps by the split factor on a day with no split, which a check comparing closes across
days would read as a move. `traded` puts every close back on its traded basis first, so like is compared with like.

This is the checker's independent copy of `traded_closes` in `derive/adjust.py`, written again on purpose: the checker
imports nothing it checks (AGENTS.md), so a bug there is not shared here. The rule is the same, and
`tests/test_check_basis.py` holds the two to the same closes on the same bars. Change one, change both.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

YFINANCE = "yfinance"        # the one source whose stored closes are split-adjusted as of their fetch
NEW_YORK = ZoneInfo("America/New_York")


def _is_split(factor) -> bool:
    return bool(factor) and factor > 0 and factor != 1


def _fetch_day(fetched_at: str) -> str | None:
    """The New York calendar day of an ISO fetch time (UTC when it names no zone): an evening fetch after 20:00 there
    is already the next day in UTC. None when it cannot be read, which counts as no fetch time."""
    try:
        at = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(NEW_YORK).date().isoformat()


def traded(bars: list[tuple], splits: Iterable[tuple[str, float]]) -> list[tuple]:
    """`bars` (ascending, each (date, close, split_factor, source, fetched_at), as `Store.check_final_bars` reads them)
    with every yfinance close multiplied by each split dated after its day and on or before its fetch day in New York:
    the splits yfinance had already taken out of it. `splits` ((date, factor)) are the symbol's splits from every
    stored bar, final or not (`Store.check_splits`): on a daytime sync on an ex-date the days before it come back
    split-adjusted and final while the split's own bar is not final yet. A Tiingo bar, a yfinance bar fetched before
    every later split, and one with no fetch time (read as fetched before every split) come back as they are. The same
    shape, a new list; pure."""
    found = [(d, float(f)) for d, f in splits if _is_split(f)]
    if not found:
        return list(bars)
    out: list[tuple] = []
    for b in bars:
        day, close, _, source, fetched_at = b[:5]
        factor = 1.0
        fetch_day = _fetch_day(fetched_at) if source == YFINANCE and fetched_at else None
        if fetch_day is not None:
            for split_day, split in found:
                if day < split_day <= fetch_day:
                    factor *= split
        out.append(b if factor == 1.0 else (day, close * factor, *b[2:]))
    return out

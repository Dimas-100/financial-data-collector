"""The moving averages of a close and how far the close sits from each line a stock page draws (pure; no store).

The averages are simple means of the closes `shape.py` reads: the engine's held-adjusted final closes
(`engine.held_adjusted_bars`: adjusted for splits and dividends over every final bar, then the dates a price hold
covers dropped), passed here as (date, adjusted close), ascending. On days, the 50- and the 200-bar mean
(`AVERAGE_BARS`, `shape.py`'s, imported so there is one 200-day: the last of `daily` is the mean `vs_200d` divides
by, by the same arithmetic). On weeks, the 10- and the 40-week mean of the weekly closes, a week's close being its
last adjusted close, dated by that session (the ISO weeks `levels.weeks` folds the chart's weekly bars into; the
newest week is the one in progress, its close the newest). A mean is None until its window is full.

The distances are each line over the newest final close, less one: the 50- and 200-day, the 52-week high and low
(price_range_52w's newest row: final closes, split-adjusted, dividends left in, so on another basis than the averages;
each row says its own) and the owner's average cost per share in the Fidelity brokerage and the Roth (the accounts'
newest positions; the caller selects the accounts by institution and type). The close is the newest final close as
`shape.py` takes it (the last of the held-adjusted series: on its own day no later split or dividend scales it, so it
is the close itself, to four places); when a price hold covers it, nothing is measured from it, as the engine holds
every price-shape row then. Data only.
"""
from __future__ import annotations

from .levels import weeks
from .shape import AVERAGE_BARS

SHORT_BARS = 50          # the 50-day average: the mean of the last 50 adjusted closes (the 200-day is AVERAGE_BARS)
WEEK_SHORT = 10          # the 10-week average of the weekly closes
WEEK_LONG = 40           # the 40-week average

ITEMS = ("ma_50", "ma_200", "high_52w", "low_52w", "cost_brokerage", "cost_roth")     # the distance rows' order
FIDELITY = "fidelity"    # accounts.institution of the two accounts whose cost is drawn
COST_ITEMS = (("brokerage", "cost_brokerage"), ("roth_ira", "cost_roth"))    # accounts.account_type -> item
BASIS_AVERAGE = "closes, split- and dividend-adjusted"
BASIS_RANGE = "closes, split-adjusted, dividends in"
BASIS_COST = "average cost per share, the account's newest positions"


def _means(closes: list[float], n: int) -> list[float | None]:
    """The mean of the n closes ending at each index (`shape.py`'s arithmetic: the sum of the window over n), None
    until n exist."""
    return [sum(closes[i + 1 - n:i + 1]) / n if i + 1 >= n else None for i in range(len(closes))]


def _pair(adj: list[tuple[str, float]], short: int, long: int) -> list[tuple[str, float | None, float | None]]:
    closes = [c for _, c in adj]
    return list(zip((d for d, _ in adj), _means(closes, short), _means(closes, long)))


def daily(adj: list[tuple[str, float]]) -> list[tuple[str, float | None, float | None]]:
    """(date, 50-day, 200-day) for every one of `adj` (the held-adjusted final closes, ascending), each None until
    its window of closes is full."""
    return _pair(adj, SHORT_BARS, AVERAGE_BARS)


def week_closes(adj: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """(date, close) of each ISO week of `adj`: its last close, dated by that session."""
    return [(w[0], w[4]) for w in weeks([(d, c, c, c, c) for d, c in adj])]


def weekly(adj: list[tuple[str, float]]) -> list[tuple[str, float | None, float | None]]:
    """(date, 10-week, 40-week) for every ISO week of `adj`, dated by its last session, each None until full."""
    return _pair(week_closes(adj), WEEK_SHORT, WEEK_LONG)


def average_cost(positions: list[tuple[float, float]]) -> float | None:
    """One average cost per share over the positions, (quantity, avg_cost) each, held in the accounts of one kind: the
    one position's own cost as stored, or over more than one their mean weighted by quantity. None with none."""
    if not positions:
        return None
    if len(positions) == 1:
        return positions[0][1]
    return sum(q * c for q, c in positions) / sum(q for q, _ in positions)


def table_rows(adj: list[tuple[str, float]], day: str, range_row: tuple | None,
               costs: dict[str, list[tuple[float, float]]]) -> tuple[list[tuple], list[tuple]]:
    """What the engine step publishes for one symbol: moving_averages_raw rows (frame, date, ma_short, ma_long), on
    days (50, 200) and on weeks (10, 40), every one with at least the short mean, and price_distances_raw rows (item,
    value, close, distance, as_of, basis) in ITEMS order, each line found. `adj` is the held-adjusted final closes,
    `day` the date of the symbol's newest final close (held or not), `range_row` price_range_52w's newest row (date,
    high_52w, low_52w) or None, `costs` {account_type: [(quantity, avg_cost), ...]} of the Fidelity accounts.

    `close` is the newest final close and `as_of` its date; `distance` is the value over the close, less one, a
    fraction kept to six places, NULL for a close not above zero. No distance when a price hold covers the newest
    close (`adj` then ends before `day`)."""
    days = daily(adj)
    avg_rows = [("D", *r) for r in days if r[1] is not None]
    avg_rows += [("W", *r) for r in weekly(adj) if r[1] is not None]
    if not adj or adj[-1][0] != day:
        return avg_rows, []
    close = adj[-1][1]
    _, ma_50, ma_200 = days[-1]
    lines: dict[str, tuple[float | None, str]] = {"ma_50": (ma_50, BASIS_AVERAGE), "ma_200": (ma_200, BASIS_AVERAGE)}
    if range_row is not None and range_row[0] == day:
        lines.update(high_52w=(range_row[1], BASIS_RANGE), low_52w=(range_row[2], BASIS_RANGE))
    lines.update({item: (average_cost(costs.get(kind, [])), BASIS_COST) for kind, item in COST_ITEMS})
    dist_rows = []
    for item in ITEMS:
        value, basis = lines.get(item, (None, ""))
        if value is not None:
            dist_rows.append((item, value, close, round(value / close - 1, 6) if close > 0 else None, day, basis))
    return avg_rows, dist_rows

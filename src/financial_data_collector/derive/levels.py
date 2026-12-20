"""Support and resistance zones and trend lines for a stock page's chart, daily and weekly (pure; no store).

The rule is the swing desk's (webull commit 216f44eb, `webull_api/swingdesk/levels.py`), carried here as a copy so a
level means the same thing on both charts (`tests/test_levels.py` replays its tests on the same bars): a pivot is a
high (low) that is the extreme of `K` = 5 bars each side; pivot prices within `MERGE_ATRS` x the `ATR_BARS`-bar ATR
of their neighbour merge into a zone with a touch count; the nearest `KEEP` = 2 zones above the last close and 2 below
are kept, from the last `WINDOW` = 260 bars. A trend line runs through the last two pivot lows when the later is
higher (`up`) or the last two pivot highs when the later is lower (`down`), when the first of them is within
`WITHIN` = 120 bars of the last bar.

One deliberate difference: webull drops a line once a close goes through it; here the line is kept, with `broke_on`,
the day of the first close through it after its first pivot, so the chart can draw it faded from its break.

Bars are `(date, open, high, low, close)` tuples, ascending, `date` an ISO `YYYY-MM-DD` text (webull's are dicts with
a `date` object; the arithmetic is the same). The engine step reads them from final `daily_bars` (the bars step,
Alpaca, split-adjusted: a split restates the whole history, so levels are always on today's share basis), the only
highs and lows the warehouse has; webull reads Tiingo's split- AND dividend-adjusted bars, so an older level here can
differ from the swing desk's by the dividends paid since. The checker's price holds are about `prices` closes, not
these bars, so no hold applies here. Weekly bars are ISO weeks folded from the daily ones (`weeks`); the weekly frame
runs the same rule over the last 260 weeks. Data only: no wording, no verdict.
"""
from __future__ import annotations

from datetime import date

K = 5                  # a pivot is the extreme of K bars each side
WITHIN = 120           # a trend line's first pivot must be within this many bars of the last
WINDOW = 260           # the zones come from the last WINDOW bars (sessions on days, weeks on weeks)
MERGE_ATRS = 0.5       # pivot prices this many ATRs apart, or closer, are one zone
KEEP = 2               # zones kept each side of the close
ATR_BARS = 14          # the ATR is the simple mean of this many true ranges

DIRECTIONS = ("up", "down")

Bar = tuple  # (date, open, high, low, close)


def pivots(bars: list[Bar], k: int = K) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """(highs, lows): (index, price) of every bar whose high (low) is the extreme of the k bars each side of it and
    beyond every one of the k before it (so a flat top marks its first bar only)."""
    highs = [b[2] for b in bars]
    lows = [b[3] for b in bars]
    hi, lo = [], []
    for i in range(k, len(bars) - k):
        if highs[i] == max(highs[i - k:i + k + 1]) and highs[i] > max(highs[i - k:i]):
            hi.append((i, highs[i]))
        if lows[i] == min(lows[i - k:i + k + 1]) and lows[i] < min(lows[i - k:i]):
            lo.append((i, lows[i]))
    return hi, lo


def atr(bars: list[Bar], n: int = ATR_BARS) -> float | None:
    """The simple mean of the last n true ranges (the first bar's is its high - low; a later bar's also reaches to
    the prior close, so a gap counts); None with fewer than n bars."""
    if n <= 0 or len(bars) < n:
        return None
    start = len(bars) - n
    total = 0.0
    for i in range(start, len(bars)):
        _, _, high, low, _ = bars[i]
        if i == 0:
            total += high - low
        else:
            pc = bars[i - 1][4]
            total += max(high - low, abs(high - pc), abs(low - pc))
    return total / n


def zones(bars: list[Bar], *, close: float, atr: float, k: int = K, window: int = WINDOW) -> list[dict]:
    """Resistance zones above the close (nearest first), then support zones below it (nearest first), each
    {low, high, touches, kind}: the pivots of the last `window` bars, their prices sorted and chained while each is
    within MERGE_ATRS x atr of the one before. A zone is above when its middle is at or over the close."""
    hi, lo = pivots(bars[-window:], k)
    prices = sorted(p for _, p in hi + lo)
    groups: list[list[float]] = []
    for p in prices:
        if groups and p - groups[-1][-1] <= MERGE_ATRS * atr:
            groups[-1].append(p)
        else:
            groups.append([p])
    above, below = [], []
    for g in groups:
        z = {"low": round(min(g), 2), "high": round(max(g), 2), "touches": len(g)}
        mid = (z["low"] + z["high"]) / 2
        (above if mid >= close else below).append(z)
    above = [{**z, "kind": "resistance"} for z in sorted(above, key=lambda z: z["low"])[:KEEP]]
    below = [{**z, "kind": "support"} for z in sorted(below, key=lambda z: -z["high"])[:KEEP]]
    return above + below


def trend(bars: list[Bar], direction: str, *, k: int = K, within: int = WITHIN) -> dict | None:
    """The line through the last two pivot lows (`up`, when the later is higher) or pivot highs (`down`, when the
    later is lower), as {from_date, from_price, to_date, to_price, now, broke_on}: prices rounded to 2, `now` the line
    at the last bar, `broke_on` the date of the first close after the first pivot under it (`up`) or over it
    (`down`), else None. None with fewer than two such pivots, on the wrong slope, or when the first pivot is more
    than `within` bars before the last bar."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction is 'up' or 'down', not {direction!r}")
    hi, lo = pivots(bars, k)
    pts = lo if direction == "up" else hi
    if len(pts) < 2:
        return None
    (i1, p1), (i2, p2) = pts[-2], pts[-1]
    rising = p2 > p1
    if (direction == "up" and not rising) or (direction == "down" and rising):
        return None
    last = len(bars) - 1
    if last - i1 > within:
        return None
    slope = (p2 - p1) / (i2 - i1)

    def at(i: int) -> float:
        return p1 + slope * (i - i1)

    broke_on = None
    for j in range(i1 + 1, last + 1):
        c = bars[j][4]
        if (direction == "up" and c < at(j)) or (direction == "down" and c > at(j)):
            broke_on = bars[j][0]
            break
    return {"from_date": bars[i1][0], "from_price": round(p1, 2), "to_date": bars[i2][0], "to_price": round(p2, 2),
            "now": at(last), "broke_on": broke_on}


def weeks(bars: list[Bar]) -> list[Bar]:
    """The bars folded into ISO weeks (Monday to Sunday, keyed by ISO year and week, so a week across New Year is
    one): the first open, the highest high, the lowest low, the last close, dated by the week's last session. The
    newest week is the week in progress (its last session so far), so a weekly zone or line can change mid-week and
    settles once the week's last session, normally Friday's, is in."""
    out: list[list] = []
    key = None
    for d, o, h, l, c in bars:
        wk = date.fromisoformat(d).isocalendar()[:2]
        if wk != key:
            out.append([d, o, h, l, c])
            key = wk
        else:
            w = out[-1]
            w[0], w[2], w[3], w[4] = d, max(w[2], h), min(w[3], l), c
    return [tuple(w) for w in out]


def _frame(bars: list[Bar]) -> tuple[list[dict], list[dict | None]]:
    a = atr(bars)
    found = zones(bars, close=bars[-1][4], atr=a) if bars and a else []
    return found, [trend(bars, d) for d in DIRECTIONS]


def build(bars: list[Bar]) -> dict[str, tuple[list[dict], list[dict | None]]]:
    """{"D": (zones, [up, down]), "W": (zones, [up, down])}: the rule on the daily bars and on their ISO weeks, the
    zones of each from its last WINDOW bars, a trend that the rule does not find None. No zones without an ATR."""
    return {"D": _frame(bars), "W": _frame(weeks(bars))}


def table_rows(bars: list[Bar]) -> tuple[list[tuple], list[tuple]]:
    """What the engine step publishes for one symbol's final daily bars: price_levels_raw rows (frame, kind, rank,
    low, high, touches, close, distance, as_of) and trend_lines_raw rows (frame, direction, from_date, from_price,
    to_date, to_price, now_value, broke_on, as_of). `close` is the last final close and `as_of` its date, on both
    frames; `rank` 1 is the zone nearest the close on its side; `distance` is the zone's nearest edge over the close
    less one (resistance: its low; support: its high), a fraction kept to six places, and 0 when the close lies inside
    the zone (low <= close <= high: the zone's side is decided by its middle, so a zone straddling the close would
    otherwise read a resistance below the close or a support above it); None for a close not above zero. `now_value`
    is the line at the last bar, not rounded. ([], []) with no bars."""
    if not bars:
        return [], []
    as_of, close = bars[-1][0], bars[-1][4]
    zone_rows: list[tuple] = []
    line_rows: list[tuple] = []
    for frame, (found, lines) in build(bars).items():
        rank = {"resistance": 0, "support": 0}
        for z in found:
            rank[z["kind"]] += 1
            edge = z["low"] if z["kind"] == "resistance" else z["high"]
            distance = (None if close <= 0 else 0.0 if z["low"] <= close <= z["high"]
                        else round(edge / close - 1, 6))
            zone_rows.append((frame, z["kind"], rank[z["kind"]], z["low"], z["high"], z["touches"], close, distance,
                              as_of))
        for direction, t in zip(DIRECTIONS, lines):
            if t is not None:
                line_rows.append((frame, direction, t["from_date"], t["from_price"], t["to_date"], t["to_price"],
                                  t["now"], t["broke_on"], as_of))
    return zone_rows, line_rows

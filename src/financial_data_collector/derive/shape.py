"""The price shape of one symbol on its newest final close: how far it sits under its 52-week high and from its 200-day
average, and how its last week compares with the market fund's and its sector fund's.

Pure: no SQL, no store. Every figure is on adjusted closes (`adjust.adjusted_closes` over the bars it is given), so a
split or a dividend does not bend a high or an average. A bar is (date, close, dividend, split_factor, source,
fetched_at), ascending. The engine passes `engine.held_adjusted_bars`: already adjusted over every final bar, held
closes then left out (adjusting those again changes nothing), so a held ex-date's split still applies.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from ..models import ScoreRow
from . import sources
from .adjust import adjusted_closes

METRICS = ("off_high_52w", "vs_200d", "week_vs_market", "week_vs_sector", "volatility_2y")
INPUTS = ("close",)
HIGH_DAYS = 365          # the 52-week high: the highest adjusted close over the 365 calendar days ending the day
HIGH_MIN_DAYS = 300      # ... and it needs a close at least this many days back
AVERAGE_BARS = 200       # the 200-day average: the mean of the last 200 adjusted closes
WEEK_BARS = 5            # a week: 5 trading bars back
VOL_DAYS = 730           # own volatility: the adjusted closes dated within 730 calendar days ending the day
VOL_MIN_DAYS = 700       # ... and it needs a close at least this many days back
YEAR_BARS = 252          # annualised by the square root of a trading year


def _row(symbol: str, day: str, metric: str, srcs: list[dict], value: float | None = None, status: str = "ok",
         reason: str | None = None) -> ScoreRow:
    return ScoreRow(symbol, day, metric, value, None, None, status, reason, INPUTS, tuple(srcs))


def _adjusted(bars) -> list[tuple[str, float]]:
    return adjusted_closes([(b[0], b[1], b[2], b[3]) for b in bars])


def _shift(day: str, days: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


def _relative(symbol: str, day: str, metric: str, own: dict, start: str, ret: float, bench, missing: str) -> ScoreRow:
    """The symbol's return from `start` to `day` minus the benchmark's between the same two dates."""
    if bench is None:
        return _row(symbol, day, metric, [own], status="unsupported", reason=missing)
    bsym, bbars = bench
    badj = dict(_adjusted(bbars))
    for d in (day, start):
        if not badj.get(d):
            return _row(symbol, day, metric, [own], status="unsupported", reason=f"no {bsym} close on {d}")
    braw = next(b for b in bbars if b[0] == day)
    bret = badj[day] / badj[start] - 1
    srcs = [own, sources.price(braw[4], day, braw[5]),
            sources.derived(f"adjusted closes {start}..{day} ({WEEK_BARS + 1} bars)",
                            f"{symbol} {ret:+.6f}, {bsym} {bret:+.6f}", day)]
    return _row(symbol, day, metric, srcs, ret - bret)


def _volatility(symbol: str, day: str, bars, adj: list[tuple[str, float]], own: dict) -> ScoreRow:
    """Own volatility: the sample standard deviation of the daily log returns between consecutive adjusted closes dated
    within VOL_DAYS calendar days ending the day, times the square root of YEAR_BARS, as a fraction (0.28 = 28%)."""
    if bars[0][0] > _shift(day, VOL_MIN_DAYS):
        return _row(symbol, day, "volatility_2y", [own], status="not_enough_history",
                    reason=f"needs a close {VOL_MIN_DAYS} days back; the first is {bars[0][0]}")
    start = _shift(day, VOL_DAYS)
    window = [(d, c) for d, c in adj if d >= start]
    if any(c <= 0 for _, c in window):
        return _row(symbol, day, "volatility_2y", [own], status="unsupported", reason="no positive close")
    returns = [math.log(b[1] / a[1]) for a, b in zip(window, window[1:])]
    if len(returns) < 2:
        return _row(symbol, day, "volatility_2y", [own], status="not_enough_history",
                    reason=f"needs 2 daily returns; has {len(returns)}")
    mean = sum(returns) / len(returns)
    sd = math.sqrt(sum((r - mean) ** 2 for r in returns) / (len(returns) - 1))
    value = round(sd * math.sqrt(YEAR_BARS), 6)
    return _row(symbol, day, "volatility_2y",
                [own, sources.derived(f"adjusted closes {window[0][0]}..{day} ({len(window)} bars)",
                                      f"{len(returns)} daily log returns", day)], value)


def price_shape(symbol: str, day: str, bars, market: tuple[str, list] | None,
                sector: tuple[str, list] | None) -> list[ScoreRow]:
    """The five price-shape rows of `symbol` on `day`, in METRICS order. `bars` are the symbol's held final bars;
    `market` / `sector` are (benchmark symbol, its held final bars), or None when there is none to compare with.
    "Held" bars come from `engine.held_adjusted_bars` (raw bars work too: they are adjusted here)."""
    bars = [b for b in bars if b[0] <= day]
    if not bars:
        return [_row(symbol, day, m, [], status="not_enough_history", reason="no final close") for m in METRICS]
    adj = _adjusted(bars)
    last = bars[-1]
    own = sources.price(last[4], last[0], last[5])
    close = adj[-1][1]
    out: list[ScoreRow] = []
    vol = _volatility(symbol, day, bars, adj, own)

    # off_high_52w
    start = _shift(day, HIGH_DAYS)
    window = [(d, c) for d, c in adj if d >= start]
    if bars[0][0] > _shift(day, HIGH_MIN_DAYS):
        out.append(_row(symbol, day, "off_high_52w", [own], status="not_enough_history",
                        reason=f"needs a close {HIGH_MIN_DAYS} days back; the first is {bars[0][0]}"))
    else:
        hi_date, hi = max(window, key=lambda dc: dc[1])
        out.append(_row(symbol, day, "off_high_52w",
                        [own, sources.derived(f"adjusted closes {start}..{day} ({len(window)} bars)",
                                              f"high {hi:.4f} on {hi_date}", day)],
                        close / hi - 1 if hi > 0 else None,
                        "ok" if hi > 0 else "unsupported", None if hi > 0 else "no positive close"))

    # vs_200d
    if len(adj) < AVERAGE_BARS:
        out.append(_row(symbol, day, "vs_200d", [own], status="not_enough_history",
                        reason=f"needs {AVERAGE_BARS} closes; has {len(adj)}"))
    else:
        w = adj[-AVERAGE_BARS:]
        mean = sum(c for _, c in w) / AVERAGE_BARS
        out.append(_row(symbol, day, "vs_200d",
                        [own, sources.derived(f"adjusted closes {w[0][0]}..{w[-1][0]} ({AVERAGE_BARS} bars)",
                                              f"mean {mean:.4f}", day)],
                        close / mean - 1 if mean > 0 else None,
                        "ok" if mean > 0 else "unsupported", None if mean > 0 else "no positive close"))

    # week_vs_market, week_vs_sector
    if len(adj) < WEEK_BARS + 1:
        reason = f"needs {WEEK_BARS + 1} closes; has {len(adj)}"
        out += [_row(symbol, day, m, [own], status="not_enough_history", reason=reason)
                for m in ("week_vs_market", "week_vs_sector")]
        return out + [vol]
    w_start, c0 = adj[-(WEEK_BARS + 1)]
    if not c0:
        out += [_row(symbol, day, m, [own], status="unsupported", reason=f"no {symbol} close on {w_start}")
                for m in ("week_vs_market", "week_vs_sector")]
        return out + [vol]
    ret = close / c0 - 1
    out.append(_relative(symbol, day, "week_vs_market", own, w_start, ret, market, "no market fund"))
    out.append(_relative(symbol, day, "week_vs_sector", own, w_start, ret, sector, "no sector"))
    return out + [vol]

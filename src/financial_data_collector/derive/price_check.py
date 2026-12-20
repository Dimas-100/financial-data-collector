"""A business beside its price (pure; no SQL, no store): what `business_price`, `valuation_ranges` and `earnings_mix`
serve (migration 0054 says what each column is).

`series` sets the twelve months' operating profit a share, as the market knew it on each day (the valuation_daily
row's statements, which come out on their filing day), beside the split-adjusted close, week by week, both from 100.
A share's figure is used, not the company's total, because it is a share's price it stands beside: one company's
buybacks and another's new shares both count. A company whose operating profit was missing or not above zero somewhere
in the window is measured on its sales a share instead, all the way through: an index of a loss has no meaning.

`ranges` is where each price measure has been over the days its percentile is ranked on (`scores.measured`, the one
rule for which days count). `mix` is the newest day's earnings beside the operating profit they came with.
"""
from __future__ import annotations

from datetime import date
from statistics import median, quantiles

from ..config import EngineSettings
from . import scores

OPERATING = "operating_income"
REVENUE = "revenue"
METRICS = ("pe", "p_fcf", "ev_ebit", "ps")
MISSING_SHARE = 0.05           # an operating profit missing on more of the weeks than this moves a company to sales


def _week(day: str) -> tuple[int, int]:
    return tuple(date.fromisoformat(day).isocalendar()[:2])


def _weekly(days: list[str]) -> list[str]:
    """The last day of each week of `days` (ascending)."""
    return [d for d, nxt in zip(days, [*days[1:], None]) if nxt is None or _week(nxt) != _week(d)]


def _points(days: list[str], closes: dict[str, float], rows: dict[str, dict], figure) -> list[tuple]:
    """(date, period_end, close, figure a share) of each day whose figure, market cap and close are known."""
    out = []
    for d in days:
        row, close = rows[d], closes[d]
        value, cap = figure(row), row.get("market_cap")
        if value is not None and cap is not None and cap > 0:
            out.append((d, row["ttm_period_end"], close, value * close / cap))
    return out


def series(closes: list[tuple[str, float]], rows: list[dict], ttm: dict[str, dict], day: str,
           s: EngineSettings) -> list[tuple]:
    """The rows of `business_price` after its symbol: (date, basis, period_end, close, per_share, price_index,
    business_index), ascending; [] when it cannot be measured.

    closes: the symbol's final closes with splits taken out. rows: its held valuation_daily rows. ttm: its company's
    financials_ttm rows by period_end. day: the newest final close's date, which must be one of the points."""
    start = scores._years_before(day, s.history_years)
    of_day = {d: c for d, c in closes if start <= d <= day and c > 0}
    usable = {r["date"]: r for r in rows if r["date"] in of_day and r["status"] == "ok" and r.get("ttm_period_end")}
    days = _weekly(sorted(usable))
    if not days or days[-1] != day:
        return []

    def profit(row: dict):
        return (ttm.get(row["ttm_period_end"]) or {}).get("operating_income")

    for basis, figure, gaps in ((OPERATING, profit, MISSING_SHARE), (REVENUE, lambda r: r.get("revenue_ttm"), 1.0)):
        points = _points(days, of_day, usable, figure)
        if (points and points[-1][0] == day and all(p[3] > 0 for p in points)
                and len(days) - len(points) <= gaps * len(days)
                and (date.fromisoformat(day) - date.fromisoformat(points[0][0])).days >= s.min_history_days):
            _, _, close0, base = points[0]
            return [(d, basis, end, close, per_share, round(100 * close / close0, 4), round(100 * per_share / base, 4))
                    for d, end, close, per_share in points]
    return []


def ranges(rows: list[dict], ttm: dict[str, dict], day: str, s: EngineSettings) -> list[tuple]:
    """The rows of `valuation_ranges` after its symbol: (metric, date, low, p25, median, p75, high, days), for each of
    METRICS with a value on `day` and at least `min_history_days` behind it."""
    rows = [r for r in rows if r["date"] <= day]
    out: list[tuple] = []
    if not rows or rows[-1]["date"] != day:
        return out
    for metric in METRICS:
        history = scores.measured(metric, rows, ttm, day, s)
        if (len(history) < 2 or history[-1][0] != day
                or (date.fromisoformat(day) - date.fromisoformat(history[0][0])).days < s.min_history_days):
            continue
        values = [v for _, v in history]
        q = quantiles(values, n=4, method="inclusive")
        out.append((metric, day, min(values), q[0], median(values), q[2], max(values), len(values)))
    return out


def mix(rows: list[dict], ttm: dict[str, dict], day: str) -> list[tuple]:
    """The row of `earnings_mix` after its symbol: (date, period_end, net_income_ttm, operating_income_ttm), [] when
    `day` has no earnings or their period no operating profit."""
    newest = next((r for r in rows if r["date"] == day), None)
    end = newest and newest.get("ttm_period_end")
    net = newest and newest.get("net_income_ttm")
    operating = (ttm.get(end) or {}).get("operating_income")
    return [] if net is None or operating is None else [(day, end, net, operating)]

"""Figures stated in another currency, in dollars (pure).

A company that reports in euros or Taiwan dollars is priced here in dollars, so its figures are turned into dollars
before anything is made of them: a flow (sales, earnings, cash) at the average rate of its own days, a balance at its
last day's rate. That is how a company translates its own foreign business. A share count has no currency. A figure
the rates do not cover is left out, never turned at some other day's rate.

FRED quotes some currencies one way and some the other: `DEXUSEU` is dollars for one euro, `DEXTAUS` Taiwan dollars for
one dollar. `PER_DOLLAR` names the second kind, and `to_dollars` takes every series as FRED gives it and turns those
into dollars for one unit, day by day, before anything else: a flow's rate is then the average of the days' dollars for
one unit, the same rule for both kinds.

A rival's figures in the naming company's currency (migration 0064, `peer_comparison`) use their own table, `FX`: each
currency's series and the way FRED quotes it, fetched by the macro step, and `period_rate`, the mean of the daily
rates over the period's months (whole calendar months for a period ending on a month's last day), with a floor
on how many days it needs.
"""
from __future__ import annotations

import calendar
import re
from bisect import bisect_left, bisect_right
from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction

from ..models import Fact

RATES = {"EUR": "DEXUSEU", "TWD": "DEXTAUS"}  # FRED's daily series for each currency
PER_DOLLAR = frozenset({"TWD"})               # FRED quotes these as units of the currency for one dollar
RATE_DAYS = 10                   # a rate older than this does not speak for a day (a long holiday, a late release)


def _near(day: str, other: str) -> bool:
    return abs((date.fromisoformat(day) - date.fromisoformat(other)).days) <= RATE_DAYS


def dollars_per_unit(currency: str, series: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """A currency's FRED series as dollars for one unit of it: as given, or each day's rate turned over for a currency
    FRED quotes per dollar (`PER_DOLLAR`). A rate not above zero is no rate."""
    if currency not in PER_DOLLAR:
        return series
    return [(d, 1.0 / r) for d, r in series if r > 0]


def to_dollars(facts: list[Fact], rates: dict[str, list[tuple[str, float]]]) -> list[Fact]:
    """`facts` with those of a company's own reports (taxonomy `report`) in dollars. rates: by currency, ascending
    (date, rate) as FRED gives it (`RATES`; a `PER_DOLLAR` currency's is turned over first). Every other fact is given
    back as it is."""
    rates = {c: dollars_per_unit(c, series) for c, series in rates.items()}
    days = {c: [d for d, _ in series] for c, series in rates.items()}
    out: list[Fact] = []
    for f in facts:
        if f.taxonomy != "report" or f.unit in ("USD", "shares"):
            out.append(f)
            continue
        series, on = rates.get(f.unit) or [], days.get(f.unit) or []
        last = bisect_right(on, f.period_end) - 1
        if last < 0 or not _near(f.period_end, on[last]):
            continue
        rate = series[last][1]
        if f.period_start:
            first = bisect_left(on, f.period_start)
            if first > last or not _near(f.period_start, on[first]):
                continue
            rate = sum(r for _, r in series[first:last + 1]) / (last + 1 - first)
        out.append(replace(f, unit="USD", value=f.value * rate))
    return out


def rates_from(last: str | None, today: date) -> str:
    """Where the next fetch of a rate series starts: the whole span the reports need, else a month before its newest."""
    return (date(today.year - 8, 1, 1) if last is None else date.fromisoformat(last) - timedelta(days=30)).isoformat()


# ---- a rival's figures in the naming company's currency (migration 0064, the view `peer_comparison`) ----------------
#
# A share among the named companies mixes two companies' sales, and a rival may report in another currency (a Danish
# maker in kroner). Its figure is turned into the naming company's currency at the period's average rate, from FRED's
# daily series. Each currency here names its series and the way FRED quotes it: `per_dollar` is units of the currency
# for one US dollar (DEXDNUS: kroner for one dollar), `dollars_per_unit` US dollars for one unit of it (DEXUSEU: dollars
# for one euro, the OPPOSITE way). A currency not in this table has no rate: its share is not worked, never estimated.

FX = {
    "USD": None,                                  # the dollar itself: one dollar a dollar, no series
    "EUR": ("DEXUSEU", "dollars_per_unit"),       # U.S. dollars to one euro
    "GBP": ("DEXUSUK", "dollars_per_unit"),       # U.S. dollars to one British pound
    "DKK": ("DEXDNUS", "per_dollar"),             # Danish kroner to one U.S. dollar
    "JPY": ("DEXJPUS", "per_dollar"),             # Japanese yen to one U.S. dollar
    "CHF": ("DEXSZUS", "per_dollar"),             # Swiss francs to one U.S. dollar
}
FX_DIRECTIONS = ("per_dollar", "dollars_per_unit")
FX_SERIES = tuple(entry[0] for entry in FX.values() if entry is not None)       # what the macro step fetches
FX_MIN_PER_MONTH = 14    # observations a period's rate needs for each of its months: FRED's H.10 rates come on about
                         # 21 US business days a month, so two thirds of them (42 for a quarter)
FX_PLACES = 10           # a published rate's decimal places (a yen is 0.0067 dollars: six places would lose most of it)

# The words a unit's scale is written in after its currency ("DKK millions"); no word is the currency itself.
SCALES = {"": 1, "units": 1, "thousands": 10 ** 3, "millions": 10 ** 6, "billions": 10 ** 9}
_CURRENCY = re.compile(r"[A-Z]{3}")


def money_unit(unit: str) -> tuple[str, int] | None:
    """A unit of money as (currency, scale): "DKK millions" is ("DKK", 1000000), "USD" ("USD", 1). The currency is the
    unit's first word, three capital letters (ISO 4217's form); the rest, when there is any, one word of `SCALES`.
    None for anything else ("percent", "millions", "USD per share"): no share is worked on it."""
    if not isinstance(unit, str):
        return None
    words = unit.split()
    if not 1 <= len(words) <= 2 or not _CURRENCY.fullmatch(words[0]):
        return None
    scale = words[1].lower() if len(words) == 2 else ""
    return (words[0], SCALES[scale]) if scale in SCALES else None


def _dollars_each_day(currency: str, rates: dict[str, list[tuple[str, float]]]) -> dict[str, Fraction] | None:
    """US dollars for one unit of `currency` on each day its series has, exactly as FRED's figure reads (`repr`, the
    shortest form that reads back as it); None for a currency `FX` does not have. The dollar has no series: the caller
    treats it as one on every day. A rate not above zero is no rate."""
    entry = FX.get(currency, False)
    if entry is False or entry is None:
        return None
    series, direction = entry
    out: dict[str, Fraction] = {}
    for day, value in rates.get(series, []):
        rate = Fraction(repr(value))
        if rate > 0:
            out[day] = rate if direction == "dollars_per_unit" else 1 / rate
    return out


def window(period_end: str, months: int) -> tuple[str, str]:
    """The days a period's average rate is taken over, ending with `period_end` itself. A period ending on the last
    day of its month is `months` whole calendar months: from the 1st of the month `months - 1` before its own (a
    quarter ending 2026-06-30 reads 2026-04-01 to 2026-06-30, one ending 2026-02-28 reads 2025-12-01 to 2026-02-28).
    Any other end (a 52/53-week calendar's) starts the day after the same day `months` months before it, the day
    clamped to that month's length: a 13-week quarter ending on a Saturday early in a month, 2026-08-01, reads
    2026-05-02 to 2026-08-01 (its May is in it, and no day before its start); a year ending 2026-02-01 reads 2025-02-02
    to 2026-02-01."""
    end = date.fromisoformat(period_end)
    if end.day == calendar.monthrange(end.year, end.month)[1]:
        first = end.year * 12 + end.month - 1 - (months - 1)
        return date(first // 12, first % 12 + 1, 1).isoformat(), period_end
    index = end.year * 12 + end.month - 1 - months
    year, month = index // 12, index % 12 + 1
    before = date(year, month, min(end.day, calendar.monthrange(year, month)[1]))
    return (before + timedelta(days=1)).isoformat(), period_end


def period_rate(theirs: str, ours: str, period_end: str, months: int,
                rates: dict[str, list[tuple[str, float]]]) -> tuple[Fraction | None, int, str | None, str]:
    """Units of `ours` for one unit of `theirs` over a period: the mean of each day's rate (the day's dollars for one
    unit of theirs over its dollars for one unit of ours) on the days in `window` that have every series needed, as
    (rate, days used, the series read joined by ',', status). `rates`: by FRED series id, (date, value) as FRED gives
    it. Status `ok`; `unknown_currency` when either currency is not in `FX` (rate None, nothing read); `no_rate` when
    fewer than FX_MIN_PER_MONTH x `months` days have a rate (rate None: a missing rate is never estimated). One
    currency against itself is 1 on no series (`ok`, 0 days, series None)."""
    if theirs not in FX or ours not in FX:
        return None, 0, None, "unknown_currency"
    if theirs == ours:
        return Fraction(1), 0, None, "ok"
    first, last = window(period_end, months)
    sides = [_dollars_each_day(c, rates) for c in (theirs, ours)]
    named = ",".join(FX[c][0] for c in (theirs, ours) if FX[c] is not None)
    days = sorted(set.intersection(*[{d for d in s if first <= d <= last} for s in sides if s is not None]))
    if len(days) < FX_MIN_PER_MONTH * months:
        return None, len(days), named, "no_rate"
    def on(side: dict[str, Fraction] | None, day: str) -> Fraction:
        return Fraction(1) if side is None else side[day]
    total = sum((on(sides[0], d) / on(sides[1], d) for d in days), Fraction(0))
    return total / len(days), len(days), named, "ok"

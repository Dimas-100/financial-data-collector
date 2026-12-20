"""Key metrics, the collector's side (migration 0064; investing design 2026-12-12, 6.2 and 6.3): a rival's folder is
published while a tracked list names it, the plan (each measure's `why`, the rivals, the outside topics) and the
outside reports are published as written, and `peer_comparison` sets each rival's lines against ours, with a share
among the named companies worked at the period's average exchange rate. Every company and every value here is made
up: ACME is the naming company, RIVL a rival reporting in kroner, EURO one reporting in euros."""
import csv
import dataclasses
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.derive import currency
from financial_data_collector.derive import figures as F
from financial_data_collector.models import AccountRef
from financial_data_collector.store import Store

HEADER = ["id", "period_end", "period", "metric", "kind", "value", "low", "high", "unit", "source", "checked",
          "supersedes"]
SRC = "0000000000-26-000001 EX-99.1"
ENDS = {"Q1 FY2025": "2025-03-31", "Q2 FY2025": "2025-06-30", "Q3 FY2025": "2025-09-30",
        "Q1 FY2026": "2026-03-31", "Q2 FY2026": "2026-06-30", "Q3 FY2026": "2026-09-30"}
OUTSIDE_HEADER = ["id", "topic", "outlet", "published", "claim", "value", "unit", "address", "opened"]
TODAY = "2026-12-13"


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _m(i: str, label: str, unit: str = "USD millions", kind: str = "line", **extra) -> dict:
    return {"id": i, "label": label, "kind": kind, "unit": unit, "definition": "THE COMPANY'S WORDS"} | extra


def _peer(ticker: str = "RIVL", lines: tuple = ("rival_x", "rival_y"), compare: tuple = ("brand_a", "brand_b"),
          kind: str = "share", note: str = "RIVL REPORTS ADJUSTED SALES; OURS ARE AS REPORTED") -> dict:
    return {"ticker": ticker, "lines": list(lines), "compare": list(compare), "kind": kind, "note": note}


def _acme(peers: list[dict] = (), outside: list[dict] = (), *, status: str = "active", metrics: list[dict] = None,
          ticker: str = "ACME") -> dict:
    metrics = metrics or [_m("brand_a", "Brand A", why="Half the franchise: reason 3.", ties=["r3", "f1"]),
                          _m("brand_b", "Brand B", why="The other half."),
                          _m("margin_pct", "Gross margin", "percent", "metric"),
                          _m("guide", "Revenue guidance", kind="guidance")]
    return {"version": 2, "ticker": ticker, "role": "tracked", "status": status, "confirmed": True,
            "metrics": metrics, "watch": [], "compare_watch": [], "reason_watch": [], "peers": list(peers),
            "outside": list(outside)}


def _rival(ticker: str = "RIVL", unit: str = "DKK millions", role: str = "peer") -> dict:
    return {"version": 2, "ticker": ticker, "role": role, "status": "active", "confirmed": True,
            "metrics": [_m("rival_x", "Rival X", unit), _m("rival_y", "Rival Y", unit),
                        _m("rival_margin", "Rival gross margin", "percent", "metric")],
            "watch": [], "compare_watch": [], "reason_watch": [], "peers": [], "outside": []}


def _row(period: str, metric: str, value, unit: str, end: str | None = None, kind: str = "line") -> list:
    return [end or ENDS[period], period, metric, kind, value, "", "", unit, SRC, "2026-11-01", ""]


# ACME's brands, USD millions: a year earlier 100 + 50, 110 + 60, 120 + 70; this year 200 + 100, 220 + 110, 240 + 120
ACME_ROWS = [_row(p, "brand_a", a, "USD millions") for p, a in
             zip(ENDS, (100, 110, 120, 200, 220, 240))] + [
            _row(p, "brand_b", b, "USD millions") for p, b in zip(ENDS, (50, 60, 70, 100, 110, 120))] + [
            _row(p, "margin_pct", m, "percent", kind="metric") for p, m in zip(ENDS, (80, 81, 82, 78, 80, 83.5))]
# RIVL, DKK millions, this year only: 640 + 640, 700 + 708, 800 + 800
RIVL_ROWS = [_row(p, "rival_x", x, "DKK millions") for p, x in zip(list(ENDS)[3:], (640, 700, 800))] + [
             _row(p, "rival_y", y, "DKK millions") for p, y in zip(list(ENDS)[3:], (640, 708, 800))]


def _ledger(content: Path, symbol: str, doc: dict | None, rows: list[list] | None,
            outside: list[list] | str | None = None) -> Path:
    folder = content / "tracking" / symbol
    folder.mkdir(parents=True, exist_ok=True)
    if doc is not None:
        (folder / "metrics.json").write_text(json.dumps(doc), encoding="utf-8")
    if rows is not None:
        with (folder / "figures.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows([n, *r] for n, r in enumerate(rows, start=1))
    if isinstance(outside, str):
        (folder / "outside.csv").write_text(outside, encoding="utf-8")
    elif outside is not None:
        with (folder / "outside.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(OUTSIDE_HEADER)
            w.writerows(outside)
    return folder


def _days(first: str, last: str, value: float, skip: int = 0) -> list[tuple[str, float]]:
    """A FRED daily series: `value` on every weekday from `first` to `last`, less the first `skip` of them."""
    out, d, end = [], date.fromisoformat(first), date.fromisoformat(last)
    while d <= end:
        if d.weekday() < 5:
            out.append((d.isoformat(), value))
        d += timedelta(days=1)
    return out[skip:]


# Kroner: 6.4 to the dollar every weekday of 2026, so a krone is 0.15625 dollars
DKK = {"DEXDNUS": _days("2026-01-01", "2026-12-31", 6.4)}


def _build(content: Path, rates: dict | None = None, past: tuple[str, ...] = ("ACME",)) -> F.Published:
    return F.build(content / "tracking", past_call=lambda symbol: symbol in past, rates=DKK if rates is None else rates,
                   today=TODAY)


def _rows_of(got: F.Published, peer: str = "RIVL") -> dict[str, F.PeerComparisonRow]:
    return {r.period: r for r in got.comparisons if r.peer == peer}


# ---- the rate: the table, the direction, the period's mean, the floor -------------------------------------------

def test_each_currency_names_its_series_and_the_way_fred_quotes_it():
    assert currency.FX["DKK"] == ("DEXDNUS", "per_dollar")            # kroner for one dollar
    assert currency.FX["EUR"] == ("DEXUSEU", "dollars_per_unit")      # dollars for one euro: the opposite way
    assert currency.FX["USD"] is None
    assert {direction for _, direction in filter(None, currency.FX.values())} <= set(currency.FX_DIRECTIONS)
    assert set(currency.FX_SERIES) == {"DEXDNUS", "DEXUSEU", "DEXUSUK", "DEXJPUS", "DEXSZUS"}
    # the statements' own table (figures turned into dollars) agrees where both name a currency
    assert currency.RATES["EUR"] == currency.FX["EUR"][0] and "EUR" not in currency.PER_DOLLAR


def test_the_rate_runs_the_right_way_for_both_kinds_of_quote():
    q1 = ("2026-03-31", 3)
    eur = {"DEXUSEU": _days("2026-01-01", "2026-03-31", 1.25)}        # 1.25 dollars for one euro
    rate, days, series, how = currency.period_rate("EUR", "USD", *q1, eur)
    assert (rate, series, how) == (Fraction(5, 4), "DEXUSEU", "ok") and days == len(eur["DEXUSEU"])
    assert currency.period_rate("USD", "EUR", *q1, eur)[0] == Fraction(4, 5)          # a dollar is 0.8 euros
    rate, _, series, how = currency.period_rate("DKK", "USD", *q1, DKK)
    assert (rate, series, how) == (Fraction(5, 32), "DEXDNUS", "ok")                  # 1 / 6.4: a krone is 0.15625
    assert currency.period_rate("USD", "DKK", *q1, DKK)[0] == Fraction(32, 5)         # a dollar is 6.4 kroner
    both = DKK | eur                                                                    # a cross rate: euros per krone
    rate, _, series, how = currency.period_rate("DKK", "EUR", *q1, both)
    assert (rate, series, how) == (Fraction(5, 32) / Fraction(5, 4), "DEXDNUS,DEXUSEU", "ok")
    assert currency.period_rate("USD", "USD", *q1, {}) == (1, 0, None, "ok")
    assert currency.period_rate("SEK", "USD", *q1, DKK) == (None, 0, None, "unknown_currency")


def test_the_rate_is_the_mean_of_the_days_in_the_periods_months():
    assert currency.window("2026-03-31", 3) == ("2026-01-01", "2026-03-31")
    assert currency.window("2026-09-26", 3) == ("2026-06-27", "2026-09-26")          # a quarter ending on a Saturday
    assert currency.window("2026-05-31", 3) == ("2026-03-01", "2026-05-31")
    # 8 kroner a dollar in January, 4 after: the mean of each day's dollars for one krone, not of the quotes
    series = _days("2026-01-01", "2026-01-31", 8.0) + _days("2026-02-01", "2026-03-31", 4.0)
    series += _days("2025-12-01", "2025-12-31", 100.0) + _days("2026-04-01", "2026-04-30", 100.0)   # outside it
    rate, days, _, _ = currency.period_rate("DKK", "USD", "2026-03-31", 3, {"DEXDNUS": sorted(series)})
    jan, rest = len(_days("2026-01-01", "2026-01-31", 0)), len(_days("2026-02-01", "2026-03-31", 0))
    assert days == jan + rest and rate == (Fraction(1, 8) * jan + Fraction(1, 4) * rest) / (jan + rest)
    # a day with no number, or one not above zero, is no rate
    assert currency.period_rate("DKK", "USD", "2026-03-31", 3, {"DEXDNUS": [(d, 0.0) for d, _ in series]})[3] == \
        "no_rate"


def test_a_period_ending_on_a_months_last_day_is_whole_calendar_months():
    assert currency.window("2026-06-30", 3) == ("2026-04-01", "2026-06-30")          # never from 31 March
    assert currency.window("2026-02-28", 3) == ("2025-12-01", "2026-02-28")          # never from 29 November
    assert currency.window("2028-02-29", 3) == ("2027-12-01", "2028-02-29")          # a leap year
    assert currency.window("2027-02-28", 12) == ("2026-03-01", "2027-02-28")
    assert currency.window("2028-02-28", 3) == ("2027-11-29", "2028-02-28")          # not the last day in a leap year
    # a day just before the quarter is not in its rate
    series = _days("2026-03-31", "2026-03-31", 1000.0) + _days("2026-04-01", "2026-06-30", 6.4)
    rate, days, _, how = currency.period_rate("DKK", "USD", "2026-06-30", 3, {"DEXDNUS": series})
    assert (rate, days, how) == (Fraction(5, 32), len(series) - 1, "ok")


def test_a_quarter_ending_early_in_a_month_reads_all_of_its_own_days():
    # a 13-week quarter ending Saturday 2026-08-01 runs about 2026-05-03 to 2026-08-01: its May is in the window, and
    # June 1st is no start (that would drop May and still pass the floor)
    assert currency.window("2026-08-01", 3) == ("2026-05-02", "2026-08-01")
    may = _days("2026-05-02", "2026-05-31", 5.0)
    rest = _days("2026-06-01", "2026-08-01", 10.0)
    before = _days("2026-04-01", "2026-05-01", 1000.0)                                  # outside it
    series = {"DEXDNUS": sorted(before + may + rest)}
    rate, days, _, how = currency.period_rate("DKK", "USD", "2026-08-01", 3, series)
    assert how == "ok" and days == len(may) + len(rest)
    assert rate == (Fraction(1, 5) * len(may) + Fraction(1, 10) * len(rest)) / (len(may) + len(rest))
    # June and July alone would pass the floor (45 days): the old window's rate, which left May out, is not this one
    assert len(rest) >= currency.FX_MIN_PER_MONTH * 3 and rate != Fraction(1, 10)


def test_a_year_ending_on_the_first_of_february_reads_twelve_months_to_that_day():
    assert currency.window("2026-02-01", 12) == ("2025-02-02", "2026-02-01")
    year = _days("2025-02-02", "2026-02-01", 6.4)
    rate, days, _, how = currency.period_rate("DKK", "USD", "2026-02-01", 12, {"DEXDNUS": year})
    assert (rate, days, how) == (Fraction(5, 32), len(year), "ok")
    assert currency.FX_MIN_PER_MONTH * 12 == 168 and len(year) >= 168
    # the same year with January 2025's days only (before its start) is no rate
    early = _days("2025-01-02", "2025-02-01", 6.4)
    assert currency.period_rate("DKK", "USD", "2026-02-01", 12, {"DEXDNUS": early})[1:] == (0, "DEXDNUS", "no_rate")


def test_too_few_days_is_no_rate_never_an_estimate():
    floor = currency.FX_MIN_PER_MONTH * 3
    assert floor == 42
    q1 = _days("2026-01-01", "2026-03-31", 6.4)
    short = {"DEXDNUS": q1[len(q1) - (floor - 1):]}
    assert currency.period_rate("DKK", "USD", "2026-03-31", 3, short) == (None, floor - 1, "DEXDNUS", "no_rate")
    enough = {"DEXDNUS": q1[len(q1) - floor:]}
    assert currency.period_rate("DKK", "USD", "2026-03-31", 3, enough)[1:] == (floor, "DEXDNUS", "ok")


@pytest.mark.parametrize("unit, money", [("USD millions", ("USD", 10 ** 6)), ("DKK millions", ("DKK", 10 ** 6)),
                                         ("EUR billions", ("EUR", 10 ** 9)), ("USD", ("USD", 1)),
                                         ("JPY thousands", ("JPY", 1000)), ("percent", None), ("millions", None),
                                         ("USD per share", None), ("usd millions", None), ("", None)])
def test_a_unit_of_money_is_its_currency_and_its_scale(unit, money):
    assert currency.money_unit(unit) == money


# ---- the comparison ---------------------------------------------------------------------------------------------

def test_a_share_with_a_rival_in_kroner(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    rows = _rows_of(_build(content))
    q1 = rows["Q1 FY2026"]
    # ours 200 + 100 = 300 USD m; theirs 640 + 640 = 1280 DKK m at 0.15625 = 200 USD m; 300 of 500 is 60%
    assert (q1.own_value, q1.own_unit, q1.peer_value, q1.peer_unit) == (300.0, "USD millions", 1280.0, "DKK millions")
    assert (q1.fx_series, q1.fx_rate, q1.peer_value_converted, q1.share, q1.status) == (
        "DEXDNUS", 0.15625, 200.0, 60.0, "ok")
    assert q1.fx_days == len(_days("2026-01-01", "2026-03-31", 0))
    # had the quote been read the wrong way (6.4 dollars a krone), the share would be 300 / 8492 = 3.5%
    assert (q1.own_lines, q1.own_label, q1.peer_lines, q1.peer_label) == (
        "brand_a+brand_b", "Brand A + Brand B", "rival_x+rival_y", "Rival X + Rival Y")
    assert q1.note == "RIVL REPORTS ADJUSTED SALES; OURS ARE AS REPORTED" and q1.kind == "share"
    assert (q1.peer_period_end, q1.peer_period, q1.position) == ("2026-03-31", "Q1 FY2026", 1)
    # 330 vs 1408 x 0.15625 = 220: 60% exactly, once rounded; 360 vs 1600 x 0.15625 = 250: 59.016393
    assert rows["Q2 FY2026"].share == 60.0 and rows["Q3 FY2026"].share == 59.016393


def test_a_share_with_a_rival_in_euros_reads_the_quote_the_other_way(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer("EURO")]), ACME_ROWS)
    _ledger(content, "EURO", _rival("EURO", "EUR millions"),
            [_row("Q1 FY2026", "rival_x", 100, "EUR millions"), _row("Q1 FY2026", "rival_y", 60, "EUR millions")])
    rates = {"DEXUSEU": _days("2026-01-01", "2026-03-31", 1.25)}      # 1.25 dollars for one euro
    q1 = _rows_of(_build(content, rates), "EURO")["Q1 FY2026"]
    # 160 EUR m is 200 USD m (not 128): 300 of 500
    assert (q1.fx_series, q1.fx_rate, q1.peer_value_converted, q1.share, q1.status) == (
        "DEXUSEU", 1.25, 200.0, 60.0, "ok")


def test_a_rival_in_another_scale_is_put_in_ours(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer("EURO")]), ACME_ROWS)
    _ledger(content, "EURO", _rival("EURO", "EUR billions"),
            [_row("Q1 FY2026", "rival_x", 0.1, "EUR billions"), _row("Q1 FY2026", "rival_y", 0.06, "EUR billions")])
    q1 = _rows_of(_build(content, {"DEXUSEU": _days("2026-01-01", "2026-03-31", 1.25)}), "EURO")["Q1 FY2026"]
    assert (q1.peer_value, q1.peer_value_converted, q1.share) == (0.16, 200.0, 60.0)


def test_one_currency_needs_no_rate(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(unit="USD millions"), [_row("Q1 FY2026", "rival_x", 150, "USD millions"),
                                                           _row("Q1 FY2026", "rival_y", 50, "USD millions")])
    q1 = _rows_of(_build(content, rates={}))["Q1 FY2026"]
    assert (q1.fx_series, q1.fx_rate, q1.fx_days, q1.peer_value_converted, q1.share, q1.status) == (
        None, None, 0, 200.0, 60.0, "ok")


def test_a_quarter_with_too_few_rates_has_no_share(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    q1 = _days("2026-01-01", "2026-03-31", 6.4)
    rates = {"DEXDNUS": q1[-41:] + _days("2026-04-01", "2026-12-31", 6.4)}          # 41 days of Q1, every day after
    rows = _rows_of(_build(content, rates))
    assert (rows["Q1 FY2026"].status, rows["Q1 FY2026"].share, rows["Q1 FY2026"].fx_rate,
            rows["Q1 FY2026"].fx_series, rows["Q1 FY2026"].fx_days) == ("no_rate", None, None, "DEXDNUS", 41)
    assert rows["Q1 FY2026"].peer_value_converted is None and rows["Q1 FY2026"].own_value == 300.0
    assert rows["Q2 FY2026"].status == "ok"
    assert {r.status for r in _rows_of(_build(content, {})).values() if r.period.endswith("FY2026")} == {"no_rate"}


def test_an_unknown_currency_is_no_conversion(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(unit="SEK millions"), [_row("Q1 FY2026", "rival_x", 1, "SEK millions"),
                                                           _row("Q1 FY2026", "rival_y", 1, "SEK millions")])
    q1 = _rows_of(_build(content))["Q1 FY2026"]
    assert (q1.status, q1.share, q1.fx_series, q1.peer_value) == ("unknown_currency", None, None, 2.0)
    _ledger(content, "RIVL", _rival(unit="units"), [_row("Q1 FY2026", "rival_x", 1, "units"),
                                                    _row("Q1 FY2026", "rival_y", 1, "units")])
    assert _rows_of(_build(content))["Q1 FY2026"].status == "unit_unknown"


def test_a_missing_line_is_no_sum_never_a_part(tmp_path: Path):
    content = tmp_path / "investing"
    rows = [r for r in ACME_ROWS if (r[2], r[1]) != ("brand_b", "Q2 FY2026")]
    _ledger(content, "ACME", _acme([_peer()]), rows)
    _ledger(content, "RIVL", _rival(), [r for r in RIVL_ROWS if (r[2], r[1]) != ("rival_y", "Q3 FY2026")])
    got = _rows_of(_build(content))
    assert (got["Q2 FY2026"].own_value, got["Q2 FY2026"].peer_value, got["Q2 FY2026"].share,
            got["Q2 FY2026"].status, got["Q2 FY2026"].own_growth_status) == (
        None, 1408.0, None, "part_missing", "no_value")
    assert (got["Q3 FY2026"].own_value, got["Q3 FY2026"].peer_value, got["Q3 FY2026"].status) == (
        360.0, None, "part_missing")
    assert got["Q1 FY2026"].status == "ok"


def test_growth_is_each_companys_own_and_needs_the_year_before(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer(kind="growth")]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    got = _rows_of(_build(content))
    q1 = got["Q1 FY2026"]
    # ours 300 on 150 a year earlier: 100%; RIVL has no year earlier on file
    assert (q1.growth_basis, q1.own_growth, q1.own_growth_status) == ("yoy", 100.0, "ok")
    assert (q1.peer_growth, q1.peer_growth_status, q1.status, q1.share, q1.fx_series) == (
        None, "no_prior_year", "no_prior_year", None, None)
    # a year earlier, ACME has a row and RIVL none: the row is there, with RIVL's side empty
    assert (got["Q1 FY2025"].own_value, got["Q1 FY2025"].peer_value, got["Q1 FY2025"].status) == (
        150.0, None, "part_missing")
    assert got["Q1 FY2025"].own_growth_status == "no_prior_year" and got["Q1 FY2025"].peer_growth_status == "no_value"
    # with RIVL's year earlier on file, both growths are worked in their own currency: 1280 on 1000 is 28%
    earlier = [_row(p, line, 500, "DKK millions") for p in ("Q1 FY2025", "Q2 FY2025", "Q3 FY2025")
               for line in ("rival_x", "rival_y")]
    _ledger(content, "RIVL", _rival(), earlier + RIVL_ROWS)
    q1 = _rows_of(_build(content, rates={}))["Q1 FY2026"]
    assert (q1.own_growth, q1.peer_growth, q1.status) == (100.0, 28.0, "ok")          # no rate needed for growth
    # a year-earlier sum missing one of its lines is no year earlier
    _ledger(content, "RIVL", _rival(), earlier[1:] + RIVL_ROWS)
    q1 = _rows_of(_build(content, rates={}))["Q1 FY2026"]
    assert (q1.peer_growth, q1.peer_growth_status, q1.status) == (None, "no_prior_year", "no_prior_year")


def test_a_margin_entry_reads_each_margin_and_its_change_in_points(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer(lines=("rival_margin",), compare=("margin_pct",), kind="margin")]),
            ACME_ROWS)
    _ledger(content, "RIVL", _rival(), [_row(p, "rival_margin", m, "percent", kind="metric")
                                        for p, m in (("Q1 FY2025", 70), ("Q1 FY2026", 71.5))])
    q1 = _rows_of(_build(content))["Q1 FY2026"]
    assert (q1.own_value, q1.peer_value, q1.growth_basis, q1.own_growth, q1.peer_growth, q1.share, q1.status) == (
        78.0, 71.5, "yoy_change", -2.0, 1.5, None, "ok")
    # two margins are not summed
    _ledger(content, "ACME", _acme([_peer(lines=("rival_margin",), compare=("margin_pct", "brand_a"),
                                          kind="margin")]), ACME_ROWS)
    assert {r.status for r in _build(content).comparisons} == {"unit_mismatch"}


def test_a_rival_on_another_calendar_pairs_by_the_day_its_period_ends(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    # RIVL's fiscal year ends in June: its Q3 FY2026 ends 2026-03-28, four days before ACME's Q1 FY2026
    _ledger(content, "RIVL", _rival(), [_row("Q3 FY2026", "rival_x", 640, "DKK millions", "2026-03-28"),
                                        _row("Q3 FY2026", "rival_y", 640, "DKK millions", "2026-03-28"),
                                        _row("Q4 FY2026", "rival_x", 1, "DKK millions", "2026-05-15"),
                                        _row("Q4 FY2026", "rival_y", 1, "DKK millions", "2026-05-15")])
    got = _build(content).comparisons
    q1 = next(r for r in got if r.period == "Q1 FY2026")
    assert (q1.peer_period_end, q1.peer_period, q1.share) == ("2026-03-28", "Q3 FY2026", 60.0)
    # a rival period nothing of ours ends near is its own row, with our side empty
    alone = next(r for r in got if r.period_end == "2026-05-15")
    assert (alone.period, alone.own_value, alone.peer_value, alone.status) == ("Q4 FY2026", None, 2.0, "part_missing")


# ---- which folders publish --------------------------------------------------------------------------------------

def test_a_rival_folder_publishes_only_while_a_list_names_it(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)                       # named; not past his call: a rival's figures
    _ledger(content, "OTHR", _rival("OTHR"), RIVL_ROWS)                  # a rival folder nobody names
    _ledger(content, "PAST", _rival("PAST"), RIVL_ROWS)                  # nobody names it, though past his call
    got = _build(content, past=("ACME", "PAST"))
    assert {f.symbol for f in got.figures} == {"ACME", "RIVL"}
    assert {m.symbol for m in got.metrics} == {"ACME", "RIVL"}
    assert {m.role for m in got.metrics if m.symbol == "RIVL"} == {"peer"}
    assert got.waiting == ["OTHR"] and got.problems == []
    # a list that drops the rival: its folder publishes nothing again
    _ledger(content, "ACME", _acme([]), ACME_ROWS)
    got = _build(content, past=("ACME", "PAST"))
    assert {f.symbol for f in got.figures} == {"ACME"} and got.comparisons == [] and got.waiting == ["OTHR", "RIVL"]


def test_a_rival_admitted_only_by_a_naming_list_publishes_its_figures_and_their_labels_alone(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    rival = _rival()
    rival["metrics"][0] |= {"why": "A RIVAL'S WHY", "ties": ["r1"]}
    rival |= {"watch": [{"falsifier": 1, "metric": "rival_x", "basis": "yoy", "comparison": "<", "threshold": 0,
                         "quarters": 1, "stated": "WORDS"}],
              "reason_watch": [{"reason": 1, "metric": "rival_x", "basis": "yoy", "comparison": ">=", "threshold": 0,
                                "quarters": 1, "his_bar": "WORDS"}],
              "peers": [_peer("OTHR", ("x",), ("rival_x",))], "outside": [{"id": "topic", "question": "Q"}]}
    outside = [[1, "topic", "Example Research", "2026-11-20", "A CLAIM", "", "", "https://example.com/a",
                "2026-12-12"]]
    _ledger(content, "RIVL", rival, RIVL_ROWS, outside)
    got = _build(content)                                                  # RIVL not past his call
    assert {f.symbol for f in got.figures} == {"ACME", "RIVL"}
    mine = [m for m in got.metrics if m.symbol == "RIVL"]
    assert [(m.metric, m.label, m.unit, m.why, m.ties) for m in mine] == [
        ("rival_x", "Rival X", "DKK millions", "", ""), ("rival_y", "Rival Y", "DKK millions", "", ""),
        ("rival_margin", "Rival gross margin", "percent", "", "")]
    for kind in (got.watch, got.reasons, got.points, got.peers, got.topics, got.outside, got.comparisons):
        assert all(r.symbol != "RIVL" for r in kind)
    assert got.problems == []                                              # its plan is not read, so not said
    # past his call it is his own research's list: all of it publishes
    got = _build(content, past=("ACME", "RIVL"))
    assert [m.why for m in got.metrics if m.symbol == "RIVL"][0] == "A RIVAL'S WHY"
    assert {r.symbol for r in got.watch} == {"RIVL"} and {r.symbol for r in got.outside} == {"RIVL"}
    assert {r.symbol for r in got.topics} == {"RIVL"} and {r.symbol for r in got.peers} == {"ACME", "RIVL"}


def test_only_an_active_tracked_list_names_a_rival(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()], status="archived"), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    got = _build(content)
    assert {f.symbol for f in got.figures} == {"ACME"} and got.comparisons == []
    assert [p.peer for p in got.peers] == ["RIVL"]                      # the plan as written still publishes
    # nor does a list his call has not reached: nothing of it is read
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    got = _build(content, past=())
    assert got.figures == [] and got.comparisons == [] and got.waiting == ["ACME", "RIVL"]


def test_a_named_name_with_a_tracked_list_before_his_call_stays_shut(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer(), _peer("GONE")]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(role="tracked"), RIVL_ROWS)
    got = _build(content)
    assert {f.symbol for f in got.figures} == {"ACME"}
    assert {r.status for r in got.comparisons} == {"no_rival"}
    assert {r.peer_value for r in got.comparisons} == {None} and {r.own_value for r in got.comparisons} != {None}
    (problem,) = got.problems
    assert problem == ("ACME", "metrics.json: peers[0]: RIVL's list is not a rival's (role peer), and its name is "
                               "not past his call; metrics.json: peers[1]: GONE has no folder under tracking")
    # past his call, a tracked list is read as the rival (one he holds or enrolled): no second folder
    got = _build(content, past=("ACME", "RIVL"))
    assert {r.status for r in got.comparisons if r.peer == "RIVL" and r.period.endswith("FY2026")} == {"ok"}


def test_a_line_the_rival_does_not_have_is_said(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer(lines=("rival_x", "rival_z"))]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    got = _build(content)
    assert {r.status for r in got.comparisons} == {"line_unknown"} and {r.share for r in got.comparisons} == {None}
    assert got.problems == [("ACME", "metrics.json: peers[0].lines: rival_z is not a metric of RIVL's list")]


# ---- the plan and the outside reports ---------------------------------------------------------------------------

def test_a_rival_line_that_is_guidance_is_said_not_left_silent(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer(lines=("rival_x", "rival_guide"))]), ACME_ROWS)
    rival = _rival()
    rival["metrics"].append(_m("rival_guide", "Rival guidance", "DKK millions", "guidance"))
    _ledger(content, "RIVL", rival, RIVL_ROWS)
    got = _build(content)
    assert {r.status for r in got.comparisons} == {"part_missing"}
    assert got.problems == [("ACME", "metrics.json: peers[0].lines: rival_guide is guidance in RIVL's list, a range "
                                     "given, never compared")]


def test_a_margin_entry_on_a_measure_not_in_percent_is_said_and_kept(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer(lines=("rival_x",), compare=("brand_a",), kind="margin")]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    got = _build(content)
    assert [p.kind for p in got.peers] == ["margin"]                       # kept: investing allows it
    assert got.problems == [("ACME", "metrics.json: peers[0].compare: brand_a is not a percent measure, and a margin "
                                     "entry compares percentages; metrics.json: peers[0].lines: rival_x is not a "
                                     "percent measure, and a margin entry compares percentages")]
    # in percent on both sides: nothing to say
    _ledger(content, "ACME", _acme([_peer(lines=("rival_margin",), compare=("margin_pct",), kind="margin")]),
            ACME_ROWS)
    assert _build(content).problems == []


def test_a_rival_reporting_by_half_against_our_quarters_is_a_span_mismatch(tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    halves = [_row("H1 FY2026", each, 1300, "DKK millions", "2026-06-30") for each in ("rival_x", "rival_y")]
    _ledger(content, "RIVL", _rival(), halves)
    got = _build(content)
    assert [(r.period, r.peer_period, r.status) for r in got.comparisons] == \
        [(period, None, "span_mismatch") for period in ENDS]
    assert got.problems == [("ACME", "metrics.json: peers[0]: RIVL's lines come by half, ours by quarter: no period "
                                     "is compared")]


def test_the_plan_publishes_as_written(tmp_path: Path):
    content = tmp_path / "investing"
    topics = [{"id": "class_share", "question": "US prescription share of the drug class"},
              {"id": "pricing", "question": "Government pricing of the class"}]
    _ledger(content, "ACME", _acme([_peer()], topics), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    got = _build(content)
    acme = [m for m in got.metrics if m.symbol == "ACME"]
    assert [(m.position, m.metric, m.why, m.ties, m.retired) for m in acme] == [
        (1, "brand_a", "Half the franchise: reason 3.", "r3,f1", False), (2, "brand_b", "The other half.", "", False),
        (3, "margin_pct", "", "", False), (4, "guide", "", "", False)]
    (peer,) = got.peers
    assert dataclasses.astuple(peer) == ("ACME", 1, "RIVL", "share", "brand_a+brand_b", "Brand A + Brand B",
                                         "rival_x+rival_y", "RIVL REPORTS ADJUSTED SALES; OURS ARE AS REPORTED", True,
                                         "active")
    assert [(t.position, t.topic, t.question) for t in got.topics] == [
        (1, "class_share", "US prescription share of the drug class"),
        (2, "pricing", "Government pricing of the class")]


def test_a_plan_entry_that_breaks_a_rule_is_said_and_the_ledger_still_publishes(tmp_path: Path):
    content = tmp_path / "investing"
    peers = [_peer(kind="market_share"), _peer(compare=("guide",)), "RIVL", _peer(ticker="ACME"), _peer()]
    doc = _acme(peers, [{"id": "Bad Id", "question": "?"}])
    doc["metrics"][0]["why"] = 7
    _ledger(content, "ACME", doc, ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    got = _build(content)
    assert len([f for f in got.figures if f.symbol == "ACME"]) == len(ACME_ROWS)
    assert [p.position for p in got.peers] == [5] and {r.position for r in got.comparisons} == {5}
    (problem,) = got.problems
    assert problem[0] == "ACME" and problem[1].startswith(
        "metrics.json: metrics[0].why must be text; metrics.json: peers[0].kind must be share, growth, margin; "
        "metrics.json: peers[1].compare must name lines or metrics of this list (no guidance); "
        "metrics.json: peers[2] must be an object; metrics.json: peers[3].ticker is the company's own; and 1 more")
    # the reader of the figures still reads it as before
    ledger, problems = F.read_ledger(content / "tracking" / "ACME", "ACME")
    assert problems == [] and len(ledger.plan_faults) == 6


def test_outside_reports_publish_as_written(tmp_path: Path):
    content = tmp_path / "investing"
    rows = [[1, "class_share", "Example Research", "2026-11-20", "ACME holds about a third of the class", "33",
             "percent", "https://example.com/a", "2026-12-12"],
            [2, "class_share", "Other Outlet", "2025-10-01", "An old report", "", "", "https://example.com/b",
             "2026-12-12"],                                                      # older than 400 days: not shown
            [3, "pricing", "Third Outlet", "2026-12-01", "Prices may fall", "", "", "not an address", "2026-12-12"],
            [4, "pricing", "Fourth Outlet", "2026-12-02", "Prices may rise", "-12", "percent",
             "https://example.com/d", "2026-12-12"]]
    rows += [[n, "class_share", "Many", f"2026-12-0{n - 4}", f"Report {n}", "", "", f"https://example.com/{n}",
              "2026-12-12"] for n in (5, 6, 7)]
    _ledger(content, "ACME", _acme(), ACME_ROWS, rows)
    got = _build(content)
    assert [(r.row_id, r.topic, r.value, r.unit, r.shown) for r in got.outside] == [
        (1, "class_share", 33.0, "percent", False), (2, "class_share", None, "", False),
        (4, "pricing", -12.0, "percent", True), (5, "class_share", None, "", True),
        (6, "class_share", None, "", True), (7, "class_share", None, "", True)]
    first = got.outside[0]
    assert (first.outlet, first.published, first.claim, first.address, first.opened) == (
        "Example Research", "2026-11-20", "ACME holds about a third of the class", "https://example.com/a",
        "2026-12-12")
    assert got.problems == [("ACME", "outside.csv line 4: address must be an http(s) address")]
    _ledger(content, "ACME", None, None, "topic,claim\nx,y\n")
    assert _build(content).problems == [("ACME", "outside.csv line 1: the header must name the nine columns")]


# ---- the run: one transaction, the views --------------------------------------------------------------------------

BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")


def _cfg(tmp_path: Path, content: Path, called: tuple[str, ...] = ("ACME",)) -> C.Config:
    C.init_project(tmp_path)
    (content / "journal").mkdir(parents=True, exist_ok=True)
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": "2026-01-05", "ticker": t, "call": "add", "band": "usual", "reason": "MY OWN WORDS", "moat": 2,
         "predictability": 3, "seen_summary": False}) + "\n" for t in called), encoding="utf-8")
    cfg = C.load_config(tmp_path)
    return dataclasses.replace(cfg, investing_dir=content, allocation=dataclasses.replace(
        cfg.allocation, accounts={"brokerage": BROKERAGE.label}, targets=tmp_path / "sizing-targets.json"))


NOW = datetime(2026, 12, 13, 15, 0, tzinfo=timezone.utc)


def _view(store: Store, view: str) -> list[dict]:
    return [dict(r) for r in store.query(f"SELECT * FROM {view}")]


def test_the_run_publishes_the_views_from_the_stored_rates(store: Store, tmp_path: Path):
    from financial_data_collector.models import MacroObservation
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()], [{"id": "class_share", "question": "THE QUESTION"}]), ACME_ROWS,
            [[1, "class_share", "Example Research", "2026-11-20", "A CLAIM", "33", "percent",
              "https://example.com/a", "2026-12-12"]])
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    store.write_macro([MacroObservation("DEXDNUS", d, v) for d, v in DKK["DEXDNUS"]], "2026-12-13T00:00:00Z")
    rep = F.run(store, _cfg(tmp_path, content), now=NOW)
    assert (rep.rows, rep.problems, rep.waiting, rep.comparisons) == (len(ACME_ROWS) + len(RIVL_ROWS), 0, 0, 6)
    got = {r["period"]: r for r in _view(store, "peer_comparison")}
    assert list(_view(store, "peer_comparison")[0]) == [
        "symbol", "peer", "position", "kind", "period_end", "period", "peer_period_end", "peer_period", "own_lines",
        "own_label", "own_value", "own_unit", "peer_lines", "peer_label", "peer_value", "peer_unit", "fx_series",
        "fx_rate", "fx_days", "peer_value_converted", "share", "growth_basis", "own_growth", "own_growth_status",
        "peer_growth", "peer_growth_status", "note", "status", "confirmed", "list_status"]
    assert (got["Q1 FY2026"]["share"], got["Q1 FY2026"]["fx_rate"], got["Q1 FY2026"]["status"]) == (60.0, 0.15625, "ok")
    assert {r["symbol"] for r in _view(store, "company_figures")} == {"ACME", "RIVL"}
    assert [r["why"] for r in _view(store, "ledger_metrics") if r["symbol"] == "ACME"][0] == \
        "Half the franchise: reason 3."
    assert [r["note"] for r in _view(store, "ledger_peers")] == ["RIVL REPORTS ADJUSTED SALES; OURS ARE AS REPORTED"]
    assert [r["question"] for r in _view(store, "ledger_outside_topics")] == ["THE QUESTION"]
    assert [(r["claim"], r["value"], r["shown"]) for r in _view(store, "outside_reports")] == [("A CLAIM", 33.0, 1)]
    # with no tracking folder the five are empty, with the rest
    rep = F.run(store, dataclasses.replace(_cfg(tmp_path, content), investing_dir=tmp_path / "nowhere"), now=NOW)
    assert rep.skipped == "no tracking folder"
    assert all(_view(store, v) == [] for v in ("peer_comparison", "ledger_metrics", "ledger_peers",
                                               "ledger_outside_topics", "outside_reports", "company_figures"))


def test_a_list_that_reads_with_only_plan_problems_never_holds_its_checkpoints(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    # no figures and no watch: only a rival that is missing and a plan fault, both problems of a list that was read
    doc = _acme([_peer("GONE"), {"ticker": "x"}])
    _ledger(content, "ACME", doc, [])
    rep = F.run(store, _cfg(tmp_path, content), now=NOW)
    assert rep.problems == 1 and store.query("SELECT COUNT(*) FROM company_figures")[0][0] == 0
    assert store.checkpoint_ledgers_unread() == set()
    # a list that cannot be read is still one
    (content / "tracking" / "ACME" / "metrics.json").write_text("{not json", encoding="utf-8")
    F.run(store, _cfg(tmp_path, content), now=NOW)
    assert store.checkpoint_ledgers_unread() == {"ACME"}


def test_every_table_is_written_in_one_transaction(store: Store, tmp_path: Path, monkeypatch):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _acme([_peer()]), ACME_ROWS)
    _ledger(content, "RIVL", _rival(), RIVL_ROWS)
    cfg = _cfg(tmp_path, content)
    F.run(store, cfg, now=NOW)
    before = {v: _view(store, v) for v in ("company_figures", "ledger_metrics", "peer_comparison")}
    _ledger(content, "ACME", _acme([]), ACME_ROWS[:3])                  # the next run would change all three
    real = Store._replace_exact_within

    def failing(self, table, cols, n_key, want):
        if table == "outside_reports_raw":                                # the last table written
            raise sqlite3.OperationalError("disk I/O error")
        return real(self, table, cols, n_key, want)

    monkeypatch.setattr(Store, "_replace_exact_within", failing)
    with pytest.raises(sqlite3.OperationalError):
        F.run(store, cfg, now=NOW)
    assert {v: _view(store, v) for v in before} == before               # nothing of the failed run is seen
    monkeypatch.setattr(Store, "_replace_exact_within", real)
    F.run(store, cfg, now=NOW)
    assert _view(store, "peer_comparison") == [] and len(_view(store, "company_figures")) == 3

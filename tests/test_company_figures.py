"""The company figures ledger (stock lifecycle plan 2, task 3): the investing folder's `tracking/<T>/figures.csv` and
`metrics.json`, published as the read-only views `company_figures` and `falsifier_watch`. Every value here is
invented; the symbols are widely held ones."""
import csv
import dataclasses
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.derive import figures as F
from financial_data_collector.models import AccountRef, PositionRow, Snapshot
from financial_data_collector.store import Store

HEADER = ["id", "period_end", "period", "metric", "kind", "value", "low", "high", "unit", "source", "checked",
          "supersedes"]
SRC = "0000000000-26-000001 EX-99.1"


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _metrics(ticker: str, metrics: list[tuple], watch: list[dict] = (), *, confirmed: bool = False,
             status: str = "active") -> dict:
    return {"version": 1, "ticker": ticker, "status": status, "confirmed": confirmed,
            "metrics": [{"id": i, "label": label, "kind": kind, "unit": unit, "definition": "THE COMPANY'S WORDS"}
                        for i, label, kind, unit in metrics],
            "watch": list(watch)}


def _watch(falsifier: int, metric: str, basis: str, comparison: str, threshold: float, quarters: int,
           stated: str | None = None) -> dict:
    """A watch entry. A yoy threshold is in percent (25 means 25%); `stated` is the falsifier's own words for it."""
    entry = {"falsifier": falsifier, "metric": metric, "basis": basis, "comparison": comparison,
             "threshold": threshold, "quarters": quarters}
    return entry if stated is None else dict(entry, stated=stated)


def _row(period_end: str, period: str, metric: str, value, *, kind: str = "metric", low="", high="",
         unit: str = "millions", supersedes="") -> list:
    """A figures.csv row without its id. The default unit is the one UNITS gives its metric."""
    return [period_end, period, metric, kind, value, low, high, unit, SRC, "2026-11-01", supersedes]


def _ledger(content: Path, symbol: str, metrics: dict | str | None, rows: list[list] | str | None) -> Path:
    """`<content>/tracking/<symbol>/` holding metrics.json and figures.csv (ids 1, 2, 3 ... in order); a string is
    written as it is, None writes no file."""
    folder = content / "tracking" / symbol
    folder.mkdir(parents=True, exist_ok=True)
    if metrics is not None:
        (folder / "metrics.json").write_text(metrics if isinstance(metrics, str) else json.dumps(metrics),
                                             encoding="utf-8")
    if isinstance(rows, str):
        (folder / "figures.csv").write_text(rows, encoding="utf-8")
    elif rows is not None:
        with (folder / "figures.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows([n, *r] for n, r in enumerate(rows, start=1))
    return folder


CALLED = ("AAPL", "KO", "MSFT")       # the names every test below takes as past his call, unless it says otherwise
BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")


def _journal(content: Path, *calls: tuple[str, str]) -> None:
    """The picks journal with one line per (date, ticker): his own call on a name."""
    (content / "journal").mkdir(parents=True, exist_ok=True)
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": day, "ticker": ticker, "call": "add", "band": "usual", "reason": "MY OWN WORDS", "moat": 2,
         "predictability": 3, "seen_summary": False}) + "\n" for day, ticker in calls), encoding="utf-8")


def _cfg(tmp_path: Path, content: Path | None, called: tuple[str, ...] = CALLED) -> C.Config:
    """The config over an invented investing folder whose journal has an old call on each of `called`: a ledger is
    published only for a name past his call (decision D8)."""
    C.init_project(tmp_path)
    if content is not None and content.is_dir():
        _journal(content, *[("2026-01-05", symbol) for symbol in called])
    cfg = C.load_config(tmp_path)
    return dataclasses.replace(cfg, investing_dir=content, allocation=dataclasses.replace(
        cfg.allocation, accounts={"brokerage": BROKERAGE.label}, targets=tmp_path / "sizing-targets.json"))


UNITS = [("units", "Units sold", "metric", "millions")]
# Units sold by quarter: a year earlier 100, 110, 120; this year 104 (+4%), 121 (+10%), 114 (-5%).
QUARTERS = [_row("2025-03-31", "Q1 FY2025", "units", 100), _row("2025-06-30", "Q2 FY2025", "units", 110),
            _row("2025-09-30", "Q3 FY2025", "units", 120), _row("2026-03-31", "Q1 FY2026", "units", 104),
            _row("2026-06-30", "Q2 FY2026", "units", 121), _row("2026-09-30", "Q3 FY2026", "units", 114)]


def _watch_rows(store: Store, symbol: str) -> list[dict]:
    return [dict(r) for r in store.query("SELECT * FROM falsifier_watch WHERE symbol = ? ORDER BY position",
                                         (symbol,))]


# ---- the figures ----------------------------------------------------------------------------------------------

def test_current_rows_publish_and_superseded_rows_do_not(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    rows = [_row("2026-06-30", "Q2 FY2026", "units", 120),
            _row("2026-09-30", "Q3 FY2026", "units", 111),
            _row("2026-09-30", "Q3 FY2026", "units", 114, supersedes=2),             # corrects row 2
            _row("2026-12-31", "Q4 FY2026", "units", "", kind="guidance", low=115, high=125),
            _row("2026-09-30", "Q3 FY2026", "units", 114.5, supersedes=3)]           # corrects the correction
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, confirmed=True), rows)
    rep = F.run(store, _cfg(tmp_path, content))
    assert rep == F.FiguresReport(rows=3, watch=0, problems=0, skipped=None)
    got = [tuple(r) for r in store.query(
        "SELECT symbol, metric, label, kind, unit, period_end, period, value, low, high, source, checked, confirmed, "
        "status FROM company_figures ORDER BY period_end")]
    assert got == [
        ("AAPL", "units", "Units sold", "metric", "millions", "2026-06-30", "Q2 FY2026", 120.0, None, None, SRC,
         "2026-11-01", 1, "active"),
        ("AAPL", "units", "Units sold", "metric", "millions", "2026-09-30", "Q3 FY2026", 114.5, None, None, SRC,
         "2026-11-01", 1, "active"),
        ("AAPL", "units", "Units sold", "guidance", "millions", "2026-12-31", "Q4 FY2026", None, 115.0, 125.0, SRC,
         "2026-11-01", 1, "active")]
    assert "THE COMPANY'S WORDS" not in json.dumps([tuple(r) for r in store.query("SELECT * FROM company_figures_raw")])


def test_a_row_without_its_own_unit_takes_the_metrics_and_an_archived_list_says_so(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "KO", _metrics("KO", [("cases", "Unit cases", "line", "billions")], status="archived"),
            [_row("2026-09-30", "Q3 FY2026", "cases", 8.5, kind="line", unit="")])
    F.run(store, _cfg(tmp_path, content))
    assert [tuple(r) for r in store.query("SELECT kind, unit, confirmed, status FROM company_figures")] == \
           [("line", "billions", 0, "archived")]
    assert store.query("SELECT COUNT(*) FROM ledger_problems")[0][0] == 0       # no unit of its own is not another unit


# ---- the falsifier watch --------------------------------------------------------------------------------------

def test_yoy_watch_computes_growth_distance_and_beyond(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "units", "yoy", "<", 0, 2),
                                                      _watch(2, "units", "yoy", "<=", -10, 1, stated="10%"),
                                                      _watch(3, "units", "yoy", ">", 0, 2),
                                                      _watch(4, "units", "yoy", ">=", 5, 2, stated="5%")]), QUARTERS)
    rep = F.run(store, _cfg(tmp_path, content))
    assert (rep.rows, rep.watch, rep.problems) == (6, 4, 0)
    one, two, three, four = _watch_rows(store, "AAPL")
    # Q3 FY2026: 114 / 120 - 1 = -5%; the quarter before: 121 / 110 - 1 = +10%. One of the newest two is below 0.
    assert (one["falsifier"], one["metric"], one["basis"], one["comparison"], one["threshold"], one["quarters"]) == \
           (1, "units", "yoy", "<", 0.0, 2)
    assert (one["latest_period"], one["status"], one["beyond"], one["counted"]) == ("Q3 FY2026", "ok", 1, 2)
    # growth is in PERCENT, the unit a yoy threshold is written in: -5.0, never -0.05
    assert one["latest_value"] == -5.0 and one["distance"] == -5.0
    # -5% against a threshold of -10 (percent): 5 points above it, and the newest quarter alone does not meet "<=".
    assert two["distance"] == 5.0 and (two["beyond"], two["quarters"]) == (0, 1)
    assert (three["beyond"], three["distance"]) == (1, -5.0)           # +10% is above 0, -5% is not
    # a threshold of 5 means 5%: the quarter that grew 10% meets ">= 5" (as a fraction, 0.10 would not), -5% does not
    assert (four["latest_value"], four["distance"], four["beyond"]) == (-5.0, -10.0, 1)
    assert (one["stated"], two["stated"], four["stated"]) == ("", "10%", "5%")        # the falsifier's words, carried
    assert (one["position"], one["label"], one["unit"], one["confirmed"]) == (1, "Units sold", "millions", 0)


def test_a_value_exactly_at_its_bar_is_past_only_a_bar_that_includes_it(tmp_path: Path):
    """Growth is worked once, as (value - base) x 100 / base, and rounded to six places; that one number is the value
    published, the number compared and the number the distance is taken from. No float noise decides a bar."""
    metrics = [("up", "Up", "metric", "millions"), ("down", "Down", "metric", "millions"),
               ("third", "Third", "metric", "millions"), ("margin", "Margin", "metric", "percent")]
    rows = [_row("2025-09-30", "Q3 FY2025", "up", 100), _row("2026-09-30", "Q3 FY2026", "up", 115),        # +15%
            _row("2025-09-30", "Q3 FY2025", "down", 100), _row("2026-09-30", "Q3 FY2026", "down", 90),     # -10%
            _row("2025-09-30", "Q3 FY2025", "third", 3), _row("2026-09-30", "Q3 FY2026", "third", 4),      # +33.33..%
            _row("2026-09-30", "Q3 FY2026", "margin", 41.3, unit="percent")]
    watch = [_watch(1, "up", "yoy", "<", 15, 1), _watch(2, "up", "yoy", "<=", 15, 1),
             _watch(3, "up", "yoy", ">", 15, 1), _watch(4, "up", "yoy", ">=", 15, 1),
             _watch(5, "down", "yoy", "<", -10, 1), _watch(6, "down", "yoy", "<=", -10, 1),
             _watch(7, "third", "yoy", ">", 33.333333, 1), _watch(8, "margin", "level", ">", 40, 1)]
    ledger, problems = F.read_ledger(_ledger(tmp_path, "AAPL", _metrics("AAPL", metrics, watch), rows), "AAPL")
    assert problems == []
    w = {r.falsifier: r for r in F.watch_rows(ledger)}
    assert [(w[n].latest_value, w[n].distance) for n in (1, 2, 3, 4)] == [(15.0, 0.0)] * 4
    assert [w[n].beyond for n in (1, 2, 3, 4)] == [0, 1, 0, 1]                  # < no, <= yes, > no, >= yes
    assert [(w[n].latest_value, w[n].distance, w[n].beyond) for n in (5, 6)] == [(-10.0, 0.0, 0), (-10.0, 0.0, 1)]
    assert (w[7].latest_value, w[7].distance, w[7].beyond) == (33.333333, 0.0, 0)
    assert (w[8].latest_value, w[8].distance, w[8].beyond) == (41.3, 1.3, 1)    # not 1.2999999999999972


def test_beyond_counts_only_the_unbroken_run_of_the_newest_periods(tmp_path: Path):
    watch = [_watch(1, "units", "level", "<", 100, 2), _watch(2, "units", "yoy", "<", 0, 2)]
    # Q1 and Q3 with no Q2 between them: the run of newest periods is Q3 alone
    gap = [_row("2025-03-31", "Q1 FY2025", "units", 99), _row("2025-09-30", "Q3 FY2025", "units", 99),
           _row("2026-03-31", "Q1 FY2026", "units", 90), _row("2026-09-30", "Q3 FY2026", "units", 95)]
    ledger, _ = F.read_ledger(_ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS, watch), gap), "AAPL")
    level, yoy = F.watch_rows(ledger)
    assert (level.latest_period, level.beyond, level.counted, level.quarters) == ("Q3 FY2026", 1, 1, 2)
    assert (yoy.latest_value, yoy.beyond, yoy.counted) == (-4.040404, 1, 1)
    # with Q2 there, both are measured on the level; on growth Q2 has no year-earlier quarter, so one is
    whole = gap + [_row("2026-06-30", "Q2 FY2026", "units", 101)]
    ledger, _ = F.read_ledger(_ledger(tmp_path, "KO", _metrics("KO", UNITS, watch), whole), "KO")
    level, yoy = F.watch_rows(ledger)
    assert (level.beyond, level.counted) == (1, 2)                              # 95 is below 100, 101 is not
    assert (yoy.beyond, yoy.counted) == (1, 1)
    # months: October after August is a break too
    months = [_row("2026-08-31", "2026-08", "units", 90), _row("2026-10-31", "2026-10", "units", 95)]
    ledger, _ = F.read_ledger(_ledger(tmp_path, "MSFT", _metrics("MSFT", UNITS, watch[:1]), months), "MSFT")
    (level,) = F.watch_rows(ledger)
    assert (level.latest_period, level.beyond, level.counted) == ("2026-10", 1, 1)


def test_a_row_in_another_unit_is_left_out_of_the_watch_and_named(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    rows = [_row("2026-06-30", "Q2 FY2026", "units", 120), _row("2026-09-30", "Q3 FY2026", "units", 95000,
                                                                unit="thousands")]
    watch = [_watch(1, "units", "level", "<", 100, 2)]
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, watch), rows)
    cfg = _cfg(tmp_path, content)
    assert F.run(store, cfg) == F.FiguresReport(rows=2, watch=1, problems=1, skipped=None)
    # the row is still a figure of the ledger, in its own unit; the watch does not read 95000 as millions
    assert [tuple(r) for r in store.query("SELECT period, value, unit FROM company_figures ORDER BY period_end")] == \
           [("Q2 FY2026", 120.0, "millions"), ("Q3 FY2026", 95000.0, "thousands")]
    (w,) = _watch_rows(store, "AAPL")
    assert (w["latest_period"], w["latest_value"], w["distance"], w["beyond"], w["counted"], w["unit"]) == \
           ("Q2 FY2026", 120.0, 20.0, 0, 1, "millions")
    assert [tuple(r) for r in store.query("SELECT symbol, problem FROM ledger_problems")] == \
           [("AAPL", "figures.csv line 3: unit is not its metric's unit (the row is left out of the watch)")]
    # a correction in the metric's unit takes the row's place, and the problem goes
    with (content / "tracking" / "AAPL" / "figures.csv").open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([3, *_row("2026-09-30", "Q3 FY2026", "units", 95, supersedes=2)])
    assert F.run(store, cfg) == F.FiguresReport(rows=2, watch=1, problems=0, skipped=None)
    (w,) = _watch_rows(store, "AAPL")
    assert (w["latest_period"], w["latest_value"], w["distance"], w["beyond"], w["counted"]) == \
           ("Q3 FY2026", 95.0, -5.0, 1, 2)


def test_level_watch_and_no_prior_year(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    metrics = [("margin", "Gross margin", "metric", "percent"), ("stores", "Stores", "metric", "count")]
    rows = [_row("2026-03-31", "Q1 FY2026", "margin", 42, unit="percent"),
            _row("2026-06-30", "Q2 FY2026", "margin", 41, unit="percent"),
            _row("2026-09-30", "Q3 FY2026", "margin", 39, unit="percent"),
            _row("2026-12-31", "Q4 FY2026", "margin", "", kind="guidance", low=30, high=32, unit="percent")]
    _ledger(content, "KO", _metrics("KO", metrics, [_watch(1, "margin", "level", "<", 40, 2),
                                                    _watch(2, "margin", "yoy", "<", 0, 2),
                                                    _watch(3, "stores", "level", ">=", 500, 1)]), rows)
    F.run(store, _cfg(tmp_path, content))
    level, yoy, empty = _watch_rows(store, "KO")
    # the level is the newest reported value (guidance is no value): 39 against 40, one of the newest two below it
    assert (level["latest_period"], level["latest_value"], level["distance"], level["beyond"], level["status"]) == \
           ("Q3 FY2026", 39.0, -1.0, 1, "ok")
    # three quarters of one year: nothing a year earlier to grow from
    assert (yoy["latest_period"], yoy["latest_value"], yoy["distance"], yoy["beyond"], yoy["status"]) == \
           ("Q3 FY2026", None, None, None, "no_prior_year")
    assert (level["counted"], yoy["counted"], empty["counted"]) == (2, 0, 0)
    assert {w["list_status"] for w in (level, yoy, empty)} == {"active"}
    assert (empty["latest_period"], empty["latest_value"], empty["distance"], empty["beyond"], empty["status"]) == \
           (None, None, None, None, "no_data")


def test_the_year_earlier_period_may_end_up_to_ten_days_off(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    rows = [_row("2025-09-27", "Q4 FY2025", "units", 200), _row("2026-09-26", "Q4 FY2026", "units", 210),   # 52 weeks
            _row("2025-06-10", "Q3 FY2025", "units", 50), _row("2026-06-27", "Q3 FY2026", "units", 40)]    # 17 days off
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "units", "yoy", "<", 0, 2)]), rows)
    F.run(store, _cfg(tmp_path, content))
    (w,) = _watch_rows(store, "AAPL")
    assert (w["latest_period"], w["latest_value"], w["status"]) == ("Q4 FY2026", 5.0, "ok")
    # Q3 has no quarter a year earlier (40 on 50 would be below 0): it is in the run, and it is not measured
    assert (w["beyond"], w["counted"]) == (0, 1)


def test_growth_is_only_taken_on_the_same_period_label_a_year_earlier(tmp_path: Path):
    # Q3 FY2026 ends a year to the day after a row labelled Q4 FY2025 (the fiscal calendar moved): not the same period.
    rows = [_row("2025-09-30", "Q4 FY2025", "units", 100), _row("2026-06-30", "Q2 FY2026", "units", 50),
            _row("2025-06-30", "Q2 FY2025", "units", 40), _row("2026-09-30", "Q3 FY2026", "units", 90)]
    watch = [_watch(1, "units", "yoy", "<", 0, 2)]
    ledger, _ = F.read_ledger(_ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS, watch), rows), "AAPL")
    (w,) = F.watch_rows(ledger)
    assert (w.latest_period, w.latest_value, w.beyond, w.status) == ("Q3 FY2026", None, None, "no_prior_year")
    # with its own label a year earlier there, it is: 90 on 120 is -25%; Q2 grew 25% (50 on 40)
    rows.append(_row("2025-09-30", "Q3 FY2025", "units", 120))
    ledger, _ = F.read_ledger(_ledger(tmp_path, "KO", _metrics("KO", UNITS, watch), rows), "KO")
    (w,) = F.watch_rows(ledger)
    assert (w.latest_period, w.latest_value, w.beyond, w.status) == ("Q3 FY2026", -25.0, 1, "ok")
    # two rows that end on one day under two labels are two figures: both are current, both are published
    assert {(f.period_end, f.period) for f in F.figure_rows(ledger)} >= {("2025-09-30", "Q4 FY2025"),
                                                                         ("2025-09-30", "Q3 FY2025")}


def test_a_metric_with_months_and_no_quarters_is_watched_on_its_months(tmp_path: Path):
    # the year's total is the newest row, and it is not what is watched: the months are
    rows = [_row("2025-11-30", "2025-11", "units", 10), _row("2025-12-31", "2025-12", "units", 10),
            _row("2026-11-30", "2026-11", "units", 12), _row("2026-12-31", "2026-12", "units", 9),
            _row("2025-12-31", "FY2025", "units", 100), _row("2026-12-31", "FY2026", "units", 130)]
    ledger, _ = F.read_ledger(_ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "units", "yoy", "<", 0, 2)]),
                                      rows), "AAPL")
    assert [r["period"] for r in F.watch_series(ledger, "units")] == ["2025-11", "2025-12", "2026-11", "2026-12"]
    (w,) = F.watch_rows(ledger)
    assert (w.latest_period, w.latest_value, w.beyond) == ("2026-12", -10.0, 1)     # not FY's +30%


def test_growth_pairs_like_periods_and_needs_a_positive_base(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    metrics = [("units", "Units sold", "metric", "millions"), ("net", "Net adds", "metric", "millions"),
               ("flow", "Net flow", "metric", "millions")]
    rows = [_row("2025-09-30", "FY2025", "units", 400), _row("2025-09-30", "Q4 FY2025", "units", 100),
            _row("2026-09-30", "Q4 FY2026", "units", 90), _row("2026-09-30", "FY2026", "units", 500),
            _row("2025-09-30", "Q4 FY2025", "net", 0), _row("2026-09-30", "Q4 FY2026", "net", 5),
            _row("2025-09-30", "Q4 FY2025", "flow", -4), _row("2026-09-30", "Q4 FY2026", "flow", 2)]
    _ledger(content, "MSFT", _metrics("MSFT", metrics, [_watch(1, "units", "yoy", "<", 0, 1),
                                                        _watch(2, "net", "yoy", "<", 0, 1),
                                                        _watch(3, "flow", "yoy", "<", 0, 1)]), rows)
    F.run(store, _cfg(tmp_path, content))
    units, net, flow = _watch_rows(store, "MSFT")
    # the quarter against the quarter a year earlier (90 / 100), never against the year's total at the same date
    assert (units["latest_period"], units["latest_value"], units["beyond"]) == ("Q4 FY2026", -10.0, 1)
    # growth from zero is not a number, nor from below it: the year-earlier row is there, and says so
    assert (net["latest_period"], net["latest_value"], net["status"]) == ("Q4 FY2026", None, "prior_not_positive")
    assert (flow["latest_value"], flow["beyond"], flow["counted"], flow["status"]) == \
           (None, None, 0, "prior_not_positive")


def test_a_metric_with_no_quarters_is_watched_on_its_own_periods(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    rows = [_row("2025-09-30", "2025-09", "units", 10), _row("2025-10-31", "2025-10", "units", 10),
            _row("2026-09-30", "2026-09", "units", 9), _row("2026-10-31", "2026-10", "units", 12)]
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, [_watch(4, "units", "yoy", "<", 0, 2)]), rows)
    F.run(store, _cfg(tmp_path, content))
    (w,) = _watch_rows(store, "AAPL")
    assert (w["latest_period"], w["latest_value"], w["beyond"]) == ("2026-10", 20.0, 1)


def test_a_half_year_and_a_cumulative_period_pair_only_with_their_like(tmp_path: Path):
    """A foreign filer's labels: `H1 FY2026` (a half) and `9M FY2026` (nine months, cumulative), beside `FY2025`."""
    rows = [_row("2025-06-30", "H1 FY2025", "units", 200), _row("2025-09-30", "9M FY2025", "units", 300),
            _row("2025-12-31", "FY2025", "units", 400), _row("2026-06-30", "H1 FY2026", "units", 180),
            _row("2026-09-30", "9M FY2026", "units", 315)]
    watch = [_watch(1, "units", "yoy", "<", 0, 2), _watch(2, "units", "level", ">", 310, 2)]
    ledger, problems = F.read_ledger(_ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS, watch), rows), "AAPL")
    assert problems == []
    # the newest row is a nine-month period: the watch runs on the nine-month periods alone
    assert [r["period"] for r in F.watch_series(ledger, "units")] == ["9M FY2025", "9M FY2026"]
    yoy, level = F.watch_rows(ledger)
    # 315 on 300 a year earlier is +5%. The half that fell 10% (180 on 200) is another length: it is not counted.
    assert (yoy.latest_period, yoy.latest_value, yoy.beyond, yoy.status) == ("9M FY2026", 5.0, 0, "ok")
    assert (level.latest_value, level.distance, level.beyond) == (315.0, 5.0, 1)       # 315 and 300 against 310
    # once the half year is the newest report, the halves are watched: 180 on 200 is -10%
    ledger, _ = F.read_ledger(_ledger(tmp_path, "KO", _metrics("KO", UNITS, watch[:1]), rows[:4]), "KO")
    assert [r["period"] for r in F.watch_series(ledger, "units")] == ["H1 FY2025", "H1 FY2026"]
    (half,) = F.watch_rows(ledger)
    assert (half.latest_period, half.latest_value, half.distance, half.beyond) == \
           ("H1 FY2026", -10.0, -10.0, 1)
    # and quarters, when a metric has any, are what is watched, whatever else is beside them
    mixed = rows + [_row("2025-09-30", "Q3 FY2025", "units", 100, supersedes=""),
                    _row("2026-09-30", "Q3 FY2026", "units", 135)]
    ledger, _ = F.read_ledger(_ledger(tmp_path, "MSFT", _metrics("MSFT", UNITS, watch[:1]), mixed), "MSFT")
    assert [r["period"] for r in F.watch_series(ledger, "units")] == ["Q3 FY2025", "Q3 FY2026"]
    assert F.watch_rows(ledger)[0].latest_value == 35.0
    # the quarter and the nine months that end on the same day are two rows, both current
    assert {f.period for f in F.figure_rows(ledger) if f.period_end == "2026-09-30"} == {"9M FY2026", "Q3 FY2026"}


def test_metrics_with_no_figures_file_publish_a_watch_with_no_data(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "units", "level", ">", 5, 1)]), None)
    (content / "tracking" / "KO").mkdir()                       # a folder with no ledger yet (a run in progress)
    (content / "tracking" / "KO" / "status.json").write_text('{"state": "running"}', encoding="utf-8")
    rep = F.run(store, _cfg(tmp_path, content))
    assert rep == F.FiguresReport(rows=0, watch=1, problems=0, skipped=None)
    assert [(w["symbol"], w["status"]) for w in _watch_rows(store, "AAPL")] == [("AAPL", "no_data")]


# ---- a ledger that cannot be read -----------------------------------------------------------------------------

PERIOD_FAULT = "period must be Q<n> FY<yyyy>, H<n> FY<yyyy>, <n>M FY<yyyy>, FY<yyyy> or YYYY-MM"


def test_a_broken_ledger_skips_only_its_name(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    watch = [_watch(1, "units", "level", "<", 100, 1)]
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, watch),
            QUARTERS[:2] + [_row("2026-09-30", "Q3 FY2026", "units", "LOTS")])
    _ledger(content, "KO", "{not json", QUARTERS[:1])
    _ledger(content, "MSFT", _metrics("MSFT", UNITS, watch), QUARTERS[:2])
    rep = F.run(store, _cfg(tmp_path, content))
    assert rep == F.FiguresReport(rows=2, watch=1, problems=2, skipped=None)
    assert {r[0] for r in store.query("SELECT symbol FROM company_figures")} == {"MSFT"}
    assert {r[0] for r in store.query("SELECT symbol FROM falsifier_watch")} == {"MSFT"}
    problems = dict(tuple(r) for r in store.query("SELECT symbol, problem FROM ledger_problems"))
    assert set(problems) == {"AAPL", "KO"}
    assert problems["AAPL"] == "figures.csv line 4: value must be a number"
    assert problems["KO"] == "metrics.json: not JSON"


def test_a_problem_names_its_place_and_field_and_never_a_value(tmp_path: Path):
    rows = [_row("09/30/2026", "Q3 FY2026", "units", 1), _row("2026-09-30", "", "OTHER", 2, kind="rumour"),
            _row("2026-09-30", "Q3 FY2026", "units", 3, low=1, supersedes=9),
            _row("2026-09-30", "Q3 FY2026", "units", "", kind="guidance", low=1)]
    # a metric list at fault is said alone: its rows cannot be read against it
    bad_list = _ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "SECRET_METRIC", "weekly", "<", "LOW", 3)]),
                       rows)
    ledger, problems = F.read_ledger(bad_list, "AAPL")
    assert ledger is None and problems == [
        "metrics.json: watch[0].metric is not a metric id; watch[0].basis must be level or yoy; "
        "watch[0].threshold must be a number; watch[0].quarters must be 1 or 2"]
    ledger, problems = F.read_ledger(_ledger(tmp_path, "KO", _metrics("KO", UNITS), rows), "KO")
    assert ledger is None and problems == [
        "figures.csv line 2: period_end must be a date written YYYY-MM-DD",
        "figures.csv line 3: " + PERIOD_FAULT + "; metric is not a metric id; kind must be line, metric or guidance",
        "figures.csv line 4: low must be empty; supersedes must be empty or an earlier row's id",
        "figures.csv line 5: high must be a number"]


@pytest.mark.parametrize("change, said", [
    (lambda d: d.update(version=3), "metrics.json: version must be 1 or 2"),
    (lambda d: d.update(ticker="KO"), "metrics.json: ticker must be this folder's symbol"),
    (lambda d: d.update(status="paused"), "metrics.json: status must be active or archived"),
    (lambda d: d.update(confirmed="yes"), "metrics.json: confirmed must be true or false"),
    (lambda d: d["metrics"][0].update(id="Units Sold"),
     "metrics.json: metrics[0].id must be 1 to 40 of a-z, 0-9 and _"),
    (lambda d: d["metrics"].append(dict(d["metrics"][0])), "metrics.json: metrics[1].id repeats an earlier id"),
    (lambda d: d.update(metrics=[dict(d["metrics"][0], id=f"m{i}") for i in range(13)]),
     "metrics.json: metrics must be a list of at most 12"),
    (lambda d: d.update(watch=[_watch(1, "units", "level", "<", 1, 1)] * 9),
     "metrics.json: watch must be a list of at most 8"),
    (lambda d: d.update(watch=[_watch(0, "units", "level", "=", True, 2)]),
     "metrics.json: watch[0].falsifier must be a whole number from 1; watch[0].comparison must be one of < <= > >=; "
     "watch[0].threshold must be a number"),
    (lambda d: d.update(watch=[dict(_watch(1, "units", "level", "<", 1, 1), stated=35)]),
     "metrics.json: watch[0].stated must be text"),
])
def test_each_rule_of_the_metrics_file_is_checked(tmp_path: Path, change, said):
    doc = _metrics("AAPL", UNITS)
    change(doc)
    ledger, problems = F.read_ledger(_ledger(tmp_path, "AAPL", doc, QUARTERS[:1]), "AAPL")
    assert ledger is None and "; ".join(problems) == said


# ---- metrics.json version 2 (role, retired, the new caps) ------------------------------------------------------

def _v2(ticker: str, metrics: list[dict], watch: list[dict] = (), **extra) -> dict:
    """A version 2 metric list; each metric is a dict of its keys (id, label, kind, unit, and `retired`)."""
    return {"version": 2, "ticker": ticker, "role": "tracked", "status": "active", "confirmed": True,
            "metrics": metrics, "watch": list(watch)} | extra


def _m(i: str, kind: str = "metric", **extra) -> dict:
    return {"id": i, "label": i.upper(), "kind": kind, "unit": "millions"} | extra


def _faults(tmp_path: Path, doc: dict, symbol: str = "ACME") -> list[str]:
    folder = _ledger(tmp_path, symbol, doc, None)
    ledger, problems = F.read_ledger(folder, symbol)
    assert (ledger is None) == bool(problems)
    return problems


def test_version_2_reads_like_version_1(tmp_path: Path):
    rows = QUARTERS[:3]
    watch = [_watch(1, "units", "yoy", ">", 2, 1, stated="above 2%")]
    v1 = _metrics("ACME", UNITS, watch, confirmed=True)
    v2 = _v2("ACME", [{"id": "units", "label": "Units sold", "kind": "metric", "unit": "millions",
                       "definition": "THE COMPANY'S WORDS", "why": "the demand line", "ties": [1],
                       "outside": "none", "compare_watch": False, "reason_watch": "n/a"}], watch,
             peers=["RIVL", "CLDA"])
    one, faults_one = F.read_ledger(_ledger(tmp_path / "a", "ACME", v1, rows), "ACME")
    two, faults_two = F.read_ledger(_ledger(tmp_path / "b", "ACME", v2, rows), "ACME")
    assert faults_one == faults_two == []
    doc_one, _ = F.read_metrics(tmp_path / "a" / "tracking" / "ACME" / "metrics.json", "ACME")
    doc_two, _ = F.read_metrics(tmp_path / "b" / "tracking" / "ACME" / "metrics.json", "ACME")
    assert doc_one["role"] == doc_two["role"] == "tracked"
    assert doc_one["metrics"]["units"]["retired"] is False and doc_two["metrics"]["units"]["retired"] is False
    assert F.figure_rows(one) == F.figure_rows(two)
    assert F.watch_rows(one) == F.watch_rows(two)


def test_a_peer_role_reads(tmp_path: Path):
    doc, faults = F.read_metrics(_ledger(tmp_path, "RIVL", _v2("RIVL", [_m("units")], role="peer"), None)
                                 / "metrics.json", "RIVL")
    assert faults == [] and doc["role"] == "peer"


def test_version_2_caps(tmp_path: Path):
    live = [_m(f"m{i}", "line" if i % 2 else "metric") for i in range(12)]
    guidance = [_m(f"g{i}", "guidance") for i in range(6)]
    retired = [_m(f"r{i}", retired=True) for i in range(5)]
    assert _faults(tmp_path / "ok", _v2("ACME", live + guidance + retired)) == []
    over = _faults(tmp_path / "live", _v2("ACME", live + [_m("m12")]))
    assert len(over) == 1 and over[0].startswith("metrics.json: metrics must be ")
    over = _faults(tmp_path / "guidance", _v2("ACME", live + guidance + [_m("g6", "guidance")]))
    assert len(over) == 1 and over[0].startswith("metrics.json: metrics must be ")
    many = [_m(f"r{i}", retired=True) for i in range(19)]            # 12 + 6 + 19 = 37 in all
    over = _faults(tmp_path / "all", _v2("ACME", live + guidance + many))
    assert len(over) == 1 and over[0].startswith("metrics.json: metrics must be ")
    exactly = [_m(f"r{i}", retired=True) for i in range(12)]         # 12 + 6 + 12 = 30 in all
    assert _faults(tmp_path / "thirty", _v2("ACME", live + guidance + exactly)) == []
    version_1_cap = _faults(tmp_path / "v1", _metrics("ACME", [(f"m{i}", "M", "metric", "millions")
                                                                for i in range(13)]))
    assert version_1_cap == ["metrics.json: metrics must be a list of at most 12"]


def test_retired_metric_publishes_rows_but_takes_no_watch(tmp_path: Path):
    metrics = [_m("units"), _m("old", retired=True)]
    rows = [_row("2026-09-30", "Q3 FY2026", "units", 114), _row("2026-09-30", "Q3 FY2026", "old", 7)]
    ledger, problems = F.read_ledger(_ledger(tmp_path / "ok", "ACME", _v2("ACME", metrics), rows), "ACME")
    assert problems == [] and {f.metric for f in F.figure_rows(ledger)} == {"units", "old"}
    bad = _v2("ACME", metrics, [_watch(1, "old", "level", ">", 1, 1)])
    assert _faults(tmp_path / "bad", bad) == ["metrics.json: watch[0].metric is a retired metric"]
    assert _faults(tmp_path / "flag", _v2("ACME", [_m("units", retired="yes")])) == [
        "metrics.json: metrics[0].retired must be true or false"]


@pytest.mark.parametrize("role", ["owner", "", None, 1, ["tracked"]])
def test_role_must_be_tracked_or_peer(tmp_path: Path, role):
    assert _faults(tmp_path, _v2("ACME", [_m("units")], role=role)) == [
        "metrics.json: role must be tracked or peer"]
    doc = _v2("ACME", [_m("units")])
    del doc["role"]
    assert _faults(tmp_path / "none", doc) == ["metrics.json: role must be tracked or peer"]


def test_version_1_ignores_a_role_key_and_version_3_is_refused(tmp_path: Path):
    doc = _metrics("ACME", UNITS) | {"role": "anything"}
    assert _faults(tmp_path / "one", doc) == []
    assert _faults(tmp_path / "three", _v2("ACME", [_m("units")], version=3)) == [
        "metrics.json: version must be 1 or 2"]


def _live_tracking() -> Path | None:
    """The investing repo's `tracking` folder beside this repo's main checkout (a git worktree sits deeper)."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "investing" / "tracking").is_dir():
            return parent / "investing" / "tracking"
    return None


@pytest.mark.skipif(_live_tracking() is None, reason="no investing tracking folder beside this checkout")
def test_live_ledgers_still_read():
    from financial_data_collector.symbols import ticker_stem
    tracking = _live_tracking()
    failed = []
    for folder in sorted(tracking.iterdir()):
        symbol = ticker_stem(folder.name)
        if symbol is None or not folder.is_dir() or not (folder / "metrics.json").is_file():
            continue
        ledger, problems = F.read_ledger(folder, symbol)
        if ledger is None or problems:
            failed.append((folder.name, problems))
    assert failed == []


@pytest.mark.parametrize("label", ["Q3 2026", "q3 FY2026", "Q5 FY2026", "H3 FY2026", "13M FY2026", "0M FY2026",
                                   "FY26", "2026-13", "2026", "Q3 FY2026 restated", "third quarter"])
def test_a_period_is_one_of_the_five_label_forms(tmp_path: Path, label: str):
    folder = _ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS), [_row("2026-09-30", label, "units", 1)])
    assert F.read_ledger(folder, "AAPL") == (None, ["figures.csv line 2: " + PERIOD_FAULT])


def test_the_five_label_forms_read(tmp_path: Path):
    rows = [_row("2026-09-30", label, "units", 1) for label in ("Q3 FY2026", "H1 FY2026", "9M FY2026", "12M FY2026",
                                                                "FY2026", "2026-09")]
    ledger, problems = F.read_ledger(_ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS), rows), "AAPL")
    assert problems == [] and len(F.figure_rows(ledger)) == 6           # six figures: one day, six labels


def test_figures_without_a_metric_list_or_with_another_header_are_a_problem(tmp_path: Path):
    _, no_list = F.read_ledger(_ledger(tmp_path, "AAPL", None, QUARTERS[:1]), "AAPL")
    assert no_list == ["metrics.json: missing"]
    _, header = F.read_ledger(_ledger(tmp_path, "KO", _metrics("KO", UNITS), "period,metric,value\nQ3,units,1\n"), "KO")
    assert header == ["figures.csv line 1: the header must name the twelve columns"]
    folder = _ledger(tmp_path, "MSFT", _metrics("MSFT", UNITS), None)
    (folder / "figures.csv").write_bytes(b"id,period_end\n\xff\xfe\n")
    assert F.read_ledger(folder, "MSFT")[1] == ["figures.csv: not UTF-8 text"]


def test_blank_lines_are_skipped_and_a_problem_names_the_line_its_record_begins_on(tmp_path: Path):
    head = ",".join(HEADER)
    good = f"2026-09-30,Q3 FY2026,units,metric,5,,,millions,{SRC},2026-11-01,"
    lines = ["", head, "", f"1,{good}", ",,,,,,,,,,,", f"2,{good}", ""]
    folder = _ledger(tmp_path, "AAPL", _metrics("AAPL", UNITS), "\n".join(lines))
    ledger, problems = F.read_ledger(folder, "AAPL")
    assert problems == [] and [r["id"] for r in ledger.rows] == [1, 2]
    lines = [head, "", f"1,{good}", f"2,{good},extra", "", f"x,{good}", ""]
    folder = _ledger(tmp_path, "KO", _metrics("KO", UNITS), "\n".join(lines))
    assert F.read_ledger(folder, "KO")[1] == ["figures.csv line 4: must have 12 fields",
                                              "figures.csv line 6: id must be a whole number from 1"]
    empty = _ledger(tmp_path, "MSFT", _metrics("MSFT", UNITS), "")
    assert F.read_ledger(empty, "MSFT")[1] == ["figures.csv line 1: the header must name the twelve columns"]
    (empty / "figures.csv").write_text(head + "\n", encoding="utf-8")       # a header and no row yet: no figures
    ledger, problems = F.read_ledger(empty, "MSFT")
    assert problems == [] and ledger.rows == () and F.figure_rows(ledger) == []


def test_columns_are_read_by_name_and_a_bom_crlf_and_blank_lines_read(store: Store, tmp_path: Path):
    """Never stricter than the writer: a UTF-8 BOM, CRLF line ends, blank lines, and columns in another order with one
    more beside them."""
    content = tmp_path / "investing"
    order = ["note", *reversed(HEADER)]
    cells = [dict(zip(HEADER, [n, *r]), note="NOT READ") for n, r in enumerate(QUARTERS[:2], start=1)]
    lines = [",".join(order), "", *(",".join(str(c[name]) for name in order) for c in cells), ""]
    folder = _ledger(content, "AAPL", None, None)
    (folder / "figures.csv").write_bytes(b"\xef\xbb\xbf" + "\r\n".join(lines).encode("utf-8"))
    doc = json.dumps(_metrics("AAPL", UNITS, [_watch(1, "units", "level", "<", 105, 2, stated="105")]), indent=2)
    (folder / "metrics.json").write_bytes(b"\xef\xbb\xbf" + doc.replace("\n", "\r\n").encode("utf-8"))
    assert F.run(store, _cfg(tmp_path, content)) == F.FiguresReport(rows=2, watch=1, problems=0, skipped=None)
    assert [tuple(r) for r in store.query("SELECT period, value, unit, source, checked FROM company_figures "
                                          "ORDER BY period_end")] == \
           [("Q1 FY2025", 100.0, "millions", SRC, "2026-11-01"), ("Q2 FY2025", 110.0, "millions", SRC, "2026-11-01")]
    (w,) = _watch_rows(store, "AAPL")
    assert (w["latest_value"], w["distance"], w["beyond"], w["stated"]) == (110.0, 5.0, 1, "105")
    assert "NOT READ" not in json.dumps([tuple(r) for r in store.query("SELECT * FROM company_figures_raw")])
    # a header that lacks one of the twelve, or names one twice, is a problem; nothing is guessed
    _, missing = F.read_ledger(_ledger(content, "KO", _metrics("KO", UNITS), ",".join(HEADER[:-1]) + "\n"), "KO")
    _, twice = F.read_ledger(_ledger(content, "MSFT", _metrics("MSFT", UNITS), ",".join(HEADER + ["id"]) + "\n"),
                             "MSFT")
    assert missing == twice == ["figures.csv line 1: the header must name the twelve columns"]


def test_a_fixed_ledger_leaves_the_problems_and_publishes(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "AAPL", "{not json", QUARTERS[:1])
    cfg = _cfg(tmp_path, content)
    assert F.run(store, cfg).problems == 1
    _ledger(content, "AAPL", _metrics("AAPL", UNITS), QUARTERS[:1])
    assert F.run(store, cfg) == F.FiguresReport(rows=1, watch=0, problems=0, skipped=None)
    assert store.query("SELECT COUNT(*) FROM ledger_problems")[0][0] == 0


# ---- the run --------------------------------------------------------------------------------------------------

def test_no_tracking_folder_publishes_nothing_and_is_not_an_error(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    content.mkdir()
    cfg = _cfg(tmp_path, content)
    assert F.run(store, cfg) == F.FiguresReport(rows=0, watch=0, problems=0, skipped="no tracking folder")
    assert F.run(store, _cfg(tmp_path, None)).skipped == "no tracking folder"
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "units", "level", "<", 1, 1)]), QUARTERS)
    _ledger(content, "KO", "{not json", None)
    assert F.run(store, cfg) == F.FiguresReport(rows=6, watch=1, problems=1, skipped=None)
    for f in sorted((content / "tracking").rglob("*"), reverse=True):      # the folder goes: so does what it published
        f.rmdir() if f.is_dir() else f.unlink()
    (content / "tracking").rmdir()
    assert F.run(store, cfg).skipped == "no tracking folder"
    for table in ("company_figures", "falsifier_watch", "ledger_problems"):
        assert store.query(f"SELECT COUNT(*) FROM {table}")[0][0] == 0, table


def test_the_views_read_read_only(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, [_watch(1, "units", "yoy", "<", 0, 2)], confirmed=True), QUARTERS)
    _ledger(content, "KO", "[]", None)
    F.run(store, _cfg(tmp_path, content))
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        def cols(view):
            return [r[1] for r in ro.execute(f"PRAGMA table_info({view})")]

        assert cols("company_figures") == ["symbol", "metric", "label", "kind", "unit", "period_end", "period",
                                           "value", "low", "high", "source", "checked", "confirmed", "status"]
        assert cols("falsifier_watch") == ["symbol", "falsifier", "metric", "basis", "comparison", "threshold",
                                           "quarters", "latest_period", "latest_value", "distance", "beyond",
                                           "status", "stated", "counted", "position", "label", "unit",
                                           "confirmed", "list_status"]
        assert cols("ledger_problems") == ["symbol", "problem"]
        assert {r[0] for r in ro.execute("SELECT type FROM sqlite_master WHERE name IN ('company_figures', "
                                         "'falsifier_watch', 'ledger_problems')")} == {"view"}
        assert ro.execute("SELECT COUNT(*), MAX(confirmed) FROM company_figures").fetchone() == (6, 1)
        assert ro.execute("SELECT symbol, latest_period, beyond, confirmed FROM falsifier_watch").fetchall() == \
               [("AAPL", "Q3 FY2026", 1, 1)]
        assert ro.execute("SELECT * FROM ledger_problems").fetchall() == [("KO", "metrics.json: not a JSON object")]
        with pytest.raises(sqlite3.OperationalError):          # the connection itself refuses a write to a real table
            ro.execute("DELETE FROM company_figures_raw")
    finally:
        ro.close()


def test_a_second_run_with_nothing_new_rewrites_no_row(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    watch = [_watch(1, "units", "yoy", "<", 0, 2), _watch(2, "units", "level", ">", 100.5, 1)]
    _ledger(content, "AAPL", _metrics("AAPL", UNITS, watch), QUARTERS)
    _ledger(content, "MSFT", _metrics("MSFT", UNITS), QUARTERS[:3])
    _ledger(content, "KO", "{not json", None)
    cfg = _cfg(tmp_path, content)
    F.run(store, cfg)

    def snap():
        return [[tuple(r) for r in store.query(f"SELECT rowid, * FROM {t} ORDER BY rowid")]
                for t in ("company_figures_raw", "falsifier_watch_raw", "ledger_problems_raw")]

    before = snap()
    assert all(before)
    changes = store.conn.total_changes
    F.run(store, cfg)
    assert snap() == before and store.conn.total_changes == changes
    # one correction appended: only its two rows change (the old one leaves, the new one comes), the rest stay
    with (content / "tracking" / "MSFT" / "figures.csv").open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([4, *_row("2025-09-30", "Q3 FY2025", "units", 125, supersedes=3)])
    F.run(store, cfg)
    assert store.conn.total_changes == changes + 2
    assert [tuple(r) for r in store.query("SELECT value FROM company_figures WHERE symbol = 'MSFT' "
                                          "AND period_end = '2025-09-30'")] == [(125.0,)]
    assert snap()[0][:6] == before[0][:6]                       # AAPL's six rows were not rewritten


# ---- the final wave: his call comes first, and only a ticker names a ledger -------------------------------------

def _published(store: Store) -> tuple[set[str], set[str], set[str]]:
    return tuple({r[0] for r in store.query(f"SELECT symbol FROM {view}")}
                 for view in ("company_figures", "falsifier_watch", "ledger_problems"))


def test_figures_and_watch_wait_for_his_call(store: Store, tmp_path: Path):
    """A ledger is the thesis's falsifiers measured: the system's argument. Until the journal has his call on the
    name, or the name is in his plan, nothing of its folder is published, whatever else is on file for it."""
    content = tmp_path / "investing"
    watch = [_watch(1, "units", "yoy", "<", 0, 2)]
    for symbol in ("AAPL", "KO", "MSFT", "JNJ"):
        _ledger(content, symbol, _metrics(symbol, UNITS, watch), QUARTERS)
    _ledger(content, "PG", "{not json", None)                # not past his call either: its folder is not read
    cfg = _cfg(tmp_path, content, called=())
    today = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)
    assert F.run(store, cfg, now=today) == F.FiguresReport(rows=0, watch=0, problems=0, skipped=None, waiting=5)
    assert _published(store) == (set(), set(), set())

    # AAPL: his call, today. KO: a line dated tomorrow, which does not count yet. MSFT: in his plan, no journal line.
    # JNJ: held in the brokerage, bought outside the system, with no call: it stays shut.
    _journal(content, ("2026-11-19", "AAPL"), ("2026-11-20", "KO"))
    (tmp_path / "sizing-targets.json").write_text(json.dumps({"last_revised": "2026-11-01", "brokerage": [
        {"ticker": "MSFT", "target": 5.0, "tier": "core", "conviction": "medium", "audited": "2026-10-01",
         "reviewed": "2026-10-01"}, {"ticker": "JNJ", "target": 2.0}]}), encoding="utf-8")
    store.write_snapshot(Snapshot("2026-11-18", "fidelity_csv",
                                  [PositionRow(BROKERAGE, "JNJ", None, 5.0, None, 500.0)], []))
    assert F.run(store, cfg, now=today) == F.FiguresReport(rows=12, watch=2, problems=0, skipped=None, waiting=3)
    assert _published(store) == ({"AAPL", "MSFT"}, {"AAPL", "MSFT"}, set())

    tomorrow = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
    assert F.run(store, cfg, now=tomorrow) == F.FiguresReport(rows=18, watch=3, problems=0, skipped=None, waiting=2)
    _journal(content, ("2026-11-19", "AAPL"), ("2026-11-20", "KO"), ("2026-11-20", "PG"))
    assert F.run(store, cfg, now=tomorrow) == F.FiguresReport(rows=18, watch=3, problems=1, skipped=None, waiting=1)
    assert _published(store) == ({"AAPL", "KO", "MSFT"}, {"AAPL", "KO", "MSFT"}, {"PG"})    # read now, and said

    # the tables are what the gate lets through this run: a line taken out of the journal shuts its name again
    _journal(content, ("2026-11-20", "KO"))
    assert F.run(store, cfg, now=tomorrow) == F.FiguresReport(rows=12, watch=2, problems=0, skipped=None, waiting=3)
    assert _published(store) == ({"KO", "MSFT"}, {"KO", "MSFT"}, set())


def test_figures_and_the_workbook_ask_one_gate(store: Store, tmp_path: Path, monkeypatch):
    """The rule lives in one module (`derive/his_call.py`) and both readers go through it: change it there and the
    published ledger and the workbook change together."""
    from financial_data_collector.derive import his_call
    from financial_data_collector.export import workbook
    content = tmp_path / "investing"
    _ledger(content, "AAPL", _metrics("AAPL", UNITS), QUARTERS[:1])
    cfg = _cfg(tmp_path, content)
    context = workbook.read_context(store, cfg)
    assert F.run(store, cfg).rows == 1 and workbook.shown_from(context, "AAPL", "2026-11-19") == "2026-01-05"
    monkeypatch.setattr(his_call, "shown_from", lambda calls, plan, symbol, today: None)       # nobody is past it
    assert F.run(store, cfg) == F.FiguresReport(rows=0, watch=0, problems=0, skipped=None, waiting=1)
    assert workbook.shown_from(context, "AAPL", "2026-11-19") is None
    monkeypatch.setattr(his_call, "shown_from", lambda calls, plan, symbol, today: "")         # everybody is
    assert F.run(store, _cfg(tmp_path, content, called=())).rows == 1
    assert workbook.shown_from(context, "ZZZZ", "2026-11-19") == ""


def test_junk_tracking_folders_are_no_name(store: Store, tmp_path: Path):
    """Only a folder named by a ticker, in upper case, is a ledger (`symbols.ticker_stem`: the rule a status file is
    read by). Anything else under tracking/ is passed over, not published and not a problem of a made-up symbol."""
    content = tmp_path / "investing"
    _ledger(content, "AAPL", _metrics("AAPL", UNITS), QUARTERS[:1])
    for junk in ("NOTASYMBOL-x", "aapl-old", "Msft", "KO-close", "KO.data", "A B"):
        _ledger(content, junk, _metrics("KO", UNITS), QUARTERS[:1])
    (content / "tracking" / "stray.txt").write_text("not a folder", encoding="utf-8")
    _ledger(content, "KO", "null", None)                     # a metric list that is no JSON object: skipped, said
    _ledger(content, "BRK-B", _metrics("BRK.B", UNITS), QUARTERS[:2])
    assert sorted(F.folders(content / "tracking")) == ["AAPL", "BRK.B", "KO"]
    cfg = _cfg(tmp_path, content, called=("AAPL", "KO", "BRK.B", "NOTASYMBOL.X", "AAPL.OLD", "MSFT", "KO.CLOSE"))
    assert F.run(store, cfg) == F.FiguresReport(rows=3, watch=0, problems=1, skipped=None)
    assert [tuple(r) for r in store.query("SELECT symbol, problem FROM ledger_problems")] == \
           [("KO", "metrics.json: not a JSON object")]
    assert {r[0] for r in store.query("SELECT symbol FROM company_figures")} == {"AAPL", "BRK.B"}

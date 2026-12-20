"""Combined watches, two more bases and his own bars (investing design 2026-12-13, migration 0062): a version 2 metric
list's `watch` and `reason_watch` entries may add, subtract and divide measures, and read `qoq` (growth on the quarter
before) or `yoy_change` (the change on a year earlier, in the measure's unit); `reason_watch` is published as the view
`reason_watch`. Every company and every value here is made up."""
import csv
import dataclasses
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector import migrate
from financial_data_collector.derive import figures as F
from financial_data_collector.models import AccountRef
from financial_data_collector.store import Store

HEADER = ["id", "period_end", "period", "metric", "kind", "value", "low", "high", "unit", "source", "checked",
          "supersedes"]
SRC = "0000000000-26-000001 EX-99.1"
ENDS = {"Q1 FY2025": "2025-03-31", "Q2 FY2025": "2025-06-30", "Q3 FY2025": "2025-09-30", "Q4 FY2025": "2025-12-31",
        "Q1 FY2026": "2026-03-31", "Q2 FY2026": "2026-06-30", "Q3 FY2026": "2026-09-30", "FY2025": "2025-12-31",
        "FY2024": "2024-12-31"}
PERIODS = ["Q1 FY2025", "Q2 FY2025", "Q3 FY2025", "Q4 FY2025", "Q1 FY2026", "Q2 FY2026", "Q3 FY2026"]
# id: (label, kind, unit, values by PERIODS); None is no row for that period
SERIES = {
    "brand_a": ("Brand A", "line", "millions", [100, 110, 120, 125, 130, 140, 150]),
    "brand_b": ("Brand B", "line", "millions", [50, 60, 80, 90, 70, 75, 70]),
    "revenue": ("Revenue", "line", "millions", [400, 400, 400, 400, 300, 250, 250]),
    "core": ("Core area", "line", "millions", [200, 200, 200, 200, 100, 100, 110]),
    "margin_pct": ("Gross margin", "metric", "percent", [80.1, 80.3, 80.5, 80.0, 80.2, 80.0, 79.0]),
}


def _m(i: str, label: str, kind: str = "line", unit: str = "millions", **extra) -> dict:
    return {"id": i, "label": label, "kind": kind, "unit": unit, "definition": "THE COMPANY'S WORDS"} | extra


METRICS = [_m(i, label, kind, unit) for i, (label, kind, unit, _) in SERIES.items()] + [
    _m("guide", "Revenue guidance", "guidance"), _m("old", "Old line", retired=True),
    _m("units_k", "Units", unit="thousands"), _m("brand_c", "Brand C"), _m("yearly", "Yearly line")]


def _doc(watch: list[dict] = (), reasons: list[dict] = (), *, ticker: str = "ACME", version: int = 2,
         status: str = "active", confirmed: bool = True) -> dict:
    doc = {"version": version, "ticker": ticker, "status": status, "confirmed": confirmed, "metrics": METRICS,
           "watch": list(watch)}
    if version == 2:
        doc |= {"role": "tracked", "compare_watch": [], "reason_watch": list(reasons), "peers": [], "outside": []}
    elif reasons:
        doc["reason_watch"] = list(reasons)
    return doc


def _rows(skip: set[tuple[str, str]] = frozenset(), change: dict[tuple[str, str], float] = None,
          extra: list[tuple[str, str, float]] = ()) -> list[list]:
    """The SERIES as figures.csv rows (without ids), less the (metric, period) in `skip`, with `change`'s values."""
    change = change or {}
    out = []
    for i, (_, kind, unit, values) in SERIES.items():
        for period, value in zip(PERIODS, values):
            if (i, period) in skip:
                continue
            out.append([ENDS[period], period, i, kind, change.get((i, period), value), "", "", unit, SRC,
                        "2026-11-01", ""])
    for i, period, value in extra:
        unit = next(m["unit"] for m in METRICS if m["id"] == i)
        out.append([ENDS[period], period, i, "line", value, "", "", unit, SRC, "2026-11-01", ""])
    return out


def _ledger(content: Path, symbol: str, doc: dict | None, rows: list[list] | None) -> Path:
    folder = content / "tracking" / symbol
    folder.mkdir(parents=True, exist_ok=True)
    if doc is not None:
        (folder / "metrics.json").write_text(json.dumps(doc), encoding="utf-8")
    if rows is not None:
        with (folder / "figures.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows([n, *r] for n, r in enumerate(rows, start=1))
    return folder


def _read(tmp_path: Path, doc: dict, rows: list[list] | None = None) -> F.Ledger:
    ledger, problems = F.read_ledger(_ledger(tmp_path, doc["ticker"], doc, _rows() if rows is None else rows),
                                     doc["ticker"])
    assert problems == [] and ledger is not None
    return ledger


def _w(measure: dict | str, basis: str, comparison: str, threshold: float, quarters: int = 1, falsifier: int = 1,
       stated: str = "THE FALSIFIER'S WORDS") -> dict:
    measure = {"metric": measure} if isinstance(measure, str) else measure
    return {"falsifier": falsifier, **measure, "basis": basis, "comparison": comparison, "threshold": threshold,
            "quarters": quarters, "stated": stated}


def _r(measure: dict | str, basis: str, comparison: str, threshold: float, quarters: int = 1, reason: int = 3,
       his_bar: str = "MY OWN WORDS") -> dict:
    measure = {"metric": measure} if isinstance(measure, str) else measure
    return {"reason": reason, **measure, "basis": basis, "comparison": comparison, "threshold": threshold,
            "quarters": quarters, "his_bar": his_bar}


def _one(tmp_path: Path, entry: dict, rows: list[list] | None = None) -> F.WatchRow:
    (row,) = F.watch_rows(_read(tmp_path, _doc([entry]), rows))
    return row


def _got(row) -> tuple:
    return (row.metric, row.label, row.unit, row.latest_period, row.latest_value, row.distance, row.counted,
            row.beyond, row.status)


# ---- the combined measure, per period ----------------------------------------------------------------------------

def test_a_sum_is_watched_on_its_growth(tmp_path: Path):
    # Brand A + Brand B: Q3 FY2025 200, Q3 FY2026 220 (+10%); Q2 FY2025 170, Q2 FY2026 215 (+26.470588%)
    row = _one(tmp_path, _w({"metrics": ["brand_a", "brand_b"]}, "yoy", "<", 25, 2))
    assert _got(row) == ("brand_a+brand_b", "Brand A + Brand B", "millions", "Q3 FY2026", 10.0, -15.0, 2, 1, "ok")
    assert row.falsifier == 1 and row.stated == "THE FALSIFIER'S WORDS" and row.basis == "yoy"


def test_less_takes_its_sum_away(tmp_path: Path):
    # Revenue - Core area: Q3 FY2025 200, Q3 FY2026 140 (-30%); Q2 FY2025 200, Q2 FY2026 150 (-25%)
    row = _one(tmp_path, _w({"metrics": ["revenue"], "less": ["core"]}, "yoy", "<", 5, 2))
    assert _got(row) == ("revenue-core", "Revenue - Core area", "millions", "Q3 FY2026", -30.0, -35.0, 2, 2, "ok")


def test_over_is_a_percent_of_its_divisor(tmp_path: Path):
    # (Brand A + Brand B) / Revenue: Q3 FY2026 220 / 250 = 88%, Q2 FY2026 215 / 250 = 86%
    row = _one(tmp_path, _w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "level", ">", 72, 2))
    assert _got(row) == ("(brand_a+brand_b)/revenue", "(Brand A + Brand B) / Revenue", "percent", "Q3 FY2026", 88.0,
                         16.0, 2, 2, "ok")
    # one id over two, and less with over: the side of more than one id goes in parentheses
    row = _one(tmp_path / "b", _w({"metrics": ["brand_a"], "less": ["brand_b"], "over": ["revenue", "core"]},
                                  "level", ">", 20, 1))                # (150 - 70) / (250 + 110): 80 / 360
    assert (row.metric, row.label, row.latest_value) == ("(brand_a-brand_b)/(revenue+core)",
                                                         "(Brand A - Brand B) / (Revenue + Core area)", 22.222222)
    row = _one(tmp_path / "c", _w({"metrics": ["brand_a"], "over": ["revenue"]}, "level", ">", 50, 1))
    assert (row.metric, row.label, row.latest_value) == ("brand_a/revenue", "Brand A / Revenue", 60.0)


def test_the_expression_grammar():
    assert F.expression(("units",)) == "units"
    assert F.expression(("a", "b", "c")) == "a+b+c"
    assert F.expression(("a",), ("b", "c")) == "a-b-c"
    assert F.expression(("a", "b"), ("c",), ("d",)) == "(a+b-c)/d"
    assert F.expression(("a",), (), ("d", "e")) == "a/(d+e)"


def test_the_sum_is_exact_on_the_figures_as_written(tmp_path: Path):
    # 0.1 + 0.2 is 0.3 here, not 0.30000000000000004: a bar of "at most 0.3" includes it
    rows = _rows(extra=[("brand_c", "Q3 FY2026", 0.1), ("yearly", "Q3 FY2026", 0.2)])
    row = _one(tmp_path, _w({"metrics": ["brand_c", "yearly"]}, "level", "<=", 0.3), rows)
    assert (row.latest_value, row.distance, row.beyond) == (0.3, 0.0, 1)


def test_a_period_some_id_has_no_row_for_is_not_measured(tmp_path: Path):
    # Brand B has no Q3 FY2026: the sum's newest period is Q2 FY2026 (215 on 170: +26.470588%), then Q1 (200 on 150)
    rows = _rows(skip={("brand_b", "Q3 FY2026")})
    row = _one(tmp_path, _w({"metrics": ["brand_a", "brand_b"]}, "yoy", "<", 25, 2), rows)
    assert _got(row)[3:] == ("Q2 FY2026", 26.470588, 1.470588, 2, 0, "ok")
    # a row in another unit than its metric's is no row of it, for a combined measure too
    rows = _rows(change={("brand_b", "Q3 FY2026"): 70})
    rows = [r[:7] + ["thousands"] + r[8:] if r[1] == "Q3 FY2026" and r[2] == "brand_b" else r for r in rows]
    folder = _ledger(tmp_path / "unit", "ACME", _doc([_w({"metrics": ["brand_a", "brand_b"]}, "yoy", "<", 25, 2)]),
                     rows)
    ledger, _ = F.read_ledger(folder, "ACME")
    assert F.watch_rows(ledger)[0].latest_period == "Q2 FY2026"
    # a later row for one period is the one summed
    rows = _rows() + [[ENDS["Q3 FY2026"], "Q3 FY2026", "brand_b", "line", 80, "", "", "millions", SRC, "2026-11-02",
                       "13"]]
    row = _one(tmp_path / "later", _w({"metrics": ["brand_a", "brand_b"]}, "level", ">", 0), rows)
    assert row.latest_value == 230.0
    # no id with a row: no data
    row = _one(tmp_path / "none", _w({"metrics": ["brand_c", "yearly"]}, "level", ">", 0))
    assert _got(row)[3:] == (None, None, None, 0, None, "no_data")


@pytest.mark.parametrize("divisor", [0, -5])
def test_a_divisor_not_above_zero_is_not_measured(tmp_path: Path, divisor):
    rows = _rows(change={("revenue", "Q3 FY2026"): divisor})
    row = _one(tmp_path, _w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "level", ">", 72, 2), rows)
    assert _got(row)[3:] == ("Q2 FY2026", 86.0, 14.0, 2, 1, "ok")    # Q3 is left out; Q2 86%, Q1 200 / 300 66.67%


def test_a_combined_value_is_rounded_like_every_published_number(tmp_path: Path):
    # a share of 100 in 300 is 33.333333, not 33.333333333333336; a sum and a difference are rounded the same way
    rows = _rows(extra=[("brand_c", "Q3 FY2026", 100), ("yearly", "Q3 FY2026", 300)])
    row = _one(tmp_path, _w({"metrics": ["brand_c"], "over": ["yearly"]}, "level", ">", 33.333333), rows)
    assert (row.latest_value, row.distance, row.beyond) == (33.333333, 0.0, 0)
    row = _one(tmp_path / "sum", _w({"metrics": ["brand_c"], "less": ["yearly"]}, "level", "<", 0), rows)
    assert row.latest_value == -200.0
    rows = _rows(extra=[("brand_c", "Q3 FY2026", 0.1234567), ("yearly", "Q3 FY2026", 1)])
    row = _one(tmp_path / "places", _w({"metrics": ["brand_c", "yearly"]}, "level", ">", 1), rows)
    assert row.latest_value == 1.123457


def test_the_basis_is_applied_to_the_combined_series(tmp_path: Path):
    # the share's change on a year earlier, in points: Q3 FY2025 200 / 400 = 50%, Q3 FY2026 88%: +38 points
    row = _one(tmp_path, _w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "yoy_change", ">", 30, 1))
    assert _got(row)[2:] == ("percent", "Q3 FY2026", 38.0, 8.0, 1, 1, "ok")
    # the sum's growth on the quarter before: Q3 FY2026 220 on Q2 FY2026 215
    row = _one(tmp_path / "q", _w({"metrics": ["brand_a", "brand_b"]}, "qoq", ">", 0, 1))
    assert (row.latest_value, row.status) == (2.325581, "ok")


# ---- qoq: growth on the quarter just before ---------------------------------------------------------------------

def test_qoq_reads_the_quarter_before_across_a_fiscal_year(tmp_path: Path):
    # Brand A: Q3 FY2026 150 on Q2 140 (+7.142857%), Q2 140 on Q1 130 (+7.692308%), Q1 FY2026 130 on Q4 FY2025 125 (+4%)
    row = _one(tmp_path, _w("brand_a", "qoq", ">=", 7.5, 2))
    assert _got(row) == ("brand_a", "Brand A", "millions", "Q3 FY2026", 7.142857, -0.357143, 2, 1, "ok")
    rows = [r for r in _rows() if r[1] in ("Q4 FY2025", "Q1 FY2026")]
    row = _one(tmp_path / "turn", _w("brand_a", "qoq", ">=", 4, 1), rows)
    assert _got(row)[3:] == ("Q1 FY2026", 4.0, 0.0, 1, 1, "ok")


def test_a_missing_quarter_breaks_qoq(tmp_path: Path):
    # no Q2 FY2026: Q3 has no quarter before it, so the newest period is not measured
    row = _one(tmp_path, _w("brand_a", "qoq", ">", 0, 2), _rows(skip={("brand_a", "Q2 FY2026")}))
    assert _got(row)[3:] == ("Q3 FY2026", None, None, 0, None, "no_prior_quarter")
    # no Q1 FY2026: Q3 is measured on Q2, but Q2 (in the run of two) has no quarter before it
    row = _one(tmp_path / "b", _w("brand_a", "qoq", ">", 0, 2), _rows(skip={("brand_a", "Q1 FY2026")}))
    assert _got(row)[3:] == ("Q3 FY2026", 7.142857, 7.142857, 1, 1, "ok")


def test_a_quarter_before_that_ends_too_far_off_is_not_it(tmp_path: Path):
    rows = [r for r in _rows() if r[2] == "brand_a" and r[1] == "Q3 FY2026"]
    rows.append(["2026-03-31", "Q2 FY2026", "brand_a", "line", 140, "", "", "millions", SRC, "2026-11-01", ""])
    row = _one(tmp_path, _w("brand_a", "qoq", ">", 0, 1), rows)          # labelled Q2, but ends six months back
    assert row.status == "no_prior_quarter"


def test_qoq_needs_a_base_above_zero_and_quarters(tmp_path: Path):
    row = _one(tmp_path, _w("brand_a", "qoq", ">", 0, 1), _rows(change={("brand_a", "Q2 FY2026"): 0}))
    assert _got(row)[3:] == ("Q3 FY2026", None, None, 0, None, "prior_not_positive")
    rows = _rows(extra=[("yearly", "FY2024", 10), ("yearly", "FY2025", 12)])
    row = _one(tmp_path / "years", _w("yearly", "qoq", ">", 0, 1), rows)  # a yearly line has no quarter to read
    assert _got(row)[3:] == (None, None, None, 0, None, "no_data")
    row = _one(tmp_path / "yoy", _w("yearly", "yoy", ">", 0, 1), rows)   # while yoy reads its years
    assert (row.latest_period, row.latest_value) == ("FY2025", 20.0)


# ---- yoy_change: the change on a year earlier, in the measure's unit ---------------------------------------------

def test_yoy_change_on_a_percent_measure_is_in_points(tmp_path: Path):
    # Gross margin: Q3 FY2025 80.5, Q3 FY2026 79.0 (-1.5 points); Q2 FY2025 80.3, Q2 FY2026 80.0 (-0.3, not -0.29999...)
    row = _one(tmp_path, _w("margin_pct", "yoy_change", "<=", -1.5, 2))
    assert _got(row) == ("margin_pct", "Gross margin", "percent", "Q3 FY2026", -1.5, 0.0, 2, 1, "ok")
    (r2,) = F.watch_rows(_read(tmp_path / "b", _doc([_w("margin_pct", "yoy_change", "<", 0, 2)]),
                               _rows(skip={("margin_pct", "Q3 FY2026")})))
    assert (r2.latest_period, r2.latest_value, r2.beyond) == ("Q2 FY2026", -0.3, 1)     # Q1 FY2026: +0.1


def test_yoy_change_needs_a_year_earlier_but_no_positive_base(tmp_path: Path):
    row = _one(tmp_path, _w("margin_pct", "yoy_change", "<", 0, 1), _rows(skip={("margin_pct", "Q3 FY2025")}))
    assert _got(row)[3:] == ("Q3 FY2026", None, None, 0, None, "no_prior_year")
    row = _one(tmp_path / "neg", _w("core", "yoy_change", ">", 0, 1), _rows(change={("core", "Q3 FY2025"): -2}))
    assert (row.latest_value, row.status) == (112.0, "ok")


# ---- reading: the new keys, by investing's rules ------------------------------------------------------------------

def _faults(tmp_path: Path, doc: dict) -> list[str]:
    ledger, problems = F.read_ledger(_ledger(tmp_path, doc["ticker"], doc, None), doc["ticker"])
    assert (ledger is None) == bool(problems)
    return problems


@pytest.mark.parametrize("measure, said", [
    ({"metric": "brand_a", "metrics": ["brand_b"]}, "watch[0]: names both metric and metrics; give one"),
    ({}, "watch[0].metric: missing"),
    ({"metric": "brand_a", "less": ["core"]}, "watch[0].less: needs metrics"),
    ({"metric": "brand_a", "over": ["revenue"]}, "watch[0].over: needs metrics"),
    ({"metrics": "brand_a"}, "watch[0].metrics: must be a list of 1 to 6 ids"),
    ({"metrics": []}, "watch[0].metrics: must be a list of 1 to 6 ids"),
    ({"metrics": ["brand_a", 2]}, "watch[0].metrics: must be a list of 1 to 6 ids"),
    ({"metrics": ["brand_a"] * 7}, "watch[0].metrics: at most 6 ids, 7 given"),
    ({"metrics": ["Brand A"]}, "watch[0].metrics: must be ids of 1 to 40 of a-z, 0-9 and _"),
    ({"metrics": ["brand_a"], "less": ["guide"]},
     "watch[0].less: guide is not the id of a live line or metric entry in metrics (no guidance, no retired)"),
    ({"metrics": ["brand_a", "old", "nothing"]},
     "watch[0].metrics: old, nothing are not ids of live line or metric entries in metrics (no guidance, no retired)"),
    ({"metrics": ["brand_a", "brand_b"], "over": ["brand_a"]},
     "watch[0]: brand_a named twice across metrics, less and over"),
    ({"metrics": ["brand_a", "brand_a"]}, "watch[0]: brand_a named twice across metrics, less and over"),
    ({"metrics": ["brand_a"], "less": ["units_k"]},
     "watch[0].metrics: metrics and less must be of one unit; they hold millions, thousands"),
    ({"metrics": ["brand_a"], "over": ["revenue", "units_k"]},
     "watch[0].over: must be of one unit; it holds millions, thousands"),
    ({"metrics": ["brand_a"], "over": ["margin_pct"]},
     "watch[0].over: must be in the unit of metrics and less (millions); it holds percent"),
    ({"metric": "old"}, "watch[0].metric is a retired metric"),
    ({"metric": "nothing"}, "watch[0].metric is not a metric id"),
])
def test_a_combined_measure_is_held_to_investings_rules(tmp_path: Path, measure, said):
    entry = {"falsifier": 1, **measure, "basis": "level", "comparison": "<", "threshold": 1, "quarters": 1}
    assert _faults(tmp_path, _doc([entry])) == ["metrics.json: " + said]
    reason = {"reason": 2, **measure, "basis": "level", "comparison": "<", "threshold": 1, "quarters": 1,
              "his_bar": "MY OWN WORDS"}
    assert _faults(tmp_path / "r", _doc(reasons=[reason])) == ["metrics.json: " + said.replace("watch", "reason_watch")]


def test_what_investing_writes_reads(tmp_path: Path):
    watch = [_w({"metrics": ["brand_a", "brand_b"]}, "yoy", "<", 25, 2),
             _w({"metrics": ["brand_a", "brand_b", "brand_c"], "over": ["revenue"]}, "level", ">", 72, 1),
             _w({"metrics": ["revenue"], "less": ["core"]}, "yoy", "<", 5, 2),
             _w("margin_pct", "yoy_change", "<=", -1.5, 2), _w("brand_a", "qoq", ">=", 4, 2),
             {"falsifier": 3, "metric": "brand_a", "basis": "yoy", "comparison": "<", "threshold": 0, "quarters": 2}]
    reasons = [_r("brand_a", "qoq", ">=", 4, 2), _r({"metrics": ["brand_a"], "less": ["brand_b"]}, "level", ">", 0)]
    assert _faults(tmp_path, _doc(watch, reasons)) == []


def test_the_bases_and_the_reason_watch_list(tmp_path: Path):
    bad = _w("brand_a", "mom", "<", 1)
    assert _faults(tmp_path / "a", _doc([bad])) == [
        "metrics.json: watch[0].basis must be one of level, yoy, qoq, yoy_change"]
    assert _faults(tmp_path / "b", _doc([], [_r("brand_a", "level", "<", 1)] * 7)) == [
        "metrics.json: reason_watch must be a list of at most 6"]
    assert _faults(tmp_path / "c", _doc(reasons=["no"])) == ["metrics.json: reason_watch[0] must be an object"]
    entry = _r("brand_a", "weekly", "=", "LOW", 3, reason=0, his_bar=7)
    assert _faults(tmp_path / "d", _doc(reasons=[entry])) == [
        "metrics.json: reason_watch[0].reason must be a whole number from 1; reason_watch[0].basis must be one of "
        "level, yoy, qoq, yoy_change; reason_watch[0].comparison must be one of < <= > >=; reason_watch[0].threshold "
        "must be a number; reason_watch[0].quarters must be 1 or 2; reason_watch[0].his_bar must be text"]
    doc = _doc()
    del doc["reason_watch"]                                           # no reason_watch key reads as none
    assert F.reason_watch_rows(_read(tmp_path / "e", doc)) == []


# ---- version 1 lists: exactly as before --------------------------------------------------------------------------

def test_version_1_keeps_level_and_yoy_and_one_metric(tmp_path: Path):
    assert _faults(tmp_path / "a", _doc([_w("brand_a", "qoq", "<", 1)], version=1)) == [
        "metrics.json: watch[0].basis must be level or yoy"]
    assert _faults(tmp_path / "b", _doc([_w("brand_a", "yoy_change", "<", 1)], version=1)) == [
        "metrics.json: watch[0].basis must be level or yoy"]
    # a key a version 1 list does not know is left alone, as before: the entry reads its `metric`
    entry = _w("brand_a", "yoy", "<", 25, 1) | {"metrics": ["brand_b"], "over": ["revenue"]}
    ledger = _read(tmp_path / "c", _doc([entry], [_r("brand_a", "level", ">", 0)], version=1))
    (row,) = F.watch_rows(ledger)
    assert _got(row) == ("brand_a", "Brand A", "millions", "Q3 FY2026", 25.0, 0.0, 1, 0, "ok")
    assert ledger.reasons == () and F.reason_watch_rows(ledger) == []   # a version 1 list's reason_watch: not read


def test_one_metric_reads_the_same_by_metric_or_metrics(tmp_path: Path):
    by_metric = F.watch_rows(_read(tmp_path / "a", _doc([_w("brand_a", "yoy", "<", 25, 2)])))
    by_metrics = F.watch_rows(_read(tmp_path / "b", _doc([_w({"metrics": ["brand_a"]}, "yoy", "<", 25, 2)])))
    v1 = F.watch_rows(_read(tmp_path / "c", _doc([_w("brand_a", "yoy", "<", 25, 2)], version=1)))
    assert by_metric == by_metrics == v1


# ---- reason_watch, published -------------------------------------------------------------------------------------

BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _cfg(tmp_path: Path, content: Path, called: tuple[str, ...]) -> C.Config:
    C.init_project(tmp_path)
    (content / "journal").mkdir(parents=True, exist_ok=True)
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": "2026-01-05", "ticker": t, "call": "add", "band": "usual", "reason": "MY OWN WORDS", "moat": 2,
         "predictability": 3, "seen_summary": False}) + "\n" for t in called), encoding="utf-8")
    cfg = C.load_config(tmp_path)
    return dataclasses.replace(cfg, investing_dir=content, allocation=dataclasses.replace(
        cfg.allocation, accounts={"brokerage": BROKERAGE.label}, targets=tmp_path / "sizing-targets.json"))


HIS_BAR = "4% for Brand A, 3.5% Brand B — two \"in a row\""


def test_reason_watch_rows_carry_his_words_verbatim(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    reasons = [_r("brand_a", "qoq", ">=", 4, 2, reason=3, his_bar=HIS_BAR),
               _r({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "level", ">", 90, 1, reason=1,
                  his_bar="  spaces kept  ")]
    _ledger(content, "ACME", _doc([_w("brand_a", "yoy", "<", 25, 2)], reasons), _rows())
    report = F.run(store, _cfg(tmp_path, content, ("ACME",)))
    assert (report.watch, report.reasons, report.problems) == (1, 2, 0)
    got = [dict(r) for r in store.query("SELECT * FROM reason_watch ORDER BY position")]
    assert [list(r) for r in got] == [["symbol", "reason", "metric", "basis", "comparison", "threshold", "quarters",
                                       "latest_period", "latest_value", "distance", "beyond", "status", "his_bar",
                                       "counted", "position", "label", "unit", "confirmed", "list_status"]] * 2
    assert got[0] == {"symbol": "ACME", "reason": 3, "metric": "brand_a", "basis": "qoq", "comparison": ">=",
                      "threshold": 4.0, "quarters": 2, "latest_period": "Q3 FY2026", "latest_value": 7.142857,
                      "distance": 3.142857, "beyond": 2, "status": "ok", "his_bar": HIS_BAR, "counted": 2,
                      "position": 1, "label": "Brand A", "unit": "millions", "confirmed": 1, "list_status": "active"}
    assert (got[1]["metric"], got[1]["unit"], got[1]["latest_value"], got[1]["beyond"], got[1]["his_bar"]) == \
           ("(brand_a+brand_b)/revenue", "percent", 88.0, 0, "  spaces kept  ")
    # the falsifier watch is untouched by them
    assert [tuple(r) for r in store.query("SELECT falsifier, metric, basis FROM falsifier_watch")] == \
           [(1, "brand_a", "yoy")]


def test_reason_watch_waits_for_his_call_and_follows_the_list(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    reasons = [_r("brand_a", "qoq", ">=", 4, 2)]
    _ledger(content, "ACME", _doc([], reasons), _rows())
    _ledger(content, "RIVL", _doc([], reasons, ticker="RIVL", status="archived", confirmed=False), _rows())
    assert F.run(store, _cfg(tmp_path, content, ())).waiting == 2
    assert store.query("SELECT COUNT(*) FROM reason_watch")[0][0] == 0             # nothing before his call
    report = F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    assert (report.reasons, report.waiting) == (2, 0)
    assert [tuple(r) for r in store.query("SELECT symbol, confirmed, list_status FROM reason_watch ORDER BY symbol")] \
        == [("ACME", 1, "active"), ("RIVL", 0, "archived")]
    changes = store.conn.total_changes
    F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    assert store.conn.total_changes == changes                                     # nothing new, nothing rewritten
    # a broken list publishes nothing of its name, its bars included
    (content / "tracking" / "RIVL" / "metrics.json").write_text("{not json", encoding="utf-8")
    F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    assert [r[0] for r in store.query("SELECT symbol FROM reason_watch")] == ["ACME"]
    assert store.checkpoint_ledgers_unread() == {"RIVL"}
    # his call taken back: shut again
    F.run(store, _cfg(tmp_path, content, ("RIVL",)))
    assert store.query("SELECT COUNT(*) FROM reason_watch")[0][0] == 0


def test_the_new_bases_and_a_combined_row_are_stored(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    watch = [_w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "level", ">", 72, 2),
             _w("margin_pct", "yoy_change", "<=", -1.5, 2), _w("brand_a", "qoq", ">=", 4, 2),
             _w("brand_a", "qoq", ">", 0, 1)]
    _ledger(content, "ACME", _doc(watch), _rows(skip={("brand_a", "Q2 FY2026")}))
    F.run(store, _cfg(tmp_path, content, ("ACME",)))
    got = [tuple(r) for r in store.query("SELECT metric, basis, unit, status FROM falsifier_watch ORDER BY position")]
    assert got == [("(brand_a+brand_b)/revenue", "level", "percent", "ok"),
                   ("margin_pct", "yoy_change", "percent", "ok"),
                   ("brand_a", "qoq", "millions", "no_prior_quarter"),
                   ("brand_a", "qoq", "millions", "no_prior_quarter")]


# ---- the migration ------------------------------------------------------------------------------------------------

WATCH_COLUMNS = ["symbol", "position", "falsifier", "metric", "label", "unit", "basis", "comparison", "threshold",
                 "quarters", "latest_period", "latest_value", "distance", "beyond", "status", "confirmed", "stated",
                 "counted", "list_status"]
WATCH_ROW = ("ACME", 1, 2, "units", "Units sold", "millions", "yoy", "<", 0.0, 2, "Q3 FY2026", -5.0, -5.0, 1, "ok", 1,
             "", 2, "active")


def test_v61_becomes_v62_with_its_rows(tmp_path: Path):
    older = tmp_path / "migrations"
    older.mkdir()
    for p in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.name[:4]) < 62:
            shutil.copy(p, older)
    conn = sqlite3.connect(tmp_path / "w.db")
    migrate.apply_migrations(conn, migrations_dir=older)
    conn.execute(f"INSERT INTO falsifier_watch_raw ({', '.join(WATCH_COLUMNS)}) VALUES ({', '.join('?' * 19)})",
                 WATCH_ROW)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE falsifier_watch_raw SET basis = 'qoq'")
    conn.commit()
    conn.close()
    s = Store.open(tmp_path / "w.db")
    try:
        assert 62 in {r[0] for r in s.query("SELECT version FROM schema_version")}
        assert [r[1] for r in s.query("PRAGMA table_info(falsifier_watch_raw)")] == WATCH_COLUMNS
        assert [r[1] for r in s.query("PRAGMA table_info(falsifier_watch)")] == [
            "symbol", "falsifier", "metric", "basis", "comparison", "threshold", "quarters", "latest_period",
            "latest_value", "distance", "beyond", "status", "stated", "counted", "position", "label", "unit",
            "confirmed", "list_status"]
        assert [tuple(r) for r in s.query("SELECT * FROM falsifier_watch_raw")] == [WATCH_ROW]
        for basis in ("qoq", "yoy_change"):
            s.conn.execute("UPDATE falsifier_watch_raw SET basis = ?", (basis,))
        s.conn.execute("UPDATE falsifier_watch_raw SET status = 'no_prior_quarter'")
        for column, value in (("basis", "mom"), ("status", "fired"), ("quarters", 3), ("list_status", "gone")):
            with pytest.raises(sqlite3.IntegrityError):                # every other rule still holds
                s.conn.execute(f"UPDATE falsifier_watch_raw SET {column} = ?", (value,))
        assert {r[0] for r in s.query("SELECT type FROM sqlite_master WHERE name IN ('falsifier_watch', "
                                      "'reason_watch')")} == {"view"}
        with pytest.raises(sqlite3.IntegrityError):
            s.conn.execute("INSERT INTO reason_watch_raw (symbol, position, reason, metric, label, unit, basis, "
                           "comparison, threshold, quarters, status, confirmed, list_status) "
                           "VALUES ('ACME', 1, 3, 'a', 'A', '', 'weekly', '<', 1, 1, 'ok', 1, 'active')")
    finally:
        s.close()

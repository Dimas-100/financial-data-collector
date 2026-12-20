"""Watch points (migration 0063): every measured period of each falsifier watch and "working if" bar, published as the
view `watch_points`, so a reader can chart a watch over the quarters without working out a figure itself. Each point
is computed by the very functions the watch rows use. Every company and every value here is made up."""
import shutil
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector import migrate
from financial_data_collector.derive import figures as F
from financial_data_collector.models import WatchPoint
from financial_data_collector.store import Store

from test_combined_watches import _cfg, _doc, _ledger, _r, _read, _rows, _w, store  # noqa: F401  (store: a fixture)


def _points(ledger: F.Ledger, kind: str = "falsifier", position: int = 1) -> list[tuple[str, float, bool]]:
    return [(p.period, p.value, p.meets) for p in F.watch_points(ledger) if (p.kind, p.position) == (kind, position)]


def _one(tmp_path: Path, entry: dict, rows: list[list] | None = None) -> list[tuple[str, float, bool]]:
    return _points(_read(tmp_path, _doc([entry]), rows))


# ---- one point per measured period, on the entry's basis ----------------------------------------------------------

def test_level_points_are_every_period_oldest_first(tmp_path: Path):
    # Brand A: 100, 110, 120, 125, 130, 140, 150 over Q1 FY2025 .. Q3 FY2026
    assert _one(tmp_path, _w("brand_a", "level", ">=", 130, 2)) == [
        ("Q1 FY2025", 100.0, False), ("Q2 FY2025", 110.0, False), ("Q3 FY2025", 120.0, False),
        ("Q4 FY2025", 125.0, False), ("Q1 FY2026", 130.0, True), ("Q2 FY2026", 140.0, True),
        ("Q3 FY2026", 150.0, True)]


def test_yoy_points_start_where_a_year_earlier_exists(tmp_path: Path):
    # FY2025's quarters have no year earlier: no point. 130 on 100, 140 on 110, 150 on 120
    assert _one(tmp_path, _w("brand_a", "yoy", "<", 27, 2)) == [
        ("Q1 FY2026", 30.0, False), ("Q2 FY2026", 27.272727, False), ("Q3 FY2026", 25.0, True)]


def test_qoq_points_need_the_quarter_before(tmp_path: Path):
    assert _one(tmp_path, _w("brand_a", "qoq", ">=", 7.5, 2)) == [
        ("Q2 FY2025", 10.0, True), ("Q3 FY2025", 9.090909, True), ("Q4 FY2025", 4.166667, False),
        ("Q1 FY2026", 4.0, False), ("Q2 FY2026", 7.692308, True), ("Q3 FY2026", 7.142857, False)]
    # a missing quarter: no point for it, and none for the quarter after it
    assert _one(tmp_path / "gap", _w("brand_a", "qoq", ">=", 7.5, 2), _rows(skip={("brand_a", "Q1 FY2026")})) == [
        ("Q2 FY2025", 10.0, True), ("Q3 FY2025", 9.090909, True), ("Q4 FY2025", 4.166667, False),
        ("Q3 FY2026", 7.142857, False)]
    # a base not above zero: no point
    got = _one(tmp_path / "zero", _w("brand_a", "qoq", ">", 0, 1), _rows(change={("brand_a", "Q2 FY2026"): 0}))
    assert [p[0] for p in got] == ["Q2 FY2025", "Q3 FY2025", "Q4 FY2025", "Q1 FY2026", "Q2 FY2026"]
    assert got[-1] == ("Q2 FY2026", -100.0, False)


def test_qoq_points_are_quarters_only(tmp_path: Path):
    rows = _rows(extra=[("yearly", "FY2024", 10), ("yearly", "FY2025", 12)])
    assert _one(tmp_path, _w("yearly", "qoq", ">", 0, 1), rows) == []
    assert _one(tmp_path / "yoy", _w("yearly", "yoy", ">", 0, 1), rows) == [("FY2025", 20.0, True)]


def test_yoy_change_points_are_in_the_measures_unit(tmp_path: Path):
    # Gross margin 80.1, 80.3, 80.5, 80.0 then 80.2, 80.0, 79.0: +0.1, -0.3, -1.5 points
    assert _one(tmp_path, _w("margin_pct", "yoy_change", "<=", -1.5, 2)) == [
        ("Q1 FY2026", 0.1, False), ("Q2 FY2026", -0.3, False), ("Q3 FY2026", -1.5, True)]


def test_a_combined_ratio_has_a_point_where_every_part_is_there(tmp_path: Path):
    entry = _w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "level", ">", 72, 2)
    assert _one(tmp_path, entry) == [
        ("Q1 FY2025", 37.5, False), ("Q2 FY2025", 42.5, False), ("Q3 FY2025", 50.0, False),
        ("Q4 FY2025", 53.75, False), ("Q1 FY2026", 66.666667, False), ("Q2 FY2026", 86.0, True),
        ("Q3 FY2026", 88.0, True)]
    # a part missing (Brand B in Q2 FY2026) and a divisor not above zero (Revenue 0 in Q4 FY2025): no point for either
    rows = _rows(skip={("brand_b", "Q2 FY2026")}, change={("revenue", "Q4 FY2025"): 0})
    assert [p[0] for p in _one(tmp_path / "gaps", entry, rows)] == [
        "Q1 FY2025", "Q2 FY2025", "Q3 FY2025", "Q1 FY2026", "Q3 FY2026"]
    # a sum on its growth: only the periods with a year earlier
    got = _one(tmp_path / "sum", _w({"metrics": ["brand_a", "brand_b"]}, "yoy", "<", 25, 2))
    assert got == [("Q1 FY2026", 33.333333, False), ("Q2 FY2026", 26.470588, False), ("Q3 FY2026", 10.0, True)]


def test_no_data_is_no_point(tmp_path: Path):
    assert _one(tmp_path, _w({"metrics": ["brand_c", "yearly"]}, "level", ">", 0)) == []


def test_reason_points_are_kept_apart_by_kind_and_position(tmp_path: Path):
    ledger = _read(tmp_path, _doc([_w("brand_a", "level", ">", 145, 1)],
                                  [_r("margin_pct", "yoy_change", "<", 0, 2), _r("brand_a", "level", ">", 135, 1)]))
    assert _points(ledger) == [(p, v, v > 145) for p, v in zip(
        ["Q1 FY2025", "Q2 FY2025", "Q3 FY2025", "Q4 FY2025", "Q1 FY2026", "Q2 FY2026", "Q3 FY2026"],
        [100.0, 110.0, 120.0, 125.0, 130.0, 140.0, 150.0])]
    assert _points(ledger, "reason", 1) == [("Q1 FY2026", 0.1, False), ("Q2 FY2026", -0.3, True),
                                            ("Q3 FY2026", -1.5, True)]
    assert [(p, m) for p, _, m in _points(ledger, "reason", 2)][-3:] == [
        ("Q1 FY2026", False), ("Q2 FY2026", True), ("Q3 FY2026", True)]
    point = F.watch_points(ledger)[0]
    assert point == WatchPoint("ACME", "falsifier", 1, "2025-03-31", "Q1 FY2025", 100.0, False, True, "active",
                               False, False)


def test_a_version_1_lists_falsifier_watch_gets_points(tmp_path: Path):
    ledger = _read(tmp_path, _doc([_w("brand_a", "yoy", "<", 27, 2)], [_r("brand_a", "level", ">", 0)], version=1))
    assert _points(ledger) == [("Q1 FY2026", 30.0, False), ("Q2 FY2026", 27.272727, False), ("Q3 FY2026", 25.0, True)]
    assert {p.kind for p in F.watch_points(ledger)} == {"falsifier"}      # its reason_watch is not read


# ---- a point and a watch row can never disagree -------------------------------------------------------------------

def _agree(ledger: F.Ledger) -> int:
    """Every watch and reason watch row of `ledger` against its points: the newest point is the row's latest value
    (when the row is `ok`), and of the points in the newest `quarters` run, `counted` were measured and `beyond` meet
    the bar. Returns how many rows were held to it."""
    points = F.watch_points(ledger)
    held = 0
    for kind, rows, entries in (("falsifier", F.watch_rows(ledger), ledger.watch),
                                ("reason", F.reason_watch_rows(ledger), ledger.reasons)):
        for row, entry in zip(rows, entries):
            mine = [p for p in points if (p.kind, p.position) == (kind, row.position)]
            run = {(r["period_end"], r["period"]) for r in F.newest_run(F.entry_series(ledger, entry),
                                                                         entry["quarters"])}
            in_run = [p for p in mine if p.in_run]
            if row.status == "ok":
                assert (mine[-1].period, mine[-1].value) == (row.latest_period, row.latest_value)
                assert (len(in_run), sum(p.meets for p in in_run)) == (row.counted, row.beyond)
                assert {(p.period_end, p.period) for p in in_run} <= run
            else:                   # the newest period is not measured: no point is the row's reading
                assert row.counted == 0 and in_run == [] and (not mine or mine[-1].period != row.latest_period)
            assert not mine or not mine[0].follows
            held += 1
    return held


@pytest.mark.parametrize("skip, change", [
    (frozenset(), {}),
    ({("brand_a", "Q1 FY2026"), ("brand_b", "Q3 FY2026")}, {}),          # a gap in a run, a part of a sum missing
    ({("margin_pct", "Q3 FY2025")}, {("revenue", "Q2 FY2026"): 0}),      # no year earlier, a divisor of zero
])
def test_the_newest_point_and_the_count_are_the_watch_rows(tmp_path: Path, skip, change):
    watch = [_w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "level", ">", 72, 2),
             _w({"metrics": ["brand_a", "brand_b"]}, "yoy", "<", 25, 2),
             _w({"metrics": ["revenue"], "less": ["core"]}, "qoq", "<", 0, 2),
             _w("brand_a", "qoq", ">=", 7.5, 2),
             _w("margin_pct", "yoy_change", "<=", -0.3, 2),
             _w({"metrics": ["brand_a", "brand_b"], "over": ["revenue"]}, "yoy_change", ">", 30, 2)]
    reasons = [_r("brand_a", "qoq", ">=", 4, 2), _r({"metrics": ["brand_a"], "less": ["brand_b"]}, "yoy", ">", 0, 2),
               _r("margin_pct", "yoy_change", ">", -1, 1)]
    ledger = _read(tmp_path, _doc(watch, reasons), _rows(skip=set(skip), change=change))
    assert _agree(ledger) == 9
    statuses = {r.status for r in F.watch_rows(ledger) + F.reason_watch_rows(ledger)}
    assert "ok" in statuses


def _flags(ledger: F.Ledger, kind: str = "falsifier", position: int = 1) -> list[tuple[str, bool, bool]]:
    return [(p.period, p.follows, p.in_run) for p in F.watch_points(ledger) if (p.kind, p.position) == (kind, position)]


def test_follows_joins_only_contiguous_measured_periods(tmp_path: Path):
    # every quarter there: each point follows the one before but the first; the run of two is the newest two
    ledger = _read(tmp_path, _doc([_w("brand_a", "qoq", ">=", 7.5, 2)]))
    assert _flags(ledger) == [("Q2 FY2025", False, False), ("Q3 FY2025", True, False), ("Q4 FY2025", True, False),
                              ("Q1 FY2026", True, False), ("Q2 FY2026", True, True), ("Q3 FY2026", True, True)]
    # a missing quarter (Q2 FY2025) on level: the point after the gap does not follow
    ledger = _read(tmp_path / "gap", _doc([_w("brand_a", "level", ">", 0, 2)]), _rows(skip={("brand_a", "Q2 FY2025")}))
    assert [f for _, f, _ in _flags(ledger)] == [False, False, True, True, True, True]
    # a period there but not measured (qoq after a missing quarter): the next point does not follow it
    ledger = _read(tmp_path / "qoq", _doc([_w("brand_a", "qoq", ">", 0, 2)]), _rows(skip={("brand_a", "Q1 FY2026")}))
    assert _flags(ledger) == [("Q2 FY2025", False, False), ("Q3 FY2025", True, False), ("Q4 FY2025", True, False),
                              ("Q3 FY2026", False, True)]                  # Q2 FY2026 is in the series, unmeasured
    (row,) = F.watch_rows(ledger)
    assert (row.counted, row.beyond) == (1, 1)


def test_a_row_that_is_not_ok_has_no_point_in_run(tmp_path: Path):
    # Gross margin's Q3 FY2025 missing: the yoy_change row's newest quarter has no year earlier, Q2 FY2026 does
    ledger = _read(tmp_path, _doc([_w("margin_pct", "yoy_change", "<", 0, 2)]),
                   _rows(skip={("margin_pct", "Q3 FY2025")}))
    (row,) = F.watch_rows(ledger)
    assert (row.status, row.counted, row.beyond) == ("no_prior_year", 0, None)
    assert _flags(ledger) == [("Q1 FY2026", False, False), ("Q2 FY2026", True, False)]


# ---- published: the gate, the list's status, the store -----------------------------------------------------------

POINT_COLUMNS = ["symbol", "kind", "position", "period_end", "period", "value", "meets", "confirmed", "list_status",
                 "follows", "in_run"]


def test_points_are_published_behind_his_call(store: Store, tmp_path: Path):
    content = tmp_path / "investing"
    _ledger(content, "ACME", _doc([_w("brand_a", "yoy", "<", 27, 2)], [_r("margin_pct", "yoy_change", "<", 0, 2)]),
            _rows())
    _ledger(content, "RIVL", _doc([_w("brand_a", "level", ">", 145, 1)], ticker="RIVL", status="archived",
                                  confirmed=False), _rows())
    F.run(store, _cfg(tmp_path, content, ()))
    assert store.query("SELECT COUNT(*) FROM watch_points")[0][0] == 0              # nothing before his call
    F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    got = [dict(r) for r in store.query(
        "SELECT * FROM watch_points ORDER BY symbol, kind, position, period_end, period")]
    assert list(got[0]) == POINT_COLUMNS
    assert [tuple(r.values()) for r in got if r["symbol"] == "ACME"] == [
        ("ACME", "falsifier", 1, "2026-03-31", "Q1 FY2026", 30.0, 0, 1, "active", 0, 0),
        ("ACME", "falsifier", 1, "2026-06-30", "Q2 FY2026", 27.272727, 0, 1, "active", 1, 1),
        ("ACME", "falsifier", 1, "2026-09-30", "Q3 FY2026", 25.0, 1, 1, "active", 1, 1),
        ("ACME", "reason", 1, "2026-03-31", "Q1 FY2026", 0.1, 0, 1, "active", 0, 0),
        ("ACME", "reason", 1, "2026-06-30", "Q2 FY2026", -0.3, 1, 1, "active", 1, 1),
        ("ACME", "reason", 1, "2026-09-30", "Q3 FY2026", -1.5, 1, 1, "active", 1, 1)]
    rivl = [r for r in got if r["symbol"] == "RIVL"]                               # archived: published, so labelled
    assert len(rivl) == 7 and {(r["confirmed"], r["list_status"]) for r in rivl} == {(0, "archived")}
    assert [r["meets"] for r in rivl] == [0, 0, 0, 0, 0, 0, 1]
    # the newest point is the watch row's value
    assert tuple(store.query("SELECT latest_value, beyond FROM falsifier_watch WHERE symbol = 'ACME'")[0]) == (25.0, 1)
    changes = store.conn.total_changes
    F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    assert store.conn.total_changes == changes                                     # nothing new, nothing rewritten
    # a figure corrected: the points follow it, and the rest stay as they were
    _ledger(content, "ACME", _doc([_w("brand_a", "yoy", "<", 27, 2)], [_r("margin_pct", "yoy_change", "<", 0, 2)]),
            _rows(change={("brand_a", "Q3 FY2026"): 156}))
    F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    assert tuple(store.query("SELECT value, meets FROM watch_points WHERE symbol = 'ACME' AND kind = 'falsifier' "
                             "AND period = 'Q3 FY2026'")[0]) == (30.0, 0)
    # a broken list publishes no point of its name
    (content / "tracking" / "RIVL" / "metrics.json").write_text("{not json", encoding="utf-8")
    F.run(store, _cfg(tmp_path, content, ("ACME", "RIVL")))
    assert {r[0] for r in store.query("SELECT symbol FROM watch_points")} == {"ACME"}
    # his call taken back: shut again
    F.run(store, _cfg(tmp_path, content, ("RIVL",)))
    assert store.query("SELECT COUNT(*) FROM watch_points")[0][0] == 0
    # no tracking folder: empty, and not an error
    F.run(store, _cfg(tmp_path, content, ("ACME",)))
    shutil.rmtree(content / "tracking")
    assert F.run(store, _cfg(tmp_path, content, ("ACME",))).skipped == "no tracking folder"
    assert store.query("SELECT COUNT(*) FROM watch_points")[0][0] == 0


# ---- the migration ------------------------------------------------------------------------------------------------

def test_v62_becomes_v63_with_the_points_table(tmp_path: Path):
    older = tmp_path / "migrations"
    older.mkdir()
    for p in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.name[:4]) < 63:
            shutil.copy(p, older)
    conn = sqlite3.connect(tmp_path / "w.db")
    migrate.apply_migrations(conn, migrations_dir=older)
    conn.commit()
    conn.close()
    s = Store.open(tmp_path / "w.db")
    try:
        assert 63 in {r[0] for r in s.query("SELECT version FROM schema_version")}
        assert [r[1] for r in s.query("PRAGMA table_info(watch_points_raw)")] == POINT_COLUMNS
        assert [r[1] for r in s.query("PRAGMA table_info(watch_points)")] == POINT_COLUMNS
        assert s.query("SELECT type FROM sqlite_master WHERE name = 'watch_points'")[0][0] == "view"
        insert = (f"INSERT INTO watch_points_raw ({', '.join(POINT_COLUMNS)}) VALUES ({', '.join('?' * 11)})")
        row = ("ACME", "falsifier", 1, "2026-09-30", "Q3 FY2026", 25.0, 1, 1, "active", 1, 1)
        s.conn.execute(insert, row)
        with pytest.raises(sqlite3.IntegrityError):                                # the key
            s.conn.execute(insert, row)
        s.conn.execute(insert, ("ACME", "reason", 1, *row[3:]))
        for i, value in ((1, "bar"), (2, 0), (5, None), (6, 2), (7, 2), (8, "gone"), (9, 2), (10, None)):
            bad = list(row)
            bad[i] = value
            bad[3] = "2026-06-30"
            with pytest.raises(sqlite3.IntegrityError):
                s.conn.execute(insert, bad)
    finally:
        s.close()


def test_the_five_tables_are_replaced_in_one_transaction(store: Store, tmp_path: Path):
    ledger = _read(tmp_path, _doc([_w("brand_a", "level", ">", 145, 1)]))
    figures, watch, points = F.figure_rows(ledger), F.watch_rows(ledger), F.watch_points(ledger)
    store.replace_company_figures(figures, watch, [], [], points)
    before = {t: store.query(f"SELECT COUNT(*) FROM {t}")[0][0]
              for t in ("company_figures_raw", "falsifier_watch_raw", "watch_points_raw")}
    assert before == {"company_figures_raw": 35, "falsifier_watch_raw": 1, "watch_points_raw": 7}
    bad = [WatchPoint("ACME", "falsifier", 1, "2026-09-30", "Q3 FY2026", 1.0, True, True, "gone")]
    with pytest.raises(sqlite3.IntegrityError):                # the last table fails: the first ones are not changed
        store.replace_company_figures([], [], [("ACME", "a problem")], [], bad)
    assert {t: store.query(f"SELECT COUNT(*) FROM {t}")[0][0] for t in before} == before
    assert store.query("SELECT COUNT(*) FROM ledger_problems_raw")[0][0] == 0

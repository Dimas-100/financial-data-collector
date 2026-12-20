"""The 50- and 200-day and the 10- and 40-week averages of a close, and how far the close sits from each line a stock
page draws (derive/averages.py, migration 0044).

The averages are of the closes `derive/shape.py` reads (the engine's held-adjusted final closes), so the one 200-day a
page shows is `vs_200d`'s: a test holds the two to 1e-9 on the same day. Every symbol, account and price here is made
up.
"""
import inspect
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import averages, engine, shape
from financial_data_collector.models import AccountRef, PositionRow, PriceBar, Snapshot
from financial_data_collector.store import COUNT_TABLES, Store

NOW_S = "2026-10-30T12:00:00Z"
FETCHED = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)      # after every bar's close below: all final
END = "2026-10-29"                                                  # a Thursday

AVERAGE_COLUMNS = ["symbol", "frame", "date", "ma_short", "ma_long"]
DISTANCE_COLUMNS = ["symbol", "item", "value", "close", "distance", "as_of", "basis"]


def _weekdays(end: str, n: int) -> list[str]:
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


# ---- the means (pure) --------------------------------------------------------------------------------------------------

def test_the_200_day_is_shapes_constant_imported_not_repeated():
    assert averages.AVERAGE_BARS == shape.AVERAGE_BARS == 200 and averages.SHORT_BARS == 50
    assert (averages.WEEK_SHORT, averages.WEEK_LONG) == (10, 40)
    assert "AVERAGE_BARS =" not in inspect.getsource(averages)


def test_daily_means_start_at_the_fiftieth_and_the_two_hundredth_bar():
    dates = _weekdays(END, 260)
    adj = [(d, float(i + 1)) for i, d in enumerate(dates)]          # closes 1, 2, ..., 260
    rows = averages.daily(adj)
    assert [r[0] for r in rows] == dates
    assert all(r[1] is None for r in rows[:49]) and rows[49][1] == 25.5        # the mean of 1..50
    assert all(r[2] is None for r in rows[:199]) and rows[199][2] == 100.5     # the mean of 1..200
    assert rows[198][1] == 174.5                                               # the mean of 150..199
    assert rows[-1][1:] == (235.5, 160.5)                                      # 211..260 and 61..260
    assert averages.daily([]) == []


def test_a_week_is_its_last_close_dated_by_its_last_session():
    # Thursday and Friday of one ISO week, then the Monday that opens the next and its Wednesday (its last so far).
    adj = [("2026-10-22", 10.0), ("2026-10-23", 11.0), ("2026-10-26", 12.0), ("2026-10-28", 13.5)]
    assert averages.week_closes(adj) == [("2026-10-23", 11.0), ("2026-10-28", 13.5)]
    assert averages.weekly(adj) == [("2026-10-23", None, None), ("2026-10-28", None, None)]
    assert averages.weekly([]) == []


def test_weekly_means_start_at_the_tenth_and_the_fortieth_week():
    # 45 weeks of five sessions, Monday 2025-12-29 on: week w closes at w + 1 every session but its last, w + 1.5.
    monday = date(2025, 12, 29)
    adj = []
    for w in range(45):
        for s in range(5):
            adj.append(((monday + timedelta(weeks=w, days=s)).isoformat(), w + (1.5 if s == 4 else 1.0)))
    rows = averages.weekly(adj)
    closes = [w + 1.5 for w in range(45)]
    assert [r[0] for r in rows] == [(monday + timedelta(weeks=w, days=4)).isoformat() for w in range(45)]
    assert all(r[1] is None for r in rows[:9]) and rows[9][1] == 6.0 == sum(closes[:10]) / 10
    assert all(r[2] is None for r in rows[:39]) and rows[39][2] == 21.0 == sum(closes[:40]) / 40
    assert rows[-1][1:] == (sum(closes[35:]) / 10, sum(closes[5:]) / 40) == (41.0, 26.0)


def test_one_cost_per_kind_of_account():
    assert averages.average_cost([]) is None
    assert averages.average_cost([(3.0, 123.45)]) == 123.45                    # one account: its own cost, as stored
    assert averages.average_cost([(1.0, 100.0), (3.0, 120.0)]) == 115.0       # two: weighted by quantity


def test_table_rows_give_both_frames_and_every_distance_against_the_newest_close():
    dates = _weekdays(END, 260)
    adj = [(d, float(i + 1)) for i, d in enumerate(dates)]
    avg_rows, dist_rows = averages.table_rows(adj, END, (END, 300.0, 50.0),
                                              {"brokerage": [(2.0, 208.0)], "roth_ira": [(1.0, 130.0)]})
    daily = [r for r in avg_rows if r[0] == "D"]
    assert [r[1] for r in daily] == dates[49:]                                 # no row before the 50-day has one
    assert daily[0] == ("D", dates[49], 25.5, None) and daily[-1] == ("D", END, 235.5, 160.5)
    weekly = [r for r in avg_rows if r[0] == "W"]
    assert weekly and all(r[2] is not None for r in weekly) and weekly[-1][1] == END
    assert [r[1:] for r in weekly] == [w for w in averages.weekly(adj) if w[1] is not None]
    by_item = {r[0]: r for r in dist_rows}
    assert list(by_item) == ["ma_50", "ma_200", "high_52w", "low_52w", "cost_brokerage", "cost_roth"]
    assert by_item["ma_50"] == ("ma_50", 235.5, 260.0, round(235.5 / 260 - 1, 6), END,
                                "closes, split- and dividend-adjusted")
    assert by_item["ma_200"][1:4] == (160.5, 260.0, round(160.5 / 260 - 1, 6))
    assert by_item["high_52w"] == ("high_52w", 300.0, 260.0, round(300 / 260 - 1, 6), END,
                                   "closes, split-adjusted, dividends in")
    assert by_item["low_52w"][1:4] == (50.0, 260.0, round(50 / 260 - 1, 6))
    assert by_item["cost_brokerage"][1:5] == (208.0, 260.0, -0.2, END)
    assert by_item["cost_roth"][1:4] == (130.0, 260.0, -0.5)


def test_table_rows_with_a_short_history_or_a_held_newest_close():
    dates = _weekdays(END, 20)
    adj = [(d, 50.0 + i) for i, d in enumerate(dates)]
    avg_rows, dist_rows = averages.table_rows(adj, END, (END, 69.0, 50.0), {})
    assert avg_rows == [] and [r[0] for r in dist_rows] == ["high_52w", "low_52w"]
    # The newest close is held: the engine's series ends the day before, and no distance is measured from it.
    avg_rows, dist_rows = averages.table_rows(adj[:-1], END, (END, 68.0, 50.0), {"brokerage": [(1.0, 40.0)]})
    assert dist_rows == []
    assert averages.table_rows([], END, None, {}) == ([], [])


def test_a_close_not_above_zero_has_no_distance():
    adj = [(END, 0.0)]
    assert averages.table_rows(adj, END, (END, 1.0, 0.0), {})[1] == [
        ("high_52w", 1.0, 0.0, None, END, "closes, split-adjusted, dividends in"),
        ("low_52w", 0.0, 0.0, None, END, "closes, split-adjusted, dividends in")]


# ---- the engine step publishes them -----------------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    return C.load_config(tmp_path)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path)
    yield s
    s.close()


def _wavy(n: int = 260) -> list[float]:
    return [round(100 + 0.05 * i + 8 * math.sin(i / 9), 2) for i in range(n)]


def _symbol(store: Store, symbol: str, dates: list[str], closes: list[float], *,
            dividends: dict[str, float] | None = None, splits: dict[str, float] | None = None,
            asset_type: str = "stock") -> None:
    """A followed symbol with final closes in `prices` (what makes the engine score it)."""
    dividends, splits = dividends or {}, splits or {}
    store.upsert_security(symbol, asset_type=asset_type, first_seen="2016-01-01")
    store.write_prices(symbol, [PriceBar(d, c, c, dividends.get(d, 0.0), splits.get(d, 1.0))
                                for d, c in zip(dates, closes)], "tiingo", fetched_at=FETCHED)


def _cover(store: Store, derive_id: str = "r1") -> None:
    store.log_run(derive_id, "derive", "ok", 0, "", NOW_S, NOW_S, "manual")
    store.check_log_run(f"c-{derive_id}", started_at=NOW_S, finished_at="2026-10-30T12:05:00Z",
                        derive_run_id=derive_id, checks_run=8, holds=0, warns=0, error=None)


def _hold(store: Store, symbol: str, date_from: str, date_to: str | None) -> None:
    store.check_record("closes", [Finding("closes", symbol, "close", date_from, date_to, "hold", "a bad close")],
                       NOW_S)


def _averages(store: Store, symbol: str | None = None, frame: str | None = None) -> list[tuple]:
    where, args = [], []
    if symbol:
        where.append("symbol = ?")
        args.append(symbol)
    if frame:
        where.append("frame = ?")
        args.append(frame)
    sql = f"SELECT {', '.join(AVERAGE_COLUMNS)} FROM moving_averages"
    sql += (" WHERE " + " AND ".join(where)) if where else ""
    return [tuple(r) for r in store.query(sql + " ORDER BY symbol, frame, date", args)]


def _distances(store: Store, symbol: str) -> dict[str, dict]:
    return {r["item"]: dict(r) for r in store.query(
        f"SELECT {', '.join(DISTANCE_COLUMNS)} FROM price_distances WHERE symbol = ?", (symbol,))}


def _vs_200d(store: Store, symbol: str) -> dict:
    return dict(store.query("SELECT date, value, status FROM valuation_scores_raw "
                            "WHERE symbol = ? AND metric = 'vs_200d'", (symbol,))[0])


def test_the_views_serve_these_columns_and_their_tables_are_counted(store):
    assert [r[1] for r in store.query("PRAGMA table_info(moving_averages)")] == AVERAGE_COLUMNS
    assert [r[1] for r in store.query("PRAGMA table_info(price_distances)")] == DISTANCE_COLUMNS
    for view in ("moving_averages", "price_distances"):
        assert store.query("SELECT type FROM sqlite_master WHERE name = ?", (view,))[0][0] == "view"
    assert {"moving_averages_raw", "price_distances_raw"} <= set(COUNT_TABLES) <= set(store.counts())


def test_one_200_day_the_distance_from_it_and_vs_200d_agree(store, cfg):
    # A 2-for-1 on bar 100 (the closes before it traded at double) and two dividends: the adjustment is not trivial.
    dates = _weekdays(END, 260)
    closes = _wavy()
    traded = [c * 2 if i < 100 else c for i, c in enumerate(closes)]
    _symbol(store, "AAA", dates, traded, dividends={dates[150]: 0.8, dates[230]: 0.8}, splits={dates[100]: 2.0})
    _cover(store)
    rep = engine.run(store, cfg)
    vs = _vs_200d(store, "AAA")
    ma = _distances(store, "AAA")["ma_200"]
    assert vs["status"] == "ok" and vs["date"] == ma["as_of"] == END
    assert abs(ma["close"] / ma["value"] - 1 - vs["value"]) <= 1e-9
    newest = _averages(store, "AAA", "D")[-1]
    assert newest[2] == END and newest[4] == ma["value"]               # the averages view's 200-day is the same one
    series = [(b[0], b[1]) for b in engine.held_adjusted_bars(store.final_bars("AAA"), store.open_holds("AAA"))]
    avg_rows, dist_rows = averages.table_rows(
        series, END, tuple(store.query("SELECT date, high_52w, low_52w FROM price_range_52w WHERE symbol = 'AAA' "
                                       "ORDER BY date DESC LIMIT 1")[0]), {})
    assert _averages(store, "AAA") == sorted(("AAA", *r) for r in avg_rows)
    assert {r[1] for r in _averages(store, "AAA")} == {"D", "W"}
    assert rep.averages == len(avg_rows) and rep.distances == len(dist_rows) == 4


def test_the_52_week_distances_are_price_range_52ws_newest_row(store, cfg):
    dates = _weekdays(END, 260)
    closes = _wavy()
    traded = [c * 2 if i < 100 else c for i, c in enumerate(closes)]
    _symbol(store, "AAA", dates, traded, dividends={dates[150]: 0.8}, splits={dates[100]: 2.0})
    _cover(store)
    engine.run(store, cfg)
    r = store.query("SELECT date, high_52w, low_52w FROM price_range_52w WHERE symbol = 'AAA' "
                    "ORDER BY date DESC LIMIT 1")[0]
    d = _distances(store, "AAA")
    assert r["date"] == END
    assert (d["high_52w"]["value"], d["low_52w"]["value"]) == (r["high_52w"], r["low_52w"])
    assert d["high_52w"]["basis"] == d["low_52w"]["basis"] == "closes, split-adjusted, dividends in"
    assert d["ma_50"]["basis"] == d["ma_200"]["basis"] == "closes, split- and dividend-adjusted"
    assert d["high_52w"]["distance"] == round(r["high_52w"] / closes[-1] - 1, 6)
    assert d["low_52w"]["distance"] == round(r["low_52w"] / closes[-1] - 1, 6)
    assert {x["as_of"] for x in d.values()} == {END} and {x["close"] for x in d.values()} == {closes[-1]}


def test_a_held_close_is_left_out_of_every_average_as_shape_leaves_it_out(store, cfg):
    dates = _weekdays(END, 260)
    closes = [round(100 + 0.1 * i, 2) for i in range(260)]
    closes[230] = 1000.0                                              # a bad price the checker holds
    _symbol(store, "AAA", dates, closes)
    _hold(store, "AAA", dates[230], dates[230])
    _cover(store)
    engine.run(store, cfg)
    daily = {r[2]: r for r in _averages(store, "AAA", "D")}
    assert dates[230] not in daily and END in daily
    kept = closes[:230] + closes[231:]
    assert daily[END][3:] == (sum(kept[-50:]) / 50, sum(kept[-200:]) / 200)
    assert daily[dates[229]][3] == sum(kept[180:230]) / 50           # the day before the hold: untouched by it
    assert daily[dates[231]][3] == sum(kept[181:231]) / 50           # the day after: 50 kept closes, not 1000
    weekly = _averages(store, "AAA", "W")
    assert all(r[3] < 200 for r in weekly)                             # the 1000 is in no week's close
    vs = _vs_200d(store, "AAA")
    ma = _distances(store, "AAA")["ma_200"]
    assert vs["status"] == "ok" and abs(ma["close"] / ma["value"] - 1 - vs["value"]) <= 1e-9


def test_a_held_newest_close_measures_no_distance_and_the_averages_end_the_day_before(store, cfg):
    dates = _weekdays(END, 260)
    _symbol(store, "AAA", dates, _wavy())
    _cover(store)
    engine.run(store, cfg)
    assert _distances(store, "AAA")
    _hold(store, "AAA", END, None)
    engine.run(store, cfg)
    assert _vs_200d(store, "AAA")["status"] == "held"
    assert _distances(store, "AAA") == {}
    assert _averages(store, "AAA", "D")[-1][2] == dates[-2]


def test_cost_rows_come_only_from_the_fidelity_brokerage_and_roth(store, cfg):
    dates = _weekdays(END, 260)
    closes = _wavy()
    _symbol(store, "AAA", dates, closes)
    _symbol(store, "BBB", dates, closes)
    brokerage = AccountRef(label="Test brokerage", institution="fidelity", account_type="brokerage")
    roth = AccountRef(label="Test retirement", institution="fidelity", account_type="roth_ira")
    trading = AccountRef(label="Test trading", institution="otherbroker", account_type="brokerage")
    store.write_snapshot(Snapshot(END, "test", [
        PositionRow(brokerage, "AAA", "AAA", 4.0, 100.0, 400.0, avg_cost=80.0),
        PositionRow(roth, "AAA", "AAA", 2.0, 100.0, 200.0, avg_cost=90.0),
        PositionRow(trading, "AAA", "AAA", 9.0, 100.0, 900.0, avg_cost=10.0),
        PositionRow(trading, "BBB", "BBB", 5.0, 100.0, 500.0, avg_cost=50.0),
    ], []))
    _cover(store)
    engine.run(store, cfg)
    aaa = _distances(store, "AAA")
    assert (aaa["cost_brokerage"]["value"], aaa["cost_roth"]["value"]) == (80.0, 90.0)
    assert aaa["cost_brokerage"]["distance"] == round(80.0 / closes[-1] - 1, 6)
    assert aaa["cost_roth"]["close"] == closes[-1] and aaa["cost_roth"]["as_of"] == END
    bbb = _distances(store, "BBB")
    assert "ma_200" in bbb and not {"cost_brokerage", "cost_roth"} & set(bbb)   # held only at the other broker


def test_a_rerun_writes_nothing_and_a_skipped_run_keeps_what_it_had(store, cfg):
    dates = _weekdays(END, 260)
    _symbol(store, "AAA", dates, _wavy(), dividends={dates[150]: 0.8})
    acct = AccountRef(label="Test brokerage", institution="fidelity", account_type="brokerage")
    store.write_snapshot(Snapshot(END, "test", [PositionRow(acct, "AAA", "AAA", 4.0, 100.0, 400.0,
                                                            avg_cost=80.0)], []))
    _cover(store)
    rep = engine.run(store, cfg)
    first = (_averages(store), _distances(store, "AAA"))
    assert first[0] and len(first[1]) == 5
    before = store.conn.total_changes
    again = engine.run(store, cfg)
    assert store.conn.total_changes == before and (again.averages, again.distances) == (rep.averages, rep.distances)
    store.log_run("r2", "derive", "ok", 0, "", NOW_S, NOW_S, "manual")      # a derive no check run covers yet
    assert engine.run(store, cfg).skipped and (_averages(store), _distances(store, "AAA")) == first


def test_a_new_listing_has_no_averages_and_a_symbol_no_longer_scored_loses_its_rows(store, cfg):
    _symbol(store, "NEW", _weekdays(END, 20), [50.0 + i for i in range(20)])
    _symbol(store, "AAA", _weekdays(END, 260), _wavy())
    _cover(store)
    rep = engine.run(store, cfg)
    assert rep.skipped is None and _averages(store, "NEW") == []
    assert set(_distances(store, "NEW")) == {"high_52w", "low_52w"}            # its 52-week lines are still drawn
    assert _averages(store, "AAA") and len(_distances(store, "AAA")) == 4
    store.conn.execute("UPDATE securities SET parked_reason = 'delisted' WHERE symbol = 'AAA'")
    store.conn.commit()
    engine.run(store, cfg)
    assert _averages(store, "AAA") == [] and _distances(store, "AAA") == {} and _distances(store, "NEW")


def test_a_changed_or_dropped_row_is_put_right(store):
    rows = [("D", "2026-10-28", 101.0, 99.0), ("D", "2026-10-29", 102.0, 99.5)]
    assert store.replace_moving_averages("AAA", rows) == 2 and store.replace_moving_averages("AAA", rows) == 0
    moved = ("D", "2026-10-29", 102.5, 99.5)
    assert store.replace_moving_averages("AAA", [rows[0], moved]) == 1
    assert store.replace_moving_averages("AAA", [moved]) == 1 and _averages(store) == [("AAA", *moved)]
    dist = ("ma_50", 102.5, 100.0, 0.025, "2026-10-29", "closes, split- and dividend-adjusted")
    assert store.replace_price_distances("AAA", [dist]) == 1 and store.replace_price_distances("AAA", [dist]) == 0
    assert store.replace_price_distances("BBB", [dist]) == 1
    assert store.keep_price_distances(["AAA"]) == 1 and store.keep_moving_averages([]) == 1
    assert _distances(store, "AAA") and _distances(store, "BBB") == {} and _averages(store) == []

"""Support and resistance zones and trend lines (derive/levels.py, migration 0043).

The rule is webull's swing desk's (webull commit 216f44eb, `webull_api/swingdesk/levels.py`), carried here as a copy:
its seven tests are replayed below on the same synthetic WAVE and the same bars (one a day, open = close, high and low
half a point either side), so a level means the same thing on both charts. The one deliberate difference: a trend line
is kept after a close goes through it, with the day it broke. Then the engine step publishes `price_levels` and
`trend_lines` from final `daily_bars`. Every symbol and price here is made up.
"""
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.derive import engine, levels
from financial_data_collector.models import PriceBar
from financial_data_collector.store import COUNT_TABLES, Store

NOW_S = "2026-10-30T12:00:00Z"
FETCHED = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)      # after every bar's close below: all final
END = "2026-10-29"

# Pivot lows at i=10 (close 10) and i=20 (12.2); pivot highs at i=5 (15) and i=15 (15.2); then a run to 22.
WAVE = [10, 11, 12, 13, 14, 15, 14, 13, 12, 11, 10, 11, 12, 13, 14, 15.2, 14.6, 14, 13.4, 12.8, 12.2,
        13, 14, 15, 16, 17, 18, 19, 20, 21, 22]

LEVEL_COLUMNS = ["symbol", "frame", "kind", "rank", "low", "high", "touches", "close", "distance", "as_of"]
LINE_COLUMNS = ["symbol", "frame", "direction", "from_date", "from_price", "to_date", "to_price", "now_value",
                "broke_on", "as_of"]


def bars(closes, spread=0.5, start=date(2020, 1, 1)):
    """webull's `tests/swingdesk/helpers.py` bars as this module's tuples: (date, open, high, low, close), one a
    calendar day from `start`, open = close, high and low `spread` either side."""
    return [((start + timedelta(days=i)).isoformat(), c, c + spread, c - spread, c) for i, c in enumerate(closes)]


# ---- webull's seven tests, replayed ----------------------------------------------------------------------------------

def test_pivots_are_the_extreme_of_five_sessions_each_side():
    highs, lows = levels.pivots(bars(WAVE))
    assert [i for i, _ in highs] == [5, 15] and [i for i, _ in lows] == [10, 20]
    assert highs[1][1] == 15.7 and lows[1][1] == 11.7                     # the bar's high / low, not its close


def test_zones_merge_within_half_an_atr_and_keep_the_nearest_two_each_side():
    z = levels.zones(bars(WAVE), close=22.0, atr=1.0)
    assert z == [{"low": 15.5, "high": 15.7, "touches": 2, "kind": "support"},
                 {"low": 11.7, "high": 11.7, "touches": 1, "kind": "support"}]


def test_a_zone_above_the_close_is_resistance():
    z = levels.zones(bars(WAVE), close=13.0, atr=1.0)
    assert {"low": 15.5, "high": 15.7, "touches": 2, "kind": "resistance"} in z


def test_up_trend_line_through_the_last_two_higher_lows():
    t = levels.trend(bars(WAVE), "up")
    assert t["from_price"] == 9.5 and t["to_price"] == 11.7
    assert abs(t["now"] - (9.5 + 0.22 * 20)) < 1e-9
    assert t["from_date"] < t["to_date"] and (t["from_date"], t["to_date"]) == ("2020-01-11", "2020-01-21")
    assert t["broke_on"] is None


def test_a_line_a_close_goes_through_is_kept_with_the_day_it_broke():
    # webull returns None here; the collector keeps the line and says when it broke (spec 6.5)
    b = bars(WAVE + [21, 18, 15, 12])
    t = levels.trend(b, "up")
    assert t is not None
    assert (t["from_price"], t["to_price"]) == (9.5, 11.7) and abs(t["now"] - (9.5 + 0.22 * 24)) < 1e-9
    line = [9.5 + 0.22 * (j - 10) for j in range(len(b))]
    first_under = next(j for j in range(11, len(b)) if b[j][4] < line[j])
    assert first_under == 34 and t["broke_on"] == b[34][0] == "2020-02-04"   # 15 at bar 33 is still above it


def test_down_trend_line_through_the_last_two_lower_highs():
    t = levels.trend(bars([40 - c for c in WAVE]), "down")
    assert (t["from_price"], t["to_price"]) == (30.5, 28.3)
    assert abs(t["now"] - (30.5 - 0.22 * 20)) < 1e-9 and t["broke_on"] is None


def test_no_trend_line_when_the_pivots_are_too_old():
    assert levels.trend(bars(WAVE), "up", within=15) is None              # the first pivot is 20 sessions back


# ---- the rest of the rule ----------------------------------------------------------------------------------------------

def test_the_constants_are_the_swing_desks():
    assert (levels.K, levels.WITHIN, levels.WINDOW, levels.MERGE_ATRS, levels.KEEP, levels.ATR_BARS) == \
        (5, 120, 260, 0.5, 2, 14)


def test_no_line_on_the_wrong_slope_or_with_fewer_than_two_pivots():
    assert levels.trend(bars(WAVE), "down") is None                       # WAVE's pivot highs rise: no down line
    assert levels.trend(bars([40 - c for c in WAVE]), "up") is None       # and its mirror's lows fall
    assert levels.trend(bars(WAVE[:16]), "up") is None                    # one pivot low (bar 10) only
    with pytest.raises(ValueError):
        levels.trend(bars(WAVE), "long")


def test_atr_is_the_mean_of_the_last_n_true_ranges():
    b = [("2026-11-09", 9.0, 10.0, 8.0, 9.0),      # bar 0: high - low = 2
         ("2026-11-10", 10.5, 12.0, 10.5, 11.0),   # max(1.5, |12 - 9|, |10.5 - 9|) = 3
         ("2026-11-11", 11.0, 11.0, 9.0, 9.5),     # max(2, |11 - 11|, |9 - 11|) = 2
         ("2026-11-12", 8.5, 9.0, 7.0, 8.0)]       # a gap down: max(2, |9 - 9.5|, |7 - 9.5|) = 2.5
    assert levels.atr(b, 4) == pytest.approx((2 + 3 + 2 + 2.5) / 4)
    assert levels.atr(b, 3) == pytest.approx((3 + 2 + 2.5) / 3)
    assert levels.atr(b[:1], 1) == 2.0
    assert levels.atr(b, 5) is None and levels.atr(b) is None            # 14 true ranges are needed by default


def test_weeks_fold_iso_weeks_across_a_monday_and_a_new_year():
    b = [("2026-11-12", 10.0, 11.0, 9.5, 10.5),    # Thursday
         ("2026-11-13", 10.5, 12.0, 10.0, 11.5),   # Friday
         ("2026-11-16", 11.5, 11.8, 8.0, 9.0),     # Monday: a new ISO week
         ("2026-11-17", 9.0, 10.0, 8.5, 9.5),
         ("2026-12-31", 20.0, 21.0, 19.0, 20.5),   # Thursday of 2026-W53
         ("2027-01-01", 20.5, 22.0, 20.0, 21.0),   # Friday: the same ISO week, another calendar year
         ("2027-01-04", 21.0, 21.5, 18.0, 19.0)]   # Monday: 2027-W01
    assert levels.weeks(b) == [("2026-11-13", 10.0, 12.0, 9.5, 11.5),
                               ("2026-11-17", 11.5, 11.8, 8.0, 9.5),
                               ("2027-01-01", 20.0, 22.0, 19.0, 21.0),
                               ("2027-01-04", 21.0, 21.5, 18.0, 19.0)]
    assert levels.weeks([]) == []


def test_build_runs_the_rule_on_days_and_on_weeks():
    b = bars(WAVE)
    built = levels.build(b)
    zones, lines = built["D"]
    assert zones == levels.zones(b, close=22.0, atr=levels.atr(b))
    assert lines == [levels.trend(b, "up"), None]
    assert built["W"] == ([], [None, None])                               # five weeks: no 14-week ATR, no pivot


def test_table_rows_rank_each_side_from_the_close_with_its_distance():
    b = bars(WAVE + [21, 18, 15, 12])                                       # the last close is 12
    zone_rows, line_rows = levels.table_rows(b)
    as_of = "2020-02-04"
    # one zone above (bar 30's high has no five bars after it, so it is no pivot), two below
    assert zone_rows == [
        ("D", "resistance", 1, 15.5, 15.7, 2, 12.0, round(15.5 / 12 - 1, 6), as_of),   # the nearest edge: its low
        ("D", "support", 1, 11.7, 11.7, 1, 12.0, round(11.7 / 12 - 1, 6), as_of),      # the nearest edge: its high
        ("D", "support", 2, 9.5, 9.5, 1, 12.0, round(9.5 / 12 - 1, 6), as_of)]
    up = levels.trend(b, "up")
    assert line_rows == [("D", "up", "2020-01-11", 9.5, "2020-01-21", 11.7, up["now"], "2020-02-04", as_of)]
    assert levels.table_rows([]) == ([], [])


def test_a_zone_the_close_lies_inside_is_no_distance_away():
    """A zone's side is decided by its middle and its distance by its nearest edge, so a zone straddling the close
    would read a resistance below the close (or a support above it): inside the zone, low <= close <= high, the
    distance is 0."""
    def rows(last):
        return levels.table_rows(bars(WAVE + [21, 18, last]))[0]     # the zone 15.5..15.7, two touches
    as_of = "2020-02-03"
    # Under its middle (15.6): resistance, its low under the close, which was -0.001289.
    assert rows(15.52)[0] == ("D", "resistance", 1, 15.5, 15.7, 2, 15.52, 0.0, as_of)
    # Over its middle: support, its high over the close, which was +0.001276.
    assert rows(15.68)[0] == ("D", "support", 1, 15.5, 15.7, 2, 15.68, 0.0, as_of)
    assert rows(15.5)[0][7] == 0.0 and rows(15.7)[0][7] == 0.0                # on an edge: inside
    # Just outside it, the nearest edge over the close as before; the other zones are unchanged.
    assert rows(15.4)[0] == ("D", "resistance", 1, 15.5, 15.7, 2, 15.4, round(15.5 / 15.4 - 1, 6), as_of)
    assert rows(15.52)[1] == ("D", "support", 1, 11.7, 11.7, 1, 15.52, round(11.7 / 15.52 - 1, 6), as_of)


@pytest.mark.parametrize("n", range(0, 26))
def test_a_short_history_never_raises(n):
    zone_rows, line_rows = levels.table_rows(bars(WAVE[:n]))
    if n < 2 * levels.K + 1:                                                # no bar has five on each side
        assert (zone_rows, line_rows) == ([], [])


# ---- the engine step publishes them ------------------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    return C.load_config(tmp_path)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path)
    yield s
    s.close()


def _weekdays(end: str, n: int) -> list[str]:
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def _swing(n: int = 690) -> list[float]:
    """n closes swinging 20 points over 100 sessions (20 weeks) on a slow climb, then a five-day drop to 90: zones
    on days and on weeks, an up line on each frame (the drop breaks both) and a down line on days (broken days after
    its first pivot: the top is rounder than the line is steep)."""
    return [round(100 + 0.05 * i + 20 * math.sin(2 * math.pi * i / 100) + (i * 37 % 7) / 10, 2)
            for i in range(n)] + [104, 100, 96, 92, 90]


def _symbol(store: Store, symbol: str, dates: list[str], closes: list[float], *,
            splits: dict[str, float] | None = None, asset_type: str = "stock") -> None:
    """A followed symbol with final closes in `prices` (what makes the engine score it) and the same days as
    split-adjusted bars in `daily_bars` (open = close, high and low half a point either side)."""
    splits = splits or {}
    store.upsert_security(symbol, asset_type=asset_type, first_seen="2016-01-01")
    store.write_prices(symbol, [PriceBar(d, c, c, 0.0, splits.get(d, 1.0)) for d, c in zip(dates, closes)],
                       "tiingo", fetched_at=FETCHED)
    store.write_daily_bars(symbol, [(d, c, c + 0.5, c - 0.5, c, 1000.0, c, 10) for d, c in zip(dates, closes)],
                           "alpaca", FETCHED)


def _cover(store: Store, derive_id: str = "r1") -> None:
    store.log_run(derive_id, "derive", "ok", 0, "", NOW_S, NOW_S, "manual")
    store.check_log_run(f"c-{derive_id}", started_at=NOW_S, finished_at="2026-10-30T12:05:00Z",
                        derive_run_id=derive_id, checks_run=8, holds=0, warns=0, error=None)


def _levels(store: Store, symbol: str | None = None) -> list[tuple]:
    where, args = ("WHERE symbol = ?", (symbol,)) if symbol else ("", ())
    return [tuple(r) for r in store.query(
        f"SELECT {', '.join(LEVEL_COLUMNS)} FROM price_levels {where} ORDER BY symbol, frame, kind, rank", args)]


def _lines(store: Store, symbol: str | None = None) -> list[tuple]:
    where, args = ("WHERE symbol = ?", (symbol,)) if symbol else ("", ())
    return [tuple(r) for r in store.query(
        f"SELECT {', '.join(LINE_COLUMNS)} FROM trend_lines {where} ORDER BY symbol, frame, direction", args)]


def test_the_views_serve_these_columns_and_their_tables_are_counted(store):
    assert [r[1] for r in store.query("PRAGMA table_info(price_levels)")] == LEVEL_COLUMNS
    assert [r[1] for r in store.query("PRAGMA table_info(trend_lines)")] == LINE_COLUMNS
    for view in ("price_levels", "trend_lines"):
        assert store.query("SELECT type FROM sqlite_master WHERE name = ?", (view,))[0][0] == "view"
    assert {"price_levels_raw", "trend_lines_raw"} <= set(COUNT_TABLES) <= set(store.counts())


def test_daily_bars_final_reads_only_final_bars_in_order(store):
    store.write_daily_bars("AAA", [("2026-10-28", 1, 2, 0.5, 1.5, 9, None, None),
                                   ("2026-10-27", 1, 3, 0.5, 2.5, 9, None, None)], "alpaca", FETCHED)
    store.write_daily_bars("AAA", [("2026-10-30", 1, 2, 0.5, 1.5, 9, None, None)], "alpaca",
                           datetime(2026, 10, 30, 15, 0, tzinfo=timezone.utc))    # 11:00 New York: not final
    assert store.daily_bars_final("AAA") == [("2026-10-27", 1.0, 3.0, 0.5, 2.5), ("2026-10-28", 1.0, 2.0, 0.5, 1.5)]


def test_the_engine_fills_both_views_on_both_frames_and_a_rerun_writes_nothing(store, cfg):
    _symbol(store, "AAA", _weekdays(END, len(_swing())), _swing())
    _cover(store)
    rep = engine.run(store, cfg)
    zone_rows, line_rows = levels.table_rows(store.daily_bars_final("AAA"))
    assert _levels(store, "AAA") == sorted(("AAA", *r) for r in zone_rows)
    assert _lines(store, "AAA") == sorted(("AAA", *r) for r in line_rows)
    assert {r[1] for r in _levels(store)} == {"D", "W"}
    assert {r[1:3] for r in _lines(store)} == {("D", "up"), ("D", "down"), ("W", "up")}
    assert all(r[8] and r[8] > r[3] for r in _lines(store))               # each broken, after its first pivot
    assert {r[7] for r in _levels(store)} == {90.0}                       # the last final close
    assert {r[9] for r in _levels(store)} == {r[9] for r in _lines(store)} == {END}    # as of the last final bar
    assert rep.levels == len(zone_rows) + len(line_rows) > 0
    before = store.conn.total_changes
    again = engine.run(store, cfg)
    assert store.conn.total_changes == before and again.levels == rep.levels
    assert store.replace_price_levels("AAA", zone_rows) == 0 and store.replace_trend_lines("AAA", line_rows) == 0


def test_a_split_restated_by_the_bars_step_gives_zones_on_the_post_split_scale(store, cfg):
    # The traded prices doubled the WAVE before a 2-for-1 on bar 25; Alpaca restates the history on today's basis
    # (the bars step re-reads the symbol whole and writes it again), and `prices` records the split's factor. The
    # zones come out of the restated bars as they stand: never divided by the factor a second time.
    dates = _weekdays(END, len(WAVE))
    traded = [c * 2 if i < 25 else c for i, c in enumerate(WAVE)]
    _symbol(store, "AAA", dates, traded, splits={dates[25]: 2.0})
    store.write_daily_bars("AAA", [(d, c, c + 0.5, c - 0.5, c, 1000.0, c, 10) for d, c in zip(dates, WAVE)],
                           "alpaca", FETCHED)                                  # the restated history
    _cover(store)
    engine.run(store, cfg)
    assert [r[2:7] for r in _levels(store, "AAA")] == [("support", 1, 15.5, 15.7, 2), ("support", 2, 11.7, 11.7, 1)]
    assert _lines(store, "AAA")[0][2:7] == ("up", dates[10], 9.5, dates[20], 11.7)


def test_a_new_listings_twenty_bars_give_no_levels_and_no_error(store, cfg):
    dates = _weekdays(END, 20)
    _symbol(store, "NEW", dates, [50 + i for i in range(20)])              # a steady climb since listing
    _symbol(store, "AAA", _weekdays(END, len(_swing())), _swing())
    _cover(store)
    rep = engine.run(store, cfg)
    assert _levels(store, "NEW") == [] and _lines(store, "NEW") == [] and rep.skipped is None
    assert len(store.query("SELECT 1 FROM price_range_52w WHERE symbol = 'NEW'")) == 20   # its other figures built
    assert _levels(store, "AAA") and _lines(store, "AAA")


def test_a_symbol_with_no_daily_bars_or_no_longer_scored_has_no_levels(store, cfg):
    dates = _weekdays(END, len(_swing()))
    _symbol(store, "AAA", dates, _swing())
    _symbol(store, "BBB", dates, _swing())
    store.upsert_security("FFF", asset_type="mutual_fund", first_seen="2016-01-01")      # no exchange bars
    store.write_prices("FFF", [PriceBar(d, 10.0, 10.0, 0.0, 1.0) for d in dates[-30:]], "tiingo",
                       fetched_at=FETCHED)
    _cover(store)
    engine.run(store, cfg)
    assert {r[0] for r in _levels(store)} == {r[0] for r in _lines(store)} == {"AAA", "BBB"}
    store.conn.execute("UPDATE securities SET parked_reason = 'delisted' WHERE symbol = 'BBB'")
    store.conn.commit()
    engine.run(store, cfg)
    assert {r[0] for r in _levels(store)} == {r[0] for r in _lines(store)} == {"AAA"}


def test_a_skipped_run_keeps_the_levels_it_had(store, cfg):
    _symbol(store, "AAA", _weekdays(END, len(_swing())), _swing())
    _cover(store)
    engine.run(store, cfg)
    first = (_levels(store), _lines(store))
    store.log_run("r2", "derive", "ok", 0, "", NOW_S, NOW_S, "manual")      # a derive no check run covers yet
    assert engine.run(store, cfg).skipped and (_levels(store), _lines(store)) == first and first[0]


def test_a_changed_or_dropped_level_is_put_right(store):
    rows = [("D", "support", 1, 15.5, 15.7, 2, 22.0, -0.286364, "2026-10-29"),
            ("D", "support", 2, 11.7, 11.7, 1, 22.0, -0.468182, "2026-10-29")]
    assert store.replace_price_levels("AAA", rows) == 2
    assert store.replace_price_levels("BBB", rows[:1]) == 1
    moved = ("D", "support", 1, 15.4, 15.7, 3, 22.0, -0.286364, "2026-10-29")
    assert store.replace_price_levels("AAA", [moved]) == 2                  # one rewritten, one deleted
    assert _levels(store) == [("AAA", *moved), ("BBB", *rows[0])]
    line = ("W", "up", "2026-06-01", 80.0, "2026-09-01", 90.0, 95.5, None, "2026-10-29")
    assert store.replace_trend_lines("AAA", [line]) == 1 and store.replace_trend_lines("AAA", [line]) == 0
    assert store.replace_trend_lines("AAA", []) == 1 and _lines(store) == []
    assert store.keep_price_levels(["AAA"]) == 1 and _levels(store) == [("AAA", *moved)]

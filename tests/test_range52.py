"""The 52-week range of every final day (derive/range52.py, migration 0041): `series` is `range_52w` for each of a
symbol's days, the engine step publishes it as price_range_52w, and a row already right is never rewritten."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import checkpoints, engine, range52
from financial_data_collector.models import PriceBar
from financial_data_collector.store import Store

NOW_S = "2026-10-30T12:00:00Z"
FETCHED = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)      # after every bar's close: all final
END = "2026-10-29"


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


def _wavy(n: int, splits: dict[int, float]) -> list[tuple]:
    """n weekday bars ending END whose closes climb and fall over a stretch longer than a year with a jitter on top
    (so a year's high and low keep leaving its window, and closes repeat), with `splits` {index: factor} on their
    ex-dates: (date, close, dividend, split_factor)."""
    dates = _weekdays(END, n)
    return [(d, 50.0 + abs(i % 400 - 200) / 2 + (i * 37 % 17) + (i * i % 13) / 4, 0.0, splits.get(i, 1.0))
            for i, d in enumerate(dates)]


def _each_day(bars: list[tuple], held=()) -> list[tuple]:
    return [(b[0], *range52.range_52w(bars, b[0], held)) for b in bars]


def _bars(store: Store, symbol: str, bars: list[tuple], asset_type: str = "stock") -> None:
    store.upsert_security(symbol, asset_type=asset_type, first_seen="2025-01-01")
    store.write_prices(symbol, [PriceBar(d, c, c, div, split) for d, c, div, split in bars], "tiingo",
                       fetched_at=FETCHED)


def _cover(store: Store, derive_id: str = "r1") -> None:
    store.log_run(derive_id, "derive", "ok", 0, "", NOW_S, NOW_S, "manual")
    store.check_log_run(f"c-{derive_id}", started_at=NOW_S, finished_at="2026-10-30T12:05:00Z",
                        derive_run_id=derive_id, checks_run=8, holds=0, warns=0, error=None)


def _hold(store: Store, check: str, symbol: str, field: str, date_from: str, date_to: str | None) -> None:
    store.check_record(check, [Finding(check, symbol, field, date_from, date_to, "hold", "held for a test")], NOW_S)


def _view(store: Store, symbol: str | None = None) -> list[tuple]:
    where, args = ("WHERE symbol = ?", (symbol,)) if symbol else ("", ())
    return [tuple(r) for r in store.query(
        f"SELECT symbol, date, high_52w, low_52w FROM price_range_52w {where} ORDER BY symbol, date", args)]


# ---- the series (pure) ----------------------------------------------------------------------------------------------

def test_the_checkpoints_range_is_this_modules():
    assert checkpoints.range_52w is range52.range_52w and checkpoints.RANGE_DAYS == range52.RANGE_DAYS == 365


def test_the_series_is_the_days_range_on_every_day():
    bars = _wavy(700, {})
    assert range52.series(bars) == _each_day(bars)
    assert len({(h, l) for _, h, l in range52.series(bars)}) > 20           # and the range moves: a real comparison


def test_the_series_takes_a_split_inside_the_year_out_as_the_days_range_does():
    # a 2-for-1, a 3-for-2 and a 1-for-10 reverse split, the last two inside one year of each other
    bars = _wavy(700, {150: 2.0, 400: 1.5, 520: 0.1})
    got = range52.series(bars)
    assert got == _each_day(bars)
    # the day before the first split the range is on the old basis; on its ex-date every older close is halved
    before, on = got[149], got[150]
    assert on[1] <= before[1] / 2 + bars[150][1] and on[2] <= before[2]


def test_the_series_leaves_a_held_close_out_and_keeps_its_split():
    bars = _wavy(700, {150: 2.0, 400: 1.5})
    top = max(range(300, 330), key=lambda i: bars[i][1])                    # a high of its stretch, then held
    held = {bars[150][0], bars[top][0], bars[699][0], *(b[0] for b in bars[600:640])}
    got = range52.series(bars, held)
    assert got == _each_day(bars, held)
    assert got != range52.series(bars) and len(got) == len(bars)            # a held day keeps its row


def test_a_split_right_after_the_years_oldest_close_still_rebases_it():
    bars = [("2025-10-29", 400.0, 0.0, 1.0), ("2025-10-30", 100.0, 0.0, 4.0), ("2026-10-29", 90.0, 0.0, 1.0),
            ("2026-10-30", 95.0, 0.0, 1.0)]
    assert range52.series(bars) == [("2025-10-29", 400.0, 400.0), ("2025-10-30", 100.0, 100.0),
                                    ("2026-10-29", 100.0, 90.0),          # the 400 is 100 on the day's basis
                                    ("2026-10-30", 100.0, 90.0)]          # the split's bar is the oldest: no rebasing
    assert range52.series(bars) == _each_day(bars)


def test_a_day_with_no_close_left_has_no_range():
    bars = [("2026-10-28", 100.0, 0.0, 1.0), ("2026-10-29", 90.0, 0.0, 1.0)]
    assert range52.series(bars, {"2026-10-28"}) == [("2026-10-28", None, None), ("2026-10-29", 90.0, 90.0)]
    assert range52.series([]) == []


def test_a_close_exactly_a_year_back_is_inside_and_a_day_older_is_not():
    bars = [("2025-10-28", 300.0, 0.0, 1.0), ("2025-10-29", 80.0, 0.0, 1.0), ("2026-10-28", 100.0, 0.0, 1.0),
            ("2026-10-29", 90.0, 0.0, 1.0)]
    assert range52.series(bars)[-2:] == [("2026-10-28", 300.0, 80.0), ("2026-10-29", 100.0, 80.0)]


# ---- the engine step publishes it -----------------------------------------------------------------------------------

def test_the_engine_publishes_every_final_day_of_each_scored_symbol(store, cfg):
    bars = _wavy(300, {200: 4.0})
    _bars(store, "AAA", bars)
    _bars(store, "BBB", bars[-3:])
    _bars(store, "SPY", bars[-5:], asset_type="etf")
    store.mark_benchmarks(["SPY"])                                          # only a benchmark: not scored, no range
    _cover(store)
    rep = engine.run(store, cfg)
    assert _view(store, "AAA") == [("AAA", *r) for r in _each_day(bars)]
    assert [r[1] for r in _view(store, "BBB")] == [b[0] for b in bars[-3:]]
    assert _view(store, "SPY") == [] and rep.ranges == 303


def test_a_held_close_is_in_no_range_the_engine_publishes(store, cfg):
    bars = _wavy(300, {200: 4.0})
    _bars(store, "AAA", bars)
    top = max(range(210, 300), key=lambda i: bars[i][1])
    _hold(store, "impossible", "AAA", "*", bars[200][0], bars[200][0])      # the ex-date's close, a '*' price hold
    _hold(store, "closes", "AAA", "close", bars[top][0], bars[top][0])      # a high since the split
    _hold(store, "fresh", "AAA", "*", bars[0][0], None)                     # about statements: prices are left alone
    _cover(store)
    engine.run(store, cfg)
    held = {bars[200][0], bars[top][0]}
    assert _view(store, "AAA") == [("AAA", *r) for r in _each_day(bars, held)]
    assert _view(store, "AAA") != [("AAA", *r) for r in _each_day(bars)]
    # what a checkpoint of any of those days would keep, read the way derive/checkpoints.py reads it
    final, holds = store.final_bars("AAA"), store.open_holds("AAA")
    dropped = {b[0] for b in final} - {b[0] for b in engine.held_bars(final, holds)}
    assert dropped == held
    assert _view(store, "AAA") == [("AAA", b[0], *checkpoints.range_52w(final, b[0], dropped)) for b in final]


def test_a_second_run_rewrites_no_range_and_a_new_close_adds_one_row(store, cfg):
    bars = _wavy(300, {200: 4.0})
    _bars(store, "AAA", bars[:-1])
    _cover(store)
    engine.run(store, cfg)
    first = _view(store)
    changes = store.replace_range_52w("AAA", range52.series(bars[:-1]))     # as the run just did: nothing to write
    assert changes == 0 and _view(store) == first
    before = store.conn.total_changes
    engine.run(store, cfg)
    assert store.conn.total_changes == before and _view(store) == first      # nothing rewritten, scores included
    assert store.replace_range_52w("AAA", range52.series(bars)) == 1         # the new day's row and no other
    assert _view(store) == first + [("AAA", *range52.series(bars)[-1])]


def test_a_changed_or_dropped_day_is_put_right(store):
    rows = [("2026-10-27", 110.0, 90.0), ("2026-10-28", 110.0, 90.0), ("2026-10-29", 110.0, 85.0)]
    assert store.replace_range_52w("AAA", rows) == 3
    assert store.replace_range_52w("BBB", rows[:1]) == 1
    # a close restated and a bar gone: one row rewritten, one deleted, the other name's untouched
    assert store.replace_range_52w("AAA", [rows[0], ("2026-10-28", 110.0, None)]) == 2
    assert _view(store) == [("AAA", "2026-10-27", 110.0, 90.0), ("AAA", "2026-10-28", 110.0, None),
                            ("BBB", "2026-10-27", 110.0, 90.0)]


def test_a_symbol_no_longer_scored_loses_its_ranges(store, cfg):
    bars = _wavy(30, {})
    _bars(store, "AAA", bars)
    _bars(store, "BBB", bars)
    _cover(store)
    engine.run(store, cfg)
    assert {r[0] for r in _view(store)} == {"AAA", "BBB"}
    store.conn.execute("UPDATE securities SET parked_reason = 'delisted' WHERE symbol = 'BBB'")
    store.conn.commit()
    engine.run(store, cfg)
    assert {r[0] for r in _view(store)} == {"AAA"}


def test_a_skipped_run_keeps_the_ranges_it_had(store, cfg):
    _bars(store, "AAA", _wavy(30, {}))
    _cover(store)
    engine.run(store, cfg)
    first = _view(store)
    store.log_run("r2", "derive", "ok", 0, "", NOW_S, NOW_S, "manual")      # a derive no check run covers yet
    assert engine.run(store, cfg).skipped and _view(store) == first and len(first) == 30


def test_a_checkpoint_keeps_the_range_the_view_serves_for_its_day(store, cfg, tmp_path):
    import dataclasses
    import json
    bars = _wavy(300, {200: 4.0})
    _bars(store, "MSFT", bars)
    top = max(range(210, 300), key=lambda i: bars[i][1])
    _hold(store, "closes", "MSFT", "close", bars[top][0], bars[top][0])     # a held high: in neither one's range
    _cover(store)
    engine.run(store, cfg)
    content = tmp_path / "investing"
    (content / "journal").mkdir(parents=True)
    cfg = dataclasses.replace(cfg, investing_dir=content)
    start = datetime(2026, 10, 26, 14, 0, tzinfo=timezone.utc)
    checkpoints.run(store, cfg, now=start)                                  # the day checkpoints begin: no event yet
    days = [b[0] for b in bars if b[0] >= "2026-10-26"]                     # four sessions, each with a call
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": day, "ticker": "MSFT", "call": "pass", "band": "usual", "reason": "INVENTED", "moat": 2,
         "predictability": 3, "seen_summary": False}) + "\n" for day in days), encoding="utf-8")
    assert checkpoints.run(store, cfg, now=datetime(2026, 10, 30, 14, 0, tzinfo=timezone.utc)).new == len(days) == 4
    kept = [tuple(r) for r in store.query(
        "SELECT symbol, event_date, high_52w, low_52w FROM checkpoints ORDER BY event_date")]
    assert kept == [r for r in _view(store, "MSFT") if r[1] in days]
    assert kept[0][2] < max(b[1] for b in bars[201:])                       # the held high is not the year's high

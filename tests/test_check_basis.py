"""The checker judges closes on their traded basis (check/basis.py), as derive does (derive/adjust.traded_closes).

A yfinance close is split-adjusted as of its fetch: a row fetched after a split already has it taken out, a row fetched
before it has not. A history that mixes the two steps by the split factor on a day with no split, and the `impossible`
check held that step as a one-day move. The checker now reads every close back on its traded basis first, with its
own copy of the rule (it imports nothing it checks); the copy is held here to derive's answers on the same bars.
Every symbol, date and price here is made up.
"""
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import check, config as C
from financial_data_collector.check import CheckContext, basis, offline
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive.adjust import traded_closes
from financial_data_collector.models import AccountRef, PositionRow, PriceBar, Snapshot
from financial_data_collector.store import Store

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
AFTER = "2026-10-31T01:03:45Z"                     # 10-30 21:03 in New York: after every split below
DAYS = ["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23",
        "2026-10-26", "2026-10-27", "2026-10-28", "2026-10-29", "2026-10-30"]       # weekdays; day 6 is 10-26


def _utc(day: str, hour: int, minute: int = 0) -> datetime:
    y, m, d = map(int, day.split("-"))
    return datetime(y, m, d, hour, minute, tzinfo=timezone.utc)


# ---- the copy gives derive's answers ------------------------------------------------------------------------------------

def _derive_bars(closes, fetched, *, splits=None, sources=None):
    """derive's shape: (date, close, dividend, split_factor, source, fetched_at); `fetched` one stamp or one per bar."""
    splits, n = splits or {}, len(closes)
    fetched = fetched if isinstance(fetched, list) else [fetched] * n
    sources = sources or ["yfinance"] * n
    return [(d, c, 0.0, splits.get(d, 1.0), s, f) for d, c, s, f in zip(DAYS, closes, sources, fetched)]


def _checker_bars(bars):
    """The same bars in the checker's shape: (date, close, split_factor, source, fetched_at)."""
    return [(d, c, f, s, at) for d, c, _, f, s, at in bars]


CASES = {
    "fetched after a split": (_derive_bars([10.0] * 10, AFTER, splits={DAYS[5]: 2.0}), None),
    "fetched before it": (_derive_bars([20.0] * 5 + [10.0] * 5, [f"{d}T22:00:00Z" for d in DAYS],
                                       splits={DAYS[5]: 2.0}), None),
    "tiingo": (_derive_bars([20.0] * 5 + [10.0] * 5, AFTER, splits={DAYS[5]: 2.0}, sources=["tiingo"] * 10), None),
    "two splits": (_derive_bars([10.0] * 10, AFTER, splits={DAYS[3]: 2.0, DAYS[7]: 3.0}), None),
    "between two splits": (_derive_bars([10.0] * 10, [f"{DAYS[5]}T22:00:00Z"] + [AFTER] * 9,
                                        splits={DAYS[3]: 2.0, DAYS[7]: 3.0}), None),
    "split on the fetch day": (_derive_bars([10.0] * 10, f"{DAYS[-1]}T22:17:22Z", splits={DAYS[-1]: 8.0}), None),
    "the day before it": (_derive_bars([10.0] * 10, f"{DAYS[-2]}T22:17:22Z", splits={DAYS[-1]: 8.0}), None),
    "new york's day, not utc's": (_derive_bars([10.0] * 10, f"{DAYS[-1]}T01:30:00Z", splits={DAYS[-1]: 8.0}), None),
    "no fetch time": (_derive_bars([10.0] * 10, None, splits={DAYS[5]: 2.0}), None),
    "a time that cannot be read": (_derive_bars([10.0] * 10, "not a time", splits={DAYS[5]: 2.0}), None),
    "a time with no zone": (_derive_bars([10.0] * 10, "2026-10-26T23:30:00", splits={DAYS[5]: 2.0}), None),
    "mixed sources": (_derive_bars([20.0] * 3 + [10.0] * 7, AFTER, splits={DAYS[5]: 2.0},
                                   sources=["tiingo"] * 3 + ["yfinance"] * 7), None),
    "a zero, none or reverse factor": (_derive_bars([10.0] * 10, AFTER, splits={DAYS[2]: 0.0, DAYS[4]: None,
                                                                              DAYS[6]: 0.25}), None),
    "splits given that no bar carries": (_derive_bars([100.0] * 5, f"{DAYS[5]}T15:00:00Z"), [(DAYS[5], 2.0)]),
    "splits given, none real": (_derive_bars([100.0] * 5, AFTER), [(DAYS[5], 1.0), (DAYS[6], 0.0)]),
    "no bars": ([], [(DAYS[5], 2.0)]),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_checkers_copy_gives_derives_closes_on_the_same_bars(name):
    bars, given = CASES[name]
    splits = given if given is not None else [(b[0], b[3]) for b in bars]      # unfiltered: both filter
    want = [b[1] for b in traded_closes(bars, splits)]
    got = basis.traded(_checker_bars(bars), splits)
    assert [b[1] for b in got] == want
    assert [b[:1] + b[2:] for b in got] == [b[:1] + b[2:] for b in _checker_bars(bars)]     # nothing else moved


def test_a_split_list_read_by_the_checker_is_the_one_derive_reads(tmp_path):
    s = Store.open(tmp_path / "w.db")
    s.write_prices("ABC", [PriceBar(d, 10.0, 10.0, 0.0, f) for d, f in zip(DAYS[:5], (1.0, 2.0, 1.0, 0.0, 1.0))],
                   "yfinance", fetched_at=_utc(DAYS[6], 22))
    s.write_prices("ABC", [PriceBar(DAYS[5], 10.0, 10.0, 0.0, 3.0)], "yfinance", fetched_at=_utc(DAYS[5], 15))
    assert s.check_splits("ABC") == s.splits_of("ABC") == [(DAYS[1], 2.0), (DAYS[5], 3.0)]   # the non-final one too
    assert s.check_splits("NONE") == []
    s.close()


def test_the_checker_reads_its_bars_with_source_and_fetch_time(tmp_path):
    s = Store.open(tmp_path / "w.db")
    s.write_prices("ABC", [PriceBar(DAYS[0], 10.0, 10.0)], "tiingo")
    s.write_prices("ABC", [PriceBar(DAYS[1], 11.0, 11.0, 0.0, 2.0)], "yfinance", fetched_at=_utc(DAYS[1], 22))
    s.write_prices("ABC", [PriceBar(DAYS[2], 12.0, 12.0)], "yfinance", fetched_at=_utc(DAYS[2], 15))   # not final
    assert s.check_final_bars("ABC", 30) == [(DAYS[0], 10.0, 1.0, "tiingo", None),
                                             (DAYS[1], 11.0, 2.0, "yfinance", f"{DAYS[1]}T22:00:00Z")]
    s.close()


# ---- the impossible check judges moves as traded ------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    Store.open(tmp_path / "data" / "warehouse.db").close()
    return C.load_config(tmp_path)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path, migrate=False)
    yield s
    s.close()


def _covered(store, *symbols):
    """Held, all in one snapshot (a second snapshot would replace the first's positions)."""
    for s in symbols:
        store.upsert_security(s, s, "stock")
    acct = AccountRef(label="Test account", institution="fidelity", account_type="brokerage")
    store.write_snapshot(Snapshot("2026-10-28", "test", [PositionRow(acct, s, s, 10.0, 100.0, 1000.0) for s in symbols],
                                  []))


def _write(store, symbol, closes: dict[str, float], source, fetched_at, splits=None):
    store.write_prices(symbol, [PriceBar(d, c, c, 0.0, (splits or {}).get(d, 1.0)) for d, c in closes.items()],
                       source, fetched_at=fetched_at)


def _ctx(store, cfg):
    return CheckContext(store=store, cfg=cfg, fetch=None, outside=None, now=NOW)


def test_an_8_for_1_split_with_the_days_before_it_refetched_after_it_holds_nothing(store, cfg):
    # Day 1 was fetched on its own evening, as traded (800). Days 2-5 were fetched again after the 8-for-1 on day 6, so
    # yfinance states them divided by 8; day 6 carries the split. Stored, day 1 to day 2 reads -87% on a day with no
    # split; as traded it is +1%.
    _covered(store, "ABC")
    _write(store, "ABC", {DAYS[0]: 800.0}, "yfinance", _utc(DAYS[0], 22))
    _write(store, "ABC", {DAYS[1]: 101.0, DAYS[2]: 102.0, DAYS[3]: 100.5, DAYS[4]: 101.5, DAYS[5]: 102.0,
                          DAYS[6]: 103.0}, "yfinance", _utc(DAYS[7], 1, 30), splits={DAYS[5]: 8.0})
    assert offline.impossible(_ctx(store, cfg)) == []


def test_a_real_one_day_drop_with_no_split_still_holds(store, cfg):
    _covered(store, "ABC")
    for d, c in zip(DAYS[:3], (100.0, 101.0, 11.0)):
        _write(store, "ABC", {d: c}, "yfinance", _utc(d, 22))
    (f,) = offline.impossible(_ctx(store, cfg))
    assert (f.check_name, f.symbol, f.field, f.severity, f.date_from, f.date_to) == \
        ("impossible", "ABC", "*", "hold", DAYS[2], DAYS[2])
    assert "-89%" in f.message and "101" in f.message and "11" in f.message
    assert (f.evidence["from_close"], f.evidence["to_close"]) == (101.0, 11.0)
    assert "from_stored_close" not in f.evidence and "to_stored_close" not in f.evidence


def test_a_real_drop_between_two_restated_closes_holds_on_the_traded_closes(store, cfg):
    # Both rows were fetched after a later 2-for-1: as traded 200 then 20, a real -90% on a day with no split.
    _covered(store, "ABC")
    _write(store, "ABC", {DAYS[0]: 100.0, DAYS[1]: 10.0, DAYS[5]: 10.0}, "yfinance", _utc(DAYS[7], 22),
           splits={DAYS[5]: 2.0})
    (f,) = offline.impossible(_ctx(store, cfg))
    assert f.date_from == DAYS[1] and "-90%" in f.message and "200 on" in f.message and " 20 on" in f.message
    assert (f.evidence["from_close"], f.evidence["to_close"]) == (200.0, 20.0)
    assert (f.evidence["from_stored_close"], f.evidence["to_stored_close"]) == (100.0, 10.0)


def test_tiingos_traded_closes_still_skip_the_split_day_and_are_never_restated(store, cfg):
    _covered(store, "TTT", "MIX")
    _write(store, "TTT", dict(zip(DAYS[:7], (800.0, 808.0, 816.0, 804.0, 812.0, 102.0, 103.0))), "tiingo",
           _utc(DAYS[7], 22), splits={DAYS[5]: 8.0})
    assert offline.impossible(_ctx(store, cfg)) == []
    # a yfinance day as traded, then Tiingo's raw days fetched after the split: multiplied, they would jump 8x
    _write(store, "MIX", {DAYS[0]: 800.0}, "yfinance", _utc(DAYS[0], 22))
    _write(store, "MIX", dict(zip(DAYS[1:7], (808.0, 816.0, 804.0, 812.0, 102.0, 103.0))), "tiingo",
           _utc(DAYS[7], 22), splits={DAYS[5]: 8.0})
    assert offline.impossible(_ctx(store, cfg)) == []


def test_a_yfinance_row_with_no_fetch_time_is_read_as_it_is(store, cfg):
    # No fetch time is read as fetched before every split: day 1's 800 stays 800, and the days fetched after the split
    # come back to it. Read as fetched after, day 1 would be 6400 and day 2 would hold.
    _covered(store, "ABC", "NOT")
    _write(store, "ABC", {DAYS[0]: 800.0}, "yfinance", None)
    _write(store, "ABC", {DAYS[1]: 101.0, DAYS[2]: 102.0, DAYS[5]: 102.0}, "yfinance", _utc(DAYS[7], 22),
           splits={DAYS[5]: 8.0})
    assert store.check_final_bars("ABC", 30)[0][4] is None
    assert offline.impossible(_ctx(store, cfg)) == []
    # and with no fetch time on the restated rows, they are read as they are: the step is seen
    _write(store, "NOT", {DAYS[0]: 800.0, DAYS[1]: 101.0, DAYS[5]: 102.0}, "yfinance", None, splits={DAYS[5]: 8.0})
    assert [f.symbol for f in offline.impossible(_ctx(store, cfg))] == ["NOT"]


def test_a_daytime_fetch_on_an_ex_date_whose_split_bar_is_not_final_holds_nothing(store, cfg):
    # The days before a 2-for-1's ex-date came back split-adjusted on a daytime run on the ex-date, and are final; the
    # ex-date's own bar, the one carrying the split, is not yet. The split list is read from every stored bar.
    _covered(store, "ABC")
    _write(store, "ABC", {DAYS[0]: 100.0}, "yfinance", _utc(DAYS[0], 22))
    _write(store, "ABC", {DAYS[1]: 50.5, DAYS[2]: 51.0, DAYS[3]: 50.25, DAYS[4]: 50.75, DAYS[5]: 51.0},
           "yfinance", _utc(DAYS[5], 15), splits={DAYS[5]: 2.0})                   # 11:00 in New York
    assert store.check_final_bars("ABC", 30)[-1][0] == DAYS[4]
    assert offline.impossible(_ctx(store, cfg)) == []


def test_the_open_hold_clears_on_the_next_check_run_that_no_longer_finds_it(store, cfg):
    _covered(store, "ABC")
    _write(store, "ABC", {DAYS[0]: 800.0}, "yfinance", _utc(DAYS[0], 22))
    _write(store, "ABC", {DAYS[1]: 101.0, DAYS[5]: 102.0}, "yfinance", _utc(DAYS[7], 22), splits={DAYS[5]: 8.0})
    store.check_record("impossible", [Finding("impossible", "ABC", "*", DAYS[1], DAYS[1], "hold",
                                              "close moved -87% in one day, with no split", {})], "2026-10-30T23:00:00Z")
    assert len(store.open_holds("ABC")) == 1
    assert [r["symbol"] for r in store.check_open_findings("impossible")] == ["ABC"]
    check.run_check(cfg, now=NOW, store=store, only=["impossible"], fetch=None)
    assert store.check_open_findings("impossible") == [] and store.open_holds("ABC") == []
    (row,) = store.query("SELECT cleared_at FROM check_findings WHERE check_name = 'impossible' AND symbol = 'ABC'")
    assert row[0] == "2026-10-31T12:00:00Z"

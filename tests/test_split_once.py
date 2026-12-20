"""A split counted once (derive/adjust.traded_closes).

yfinance's `history(auto_adjust=False)` returns closes (and dividends) split-adjusted as of the fetch, while a Tiingo
close is the day's traded close, the basis every derive module assumes: it takes a split out itself. So a yfinance
row fetched after a split carried that split twice. Every reader of `prices` closes in `derive/` and `export/` now
reads them back on their traded basis first. Every symbol, date, price and file here is made up.
"""
import dataclasses
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.config import load_config
from financial_data_collector.derive import checkpoints, engine, history as H, scoreboard as SB, valuation as V
from financial_data_collector.derive.adjust import adjusted_closes, traded_closes
from financial_data_collector.export import cockpit as E
from financial_data_collector.models import AccountRef, EarningsEvent, PriceBar, TransactionRow
from financial_data_collector.store import Store

SRC = Path(__file__).resolve().parents[1] / "src" / "financial_data_collector"
AFTER = "2026-10-31T19:03:45Z"                        # one fetch after every split below
DAYS10 = ["2025-12-01", "2025-12-02", "2025-12-03", "2025-12-04", "2025-12-05",
          "2025-12-08", "2025-12-09", "2025-12-10", "2025-12-11", "2025-12-12"]     # weekdays; day 6 is 12-08
FUND10 = [143.2, 144.1, 145.0, 146.3, 147.6, 146.6, 145.9, 146.8, 147.1, 146.4]     # continuous: already adjusted


def _bars(dates, closes, fetched, *, splits=None, dividends=None, source="yfinance"):
    splits, dividends = splits or {}, dividends or {}
    return [(d, c, dividends.get(d, 0.0), splits.get(d, 1.0), source, fetched) for d, c in zip(dates, closes)]


# ---- traded_closes (pure) ----------------------------------------------------------------------------------------------

def test_a_yfinance_close_fetched_after_a_split_is_put_back_on_its_traded_basis():
    bars = _bars(DAYS10, FUND10, AFTER, splits={DAYS10[5]: 2.0})
    assert adjusted_closes(bars)[0] == (DAYS10[0], round(FUND10[0] / 2, 4))      # the bug: the split taken out twice
    traded = traded_closes(bars)
    assert [b[1] for b in traded] == [c * 2 for c in FUND10[:5]] + FUND10[5:]
    assert [b[:1] + b[2:] for b in traded] == [b[:1] + b[2:] for b in bars]      # nothing else moved (no dividend)
    assert adjusted_closes(traded) == [(d, round(c, 4)) for d, c in zip(DAYS10, FUND10)]   # no 50% step


def test_a_yfinance_close_fetched_before_the_split_is_already_traded():
    raw = [c * 2 for c in FUND10[:5]] + FUND10[5:]             # an incremental fetch: each row on its own evening
    bars = [(d, c, 0.0, 2.0 if d == DAYS10[5] else 1.0, "yfinance", f"{d}T22:00:00Z") for d, c in zip(DAYS10, raw)]
    assert traded_closes(bars) == bars
    assert adjusted_closes(traded_closes(bars)) == [(d, round(c, 4)) for d, c in zip(DAYS10, FUND10)]


def test_a_tiingo_close_is_the_traded_close_and_is_left_alone():
    raw = [c * 2 for c in FUND10[:5]] + FUND10[5:]             # the real 2:1 jump
    bars = _bars(DAYS10, raw, AFTER, splits={DAYS10[5]: 2.0}, source="tiingo")
    assert traded_closes(bars) == bars
    assert adjusted_closes(traded_closes(bars))[:5] == [(d, round(c, 4)) for d, c in zip(DAYS10[:5], FUND10[:5])]


def test_two_splits_after_a_row_count_both_when_it_was_fetched_after_both():
    bars = _bars(DAYS10, [10.0] * 10, AFTER, splits={DAYS10[3]: 2.0, DAYS10[7]: 3.0})
    assert [b[1] for b in traded_closes(bars)] == [60.0] * 3 + [30.0] * 4 + [10.0] * 3
    between = [(*bars[0][:5], f"{DAYS10[5]}T22:00:00Z"), *bars[1:]]           # fetched after the first split only
    assert traded_closes(between)[0][1] == 20.0


def test_a_split_dated_the_fetch_day_counts_as_before_the_fetch():
    split_day = DAYS10[-1]
    bars = _bars(DAYS10, [10.0] * 10, f"{split_day}T22:17:22Z", splits={split_day: 8.0})
    assert [b[1] for b in traded_closes(bars)] == [80.0] * 9 + [10.0]
    day_before = _bars(DAYS10, [10.0] * 10, f"{DAYS10[-2]}T22:17:22Z", splits={split_day: 8.0})
    assert traded_closes(day_before) == day_before


def test_a_row_with_no_fetch_time_is_read_as_fetched_before_every_split():
    bars = _bars(DAYS10, [10.0] * 10, None, splits={DAYS10[5]: 2.0})
    assert traded_closes(bars) == bars


def test_a_history_that_mixes_tiingo_and_yfinance_across_a_split_is_one_basis():
    # Tiingo's raw rows up to day 3, then yfinance from day 4 on (its first fetch, after the split on day 6)
    closes = [20.0, 20.0, 20.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0]
    bars = (_bars(DAYS10[:3], closes[:3], AFTER, source="tiingo")
            + _bars(DAYS10[3:], closes[3:], AFTER, splits={DAYS10[5]: 2.0}))
    assert [b[1] for b in traded_closes(bars)] == [20.0] * 5 + [10.0] * 5
    assert [c for _, c in adjusted_closes(traded_closes(bars))] == [10.0] * 10


def test_a_dividend_fetched_after_the_split_is_put_back_on_the_same_basis_as_its_close():
    # yfinance states a dividend as of the fetch too: a pre-split 0.36 reads 0.18 after a 2:1. Back on the traded
    # basis it is 0.36 again, and the bar adjusts exactly as Tiingo's raw row does.
    yf = _bars(DAYS10, FUND10, AFTER, splits={DAYS10[5]: 2.0}, dividends={DAYS10[2]: 0.18})
    tiingo = _bars(DAYS10, [c * 2 for c in FUND10[:5]] + FUND10[5:], AFTER, splits={DAYS10[5]: 2.0},
                   dividends={DAYS10[2]: 0.36}, source="tiingo")
    traded = traded_closes(yf)
    assert traded[2][2] == 0.36 and traded[7][2] == 0.0
    assert adjusted_closes(traded) == adjusted_closes(tiingo)


def test_the_shape_and_any_extra_columns_are_kept_and_a_zero_or_missing_factor_is_no_split():
    bars = [(d, 10.0, 0.0, f, "yfinance", AFTER, "extra") for d, f in zip(DAYS10[:4], (1.0, 0.0, None, 2.0))]
    traded = traded_closes(bars)
    assert [len(b) for b in traded] == [7] * 4 and {b[6] for b in traded} == {"extra"}
    assert [b[1] for b in traded] == [20.0, 20.0, 20.0, 10.0]
    assert traded_closes([]) == []


def test_the_fetch_day_is_new_yorks_not_utcs():
    # The evening sync runs after 20:00 in New York: already the next day in UTC. 2026-11-20T01:30Z is still the
    # 19th there, before a split dated the 20th, so that row is as traded; the same row fetched on the 20th is not.
    dates = ["2026-11-18", "2026-11-19", "2026-11-20"]
    eve = _bars(dates, [10.0, 10.0, 10.0], "2026-11-20T01:30:00Z", splits={"2026-11-20": 8.0})
    assert traded_closes(eve) == eve
    after = _bars(dates, [10.0, 10.0, 10.0], "2026-11-20T22:17:22Z", splits={"2026-11-20": 8.0})
    assert [b[1] for b in traded_closes(after)] == [80.0, 80.0, 10.0]
    assert traded_closes(_bars(dates, [10.0] * 3, "not a time", splits={"2026-11-20": 8.0}))[0][1] == 10.0


def test_the_splits_given_are_the_ones_counted_even_when_no_bar_carries_one():
    # A reader of final bars only: the ex-date's own bar, the one with the split, is not among them yet.
    bars = _bars(DAYS10[:5], [100.0, 100.5, 101.0, 101.5, 102.0], f"{DAYS10[5]}T15:00:00Z")
    assert traded_closes(bars) == bars
    assert [b[1] for b in traded_closes(bars, [(DAYS10[5], 2.0)])] == [200.0, 201.0, 202.0, 203.0, 204.0]
    assert traded_closes(bars, []) == bars and traded_closes(bars, [(DAYS10[5], 1.0)]) == bars


# ---- the engine reads them ---------------------------------------------------------------------------------------------

NOW_S = "2026-10-30T12:00:00Z"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)      # after every bar's close below: all final
END = "2026-10-29"


def _weekdays(end: str, n: int) -> list[str]:
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def _wavy(n: int, base: float, step: float, swing: float, period: float) -> list[float]:
    return [round(base + step * i + swing * math.sin(i / period), 2) for i in range(n)]


DATES = _weekdays(END, 300)


@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    return dataclasses.replace(C.load_config(tmp_path), investing_dir=None)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path)
    yield s
    s.close()


def _symbol(store: Store, symbol: str, closes: list[float], source: str, *, asset_type: str = "stock",
            sector: str | None = None, splits: dict[str, float] | None = None) -> None:
    store.upsert_security(symbol, asset_type=asset_type, first_seen="2016-01-01")
    store.write_prices(symbol, [PriceBar(d, c, c, 0.0, (splits or {}).get(d, 1.0)) for d, c in zip(DATES, closes)],
                       source, fetched_at=NOW)
    if sector:
        store.set_sector(symbol, sector, "test")


def _cover(store: Store) -> None:
    store.log_run("r1", "derive", "ok", 0, "", NOW_S, NOW_S, "manual")
    store.check_log_run("c-r1", started_at=NOW_S, finished_at="2026-10-30T12:05:00Z", derive_run_id="r1",
                        checks_run=8, holds=0, warns=0, error=None)


def test_an_engine_run_on_a_yfinance_split_reads_it_once(store, cfg):
    # The name splits 8-for-1 on its newest day and every earlier row was fetched after it (continuous closes); the
    # sector fund split 2-for-1 inside the year and the market fund 2-for-1 on the newest day, both fetched after.
    spy, xlk, abc = _wavy(300, 400, 0.10, 12, 11), _wavy(300, 200, 0.09, 10, 5), _wavy(300, 100, 0.07, 9, 7)
    _symbol(store, "SPY", spy, "yfinance", asset_type="etf", splits={END: 2.0})
    _symbol(store, "XLK", xlk, "yfinance", asset_type="etf", splits={DATES[150]: 2.0})
    store.mark_benchmarks(["SPY", "XLK"])
    _symbol(store, "ABC", abc, "yfinance", sector="Technology", splits={END: 8.0})
    store.replace_earnings("ABC", [EarningsEvent("ABC", DATES[-2], "after_close", None, None, None, None,
                                                 "yahoo", "yahoo", None)])
    _cover(store)
    engine.run(store, cfg, now=NOW)

    rel = {r["window"]: dict(r) for r in store.query("SELECT * FROM relative_moves WHERE symbol = 'ABC'")}
    assert rel["1D"]["ret"] == pytest.approx(abc[-1] / abc[-2] - 1, abs=1e-6)       # not +700%
    assert abs(rel["1D"]["ret"]) < 0.05
    assert rel["1D"]["market_ret"] == pytest.approx(spy[-1] / spy[-2] - 1, abs=1e-6)
    assert rel["1Y"]["sector_ret"] == pytest.approx(xlk[-1] / xlk[-253] - 1, abs=1e-6)  # not +100% more

    year = [c for d, c in zip(DATES, abc) if d >= (date.fromisoformat(END) - timedelta(days=365)).isoformat()]
    (rng,) = store.query("SELECT high_52w, low_52w FROM price_range_52w WHERE symbol = 'ABC' AND date = ?", (END,))
    assert (rng[0], rng[1]) == (round(max(year), 6), round(min(year), 6))          # on the split-adjusted scale

    (react,) = store.query("SELECT reaction_date, move, market_move FROM earnings_reactions WHERE symbol = 'ABC'")
    assert react[0] == END
    assert react[1] == pytest.approx(abc[-1] / abc[-2] - 1, abs=1e-6)
    assert react[2] == pytest.approx(spy[-1] / spy[-2] - 1, abs=1e-6)


EX_DATE = "2026-10-30"                                                    # the Friday after END
DAYTIME = datetime(2026, 10, 30, 15, 0, tzinfo=timezone.utc)              # 11:00 in New York on the ex-date


def test_a_daytime_fetch_on_an_ex_date_whose_split_bar_is_not_final_yet(store, cfg):
    # The evening runs wrote every row up to 10-22 as traded. A daytime run on the 2-for-1's ex-date re-fetches the
    # five days before it, split-adjusted, and writes the ex-date itself: those five are final, the ex-date (the bar
    # with the split) is not, so no final bar carries the split.
    spy, xlk, abc = _wavy(300, 400, 0.10, 12, 11), _wavy(300, 200, 0.09, 10, 5), _wavy(300, 100, 0.07, 9, 7)
    _symbol(store, "SPY", spy, "tiingo", asset_type="etf")
    _symbol(store, "XLK", xlk, "tiingo", asset_type="etf")
    store.mark_benchmarks(["SPY", "XLK"])
    store.upsert_security("ABC", asset_type="stock", first_seen="2016-01-01")
    store.set_sector("ABC", "Technology", "test")
    store.write_prices("ABC", [PriceBar(d, c * 2, c * 2) for d, c in zip(DATES[:-5], abc[:-5])], "yfinance",
                       fetched_at=datetime(2026, 10, 23, 22, 0, tzinfo=timezone.utc))
    store.write_prices("ABC", [PriceBar(d, c, c) for d, c in zip(DATES[-5:], abc[-5:])]
                       + [PriceBar(EX_DATE, abc[-1], abc[-1], 0.0, 2.0)], "yfinance", fetched_at=DAYTIME)
    assert store.final_bars("ABC")[-1][0] == END and store.splits_of("ABC") == [(EX_DATE, 2.0)]
    assert not any(b[3] != 1.0 for b in store.final_bars("ABC"))
    _cover(store)
    engine.run(store, cfg, now=DAYTIME)

    rel = {r["window"]: dict(r) for r in store.query("SELECT * FROM relative_moves WHERE symbol = 'ABC'")}
    assert rel["1W"]["start_date"] == DATES[-6]                              # a traded row to a re-fetched one
    assert rel["1W"]["ret"] == pytest.approx(abc[-1] / abc[-6] - 1, abs=1e-6)  # not -50%
    year = [c * 2 for d, c in zip(DATES, abc) if d >= (date.fromisoformat(END) - timedelta(days=365)).isoformat()]
    (rng,) = store.query("SELECT high_52w, low_52w FROM price_range_52w WHERE symbol = 'ABC' AND date = ?", (END,))
    assert rng[0] == pytest.approx(max(year), abs=1e-6) and rng[1] == pytest.approx(min(year), abs=1e-6)


# ---- valuation, checkpoints, the cockpit's files and the replay read them too ------------------------------------------

VDAYS = ["2025-06-02", "2025-06-03", "2025-06-04", "2025-06-05", "2025-06-06"]     # a 2-for-1 on 06-05
TRADED = [100.0, 101.0, 102.0, 51.5, 52.0]                                         # Tiingo: the real jump
ADJUSTED = [50.0, 50.5, 51.0, 51.5, 52.0]                                          # yfinance, fetched after it
VFETCHED = datetime(2025, 6, 7, 2, 0, tzinfo=timezone.utc)                         # 06-06 22:00 in New York
TTM = dict(period_end="2025-03-31", available_from="2025-05-01", revenue=1000.0, net_income=200.0, ocf=150.0,
           fcf=120.0, eps_diluted=4.0, shares_outstanding=50.0, shares_diluted=52.0)


def _split_name(s: Store, symbol: str, closes: list[float], source: str, dividends: dict[str, float] | None = None):
    s.upsert_security(symbol, "SAMPLE CO", "stock", "2025-01-01")
    s.write_prices(symbol, [PriceBar(d, c, c, (dividends or {}).get(d, 0.0), 2.0 if d == VDAYS[3] else 1.0)
                            for d, c in zip(VDAYS, closes)], source, fetched_at=VFETCHED)


def _cfg(tmp_path: Path):
    root = tmp_path / "cfg"
    root.mkdir(exist_ok=True)
    (root / "config.toml").write_text("", encoding="utf-8")
    return load_config(root)


def test_valuation_reads_the_same_pe_from_yfinance_rows_as_from_tiingo_rows(tmp_path, monkeypatch):
    s = Store.open(tmp_path / "w.db")
    for symbol, closes, source in (("AAA", TRADED, "tiingo"), ("BBB", ADJUSTED, "yfinance")):
        _split_name(s, symbol, closes, source)
        s.set_security_cik(symbol, "0000000009", "Sample Co")
    monkeypatch.setattr(s, "ttm_by_cik", lambda: {"0000000009": [TTM]})
    assert V.rebuild(s, _cfg(tmp_path)) == 2
    pe = {(r[0], r[1]): r[2] for r in s.query("SELECT symbol, date, pe FROM valuation_daily")}
    assert [pe[("BBB", d)] for d in VDAYS] == [pe[("AAA", d)] for d in VDAYS]
    assert (pe[("BBB", VDAYS[0])], pe[("BBB", VDAYS[3])]) == (25.0, 25.75)       # 100 / 4 before, 51.5 / 2 after
    s.close()


def test_a_checkpoint_keeps_the_close_as_traded_on_its_day(tmp_path):
    s = Store.open(tmp_path / "w.db")
    _split_name(s, "BBB", ADJUSTED, "yfinance")
    row = checkpoints._row(s, checkpoints.Event("BBB", "call", VDAYS[1]), None, None)
    assert (row.close, row.close_date, row.high_52w, row.low_52w) == (101.0, VDAYS[1], 101.0, 100.0)
    s.close()


def test_valuation_and_a_checkpoint_on_an_ex_date_whose_split_bar_is_not_final(tmp_path, monkeypatch):
    # A daytime fetch on a 2-for-1's ex-date (06-06): the four days before it come back split-adjusted and final, the
    # ex-date's own bar (with the split) is not final. Valuation and a checkpoint read final bars only.
    s = Store.open(tmp_path / "w.db")
    s.upsert_security("BBB", "SAMPLE CO", "stock", "2025-01-01")
    s.set_security_cik("BBB", "0000000009", "Sample Co")
    s.write_prices("BBB", [PriceBar(d, c, c) for d, c in zip(VDAYS[:4], (50.0, 50.5, 51.0, 51.25))]
                   + [PriceBar(VDAYS[4], 51.5, 51.5, 0.0, 2.0)], "yfinance",
                   fetched_at=datetime(2025, 6, 6, 15, 0, tzinfo=timezone.utc))      # 11:00 in New York
    monkeypatch.setattr(s, "ttm_by_cik", lambda: {"0000000009": [TTM]})
    V.rebuild(s, _cfg(tmp_path))
    pe = [r[0] for r in s.query("SELECT pe FROM valuation_daily WHERE symbol = 'BBB' ORDER BY date")]
    assert pe == [25.0, 25.25, 25.5, 25.625]                 # the traded close over EPS 4: not half of each
    row = checkpoints._row(s, checkpoints.Event("BBB", "call", VDAYS[3]), None, None)
    assert (row.close, row.close_date, row.low_52w) == (102.5, VDAYS[3], 100.0)
    s.close()


def test_the_cockpits_prices_and_dividends_read_a_yfinance_split_once(tmp_path):
    s = Store.open(tmp_path / "w.db")
    _split_name(s, "AAA", TRADED, "tiingo", {VDAYS[1]: 0.5})
    _split_name(s, "BBB", ADJUSTED, "yfinance", {VDAYS[1]: 0.25})       # yfinance's dividend, as of the fetch
    now = datetime(2025, 6, 10, tzinfo=timezone.utc)
    prices = E.build_prices(s, ["AAA", "BBB"], now)["by_ticker"]
    assert prices["BBB"] == prices["AAA"]
    assert [r["c"] for r in prices["BBB"]][2:] == [51.0, 51.5, 52.0]
    dividends = E.build_dividends(s, ["AAA", "BBB"], now)["by_ticker"]
    assert dividends["BBB"] == dividends["AAA"] == [{"d": VDAYS[1], "amt": 0.25}]
    s.close()


def test_the_replay_values_a_holding_at_its_traded_close_before_a_split(tmp_path):
    s = Store.open(tmp_path / "w.db")
    acct = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
    s.write_transactions([TransactionRow(acct, VDAYS[0], "buy", "BBB", 10.0, 100.0, -1000.0, None, "BUY",
                                         "snaptrade")])
    _split_name(s, "BBB", ADJUSTED, "yfinance")
    H.rebuild(s)
    rows = {r[0]: (r[1], r[2]) for r in s.query(
        "SELECT as_of_date, close, market_value FROM holdings_daily WHERE symbol = 'BBB'")}
    assert rows[VDAYS[0]] == (100.0, 1000.0) and rows[VDAYS[2]] == (102.0, 1020.0)
    s.close()


def test_the_scoreboard_values_a_pick_across_a_yfinance_split_continuously(tmp_path):
    s = Store.open(tmp_path / "w.db")
    cfg = dataclasses.replace(_cfg(tmp_path), scoreboard=C.ScoreboardSettings("2026-12-01", "SPY"),
                              allocation=C.AllocationSettings(accounts={"brokerage": "Sample Brokerage"}))
    s.upsert_security("AAPL", asset_type="stock", first_seen="2026-11-01")
    s.write_prices("SPY", [PriceBar(d, c, c) for d, c in (("2026-11-02", 90.0), ("2026-12-01", 100.0),
                                                          ("2026-12-02", 110.0), ("2026-12-03", 120.0))], "tiingo")
    # traded 50 on 12-01, then 2-for-1 on 12-02 at 30 and 35: yfinance, fetched after, states 12-01 at 25
    s.write_prices("AAPL", [PriceBar("2026-11-02", 20.0, 20.0), PriceBar("2026-12-01", 25.0, 25.0),
                            PriceBar("2026-12-02", 30.0, 30.0, 0.0, 2.0), PriceBar("2026-12-03", 35.0, 35.0)],
                   "yfinance", fetched_at=datetime(2026, 12, 4, 22, 0, tzinfo=timezone.utc))
    acct = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
    s.write_transactions([TransactionRow(acct, "2026-12-01", "buy", "AAPL", 2.0, 50.0, -100.0, None, "buy",
                                         "fidelity_csv")])
    assert SB.run(s, cfg).skipped is None
    value = {r[0]: r[1] for r in s.query(
        "SELECT date, value FROM scoreboard_daily WHERE line = 'picks' ORDER BY date")}
    assert value == {"2026-12-01": 100.0, "2026-12-02": 120.0, "2026-12-03": 140.0}   # 2 x 50, then 4 x 30, 4 x 35
    s.close()


def test_every_reader_of_prices_closes_in_derive_and_export_reads_them_traded():
    """The one rule, held in the source: a `final_bars` or `prices_series` call in derive/ or export/ is the argument of
    `traded_closes` with the same symbol's `splits_of` beside it (every stored split, final or not), the replay's
    `bars_by_symbol` (every stored bar) is read through it on the same line, and the two readers that handed out bare
    closes or dividends are gone."""
    wrapped = re.compile(r"traded_closes\((\w+)\.(?:final_bars|prices_series)\(([^,()]*)[^()]*\),\s*\1\.splits_of\(\2\)\)")
    calls = 0
    for path in sorted((SRC / "derive").glob("*.py")) + sorted((SRC / "export").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"\b\w+\.(final_bars|prices_series)\(", text):
            calls += 1
            start = m.start() - len("traded_closes(")
            assert wrapped.match(text, start), f"{path.name}: {text[start:m.end() + 60]}"
        for line in text.splitlines():
            if ".bars_by_symbol(" in line:
                calls += 1
                assert "traded_closes(" in line, f"{path.name}: {line.strip()}"
        assert "closes_by_symbol" not in text and "price_events" not in text, path.name
    assert calls >= 13
    store_text = (SRC / "store.py").read_text(encoding="utf-8")
    assert "def closes_by_symbol" not in store_text and "def price_events" not in store_text

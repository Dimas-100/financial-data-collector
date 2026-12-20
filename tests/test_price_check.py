"""business_price, valuation_ranges, forward_earnings and earnings_mix (migration 0054, derive/price_check.py): a
business beside its price. Every name and figure here is invented."""
from datetime import date, timedelta
from pathlib import Path

import pytest

from financial_data_collector.config import EngineSettings
from financial_data_collector.derive import price_check, scores
from financial_data_collector.store import COUNT_TABLES, Store

S = EngineSettings()


def _days(end: str, n: int) -> list[str]:
    """The `n` weekdays ending on `end`, ascending."""
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


END = "2026-12-10"                                   # a Thursday
DAYS = _days(END, 600)
HALF = DAYS[300]


def _row(day: str, close: float, shares: float, **more) -> dict:
    return {"date": day, "status": "ok", "ttm_period_end": "2025-03-31" if day < HALF else "2026-06-30",
            "market_cap": close * shares, "revenue_ttm": 1000.0 if day < HALF else 1500.0, **more}


def _ttm(first=100.0, then=200.0) -> dict:
    return {"2025-03-31": {"operating_income": first}, "2026-06-30": {"operating_income": then}}


def test_the_weeks_profit_and_price_start_at_a_hundred():
    closes = [(d, 10.0 if d < HALF else 15.0) for d in DAYS]
    rows = [_row(d, c, 50.0) for d, c in closes]
    built = price_check.series(closes, rows, _ttm(), END, S)
    assert built[0][1:] == ("operating_income", "2025-03-31", 10.0, 2.0, 100.0, 100.0)
    assert built[-1] == (END, "operating_income", "2026-06-30", 15.0, 4.0, 150.0, 200.0)
    weeks = {date.fromisoformat(r[0]).isocalendar()[:2] for r in built}
    assert len(weeks) == len(built)                                          # one row a week
    assert [r[0] for r in built] == sorted(r[0] for r in built)


def test_new_shares_and_a_split_are_both_counted():
    """Twice the shares at the same profit is half the profit a share; a split changes neither line."""
    closes = [(d, 10.0) for d in DAYS]                     # split-adjusted: traded at 20 before a 2-for-1 at HALF
    rows = [_row(d, 20.0 if d < HALF else 10.0, 25.0 if d < HALF else 50.0) for d in DAYS]
    built = price_check.series(closes, rows, _ttm(100.0, 100.0), END, S)
    assert {r[5:] for r in built} == {(100.0, 100.0)}
    diluted = [_row(d, 10.0, 50.0 if d < HALF else 100.0) for d in DAYS]
    assert price_check.series(closes, diluted, _ttm(100.0, 100.0), END, S)[-1][5:] == (100.0, 50.0)


def test_a_company_that_lost_money_is_measured_on_its_sales():
    closes = [(d, 10.0) for d in DAYS]
    rows = [_row(d, 10.0, 50.0) for d in DAYS]
    for ttm in (_ttm(-5.0, 200.0), {"2026-06-30": {"operating_income": 200.0}}):
        built = price_check.series(closes, rows, ttm, END, S)
        assert {r[1] for r in built} == {"revenue"} and built[-1][6] == 150.0
    # And with no sales figure either there is nothing to draw.
    assert price_check.series(closes, [{**r, "revenue_ttm": None} for r in rows], _ttm(-5.0), END, S) == []


def test_a_held_newest_day_or_too_short_a_history_draws_nothing():
    closes = [(d, 10.0) for d in DAYS]
    rows = [_row(d, 10.0, 50.0) for d in DAYS]
    held = [*rows[:-1], {**rows[-1], "market_cap": None}]
    assert price_check.series(closes, held, _ttm(), END, S) == []
    assert price_check.series(closes[-200:], rows[-200:], _ttm(), END, S) == []
    assert price_check.series(closes, rows[:-5], _ttm(), END, S) == []
    assert price_check.series([], [], {}, END, S) == []


def test_a_range_is_of_the_days_its_percentile_is_ranked_on():
    rows = [_row(d, 10.0, 50.0, pe=float(i % 100), p_fcf=None, ps=2.0, fcf_ttm=None) for i, d in enumerate(DAYS)]
    got = {r[0]: r for r in price_check.ranges(rows, {}, END, S)}
    assert set(got) == {"pe", "ps"}
    assert got["pe"][1:] == (END, 0.0, 24.75, 49.5, 74.25, 99.0, 600)
    (pe,) = [r for r in scores.history_scores("ABC", END, rows, {}, None, "1", S) if r.metric == "pe"]
    below = [v for _, v in scores.measured("pe", rows, {}, END, S)]
    assert scores.percentile(below, pe.value) == pe.percentile_5y and len(below) == got["pe"][-1]
    assert price_check.ranges(rows[:-1], {}, END, S) == []          # nothing on the day itself


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _valued(store: Store, symbol: str, cik: str, close: float, status: str = "ok", reason: str | None = None) -> None:
    store.upsert_security(symbol, f"{symbol} INC", "stock", "2026-01-01")
    store.set_security_cik(symbol, cik, f"{symbol} Corp")
    with store.conn:
        store.conn.execute(
            "INSERT INTO valuation_daily (symbol, date, close, net_income_ttm, ttm_period_end, status, status_reason) "
            "VALUES (?,?,?,?,?,?,?)", (symbol, END, close, 90.0, "2026-09-30", status, reason))


def _estimate(store: Store, symbol: str, day: str, period: str, eps: float | None) -> None:
    with store.conn:
        store.conn.execute("INSERT INTO estimate_snapshots (symbol, date, period, eps_avg, analysts, source, "
                           "fetched_at) VALUES (?,?,?,?,?,?,?)", (symbol, day, period, eps, 9, "yfinance", day))


def test_the_tables_are_counted(store: Store):
    assert {"business_price_raw", "valuation_ranges_raw", "earnings_mix_raw"} <= set(COUNT_TABLES) and store.counts()["business_price_raw"] == 0


def test_forward_earnings_is_the_newest_estimate_under_the_newest_close(store: Store):
    _valued(store, "ABC", "0000000001", 100.0)
    _estimate(store, "ABC", "2026-11-30", "0y", 1.0)                       # an older guess
    for period, eps in (("0q", 1.0), ("0y", 5.0), ("+1y", 8.0)):
        _estimate(store, "ABC", "2026-12-11", period, eps)
    rows = store.query("SELECT period, estimate_date, eps_avg, close, forward_pe, analysts FROM forward_earnings "
                       "WHERE symbol = 'ABC' ORDER BY period DESC")
    assert [tuple(r) for r in rows] == [("0y", "2026-12-11", 5.0, 100.0, 20.0, 9),
                                        ("+1y", "2026-12-11", 8.0, 100.0, 12.5, 9)]


def test_forward_earnings_leaves_out_a_loss_an_old_guess_and_a_foreign_filer(store: Store):
    _valued(store, "LOS", "0000000002", 100.0)
    _estimate(store, "LOS", END, "0y", -1.0)
    _valued(store, "OLD", "0000000003", 100.0)
    _estimate(store, "OLD", "2026-12-02", "0y", 5.0)
    _valued(store, "FOR", "0000000004", 100.0, "unsupported", "foreign filer: IFRS statements not read yet")
    _estimate(store, "FOR", END, "0y", 5.0)
    assert [tuple(r) for r in store.query("SELECT symbol, forward_pe FROM forward_earnings")] == [("LOS", None)]


def test_earnings_mix_sets_net_income_beside_operating_profit(store: Store):
    _valued(store, "ABC", "0000000001", 100.0)
    rows = [dict(r) for r in store.valuation_rows("ABC")]
    ttm = {"2026-09-30": {"operating_income": 60.0}}
    assert price_check.mix(rows, {}, END) == price_check.mix(rows, ttm, "2026-12-11") == price_check.mix([], ttm, END) == []
    store.replace_earnings_mix("ABC", price_check.mix(rows, ttm, END))
    assert [tuple(r) for r in store.query("SELECT symbol, date, period_end, net_income_ttm, operating_income_ttm "
                                          "FROM earnings_mix")] == [("ABC", END, "2026-09-30", 90.0, 60.0)]
    store.replace_earnings_mix("ABC", [(END, "2026-06-30", 80.0, 60.0)])     # no longer the newest P/E's months
    assert store.query("SELECT * FROM earnings_mix") == []


def test_a_range_is_served_only_while_its_score_stands(store: Store):
    store.replace_valuation_ranges("ABC", [("pe", END, 1.0, 2.0, 3.0, 4.0, 5.0, 600)])
    assert store.query("SELECT * FROM valuation_ranges") == []
    store.replace_scores([scores.ScoreRow("ABC", END, "pe", 3.0, 50.0, "usual", "ok", None, (), ())], "now")
    assert [r["median"] for r in store.query("SELECT * FROM valuation_ranges")] == [3.0]


def test_a_rerun_writes_nothing_and_a_symbol_no_longer_scored_loses_its_rows(store: Store):
    week = (END, "revenue", "2026-09-30", 10.0, 1.0, 100.0, 100.0)
    assert store.replace_business_price("ABC", [week]) == 1 and store.replace_business_price("ABC", [week]) == 0
    store.replace_valuation_ranges("ABC", [("pe", END, 1.0, 2.0, 3.0, 4.0, 5.0, 600)])
    assert store.keep_price_check([]) == 2
    assert store.query("SELECT * FROM business_price") == []


def test_the_engine_publishes_them(tmp_path: Path):
    from financial_data_collector.config import load_config
    from financial_data_collector.derive import engine
    root = tmp_path / "cfg"
    root.mkdir()
    (root / "config.toml").write_text("", encoding="utf-8")
    s = Store.open(tmp_path / "e.db")
    s.valuation_rows = lambda symbol: [_row(d, 10.0, 50.0, pe=12.0) for d in DAYS]
    s.ttm_rows = lambda cik: _ttm()
    bars = [(d, 10.0, 0.0, 1.0, "x", d) for d in DAYS]
    n = engine._price_check(s, load_config(root), "ABC", "1", END, bars, [])
    seen = s.query("SELECT COUNT(*) FROM business_price WHERE symbol = 'ABC'")[0][0]
    s.close()
    assert n == seen > 100

"""The index comparison (opportunity system plan 2, task 11; decision D10): the stock picks made since go-live against
the same dollars in the benchmark on the same days, the whole account against its own deposits in the benchmark, and
each position held before go-live apart, from its own dates. Every figure here is synthetic."""
import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.derive import history, scoreboard as SB
from financial_data_collector.models import AccountRef, CashRow, PositionRow, PriceBar, Snapshot, TransactionRow
from financial_data_collector.store import Store

GO = "2026-12-01"
BENCH = [("2026-11-02", 90.0), ("2026-12-01", 100.0), ("2026-12-02", 110.0), ("2026-12-03", 120.0)]
CLOSES = {"AAPL": [("2026-11-02", 40.0), ("2026-12-01", 50.0), ("2026-12-02", 60.0), ("2026-12-03", 70.0)]}


def _tx(day, kind, symbol, units, amount, price=None):
    return {"id": None, "trade_date": day, "type": kind, "symbol": symbol, "units": units, "price": price, "amount": amount}


def _build(txs, **kw):
    args = dict(txs=txs, stocks=frozenset({"AAPL"}), go_live=GO, closes=CLOSES, bench=BENCH, splits={},
                account_values=[], flows=[], units_now={})
    args.update(kw)
    days, lines = SB.build_lines(**args)
    return {(d.line, d.symbol, d.date): d for d in days}, {(l.line, l.symbol): l for l in lines}


def test_a_pick_is_measured_against_the_same_dollars_in_the_benchmark_on_the_same_day():
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0)])
    d = days[("picks", "", "2026-12-02")]
    assert (d.value, d.shadow_value, d.flows) == (pytest.approx(120.0), pytest.approx(110.0), 100.0)


def test_a_sale_is_mirrored_and_its_proceeds_stay_in_the_record():
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "sell", "AAPL", 1.0, 60.0)])
    d = days[("picks", "", "2026-12-03")]
    assert d.value == pytest.approx(70.0 + 60.0) and d.shadow_value == pytest.approx(0.5 * 120.0 + 0.5 * 110.0)


def test_a_cash_dividend_counts_once_even_when_reinvested():
    paid = [_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "dividend", "AAPL", None, 2.0)]
    days, _ = _build(paid)
    assert days[("picks", "", "2026-12-03")].value == pytest.approx(2 * 70.0 + 2.0)
    days, _ = _build(paid + [_tx("2026-12-02", "reinvest", "AAPL", 2.0 / 60.0, -2.0)])
    assert days[("picks", "", "2026-12-03")].value == pytest.approx((2 + 2.0 / 60.0) * 70.0)
    assert days[("picks", "", "2026-12-03")].shadow_value == pytest.approx(120.0)


def test_purchases_before_go_live_are_shown_apart_from_their_own_dates():
    days, lines = _build([_tx("2026-11-02", "buy", "AAPL", 1.0, -40.0), _tx("2026-12-01", "buy", "AAPL", 1.0, -50.0),
                          _tx("2026-12-02", "sell", "AAPL", 1.0, 60.0)])
    assert days[("picks", "", "2026-12-03")].value == pytest.approx(70.0)       # FIFO sold the older, legacy lot
    assert days[("legacy", "AAPL", "2026-12-03")].value == pytest.approx(60.0)
    assert lines[("legacy", "AAPL")].since == "2026-11-02"


def test_funds_are_left_out_of_the_picks_and_the_legacy_pairs():
    days, lines = _build([_tx("2026-12-01", "buy", "VOO", 1.0, -100.0)])
    assert days[("picks", "", "2026-12-02")].value == 0.0 and ("legacy", "VOO") not in lines


def test_a_split_recorded_as_a_row_is_not_a_free_pick():
    closes = {"AAPL": [("2026-12-01", 50.0), ("2026-12-02", 30.0)]}
    days, lines = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "other", "AAPL", 2.0, None)],
                         closes=closes)
    d = days[("picks", "", "2026-12-02")]
    assert (d.value, d.flows, d.shadow_value) == (pytest.approx(120.0), 100.0, pytest.approx(110.0))
    assert ("legacy", "AAPL") not in lines


def test_a_price_split_not_recorded_scales_the_lots():
    closes = {"AAPL": [("2026-12-01", 50.0), ("2026-12-02", 30.0)]}
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0)], closes=closes, splits={"AAPL": [("2026-12-02", 2.0)]})
    assert days[("picks", "", "2026-12-02")].value == pytest.approx(120.0)


def test_the_whole_account_mirrors_its_deposits_from_go_live():
    days, _ = _build([], account_values=[("2026-12-01", 1000.0), ("2026-12-02", 1100.0)], flows=[("2026-12-02", 100.0)])
    d = days[("account", "", "2026-12-02")]
    assert (d.value, d.flows) == (1100.0, 1100.0) and d.shadow_value == pytest.approx((10 + 100 / 110) * 110.0)


def test_units_that_disagree_with_positions_are_said():
    _, lines = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0)], units_now={"AAPL": 3.0})
    assert "units_differ:AAPL" in lines[("picks", "")].codes


# ---- beyond the plan's list: the worked example and the edges -----------------------------------------------------

def test_a_worked_example_by_hand():
    txs = [_tx("2026-11-02", "buy", "AAPL", 1.0, -40.0),       # before go-live: a legacy lot
           _tx("2026-12-01", "buy", "AAPL", 2.0, -100.0),      # on go-live: a pick
           _tx("2026-12-02", "dividend", "AAPL", None, 3.0),   # 3 shares held: legacy gets 1, the pick 2
           _tx("2026-12-03", "sell", "AAPL", 2.0, 140.0)]      # FIFO: the legacy share, then one of the pick's two
    days, lines = _build(txs, units_now={"AAPL": 1.0},
                         account_values=[("2026-11-30", 500.0), ("2026-12-01", 520.0), ("2026-12-02", 650.0),
                                         ("2026-12-03", 700.0)],
                         flows=[("2026-11-15", 999.0), ("2026-12-01", 20.0), ("2026-12-02", 110.0)])
    # The pick: 2 shares for $100 on 12-01; its shadow buys 100 / 100 = 1 benchmark unit.
    #   12-01: 2 x 50 = 100 against 1 x 100 = 100.
    #   12-02: 2 x 60 + $2 of the dividend = 122 against 1 x 110 = 110.
    #   12-03: one share sold for $70 (140 / 2 a share), the shadow sells half its unit at 120 = $60:
    #          1 x 70 + 2 + 70 = 142 against 0.5 x 120 + 60 = 120. Flows: the $100 it cost.
    assert [(days[("picks", "", d)].value, days[("picks", "", d)].shadow_value) for d in ("2026-12-01", "2026-12-02",
                                                                                          "2026-12-03")] == \
           [(100.0, 100.0), (122.0, 110.0), (142.0, 120.0)]
    assert ("picks", "", "2026-11-02") not in days and days[("picks", "", "2026-12-03")].flows == 100.0
    # The legacy share: $40 on 11-02, its shadow 40 / 90 = 0.4444 units.
    #   11-02: 40 against 40.   12-02: 60 + $1 of the dividend = 61 against 0.4444 x 110 = 48.89.
    #   12-03: sold for $70: 1 + 70 = 71 against the shadow sold whole at 120: 0.4444 x 120 = 53.33.
    legacy = {d: days[("legacy", "AAPL", d)] for d in ("2026-11-02", "2026-12-02", "2026-12-03")}
    assert (legacy["2026-11-02"].value, legacy["2026-11-02"].shadow_value) == (40.0, pytest.approx(40.0))
    assert (legacy["2026-12-02"].value, legacy["2026-12-02"].shadow_value) == (61.0, pytest.approx(440 / 9))
    assert (legacy["2026-12-03"].value, legacy["2026-12-03"].shadow_value) == (71.0, pytest.approx(160 / 3))
    assert legacy["2026-12-03"].flows == 40.0
    # The account: the newest value on or before go-live is 520 (12-01, so the 12-01 flow is already in it, and the
    # 11-15 one long before); its shadow opens with 520 / 100 = 5.2 units, then the 110 on 12-02 buys 1 unit at 110.
    #   12-02: 650 against 6.2 x 110 = 682.   12-03: 700 against 6.2 x 120 = 744. Flows: 520 + 110 = 630.
    acct = days[("account", "", "2026-12-03")]
    assert (acct.value, acct.shadow_value, acct.flows) == (700.0, pytest.approx(744.0), 630.0)
    assert days[("account", "", "2026-12-02")].shadow_value == pytest.approx(682.0)
    assert ("account", "", "2026-11-30") not in days
    picks, old, account = lines[("picks", "")], lines[("legacy", "AAPL")], lines[("account", "")]
    assert (picks.since, picks.go_live, picks.last_date, picks.value, picks.shadow_value, picks.flows, picks.codes) == \
           (GO, GO, "2026-12-03", 142.0, 120.0, 100.0, ())
    assert (old.since, old.value, old.flows, old.codes) == ("2026-11-02", 71.0, 40.0, ())
    assert (account.since, account.value, account.flows) == (GO, 700.0, 630.0)


def test_a_split_row_dated_before_its_ex_date_is_counted_once():
    closes = {"AAPL": [("2026-12-01", 50.0), ("2026-12-02", 50.0), ("2026-12-03", 25.0)]}
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "other", "AAPL", 2.0, None)],
                     closes=closes, splits={"AAPL": [("2026-12-03", 2.0)]})
    # the row's 2 new shares are the split's: 4 shares at 25, not 8
    assert (days[("picks", "", "2026-12-03")].value, days[("picks", "", "2026-12-03")].flows) == (100.0, 100.0)


def test_a_split_in_the_prices_and_as_a_row_is_counted_once():
    closes = {"AAPL": [("2026-12-01", 50.0), ("2026-12-02", 30.0)]}
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "other", "AAPL", 2.0, None)],
                     closes=closes, splits={"AAPL": [("2026-12-02", 2.0)]})
    assert days[("picks", "", "2026-12-02")].value == pytest.approx(120.0)       # 4 x 30, not 8 x 30


def test_split_recorded_is_public_and_the_old_name_still_answers():
    rows = [_tx("2026-12-02", "other", "AAPL", 2.0, None)]
    assert history.split_recorded(rows, "AAPL", "2026-12-03", 2.0) and history._split_recorded is history.split_recorded


def test_a_buy_of_the_same_units_near_an_ex_date_is_not_read_as_the_split():
    closes = {"AAPL": [("2026-12-01", 50.0), ("2026-12-02", 30.0)]}
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0)], closes=closes,
                     splits={"AAPL": [("2026-12-02", 2.0)]}, units_now={"AAPL": 4.0})
    assert days[("picks", "", "2026-12-02")].value == pytest.approx(120.0)


def test_shares_with_no_open_lot_open_a_legacy_lot_never_a_pick():
    days, lines = _build([_tx("2026-12-02", "other", "AAPL", 3.0, None)])
    assert days[("picks", "", "2026-12-03")].value == 0.0 and ("legacy", "AAPL") not in lines
    days, lines = _build([_tx("2026-11-02", "transfer", "AAPL", 3.0, None)], units_now={"AAPL": 3.0})
    old = lines[("legacy", "AAPL")]
    assert (old.value, old.shadow_value, old.flows, old.codes) == (210.0, 0.0, 0.0, ("cost_unknown:AAPL",))


def test_a_purchase_with_no_cost_has_no_shadow_and_says_so():
    days, lines = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, None)], units_now={"AAPL": 2.0})
    d = days[("picks", "", "2026-12-03")]
    assert (d.value, d.shadow_value, d.flows) == (140.0, 0.0, 0.0)
    assert lines[("picks", "")].codes == ("cost_unknown:AAPL",)
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, None, price=50.0)])        # the price gives the cost
    assert days[("picks", "", "2026-12-03")].flows == 100.0


def test_a_lot_older_than_the_benchmark_says_its_shadow_is_missing():
    closes = {"AAPL": [("2026-10-01", 30.0)] + CLOSES["AAPL"]}
    _, lines = _build([_tx("2026-10-01", "buy", "AAPL", 1.0, -30.0)], closes=closes, units_now={"AAPL": 1.0})
    assert lines[("legacy", "AAPL")].codes == ("no_benchmark_close:AAPL",)
    assert (lines[("legacy", "AAPL")].since, lines[("legacy", "AAPL")].shadow_value) == ("2026-10-01", 0.0)


def test_cash_on_a_stock_with_no_units_goes_to_its_lots_and_a_fund_dividend_to_nothing():
    days, _ = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "other", "AAPL", None, -0.5),
                      _tx("2026-12-02", "dividend", "VOO", None, 9.0)])
    assert days[("picks", "", "2026-12-03")].value == pytest.approx(140.0 - 0.5)     # a tax withheld, say


def test_a_withdrawal_sells_the_account_shadow():
    days, _ = _build([], account_values=[("2026-12-01", 1000.0), ("2026-12-02", 890.0)], flows=[("2026-12-02", -110.0)])
    d = days[("account", "", "2026-12-02")]
    assert (d.value, d.flows, d.shadow_value) == (890.0, 890.0, pytest.approx((10 - 1) * 110.0))


def test_the_account_line_stops_at_its_newest_value():
    days, _ = _build([], account_values=[("2026-12-01", 1000.0), ("2026-12-02", 1100.0)])
    assert ("account", "", "2026-12-03") not in days and ("picks", "", "2026-12-03") in days


def test_with_no_benchmark_day_from_go_live_the_picks_line_is_still_said():
    days, lines = _build([], go_live="2027-01-04")
    assert not days and lines[("picks", "")].last_date == "2027-01-04" and set(lines) == {("picks", "")}


def test_a_transfer_out_of_a_pick_leaves_at_the_close_and_is_said():
    # The pick: 2 shares for $100 on 12-01; its shadow 100 / 100 = 1 benchmark unit.
    # Had the shares stayed, 12-02 reads 2 x 60 = 120 against 1 x 110 = 110 (and 12-03 140 against 120).
    # Both leave on 12-02 by a transfer row with no proceeds: they leave at that day's close, 2 x 60 = $120 kept as the
    # line's cash, and the shadow sells the same share of itself (all of it) at 110: $110 of shadow cash.
    #   12-02: 120 against 110, as had they stayed: the transfer itself moves neither side.
    #   12-03: 120 against 110 (cash on both sides), not a $100 loss.
    buy = _tx("2026-12-01", "buy", "AAPL", 2.0, -100.0)
    stayed, _ = _build([buy])
    days, lines = _build([buy, _tx("2026-12-02", "transfer", "AAPL", -2.0, None)])
    d, s = days[("picks", "", "2026-12-02")], stayed[("picks", "", "2026-12-02")]
    assert (d.value, d.shadow_value) == (pytest.approx(120.0), pytest.approx(110.0))
    assert d.value - d.shadow_value == pytest.approx(s.value - s.shadow_value)
    after = days[("picks", "", "2026-12-03")]
    assert (after.value, after.shadow_value, after.flows) == (pytest.approx(120.0), pytest.approx(110.0), 100.0)
    assert lines[("picks", "")].codes == ("left_at_close:AAPL",)
    # One of the two leaves: 12-02 1 x 60 + 60 = 120 against 0.5 x 110 + 55 = 110 (unchanged by the transfer);
    # 12-03 1 x 70 + 60 = 130 against 0.5 x 120 + 55 = 115.
    days, lines = _build([buy, _tx("2026-12-02", "other", "AAPL", -1.0, None)], units_now={"AAPL": 1.0})
    d = days[("picks", "", "2026-12-02")]
    assert d.value - d.shadow_value == pytest.approx(s.value - s.shadow_value)
    after = days[("picks", "", "2026-12-03")]
    assert (after.value, after.shadow_value) == (pytest.approx(130.0), pytest.approx(115.0))
    assert lines[("picks", "")].codes == ("left_at_close:AAPL",)


def test_a_reverse_split_written_as_a_row_still_only_scales_the_shares():
    # 2 shares at 50 on 12-01; a 1-for-2 split on 12-02 that the records also carry as a row taking 1 share away:
    # 1 share at the new close of 100 = 100, not a share leaving at the close.
    closes = {"AAPL": [("2026-12-01", 50.0), ("2026-12-02", 100.0)]}
    days, lines = _build([_tx("2026-12-01", "buy", "AAPL", 2.0, -100.0), _tx("2026-12-02", "other", "AAPL", -1.0, None)],
                         closes=closes, splits={"AAPL": [("2026-12-02", 0.5)]}, units_now={"AAPL": 1.0})
    d = days[("picks", "", "2026-12-02")]
    assert (d.value, d.shadow_value) == (pytest.approx(100.0), pytest.approx(110.0))
    assert lines[("picks", "")].codes == ()


def test_shares_arriving_after_go_live_with_no_lot_are_said_and_leave_the_shadow_alone():
    # The pick: 2 AAPL for $100 on 12-01 (its shadow 1 benchmark unit). On 12-02, 3 KO arrive from a spin-off with no
    # lot to join: they were never bought, so they are no pick, and the picks line still reads 2 x 60 = 120 against
    # 1 x 110 = 110; it now says it is incomplete.
    closes = dict(CLOSES, KO=[("2026-12-02", 20.0), ("2026-12-03", 21.0)])
    both = frozenset({"AAPL", "KO"})
    buy = _tx("2026-12-01", "buy", "AAPL", 2.0, -100.0)
    before, _ = _build([buy], stocks=both, closes=closes)
    days, lines = _build([buy, _tx("2026-12-02", "other", "KO", 3.0, None)], stocks=both, closes=closes,
                         units_now={"AAPL": 2.0, "KO": 3.0})
    for day in ("2026-12-02", "2026-12-03"):
        got, was = days[("picks", "", day)], before[("picks", "", day)]
        assert (got.value, got.shadow_value, got.flows) == (was.value, was.shadow_value, was.flows)
    assert lines[("picks", "")].codes == ("corporate_unmatched:KO",) and ("legacy", "KO") not in lines


def test_a_sale_of_more_than_the_book_holds_takes_what_it_holds_and_says_so():
    days, lines = _build([_tx("2026-12-01", "buy", "AAPL", 1.0, -50.0), _tx("2026-12-02", "sell", "AAPL", 2.0, 120.0)],
                         units_now={"AAPL": 0.0})
    d = days[("picks", "", "2026-12-03")]
    assert (d.value, d.shadow_value) == (pytest.approx(60.0), pytest.approx(55.0))   # half the proceeds: one share's
    assert lines[("picks", "")].codes == ("units_short:AAPL",)                     # the book lacks a share it sold


# ---- the store-backed run -------------------------------------------------------------------------------------

BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
TRADING = AccountRef("Sample Trading", "other", "webull", "brokerage")


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _cfg(tmp_path: Path, go_live=GO, benchmark="SPY", accounts=None) -> C.Config:
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)
    accounts = {"brokerage": "Sample Brokerage", "trading": "Sample Trading"} if accounts is None else accounts
    return dataclasses.replace(cfg, scoreboard=C.ScoreboardSettings(go_live, benchmark),
                               allocation=C.AllocationSettings(accounts=accounts))


def _row(acct, day, kind, symbol, units, price, amount) -> TransactionRow:
    return TransactionRow(acct, day, kind, symbol, units, price, amount, None, kind, "fidelity_csv")


def _seed(store: Store) -> None:
    """Two accounts: the brokerage (a deposit and one purchase on go-live, a deposit its balance shows on 12-02 that no
    row explains) and a trading account that bought the same name."""
    store.upsert_security("AAPL", asset_type="stock", first_seen="2026-11-01")
    store.write_prices("SPY", [PriceBar(d, c, c) for d, c in BENCH], "tiingo")
    store.write_prices("AAPL", [PriceBar(d, c, c) for d, c in CLOSES["AAPL"]], "tiingo")
    store.write_transactions([_row(BROKERAGE, "2026-12-01", "contribution", None, None, None, 100.0),
                              _row(BROKERAGE, "2026-12-01", "buy", "AAPL", 2.0, 50.0, -100.0),
                              _row(TRADING, "2026-12-01", "buy", "AAPL", 5.0, 50.0, -250.0)])
    store.write_snapshot(Snapshot("2026-12-03", "fidelity_csv", [PositionRow(BROKERAGE, "AAPL", None, 2.0, 70.0, 140.0)],
                                  [CashRow(BROKERAGE, 50.0)]))
    store.write_snapshot(Snapshot("2026-12-03", "fidelity_csv", [PositionRow(TRADING, "AAPL", None, 5.0, 70.0, 350.0)],
                                  []))
    b, t = (store.query("SELECT id FROM accounts WHERE label = ?", (label,))[0][0]
            for label in ("Sample Brokerage", "Sample Trading"))
    days = ("2026-12-01", "2026-12-02", "2026-12-03")
    store.replace_rows("holdings_daily", history.HOLDINGS_COLUMNS,
                       [(d, a, "AAPL", n, c, n * c, "reconstructed") for d, c in zip(days, (50.0, 60.0, 70.0))
                        for a, n in ((b, 2.0), (t, 5.0))])
    store.replace_rows("cash_daily", history.CASH_COLUMNS,
                       [(d, b, c, "reconstructed") for d, c in zip(days, (0.0, 50.0, 50.0))] +
                       [(d, t, 1000.0, "reconstructed") for d in days])
    store.replace_rows("unexplained_daily", history.UNEXPLAINED_COLUMNS,
                       [("2026-12-02", b, 50.0, 0.0, 50.0), ("2026-12-02", t, 700.0, 0.0, 700.0)])


def _tables(store: Store):
    return ([tuple(r) for r in store.query("SELECT rowid, * FROM scoreboard_daily_raw ORDER BY rowid")],
            [tuple(r) for r in store.query("SELECT rowid, * FROM scoreboard_lines_raw ORDER BY rowid")])


def test_run_reads_the_brokerage_only_and_counts_unexplained_money_as_moved(store: Store, tmp_path: Path):
    _seed(store)
    rep = SB.run(store, _cfg(tmp_path))
    assert rep == SB.ScoreboardReport(days=6, lines=2, skipped=None)       # picks and account, 12-01 to 12-03 each
    lines = {(r["line"], r["symbol"]): dict(r) for r in store.query("SELECT * FROM scoreboard_lines")}
    picks, account = lines[("picks", "")], lines[("account", "")]
    # the brokerage's 2 shares for $100 (the trading account's 5 never count): 2 x 70 = 140 against 1 x 120
    assert (picks["value"], picks["shadow_value"], picks["flows"], picks["codes"]) == (140.0, 120.0, 100.0, "")
    # the account: 100 on go-live (its deposit and purchase that day are in it), then the 50 no row explains, moved
    # in on 12-02 at 110: (1 + 50 / 110) x 120 = 174.55 against 2 x 70 + 50 = 190. Flows: 100 + 50.
    assert (account["value"], account["flows"]) == (190.0, 150.0)
    assert account["shadow_value"] == pytest.approx((1 + 50 / 110) * 120.0)
    assert (picks["go_live"], picks["benchmark"], picks["last_date"]) == (GO, "SPY", "2026-12-03")
    assert {s["label"] for s in json.loads(account["sources"])} >= {"holdings_daily", "cash_daily", "unexplained_daily"}
    text = json.dumps([list(r) for r in store.query("SELECT * FROM scoreboard_lines")]).lower()
    assert "sample" not in text and "buy" not in text                      # no fdc label, and no verdict


def test_a_purchase_of_a_symbol_of_unknown_type_is_said_on_the_picks_line(store: Store, tmp_path: Path):
    _seed(store)
    store.write_transactions([_row(BROKERAGE, "2026-12-02", "buy", "ZZZZ", 1.0, 10.0, -10.0)])
    SB.run(store, _cfg(tmp_path))
    assert store.query("SELECT codes FROM scoreboard_lines WHERE line = 'picks'")[0][0] == "type_unknown:ZZZZ"


def test_shares_leaving_and_arriving_by_rows_are_said_in_scoreboard_lines(store: Store, tmp_path: Path):
    # A stock-for-stock merger, say: the brokerage's 2 AAPL leave by a transfer row on 12-02 and 3 KO arrive.
    _seed(store)
    store.upsert_security("KO", asset_type="stock", first_seen="2026-11-01")
    store.write_prices("KO", [PriceBar("2026-12-02", 20.0, 20.0), PriceBar("2026-12-03", 21.0, 21.0)], "tiingo")
    store.write_transactions([_row(BROKERAGE, "2026-12-02", "transfer", "AAPL", -2.0, None, None),
                              _row(BROKERAGE, "2026-12-02", "other", "KO", 3.0, None, None)])
    SB.run(store, _cfg(tmp_path))
    codes = store.query("SELECT codes FROM scoreboard_lines WHERE line = 'picks'")[0][0].split(",")
    assert {"left_at_close:AAPL", "corporate_unmatched:KO"} <= set(codes)


def _codes(store: Store) -> dict[tuple[str, str], list[str]]:
    return {(r[0], r[1]): r[2].split(",") for r in store.query("SELECT line, symbol, codes FROM scoreboard_lines")}


def test_the_first_build_records_its_go_live_and_adds_no_code(store: Store, tmp_path: Path):
    _seed(store)
    rep = SB.run(store, _cfg(tmp_path))
    assert rep == SB.ScoreboardReport(days=6, lines=2, skipped=None) and rep.go_live_moved is False
    assert [r[0] for r in store.query("SELECT first_go_live FROM scoreboard_start")] == [GO]
    assert not any("go_live_moved" in c for c in _codes(store).values())


def test_a_moved_go_live_is_said_on_every_line_until_it_is_set_back(store: Store, tmp_path: Path):
    _seed(store)
    SB.run(store, _cfg(tmp_path))
    rep = SB.run(store, _cfg(tmp_path, go_live="2026-12-02"))     # the 12-01 purchase now reads as held before
    assert rep.skipped is None and rep.go_live_moved is True
    codes = _codes(store)
    assert set(codes) == {("picks", ""), ("legacy", "AAPL"), ("account", "")}
    assert all("go_live_moved" in c for c in codes.values())       # every line, and the date it was built with:
    assert {r[0] for r in store.query("SELECT go_live FROM scoreboard_lines")} == {"2026-12-02"}
    assert [r[0] for r in store.query("SELECT first_go_live FROM scoreboard_start")] == [GO]   # the first stays
    rep = SB.run(store, _cfg(tmp_path))                            # set back: the code goes
    assert rep.go_live_moved is False and not any("go_live_moved" in c for c in _codes(store).values())


def test_the_remembered_go_live_reads_read_only_and_a_run_with_nothing_new_writes_nothing(store: Store,
                                                                                           tmp_path: Path):
    _seed(store)
    SB.run(store, _cfg(tmp_path))
    before = [tuple(r) for r in store.query("SELECT rowid, * FROM scoreboard_start_raw")]
    SB.run(store, _cfg(tmp_path))
    SB.run(store, _cfg(tmp_path, go_live="2026-12-02"))
    assert [tuple(r) for r in store.query("SELECT rowid, * FROM scoreboard_start_raw")] == before
    assert store.counts()["scoreboard_start_raw"] == 1
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        assert [r[1] for r in ro.execute("PRAGMA table_info(scoreboard_start)")] == ["first_go_live", "recorded_at"]
        assert ro.execute("SELECT first_go_live FROM scoreboard_start").fetchall() == [(GO,)]
    finally:
        ro.close()


def test_run_skips_without_go_live_or_benchmark_and_keeps_its_rows(store: Store, tmp_path: Path):
    _seed(store)
    SB.run(store, _cfg(tmp_path))
    kept = _tables(store)
    assert kept[0] and kept[1]
    for cfg, why in ((_cfg(tmp_path, go_live=None), "no [scoreboard] go_live"),
                     (_cfg(tmp_path, benchmark=None), "no [scoreboard] benchmark"),
                     (_cfg(tmp_path, accounts={"roth": "Sample Trading"}), "no brokerage in [allocation.accounts]"),
                     (_cfg(tmp_path, benchmark="VOO"), "no benchmark closes")):
        assert SB.run(store, cfg) == SB.ScoreboardReport(0, 0, why)
        assert _tables(store) == kept


def test_run_is_idempotent_and_the_views_read_only(store: Store, tmp_path: Path):
    _seed(store)
    cfg = _cfg(tmp_path)
    SB.run(store, cfg)
    before = _tables(store)
    SB.run(store, cfg)
    assert _tables(store) == before                  # same rowids: no row rewritten by a run with nothing new
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        assert [r[1] for r in ro.execute("PRAGMA table_info(scoreboard_daily)")] == \
               ["line", "symbol", "date", "value", "shadow_value", "flows"]
        assert [r[1] for r in ro.execute("PRAGMA table_info(scoreboard_lines)")] == \
               ["line", "symbol", "since", "go_live", "benchmark", "last_date", "value", "shadow_value", "flows",
                "codes", "sources"]
        assert ro.execute("SELECT line, symbol, date, value, shadow_value, flows FROM scoreboard_daily "
                          "WHERE line = 'picks' ORDER BY date").fetchall() == \
               [("picks", "", "2026-12-01", 100.0, 100.0, 100.0), ("picks", "", "2026-12-02", 120.0, 110.0, 100.0),
                ("picks", "", "2026-12-03", 140.0, 120.0, 100.0)]
    finally:
        ro.close()
    with pytest.raises(sqlite3.IntegrityError):              # the views' line names are the three, nothing else
        store.conn.execute("INSERT INTO scoreboard_lines_raw (line, symbol, since, go_live, benchmark, last_date, "
                           "value, shadow_value, flows) VALUES ('total', '', 'a', 'b', 'c', 'd', 0, 0, 0)")

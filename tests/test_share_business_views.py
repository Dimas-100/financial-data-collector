"""A position's share of its Fidelity account by day, each name's share of the household, and a company's margin and
growth by period (migration 0045: three views, nothing stored; stage 2 of Claude OS's stock page).

Fixtures are invented: three accounts with invented labels, two at Fidelity and one at another broker, and invented
quantities and figures for widely held symbols.
"""
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector.derive import figures, history
from financial_data_collector.models import AccountRef, CashRow, LineItem, PositionRow, Snapshot
from financial_data_collector.store import Store

BROKERAGE = AccountRef("Test brokerage", "brokerage", "fidelity", "brokerage")
ROTH = AccountRef("Test retirement", "roth", "fidelity", "roth_ira")
TRADING = AccountRef("Test trading", "brokerage", "otherbroker", "brokerage")    # same type, another institution
D1, D2, D3 = "2026-11-18", "2026-11-19", "2026-11-20"

SHARE_COLUMNS = ["as_of_date", "account_type", "symbol", "market_value", "account_total", "share", "basis",
                 "unexplained"]
HOUSEHOLD_COLUMNS = ["as_of_date", "symbol", "market_value", "household_total", "share"]
BUSINESS_COLUMNS = ["symbol", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "revenue",
                    "operating_income", "fcf", "op_margin", "revenue_yoy"]


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _ids(store: Store) -> tuple[int, int, int]:
    return tuple(store.upsert_account(a, D1) for a in (BROKERAGE, ROTH, TRADING))


def _replay(store: Store) -> tuple[int, int, int]:
    """What the replay would have written for two days of the three accounts (holdings at the close, cash, and one
    unexplained change in the brokerage and one in the trading account)."""
    b, r, t = _ids(store)
    store.replace_rows("holdings_daily", history.HOLDINGS_COLUMNS, [
        (D1, b, "AAPL", 10.0, 100.0, 1000.0, "snapshot"), (D1, b, "MSFT", 5.0, 200.0, 1000.0, "snapshot"),
        (D2, b, "AAPL", 10.0, 110.0, 1100.0, "reconstructed"), (D2, b, "MSFT", 5.0, 180.0, 900.0, "reconstructed"),
        (D1, r, "SPY", 4.0, 500.0, 2000.0, "snapshot"), (D2, r, "SPY", 4.0, 400.0, 1600.0, "snapshot"),
        (D1, t, "AAPL", 50.0, 100.0, 5000.0, "snapshot"), (D2, t, "AAPL", 50.0, 110.0, 5500.0, "snapshot")])
    store.replace_rows("cash_daily", history.CASH_COLUMNS, [
        (D1, b, 500.0, "snapshot"), (D2, b, 500.0, "reconstructed"),
        (D1, r, 0.0, "snapshot"), (D2, r, 400.0, "reconstructed"),          # its holdings a statement, its cash not
        (D1, t, 1000.0, "snapshot"), (D2, t, 1000.0, "snapshot")])
    store.replace_rows("unexplained_daily", history.UNEXPLAINED_COLUMNS,
                       [(D2, b, 200.0, 0.0, 200.0), (D1, t, 700.0, 0.0, 700.0)])
    return b, r, t


def _shares(store: Store, where: str = "", args: tuple = ()) -> list[tuple]:
    return [tuple(r) for r in store.query(
        f"SELECT * FROM position_share_daily {where} ORDER BY as_of_date, account_type, symbol", args)]


# ---- the columns, read the way Claude OS reads them --------------------------------------------------------------

def test_the_three_views_and_their_columns_read_read_only(store: Store):
    _replay(store)
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        def cols(view):
            return [r[1] for r in ro.execute(f"PRAGMA table_info({view})")]

        assert cols("position_share_daily") == SHARE_COLUMNS
        assert cols("household_shares") == HOUSEHOLD_COLUMNS
        assert cols("business_periods") == BUSINESS_COLUMNS
        assert {r[0] for r in ro.execute("SELECT type FROM sqlite_master WHERE name IN ('position_share_daily', "
                                         "'household_shares', 'business_periods')")} == {"view"}
        assert ro.execute("SELECT COUNT(*) FROM position_share_daily").fetchone()[0] == 6
        with pytest.raises(sqlite3.OperationalError):           # the connection itself refuses a write
            ro.execute("DELETE FROM holdings_daily")
    finally:
        ro.close()


# ---- position_share_daily ----------------------------------------------------------------------------------------

def test_a_position_is_a_share_of_its_fidelity_account_with_its_cash(store: Store):
    _replay(store)
    assert _shares(store) == [
        (D1, "brokerage", "AAPL", 1000.0, 2500.0, 0.4, "snapshot", 0),
        (D1, "brokerage", "MSFT", 1000.0, 2500.0, 0.4, "snapshot", 0),
        (D1, "roth_ira", "SPY", 2000.0, 2000.0, 1.0, "snapshot", 0),
        (D2, "brokerage", "AAPL", 1100.0, 2500.0, 0.44, "reconstructed", 1),
        (D2, "brokerage", "MSFT", 900.0, 2500.0, 0.36, "reconstructed", 1),
        (D2, "roth_ira", "SPY", 1600.0, 2000.0, 0.8, "reconstructed", 0)]


def test_the_shares_and_the_cash_make_the_whole_account_each_day(store: Store):
    b, r, _ = _replay(store)
    cash = {(d, a): c for d, a, c in store.query("SELECT as_of_date, account_id, amount FROM cash_daily")}
    kind = {b: "brokerage", r: "roth_ira"}
    for (day, aid), amount in cash.items():
        if aid not in kind:
            continue
        rows = store.query("SELECT share, account_total FROM position_share_daily WHERE as_of_date = ? "
                           "AND account_type = ?", (day, kind[aid]))
        assert rows, (day, kind[aid])
        total = rows[0]["account_total"]
        assert sum(x["share"] for x in rows) + amount / total == pytest.approx(1.0), (day, kind[aid])


def test_the_other_institution_is_never_in_an_account_share(store: Store):
    _replay(store)
    # the trading account is a 'brokerage' too: neither its 50 AAPL nor its cash reach the Fidelity brokerage's row,
    # and its unexplained change on D1 flags nothing
    assert tuple(store.query("SELECT market_value, account_total, unexplained FROM position_share_daily "
                             "WHERE as_of_date = ? AND account_type = 'brokerage' AND symbol = 'AAPL'", (D1,))[0]) == \
           (1000.0, 2500.0, 0)
    assert {r[0] for r in store.query("SELECT DISTINCT account_type FROM position_share_daily")} == \
           {"brokerage", "roth_ira"}
    assert store.query("SELECT COUNT(*) FROM position_share_daily WHERE market_value >= 5000")[0][0] == 0


def test_an_unexplained_day_is_flagged_on_that_account_and_day_only(store: Store):
    _replay(store)
    flags = {(r[0], r[1]): r[2] for r in store.query(
        "SELECT as_of_date, account_type, MAX(unexplained) FROM position_share_daily GROUP BY 1, 2")}
    assert flags == {(D1, "brokerage"): 0, (D1, "roth_ira"): 0, (D2, "brokerage"): 1, (D2, "roth_ira"): 0}


def test_two_fidelity_accounts_of_one_type_are_one_account_row(store: Store):
    b, _, _ = _replay(store)
    second = store.upsert_account(AccountRef("Test brokerage two", "brokerage", "fidelity", "brokerage"), D1)
    store.conn.execute("INSERT INTO holdings_daily VALUES (?, ?, 'AAPL', 1.0, 100.0, 100.0, 'snapshot')", (D1, second))
    store.conn.execute("INSERT INTO cash_daily VALUES (?, ?, 400.0, 'snapshot')", (D1, second))
    store.conn.commit()
    assert _shares(store, "WHERE as_of_date = ? AND account_type = 'brokerage'", (D1,)) == [
        (D1, "brokerage", "AAPL", 1100.0, 3000.0, pytest.approx(1100 / 3000), "snapshot", 0),
        (D1, "brokerage", "MSFT", 1000.0, 3000.0, pytest.approx(1000 / 3000), "snapshot", 0)]


def test_a_holding_with_no_close_has_no_value_and_no_share(store: Store):
    b, _, _ = _replay(store)
    store.conn.execute("INSERT INTO holdings_daily VALUES (?, ?, 'KO', 3.0, NULL, NULL, 'snapshot')", (D1, b))
    store.conn.commit()
    assert _shares(store, "WHERE as_of_date = ? AND symbol = 'KO'", (D1,)) == \
           [(D1, "brokerage", "KO", None, 2500.0, None, "snapshot", 0)]


def test_an_account_whose_total_is_not_above_zero_has_no_share(store: Store):
    b, _, _ = _replay(store)
    store.conn.execute("UPDATE cash_daily SET amount = -2000.0 WHERE as_of_date = ? AND account_id = ?", (D1, b))
    store.conn.commit()
    assert [r[4:6] for r in _shares(store, "WHERE as_of_date = ? AND account_type = 'brokerage'", (D1,))] == \
           [(0.0, None), (0.0, None)]


# ---- household_shares --------------------------------------------------------------------------------------------

def _statements(store: Store) -> None:
    """The broker statements of the same two days, which portfolio_daily totals. Valued at export time, so on D2 they
    differ from the replay's closes (AAPL at 112 and 113 against its close of 110)."""
    store.write_snapshot(Snapshot(D1, "snaptrade", [
        PositionRow(BROKERAGE, "AAPL", None, 10, 100.0, 1000.0), PositionRow(BROKERAGE, "MSFT", None, 5, 200.0, 1000.0),
        PositionRow(ROTH, "SPY", None, 4, 500.0, 2000.0), PositionRow(TRADING, "AAPL", None, 50, 100.0, 5000.0)],
        [CashRow(BROKERAGE, 500.0), CashRow(ROTH, 0.0), CashRow(TRADING, 1000.0)]))
    store.write_snapshot(Snapshot(D2, "snaptrade", [
        PositionRow(BROKERAGE, "AAPL", None, 10, 112.0, 1120.0), PositionRow(BROKERAGE, "MSFT", None, 5, 180.0, 900.0),
        PositionRow(ROTH, "SPY", None, 4, 400.0, 1600.0), PositionRow(TRADING, "AAPL", None, 50, 113.0, 5650.0)],
        [CashRow(BROKERAGE, 500.0), CashRow(ROTH, 400.0), CashRow(TRADING, 1000.0)]))


def _household(store: Store) -> list[tuple]:
    return [tuple(r) for r in store.query("SELECT * FROM household_shares ORDER BY symbol")]


def test_household_shares_are_fidelity_holdings_over_the_replays_household_total(store: Store):
    _replay(store)
    _statements(store)
    assert store.query("SELECT total FROM portfolio_daily WHERE as_of_date = ?", (D2,))[0][0] == 11170.0
    # the bottom is the replay's, at the same closes as the top: 2000 + 500 + 1600 + 400 at Fidelity, 5500 + 1000 at
    # the other broker, never the statements' 11170; the top is the Fidelity accounts' holding alone (the brokerage's
    # 10 AAPL, never the other broker's 50)
    assert _household(store) == [(D2, "AAPL", 1100.0, 11000.0, pytest.approx(0.1)),
                                 (D2, "MSFT", 900.0, 11000.0, pytest.approx(900 / 11000)),
                                 (D2, "SPY", 1600.0, 11000.0, pytest.approx(1600 / 11000))]


def test_another_brokers_position_raises_the_household_total_and_not_the_symbols_value(store: Store):
    _, _, t = _replay(store)
    _statements(store)
    store.conn.execute("INSERT INTO holdings_daily VALUES (?, ?, 'MSFT', 10.0, 180.0, 1800.0, 'snapshot')", (D2, t))
    store.conn.execute("INSERT INTO holdings_daily VALUES (?, ?, 'TSLA', 2.0, 300.0, 600.0, 'snapshot')", (D2, t))
    store.conn.commit()
    got = {r[1]: r for r in _household(store)}
    assert sorted(got) == ["AAPL", "MSFT", "SPY"]            # a symbol held only at the other broker has no row
    assert got["MSFT"] == (D2, "MSFT", 900.0, 13400.0, pytest.approx(900 / 13400))   # 11000 + 1800 + 600
    assert got["AAPL"][2:4] == (1100.0, 13400.0)


def test_a_newest_statement_of_one_account_still_shares_out_the_whole_household(store: Store):
    # D3: only the retirement account sent a statement, so portfolio_daily totals it alone (1640); the replay has
    # every account that day, and that whole household is the bottom, so no share is overstated
    b, r, t = _replay(store)
    _statements(store)
    store.write_snapshot(Snapshot(D3, "snaptrade", [PositionRow(ROTH, "SPY", None, 4, 410.0, 1640.0)], []))
    for row in ((D3, b, "AAPL", 10.0, 120.0, 1200.0, "reconstructed"), (D3, b, "MSFT", 5.0, 190.0, 950.0,
                "reconstructed"), (D3, r, "SPY", 4.0, 410.0, 1640.0, "snapshot"),
                (D3, t, "AAPL", 50.0, 120.0, 6000.0, "reconstructed")):
        store.conn.execute("INSERT INTO holdings_daily VALUES (?, ?, ?, ?, ?, ?, ?)", row)
    for row in ((D3, b, 500.0, "reconstructed"), (D3, r, 400.0, "reconstructed"), (D3, t, 1000.0, "reconstructed")):
        store.conn.execute("INSERT INTO cash_daily VALUES (?, ?, ?, ?)", row)
    store.conn.commit()
    assert store.query("SELECT total FROM portfolio_daily WHERE as_of_date = ?", (D3,))[0][0] == 1640.0
    assert _household(store) == [(D3, "AAPL", 1200.0, 11690.0, pytest.approx(1200 / 11690)),
                                 (D3, "MSFT", 950.0, 11690.0, pytest.approx(950 / 11690)),
                                 (D3, "SPY", 1640.0, 11690.0, pytest.approx(1640 / 11690))]


def test_household_shares_hold_only_the_newest_statement_day_and_nothing_without_it(store: Store):
    _replay(store)
    assert _household(store) == []                         # no statement: no day to share out
    _statements(store)
    assert {r[0] for r in _household(store)} == {D2}
    # a newer statement the replay has not reached yet: that day is the newest, and it has nothing to share out yet
    store.write_snapshot(Snapshot(D3, "snaptrade", [PositionRow(ROTH, "SPY", None, 4, 410.0, 1640.0)], []))
    assert _household(store) == []


# ---- business_periods --------------------------------------------------------------------------------------------

SAMPLE_CIK, OTHER_CIK = "0000000001", "0000000002"


def _company(store: Store, symbol: str, cik: str) -> None:
    store.upsert_security(symbol, "SAMPLE CO", "stock", "2026-01-01")
    store.set_security_cik(symbol, cik, "Sample Corp")


def _li(line_item: str, value: float, period_end: str, fy: int, fq: int | None, kind: str = "quarter") -> LineItem:
    return LineItem(line_item, kind, "2020-01-01", period_end, fy, fq if kind == "quarter" else None, value,
                    "SampleConcept", "2026-02-01", "0000000001-26-000001")


QUARTERS = [  # (period_end, fiscal year, quarter, revenue, operating income)
    ("2024-03-31", 2024, 1, 100.0, 20.0), ("2024-06-30", 2024, 2, 0.0, -5.0),
    ("2024-09-30", 2024, 3, 120.0, 30.0), ("2024-12-31", 2024, 4, 130.0, 26.0),
    ("2025-03-31", 2025, 1, 110.0, 33.0), ("2025-06-30", 2025, 2, 150.0, 30.0),
    ("2025-09-30", 2025, 3, 132.0, None), ("2025-12-31", 2025, 4, 156.0, 39.0)]


def _business(store: Store) -> None:
    _company(store, "AAPL", SAMPLE_CIK)
    items = []
    for end, fy, fq, rev, op in QUARTERS:
        items.append(_li("revenue", rev, end, fy, fq))
        if op is not None:
            items.append(_li("operating_income", op, end, fy, fq))
    items += [_li("ocf", 30.0, "2024-03-31", 2024, 1), _li("capex", 10.0, "2024-03-31", 2024, 1),
              _li("ocf", 40.0, "2025-03-31", 2025, 1), _li("capex", 15.0, "2025-03-31", 2025, 1),
              _li("operating_income", 15.0, "2023-12-31", 2023, 4),            # a period with no revenue filed
              _li("revenue", 350.0, "2024-12-31", 2024, None, "annual"),
              _li("operating_income", 71.0, "2024-12-31", 2024, None, "annual"),
              _li("revenue", 548.0, "2025-12-31", 2025, None, "annual"),
              _li("operating_income", 140.0, "2025-12-31", 2025, None, "annual")]
    store.replace_line_items(SAMPLE_CIK, items)


def _periods(store: Store, symbol: str = "AAPL", kind: str = "quarter") -> dict[str, dict]:
    return {r["period_end"]: dict(r) for r in store.query(
        "SELECT * FROM business_periods WHERE symbol = ? AND period_kind = ?", (symbol, kind))}


def test_business_periods_carry_the_three_lines_their_margin_and_their_growth(store: Store):
    _business(store)
    q = _periods(store)
    assert sorted(q) == ["2023-12-31"] + [end for end, *_ in QUARTERS]          # one row per period, nothing doubled
    assert (q["2024-03-31"]["fiscal_year"], q["2024-03-31"]["fiscal_quarter"]) == (2024, 1)
    assert (q["2024-03-31"]["revenue"], q["2024-03-31"]["operating_income"], q["2024-03-31"]["fcf"]) == \
           (100.0, 20.0, 20.0)
    assert q["2024-03-31"]["op_margin"] == pytest.approx(0.2)
    assert q["2024-03-31"]["revenue_yoy"] is None                              # no fiscal 2023 first quarter
    assert q["2025-03-31"]["fcf"] == 25.0
    assert q["2025-03-31"]["op_margin"] == pytest.approx(0.3)
    assert q["2025-03-31"]["revenue_yoy"] == pytest.approx(0.1)                # 110 over 100
    assert q["2025-09-30"]["revenue_yoy"] == pytest.approx(0.1)                # 132 over 120
    assert q["2025-12-31"]["revenue_yoy"] == pytest.approx(0.2)                # 156 over 130
    assert q["2025-12-31"]["op_margin"] == pytest.approx(0.25)
    assert q["2025-06-30"]["fcf"] is None
    a = _periods(store, kind="annual")
    assert sorted(a) == ["2024-12-31", "2025-12-31"]
    assert (a["2025-12-31"]["fiscal_year"], a["2025-12-31"]["fiscal_quarter"]) == (2025, None)
    assert a["2025-12-31"]["op_margin"] == pytest.approx(140 / 548)
    assert a["2025-12-31"]["revenue_yoy"] == pytest.approx(548 / 350 - 1)       # the prior fiscal year
    assert a["2024-12-31"]["revenue_yoy"] is None


def test_business_periods_are_null_where_revenue_is_zero_or_missing(store: Store):
    _business(store)
    q = _periods(store)
    assert q["2024-06-30"]["op_margin"] is None                                # revenue 0: no margin
    assert q["2025-06-30"]["revenue_yoy"] is None                              # its prior quarter's revenue is 0
    assert q["2025-06-30"]["op_margin"] == pytest.approx(0.2)
    assert q["2025-09-30"]["op_margin"] is None                                # no operating income filed
    assert (q["2023-12-31"]["revenue"], q["2023-12-31"]["op_margin"], q["2023-12-31"]["revenue_yoy"]) == \
           (None, None, None)                                                  # operating income alone
    assert q["2024-12-31"]["revenue_yoy"] is None                              # its prior has no revenue at all
    assert q["2024-06-30"]["revenue_yoy"] is None


def test_the_prior_year_is_the_same_fiscal_quarter_ending_a_year_earlier(store: Store):
    # SEC's fiscal labels are sometimes wrong: two periods labelled fiscal 2024 Q2, and labels a year apart whose
    # periods are not. The prior is the same fiscal quarter of the year before that ends within 10 days of the same
    # date a year earlier (figures.YEAR_AGO_DAYS), or there is none.
    _company(store, "KO", OTHER_CIK)
    store.replace_line_items(OTHER_CIK, [
        _li("revenue", 200.0, "2025-06-30", 2025, 2),
        _li("revenue", 100.0, "2024-06-30", 2024, 2), _li("revenue", 50.0, "2023-06-30", 2024, 2),
        _li("revenue", 300.0, "2025-09-30", 2025, 3), _li("revenue", 150.0, "2024-09-19", 2024, 3),   # 11 days off
        _li("revenue", 400.0, "2025-12-31", 2025, 4), _li("revenue", 200.0, "2024-12-21", 2024, 4)])  # 10 days off
    q = _periods(store, "KO")
    assert len(store.query("SELECT 1 FROM business_periods WHERE symbol = 'KO' AND period_end = '2025-06-30'")) == 1
    assert q["2025-06-30"]["revenue_yoy"] == pytest.approx(1.0)                # 200 over the 100 a year before
    assert q["2025-09-30"]["revenue_yoy"] is None
    assert q["2025-12-31"]["revenue_yoy"] == pytest.approx(1.0)
    assert figures.YEAR_AGO_DAYS == 10       # the view writes this 10 itself: change the two together


def test_a_leap_day_period_end_looks_back_to_28_february(store: Store):
    # figures._year_before's rule: 2024-02-29 a year earlier is 2023-02-28, so a period ending 2023-02-18 is 10 days
    # off and counts (SQLite's own date arithmetic would say 2023-03-01, 11 days off)
    _company(store, "KO", OTHER_CIK)
    store.replace_line_items(OTHER_CIK, [_li("revenue", 300.0, "2024-02-29", 2024, 4),
                                         _li("revenue", 200.0, "2023-02-18", 2023, 4)])
    assert _periods(store, "KO")["2024-02-29"]["revenue_yoy"] == pytest.approx(0.5)


def test_a_period_is_labelled_by_its_revenue_line_else_the_next_line_that_has_it(store: Store):
    # the fiscal label of a computed fcf row is its ocf's, and it can disagree with revenue's for the same period end
    _company(store, "KO", OTHER_CIK)
    store.replace_line_items(OTHER_CIK, [
        _li("revenue", 200.0, "2025-06-30", 2025, 2),
        _li("ocf", 50.0, "2025-06-30", 2026, 1), _li("capex", 20.0, "2025-06-30", 2026, 1),
        _li("ocf", 60.0, "2025-09-30", 2026, 1), _li("capex", 20.0, "2025-09-30", 2026, 1)])
    q = _periods(store, "KO")
    assert (q["2025-06-30"]["fiscal_year"], q["2025-06-30"]["fiscal_quarter"], q["2025-06-30"]["fcf"]) == (2025, 2, 30.0)
    assert (q["2025-09-30"]["fiscal_year"], q["2025-09-30"]["fiscal_quarter"], q["2025-09-30"]["revenue"]) == \
           (2026, 1, None)

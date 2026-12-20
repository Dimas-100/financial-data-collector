"""The speculation section's combined share against its cap (migration 0047; investing decisions.md 2026-11-22),
and since 2026-12-12 ("small bets", migration 0061) of the base the section names: the household, or the Fidelity
brokerage account. Fixtures are the invented accounts and days of test_share_business_views: on D2 the household
(every account, holdings at the close plus cash) is 11,000.00; the Fidelity brokerage holds AAPL 1,100.00 and MSFT
900.00 with 500.00 cash (2,500.00 in all), the Fidelity retirement account SPY 1,600.00 with 400.00 cash, and another
broker's brokerage-type account holds AAPL too, which never counts in a symbol's value."""
import sqlite3

import pytest

from financial_data_collector.models import SpeculationCap
from test_share_business_views import D2, _replay, _statements, store  # noqa: F401  (store is a fixture)

COLUMNS = ["as_of_date", "household_total", "market_value", "share", "cap", "over_cap", "members", "base",
           "base_total"]


def _row(s) -> tuple | None:
    rows = [tuple(r) for r in s.query("SELECT * FROM speculation_share")]
    assert len(rows) <= 1
    return rows[0] if rows else None


def test_the_view_and_its_columns_read_read_only(store):
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        assert [r[1] for r in ro.execute("PRAGMA table_info(speculation_share)")] == COLUMNS
    finally:
        ro.close()


def test_combined_share_under_the_cap(store):
    _replay(store)
    _statements(store)
    assert store.replace_speculation_members(SpeculationCap(20.0, ("AAPL", "MSFT", "DIS"))) == 3
    day, total, value, share, cap, over, members, base, base_total = _row(store)
    assert (day, total, value, cap, over, members) == (D2, 11000.0, 2000.0, 20.0, 0, 3)   # DIS not held: 0
    assert (base, base_total) == ("household", 11000.0)                       # an older file: the household
    assert share == pytest.approx(2000.0 / 11000.0)


def test_combined_share_over_the_cap(store):
    _replay(store)
    _statements(store)
    store.replace_speculation_members(SpeculationCap(4.0, ("AAPL",)))
    day, total, value, share, cap, over, members, base, base_total = _row(store)
    assert (value, over) == (1100.0, 1)                       # the other broker's AAPL is not in the value


def test_no_household_day_no_row(store):
    _replay(store)                                            # no statement: no day to read the household on
    store.replace_speculation_members(SpeculationCap(4.0, ("AAPL",)))
    assert _row(store) is None


def test_no_section_no_row(store):
    _replay(store)
    _statements(store)
    assert store.replace_speculation_members(None) == 0
    assert _row(store) is None


def test_members_are_replaced_exactly(store):
    store.replace_speculation_members(SpeculationCap(4.0, ("AAPL", "MSFT")))
    store.replace_speculation_members(SpeculationCap(4.0, ("MSFT",)))
    assert [tuple(r) for r in store.query("SELECT symbol, cap FROM speculation_members_raw")] == [("MSFT", 4.0)]


# --- small bets (investing decisions.md 2026-12-12, migration 0061): a percent of the Fidelity brokerage account

def test_small_bets_of_the_brokerage_sum_the_counted_name(store):
    _replay(store)
    _statements(store)
    # DIS not held; MSFT stands for PFE: a brokerage entry counted toward the cap
    assert store.replace_speculation_members(SpeculationCap(8.0, ("DIS",), "brokerage", ("MSFT",))) == 2
    day, total, value, share, cap, over, members, base, base_total = _row(store)
    assert (day, total, value, cap, over, members, base, base_total) == (
        D2, 11000.0, 900.0, 8.0, 1, 2, "brokerage", 2500.0)
    assert share == pytest.approx(900.0 / 2500.0)
    assert sorted(tuple(r) for r in store.query("SELECT symbol, cap, base FROM speculation_members_raw")) == [
        ("DIS", 8.0, "brokerage"), ("MSFT", 8.0, "brokerage")]


def test_a_brokerage_base_counts_the_brokerage_account_only(store):
    _replay(store)
    _statements(store)
    # AAPL is held at another broker too (never counted) and SPY only in the retirement account (not the brokerage)
    store.replace_speculation_members(SpeculationCap(50.0, ("AAPL", "SPY"), "brokerage"))
    day, total, value, share, cap, over, members, base, base_total = _row(store)
    assert (value, base_total, over, members) == (1100.0, 2500.0, 0, 2)
    assert share == pytest.approx(0.44)
    store.replace_speculation_members(SpeculationCap(50.0, ("AAPL", "SPY")))   # the household: every Fidelity account
    assert _row(store)[2] == 2700.0 and _row(store)[8] == 11000.0


def test_a_brokerage_base_of_zero_has_no_share(store):
    b, _, _ = _replay(store)
    _statements(store)
    store.conn.execute("UPDATE holdings_daily SET market_value = 0 WHERE account_id = ? AND as_of_date = ?", (b, D2))
    store.conn.execute("UPDATE cash_daily SET amount = 0 WHERE account_id = ? AND as_of_date = ?", (b, D2))
    store.conn.commit()
    store.replace_speculation_members(SpeculationCap(8.0, ("AAPL",), "brokerage"))
    day, total, value, share, cap, over, members, base, base_total = _row(store)
    assert (value, base_total, share, over, total) == (0.0, 0.0, None, None, 11000.0 - 2500.0)


def test_no_brokerage_account_that_day_has_no_base_total_and_no_share(store):
    b, _, _ = _replay(store)
    _statements(store)
    store.conn.execute("DELETE FROM holdings_daily WHERE account_id = ? AND as_of_date = ?", (b, D2))
    store.conn.execute("DELETE FROM cash_daily WHERE account_id = ? AND as_of_date = ?", (b, D2))
    store.conn.commit()
    store.replace_speculation_members(SpeculationCap(8.0, ("AAPL",), "brokerage"))
    day, total, value, share, cap, over, members, base, base_total = _row(store)
    assert (day, value, base_total, share, over, base) == (D2, 0.0, None, None, None, "brokerage")

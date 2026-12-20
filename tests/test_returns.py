"""The return line of the Fidelity accounts (derive/returns.py): synthetic values and flows only."""
from __future__ import annotations

import pytest

from financial_data_collector.derive import returns as R


def test_a_deposit_is_never_a_return():
    values = [("2026-01-02", 100.0), ("2026-01-05", 1100.0), ("2026-01-06", 1111.0)]
    flows = [("2026-01-02", 100.0), ("2026-01-05", 1000.0)]
    days = R.scope_days(values, flows, bench=[])
    assert [d.flow for d in days] == [100.0, 1000.0, 0.0]
    assert [d.invested for d in days] == [100.0, 1100.0, 1100.0]
    assert days[1].twr_index == pytest.approx(1.0)              # 100 + 1000 deposited, 1100 held: no gain
    assert days[2].twr_index == pytest.approx(1111 / 1100)


def test_flows_on_a_closed_day_count_on_the_next_valued_day():
    values = [("2026-01-02", 100.0), ("2026-01-05", 300.0)]
    flows = [("2026-01-02", 100.0), ("2026-01-03", 200.0)]       # a Saturday deposit
    days = R.scope_days(values, flows, bench=[])
    assert days[1].flow == 200.0 and days[1].twr_index == pytest.approx(1.0)


def test_a_days_money_in_and_out_is_netted_first():
    # one session's flows are added up before they are called a deposit or a withdrawal: 50 in and 150 out is 100 out
    values = [("2026-01-02", 500.0), ("2026-01-05", 400.0)]
    flows = [("2026-01-02", 500.0), ("2026-01-05", -150.0), ("2026-01-05", 50.0)]
    d = R.scope_days(values, flows, bench=[])[1]
    assert (d.deposits, d.withdrawals, d.flow) == (0.0, -100.0, -100.0)
    assert d.twr_index == pytest.approx(1.0)


def test_a_same_day_pair_is_no_deposit_and_no_withdrawal():
    # cash moved between an account's own pockets (+X and -X the same day), or between the two accounts in the
    # `fidelity` scope: nothing came in and nothing left
    values = [("2026-11-05", 5000.0), ("2026-11-06", 5050.0)]
    flows = [("2026-11-05", 5000.0), ("2026-11-06", 4000.0), ("2026-11-06", -4000.0)]
    d = R.scope_days(values, flows, bench=[])[1]
    assert (d.deposits, d.withdrawals, d.flow, d.invested) == (0.0, 0.0, 0.0, 5000.0)
    assert d.twr_index == pytest.approx(1.01)


def test_a_withdrawal_leaves_at_the_end_of_the_day():
    # 1,000 gains 1% and 990 is taken out: the day's return is 1% on the 1,000 that earned it, not 100% on the 10
    # left (money out is measured against what was there that morning; money in is in the base from the start)
    values = [("2026-01-02", 1000.0), ("2026-01-05", 20.0)]
    flows = [("2026-01-02", 1000.0), ("2026-01-05", -990.0)]
    assert R.scope_days(values, flows, bench=[])[1].twr_index == pytest.approx(1.01)
    values = [("2026-01-02", 1000.0), ("2026-01-05", 55.0)]
    flows = [("2026-01-02", 1000.0), ("2026-01-05", -995.0)]
    assert R.scope_days(values, flows, bench=[])[1].twr_index == pytest.approx(1.05)
    # everything taken out: the day still has its return, and the account ends empty
    values = [("2026-01-02", 1000.0), ("2026-01-05", 0.0)]
    flows = [("2026-01-02", 1000.0), ("2026-01-05", -1010.0)]
    assert R.scope_days(values, flows, bench=[])[1].twr_index == pytest.approx(1.01)


def test_the_benchmark_stands_still_while_the_scope_is_empty():
    # the account is emptied, the index fund doubles, the account is funded again: the benchmark's index must not
    # count growth over days the account held nothing (its own index stands still on them too). On the day the money
    # comes back the benchmark starts again from that day's close, as it did on the first day: the deposit could
    # not have been in it that morning.
    values = [("2026-01-05", 100.0), ("2026-01-06", 0.0), ("2026-01-07", 0.0), ("2026-01-08", 100.0),
              ("2026-01-09", 110.0)]
    flows = [("2026-01-05", 100.0), ("2026-01-06", -100.0), ("2026-01-08", 100.0)]
    bench = [("2026-01-05", 10.0), ("2026-01-06", 10.0), ("2026-01-07", 20.0), ("2026-01-08", 21.0),
             ("2026-01-09", 23.1)]
    days = R.scope_days(values, flows, bench)
    assert [d.twr_index for d in days] == pytest.approx([1.0, 1.0, 1.0, 1.0, 1.1])
    assert [d.benchmark_index for d in days] == pytest.approx([1.0, 1.0, 1.0, 1.0, 1.1])
    assert days[-1].benchmark_value == pytest.approx(110.0)       # 100 bought on the 8th at 21, worth 110 at 23.1


def test_a_deposit_into_money_already_there_does_not_pause_the_benchmark():
    values = [("2026-01-05", 100.0), ("2026-01-06", 210.0)]
    flows = [("2026-01-05", 100.0), ("2026-01-06", 100.0)]
    bench = [("2026-01-05", 10.0), ("2026-01-06", 11.0)]
    assert R.scope_days(values, flows, bench)[1].benchmark_index == pytest.approx(1.1)


def test_a_tiny_base_never_makes_a_return():
    # a $0.19 account-verification deposit: the next day's $50 must not read as a 26,000% gain
    values = [("2024-07-16", 0.19), ("2024-07-17", 0.0), ("2024-07-18", 50.0), ("2024-07-19", 51.0)]
    flows = [("2024-07-16", 0.19), ("2024-07-17", -0.19), ("2024-07-18", 50.0)]
    days = R.scope_days(values, flows, bench=[])
    assert days[2].twr_index == pytest.approx(1.0)
    assert days[3].twr_index == pytest.approx(51 / 50)


def test_the_same_deposits_put_into_the_benchmark():
    values = [("2026-01-02", 100.0), ("2026-01-05", 210.0), ("2026-01-06", 220.0)]
    flows = [("2026-01-02", 100.0), ("2026-01-05", 100.0)]
    bench = [("2026-01-02", 10.0), ("2026-01-05", 11.0), ("2026-01-06", 12.1)]
    days = R.scope_days(values, flows, bench)
    # 10 units on the 2nd, 100/11 more on the 5th
    units = 10 + 100 / 11
    assert days[2].benchmark_value == pytest.approx(units * 12.1)
    assert days[2].benchmark_index == pytest.approx(1.21)
    assert days[2].benchmark_close_date == "2026-01-06"


def test_the_benchmark_uses_its_newest_close_and_says_which():
    values = [("2026-01-02", 100.0), ("2026-01-05", 100.0)]
    bench = [("2026-01-02", 10.0)]                               # a fund whose NAV for the 5th isn't out yet
    d = R.scope_days(values, [("2026-01-02", 100.0)], bench)[1]
    assert d.benchmark_value == pytest.approx(100.0) and d.benchmark_close_date == "2026-01-02"


def test_scopes_add_the_accounts_up_carrying_a_missing_day():
    a = [("2026-01-02", 100.0), ("2026-01-05", 110.0)]
    b = [("2026-01-05", 50.0)]                                   # opened later: nothing before
    assert R.combine([a, b]) == [("2026-01-02", 100.0), ("2026-01-05", 160.0)]
    c = [("2026-01-02", 10.0)]                                   # no row on the 5th: its last value carries
    assert R.combine([a, c]) == [("2026-01-02", 110.0), ("2026-01-05", 120.0)]


def test_xirr_of_one_deposit_a_year_later():
    rate = R.xirr([("2025-01-01", -100.0), ("2026-01-01", 110.0)])
    assert rate == pytest.approx(0.10, abs=1e-4)
    assert R.xirr([("2025-01-01", -100.0)]) is None
    assert R.xirr([("2025-01-01", 100.0), ("2026-01-01", 110.0)]) is None   # no sign change: no rate


def test_summary_annualizes_only_after_a_year():
    values = [("2025-01-02", 1000.0), ("2026-01-02", 1100.0)]
    flows = [("2025-01-02", 1000.0)]
    s = R.summary("fidelity", R.scope_days(values, flows, [("2025-01-02", 1.0), ("2026-01-02", 1.2)]), flows)
    assert (s.first_date, s.last_date, s.value, s.invested, s.gain) == ("2025-01-02", "2026-01-02", 1100.0, 1000.0, 100.0)
    assert s.twr == pytest.approx(0.10)
    assert s.twr_annual == pytest.approx(0.10, abs=1e-3)
    assert s.mwr_annual == pytest.approx(0.10, abs=1e-3)
    assert s.benchmark_value == pytest.approx(1200.0) and s.benchmark_mwr_annual == pytest.approx(0.20, abs=1e-3)
    short = R.summary("fidelity", R.scope_days(values[:1] + [("2025-03-01", 1050.0)], flows, []), flows)
    assert short.twr == pytest.approx(0.05) and short.twr_annual is None and short.mwr_annual is None


def test_yearly_flows():
    values = [("2024-07-18", 50.0), ("2025-02-03", 150.0), ("2026-01-05", 325.0), ("2026-01-06", 300.0)]
    flows = [("2024-07-18", 50.0), ("2025-02-03", 100.0), ("2026-01-05", 175.0), ("2026-01-06", -25.0)]
    years = R.yearly(R.scope_days(values, flows, []))
    assert [(y.year, y.deposits, y.withdrawals, y.net, y.deposited_to_date) for y in years] == [
        ("2024", 50.0, 0.0, 50.0, 50.0), ("2025", 100.0, 0.0, 100.0, 150.0), ("2026", 175.0, -25.0, 150.0, 300.0)]


def test_each_years_return_is_its_own_and_the_benchmarks_beside_it():
    """The page's "Year by year" table: his time-weighted return and the benchmark's for each calendar year, the
    first year from the first deposit and the current one to date (both `partial`)."""
    values = [("2024-07-18", 100.0), ("2024-12-31", 110.0),            # +10% in the first, partial year
              ("2025-01-02", 110.0), ("2025-12-31", 132.0),            # +20% in a whole year
              ("2026-01-02", 132.0), ("2026-03-02", 125.4)]            # -5% so far
    bench = [("2024-07-18", 10.0), ("2024-12-31", 10.5), ("2025-01-02", 10.5), ("2025-12-31", 11.55),
             ("2026-01-02", 11.55), ("2026-03-02", 11.55)]
    years = R.yearly(R.scope_days(values, [("2024-07-18", 100.0)], bench))
    assert [y.year for y in years] == ["2024", "2025", "2026"]
    assert [y.twr_year for y in years] == [pytest.approx(0.10), pytest.approx(0.20), pytest.approx(-0.05)]
    assert [y.benchmark_twr_year for y in years] == [pytest.approx(0.05), pytest.approx(0.10), pytest.approx(0.0)]
    assert [y.year_end_value for y in years] == [110.0, 132.0, 125.4]
    assert [(y.first_date, y.last_date) for y in years] == [("2024-07-18", "2024-12-31"), ("2025-01-02", "2025-12-31"),
                                                            ("2026-01-02", "2026-03-02")]
    assert [y.partial for y in years] == [1, 0, 1]                     # 2025 runs first session to last
    # with no benchmark close the benchmark's year is None, never 0
    assert R.yearly(R.scope_days(values, [("2024-07-18", 100.0)], []))[1].benchmark_twr_year is None


def test_a_day_whose_close_is_not_final_is_not_published(tmp_path):
    """Live 2026-12-02: the 8 PM export is stamped with the UTC date, so the replay already had a row for the 3rd,
    valued at the 2nd's closes. The line ends at the last session whose close is final (`through`)."""
    from financial_data_collector.store import Store

    store = Store.open(tmp_path / "w.db")
    c = store.conn
    c.execute("INSERT INTO accounts (label, institution, account_type, first_seen) VALUES "
              "('Sample IRA', 'fidelity', 'roth_ira', '2025-01-01')")
    (aid,) = c.execute("SELECT id FROM accounts").fetchone()
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        c.execute("INSERT INTO cash_daily VALUES (?,?,?,'snapshot')", (day, aid, 100.0))
    c.execute("INSERT INTO transactions (account_id, trade_date, type, amount, source, dedupe_key) "
              "VALUES (?,?,?,?,?,?)", (aid, "2026-12-01", "contribution", 100.0, "t", "k"))
    c.commit()
    R.rebuild(store, None, through="2026-12-02")
    days = [r[0] for r in store.query("SELECT date FROM portfolio_returns WHERE scope = 'roth_ira' ORDER BY date")]
    assert days == ["2026-12-01", "2026-12-02"]
    assert store.query("SELECT last_date FROM portfolio_return_summary WHERE scope = 'roth_ira'")[0][0] == "2026-12-02"
    R.rebuild(store, None)                                   # no clock given (a test, a hand call): every session
    assert store.query("SELECT COUNT(*) FROM portfolio_returns WHERE scope = 'roth_ira'")[0][0] == 3
    store.close()


def test_rebuild_publishes_the_three_views(tmp_path):
    from financial_data_collector.models import PriceBar
    from financial_data_collector.store import Store

    store = Store.open(tmp_path / "w.db")
    c = store.conn
    c.execute("INSERT INTO accounts (label, institution, account_type, first_seen) VALUES "
              "('Sample Taxable', 'fidelity', 'brokerage', '2025-01-01'), "
              "('Sample IRA', 'fidelity', 'roth_ira', '2025-01-01'), "
              "('Sample Trading', 'webull', 'brokerage', '2025-01-01')")
    ids = dict(c.execute("SELECT label, id FROM accounts").fetchall())
    for label, day, cash, units in (("Sample Taxable", "2025-01-02", 100.0, 0.0),
                                    ("Sample Taxable", "2026-01-05", 0.0, 2.0),
                                    ("Sample IRA", "2026-01-05", 50.0, 0.0),
                                    ("Sample Trading", "2026-01-05", 999.0, 0.0)):
        c.execute("INSERT INTO cash_daily VALUES (?,?,?,'reconstructed')", (day, ids[label], cash))
        if units:
            c.execute("INSERT INTO holdings_daily VALUES (?,?,?,?,?,?,'reconstructed')",
                      (day, ids[label], "VTI", units, 60.0, units * 60.0))
    for label, day, amount in (("Sample Taxable", "2025-01-02", 100.0), ("Sample IRA", "2026-01-05", 50.0),
                               ("Sample Trading", "2026-01-05", 999.0)):
        c.execute("INSERT INTO transactions (account_id, trade_date, type, amount, source, dedupe_key) "
                  "VALUES (?,?,?,?,?,?)", (ids[label], day, "contribution", amount, "t", f"{label}{day}"))
    c.commit()
    store.write_prices("FXAIX", [PriceBar("2025-01-02", 10.0, 10.0), PriceBar("2026-01-05", 11.0, 11.0)], "t")
    counts = R.rebuild(store, "FXAIX")
    # both days are sessions; picks and fidelity_invested (migration 0052) add one day, one scope and one year each
    assert counts == {"return days": 7, "return scopes": 5, "return years": 7}
    rows = store.query("SELECT scope, date, value, invested, twr_index, benchmark_value, complete "
                       "FROM portfolio_returns ORDER BY scope, date")
    by = {(r[0], r[1]): tuple(r[2:]) for r in rows}
    # webull never counted; the day's $50 deposit is in its base (flows arrive at the start of the day)
    assert by[("fidelity", "2026-01-05")][:3] == (170.0, 150.0, pytest.approx(1 + 20 / 150, abs=1e-6))
    assert by[("brokerage", "2026-01-05")][4] == 0                                   # VTI has no close that day
    s = {r[0]: tuple(r[1:]) for r in store.query(
        "SELECT scope, value, invested, gain, twr, twr_annual, benchmark FROM portfolio_return_summary")}
    assert s["fidelity"][:4] == (170.0, 150.0, 20.0, pytest.approx(20 / 150, abs=1e-6))
    assert s["fidelity"][5] == "FXAIX"
    years = store.query("SELECT scope, year, deposits, withdrawals, net, deposited_to_date, year_end_value, "
                        "twr_year, benchmark_twr_year, partial, first_date, last_date, benchmark_close_date, complete "
                        "FROM portfolio_flows_yearly WHERE scope = 'fidelity' ORDER BY year")
    assert [tuple(r) for r in years] == [
        ("fidelity", "2025", 100.0, 0.0, 100.0, 100.0, 100.0, 0.0, 0.0, 1, "2025-01-02", "2025-01-02",
         "2025-01-02", 1),
        ("fidelity", "2026", 50.0, 0.0, 50.0, 150.0, 170.0, pytest.approx(20 / 150, abs=1e-6),
         pytest.approx(0.1), 1, "2026-01-05", "2026-01-05", "2026-01-05", 0)]
    store.close()


def test_only_sessions_are_published_and_a_weekend_flow_rolls_on():
    values = [("2026-11-27", 100.0), ("2026-11-28", 100.0), ("2026-11-29", 2100.0), ("2026-11-30", 2110.0)]
    kept = R.sessions_only(values)
    assert [d for d, _ in kept] == ["2026-11-27", "2026-11-30"]
    days = R.scope_days(kept, [("2026-11-27", 100.0), ("2026-11-29", 2000.0)], [])
    assert days[1].flow == 2000.0 and days[1].twr_index == pytest.approx(1 + 10 / 2100)

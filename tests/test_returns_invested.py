"""The two invested-money scopes of the return line (migration 0052): `picks` and `fidelity_invested`, holdings only.
Synthetic accounts only. Sessions used: Mon 2026-01-05, Tue 01-06, Wed 01-07."""
from __future__ import annotations

import pytest

from financial_data_collector.derive import returns as R
from financial_data_collector.store import Store

D1, D2, D3 = "2026-01-05", "2026-01-06", "2026-01-07"


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "w.db")
    s.conn.execute("INSERT INTO accounts (label, institution, account_type, first_seen) VALUES "
                   "('Taxable', 'fidelity', 'brokerage', '2025-01-01'), "
                   "('IRA', 'fidelity', 'roth_ira', '2025-01-01'), "
                   "('Trading', 'webull', 'brokerage', '2025-01-01')")
    s.conn.commit()
    yield s
    s.close()


def _aid(store, label):
    return store.conn.execute("SELECT id FROM accounts WHERE label = ?", (label,)).fetchone()[0]


def put(store, label, day, cash, hold=0.0, symbol="X"):
    aid = _aid(store, label)
    store.conn.execute("INSERT OR REPLACE INTO cash_daily VALUES (?,?,?,'reconstructed')", (day, aid, cash))
    if hold:
        store.conn.execute("INSERT INTO holdings_daily VALUES (?,?,?,?,?,?,'reconstructed')",
                           (day, aid, symbol, 1.0, hold, hold))
    store.conn.commit()


_n = 0


def tx(store, label, day, kind, amount, symbol=None, description=""):
    global _n
    _n += 1
    store.conn.execute("INSERT INTO transactions (account_id, trade_date, type, symbol, description, amount, source, "
                       "dedupe_key) VALUES (?,?,?,?,?,?,?,?)",
                       (_aid(store, label), day, kind, symbol, description, amount, "t", f"k{_n}"))
    store.conn.commit()


def line(store, scope):
    return {r[0]: r[1:] for r in store.query(
        "SELECT date, value, deposits, withdrawals, invested, twr_index FROM portfolio_returns WHERE scope = ? "
        "ORDER BY date", (scope,))}


def test_a_buy_is_a_deposit_into_picks_not_a_gain(store):
    put(store, "Taxable", D1, 1000.0)
    tx(store, "Taxable", D1, "contribution", 1000.0)
    put(store, "Taxable", D2, 500.0, 500.0)                     # bought 500 of X: cash 500, holdings 500
    put(store, "Taxable", D3, 500.0, 550.0)                     # X +10%
    R.rebuild(store, None)
    days = line(store, "picks")
    assert sorted(days) == [D2, D3]                              # starts on the first day it held anything
    assert days[D2] == (500.0, 500.0, 0.0, 500.0, pytest.approx(1.0))
    assert days[D3][0] == 550.0 and days[D3][4] == pytest.approx(1.10)


def test_a_stock_dividend_counts_as_picks_return(store):
    put(store, "Taxable", D1, 0.0, 1000.0)
    put(store, "Taxable", D2, 10.0, 1000.0)                      # a 10 dividend paid to cash, holdings flat
    tx(store, "Taxable", D2, "dividend", 10.0, symbol="X")
    R.rebuild(store, None)
    days = line(store, "picks")
    assert days[D2][4] == pytest.approx(1.01)
    assert days[D2][2] == -10.0                                  # it left the holdings: a withdrawal, a return


def test_cash_interest_is_never_picks_return(store):
    put(store, "Taxable", D1, 100.0, 1000.0)
    put(store, "Taxable", D2, 105.0, 1000.0)                     # 5 of SPAXX interest, holdings flat
    tx(store, "Taxable", D2, "dividend", 5.0, symbol="SPAXX")
    put(store, "Taxable", D3, 108.0, 1000.0)                     # and a symbol-less interest credit
    tx(store, "Taxable", D3, "interest", 3.0)
    R.rebuild(store, None)
    days = line(store, "picks")
    assert days[D2][4] == pytest.approx(1.0) and days[D2][2] == 0.0 and days[D2][1] == 0.0
    assert days[D3][4] == pytest.approx(1.0)


def test_fidelity_invested_combines_both_accounts_without_cash(store):
    put(store, "Taxable", D1, 1000.0)
    tx(store, "Taxable", D1, "contribution", 1000.0)
    put(store, "IRA", D1, 400.0)
    tx(store, "IRA", D1, "contribution", 400.0)
    put(store, "Taxable", D2, 500.0, 500.0)
    put(store, "IRA", D2, 0.0, 400.0, symbol="VTI")
    put(store, "Taxable", D3, 500.0, 550.0)
    put(store, "IRA", D3, 0.0, 440.0, symbol="VTI")
    put(store, "Trading", D2, 99.0, 999.0)                       # the Webull book is never in it
    R.rebuild(store, None)
    days = line(store, "fidelity_invested")
    assert days[D2] == (900.0, 900.0, 0.0, 900.0, pytest.approx(1.0))
    assert days[D3][0] == 990.0 and days[D3][4] == pytest.approx(1.10)
    picks = line(store, "picks")
    assert picks[D3][0] == 550.0                                 # the IRA is not in picks
    s = {r[0]: r for r in store.query("SELECT scope, invested, gain FROM portfolio_return_summary")}
    assert s["fidelity_invested"][1:] == (900.0, 90.0) and s["picks"][1:] == (500.0, 50.0)
    y = store.query("SELECT scope, year, deposits FROM portfolio_flows_yearly WHERE scope IN "
                    "('picks', 'fidelity_invested') ORDER BY scope")
    assert [tuple(r) for r in y] == [("fidelity_invested", "2026", 900.0), ("picks", "2026", 500.0)]


def test_existing_scopes_are_unchanged(store):
    put(store, "Taxable", D1, 1000.0)
    tx(store, "Taxable", D1, "contribution", 1000.0)
    put(store, "Taxable", D2, 500.0, 500.0)
    put(store, "Taxable", D3, 500.0, 550.0)
    put(store, "IRA", D1, 400.0)
    tx(store, "IRA", D1, "contribution", 400.0)
    put(store, "IRA", D2, 400.0)
    put(store, "IRA", D3, 400.0)
    R.rebuild(store, None)
    scopes = {r[0] for r in store.query("SELECT DISTINCT scope FROM portfolio_returns")}
    assert scopes == {"fidelity", "brokerage", "roth_ira", "picks", "fidelity_invested"}
    for scope, label in (("brokerage", "Taxable"), ("roth_ira", "IRA")):   # whole-account values and flows, as before
        want = R.scope_days(store.scoreboard_account_values(label), store.scoreboard_flows(label), [])
        got = line(store, scope)
        assert [got[d.date] for d in want] == [(d.value, d.deposits, d.withdrawals, d.invested,
                                                  pytest.approx(d.twr_index)) for d in want]
    assert line(store, "brokerage")[D3][0] == 1050.0
    assert line(store, "fidelity")[D3][0] == 1450.0


def test_the_store_helpers(store):
    put(store, "Taxable", D1, 100.0, 50.0)
    put(store, "Taxable", D2, 120.0)
    tx(store, "Taxable", D2, "dividend", 5.0, symbol="SPAXX")
    tx(store, "Taxable", D2, "dividend", 7.0, symbol="X")
    tx(store, "Taxable", D2, "interest", 2.0)
    tx(store, "Taxable", D3, "dividend", 1.0, symbol="ZZZ", description="FIDELITY GOVERNMENT MONEY MARKET")
    assert store.returns_holdings_values("Taxable") == [(D1, 50.0), (D2, 0.0)]
    assert store.returns_cash_values("Taxable") == [(D1, 100.0), (D2, 120.0)]
    assert store.returns_cash_income("Taxable") == [(D2, 5.0), (D2, 2.0), (D3, 1.0)]


def test_migration_0052_keeps_the_rows_a_database_already_holds(tmp_path):
    import shutil
    import sqlite3

    from financial_data_collector import migrate

    old = tmp_path / "old_migrations"
    old.mkdir()
    for p in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.name[:4]) <= 51:
            shutil.copy(p, old / p.name)
    conn = sqlite3.connect(tmp_path / "m.db")
    migrate.apply_migrations(conn, old)
    conn.execute("INSERT INTO portfolio_returns_raw VALUES ('fidelity', NULL, '2026-01-05', 10, 10, 0, 10, 10, 1.0, "
                 "NULL, NULL, NULL, 1)")
    conn.commit()
    assert [v for v in migrate.apply_migrations(conn, migrate.MIGRATIONS_DIR) if v <= 52] == [52]   # later ones may follow
    assert conn.execute("SELECT scope, value FROM portfolio_returns").fetchall() == [("fidelity", 10.0)]
    conn.execute("INSERT INTO portfolio_returns_raw VALUES ('picks', NULL, '2026-01-05', 10, 10, 0, 10, 10, 1.0, "
                 "NULL, NULL, NULL, 1)")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(portfolio_returns)")]
    assert cols == ["scope", "date", "value", "deposits", "withdrawals", "flow", "invested", "twr_index", "benchmark",
                    "benchmark_value", "benchmark_index", "benchmark_close_date", "complete"]
    conn.close()


def test_cash_that_bounces_while_the_holdings_are_empty_never_zeroes_the_line(store):
    d = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09", "2026-01-12", "2026-01-13"]
    put(store, "Taxable", d[0], 100.02)
    tx(store, "Taxable", d[0], "contribution", 100.02)
    put(store, "Taxable", d[1], 300.01)            # a snapshot bounce: cash moves, no flow, no holdings
    put(store, "Taxable", d[2], 100.03)
    put(store, "Taxable", d[3], 0.03, 100.0)       # the first buy: the line starts here
    put(store, "Taxable", d[4], 0.03, 110.0)
    put(store, "Taxable", d[5], 110.03)            # sold everything: holdings empty again
    put(store, "Taxable", d[6], 500.0)             # another bounce, nothing held
    R.rebuild(store, None)
    for scope in ("picks", "fidelity_invested"):
        days = line(store, scope)
        assert sorted(days) == d[3:]
        assert days[d[3]][4] == pytest.approx(1.0) and days[d[4]][4] == pytest.approx(1.10)
        assert days[d[5]][4] == pytest.approx(1.10) and days[d[6]][4] == pytest.approx(1.10)
        assert days[d[6]][1] == 0.0 and days[d[6]][2] == 0.0       # the bounce was no deposit and no withdrawal

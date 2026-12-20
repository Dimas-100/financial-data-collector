import json
from pathlib import Path

import pytest

from financial_data_collector import statements
from financial_data_collector.collectors.sec_facts import parse_company_facts
from financial_data_collector.models import AccountRef, CashRow, LineItem, PositionRow, Snapshot
from financial_data_collector.store import Store

FID = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
WEB = AccountRef("Webull Sample Cash", "brokerage", "webull", "brokerage")


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    s.write_snapshot(Snapshot("2026-01-10", "snaptrade",
        [PositionRow(FID, "AAPL", "APPLE INC", 10, 99.0, 990.0), PositionRow(WEB, "KO", "COCA COLA CO", 2, 50.0, 100.0)],
        [CashRow(FID, 20.0), CashRow(WEB, 5.0)]))
    s.write_snapshot(Snapshot("2026-01-16", "snaptrade",
        [PositionRow(FID, "AAPL", "APPLE INC", 10, 101.0, 1010.0), PositionRow(FID, "KO", "COCA COLA CO", 1, 50.0, 50.0)],
        [CashRow(FID, 25.5)]))
    yield s
    s.close()


def test_positions_latest_per_account(store: Store):
    rows = store.query("SELECT account, symbol, as_of_date FROM positions_latest ORDER BY account, symbol")
    assert [tuple(r) for r in rows] == [
        ("Sample Brokerage", "AAPL", "2026-01-16"), ("Sample Brokerage", "KO", "2026-01-16"),
        ("Webull Sample Cash", "KO", "2026-01-10")]


def test_holdings_history_sums_accounts(store: Store):
    rows = store.query("SELECT as_of_date, symbol, quantity, market_value FROM holdings_history WHERE symbol='KO' ORDER BY 1")
    assert [tuple(r) for r in rows] == [("2026-01-10", "KO", 2.0, 100.0), ("2026-01-16", "KO", 1.0, 50.0)]


def test_account_values_and_portfolio_daily(store: Store):
    rows = store.query("SELECT as_of_date, account, holdings_value, cash, total FROM account_values_daily ORDER BY 1, 2")
    assert [tuple(r) for r in rows] == [
        ("2026-01-10", "Sample Brokerage", 990.0, 20.0, 1010.0),
        ("2026-01-10", "Webull Sample Cash", 100.0, 5.0, 105.0),
        ("2026-01-16", "Sample Brokerage", 1060.0, 25.5, 1085.5)]
    p = store.query("SELECT as_of_date, total, fidelity_total, accounts FROM portfolio_daily ORDER BY 1")
    assert [tuple(r) for r in p] == [("2026-01-10", 1115.0, 1010.0, 2), ("2026-01-16", 1085.5, 1085.5, 1)]


def test_sync_status_latest_per_step(store: Store):
    store.log_run("r1", "prices", "error", 0, "boom", "2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z")
    store.log_run("r2", "prices", "ok", 3, "", "2026-01-02T00:00:00Z", "2026-01-02T00:00:01Z")
    store.log_run("r2", "sec", "ok", 1, "", "2026-01-02T00:00:00Z", "2026-01-02T00:00:02Z")
    rows = {r["step"]: r for r in store.query("SELECT * FROM sync_status")}
    assert rows["prices"]["status"] == "ok" and rows["prices"]["rows_written"] == 3
    assert rows["sec"]["age_hours"] > 0


def test_wide_financial_views(store: Store, fixtures: Path):
    facts = parse_company_facts(json.loads((fixtures / "sec" / "companyfacts_SAMPLE.json").read_text()))
    store.upsert_security("AAPL", "APPLE INC", "stock", "2026-01-01")
    store.set_security_cik("AAPL", "0000000001", "Sample Corp")
    store.write_sec_facts("0000000001", facts)
    store.replace_line_items("0000000001", statements.rebuild(facts, store.concept_rules()))
    a = store.query("SELECT symbol, company, fiscal_year, revenue, ocf, capex, fcf, fcf_margin, total_assets, eps_diluted "
                    "FROM financials_annual WHERE fiscal_year = 2025")[0]
    assert tuple(a)[:7] == ("AAPL", "Sample Corp", 2025, 1100.0, 250.0, 40.0, 210.0)
    assert abs(a["fcf_margin"] - 210 / 1100) < 1e-9 and a["total_assets"] == 5500.0 and a["eps_diluted"] == 2.0
    q = {r["period_end"]: r for r in store.query("SELECT * FROM financials_quarterly WHERE fiscal_year = 2025")}
    assert [q[e]["revenue"] for e in sorted(q)] == [260.0, 270.0, 280.0, 290.0]
    assert q["2025-06-30"]["ocf"] == 60.0 and q["2025-06-30"]["has_derived_items"] == 1
    assert q["2025-03-31"]["has_derived_items"] == 0 and q["2025-03-31"]["fiscal_quarter"] == 1
    assert q["2025-12-31"]["total_assets"] == 5500.0 and q["2025-12-31"]["gross_margin"] is None


# ---- valuation_latest applies the checker's open holds ----------------------------------------------

OLD_VALUATION_COLUMNS = ["symbol", "date", "close", "shares", "market_cap", "revenue_ttm", "net_income_ttm", "ocf_ttm",
                         "fcf_ttm", "eps_ttm", "pe", "ps", "p_fcf", "dividends_12m", "dividend_yield",
                         "ttm_period_end", "available_from"]


def _val_row(store: Store, symbol: str = "KO", date: str = "2026-10-29", status: str = "ok",
             reason: str | None = None) -> None:
    store.conn.execute(
        "INSERT INTO valuation_daily (symbol, date, close, shares, market_cap, revenue_ttm, net_income_ttm, ocf_ttm, "
        "fcf_ttm, eps_ttm, pe, ps, p_fcf, dividends_12m, dividend_yield, ttm_period_end, available_from, status, "
        "status_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (symbol, date, 60.0, 4000.0, 240000.0, 46000.0, 12000.0, 13000.0, 11000.0, 3.0, 20.0, 5.2, 21.8, 1.9, 0.03,
         "2026-06-30", "2026-08-01", status, reason))
    store.conn.commit()


def _hold(store: Store, field: str = "pe", date_from: str = "2026-10-01", date_to: str | None = None,
          severity: str = "hold", symbol: str = "KO", check: str = "c1", message: str = "pe looks wrong",
          cleared_at: str | None = None) -> int:
    cur = store.conn.execute(
        "INSERT INTO check_findings (check_name, symbol, field, date_from, date_to, severity, message, evidence, "
        "first_seen, last_seen, cleared_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (check, symbol, field, date_from, date_to, severity, message, "{}", "2026-10-29T10:00:00Z",
         "2026-10-29T10:00:00Z", cleared_at))
    store.conn.commit()
    return cur.lastrowid


def test_open_hold_nulls_its_field_and_says_held(store: Store):
    _val_row(store)
    fid = _hold(store)
    r = store.query("SELECT pe, ps, status, status_reason, hold_ids FROM valuation_latest WHERE symbol='KO'")[0]
    assert r["pe"] is None and r["ps"] == 5.2 and r["status"] == "held" and r["hold_ids"] == str(fid)
    assert r["status_reason"] == "pe looks wrong"
    assert store.query("SELECT pe FROM valuation_daily WHERE symbol='KO'")[0][0] == 20.0   # the raw table is untouched


def test_star_hold_nulls_every_value_but_close(store: Store):
    _val_row(store)
    _hold(store, field="*")
    r = store.query("SELECT * FROM valuation_latest WHERE symbol='KO'")[0]
    nulled = ["shares", "market_cap", "revenue_ttm", "net_income_ttm", "ocf_ttm", "fcf_ttm", "eps_ttm", "pe", "ps",
              "p_fcf", "dividends_12m", "dividend_yield"]
    assert all(r[c] is None for c in nulled)
    assert r["symbol"] == "KO" and r["date"] == "2026-10-29" and r["close"] == 60.0
    assert r["ttm_period_end"] == "2026-06-30" and r["available_from"] == "2026-08-01" and r["status"] == "held"


def test_cleared_hold_restores_the_value(store: Store):
    _val_row(store)
    _hold(store, cleared_at="2026-10-29T12:00:00Z")
    r = store.query("SELECT pe, status, hold_ids FROM valuation_latest WHERE symbol='KO'")[0]
    assert r["pe"] == 20.0 and r["status"] == "ok" and r["hold_ids"] is None


def test_hold_outside_its_dates_does_not_apply(store: Store):
    _val_row(store)
    _hold(store, date_from="2026-09-01", date_to="2026-10-28")
    _hold(store, field="ps", date_from="2026-10-30")
    r = store.query("SELECT pe, ps, status, hold_ids FROM valuation_latest WHERE symbol='KO'")[0]
    assert r["pe"] == 20.0 and r["ps"] == 5.2 and r["status"] == "ok" and r["hold_ids"] is None


def test_warn_and_info_never_null_anything(store: Store):
    _val_row(store)
    _hold(store, severity="warn")
    _hold(store, severity="info", field="*", check="c2")
    r = store.query("SELECT pe, status, hold_ids FROM valuation_latest WHERE symbol='KO'")[0]
    assert r["pe"] == 20.0 and r["status"] == "ok" and r["hold_ids"] is None


def test_other_symbols_holds_do_not_apply(store: Store):
    _val_row(store)
    _hold(store, symbol="PEP")
    assert store.query("SELECT pe FROM valuation_latest WHERE symbol='KO'")[0][0] == 20.0


def test_stale_row_keeps_its_status_but_still_lists_the_hold(store: Store):
    _val_row(store, status="stale", reason="price is old")
    fid = _hold(store)
    r = store.query("SELECT pe, status, status_reason, hold_ids FROM valuation_latest WHERE symbol='KO'")[0]
    assert r["pe"] is None and r["status"] == "stale" and r["status_reason"] == "price is old"
    assert r["hold_ids"] == str(fid)


def test_two_holds_join_messages_and_ids_in_id_order(store: Store):
    _val_row(store)
    a = _hold(store, field="pe", message="first", check="a")
    b = _hold(store, field="ps", message="second", check="b")
    r = store.query("SELECT pe, ps, status_reason, hold_ids FROM valuation_latest WHERE symbol='KO'")[0]
    assert r["pe"] is None and r["ps"] is None
    assert r["status_reason"] == "first; second" and r["hold_ids"] == f"{a},{b}"


def test_only_the_newest_row_per_symbol_shows(store: Store):
    _val_row(store, date="2026-10-28")
    _val_row(store, date="2026-10-29")
    _hold(store, date_from="2026-10-01", date_to="2026-10-28")
    rows = store.query("SELECT date, pe, status FROM valuation_latest WHERE symbol='KO'")
    assert [tuple(r) for r in rows] == [("2026-10-29", 20.0, "ok")]


def test_checked_at_is_null_until_a_check_covers_the_newest_derive(store: Store):
    _val_row(store)
    assert store.query("SELECT checked_at FROM valuation_latest")[0][0] is None            # no derive, no check
    store.log_run("r1", "derive", "ok", 1, "", "2026-10-29T09:00:00Z", "2026-10-29T09:01:00Z")
    assert store.query("SELECT checked_at FROM valuation_latest")[0][0] is None            # derived, never checked
    store.check_log_run("c1", started_at="2026-10-29T09:02:00Z", finished_at="2026-10-29T09:03:00Z",
                        derive_run_id="r1", checks_run=1, holds=0, warns=0, error=None)
    assert store.query("SELECT checked_at FROM valuation_latest")[0][0] == "2026-10-29T09:03:00Z"
    store.log_run("r2", "derive", "ok", 1, "", "2026-10-29T10:00:00Z", "2026-10-29T10:01:00Z")
    assert store.query("SELECT checked_at FROM valuation_latest")[0][0] is None            # a newer derive is unchecked
    store.log_run("r3", "derive", "error", 0, "boom", "2026-10-29T11:00:00Z", "2026-10-29T11:01:00Z")
    assert store.query("SELECT checked_at FROM valuation_latest")[0][0] is None            # r2 is still the newest ok
    store.check_log_run("c2", started_at="2026-10-29T10:02:00Z", finished_at="2026-10-29T10:03:00Z",
                        derive_run_id="r2", checks_run=1, holds=0, warns=0, error=None)
    assert store.query("SELECT checked_at FROM valuation_latest")[0][0] == "2026-10-29T10:03:00Z"


def test_valuation_latest_keeps_every_old_column_name(store: Store):
    cols = [r[1] for r in store.query("PRAGMA table_info(valuation_latest)")]
    assert cols[:len(OLD_VALUATION_COLUMNS)] == OLD_VALUATION_COLUMNS
    assert cols[len(OLD_VALUATION_COLUMNS):] == ["status", "status_reason", "hold_ids", "checked_at"]


def test_own_volatility_scores_the_three_bands_of_d2(store: Store):
    for sym, v in (("A", 0.25), ("B", 0.2501), ("C", 0.35), ("D", 0.3501), ("E", None)):
        store.conn.execute("INSERT INTO valuation_scores_raw (symbol, date, metric, value, status, inputs, sources) "
                           "VALUES (?, '2026-10-30', 'volatility_2y', ?, ?, ',close,', '[]')",
                           (sym, v, "ok" if v is not None else "not_enough_history"))
    store.conn.commit()
    got = dict(store.query("SELECT symbol, factor FROM own_volatility ORDER BY symbol"))
    assert got == {"A": 3, "B": 2, "C": 2, "D": 1, "E": None}


def test_own_volatility_reads_over_a_read_only_connection_and_says_why_a_number_is_missing(store: Store):
    store.conn.execute("INSERT INTO valuation_scores_raw (symbol, date, metric, value, status, status_reason, inputs, "
                       "sources) VALUES ('AAA', '2026-10-30', 'volatility_2y', 0.2, 'ok', NULL, ',close,', '[]')")
    store.conn.execute("INSERT INTO valuation_scores_raw (symbol, date, metric, status, status_reason, inputs, sources) "
                       "VALUES ('BBB', '2026-10-30', 'volatility_2y', 'not_enough_history', "
                       "'needs a close 700 days back; the first is 2025-06-02', ',close,', '[]')")
    store.conn.execute("INSERT INTO valuation_scores_raw (symbol, date, metric, value, status, inputs, sources) "
                       "VALUES ('AAA', '2026-10-30', 'vs_200d', 0.5, 'ok', ',close,', '[]')")       # another metric
    store.conn.commit()
    import sqlite3
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        cols = [d[0] for d in ro.execute("SELECT * FROM own_volatility").description]
        rows = ro.execute("SELECT symbol, value, factor, status, status_reason FROM own_volatility "
                          "ORDER BY symbol").fetchall()
    finally:
        ro.close()
    assert cols == ["symbol", "date", "value", "factor", "status", "status_reason", "hold_ids"]
    assert rows == [("AAA", 0.2, 3, "ok", None),
                    ("BBB", None, None, "not_enough_history", "needs a close 700 days back; the first is 2025-06-02")]


# ---- statement_lines: seven statement lines and two computed ones, by symbol (migration 0037; its holds, 0057, in
# test_statement_holds.py) --------

STATEMENT_COLUMNS = ["symbol", "line_item", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "value",
                     "filed", "accn", "computed", "concept", "derived", "hold_id", "hold_message", "split_factor",
                     "value_split_adjusted"]                                             # 0058, at the end
SAMPLE_CIK, OTHER_CIK = "0000000001", "0000000002"


def _company(store: Store, symbol: str, cik: str | None) -> None:
    store.upsert_security(symbol, "SAMPLE CO", "stock", "2026-01-01")
    store.set_security_cik(symbol, cik, "Sample Corp" if cik else None)


def _li(line_item: str, value: float, period_end: str = "2025-06-30", kind: str = "quarter", fy: int = 2025,
        fq: int | None = 2, filed: str = "2025-08-01", accn: str = "0000000001-25-000002",
        concept: str = "SampleConcept", derived: bool = False) -> LineItem:
    start = "" if line_item in ("cash", "long_term_debt") else "2025-04-01"
    return LineItem(line_item, kind, start, period_end, fy, fq if kind == "quarter" else None, value,
                    concept, filed, accn, derived)


def _lines(store: Store, where: str = "", args: tuple = ()) -> list[tuple]:
    return [tuple(r) for r in store.query(
        "SELECT symbol, line_item, period_kind, period_end, value, computed FROM statement_lines "
        f"{where} ORDER BY symbol, period_kind, period_end, line_item", args)]


def test_statement_lines_carries_the_seven_lines_by_symbol(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    _company(store, "KO", OTHER_CIK)
    _company(store, "MSFT", None)                                           # no CIK: no statements, no rows
    store.replace_line_items(SAMPLE_CIK, [
        _li("revenue", 270.0), _li("operating_income", 80.0), _li("operating_expenses", 190.0), _li("ocf", 60.0),
        _li("capex", 15.0), _li("cash", 400.0), _li("long_term_debt", 900.0, fq=None),
        _li("net_income", 55.0), _li("total_assets", 5200.0),               # not among the seven
        _li("revenue", 1100.0, "2025-12-31", "annual", filed="2026-02-01", accn="0000000001-26-000001")])
    store.replace_line_items(OTHER_CIK, [_li("revenue", 30.0), _li("cash", 7.0)])
    stored = [r for r in _lines(store, "WHERE symbol = 'AAPL'") if r[5] == 0]
    assert stored == [
        ("AAPL", "revenue", "annual", "2025-12-31", 1100.0, 0),
        ("AAPL", "capex", "quarter", "2025-06-30", 15.0, 0),
        ("AAPL", "cash", "quarter", "2025-06-30", 400.0, 0),
        ("AAPL", "long_term_debt", "quarter", "2025-06-30", 900.0, 0),
        ("AAPL", "ocf", "quarter", "2025-06-30", 60.0, 0),
        ("AAPL", "operating_expenses", "quarter", "2025-06-30", 190.0, 0),
        ("AAPL", "operating_income", "quarter", "2025-06-30", 80.0, 0),
        ("AAPL", "revenue", "quarter", "2025-06-30", 270.0, 0)]
    assert _lines(store, "WHERE symbol = 'KO'") == [("KO", "cash", "quarter", "2025-06-30", 7.0, 0),
                                                    ("KO", "revenue", "quarter", "2025-06-30", 30.0, 0)]
    assert _lines(store, "WHERE symbol = 'MSFT'") == []
    # a stored row comes through whole: its fiscal period and the filing in force for it
    a = store.query("SELECT * FROM statement_lines WHERE symbol = 'AAPL' AND line_item = 'revenue' "
                    "AND period_kind = 'annual'")[0]
    assert tuple(a) == ("AAPL", "revenue", "annual", "2025-12-31", 2025, None, 1100.0, "2026-02-01",
                        "0000000001-26-000001", 0, "SampleConcept", 0, None, None, 1.0, 1100.0)
    q = store.query("SELECT fiscal_year, fiscal_quarter, filed, accn FROM statement_lines WHERE symbol = 'AAPL' "
                    "AND line_item = 'cash'")[0]
    assert tuple(q) == (2025, 2, "2025-08-01", "0000000001-25-000002")
    # a balance-sheet figure dated at a quarter end that no duration fact numbers has no quarter number
    d = store.query("SELECT period_kind, fiscal_quarter FROM statement_lines WHERE symbol = 'AAPL' "
                    "AND line_item = 'long_term_debt'")[0]
    assert tuple(d) == ("quarter", None)


def test_a_stored_line_carries_its_concept_and_whether_it_was_derived(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [
        _li("revenue", 260.0, "2025-03-31", fq=1, concept="Revenues"),                      # a quarter as filed
        _li("revenue", 270.0, concept="Revenues", derived=True),                            # six months less Q1
        _li("ocf", 60.0, concept="NetCashProvidedByUsedInOperatingActivities", derived=True),
        _li("cash", 400.0, concept="CashAndCashEquivalentsAtCarryingValue")])
    got = [tuple(r) for r in store.query("SELECT line_item, period_end, concept, derived FROM statement_lines "
                                         "WHERE symbol = 'AAPL' ORDER BY line_item, period_end")]
    assert got == [("cash", "2025-06-30", "CashAndCashEquivalentsAtCarryingValue", 0),
                   ("ocf", "2025-06-30", "NetCashProvidedByUsedInOperatingActivities", 1),
                   ("revenue", "2025-03-31", "Revenues", 0),
                   ("revenue", "2025-06-30", "Revenues", 1)]


def test_statement_lines_gives_every_symbol_of_a_company_its_lines(store: Store):
    _company(store, "GOOG", SAMPLE_CIK)                                     # two share classes, one filer
    _company(store, "GOOGL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [_li("revenue", 270.0), _li("operating_expenses", 190.0)])
    want = [("operating_expenses", 190.0, 0), ("revenue", 270.0, 0), ("revenue_less_opex", 80.0, 1)]
    for symbol in ("GOOG", "GOOGL"):
        assert [(r[1], r[4], r[5]) for r in _lines(store, "WHERE symbol = ?", (symbol,))] == want
    keys = store.query("SELECT symbol, line_item, period_kind, period_end, COUNT(*) FROM statement_lines "
                       "GROUP BY 1, 2, 3, 4 HAVING COUNT(*) > 1")
    assert keys == []                                                       # one row per symbol, line and period


def test_fcf_is_ocf_less_capex_and_marked_computed(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [
        _li("ocf", 60.0), _li("capex", 15.0, filed="2025-11-01", accn="0000000001-25-000003"),   # capex restated later
        _li("ocf", -10.0, "2025-09-30", fq=3, filed="2025-11-01", accn="0000000001-25-000003"),  # cash burned
        _li("capex", 5.0, "2025-09-30", fq=3, filed="2025-11-01", accn="0000000001-25-000003"),
        _li("ocf", 250.0, "2025-12-31", "annual", filed="2026-02-01", accn="0000000001-26-000001"),
        _li("capex", 40.0, "2025-12-31", "annual", filed="2026-02-01", accn="0000000001-26-000001"),
        _li("ocf", 70.0, "2025-12-31", fq=4, filed="2026-02-01", accn="0000000001-26-000001"),   # no capex that quarter
        _li("capex", 9.0, "2025-03-31", fq=1, filed="2025-05-01", accn="0000000001-25-000001"),  # no ocf that quarter
        _li("capex", 33.0, "2024-12-31", "annual", fy=2024, filed="2025-02-01", accn="0000000001-25-000000")])
    fcf = [tuple(r) for r in store.query("SELECT * FROM statement_lines WHERE line_item = 'fcf' "
                                         "ORDER BY period_kind, period_end")]
    assert fcf == [
        ("AAPL", "fcf", "annual", "2025-12-31", 2025, None, 210.0, "2026-02-01", "0000000001-26-000001", 1,
         "SampleConcept", 0, None, None, 1.0, 210.0),
        # capex is stored as the money paid, a positive number, and is taken off; the later filing of the two is named
        ("AAPL", "fcf", "quarter", "2025-06-30", 2025, 2, 45.0, "2025-11-01", "0000000001-25-000003", 1,
         "SampleConcept", 0, None, None, 1.0, 45.0),
        ("AAPL", "fcf", "quarter", "2025-09-30", 2025, 3, -15.0, "2025-11-01", "0000000001-25-000003", 1,
         "SampleConcept", 0, None, None, 1.0, -15.0)]
    assert {r[0] for r in store.query("SELECT DISTINCT computed FROM statement_lines WHERE line_item IN "
                                      "('ocf', 'capex')")} == {0}
    # a period's annual figure never pairs with its quarter's
    assert store.query("SELECT COUNT(*) FROM statement_lines WHERE line_item = 'fcf' "
                       "AND period_end = '2025-12-31'")[0][0] == 1


def test_a_computed_line_names_the_later_filing_whichever_input_it_is(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [
        _li("ocf", 60.0, filed="2025-11-01", accn="0000000001-25-000003"),                       # ocf is the later one
        _li("capex", 15.0),
        _li("revenue", 280.0, "2025-09-30", fq=3, filed="2025-11-01", accn="0000000001-25-000003"),
        _li("operating_expenses", 200.0, "2025-09-30", fq=3, filed="2025-11-01", accn="0000000001-25-000009")])
    got = {r["line_item"]: (r["filed"], r["accn"]) for r in store.query(
        "SELECT line_item, filed, accn FROM statement_lines WHERE computed = 1")}
    assert got == {"fcf": ("2025-11-01", "0000000001-25-000003"),
                   "revenue_less_opex": ("2025-11-01", "0000000001-25-000009")}   # same day: the greater accession


def test_revenue_less_opex_needs_both_lines(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    _company(store, "KO", OTHER_CIK)
    store.replace_line_items(SAMPLE_CIK, [
        _li("revenue", 270.0), _li("operating_expenses", 190.0),
        _li("revenue", 280.0, "2025-09-30", fq=3),                          # no operating expenses that quarter
        _li("operating_expenses", 180.0, "2025-03-31", fq=1),               # no revenue that quarter
        _li("operating_expenses", 800.0, "2025-12-31", "annual")])          # revenue only as a quarter there
    store.replace_line_items(OTHER_CIK, [_li("revenue", 30.0, "2025-09-30", fq=3),   # another company's revenue
                                         _li("operating_expenses", 50.0)])
    got = [tuple(r) for r in store.query("SELECT * FROM statement_lines WHERE line_item = 'revenue_less_opex'")]
    assert got == [("AAPL", "revenue_less_opex", "quarter", "2025-06-30", 2025, 2, 80.0, "2025-08-01",
                    "0000000001-25-000002", 1, "SampleConcept", 0, None, None, 1.0, 80.0)]
    assert store.query("SELECT COUNT(*) FROM statement_lines WHERE line_item = 'fcf'")[0][0] == 0
    # operating income as filed is never replaced or computed: it is only served when the filing has it
    assert store.query("SELECT COUNT(*) FROM statement_lines WHERE line_item = 'operating_income'")[0][0] == 0


def test_a_computed_line_carries_the_concept_of_what_it_took_off(store: Store):
    # operating_expenses is OperatingExpenses when the filer tags it, else CostsAndExpenses (concept_map.csv), chosen
    # per period: the first leaves out cost of revenue, the second is every cost. A filer that changed tags gives a
    # revenue_less_opex series that means two things, and only `concept` tells a reader which.
    _company(store, "AAPL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [
        _li("revenue", 270.0, concept="Revenues"),
        _li("operating_expenses", 60.0, concept="OperatingExpenses"),
        _li("revenue", 280.0, "2025-09-30", fq=3, concept="Revenues"),
        _li("operating_expenses", 200.0, "2025-09-30", fq=3, concept="CostsAndExpenses"),
        _li("ocf", 60.0, concept="NetCashProvidedByUsedInOperatingActivities"),
        _li("capex", 15.0, concept="PaymentsToAcquirePropertyPlantAndEquipment")])
    got = [tuple(r) for r in store.query("SELECT line_item, period_end, value, concept FROM statement_lines "
                                         "WHERE computed = 1 ORDER BY line_item, period_end")]
    assert got == [("fcf", "2025-06-30", 45.0, "PaymentsToAcquirePropertyPlantAndEquipment"),
                   ("revenue_less_opex", "2025-06-30", 210.0, "OperatingExpenses"),
                   ("revenue_less_opex", "2025-09-30", 80.0, "CostsAndExpenses")]


def test_a_computed_line_is_derived_when_either_input_is(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [
        _li("ocf", 50.0, "2025-03-31", fq=1), _li("capex", 10.0, "2025-03-31", fq=1),        # both as filed
        _li("ocf", 60.0, derived=True), _li("capex", 15.0),                                 # only the first input
        _li("ocf", 70.0, "2025-09-30", fq=3), _li("capex", 20.0, "2025-09-30", fq=3, derived=True),   # only the second
        _li("ocf", 80.0, "2025-12-31", fq=4, derived=True), _li("capex", 25.0, "2025-12-31", fq=4, derived=True),
        _li("revenue", 270.0), _li("operating_expenses", 190.0, derived=True)])
    got = [tuple(r) for r in store.query("SELECT line_item, period_end, derived FROM statement_lines "
                                         "WHERE computed = 1 ORDER BY line_item, period_end")]
    assert got == [("fcf", "2025-03-31", 0), ("fcf", "2025-06-30", 1), ("fcf", "2025-09-30", 1),
                   ("fcf", "2025-12-31", 1), ("revenue_less_opex", "2025-06-30", 1)]


def test_statement_lines_reads_read_only(store: Store):
    _company(store, "AAPL", SAMPLE_CIK)
    store.replace_line_items(SAMPLE_CIK, [_li("ocf", 60.0), _li("capex", 15.0), _li("cash", 400.0)])
    tables = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert store.query("SELECT type FROM sqlite_master WHERE name = 'statement_lines'")[0][0] == "view"
    assert not {t for t in tables if "statement_lines" in t}                # a view only: nothing stored for it
    import sqlite3
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        cols = [d[0] for d in ro.execute("SELECT * FROM statement_lines").description]
        rows = ro.execute("SELECT line_item, value, computed, concept, derived FROM statement_lines "
                          "WHERE symbol = 'AAPL' ORDER BY line_item").fetchall()
        with pytest.raises(sqlite3.OperationalError, match="readonly"):     # the connection itself cannot write
            ro.execute("DELETE FROM financial_line_items")
    finally:
        ro.close()
    assert cols == STATEMENT_COLUMNS
    assert rows == [("capex", 15.0, 0, "SampleConcept", 0), ("cash", 400.0, 0, "SampleConcept", 0),
                    ("fcf", 45.0, 1, "SampleConcept", 0), ("ocf", 60.0, 0, "SampleConcept", 0)]
    assert store.query("SELECT COUNT(*) FROM financial_line_items")[0][0] == 3      # and nothing was written


# ---- price_range_52w and earnings_reactions: what a holding's chart marks (migration 0041) ----------

def _engine_run(store: Store, tmp_path: Path):
    """One engine run over what the store holds, under a check run that covers a finished derive."""
    from financial_data_collector import config as C
    from financial_data_collector.derive import engine
    C.init_project(tmp_path)
    store.log_run("r1", "derive", "ok", 0, "", "2026-10-30T12:00:00Z", "2026-10-30T12:00:00Z", "manual")
    store.check_log_run("c-r1", started_at="2026-10-30T12:00:00Z", finished_at="2026-10-30T12:05:00Z",
                        derive_run_id="r1", checks_run=8, holds=0, warns=0, error=None)
    return engine.run(store, C.load_config(tmp_path))


def _closes(store: Store, symbol: str, closes: dict, fetched_at=None) -> None:
    """Bars of `symbol`: {date: close | (close, split_factor)}; final unless `fetched_at` is before a bar's close."""
    from financial_data_collector.models import PriceBar
    store.upsert_security(symbol, asset_type="stock", first_seen="2025-01-01")
    bars = []
    for d, v in closes.items():
        close, split = v if isinstance(v, tuple) else (v, 1.0)
        bars.append(PriceBar(d, close, close, 0.0, split))
    store.write_prices(symbol, bars, "tiingo", fetched_at=fetched_at)


def _range(store: Store, symbol: str) -> list[tuple]:
    return [tuple(r) for r in store.query(
        "SELECT date, high_52w, low_52w FROM price_range_52w WHERE symbol = ? ORDER BY date", (symbol,))]


def test_range_52w_uses_the_preceding_year_of_final_closes(store: Store, tmp_path: Path):
    from datetime import datetime, timezone
    _closes(store, "MSFT", {"2025-10-28": 300.0,                 # 366 days before 2026-10-29: out of that day's year
                            "2025-10-29": 80.0,                  # 365 days before it: the oldest close inside
                            "2026-03-02": 120.0, "2026-10-28": 100.0, "2026-10-29": 90.0})
    _closes(store, "MSFT", {"2026-10-30": 500.0},                # fetched before its close: not final, not read
            fetched_at=datetime(2026, 10, 30, 15, 0, tzinfo=timezone.utc))
    _engine_run(store, tmp_path)
    assert _range(store, "MSFT") == [("2025-10-28", 300.0, 300.0), ("2025-10-29", 300.0, 80.0),
                                     ("2026-03-02", 300.0, 80.0), ("2026-10-28", 300.0, 80.0),
                                     ("2026-10-29", 120.0, 80.0)]
    assert [r[1] for r in store.query("PRAGMA table_info(price_range_52w)")] == ["symbol", "date", "high_52w",
                                                                                 "low_52w"]


def test_range_52w_reads_read_only_and_agrees_with_a_checkpoints_range(store: Store, tmp_path: Path):
    from financial_data_collector.derive import checkpoints
    # a 2-for-1 split on 2026-06-01: the 400 before it is 200 on the basis of every day from the split on
    _closes(store, "MSFT", {"2025-12-01": 400.0, "2026-06-01": (150.0, 2.0), "2026-10-28": 180.0, "2026-10-29": 170.0})
    _engine_run(store, tmp_path)
    assert store.query("SELECT type FROM sqlite_master WHERE name = 'price_range_52w'")[0][0] == "view"
    import sqlite3
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        rows = ro.execute("SELECT date, high_52w, low_52w FROM price_range_52w WHERE symbol = 'MSFT' "
                          "ORDER BY date").fetchall()
    finally:
        ro.close()
    assert rows == [("2025-12-01", 400.0, 400.0), ("2026-06-01", 200.0, 150.0), ("2026-10-28", 200.0, 150.0),
                    ("2026-10-29", 200.0, 150.0)]
    bars = store.final_bars("MSFT")
    assert rows == [(d, *checkpoints.range_52w(bars, d)) for d, *_ in bars]     # what a checkpoint of the day keeps


REACTION_COLUMNS = ["symbol", "report_date", "time_of_day", "move", "market_move", "reaction_date"]


def _report(store: Store, symbol: str, *reports: tuple) -> None:
    from financial_data_collector.models import EarningsEvent
    store.replace_earnings(symbol, [EarningsEvent(symbol, day, when, None, None, None, None, "yahoo", None, None)
                                    for day, when in reports])


def _hold_closes(store: Store, symbol: str, *days: str) -> None:
    """The checker's open holds on the symbol's closes of `days` (one record: a second call would clear the first)."""
    from financial_data_collector.check.findings import Finding
    store.check_record("closes", [Finding("closes", symbol, "close", day, day, "hold", "held for a test")
                                  for day in days], "2026-10-30T12:00:00Z")


def _reactions(store: Store, symbol: str = "MSFT") -> list[tuple]:
    return [tuple(r) for r in store.query(
        "SELECT report_date, time_of_day, move, market_move, reaction_date FROM earnings_reactions "
        "WHERE symbol = ? ORDER BY report_date", (symbol,))]


def test_a_report_whose_day_rose_a_little_has_its_move(store: Store, tmp_path: Path):
    _closes(store, "MSFT", {"2026-10-22": 100.0, "2026-10-23": 101.0})
    _closes(store, "SPY", {"2026-10-22": 400.0, "2026-10-23": 402.0})
    _report(store, "MSFT", ("2026-10-23", "during"))
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-23", "during", 0.01, 0.005, "2026-10-23")]
    assert store.query("SELECT COUNT(*) FROM price_moves")[0][0] == 0       # no drop on record: the move is from closes
    assert [r[1] for r in store.query("PRAGMA table_info(earnings_reactions)")] == REACTION_COLUMNS


def test_an_after_close_report_reacts_the_next_session(store: Store, tmp_path: Path):
    # Friday's report after the close: the first session after it is Monday's close, measured from Friday's
    _closes(store, "MSFT", {"2026-10-22": 100.0, "2026-10-23": 99.0, "2026-10-26": 92.07, "2026-10-27": 85.0})
    _closes(store, "SPY", {"2026-10-22": 404.0, "2026-10-23": 400.0, "2026-10-26": 396.0, "2026-10-27": 380.0})
    _report(store, "MSFT", ("2026-10-23", "after_close"))
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-23", "after_close", -0.07, -0.01, "2026-10-26")]


def test_a_report_before_the_open_reacts_that_day_and_one_with_no_time_the_next(store: Store, tmp_path: Path):
    _closes(store, "MSFT", {"2026-07-21": 100.0, "2026-07-22": 95.0, "2026-07-23": 90.0,
                            "2026-10-22": 100.0, "2026-10-23": 99.0, "2026-10-26": 102.96})
    _report(store, "MSFT", ("2026-07-22", "before_open"), ("2026-10-23", None))
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-07-22", "before_open", -0.05, None, "2026-07-22"),    # no market fund here
                                 ("2026-10-23", None, 0.04, None, "2026-10-26")]


def test_a_held_reaction_day_has_no_move(store: Store, tmp_path: Path):
    _closes(store, "MSFT", {"2026-07-21": 100.0, "2026-07-22": 95.0, "2026-07-23": 90.0,
                            "2026-10-22": 100.0, "2026-10-23": 99.0, "2026-10-26": 92.07})
    _closes(store, "SPY", {"2026-07-22": 400.0, "2026-07-23": 404.0, "2026-10-23": 400.0, "2026-10-26": 396.0})
    _report(store, "MSFT", ("2026-07-23", "during"), ("2026-10-23", "after_close"))
    _hold_closes(store, "MSFT", "2026-10-26",                    # the reaction day's own close
                 "2026-07-22")                                   # the close a reaction is measured from
    _engine_run(store, tmp_path)
    # the day is still named, and the market's move between the same two days is still a fact
    assert _reactions(store) == [("2026-07-23", "during", None, 0.01, "2026-07-23"),
                                 ("2026-10-23", "after_close", None, -0.01, "2026-10-26")]


def test_a_held_market_close_blanks_only_the_markets_move(store: Store, tmp_path: Path):
    _closes(store, "MSFT", {"2026-10-22": 100.0, "2026-10-23": 101.0})
    _closes(store, "SPY", {"2026-10-22": 400.0, "2026-10-23": 402.0})
    _report(store, "MSFT", ("2026-10-23", "during"))
    _hold_closes(store, "SPY", "2026-10-22")
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-23", "during", 0.01, None, "2026-10-23")]


def test_a_split_on_the_reaction_day_is_taken_out(store: Store, tmp_path: Path):
    _closes(store, "MSFT", {"2026-10-22": 400.0, "2026-10-23": (101.0, 4.0)})        # 4-for-1 on the report day
    _closes(store, "SPY", {"2026-10-22": 800.0, "2026-10-23": (404.0, 2.0)})
    _report(store, "MSFT", ("2026-10-23", "before_open"))
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-23", "before_open", 0.01, 0.01, "2026-10-23")]


def test_the_markets_move_is_between_the_same_two_closes(store: Store, tmp_path: Path):
    # MSFT has no bar on the 23rd, so Monday's move is from the 22nd; the market's is taken over the same two days
    _closes(store, "MSFT", {"2026-10-21": 100.0, "2026-10-22": 100.0, "2026-10-26": 110.0, "2026-10-27": 121.0})
    _closes(store, "SPY", {"2026-10-22": 400.0, "2026-10-23": 300.0, "2026-10-26": 420.0})     # none on the 21st, 27th
    _report(store, "MSFT", ("2026-10-22", "during"), ("2026-10-23", "after_close"), ("2026-10-26", "after_close"))
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-22", "during", 0.0, None, "2026-10-22"),        # the market lacks the 21st
                                 ("2026-10-23", "after_close", 0.1, 0.05, "2026-10-26"),
                                 ("2026-10-26", "after_close", 0.1, None, "2026-10-27")]   # and the 27th


def test_a_report_with_no_close_to_react_on_is_listed_without_a_move(store: Store, tmp_path: Path):
    from datetime import datetime, timezone
    _closes(store, "MSFT", {"2026-10-22": 100.0, "2026-10-23": 101.0})
    _closes(store, "MSFT", {"2026-10-26": 92.0}, fetched_at=datetime(2026, 10, 26, 15, 0, tzinfo=timezone.utc))
    _report(store, "MSFT", ("2026-10-22", "before_open"),        # the name's first close: nothing to measure from
            ("2026-10-23", "after_close"),                       # Monday's bar is not final yet: no session after it
            ("2026-10-24", "during"),                            # a Saturday: no close that day
            ("2026-11-20", None))                                # a report still to come
    _report(store, "KO", ("2026-10-23", "during"))               # a name with no prices at all
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-22", "before_open", None, None, "2026-10-22"),
                                 ("2026-10-23", "after_close", None, None, None),
                                 ("2026-10-24", "during", None, None, None), ("2026-11-20", None, None, None, None)]
    assert _reactions(store, "KO") == [("2026-10-23", "during", None, None, None)]


def test_a_report_is_listed_before_its_reaction_is_built_and_blank_once_its_time_changes(store: Store, tmp_path: Path):
    from financial_data_collector import config as C
    from financial_data_collector.derive import engine
    _closes(store, "MSFT", {"2026-10-22": 100.0, "2026-10-23": 101.0, "2026-10-26": 103.02})
    _report(store, "MSFT", ("2026-10-23", "during"))
    assert _reactions(store) == [("2026-10-23", "during", None, None, None)]            # no engine run yet
    _engine_run(store, tmp_path)
    assert _reactions(store) == [("2026-10-23", "during", 0.01, None, "2026-10-23")]
    _report(store, "MSFT", ("2026-10-23", "after_close"))        # the earnings step learns the time was after the close
    assert _reactions(store) == [("2026-10-23", "after_close", None, None, None)]       # never the other day's move
    engine.run(store, C.load_config(tmp_path))
    assert _reactions(store) == [("2026-10-23", "after_close", 0.02, None, "2026-10-26")]


def test_a_second_run_rewrites_no_reaction_and_a_report_gone_loses_its_row(store: Store, tmp_path: Path):
    from financial_data_collector import config as C
    from financial_data_collector.derive import engine
    _closes(store, "MSFT", {"2026-07-21": 100.0, "2026-07-22": 95.0, "2026-10-22": 100.0, "2026-10-23": 101.0})
    _closes(store, "KO", {"2026-10-22": 50.0, "2026-10-23": 51.0})
    _report(store, "MSFT", ("2026-07-22", "during"), ("2026-10-23", "during"))
    _report(store, "KO", ("2026-10-23", "during"))
    _engine_run(store, tmp_path)
    raw = lambda: [tuple(r) for r in store.query("SELECT * FROM earnings_reactions_raw ORDER BY symbol, report_date")]
    first = raw()
    assert first == [("KO", "2026-10-23", "during", "2026-10-23", 0.02, None),
                     ("MSFT", "2026-07-22", "during", "2026-07-22", -0.05, None),
                     ("MSFT", "2026-10-23", "during", "2026-10-23", 0.01, None)]
    before = store.conn.total_changes
    engine.run(store, C.load_config(tmp_path))
    assert store.conn.total_changes == before and raw() == first                 # nothing rewritten
    _report(store, "MSFT", ("2026-10-23", "during"))             # the July report is withdrawn
    store.conn.execute("UPDATE securities SET parked_reason = 'delisted' WHERE symbol = 'KO'")
    store.conn.commit()
    engine.run(store, C.load_config(tmp_path))
    assert raw() == [first[2]]                                   # and a name no longer scored keeps no row


def test_earnings_reactions_reads_read_only(store: Store, tmp_path: Path):
    _closes(store, "MSFT", {"2026-10-23": 99.0, "2026-10-26": 92.07})
    _report(store, "MSFT", ("2026-10-23", "after_close"))
    _engine_run(store, tmp_path)
    assert store.query("SELECT type FROM sqlite_master WHERE name = 'earnings_reactions'")[0][0] == "view"
    import sqlite3
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        cols = [d[0] for d in ro.execute("SELECT * FROM earnings_reactions").description]
        rows = ro.execute("SELECT * FROM earnings_reactions").fetchall()
    finally:
        ro.close()
    assert cols == REACTION_COLUMNS and rows == [("MSFT", "2026-10-23", "after_close", -0.07, None, "2026-10-26")]


def test_the_documented_chart_queries_run(store: Store, tmp_path: Path):
    from datetime import date, timedelta
    recent = [(date.today() - timedelta(days=n)).isoformat() for n in (9, 8, 7)]     # the range query reads a year back
    _closes(store, "AAPL", dict(zip(recent, (200.0, 190.0, 180.0))))
    _report(store, "AAPL", (recent[0], "after_close"))
    _engine_run(store, tmp_path)
    text = (Path(__file__).parent.parent / "docs" / "QUERIES.md").read_text(encoding="utf-8")
    block = text[text.index("-- one name's close beside its 52-week high"):text.index("-- realized gains by year")]
    queries = [q for q in ("\n".join(l for l in block.splitlines() if not l.startswith("--"))).split(";") if q.strip()]
    assert len(queries) == 2
    assert [tuple(r) for r in store.query(queries[0])] == [
        (recent[0], 200.0, 200.0, 200.0), (recent[1], 190.0, 200.0, 190.0), (recent[2], 180.0, 200.0, 180.0)]
    assert [tuple(r) for r in store.query(queries[1])] == [(recent[0], "after_close", recent[1], -5.0, None)]

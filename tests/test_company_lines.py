"""The `company_lines`, `open_holds` and `warehouse_freshness` views (migration 0056). Synthetic names only."""
from __future__ import annotations

import pytest

from financial_data_collector.store import Store

CIK, OTHER = "0000000001", "0000000002"
ACCN = "0000000001-25-000002"


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def company(store, symbol, cik, sic=None):
    store.conn.execute("INSERT INTO securities (symbol, asset_type, cik, sic, first_seen) VALUES (?,?,?,?,?)",
                       (symbol, "stock", cik, sic, "2026-01-01"))
    store.conn.commit()


def line(store, cik, item="revenue", period_end="2025-06-30", value=100.0, accn=ACCN, filed="2025-08-01",
         first_filed="2025-07-30", kind="quarter"):
    store.conn.execute(
        "INSERT INTO financial_line_items (cik, line_item, period_kind, period_start, period_end, fiscal_year, "
        "fiscal_quarter, value, concept, filed, accn, is_derived, first_filed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cik, item, kind, "2025-04-01", period_end, 2025, 2, value, "SampleConcept", filed, accn, 0, first_filed))
    store.conn.commit()


def hold(store, symbol, field, date_from="2025-01-01", date_to=None, message="held", cleared_at=None, name="c"):
    store.conn.execute(
        "INSERT INTO check_findings (check_name, symbol, field, date_from, date_to, severity, message, first_seen, "
        "last_seen, cleared_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (name, symbol, field, date_from, date_to, "hold", message, "2026-12-01", "2026-12-01", cleared_at))
    store.conn.commit()


def rows(store, symbol):
    return [dict(r) for r in store.query("SELECT * FROM company_lines WHERE symbol = ?", (symbol,))]


def test_lines_carry_filing_and_first_filed(store):
    company(store, "MSFT", CIK, sic=7372)
    line(store, CIK)
    (r,) = rows(store, "MSFT")
    assert r["sic"] == 7372 and r["line_item"] == "revenue" and r["value"] == 100.0
    assert r["accn"] == ACCN and r["filed"] == "2025-08-01" and r["first_filed"] == "2025-07-30"
    assert r["currency"] == "USD" and r["hold_id"] is None and r["hold_message"] is None
    assert r["concept"] == "SampleConcept" and r["derived"] == 0 and r["fiscal_quarter"] == 2


def test_columns_are_in_the_published_order(store):
    company(store, "MSFT", CIK)
    line(store, CIK)
    cur = store.conn.execute("SELECT * FROM company_lines")
    assert [d[0] for d in cur.description] == [
        "symbol", "sic", "line_item", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "value",
        "filed", "first_filed", "accn", "concept", "derived", "currency", "hold_id", "hold_message",
        "split_factor", "value_split_adjusted"]                                             # 0058, at the end


def test_open_hold_blanks_value(store):
    company(store, "MSFT", CIK)
    line(store, CIK)
    hold(store, "MSFT", "*", message="bad filing")
    (r,) = rows(store, "MSFT")
    assert r["value"] is None and r["hold_message"] == "bad filing" and r["hold_id"] is not None


def test_lowest_id_hold_is_named(store):
    company(store, "MSFT", CIK)
    line(store, CIK)
    hold(store, "MSFT", "revenue", message="first", name="a")
    hold(store, "MSFT", "*", message="second", name="b")
    (r,) = rows(store, "MSFT")
    assert r["hold_message"] == "first"


def test_cleared_hold_does_not_blank(store):
    company(store, "MSFT", CIK)
    line(store, CIK)
    hold(store, "MSFT", "*", cleared_at="2026-12-02")
    (r,) = rows(store, "MSFT")
    assert r["value"] == 100.0 and r["hold_id"] is None


def test_hold_outside_its_dates_does_not_blank(store):
    company(store, "MSFT", CIK)
    line(store, CIK)
    hold(store, "MSFT", "*", date_from="2025-07-01", date_to="2025-08-01")
    assert rows(store, "MSFT")[0]["value"] == 100.0
    hold(store, "MSFT", "*", date_from="2025-06-01", date_to=None, name="open-ended")
    assert rows(store, "MSFT")[0]["value"] is None


def test_hold_on_other_field_does_not_blank(store):
    company(store, "MSFT", CIK)
    line(store, CIK)
    hold(store, "MSFT", "shares")
    (r,) = rows(store, "MSFT")
    assert r["value"] == 100.0 and r["hold_id"] is None


def test_hold_on_other_symbol_does_not_blank(store):
    company(store, "MSFT", CIK)
    company(store, "OTHR", OTHER)
    line(store, CIK)
    hold(store, "OTHR", "*")
    assert rows(store, "MSFT")[0]["value"] == 100.0


def test_converted_report_row_keeps_its_dollar_value_and_names_the_filings_currency(store):
    # value is already dollars (sync converts report figures before line items are shaped); currency only marks
    # that the filing was in euros. The report_facts row is the euro figure; the line item the converted dollars.
    company(store, "ASML", CIK)
    line(store, CIK, value=108.0)
    for concept, unit, value in [("revenue", "EUR", 100.0), ("shares", "shares", 5.0)]:
        store.conn.execute(
            "INSERT INTO report_facts (cik, concept, unit, period_start, period_end, value, fy, fp, form, filed, accn) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (CIK, concept, unit, "2025-04-01", "2025-06-30", value, 2025, "Q2", "6-K", "2025-08-01", ACCN))
    store.conn.commit()
    (r,) = rows(store, "ASML")
    assert r["currency"] == "EUR" and r["value"] == 108.0


def test_report_in_dollars_stays_usd(store):
    company(store, "BRK", CIK)
    line(store, CIK)
    store.conn.execute(
        "INSERT INTO report_facts (cik, concept, unit, period_start, period_end, value, fy, fp, form, filed, accn) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (CIK, "revenue", "USD", "2025-04-01", "2025-06-30", 100.0, 2025, "Q2", "10-Q", "2025-08-01", ACCN))
    store.conn.commit()
    assert rows(store, "BRK")[0]["currency"] == "USD"


def test_share_classes_each_get_the_lines(store):
    company(store, "GOOG", CIK)
    company(store, "GOOGL", CIK)
    line(store, CIK)
    assert len(rows(store, "GOOG")) == 1 and len(rows(store, "GOOGL")) == 1


def _sync(store, step, finished, status):
    store.conn.execute("INSERT INTO sync_runs (run_id, step, started_at, finished_at, status) VALUES (?,?,?,?,?)",
                       ("r", step, finished, finished, status))


def test_freshness_is_latest_ok_sync(store):
    _sync(store, "prices", "2026-12-09T20:00:00", "ok")
    _sync(store, "prices", "2026-12-10T20:00:00", "ok")
    _sync(store, "prices", "2026-12-11T20:00:00", "error")
    store.conn.commit()
    assert [tuple(r) for r in store.query("SELECT last_ok_sync FROM warehouse_freshness")] == [("2026-12-10T20:00:00",)]


def test_statements_freshness_is_the_sec_steps_alone(store):
    _sync(store, "sec", "2026-12-01T20:00:00", "ok")
    _sync(store, "sec", "2026-12-05T20:00:00", "error")         # a failing statements step
    _sync(store, "prices", "2026-12-11T20:00:00", "ok")         # does not hide behind a fresh prices step
    _sync(store, "reports", "2026-12-11T21:00:00", "ok")
    store.conn.commit()
    assert [tuple(r) for r in store.query("SELECT last_ok_sync, last_ok_statements FROM warehouse_freshness")] == [
        ("2026-12-11T21:00:00", "2026-12-01T20:00:00")]


def test_freshness_without_a_sync_is_null(store):
    assert [tuple(r) for r in store.query("SELECT last_ok_sync, last_ok_statements FROM warehouse_freshness")] == [
        (None, None)]


def test_open_holds_lists_only_uncleared(store):
    hold(store, "MSFT", "revenue", date_from="2025-01-01", date_to="2025-12-31", message="open one", name="a")
    hold(store, "MSFT", "*", message="cleared one", cleared_at="2026-12-02", name="b")
    store.conn.execute(
        "INSERT INTO check_findings (check_name, symbol, field, date_from, severity, message, first_seen, last_seen) "
        "VALUES ('w','MSFT','pe','2025-01-01','warn','only a warning','2026-12-01','2026-12-01')")
    store.conn.commit()
    got = [tuple(r) for r in store.query("SELECT symbol, field, date_from, date_to, message FROM open_holds")]
    assert got == [("MSFT", "revenue", "2025-01-01", "2025-12-31", "open one")]

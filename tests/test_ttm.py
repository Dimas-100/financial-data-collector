import json
from pathlib import Path

import pytest

from financial_data_collector import statements
from financial_data_collector.collectors.sec_facts import parse_company_facts
from financial_data_collector.models import LineItem
from financial_data_collector.store import Store

CIK = "0000000001"


@pytest.fixture
def store(tmp_path: Path, fixtures: Path):
    s = Store.open(tmp_path / "w.db")
    facts = parse_company_facts(json.loads((fixtures / "sec" / "companyfacts_SAMPLE.json").read_text()))
    s.upsert_security("AAPL", "APPLE INC", "stock", "2026-01-01")
    s.set_security_cik("AAPL", CIK, "Sample Corp")
    s.write_sec_facts(CIK, facts)
    s.replace_line_items(CIK, statements.rebuild(facts, s.concept_rules()))
    yield s
    s.close()


def _ttm(store, item, end):
    rows = store.query("SELECT value, n_quarters, available_from FROM financial_line_items_ttm "
                       "WHERE cik=? AND line_item=? AND period_end=?", (CIK, item, end))
    return tuple(rows[0]) if rows else None


def test_ttm_sums_four_consecutive_quarters_and_passes_instants(store: Store):
    assert _ttm(store, "revenue", "2025-12-31") == (1100.0, 4, "2026-02-01")
    assert _ttm(store, "revenue", "2025-09-30") == (280.0 + 260 + 270 + 280, 4, "2025-11-01")   # uses the 2024 Q4 from the 10-K
    assert _ttm(store, "revenue", "2024-12-31") == (230.0 + 240 + 250 + 280, 4, "2025-11-01")   # newest filing in the window is the Q3-2025 10-Q
    assert _ttm(store, "revenue", "2024-09-30") is None                                          # only three quarters exist before it
    assert _ttm(store, "ocf", "2025-12-31") == (250.0, 4, "2026-02-01")                           # derived Q2-Q4 count
    assert _ttm(store, "ocf", "2025-09-30") is None                                               # 2024 has no quarterly OCF
    assert _ttm(store, "eps_diluted", "2025-12-31") is None                                       # Q4 EPS never reported
    assert _ttm(store, "total_assets", "2025-06-30") == (5200.0, 1, "2025-08-01")                 # instant passes through
    assert _ttm(store, "shares_outstanding", "2025-12-31") == (990.0, 1, "2026-02-01")


def test_ttm_rejects_gapped_window(store: Store):
    items = [LineItem("revenue", "quarter", "", e, 2025, q, 100.0, "Revenues", "2026-01-01", "x")
             for e, q in (("2025-03-31", 1), ("2025-06-30", 2), ("2025-12-31", 4), ("2026-03-31", 1))]
    store.replace_line_items("0000000009", items)
    assert store.query("SELECT COUNT(*) FROM financial_line_items_ttm WHERE cik='0000000009'")[0][0] == 0


def test_financials_ttm_wide_has_available_from(store: Store):
    row = store.query("SELECT symbol, revenue, ocf, capex, fcf, total_assets, available_from FROM financials_ttm "
                      "WHERE cik=? AND period_end='2025-12-31'", (CIK,))[0]
    assert tuple(row)[:3] == ("AAPL", 1100.0, 250.0)
    assert row["total_assets"] == 5500.0 and row["available_from"] == "2026-02-01"
    assert row["capex"] is None and row["fcf"] is None                     # capex has no quarterly rows in the fixture


def test_new_tables_and_views_exist(store: Store):
    names = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    assert {"holdings_daily", "cash_daily", "lots", "realized_gains", "reconciliation", "valuation_daily",
            "financial_line_items_ttm", "financials_ttm", "valuation_latest", "portfolio_daily_full"} <= names
    assert [r[0] for r in store.query("SELECT version FROM schema_version ORDER BY 1")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65]


def test_open_holds_have_a_partial_index(store: Store):                  # 0021: the hold views scan them per row
    (sql,) = [r[0] for r in store.query("SELECT sql FROM sqlite_master WHERE type = 'index' "
                                        "AND name = 'idx_check_findings_open_holds'")]
    assert "check_findings" in sql and "(symbol)" in sql
    assert "severity = 'hold'" in sql and "cleared_at IS NULL" in sql
    plan = " ".join(str(tuple(r)) for r in store.query(
        "EXPLAIN QUERY PLAN SELECT id FROM check_findings WHERE severity = 'hold' AND cleared_at IS NULL "
        "AND symbol = 'AAA'"))
    assert "idx_check_findings_open_holds" in plan


def test_ttm_available_from_uses_first_filing(store: Store):
    from financial_data_collector.models import Fact as F
    facts = store.facts_for(CIK) + [F("us-gaap", "Assets", "USD", "", "2025-12-31", 5510.0, 2026, "Q1", "10-Q", "2026-05-01", "q126")]
    store.replace_line_items(CIK, statements.rebuild(facts, store.concept_rules()))
    assert _ttm(store, "total_assets", "2025-12-31") == (5510.0, 1, "2026-02-01")   # value re-reported, availability unchanged
    row = store.query("SELECT available_from FROM financials_ttm WHERE cik=? AND period_end='2025-12-31'", (CIK,))[0]
    assert row[0] == "2026-02-01"


def test_a_lesser_line_first_tagged_later_does_not_hold_a_period_back(store: Store):
    quarters = [("2025-03-31", "2025-05-01"), ("2025-06-30", "2025-08-01"), ("2025-09-30", "2025-11-01"),
                ("2025-12-31", "2026-02-01")]
    items = [LineItem(item, "quarter", "", end, 2025, q, 100.0, "X", filed, "x",
                      first_filed="2026-08-01" if item == "operating_expenses" else filed)
             for item in ("revenue", "net_income", "operating_expenses") for q, (end, filed) in enumerate(quarters, 1)]
    store.replace_line_items("0000000009", items)
    row = store.query("SELECT available_from, operating_expenses FROM financials_ttm WHERE cik='0000000009'")[0]
    assert tuple(row) == ("2026-02-01", 400.0)


def test_a_period_with_no_headline_figure_waits_for_its_last_line(store: Store):
    store.replace_line_items("0000000009", [
        LineItem("total_assets", "quarter", "", "2025-12-31", 2025, 4, 5.0, "Assets", "2026-02-01", "x"),
        LineItem("cash", "quarter", "", "2025-12-31", 2025, 4, 1.0, "Cash", "2026-03-01", "x")])
    (row,) = store.query("SELECT available_from FROM financials_ttm WHERE cik='0000000009'")
    assert row[0] == "2026-03-01"


def test_other_ppe_capex_gives_a_company_a_free_cash_flow(tmp_path: Path):
    from financial_data_collector.models import Fact as F
    s = Store.open(tmp_path / "w.db")
    s.upsert_security("XYZ", "SAMPLE", "stock", "2026-01-01")
    s.set_security_cik("XYZ", "0000000007", "Sample Other")

    def f(concept, end, val, form, fp, filed, accn, start="2025-01-01"):
        return F("us-gaap", concept, "USD", start, end, val, 2025, fp, form, filed, accn)

    facts = []
    for concept, vals in (("NetCashProvidedByUsedInOperatingActivities", (50.0, 110.0, 180.0, 250.0)),
                          ("PaymentsToAcquireOtherPropertyPlantAndEquipment", (10.0, 22.0, 33.0, 44.0))):
        for (end, form, fp, filed, accn), val in zip((("2025-03-31", "10-Q", "Q1", "2025-05-01", "q1"), ("2025-06-30", "10-Q", "Q2", "2025-08-01", "q2"),
                                                      ("2025-09-30", "10-Q", "Q3", "2025-11-01", "q3"), ("2025-12-31", "10-K", "FY", "2026-02-01", "k")), vals):
            facts.append(f(concept, end, val, form, fp, filed, accn))
    s.replace_line_items("0000000007", statements.rebuild(facts, s.concept_rules()))
    row = s.query("SELECT ocf, capex, fcf FROM financials_ttm WHERE cik='0000000007' AND period_end='2025-12-31'")[0]
    assert tuple(row) == (250.0, 44.0, 206.0)
    s.close()

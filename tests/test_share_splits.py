"""Share splits found in the filings themselves (derive/share_splits.py, migration 0058): the same period's weighted
average share count, filed before a split and again after it, differs by the split's ratio. `company_lines` and
`statement_lines` gain `split_factor` and `value_split_adjusted`; `value` stays as filed. Invented companies only."""
from __future__ import annotations

import pytest

from financial_data_collector.derive import share_splits as S
from financial_data_collector.store import COUNT_TABLES, Store

AAA, BBB = "0000000001", "0000000002"
DILUTED, BASIC = "WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def year(y: int) -> tuple[str, str]:
    return f"{y}-01-01", f"{y}-12-31"


def quarter(y: int, q: int) -> tuple[str, str]:
    ends = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
    starts = {1: "01-01", 2: "04-01", 3: "07-01", 4: "10-01"}
    return f"{y}-{starts[q]}", f"{y}-{ends[q]}"


def filing(store, cik, filed, accn, periods: dict, concept=DILUTED, form="10-K"):
    """One filing's share counts: `periods` is (start, end) -> value."""
    with store.conn:
        store.conn.executemany(
            "INSERT INTO sec_facts (cik, taxonomy, concept, unit, period_start, period_end, value, fy, fp, form, filed, "
            "accn) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(cik, "us-gaap", concept, "shares", s, e, v, int(filed[:4]), "FY", form, filed, accn)
             for (s, e), v in periods.items()])


def company(store, symbol, cik):
    with store.conn:
        store.conn.execute("INSERT INTO securities (symbol, asset_type, cik, first_seen) VALUES (?,?,?,?)",
                           (symbol, "stock", cik, "2026-01-01"))


def line(store, cik, item, period, value, filed, accn="x", kind="annual"):
    with store.conn:
        store.conn.execute(
            "INSERT INTO financial_line_items (cik, line_item, period_kind, period_start, period_end, fiscal_year, "
            "fiscal_quarter, value, concept, filed, accn, is_derived, first_filed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cik, item, kind, period[0], period[1], int(period[1][:4]), None, value, "SampleConcept", filed, accn, 0,
             filed))


def ten_for_one(store, cik=AAA):
    """A 10-for-1 split in June 2023, seen in four periods: two years restated by the next 10-K, a quarter by the
    next 10-Q, and the first quarter of 2023 by the 10-Q a year on."""
    filing(store, cik, "2022-08-01", "q2-22", {quarter(2022, 2): 99.5e6}, form="10-Q")
    filing(store, cik, "2023-02-20", "k-23", {year(2022): 100e6, year(2021): 98e6, year(2020): 96e6})
    filing(store, cik, "2023-05-01", "q1-23", {quarter(2023, 1): 101e6, quarter(2022, 1): 99e6}, form="10-Q")
    filing(store, cik, "2023-08-01", "q2-23", {quarter(2023, 2): 1020e6, quarter(2022, 2): 995e6}, form="10-Q")
    filing(store, cik, "2024-02-20", "k-24", {year(2023): 1030e6, year(2022): 1000e6, year(2021): 980.5e6})
    filing(store, cik, "2024-05-01", "q1-24", {quarter(2024, 1): 1040e6, quarter(2023, 1): 1010e6}, form="10-Q")


def events(store):
    return [tuple(r) for r in store.query(
        "SELECT cik, ratio, last_old_filed, first_new_filed, evidence FROM share_splits_raw ORDER BY cik, last_old_filed")]


# ---- what a ratio is -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("measured, ratio", [
    (10.0, 10), (10.1, 10), (9.9, 10), (10.2, None), (2.0, 2), (40.3, 40), (100.0, 100), (150.0, None),
    (1.5, 1.5), (1.51, 1.5), (2.5, 2.5), (1.42, None), (1.2, None), (1.03, None), (1.012, None), (0.988, None),
    (0.1, 0.1), (0.1005, 0.1), (0.25, 0.25), (1 / 1.5, 1 / 1.5), (0.97, None), (2.2, None), (0.0, None), (-2.0, None)])
def test_a_ratio_is_a_whole_split_or_one_and_a_half_or_two_and_a_half_or_one_of_them_reversed(measured, ratio):
    got = S.split_ratio(measured)
    assert got == pytest.approx(ratio) if ratio is not None else got is None


# ---- found in the filings ------------------------------------------------------------------------------------------

def test_a_ten_for_one_split_is_found_with_its_boundary(store):
    ten_for_one(store)
    S.rebuild(store)
    assert events(store) == [(AAA, 10.0, "2023-05-01", "2023-08-01", 4)]
    ex = store.query("SELECT * FROM share_splits_raw")[0]
    assert ex["old_value"] * 10 == pytest.approx(ex["new_value"], rel=0.015)
    assert (ex["old_accn"], ex["new_accn"]) in {("k-23", "k-24"), ("q2-22", "q2-23"), ("q1-23", "q1-24")}
    assert ex["period_end"] in {"2021-12-31", "2022-12-31", "2022-06-30", "2023-03-31"}


def test_two_splits_stack(store):
    filing(store, AAA, "2021-02-20", "k-21", {year(2020): 100e6, year(2019): 95e6})
    filing(store, AAA, "2022-02-20", "k-22", {year(2021): 420e6, year(2020): 400e6, year(2019): 380e6})
    filing(store, AAA, "2023-02-20", "k-23", {year(2022): 440e6, year(2021): 420e6, year(2020): 400e6})
    filing(store, AAA, "2024-02-20", "k-24", {year(2023): 450e6, year(2022): 440e6, year(2021): 420e6})
    filing(store, AAA, "2025-02-20", "k-25", {year(2024): 4600e6, year(2023): 4500e6, year(2022): 4400e6})
    S.rebuild(store)
    assert events(store) == [(AAA, 4.0, "2021-02-20", "2022-02-20", 2), (AAA, 10.0, "2024-02-20", "2025-02-20", 2)]
    assert [tuple(r) for r in store.query(
        "SELECT cik, filed_after, filed_through, factor FROM share_split_factors_raw ORDER BY filed_through")] == [
        (AAA, "", "2021-02-20", 40.0), (AAA, "2021-02-20", "2024-02-20", 10.0)]


def test_a_reverse_split(store):
    filing(store, AAA, "2023-02-20", "k-23", {year(2022): 500e6, year(2021): 480e6})
    filing(store, AAA, "2024-02-20", "k-24", {year(2023): 52e6, year(2022): 50e6, year(2021): 48e6})
    S.rebuild(store)
    assert events(store) == [(AAA, 0.1, "2023-02-20", "2024-02-20", 2)]


@pytest.mark.parametrize("change", [1.012, 1.03, 0.97, 1.25])
def test_a_restatement_or_an_issuance_is_no_split(store, change):
    filing(store, AAA, "2023-02-20", "k-23", {year(2022): 100e6, year(2021): 98e6})
    filing(store, AAA, "2024-02-20", "k-24", {year(2023): 103e6, year(2022): 100e6 * change, year(2021): 98e6 * change})
    S.rebuild(store)
    assert events(store) == []


def test_one_period_is_enough_only_when_it_is_all_the_company_has(store):
    # AAA: one period carried across the boundary, and it doubled: kept
    filing(store, AAA, "2023-02-20", "k-23", {year(2022): 100e6})
    filing(store, AAA, "2024-02-20", "k-24", {year(2023): 205e6, year(2022): 200e6})
    # BBB: two periods carried across it, one doubled and one did not: a mistagged figure, not a split
    filing(store, BBB, "2023-02-20", "k-23", {year(2022): 100e6, year(2021): 90e6})
    filing(store, BBB, "2024-02-20", "k-24", {year(2023): 105e6, year(2022): 200e6, year(2021): 90e6})
    S.rebuild(store)
    assert events(store) == [(AAA, 2.0, "2023-02-20", "2024-02-20", 1)]


def test_the_boundary_most_periods_agree_on_wins_over_a_stray_one(store):
    ten_for_one(store)
    # a period whose next filing came long after: its evidence spans the boundary and agrees with it
    filing(store, AAA, "2020-03-01", "old", {("2019-07-01", "2020-06-30"): 90e6}, form="10-K")
    filing(store, AAA, "2025-03-01", "late", {("2019-07-01", "2020-06-30"): 900e6}, form="10-K")
    S.rebuild(store)
    assert events(store) == [(AAA, 10.0, "2023-05-01", "2023-08-01", 5)]


def test_basic_counts_stand_in_only_when_the_diluted_give_no_evidence(store):
    filing(store, AAA, "2023-02-20", "k-23", {year(2022): 100e6, year(2021): 98e6}, concept=BASIC)
    filing(store, AAA, "2024-02-20", "k-24", {year(2023): 310e6, year(2022): 300e6, year(2021): 294e6}, concept=BASIC)
    filing(store, BBB, "2023-02-20", "k-23", {year(2022): 100e6, year(2021): 98e6}, concept=BASIC)
    filing(store, BBB, "2024-02-20", "k-24", {year(2023): 310e6, year(2022): 300e6, year(2021): 294e6}, concept=BASIC)
    filing(store, BBB, "2023-02-20", "k-23", {year(2022): 101e6, year(2021): 99e6})
    filing(store, BBB, "2024-02-20", "k-24", {year(2023): 103e6, year(2022): 101e6, year(2021): 99e6})
    S.rebuild(store)
    assert events(store) == [(AAA, 3.0, "2023-02-20", "2024-02-20", 2)]


def test_a_rebuild_is_whole_and_changes_no_line_item(store):
    ten_for_one(store)
    line(store, AAA, "shares_diluted", year(2020), 96e6, "2023-02-20")
    before = [tuple(r) for r in store.query("SELECT * FROM financial_line_items")]
    S.rebuild(store)
    S.rebuild(store)
    assert events(store) == [(AAA, 10.0, "2023-05-01", "2023-08-01", 4)]
    assert [tuple(r) for r in store.query("SELECT * FROM financial_line_items")] == before
    store.conn.execute("DELETE FROM sec_facts")
    store.conn.commit()
    S.rebuild(store)
    assert events(store) == [] and store.query("SELECT COUNT(*) FROM share_split_factors_raw")[0][0] == 0
    assert {"share_splits_raw", "share_split_factors_raw"} <= set(COUNT_TABLES) <= set(store.counts())


# ---- the views ---------------------------------------------------------------------------------------------------

COMPANY_LINES = ["symbol", "sic", "line_item", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "value",
                 "filed", "first_filed", "accn", "concept", "derived", "currency", "hold_id", "hold_message",
                 "split_factor", "value_split_adjusted"]
STATEMENT_LINES = ["symbol", "line_item", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "value", "filed",
                   "accn", "computed", "concept", "derived", "hold_id", "hold_message", "split_factor",
                   "value_split_adjusted"]


def test_the_views_add_their_two_columns_at_the_end(store):
    assert [d[0] for d in store.conn.execute("SELECT * FROM company_lines").description] == COMPANY_LINES
    assert [d[0] for d in store.conn.execute("SELECT * FROM statement_lines").description] == STATEMENT_LINES
    assert [r[1] for r in store.query("PRAGMA table_info(share_splits)")] == [
        "symbol", "cik", "ratio", "last_old_filed", "first_new_filed", "evidence", "period_end", "old_value",
        "old_accn", "new_value", "new_accn"]


def _adjusted(store, symbol="AAA"):
    return {(r["line_item"], r["period_end"], r["filed"]): (r["value"], r["split_factor"], r["value_split_adjusted"])
            for r in store.query("SELECT * FROM company_lines WHERE symbol = ?", (symbol,))}


def test_a_count_on_an_old_basis_is_multiplied_and_a_figure_a_share_divided(store):
    company(store, "AAA", AAA)
    ten_for_one(store)
    line(store, AAA, "shares_diluted", year(2020), 96e6, "2023-02-20")
    line(store, AAA, "eps_diluted", year(2020), 5.0, "2023-02-20")
    line(store, AAA, "revenue", year(2020), 700e6, "2023-02-20")
    line(store, AAA, "shares_outstanding", ("", "2023-03-31"), 101e6, "2023-05-01")       # on the boundary: old
    line(store, AAA, "shares_diluted", year(2023), 1030e6, "2024-02-20")
    line(store, AAA, "eps_diluted", year(2023), 0.6, "2024-02-20")
    S.rebuild(store)
    got = _adjusted(store)
    assert got[("shares_diluted", "2020-12-31", "2023-02-20")] == (96e6, 10.0, pytest.approx(960e6))
    assert got[("eps_diluted", "2020-12-31", "2023-02-20")] == (5.0, 10.0, pytest.approx(0.5))
    assert got[("revenue", "2020-12-31", "2023-02-20")] == (700e6, 1.0, 700e6)
    assert got[("shares_outstanding", "2023-03-31", "2023-05-01")] == (101e6, 10.0, pytest.approx(1010e6))
    assert got[("shares_diluted", "2023-12-31", "2024-02-20")] == (1030e6, 1.0, 1030e6)
    assert got[("eps_diluted", "2023-12-31", "2024-02-20")] == (0.6, 1.0, 0.6)


def test_stacked_splits_give_the_oldest_rows_both(store):
    company(store, "AAA", AAA)
    test_two_splits_stack(store)
    for filed in ("2021-02-20", "2023-02-20", "2025-02-20"):
        line(store, AAA, "shares_diluted", year(int(filed[:4]) - 1), 100.0, filed)
    S.rebuild(store)
    got = _adjusted(store)
    assert [got[("shares_diluted", f"{y - 1}-12-31", f"{y}-02-20")][1] for y in (2021, 2023, 2025)] == [40.0, 10.0, 1.0]


def test_a_reverse_split_divides_old_counts(store):
    company(store, "AAA", AAA)
    test_a_reverse_split(store)
    line(store, AAA, "shares_diluted", year(2021), 480e6, "2023-02-20")
    line(store, AAA, "eps_basic", year(2021), 0.2, "2023-02-20")
    S.rebuild(store)
    got = _adjusted(store)
    assert got[("shares_diluted", "2021-12-31", "2023-02-20")] == (480e6, 0.1, pytest.approx(48e6))
    assert got[("eps_basic", "2021-12-31", "2023-02-20")] == (0.2, 0.1, pytest.approx(2.0))


def test_a_held_row_stays_blank(store):
    company(store, "AAA", AAA)
    ten_for_one(store)
    line(store, AAA, "shares_diluted", year(2020), 96e6, "2023-02-20")
    with store.conn:
        store.conn.execute(
            "INSERT INTO check_findings (check_name, symbol, field, date_from, date_to, severity, message, first_seen, "
            "last_seen) VALUES ('scale', 'AAA', 'shares_diluted', '2020-12-31', '2020-12-31', 'hold', 'off', 't', 't')")
    S.rebuild(store)
    assert _adjusted(store)[("shares_diluted", "2020-12-31", "2023-02-20")] == (None, 10.0, None)


def test_statement_lines_dollar_rows_are_never_adjusted(store):
    company(store, "AAA", AAA)
    ten_for_one(store)
    line(store, AAA, "ocf", year(2020), 50.0, "2023-02-20")
    line(store, AAA, "capex", year(2020), 20.0, "2023-02-20")
    S.rebuild(store)
    got = {(r["line_item"], r["computed"]): (r["value"], r["split_factor"], r["value_split_adjusted"])
           for r in store.query("SELECT * FROM statement_lines WHERE symbol = 'AAA'")}
    assert got == {("ocf", 0): (50.0, 1.0, 50.0), ("capex", 0): (20.0, 1.0, 20.0), ("fcf", 1): (30.0, 1.0, 30.0)}


def test_another_companys_split_is_not_applied(store):
    company(store, "AAA", AAA)
    company(store, "BBB", BBB)
    ten_for_one(store)
    line(store, BBB, "shares_diluted", year(2020), 96e6, "2023-02-20")
    S.rebuild(store)
    assert _adjusted(store, "BBB")[("shares_diluted", "2020-12-31", "2023-02-20")] == (96e6, 1.0, 96e6)
    assert [tuple(r)[:3] for r in store.query("SELECT * FROM share_splits")] == [("AAA", AAA, 10.0)]

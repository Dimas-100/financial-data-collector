import csv
import json
from pathlib import Path

import pytest

from financial_data_collector import migrate
from financial_data_collector import statements as S
from financial_data_collector.collectors.sec_facts import parse_company_facts
from financial_data_collector.models import ConceptRule, Fact

FIXTURES = Path(__file__).parent / "fixtures"


def load_rules() -> list[ConceptRule]:
    with open(migrate.SEEDS_DIR / "concept_map.csv", newline="", encoding="utf-8") as f:
        return [ConceptRule(r["line_item"], r["statement"], r["kind"], r["taxonomy"], r["concept"], int(r["priority"]))
                for r in csv.DictReader(f)]


@pytest.fixture(scope="module")
def items():
    facts = parse_company_facts(json.loads((FIXTURES / "sec" / "companyfacts_SAMPLE.json").read_text()))
    return S.rebuild(facts, load_rules())


def _get(items, line_item, kind, end):
    hits = [i for i in items if i.line_item == line_item and i.period_kind == kind and i.period_end == end]
    assert len(hits) <= 1, hits
    return hits[0] if hits else None


def test_fiscal_year_of():
    assert S.fiscal_year_of("2025-12-31") == 2025
    assert S.fiscal_year_of("2026-01-25") == 2026     # NVDA-style late-January year end
    assert S.fiscal_year_of("2026-01-03") == 2025     # 53-week year spilling into January
    assert S.fiscal_year_of("2025-12-28") == 2025


def test_primary_key_is_unique(items):
    keys = [(i.line_item, i.period_kind, i.period_end) for i in items]
    assert len(keys) == len(set(keys))


def test_annual_revenue_latest_filed_wins(items):
    r23 = _get(items, "revenue", "annual", "2023-12-31")
    r24 = _get(items, "revenue", "annual", "2024-12-31")
    r25 = _get(items, "revenue", "annual", "2025-12-31")
    assert (r23.value, r23.fiscal_year) == (900.0, 2023)
    assert (r24.value, r24.accn, r24.fiscal_year) == (1010.0, "k25", 2024)   # restated by the FY2025 10-K
    assert (r25.value, r25.concept, r25.is_derived) == (1100.0, "Revenues", False)


def test_reported_quarters_including_q4_from_10k(items):
    q = {e: _get(items, "revenue", "quarter", e) for e in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31")}
    assert [q[e].value for e in q] == [260.0, 270.0, 280.0, 290.0]
    assert [q[e].fiscal_quarter for e in q] == [1, 2, 3, 4]
    assert all(i.fiscal_year == 2025 and not i.is_derived for i in q.values())
    assert q["2025-12-31"].period_start == "2025-10-01"
    prior = _get(items, "revenue", "quarter", "2024-06-30")
    assert (prior.value, prior.fiscal_year, prior.fiscal_quarter) == (240.0, 2024, 2)


def test_ytd_differencing_for_cash_flow(items):
    q1 = _get(items, "ocf", "quarter", "2025-03-31")
    q2 = _get(items, "ocf", "quarter", "2025-06-30")
    q3 = _get(items, "ocf", "quarter", "2025-09-30")
    q4 = _get(items, "ocf", "quarter", "2025-12-31")
    assert (q1.value, q1.is_derived) == (50.0, False)
    assert (q2.value, q2.is_derived, q2.accn, q2.period_start) == (60.0, True, "q225", "2025-04-01")
    assert (q3.value, q3.is_derived, q3.accn, q3.period_start) == (70.0, True, "q325", "2025-07-01")
    assert (q4.value, q4.is_derived, q4.accn, q4.period_start, q4.fiscal_quarter) == (70.0, True, "k25", "2025-10-01", 4)
    assert _get(items, "ocf", "annual", "2025-12-31").value == 250.0


def test_no_derived_q4_without_siblings(items):
    assert _get(items, "ocf", "annual", "2024-12-31").value == 200.0
    assert _get(items, "ocf", "quarter", "2024-12-31") is None
    assert [i for i in items if i.line_item == "ocf" and i.fiscal_year == 2024 and i.period_kind == "quarter"] == []


def test_per_share_never_derived(items):
    assert _get(items, "eps_diluted", "annual", "2025-12-31").value == 2.0
    assert [_get(items, "eps_diluted", "quarter", e).value for e in ("2025-03-31", "2025-06-30", "2025-09-30")] == [0.5, 0.5, 0.5]
    assert _get(items, "eps_diluted", "quarter", "2025-12-31") is None


def test_instants_at_period_ends(items):
    assert _get(items, "total_assets", "annual", "2024-12-31").value == 5050.0     # restated
    assert _get(items, "total_assets", "annual", "2025-12-31").value == 5500.0
    q = {e: _get(items, "total_assets", "quarter", e) for e in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31")}
    assert [q[e].value for e in q] == [5100.0, 5200.0, 5300.0, 5500.0]
    assert [q[e].fiscal_quarter for e in q] == [1, 2, 3, 4]
    assert _get(items, "total_assets", "quarter", "2024-12-31").fiscal_quarter == 4
    assert all(i.period_start == "" for i in q.values())


def test_priority_and_unmapped_concepts(items):
    so = _get(items, "shares_outstanding", "annual", "2025-12-31")
    assert (so.value, so.concept) == (990.0, "CommonStockSharesOutstanding")     # us-gaap beats dei
    assert _get(items, "shares_outstanding", "quarter", "2026-01-20") is None       # not a period end
    assert not [i for i in items if "OtherAssets" in i.concept]
    assert _get(items, "capex", "annual", "2025-12-31").value == 40.0
    assert [i for i in items if i.line_item == "capex" and i.period_kind == "quarter"] == []


def test_in_progress_year_without_annual():
    rules = [ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1)]
    facts = [
        Fact("us-gaap", "Revenues", "USD", "2026-01-26", "2026-04-26", 10.0, 2027, "Q1", "10-Q", "2026-05-20", "a"),
        Fact("us-gaap", "Revenues", "USD", "2026-04-27", "2026-07-26", 11.0, 2027, "Q2", "10-Q", "2026-08-20", "b"),
    ]
    out = S.rebuild(facts, rules)
    assert sorted((i.fiscal_year, i.fiscal_quarter, i.value) for i in out) == [(2027, 1, 10.0), (2027, 2, 11.0)]


def test_instant_item_with_duration_facts_yields_unique_keys():
    # Some filers tag StockholdersEquity both as an instant (balance sheet) and as a
    # duration (equity roll-forward). The line item must still have one row per period.
    rules = [ConceptRule("stockholders_equity", "balance", "instant", "us-gaap", "StockholdersEquity", 1),
             ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1)]
    facts = [
        Fact("us-gaap", "StockholdersEquity", "USD", "", "2025-12-31", 500.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
        Fact("us-gaap", "StockholdersEquity", "USD", "2025-01-01", "2025-12-31", 500.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
        Fact("us-gaap", "StockholdersEquity", "USD", "2025-10-01", "2025-12-31", 500.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
        Fact("us-gaap", "Revenues", "USD", "2025-01-01", "2025-12-31", 1000.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
    ]
    out = S.rebuild(facts, rules)
    keys = [(i.line_item, i.period_kind, i.period_end) for i in out]
    assert len(keys) == len(set(keys))
    eq = [i for i in out if i.line_item == "stockholders_equity"]
    assert {(i.period_kind, i.period_end, i.value) for i in eq} == {("annual", "2025-12-31", 500.0), ("quarter", "2025-12-31", 500.0)}


def test_ttm_length_facts_in_a_10q_are_not_annual_rows():
    # Amazon-style: a 10-Q reports "twelve months ended June 30". Same length as a
    # fiscal year, but it is not one; only fp = FY facts may become annual rows.
    rules = [ConceptRule("net_income", "income", "duration", "us-gaap", "NetIncomeLoss", 1)]
    facts = [
        Fact("us-gaap", "NetIncomeLoss", "USD", "2025-01-01", "2025-12-31", 100.0, 2025, "FY", "10-K", "2026-02-06", "k25"),
        Fact("us-gaap", "NetIncomeLoss", "USD", "2025-07-01", "2026-06-30", 130.0, 2026, "Q2", "10-Q", "2026-07-31", "q226"),
        Fact("us-gaap", "NetIncomeLoss", "USD", "2026-04-01", "2026-06-30", 40.0, 2026, "Q2", "10-Q", "2026-07-31", "q226"),
        Fact("us-gaap", "NetIncomeLoss", "USD", "2025-01-01", "2025-12-31", 100.0, None, None, "DEF 14A", "2026-04-09", "proxy"),
    ]
    out = S.rebuild(facts, rules)
    annual = [(i.period_end, i.fiscal_year, i.value, i.accn) for i in out if i.period_kind == "annual"]
    assert annual == [("2025-12-31", 2025, 100.0, "k25")]              # the proxy copy and the TTM row are ignored
    assert [(i.period_end, i.value) for i in out if i.period_kind == "quarter"] == [("2026-06-30", 40.0)]


def test_fiscal_year_label_follows_the_filers_own_10k():
    # Home Depot-style: the year ending 2025-02-02 is "fiscal 2024" in its own 10-K.
    rules = [ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1),
             ConceptRule("total_assets", "balance", "instant", "us-gaap", "Assets", 1)]
    facts = [
        Fact("us-gaap", "Revenues", "USD", "2024-02-05", "2025-02-02", 500.0, 2024, "FY", "10-K", "2025-03-20", "k24"),
        Fact("us-gaap", "Revenues", "USD", "2025-02-03", "2026-02-01", 520.0, 2025, "FY", "10-K", "2026-03-19", "k25"),
        Fact("us-gaap", "Revenues", "USD", "2024-02-05", "2025-02-02", 501.0, 2025, "FY", "10-K", "2026-03-19", "k25"),   # restated comparative
        Fact("us-gaap", "Assets", "USD", "", "2025-02-02", 90.0, 2024, "FY", "10-K", "2025-03-20", "k24"),
    ]
    out = S.rebuild(facts, rules)
    rev = {i.period_end: (i.fiscal_year, i.value) for i in out if i.line_item == "revenue" and i.period_kind == "annual"}
    assert rev == {"2025-02-02": (2024, 501.0), "2026-02-01": (2025, 520.0)}
    assets = [i for i in out if i.line_item == "total_assets" and i.period_kind == "annual"][0]
    assert assets.fiscal_year == 2024


def test_calendar_year_disclosures_in_a_june_filer_do_not_create_fiscal_years():
    # ADP-style June fiscal year. Its 10-K also tags a calendar-year pension period
    # with fp = FY; that period is not a fiscal year, and a December balance sheet
    # from a 10-Q must not become an "annual" row.
    rules = [ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1),
             ConceptRule("net_income", "income", "duration", "us-gaap", "NetIncomeLoss", 1),
             ConceptRule("total_assets", "balance", "instant", "us-gaap", "Assets", 1)]
    facts = [
        Fact("us-gaap", "Revenues", "USD", "2024-07-01", "2025-06-30", 200.0, 2025, "FY", "10-K", "2025-08-06", "k25"),
        Fact("us-gaap", "NetIncomeLoss", "USD", "2024-07-01", "2025-06-30", 40.0, 2025, "FY", "10-K", "2025-08-06", "k25"),
        Fact("us-gaap", "DefinedBenefitPlanContributionsByEmployer", "USD", "2025-01-01", "2025-12-31", 3.0, 2025, "FY", "10-K", "2025-08-06", "k25"),
        Fact("us-gaap", "Assets", "USD", "", "2025-06-30", 500.0, 2025, "FY", "10-K", "2025-08-06", "k25"),
        Fact("us-gaap", "Assets", "USD", "", "2025-12-31", 800.0, 2026, "Q2", "10-Q", "2026-02-01", "q226"),
    ]
    out = S.rebuild(facts, rules)
    annual = {(i.line_item, i.period_end): i.fiscal_year for i in out if i.period_kind == "annual"}
    assert annual == {("revenue", "2025-06-30"): 2025, ("net_income", "2025-06-30"): 2025, ("total_assets", "2025-06-30"): 2025}


def test_fiscal_year_labels_come_only_from_annual_report_forms_and_stay_sane():
    rules = [ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1)]
    facts = [
        # the original 10-K labels 2024-12-31 as fiscal 2024
        Fact("us-gaap", "Revenues", "USD", "2024-01-01", "2024-12-31", 100.0, 2024, "FY", "10-K", "2025-02-10", "k24"),
        # an 8-K recast filed later carries fy 2025 for the same period: not an annual report, must not relabel
        Fact("us-gaap", "Revenues", "USD", "2024-01-01", "2024-12-31", 101.0, 2025, "FY", "8-K", "2025-06-01", "recast"),
        # a 10-K whose own year end is 2022-12-31 but whose fy tag is absurdly 2024: label falls back to the calendar year
        Fact("us-gaap", "Revenues", "USD", "2022-01-01", "2022-12-31", 80.0, 2024, "FY", "10-K", "2023-02-10", "k22"),
    ]
    out = {i.period_end: (i.fiscal_year, i.value) for i in S.rebuild(facts, rules) if i.period_kind == "annual"}
    assert out == {"2024-12-31": (2024, 101.0), "2022-12-31": (2022, 80.0)}


def test_mistagged_fiscal_year_does_not_collide_with_a_neighbour():
    # Honeywell-style: the FY2021 10-K tags its own year fy=2020. Two ends cannot share
    # a label; the end whose calendar year matches keeps it, the other falls back.
    rules = [ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1)]
    facts = [
        Fact("us-gaap", "Revenues", "USD", "2020-01-01", "2020-12-31", 90.0, 2020, "FY", "10-K", "2021-02-12", "k20"),
        Fact("us-gaap", "Revenues", "USD", "2021-01-01", "2021-12-31", 95.0, 2020, "FY", "10-K", "2022-02-11", "k21"),
    ]
    out = {i.period_end: i.fiscal_year for i in S.rebuild(facts, rules) if i.period_kind == "annual"}
    assert out == {"2020-12-31": 2020, "2021-12-31": 2021}


def test_first_filed_survives_later_re_reporting():
    rules = [ConceptRule("total_assets", "balance", "instant", "us-gaap", "Assets", 1),
             ConceptRule("revenue", "income", "duration", "us-gaap", "Revenues", 1)]
    facts = [
        Fact("us-gaap", "Assets", "USD", "", "2025-12-31", 500.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
        Fact("us-gaap", "Assets", "USD", "", "2025-12-31", 505.0, 2026, "Q1", "10-Q", "2026-05-01", "q126"),   # re-reported comparative
        Fact("us-gaap", "Revenues", "USD", "2025-01-01", "2025-12-31", 1000.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
        Fact("us-gaap", "Revenues", "USD", "2025-10-01", "2025-12-31", 260.0, 2025, "FY", "10-K", "2026-02-01", "k25"),
        Fact("us-gaap", "Revenues", "USD", "2025-01-01", "2025-09-30", 740.0, 2025, "Q3", "10-Q", "2025-11-01", "q325"),
        Fact("us-gaap", "Revenues", "USD", "2025-01-01", "2025-03-31", 240.0, 2025, "Q1", "10-Q", "2025-05-01", "q125"),
        Fact("us-gaap", "Revenues", "USD", "2025-01-01", "2025-06-30", 490.0, 2025, "Q2", "10-Q", "2025-08-01", "q225"),
    ]
    out = {(i.line_item, i.period_kind, i.period_end): i for i in S.rebuild(facts, rules)}
    assets = out[("total_assets", "annual", "2025-12-31")]
    assert (assets.value, assets.filed, assets.first_filed) == (505.0, "2026-05-01", "2026-02-01")
    q2 = out[("revenue", "quarter", "2025-06-30")]                      # derived from H1 - Q1
    assert q2.is_derived and q2.first_filed == "2025-08-01"


def test_other_ppe_capex_maps_without_changing_other_companies(items):
    # the seed row is additive: every existing fixture shapes identically with and without it
    all_rules = load_rules()
    old_rules = [r for r in all_rules if r.concept != "PaymentsToAcquireOtherPropertyPlantAndEquipment"]
    assert len(old_rules) == len(all_rules) - 1
    assert S.rebuild(parse_company_facts(json.loads((FIXTURES / "sec" / "companyfacts_SAMPLE.json").read_text())), old_rules) == items


def test_other_ppe_is_the_capex_when_the_usual_concept_is_missing():
    facts = [Fact("us-gaap", "PaymentsToAcquireOtherPropertyPlantAndEquipment", "USD", "2025-01-01", "2025-12-31", 30.0, 2025, "FY", "10-K", "2026-02-01", "k25")]
    out = S.rebuild(facts, load_rules())
    assert [(i.line_item, i.period_kind, i.value, i.concept) for i in out] == [
        ("capex", "annual", 30.0, "PaymentsToAcquireOtherPropertyPlantAndEquipment")]


def test_the_usual_capex_concept_wins_over_other_ppe():
    f = lambda c, v: Fact("us-gaap", c, "USD", "2025-01-01", "2025-12-31", v, 2025, "FY", "10-K", "2026-02-01", "k25")
    out = S.rebuild([f("PaymentsToAcquirePropertyPlantAndEquipment", 40.0), f("PaymentsToAcquireOtherPropertyPlantAndEquipment", 30.0)], load_rules())
    assert [(i.line_item, i.value) for i in out] == [("capex", 40.0)]


# ---- gross profit computed when no GrossProfit is filed (2026-11-27: Lilly, Waste Management, Amazon)

def _dur(concept, start, end, value, fp, form, filed, accn, fy=2026):
    return Fact("us-gaap", concept, "USD", start, end, value, fy, fp, form, filed, accn)


def test_gross_profit_is_revenue_less_cost_when_none_is_filed():
    facts = [
        _dur("Revenues", "2026-07-01", "2026-09-30", 24_397.0, "Q3", "10-Q", "2026-10-29", "q3"),
        _dur("CostOfGoodsAndServicesSold", "2026-07-01", "2026-09-30", 3_933.0, "Q3", "10-Q", "2026-10-29", "q3"),
        _dur("Revenues", "2025-01-01", "2025-12-31", 65_000.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("CostOfGoodsAndServicesSold", "2025-01-01", "2025-12-31", 11_000.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
    ]
    out = {(i.line_item, i.period_kind, i.period_end): i for i in S.rebuild(facts, load_rules())}
    q = out[("gross_profit", "quarter", "2026-09-30")]
    assert (q.value, q.is_derived, q.concept, q.period_start) == (20_464.0, True, "CostOfGoodsAndServicesSold", "2026-07-01")
    assert (q.fiscal_year, q.fiscal_quarter, q.filed, q.accn) == (out[("revenue", "quarter", "2026-09-30")].fiscal_year, 3,
                                                                  "2026-10-29", "q3")
    a = out[("gross_profit", "annual", "2025-12-31")]
    assert (a.value, a.is_derived) == (54_000.0, True)


def test_a_filed_gross_profit_is_never_replaced():
    facts = [
        _dur("Revenues", "2025-01-01", "2025-12-31", 100.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("CostOfRevenue", "2025-01-01", "2025-12-31", 30.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("GrossProfit", "2025-01-01", "2025-12-31", 65.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
    ]
    gp = [i for i in S.rebuild(facts, load_rules()) if i.line_item == "gross_profit"]
    assert [(i.value, i.concept, i.is_derived) for i in gp] == [(65.0, "GrossProfit", False)]


def test_computed_gross_profit_takes_the_later_filing_and_first_public_date():
    facts = [
        _dur("Revenues", "2025-01-01", "2025-12-31", 100.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("CostOfRevenue", "2025-01-01", "2025-12-31", 30.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("CostOfRevenue", "2025-01-01", "2025-12-31", 32.0, "FY", "10-K", "2027-02-10", "k26", fy=2026),
    ]
    out = {(i.line_item, i.period_kind): i for i in S.rebuild(facts, load_rules())}
    gp = out[("gross_profit", "annual")]
    assert (gp.value, gp.filed, gp.accn) == (68.0, "2027-02-10", "k26")
    # public once both lines were: the revenue and the cost both first appeared on 2026-02-12
    assert gp.first_filed == max(out[("revenue", "annual")].first_filed, out[("cost_of_revenue", "annual")].first_filed)


@pytest.mark.parametrize("revenue,cost,cost_start", [
    (100.0, -5.0, "2025-01-01"),      # a negative cost is a tagging or differencing error, not a cost
    (0.0, 10.0, "2025-01-01"),        # no revenue: no gross profit to state
    (100.0, 30.0, "2025-01-02"),      # the two lines do not cover the same days
])
def test_no_gross_profit_from_inputs_that_do_not_fit(revenue, cost, cost_start):
    facts = [
        _dur("Revenues", "2025-01-01", "2025-12-31", revenue, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("CostOfRevenue", cost_start, "2025-12-31", cost, "FY", "10-K", "2026-02-12", "k25", fy=2025),
    ]
    assert not [i for i in S.rebuild(facts, load_rules()) if i.line_item == "gross_profit"]


def test_operating_income_is_never_computed_from_other_lines():
    # pretax - NonoperatingIncomeExpense is operating income only where the filer's nonoperating line holds every
    # item below it; at 10 of 34 warehouse filers checked on 2026-11-27 it leaves interest out, so it is not derived
    facts = [
        _dur("Revenues", "2025-01-01", "2025-12-31", 100.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("NonoperatingIncomeExpense", "2025-01-01", "2025-12-31", -4.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
        _dur("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
             "2025-01-01", "2025-12-31", 40.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
    ]
    assert not [i for i in S.rebuild(facts, load_rules()) if i.line_item == "operating_income"]


def test_rnd_excluding_acquired_ipr_and_d_is_the_rnd_line_when_the_usual_concept_is_missing():
    # Lilly tags its R&D line this way since its 2023 Q3 10-Q (acquired IPR&D is its own line)
    facts = [_dur("ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost", "2025-01-01", "2025-12-31", 4_247.0,
                  "FY", "10-K", "2026-02-12", "k25", fy=2025)]
    out = [i for i in S.rebuild(facts, load_rules()) if i.line_item == "research_and_development"]
    assert [(i.value, i.concept) for i in out] == [(4_247.0, "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost")]


def test_the_usual_rnd_concept_wins():
    facts = [_dur("ResearchAndDevelopmentExpense", "2025-01-01", "2025-12-31", 50.0, "FY", "10-K", "2026-02-12", "k25", fy=2025),
             _dur("ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost", "2025-01-01", "2025-12-31", 45.0,
                  "FY", "10-K", "2026-02-12", "k25", fy=2025)]
    out = [i for i in S.rebuild(facts, load_rules()) if i.line_item == "research_and_development"]
    assert [(i.value, i.concept) for i in out] == [(50.0, "ResearchAndDevelopmentExpense")]


def test_sales_under_contracts_give_way_to_the_whole_revenue_they_are_part_of():
    """Berkshire tags both: contract sales leave out its insurance premiums. A smaller figure under the wider name
    (an old filing's) does not replace them, and a period with one of the two keeps it."""
    part, whole = "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"
    facts = [_dur(c, f"{y}-01-01", f"{y}-12-31", v, "FY", "10-K", f"{y + 1}-02-20", str(y), fy=y)
             for y, c, v in ((2023, part, 10.0), (2024, part, 20.0), (2024, whole, 33.0), (2025, part, 30.0),
                             (2025, whole, 9.0))]
    rules = [ConceptRule("revenue", "income", "duration", "us-gaap", c, p) for p, c in ((1, part), (2, whole))]
    got = {i.period_end: (i.value, i.concept) for i in S.rebuild(facts, rules) if i.period_kind == "annual"}
    assert got == {"2023-12-31": (10.0, part), "2024-12-31": (33.0, whole), "2025-12-31": (30.0, part)}

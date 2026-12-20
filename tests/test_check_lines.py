"""The statement-line checks: `repeats`, `scale` and `years` hold an annual line that cannot be right. A case named for a
public company (NVDA, ADSK, COKE, TJX) uses that company's own figures as the collector read them from its public
filings; every other case, and every held or candidate name, is a made-up company (AAA, BBB/BBC, CCC, DDD). Each case
has a near miss that must not be held."""
import csv
import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

import financial_data_collector
from financial_data_collector import check, config as C
from financial_data_collector.check import CheckContext, lines
from financial_data_collector.models import AccountRef, HoldingBandRow, LineItem, PositionRow, Snapshot
from financial_data_collector.store import Store

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
NVDA, ADSK, COKE = "0001045810", "0000769397", "0000317540"
# made-up companies: AAA, CCC and DDD one symbol each, TWO_CLASSES two share classes (BBB and BBC) on one CIK
AAA, CCC, TWO_CLASSES = "0000000011", "0000000013", "0000000012"


@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    Store.open(tmp_path / "data" / "warehouse.db").close()
    return C.load_config(tmp_path)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path, migrate=False)
    yield s
    s.close()


def _ctx(store, cfg):
    return CheckContext(store=store, cfg=cfg, fetch=None, outside=None, now=NOW)


def _company(store, cik, *symbols):
    for s in symbols:
        store.upsert_security(s, s, "stock")
        store.set_security_cik(s, cik, s)


def _lines(store, cik, *series):
    """series: (line_item, [(period_end, value), ...]); annual rows, fiscal year = the period end's year, one filing
    per period (the accession names the year)."""
    items = [LineItem(item, "annual", "", end, int(end[:4]), None, value, "us-gaap:X", end,
                      f"{cik}-{end[2:4]}-000001")
             for item, rows in series for end, value in rows]
    store.replace_line_items(cik, items)


NVDA_DEBT = ("debt_issued", [("2016-01-31", 0.0), ("2017-01-29", 1_980_000_000.0), ("2018-01-28", 1_980_000_000.0),
                             ("2019-01-27", 1_980_000_000.0), ("2020-01-26", 1_980_000_000.0),
                             ("2021-01-31", 4_971_000_000.0)])
NVDA_STI = ("short_term_investments", [("2018-01-28", 3_106_000_000.0), ("2019-01-27", 6_640_000_000.0),
                                       ("2020-01-26", 1_000_000.0), ("2021-01-31", 10_714_000_000.0),
                                       ("2022-01-30", 19_218_000_000.0)])


# ---- repeats -----------------------------------------------------------------------------------

HELD_DEBT = ["2017-01-29", "2018-01-28", "2019-01-27", "2020-01-26"]


def test_repeats_holds_nvda_debt_issued(store, cfg):
    _company(store, NVDA, "NVDA")
    _lines(store, NVDA, NVDA_DEBT)
    found = lines.repeats(_ctx(store, cfg))
    # one hold per held period end, so a quarter row inside the run is not blanked
    assert [(f.date_from, f.date_to) for f in found] == [(end, end) for end in HELD_DEBT]
    for f in found:
        assert (f.check_name, f.symbol, f.field, f.severity) == ("repeats", "NVDA", "debt_issued", "hold")
        assert [p["period_end"] for p in f.evidence["periods"]] == HELD_DEBT
        assert {p["value"] for p in f.evidence["periods"]} == {1_980_000_000.0}
        assert len({p["accn"] for p in f.evidence["periods"]}) == 4
        assert "1,980,000,000" in f.message and "4" in f.message and "2017-01-29" in f.message
        json.dumps(f.evidence)                                 # stored as JSON


def test_repeats_leaves_a_quarter_inside_the_run(store, cfg):
    _company(store, NVDA, "NVDA")
    items = [LineItem("debt_issued", "annual", "", end, int(end[:4]), None, v, "us-gaap:X", end, f"a{end}")
             for end, v in NVDA_DEBT[1]]
    items.append(LineItem("debt_issued", "quarter", "", "2018-07-29", 2019, 2, 5e8, "us-gaap:X", "2018-08-20", "q"))
    store.replace_line_items(NVDA, items)
    rep = check.run_check(cfg, now=NOW, store=store, only=["repeats"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.errors) == (4, [])
    assert [tuple(r) for r in store.query(
        "SELECT period_end, value FROM company_lines WHERE symbol = 'NVDA' AND period_kind = 'quarter'")] == [
        ("2018-07-29", 5e8)]


def test_repeats_leaves_two_years_alone(store, cfg):
    _company(store, AAA, "AAA")
    _lines(store, AAA,
           ("debt_issued", [("2017-01-29", 2e9), ("2018-01-28", 2e9), ("2019-01-27", 3e9)]),       # two years only
           ("interest_expense", [("2017-01-29", 900_000.0), ("2018-01-28", 900_000.0),            # under repeat_min
                                 ("2019-01-27", 900_000.0)]),
           ("revenue", [("2017-01-29", 5e9), ("2018-01-28", 5e9), ("2019-01-27", 6e9), ("2020-01-26", 6e9)]))
    assert lines.repeats(_ctx(store, cfg)) == []


def test_repeats_leaves_dividends_and_balances(store, cfg):
    _company(store, COKE, "COKE")
    _lines(store, COKE,
           ("dividends_paid", [("2019-12-31", 9_374_000.0), ("2020-12-31", 9_374_000.0), ("2021-12-31", 9_374_000.0),
                               ("2022-12-31", 9_374_000.0)]),
           ("goodwill", [("2019-12-31", 165_903_000.0), ("2020-12-31", 165_903_000.0),
                         ("2021-12-31", 165_903_000.0), ("2022-12-31", 165_903_000.0)]),
           ("shares_diluted", [("2019-12-31", 9_400_000.0), ("2020-12-31", 9_400_000.0),
                               ("2021-12-31", 9_400_000.0)]))
    assert lines.repeats(_ctx(store, cfg)) == []


def test_repeats_settings_come_from_config(store, cfg):
    _company(store, AAA, "AAA")
    _lines(store, AAA, ("debt_issued", [("2017-01-29", 2e9), ("2018-01-28", 2e9), ("2019-01-27", 3e9)]))
    two = C.CheckSettings(repeat_years=2)
    found = lines.repeats(_ctx(store, replace(cfg, check=two)))
    assert [(f.date_from, f.date_to) for f in found] == [("2017-01-29", "2017-01-29"), ("2018-01-28", "2018-01-28")]
    assert lines.repeats(_ctx(store, replace(cfg, check=C.CheckSettings(repeat_years=2, repeat_min=3e9)))) == []


# ---- scale -------------------------------------------------------------------------------------

def test_scale_holds_nvda_short_term_investments(store, cfg):
    _company(store, NVDA, "NVDA")
    _lines(store, NVDA, NVDA_STI)
    (f,) = lines.scale(_ctx(store, cfg))
    assert (f.check_name, f.symbol, f.field, f.severity) == ("scale", "NVDA", "short_term_investments", "hold")
    assert (f.date_from, f.date_to) == ("2020-01-26", "2020-01-26")
    assert f.evidence["value"] == 1_000_000.0 and f.evidence["accn"] == f"{NVDA}-20-000001"
    assert (f.evidence["before"]["period_end"], f.evidence["before"]["value"]) == ("2019-01-27", 6_640_000_000.0)
    assert (f.evidence["after"]["period_end"], f.evidence["after"]["value"]) == ("2021-01-31", 10_714_000_000.0)
    assert "smaller" in f.message
    json.dumps(f.evidence)


def test_scale_holds_adsk_shares(store, cfg):
    _company(store, ADSK, "ADSK")
    _lines(store, ADSK, ("shares_outstanding", [("2010-01-31", 228_900_000.0), ("2011-01-31", 227.0),
                                                ("2012-01-31", 225_900_000.0)]))
    (f,) = lines.scale(_ctx(store, cfg))
    assert (f.symbol, f.field, f.date_from, f.date_to) == ("ADSK", "shares_outstanding", "2011-01-31", "2011-01-31")


def test_scale_holds_a_value_far_larger_than_both_neighbors(store, cfg):
    _company(store, CCC, "CCC")
    _lines(store, CCC, ("revenue", [("2010-01-31", 2.0e9), ("2011-01-31", 2.1e15), ("2012-01-31", 2.2e9)]))
    (f,) = lines.scale(_ctx(store, cfg))
    assert (f.field, f.date_from) == ("revenue", "2011-01-31") and "larger" in f.message


def test_scale_leaves_zero_and_lumpy_flows(store, cfg):
    _company(store, AAA, "AAA")
    _lines(store, AAA,
           ("revenue", [("2017-01-29", 5e9), ("2018-01-28", 0.0), ("2019-01-27", 5.5e9)]),          # a zero: real
           ("buybacks", [("2017-01-29", 2e9), ("2018-01-28", 1e6), ("2019-01-27", 3e9)]),           # lumpy
           ("debt_issued", [("2017-01-29", 2e9), ("2018-01-28", 1e6), ("2019-01-27", 3e9)]),
           ("debt_repaid", [("2017-01-29", 2e9), ("2018-01-28", 1e6), ("2019-01-27", 3e9)]),
           ("dividends_paid", [("2017-01-29", 2e9), ("2018-01-28", 1e6), ("2019-01-27", 3e9)]),
           ("ocf", [("2017-01-29", 2e9), ("2018-01-28", 5e6), ("2019-01-27", 3e9)]))                # 400x: not 500
    assert lines.scale(_ctx(store, cfg)) == []


def test_scale_leaves_net_items_that_cross_zero(store, cfg):
    """TJX's pandemic year: a -1M tax between steady ~1.1B years is real (pretax 89M, net income 90M); net and
    difference items rightly sit near zero in a break-even or quiet year."""
    tjx = "0000109198"
    _company(store, tjx, "TJX")
    near_zero = [("2020-02-01", 1_134_000_000.0), ("2021-01-30", -1_000_000.0), ("2022-01-29", 1_115_000_000.0)]
    _lines(store, tjx, *((item, near_zero) for item in sorted(lines.NET_ITEMS)))
    assert lines.NET_ITEMS == {"income_tax", "pretax_income", "operating_income", "net_income",
                               "investing_cash_flow", "financing_cash_flow"}
    assert lines.scale(_ctx(store, cfg)) == []
    _lines(store, tjx, ("revenue", near_zero))                      # a gross line still is held
    (f,) = lines.scale(_ctx(store, cfg))
    assert (f.symbol, f.field, f.date_from) == ("TJX", "revenue", "2021-01-30")


def test_scale_needs_steady_neighbors(store, cfg):
    _company(store, AAA, "AAA")
    _lines(store, AAA, ("short_term_investments", [("2019-01-27", 1e9), ("2020-01-26", 1e5), ("2021-01-31", 4e9)]),
           ("cash", [("2019-01-27", 1e9), ("2020-01-26", 1e5), ("2021-01-31", 0.0)]))              # a zero neighbor
    assert lines.scale(_ctx(store, cfg)) == []


# ---- neighbors across a gap (Review Focus 2) ----------------------------------------------------

def test_gap_breaks_neighbors(store, cfg):
    _company(store, AAA, "AAA")
    _lines(store, AAA,
           ("short_term_investments", [("2015-01-25", 5e9), ("2016-01-31", 1e6), ("2018-01-28", 6e9)]),   # 728 days
           ("debt_issued", [("2015-01-25", 2e9), ("2016-01-31", 2e9), ("2018-01-28", 2e9)]))
    assert lines.scale(_ctx(store, cfg)) == []
    assert lines.repeats(_ctx(store, cfg)) == []


def test_a_53_week_year_is_still_a_neighbor(store, cfg):
    _company(store, AAA, "AAA")
    _lines(store, AAA, ("revenue", [("2019-01-27", 4e9), ("2020-02-02", 4e9), ("2021-01-31", 4e9)]))   # 371 days
    assert [f.date_from for f in lines.repeats(_ctx(store, cfg))] == ["2019-01-27", "2020-02-02", "2021-01-31"]


def test_quarters_are_not_read(store, cfg):
    _company(store, AAA, "AAA")
    store.replace_line_items(AAA, [LineItem("revenue", "quarter", "", end, 2020, q, 4e9, "us-gaap:X", end, "a")
                                    for q, end in enumerate(("2020-04-26", "2020-07-26", "2020-10-25"), 1)])
    assert lines.repeats(_ctx(store, cfg)) == [] and lines.scale(_ctx(store, cfg)) == []


# ---- one company, several symbols (Review Focus 1) ----------------------------------------------

def _view(store, symbol, item):
    return [tuple(r) for r in store.query("SELECT period_end, value, hold_id IS NOT NULL FROM company_lines "
                                          "WHERE symbol = ? AND line_item = ? ORDER BY period_end", (symbol, item))]


def test_hold_written_for_every_symbol_of_the_cik(store, cfg):
    _company(store, TWO_CLASSES, "BBC", "BBB")
    _lines(store, TWO_CLASSES, ("debt_issued", [("2017-12-31", 5e9), ("2018-12-31", 5e9), ("2019-12-31", 5e9)]),
           ("short_term_investments", [("2017-12-31", 9e10), ("2018-12-31", 9e4), ("2019-12-31", 1e11)]))
    assert sorted(f.symbol for f in lines.repeats(_ctx(store, cfg))) == ["BBB"] * 3 + ["BBC"] * 3
    assert sorted(f.symbol for f in lines.scale(_ctx(store, cfg))) == ["BBB", "BBC"]
    rep = check.run_check(cfg, now=NOW, store=store, only=["repeats", "scale"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.errors) == (8, [])
    for symbol in ("BBC", "BBB"):
        assert _view(store, symbol, "debt_issued") == [("2017-12-31", None, 1), ("2018-12-31", None, 1),
                                                       ("2019-12-31", None, 1)]
        assert _view(store, symbol, "short_term_investments") == [("2017-12-31", 9e10, 0), ("2018-12-31", None, 1),
                                                                  ("2019-12-31", 1e11, 0)]


def test_a_company_with_no_symbol_gets_no_finding(store, cfg):
    _lines(store, NVDA, NVDA_DEBT, NVDA_STI)
    assert lines.repeats(_ctx(store, cfg)) == [] and lines.scale(_ctx(store, cfg)) == []


# ---- a fixed figure clears its hold (Review Focus 3) --------------------------------------------

def test_fixed_value_clears_hold(store, cfg):
    _company(store, NVDA, "NVDA")
    _lines(store, NVDA, NVDA_DEBT, NVDA_STI)
    rep = check.run_check(cfg, now=NOW, store=store, only=["repeats", "scale"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.errors) == (5, [])
    assert _view(store, "NVDA", "short_term_investments")[2] == ("2020-01-26", None, 1)
    fixed_debt = ("debt_issued", [(end, 0.0 if end != "2017-01-29" else v) for end, v in NVDA_DEBT[1]])
    fixed_sti = ("short_term_investments", [(end, 1_000_000_000.0 if v == 1_000_000.0 else v) for end, v in NVDA_STI[1]])
    _lines(store, NVDA, fixed_debt, fixed_sti)                      # the collector read the filings again
    later = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    rep = check.run_check(cfg, now=later, store=store, only=["repeats", "scale"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.errors) == (0, [])
    assert store.query("SELECT COUNT(*) FROM check_findings WHERE cleared_at IS NULL")[0][0] == 0
    assert store.query("SELECT COUNT(*) FROM check_findings WHERE cleared_at IS NOT NULL")[0][0] == 5
    assert _view(store, "NVDA", "short_term_investments")[2] == ("2020-01-26", 1_000_000_000.0, 0)


# ---- years ---------------------------------------------------------------------------------------

def _labelled(store, cik, periods, items=("revenue", "net_income")):
    """Annual rows of `items` for each (period_end, fiscal_year); one filing per period."""
    store.replace_line_items(cik, [LineItem(item, "annual", "", end, fy, None, 1e9, "us-gaap:X", end,
                                            f"{cik}-{end[2:4]}-000001")
                                   for end, fy in periods for item in items])


def test_years_holds_nvda_2011_collision(store, cfg):
    """NVDA's labels as the collector read them: fiscal 2011 on two period ends, and no 2014 (2014-01-26 reads 2013:
    one off, not held)."""
    _company(store, NVDA, "NVDA")
    _labelled(store, NVDA, [("2010-01-31", 2010), ("2011-01-30", 2011), ("2012-01-29", 2011), ("2013-01-27", 2012),
                            ("2014-01-26", 2013), ("2015-01-25", 2015)])
    found = lines.years(_ctx(store, cfg))
    assert [(f.check_name, f.symbol, f.field, f.date_from, f.date_to, f.severity) for f in found] == [
        ("years", "NVDA", "lines:*", "2011-01-30", "2011-01-30", "hold"),
        ("years", "NVDA", "lines:*", "2012-01-29", "2012-01-29", "hold")]
    first, second = found
    assert first.evidence["fiscal_year"] == 2011 and first.evidence["period_end"] == "2011-01-30"
    assert first.evidence["shared_with"] == [{"period_end": "2012-01-29", "fiscal_year": 2011}]
    assert second.evidence["shared_with"] == [{"period_end": "2011-01-30", "fiscal_year": 2011}]
    assert first.evidence["accns"] == [f"{NVDA}-11-000001"] and first.evidence["cik"] == NVDA
    assert "2011" in first.message and "2012-01-29" in first.message
    json.dumps(first.evidence)


def test_years_holds_a_label_far_from_its_period(store, cfg):
    _company(store, AAA, "AAA")
    _labelled(store, AAA, [("2015-01-25", 2015), ("2016-01-31", 2013), ("2017-01-29", 2017)])
    (f,) = lines.years(_ctx(store, cfg))
    assert (f.field, f.date_from, f.date_to) == ("lines:*", "2016-01-31", "2016-01-31")
    assert f.evidence["fiscal_year"] == 2013 and f.evidence["shared_with"] == []
    assert "2013" in f.message and "2016" in f.message


def test_years_leaves_52_53_week_years(store, cfg):
    """A 52/53-week year ending near New Year: two period ends in one calendar year, or a label one year off its
    period end's year, are real (a retailer's fiscal 2016 ends 2016-12-31, its 2015 on 2016-01-02; TJX's fiscal 2016
    ends 2017-01-28)."""
    _company(store, AAA, "AAA")
    _company(store, "0000109198", "TJX")
    _labelled(store, AAA, [("2016-01-02", 2015), ("2016-12-31", 2016), ("2017-12-30", 2017), ("2018-12-29", 2018),
                            ("2020-01-04", 2019)])
    _labelled(store, "0000109198", [("2016-01-30", 2015), ("2017-01-28", 2016), ("2018-02-03", 2017),
                                    ("2021-01-30", 2020), ("2022-01-29", 2022)])
    assert lines.years(_ctx(store, cfg)) == []


def test_years_holds_every_symbol_of_the_cik(store, cfg):
    _company(store, TWO_CLASSES, "BBC", "BBB")
    _labelled(store, TWO_CLASSES, [("2015-12-31", 2015), ("2016-12-31", 2015)])
    found = lines.years(_ctx(store, cfg))
    assert sorted((f.symbol, f.date_from) for f in found) == [
        ("BBB", "2015-12-31"), ("BBB", "2016-12-31"), ("BBC", "2015-12-31"), ("BBC", "2016-12-31")]


def test_years_reads_annual_rows_only(store, cfg):
    _company(store, AAA, "AAA")
    store.replace_line_items(AAA, [LineItem("revenue", "quarter", "", end, 2020, q, 1e9, "us-gaap:X", end, "a")
                                    for q, end in enumerate(("2020-04-26", "2020-07-26", "2020-10-25"), 1)])
    assert lines.years(_ctx(store, cfg)) == []


def test_years_hold_blanks_every_line_of_the_period_and_clears(store, cfg):
    _company(store, AAA, "AAA")
    _labelled(store, AAA, [("2011-01-30", 2011), ("2012-01-29", 2011), ("2013-01-27", 2013)])
    rep = check.run_check(cfg, now=NOW, store=store, only=["years"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.errors) == (2, [])
    got = [tuple(r) for r in store.query("SELECT period_end, line_item, value IS NULL FROM company_lines "
                                         "WHERE symbol = 'AAA' ORDER BY period_end, line_item")]
    assert got == [("2011-01-30", "net_income", 1), ("2011-01-30", "revenue", 1),
                   ("2012-01-29", "net_income", 1), ("2012-01-29", "revenue", 1),
                   ("2013-01-27", "net_income", 0), ("2013-01-27", "revenue", 0)]
    _labelled(store, AAA, [("2011-01-30", 2011), ("2012-01-29", 2012), ("2013-01-27", 2013)])   # relabelled
    later = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    rep = check.run_check(cfg, now=later, store=store, only=["years"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.errors) == (0, [])
    assert store.query("SELECT COUNT(*) FROM company_lines WHERE value IS NULL")[0][0] == 0


# ---- the item lists ----------------------------------------------------------------------------

# Every concept-map item that is NOT a flow: balances, per-share items and share counts. A new item in the concept map
# must be added to FLOW_ITEMS or here, or the test below fails.
NOT_FLOWS = {
    "accounts_payable", "cash", "current_assets", "current_liabilities", "goodwill", "intangibles", "inventory",
    "long_term_debt", "ppe_net", "receivables", "retained_earnings", "short_term_investments", "stockholders_equity",
    "total_assets", "total_liabilities",                                                    # balances
    "dividends_per_share", "eps_basic", "eps_diluted",                                      # per share
    "shares_basic", "shares_diluted", "shares_outstanding",                                 # share counts
}


def test_flow_items_cover_the_concept_map():
    path = Path(financial_data_collector.__file__).parent / "seeds" / "concept_map.csv"
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    items = {r["line_item"] for r in rows}
    assert items == lines.FLOW_ITEMS | NOT_FLOWS
    assert not lines.FLOW_ITEMS & NOT_FLOWS
    kinds = {r["line_item"]: (r["statement"], r["kind"]) for r in rows}
    assert all(kinds[i][0] in ("income", "cashflow") and kinds[i][1] == "duration" for i in lines.FLOW_ITEMS)


def test_registered_before_the_engine_checks():
    names = list(check.CHECKS)
    assert check.CHECKS["repeats"] is lines.repeats and check.CHECKS["scale"] is lines.scale
    assert check.CHECKS["years"] is lines.years
    assert names[-2:] == ["scores", "split"]


def test_lines_imports_nothing_it_checks():
    text = Path(lines.__file__).read_text(encoding="utf-8").splitlines()
    imports = "\n".join(l for l in text if l.startswith(("from ", "import ")))
    assert imports and not re.search(r"derive|statements|collectors", imports)


# ---- config ------------------------------------------------------------------------------------

def test_line_settings_default_to_the_specs_values(cfg):
    c = cfg.check
    assert (c.repeat_min, c.repeat_years, c.scale_factor, c.scale_neighbors) == (1_000_000.0, 3, 500.0, 3.0)


def test_line_settings_can_be_set(tmp_path: Path):
    (tmp_path / "config.toml").write_text("[check]\nrepeat_min = 5e6\nrepeat_years = 4\nscale_factor = 1000\n"
                                          "scale_neighbors = 2\n")
    c = C.load_config(tmp_path).check
    assert (c.repeat_min, c.repeat_years, c.scale_factor, c.scale_neighbors) == (5e6, 4, 1000.0, 2.0)


@pytest.mark.parametrize("body", ["repeat_min = 0", "repeat_min = 'x'", "repeat_years = 1", "repeat_years = 2.5",
                                  "repeat_years = true", "scale_factor = 1", "scale_factor = -5",
                                  "scale_neighbors = 0.5", "scale_neighbors = false"])
def test_a_bad_line_setting_is_a_config_error(tmp_path: Path, body):
    (tmp_path / "config.toml").write_text(f"[check]\n{body}\n")
    with pytest.raises(C.ConfigError, match=r"\[check\]"):
        C.load_config(tmp_path)


# ---- own names: arithmetic and coverage warn (spec d, e) -----------------------------------------

def _own(store, symbol):
    """A held name: one position in the latest snapshot."""
    acct = AccountRef(label=f"Account {symbol}", institution="fidelity", account_type="brokerage")
    store.write_snapshot(Snapshot("2026-12-11", "test", [PositionRow(acct, symbol, symbol, 1.0, 1.0, 1.0)], []))


def _candidate(store, symbol):
    store.replace_candidate_bands([HoldingBandRow(symbol, None, "usual", (), (), ())], None)


def _full(end, **values):
    """Every core item and the two sums' terms for one annual period, consistent unless `values` says otherwise."""
    base = {"revenue": 100e9, "cost_of_revenue": 40e9, "gross_profit": 60e9, "operating_income": 30e9,
            "net_income": 20e9, "pretax_income": 25e9, "income_tax": 5e9, "ocf": 28e9, "capex": 4e9, "cash": 10e9,
            "long_term_debt": 8e9, "stockholders_equity": 50e9, "shares_diluted": 2.5e9, "total_assets": 120e9,
            "total_liabilities": 70e9}
    base.update(values)
    return [(item, end, v) for item, v in base.items() if v is not None]


def _periods(store, cik, *periods):
    """periods: lists of (line_item, period_end, value), as _full gives them."""
    store.replace_line_items(cik, [LineItem(item, "annual", "", end, int(end[:4]), None, v, "us-gaap:X", end,
                                            f"{cik}-{end[2:4]}-000001")
                                   for rows in periods for item, end, v in rows])


def test_arithmetic_warns_on_gross_profit_gap(store, cfg):
    _company(store, AAA, "AAA")
    _own(store, "AAA")
    _periods(store, AAA, _full("2024-01-28"), _full("2025-01-26", gross_profit=70e9, total_assets=110e9))
    found = sorted(lines.arithmetic(_ctx(store, cfg)), key=lambda f: f.field)
    assert [(f.check_name, f.symbol, f.field, f.date_from, f.date_to, f.severity) for f in found] == [
        ("arithmetic", "AAA", "gross_profit", "2025-01-26", "2025-01-26", "warn"),
        ("arithmetic", "AAA", "total_assets", "2025-01-26", "2025-01-26", "warn")]
    gp, ta = found
    assert gp.evidence["stated"] == 70e9 and gp.evidence["computed"] == 60e9
    assert gp.evidence["terms"] == {"revenue": 100e9, "cost_of_revenue": 40e9}
    assert gp.evidence["accns"] == [f"{AAA}-25-000001"] and gp.evidence["cik"] == AAA
    assert "70,000,000,000" in gp.message and "60,000,000,000" in gp.message
    assert ta.evidence["terms"] == {"total_liabilities": 70e9, "stockholders_equity": 50e9}
    assert ta.evidence["computed"] == 120e9
    json.dumps(gp.evidence)


def test_arithmetic_within_tolerance_is_quiet(store, cfg):
    _company(store, AAA, "AAA")
    _own(store, "AAA")
    _periods(store, AAA,
             _full("2023-01-29", gross_profit=60.5e9, total_assets=119.1e9),               # 0.8%: rounding
             _full("2024-01-28", cost_of_revenue=None, total_liabilities=None, gross_profit=1e9, total_assets=1e9),
             _full("2025-01-26"))                                                          # a term missing: no sum
    assert lines.arithmetic(_ctx(store, cfg)) == []
    loose = replace(cfg, check=C.CheckSettings(arithmetic_tolerance=0.001))
    assert sorted(f.field for f in lines.arithmetic(_ctx(store, loose))) == ["gross_profit", "total_assets"]


def test_arithmetic_balance_sheet_warns_only_when_liabilities_and_equity_are_larger(store, cfg):
    """Noncontrolling interest and temporary equity sit outside stockholders_equity, so they can only make total assets
    LARGER than total liabilities plus stockholders' equity: that side is quiet, however far. The other side warns."""
    _company(store, AAA, "AAA")
    _own(store, "AAA")
    _periods(store, AAA, _full("2023-12-31", total_assets=180e9),                        # 50% larger: NCI, quiet
             _full("2024-12-31", total_assets=118e9))                                     # L+E 1.7% larger: warns
    (f,) = lines.arithmetic(_ctx(store, cfg))
    assert (f.field, f.date_from, f.severity) == ("total_assets", "2024-12-31", "warn")
    assert f.evidence["computed"] == 120e9 and f.evidence["stated"] == 118e9
    assert "larger" in f.message
    tight = replace(cfg, check=C.CheckSettings(arithmetic_tolerance=0.02))
    assert lines.arithmetic(_ctx(store, tight)) == []
    _periods(store, AAA, _full("2024-12-31", gross_profit=55e9))                         # gross profit: both ways
    assert [f.field for f in lines.arithmetic(_ctx(store, cfg))] == ["gross_profit"]


def test_arithmetic_only_newest_ten_years(store, cfg):
    _company(store, AAA, "AAA")
    _own(store, "AAA")
    ends = [f"{y}-12-31" for y in range(2013, 2025)]                                       # twelve years
    _periods(store, AAA, *(_full(end, gross_profit=70e9 if end < "2016" else 60e9) for end in ends))
    found = lines.arithmetic(_ctx(store, cfg))
    assert [f.date_from for f in found] == ["2015-12-31"]                                 # the tenth newest; 2013-14 left


def test_warnings_only_for_own_names(store, cfg):
    """Held names and the candidates the collector bands warn; any other company with statements does not. A held
    symbol's sister class (one CIK) gets the warning too."""
    other = "0000000001"
    _company(store, AAA, "AAA")
    _company(store, CCC, "CCC")
    _company(store, TWO_CLASSES, "BBC", "BBB")
    _company(store, other, "ZZZ")
    _own(store, "AAA")
    _own(store, "BBC")
    _candidate(store, "CCC")
    for cik in (AAA, CCC, TWO_CLASSES, other):
        _periods(store, cik, _full("2025-12-31", gross_profit=70e9, capex=None))
    assert store.check_own_symbols() == ["AAA", "BBC", "CCC"]
    ctx = _ctx(store, cfg)
    for found in (lines.arithmetic(ctx), lines.coverage(ctx)):
        assert sorted(f.symbol for f in found) == ["AAA", "BBB", "BBC", "CCC"]
        assert all(f.severity == "warn" for f in found)


def test_coverage_warns_missing_core_item(store, cfg):
    _company(store, AAA, "AAA")
    _own(store, "AAA")
    _periods(store, AAA, _full("2024-01-28", capex=None),                                 # an older gap: not read
             _full("2025-01-26", gross_profit=None, cost_of_revenue=None, shares_diluted=None))
    found = lines.coverage(_ctx(store, cfg))
    assert [(f.check_name, f.symbol, f.field, f.date_from, f.date_to, f.severity) for f in found] == [
        ("coverage", "AAA", "gross_profit", "2025-01-26", "2025-01-26", "warn"),
        ("coverage", "AAA", "shares_diluted", "2025-01-26", "2025-01-26", "warn")]
    assert found[0].evidence["period_end"] == "2025-01-26" and found[0].evidence["cik"] == AAA
    assert "gross_profit" in found[0].message and "2025-01-26" in found[0].message
    assert lines.CORE_ITEMS == ("revenue", "gross_profit", "operating_income", "net_income", "pretax_income",
                                "income_tax", "ocf", "capex", "cash", "long_term_debt", "stockholders_equity",
                                "shares_diluted")


def test_coverage_skip_from_config(store, cfg, tmp_path):
    insurer = "0000000014"
    _company(store, insurer, "DDD")
    _own(store, "DDD")
    _periods(store, insurer, _full("2025-12-31", gross_profit=None, cost_of_revenue=None, capex=None))
    assert sorted(f.field for f in lines.coverage(_ctx(store, cfg))) == ["capex", "gross_profit"]
    skip = replace(cfg, check=C.CheckSettings(coverage_skip={"DDD": ("gross_profit",)}))
    assert [f.field for f in lines.coverage(_ctx(store, skip))] == ["capex"]
    (tmp_path / "config.toml").write_text('[check.coverage_skip]\nddd = ["gross_profit", "capex"]\n')
    assert C.load_config(tmp_path).check.coverage_skip == {"DDD": ("gross_profit", "capex")}
    assert C.CheckSettings().coverage_skip == {}


@pytest.mark.parametrize("sic, quiet", [(6331, True), (6000, True), (6799, True), (6022, True), (5999, False),
                                       (6800, False), (None, False)])
def test_coverage_spares_finance_insurance_and_real_estate_gross_and_operating_lines(store, cfg, sic, quiet):
    """SIC 6000-6799 (banks, insurers, REITs) report no gross profit or operating income: not warned, in code. Any other
    missing core line still is."""
    _company(store, "0000000014", "DDD")
    store.set_sic("DDD", sic)
    _own(store, "DDD")
    _periods(store, "0000000014", _full("2025-12-31", gross_profit=None, cost_of_revenue=None, operating_income=None,
                                        capex=None))
    fields = sorted(f.field for f in lines.coverage(_ctx(store, cfg)))
    assert fields == (["capex"] if quiet else ["capex", "gross_profit", "operating_income"])


@pytest.mark.parametrize("body", ['[check]\ncoverage_skip = "DDD"', '[check.coverage_skip]\nDDD = "gross_profit"',
                                  '[check.coverage_skip]\nDDD = [1]', '[check.coverage_skip]\nDDD = [""]',
                                  "[check]\narithmetic_tolerance = 0", "[check]\nannual_warn = -1",
                                  "[check]\nannual_warn = true"])
def test_a_bad_warning_setting_is_a_config_error(tmp_path: Path, body):
    (tmp_path / "config.toml").write_text(body + "\n")
    with pytest.raises(C.ConfigError, match=r"\[check"):
        C.load_config(tmp_path)


def test_a_coverage_skip_item_that_is_no_line_item_is_a_config_error(tmp_path: Path):
    """A typo in the owner's skip list would otherwise skip nothing and leave the warning open, in silence."""
    (tmp_path / "config.toml").write_text('[check.coverage_skip]\nDDD = ["gross_profit", "grossprofit"]\n')
    with pytest.raises(C.ConfigError, match=r'\[check\.coverage_skip\] "DDD".*"grossprofit" is not a line item'):
        C.load_config(tmp_path)
    every = sorted(lines.CORE_ITEMS)
    (tmp_path / "config.toml").write_text(f"[check.coverage_skip]\nDDD = {json.dumps(every)}\n")
    assert C.load_config(tmp_path).check.coverage_skip == {"DDD": tuple(every)}


def test_warning_settings_default_to_the_specs_values(cfg):
    assert (cfg.check.arithmetic_tolerance, cfg.check.annual_warn) == (0.01, 0.02)


def test_own_name_warnings_pass_run_check_and_blank_nothing(store, cfg):
    _company(store, AAA, "AAA")
    _own(store, "AAA")
    _periods(store, AAA, _full("2025-01-26", gross_profit=70e9, capex=None))
    rep = check.run_check(cfg, now=NOW, store=store, only=["arithmetic", "coverage"], fetch=lambda u, h: b"")
    assert (rep.holds, rep.warns, rep.errors) == (0, 2, [])         # gross profit, capex
    assert store.query("SELECT COUNT(*) FROM company_lines WHERE value IS NULL")[0][0] == 0
    assert check.CHECKS["arithmetic"] is lines.arithmetic and check.CHECKS["coverage"] is lines.coverage

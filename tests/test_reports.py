"""Figures read from a company's own reports (collectors/reports.py), turned into dollars (derive/currency.py), kept in
`report_facts` (migration 0055) and shaped like any other. Every document here is made up, in the layouts they take."""
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector import statements, sync
from financial_data_collector.check import outside
from financial_data_collector.collectors import reports as R
from financial_data_collector.collectors import sec_facts
from financial_data_collector.derive import currency
from financial_data_collector.derive import valuation as V
from financial_data_collector.http import HttpError
from financial_data_collector.models import Fact
from financial_data_collector.store import Store

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
BRK, AZ, ASML = "0001067983", "0000901832", "0000937966"


def _table(*rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


def _filing(form="6-K", accession="0000000000-26-000001", filed="2026-10-30", end="2026-09-30", document="a1.htm",
            description=""):
    return R.Filing(form, accession, filed, end, document, description)


def _by(figures):
    return {(f.item, f.start, f.end): f.value for f in figures}


# ---- numbers and rows ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, value", [
    ("1,234", 1234.0), ("(56)", -56.0), ("$(1.10)", -1.1), ("($2)", -2.0), ("$5.58", 5.58), ("-", 0.0), ("—", 0.0),
    ("-7", -7.0), ("−7", -7.0), ("Revenue", None), ("2026 $m", None), ("", None), ("12%", None)])
def test_a_figure_as_a_statement_prints_it(text, value):
    assert R.number(text) == value


def test_rows_are_a_tables_cells_or_one_text_and_hold_no_empty_ones():
    html = "<p>Table&nbsp;1:  A <b>title</b></p>" + _table(["A", "", "​", "1,0<span>00</span>"], ["", "​"])
    assert R.rows_of(html) == [["Table 1: A title"], ["A", "1,000"]]


# ---- share counts stated per class ------------------------------------------------------------------------------

def _cover(*counts, axis="us-gaap:StatementClassOfStockAxis", extra=""):
    out = extra
    for i, (member, value) in enumerate(counts):
        out += (f'<xbrli:context id="c{i}"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="{axis}">'
                f'{member}</xbrldi:explicitMember></xbrli:segment></xbrli:entity></xbrli:context>'
                f'<ix:nonFraction unitRef="shares" contextRef="c{i}" name="dei:EntityCommonStockSharesOutstanding" '
                f'decimals="INF"><span>{value}</span></ix:nonFraction>')
    return out


A, B = "us-gaap:CommonClassAMember", "us-gaap:CommonClassBMember"


def test_every_class_is_counted_in_one_classs_shares():
    html = _cover((A, "500"), (B, "1,000,000"))
    assert R.class_shares(html, {A: 1500.0, B: 1.0}) == 1_750_000
    assert R._berkshire(html, _filing("10-Q")) == [R.Figure("shares_outstanding", "shares", "", "2026-09-30", 1_750_000)]


@pytest.mark.parametrize("html", [
    _cover((A, "500")),                                            # a class missing
    _cover((A, "500"), (A, "501"), (B, "1,000")),                  # one stated twice, differently
    _cover((A, "500"), (B, "1,000"), axis="x:OtherAxis"),          # not a class of stock
    "<p>nothing tagged</p>"])
def test_a_share_count_that_is_not_whole_is_not_given(html):
    assert R.class_shares(html, {A: 1500.0, B: 1.0}) is None
    with pytest.raises(R.NotRead):
        R._berkshire(html, _filing("10-Q"))


# ---- a results announcement under IFRS ----------------------------------------------------------------------------

def _income(title, period, revenue, operating, owners, shares):
    return f"<p>{title}</p>" + _table(
        period, ["", "$m", "$m"], ["Total Revenue[72]", revenue, "1"], ["Cost of sales", "(9)", "(9)"],
        ["Operating profit", operating, "1"], ["Profit attributable to:"], ["Owners of the Parent", owners, "1"],
        ["Total comprehensive income attributable to:"], ["Owners of the Parent", "777", "1"],
        ["Diluted weighted average number of Ordinary Shares in issue (millions)", shares, "1"])


NINE = ["For the nine months ended 30 September", "2026 $m", "2025 $m"]
QUARTER = ["For the quarter ended 30 September", "2026 $m", "2025 $m"]
CASH = ("<p>Table 5: Condensed consolidated statement of cash flows: 9M 2026</p>" + _table(
    NINE, ["Profit before tax", "400", "1"], ["Depreciation, amortisation and impairment", "90", "1"],
    ["Net cash inflow from operating activities", "350", "1"], ["Purchase of property, plant and equipment", "(50)", "1"],
    ["Cash and cash equivalents", "60", "1"]))
SHEET = ("<p>Table 4: Condensed consolidated statement of financial position</p>" + _table(
    ["At 30 Sep 2026", "At 31 Dec 2025"], ["Cash and cash equivalents", "60", "1"],
    ["Interest-bearing loans and borrowings", "(10)", "(1)"], ["Interest-bearing loans and borrowings", "(200)", "(1)"],
    ["Equity Capital and reserves attributable to equity holders of the Parent", "900", "1"]))
STATEMENTS = (
    _table(["Total Revenue", "46,881", "8"], ["Operating profit", "99", "8"])            # a summary: not a statement
    + _income("Table 2: Condensed consolidated statement of comprehensive income: 9M 2026", NINE, "3,000", "500", "300", "100")
    + _income("Table 3: Condensed consolidated statement of comprehensive income: Q3 2026", QUARTER, "1,100", "(20)", "(30)", "99")
    + SHEET + CASH + "<p>Table 6: Core results</p>" + _table(["Total Revenue", "9", "9"], ["Operating profit", "9", "9"]))


def test_an_announcements_condensed_statements_are_read_quarter_and_year_to_date():
    got = _by(R._astrazeneca(STATEMENTS, _filing()))
    ytd, q3, at = ("2026-01-01", "2026-09-30"), ("2026-07-01", "2026-09-30"), ("", "2026-09-30")
    assert got == {
        ("revenue", *ytd): 3e9, ("operating_income", *ytd): 500e6, ("net_income", *ytd): 300e6,
        ("revenue", *q3): 1.1e9, ("operating_income", *q3): -20e6, ("net_income", *q3): -30e6,
        ("ocf", *ytd): 350e6, ("capex", *ytd): 50e6, ("depreciation_amortization", *ytd): 90e6,
        ("cash", *at): 60e6, ("long_term_debt", *at): 200e6, ("stockholders_equity", *at): 900e6,
        ("shares_diluted", *at): 99e6}                                                # the quarter's average


@pytest.mark.parametrize("period, start, end", [
    ([["For the quarter ended 31 March", "2026 $m", "2025 $m"]], "2026-01-01", "2026-03-31"),
    ([["For the quarter ended 30 September"], ["2026", "2025"], ["$m", "$m"]], "2026-07-01", "2026-09-30"),
    ([["For the half year ended 30 June", "2026", "2025"]], "2026-01-01", "2026-06-30"),
    ([["Q1 2026 $m", "Q1 2025 $m"]], "2026-01-01", "2026-03-31"),
    ([["FY 2026 $m", "FY 2025 $m"]], "2026-01-01", "2026-12-31"),
    ([["For the year ended 31 December", "2026", "2025"]], "2026-01-01", "2026-12-31")])
def test_a_statements_period_in_each_way_it_is_headed(period, start, end):
    words = ""
    for row in period:
        words = (words + " " + " ".join(row)).strip()
        got = R._az_period(words)
        if got:
            break
    assert got == (start, end)


def test_an_announcement_that_lacks_a_statement_gives_nothing_and_says_so():
    with pytest.raises(R.NotRead, match="capex, ocf"):
        R._astrazeneca(STATEMENTS.replace("statement of cash flows", "statement of something"), _filing())
    with pytest.raises(R.NotRead, match="more than one period end"):
        R._astrazeneca(STATEMENTS.replace("nine months ended 30 September", "year ended 31 December", 1), _filing())
    assert R._astrazeneca("<p>Trial results in a new medicine</p>", _filing()) == []


# ---- quarterly statements in euros, an attachment ------------------------------------------------------------------

def _euro(columns, scale=1.0):
    """Statement columns, oldest first; every figure is its column's number times a round base."""
    def row(label, base, sign=1):
        return [label] + [f"({abs(c * base):,.1f})" if sign < 0 else f"{c * base:,.1f}" for c in columns]
    return ("<p>Summary US GAAP Consolidated Statements of Operations</p>" + _table(
        ["(unaudited, in millions €, except per share data)"] + ["2025", "2026"] * (len(columns) // 2),
        row("Net system sales", 90), row("Total net sales", 100), row("Income from operations", 30),
        row("Net income", 25), ["Weighted average number of ordinary shares used in computing per share amounts:"],
        row("Basic", 9), row("Diluted", 10))
        + _table(["(unaudited, in millions €)", "2025", "2026"], ["Cash and cash equivalents", "5.0", "7.0"],
                 ["Short-term investments", "1.0", "—"], ["Long-term debt", "3.0", "4.0"],
                 ["Total shareholders’ equity", "20.0", "22.0"])
        + _table(row("Net income", 25), row("Depreciation and amortization", 2),
                 row("Net cash provided by (used in) operating activities", 40, -1),
                 row("Purchase of property, plant and equipment", 5, -1)))


def test_a_first_quarters_statements_have_one_pair_of_columns():
    got = _by(R._asml(_euro([1, 2]), _filing(end="2026-03-29")))
    q1, at = ("2026-01-01", "2026-03-29"), ("", "2026-03-29")
    assert got[("revenue", *q1)] == 200e6 and got[("ocf", *q1)] == -80e6 and got[("capex", *q1)] == 10e6
    assert got[("cash", *at)] == 7e6 and got[("short_term_investments", *at)] == 0 and got[("shares_diluted", *at)] == 20e6
    assert {f.unit for f in R._asml(_euro([1, 2]), _filing(end="2026-03-29"))} == {"EUR", "shares"}


@pytest.mark.parametrize("end, start", [("2026-06-28", "2026-03-30"), ("2026-09-27", "2026-06-29"),
                                        ("2025-12-31", "2025-09-29"), ("2021-12-31", "2021-10-04")])
def test_a_later_quarters_have_the_quarter_and_the_year_to_date(end, start):
    html = _euro([1, 2, 3, 4]).replace("2026", end[:4]) if end[:4] != "2026" else _euro([1, 2, 3, 4])
    got = _by(R._asml(html, _filing(end=end)))
    assert got[("revenue", start, end)] == 200e6 and got[("revenue", f"{end[:4]}-01-01", end)] == 400e6
    assert got[("shares_diluted", "", end)] == 20e6


def test_statements_that_are_not_the_filings_own_are_not_read():
    with pytest.raises(R.NotRead, match="columns"):
        R._asml(_euro([1, 2]), _filing(end="2025-03-30"))          # its newest column is another year's
    with pytest.raises(R.NotRead, match="capex"):
        R._asml(_euro([1, 2]).replace("Purchase of property", "Sale of property"), _filing(end="2026-03-29"))
    with pytest.raises(R.NotRead):
        R._asml("<p>A press release</p>", _filing(end="2026-03-29"))


# ---- into dollars -------------------------------------------------------------------------------------------------

def _fact(value, start="", end="2026-03-31", unit="EUR", taxonomy="report", concept="revenue"):
    return Fact(taxonomy, concept, unit, start, end, value, 2026, "Q1", "6-K", "2026-04-15", "x")


def test_a_flow_takes_its_days_average_rate_and_a_balance_its_last_days():
    rates = {"EUR": [("2025-12-31", 9.0), ("2026-01-02", 1.0), ("2026-02-02", 1.5), ("2026-03-31", 2.0), ("2026-04-01", 9.0)]}
    flow, balance = currency.to_dollars([_fact(100.0, "2026-01-01"), _fact(100.0)], rates)
    assert (flow.unit, flow.value, balance.unit, balance.value) == ("USD", 150.0, "USD", 200.0)


def test_only_a_reports_own_foreign_figures_are_touched_and_one_without_rates_is_left_out():
    facts = [_fact(1.0, unit="USD"), _fact(1.0, unit="shares"), _fact(1.0, taxonomy="us-gaap")]
    assert currency.to_dollars(facts + [_fact(1.0)], {}) == facts
    rates = {"EUR": [("2026-03-01", 1.0)]}                        # it stops a month before the day
    assert currency.to_dollars([_fact(1.0)], rates) == []
    assert currency.to_dollars([_fact(1.0, "2026-01-01", "2026-03-02")], rates) == []      # and starts after it
    assert currency.to_dollars([_fact(1.0, unit="JPY")], rates) == []


def test_rates_are_fetched_whole_once_then_from_a_month_back():
    assert currency.rates_from(None, date(2026, 12, 11)) == "2018-01-01"
    assert currency.rates_from("2026-12-04", date(2026, 12, 11)) == "2026-11-04"


# ---- shaped like any other company's ------------------------------------------------------------------------------

@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def test_a_year_of_reports_makes_twelve_months(store):
    def report(filed, start, end, value, shares):
        f = _filing(accession=f"0000000000-{filed}", filed=filed, end=end)
        figures = [R.Figure(i, "USD", start, end, value) for i in ("revenue", "net_income", "ocf")]
        figures += [R.Figure("capex", "USD", start, end, value / 10), R.Figure("shares_diluted", "shares", "", end, shares)]
        store.write_report(AZ, f.accession, "6-K", filed, "a.htm", R.facts_of(figures, f), None, R.READER, NOW)
    report("2025-04-29", "2025-01-01", "2025-03-31", 10.0, 5.0)
    report("2025-07-29", "2025-01-01", "2025-06-30", 30.0, 5.0)        # 20 more, and only as a half
    report("2025-11-06", "2025-01-01", "2025-09-30", 60.0, 5.0)
    report("2026-02-10", "2025-01-01", "2025-12-31", 100.0, 6.0)
    report("2026-04-29", "2026-01-01", "2026-03-31", 15.0, 7.0)
    assert store.ciks_with_facts() == [AZ] and store.has_report_facts(AZ) and not store.has_report_facts(BRK)
    store.replace_line_items(AZ, statements.rebuild(store.facts_for(AZ), store.concept_rules()))
    rows = store.ttm_by_cik()[AZ]
    assert [(r["period_end"], r["available_from"], r["revenue"], r["fcf"], r["shares_diluted"]) for r in rows
            if r["revenue"] is not None] == [("2025-12-31", "2026-02-10", 100.0, 90.0, 6.0),
                                             ("2026-03-31", "2026-04-29", 105.0, 94.5, 7.0)]
    assert store.statement_filing(AZ, "2026-03-31") == {"form": "6-K", "accn": "0000000000-2026-04-29",
                                                        "filed": "2026-04-29"}


def test_a_report_read_again_replaces_what_was_taken_from_it(store):
    store.write_report(AZ, "x", "6-K", "2026-04-29", "a.htm", [_fact(3.0, unit="USD")], None, 1, NOW)
    store.write_report(AZ, "x", "6-K", "2026-04-29", "a.htm", [_fact(4.0, unit="USD")], None, 2, NOW)
    assert [f.value for f in store.facts_for(AZ)] == [4.0]
    assert store.reports_read(AZ, 2) == {"x"} and store.reports_read(AZ, 3) == set()


def test_shares_and_earnings_a_share_are_on_the_ordinary_shares_basis():
    """Two receipts a share until the change, one price a share from then on: the company is worth the same."""
    ttm = [dict(period_end="2025-09-30", available_from="2025-11-06", revenue=1000.0, net_income=100.0, ocf=1.0, fcf=1.0,
                eps_diluted=None, shares_outstanding=None, shares_diluted=50.0)]
    prices = [("2026-01-30", 20.0, 0.0, 1.0), ("2026-02-02", 40.0, 0.0, 0.5)]
    rows = [dict(zip(V.COLUMNS, r)) for r in V.build("AAA", prices, ttm, ordinary_from="2026-02-02")]
    assert [(r["shares"], r["market_cap"], r["eps_ttm"], r["pe"]) for r in rows] == \
        [(100.0, 2000.0, 1.0, 20.0), (50.0, 2000.0, 2.0, 20.0)]


# ---- the run ------------------------------------------------------------------------------------------------------

def _submissions(*filings):
    keys = ("form", "accessionNumber", "filingDate", "reportDate", "primaryDocument", "primaryDocDescription")
    return {"filings": {"recent": {k: [f[i] for f in filings] for i, k in enumerate(keys)}}}


def _web(pages, seen=None):
    def fetch(url, headers=None):
        if seen is not None:
            seen.append(url)
        for part, body in pages.items():
            if part in url:
                if isinstance(body, Exception):
                    raise body
                return body.encode() if isinstance(body, str) else json.dumps(body).encode()
        raise HttpError(404, url)
    return fetch


AZ_LIST = _submissions(("6-K", "0000000000-26-000009", "2026-10-30", "2026-10-30", "a9.htm", "9M AND Q3 2026 RESULTS"),
                       ("6-K", "0000000000-26-000008", "2026-10-01", "2026-10-01", "a8.htm", "DIRECTORATE CHANGE"),
                       ("6-K", "0000000000-15-000001", "2015-10-01", "2015-10-01", "a1.htm", "Q3 RESULTS"))


def _collect(store, fetch, names=(("AZN", AZ),), folder=None):
    return R.collect_reports(store, list(names), folder, fetch=fetch, sleep=lambda s: None, user_agent="Agent a@b.c",
                             today=NOW.date(), now=NOW)


def test_a_report_is_read_once_and_only_the_ones_that_hold_figures(store):
    seen = []
    got = _collect(store, _web({"submissions": AZ_LIST, "a9.htm": STATEMENTS}, seen), [("AZN", AZ), ("AZN2", AZ), ("X", "0")])
    assert (got.listed, got.read, got.problems) == (1, 1, []) and got.facts == 13 and len(seen) == 2
    again = _collect(store, _web({"submissions": AZ_LIST}))
    assert (again.read, again.problems) == (0, [])


def test_a_document_already_saved_is_read_from_the_folder(store, tmp_path):
    (tmp_path / f"{AZ}-0000000000-26-000009-a9.htm").write_text(STATEMENTS, "utf-8")
    assert _collect(store, _web({"submissions": AZ_LIST}), folder=tmp_path).facts == 13


def test_an_outage_is_asked_again_and_a_document_with_nothing_in_it_is_not(store):
    down = _collect(store, _web({"submissions": AZ_LIST, "a9.htm": HttpError(503, "Agent a@b.c")}))
    assert down.read == 0 and "503" in down.problems[0] and "a@b.c" not in down.problems[0]
    bare = STATEMENTS.replace("statement of cash flows", "x")
    assert "no capex" in _collect(store, _web({"submissions": AZ_LIST, "a9.htm": bare})).problems[0]
    assert store.facts_for(AZ) == [] and _collect(store, _web({"submissions": AZ_LIST})).problems == []
    lost = _collect(store, _web({"submissions": HttpError(500, "x")}), [("AZN", AZ), ("ASML", ASML)])
    assert lost.listed == 0 and len(lost.problems) == 2


def test_an_attachment_is_found_on_the_filings_index_page(store):
    filings = _submissions(("6-K", "0000000000-26-000002", "2026-04-15", "2026-03-29", "form6-kquarterlyfilings.htm", "6-K"),
                           ("6-K", "0000000000-26-000003", "2026-04-20", "2026-04-20", "form6-kagm.htm", "6-K"))
    index = _table(["1", "EX-99.1", '<a href="/x/pressrelease.htm">pressrelease.htm</a>', "EX-99.1"],
                   ["2", "EX-99.3", '<a href="/x/financialstatementsusgaa.htm">financialstatementsusgaa.htm</a>', "EX-99.3"])
    pages = {"submissions": filings, "-index.htm": index, "financialstatementsusgaa.htm": _euro([1, 2])}
    got = _collect(store, _web(pages), [("ASML", ASML)])
    assert got.read == 1 and got.problems == []
    assert {f.unit for f in store.facts_for(ASML)} == {"EUR", "shares"}


@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    (tmp_path / "config.toml").write_text("[sources.snaptrade]\nenabled = false\n[filings]\nenabled = false\n")
    (tmp_path / ".env").write_text("FRED_API_KEY=abc123secret\nSEC_USER_AGENT=Agent a@b.c\n")
    return C.load_config(tmp_path)


def _with_security(cfg, symbol, cik, kind):
    s = Store.open(cfg.db_path)
    with s.conn:
        s.conn.execute("INSERT INTO securities (symbol, asset_type, cik, first_seen) VALUES (?,?,?,?)",
                       (symbol, kind, cik, "2026-01-01"))
    s.close()


FRED = {"observations": [{"date": "2026-10-01", "value": "1.1"}]}


def _run(cfg, pages, only=("reports",)):
    return sync.run_sync(cfg, only=list(only), fetch=_web(pages), now=NOW, sleep=lambda s: None).steps


def _kind(cfg, symbol):
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return s.query("SELECT asset_type FROM securities WHERE symbol = ?", (symbol,))[0][0], s.macro_series("DEXUSEU")
    finally:
        s.close()


def test_the_step_comes_before_sec_and_is_a_network_step():
    assert sync.STEPS[sync.STEPS.index("reports") + 1] == "sec" and "reports" in sync.NETWORK_STEPS
    assert sync.STALE_HOURS["reports"] == 48


def test_the_step_makes_a_foreign_filer_it_can_read_a_stock(cfg):
    _with_security(cfg, "AZN", AZ, "foreign_filer")
    step, = _run(cfg, {"submissions": AZ_LIST, "a9.htm": STATEMENTS, "stlouisfed": FRED})
    assert (step.status, step.rows, step.message) == ("ok", 13, "1 reports read, 13 figures")
    assert _kind(cfg, "AZN") == ("stock", [("2026-10-01", 1.1)])


def test_a_company_it_got_nothing_from_stays_as_it_was_and_so_does_one_the_owner_typed(cfg):
    _with_security(cfg, "AZN", AZ, "foreign_filer")
    step, = _run(cfg, {"submissions": HttpError(500, "x"), "stlouisfed": FRED})
    assert step.status == "error" and _kind(cfg, "AZN")[0] == "foreign_filer"
    owner = replace(cfg, classify={"AZN": "foreign_filer"})
    step, = _run(owner, {"submissions": AZ_LIST, "a9.htm": STATEMENTS, "stlouisfed": FRED})
    assert step.status == "ok" and _kind(cfg, "AZN")[0] == "foreign_filer"


def test_rates_that_did_not_come_are_said_and_the_step_goes_on(cfg):
    _with_security(cfg, "AZN", AZ, "stock")
    pages = {"submissions": AZ_LIST, "a9.htm": STATEMENTS, "stlouisfed": HttpError(500, "abc123secret")}
    step, = _run(cfg, pages)
    assert step.status == "warning" and step.rows == 13 and "exchange rates" in step.message
    assert "abc123secret" not in step.message
    step, = _run(replace(cfg, fred_api_key=None), pages)
    assert step.status == "warning" and "FRED_API_KEY not set" in step.message


def test_the_step_is_skipped_with_nobody_to_read_or_no_agent(cfg):
    _with_security(cfg, "AAA", "0000000001", "stock")
    assert _run(cfg, {})[0].status == "skipped"
    assert _run(replace(cfg, sec_user_agent=None), {})[0].status == "skipped"


def test_the_sec_step_keeps_a_company_read_from_its_own_reports_a_stock(cfg):
    _with_security(cfg, "AZN", AZ, "stock")
    facts = {"entityName": "A", "facts": {"ifrs-full": {"Revenue": {"units": {"USD": [
        {"start": "2025-01-01", "end": "2025-12-31", "val": 5, "fy": 2025, "fp": "FY", "form": "20-F",
         "filed": "2026-02-20", "accn": "z"}]}}}}}
    _run(cfg, {"company_tickers": {}, "companyfacts": facts}, only=("sec",))
    assert _kind(cfg, "AZN")[0] == "stock"
    s = Store.open(cfg.db_path, migrate=False)
    assert s.check_sec_accessions(AZ) == {"z"}          # what the checker holds a company for lacking
    s.close()
    assert sec_facts.REPORTERS is R.REPORTERS


# ---- what reads them -----------------------------------------------------------------------------------------------

def test_no_forward_price_for_a_company_that_reports_in_another_currency(store):
    with store.conn:
        for symbol, cik in (("AAA", AZ), ("EUR", ASML)):
            store.conn.execute("INSERT INTO securities (symbol, asset_type, cik, first_seen) VALUES (?,?,?,?)",
                               (symbol, "stock", cik, "2026-01-01"))
            store.conn.execute("INSERT INTO estimate_snapshots (symbol, date, period, eps_avg, source, fetched_at) VALUES "
                               "(?, '2026-12-10', '0y', 5.0, 't', 't')", (symbol,))
            store.conn.execute("INSERT INTO valuation_daily (symbol, date, close, status) VALUES (?, '2026-12-10', 100, 'ok')",
                               (symbol,))
    store.write_report(AZ, "x", "6-K", "2026-04-29", "a.htm", [_fact(3.0, unit="USD")], None, 1, NOW)
    store.write_report(ASML, "x", "6-K", "2026-04-29", "a.htm", [_fact(3.0)], None, 1, NOW)
    assert [tuple(r) for r in store.query("SELECT symbol, forward_pe FROM forward_earnings")] == [("AAA", 20.0)]


def test_the_outside_check_does_not_compare_statements_in_another_currency(monkeypatch):
    info = {"trailingEps": 2.5, "marketCap": 1e9, "totalRevenue": 7.0, "freeCashflow": 3.0, "financialCurrency": "EUR"}

    class Ticker:
        def __init__(self, symbol):
            self.info, self.quarterly_cashflow = info, None

    monkeypatch.setitem(__import__("sys").modules, "yfinance", type("yf", (), {"Ticker": Ticker}))
    assert outside.YahooSource().figures("AAA") == outside.Figures(2.5, 1e9, None, None)
    info["financialCurrency"] = "USD"
    assert outside.YahooSource().figures("AAA") == outside.Figures(2.5, 1e9, 7.0, 3.0)


# ---- NVIDIA: an annual line its 10-Ks tagged with a company extension -----------------------------------------------

NVDA = "0001045810"
CAPEX = "Purchases related to property and equipment and intangible assets"


def _cash_flows(dates, capex=("(1,833)", "(976)", "(1,128)")):
    """A 10-K's table of contents and its statement of cash flows; `dates` is the rows above its figures."""
    return ("<p>Consolidated Statements of Cash Flows</p><p>51</p>"
            "<p>CONSOLIDATED STATEMENTS OF CASH FLOWS</p><p>(In millions)</p>"
            + _table(*dates, ["Cash flows from operating activities:"], ["Net income", "$", "4,368", "$", "9,752", "$", "4,332"],
                     ["Net cash provided by operating activities", "5,641", "9,108", "5,822"],
                     ["Purchases of marketable securities", "(11,897)", "(24,787)", "(19,308)"],
                     [CAPEX, *capex], ["Acquisitions, net of cash acquired", "(49)", "(263)", "(8,524)"]))


NEW_LAYOUT = [["Year Ended"], ["Jan 29, 2023", "Jan 30, 2022", "Jan 31, 2021"]]
FY23, FY22, FY21 = ("2022-01-31", "2023-01-29"), ("2021-02-01", "2022-01-30"), ("2020-01-27", "2021-01-31")


def test_a_10ks_capex_is_read_for_each_year_it_shows():
    got = R._nvidia(_cash_flows(NEW_LAYOUT), _filing("10-K", end="2023-01-29"))
    assert _by(got) == {("capex", *FY23): 1.833e9, ("capex", *FY22): 976e6, ("capex", *FY21): 1.128e9}
    assert {(f.unit, f.fp) for f in got} == {("USD", "FY")}


@pytest.mark.parametrize("dates", [
    [["Year Ended"], ["January 30,", "January 31,", "January 26,"], ["2022", "2021", "2020"]],       # a row of each
    [["Year Ended"], ["January 30,2022", "January 31,2021", "January 26,2020"]],                      # one cell, two lines
    [["Year Ended"], ["January 30,"], ["2022 January 31,"], ["2021 January 26,"], ["2020"]]])           # as text runs
def test_the_older_layouts_dates_on_lines_of_their_own(dates):
    got = R._nvidia(_cash_flows(dates, ("(976)", "(1,128)", "(489)")), _filing("10-K", end="2022-01-30"))
    assert _by(got) == {("capex", *FY22): 976e6, ("capex", *FY21): 1.128e9, ("capex", "2019-01-28", "2020-01-26"): 489e6}


@pytest.mark.parametrize("end, start", [
    ("2018-01-28", "2017-01-30"), ("2019-01-27", "2018-01-29"), ("2020-01-26", "2019-01-28"), ("2021-01-31", "2020-01-27"),
    ("2022-01-30", "2021-02-01"), ("2023-01-29", "2022-01-31"), ("2024-01-28", "2023-01-30"), ("2026-01-25", "2025-01-27")])
def test_a_year_starts_the_day_after_the_last_sunday_of_the_january_before(end, start):
    assert R.year_ending_in_january(date.fromisoformat(end)) == start


def test_a_column_that_cannot_be_dated_is_left_out_and_a_10k_without_the_line_is_not_read():
    odd = [["Year Ended"], ["Jan 29, 2023", "Jan 31, 2022", "Jan 31, 2021"]]          # the middle one is no last Sunday
    assert _by(R._nvidia(_cash_flows(odd), _filing("10-K"))) == {("capex", *FY23): 1.833e9, ("capex", *FY21): 1.128e9}
    with pytest.raises(R.NotRead, match="columns"):
        R._nvidia(_cash_flows([["Year Ended"], ["Jan 29, 2023", "Jan 30, 2022"]]), _filing("10-K"))
    with pytest.raises(R.NotRead, match="capex"):
        R._nvidia(_cash_flows(NEW_LAYOUT).replace(CAPEX, "Purchases of something else"), _filing("10-K"))
    with pytest.raises(R.NotRead, match="dated"):
        R._nvidia(_cash_flows([["Year Ended"], ["Jan 31, 2023", "Jan 31, 2022", "Feb 30, 2021"]]), _filing("10-K"))


def test_only_its_10ks_are_read():
    wanted = R.REPORTERS[NVDA].wanted
    assert wanted(_filing("10-K")) and not wanted(_filing("10-Q")) and not wanted(_filing("10-K/A"))
    assert not wanted(_filing("8-K")) and R.REPORTERS[NVDA].exhibit is None


def test_a_figure_that_names_its_fiscal_period_keeps_it_and_the_others_take_their_months():
    f = _filing("10-K", end="2021-01-31")
    named = R.facts_of([R.Figure("capex", "USD", *FY21, 1.0, fp="FY")], f)
    assert [(x.fy, x.fp, x.taxonomy, x.form) for x in named] == [(2021, "FY", "report", "10-K")]
    assert R.facts_of([R.Figure("capex", "USD", *FY21, 1.0)], f) == []          # January is no calendar quarter


def test_the_other_readers_facts_are_as_they_were():
    """Berkshire's, AstraZeneca's and ASML's figures name no period of their own: the month they end in says it."""
    brk = R._berkshire(_cover((A, "500"), (B, "1,000,000")), _filing("10-Q"))
    az = R._astrazeneca(STATEMENTS, _filing())
    asml = R._asml(_euro([1, 2, 3, 4]), _filing(end="2026-06-28"))
    assert all(g.fp == "" for g in brk + az + asml)
    assert {(x.fy, x.fp) for x in R.facts_of(brk + az, _filing())} == {(2026, "Q3")}
    assert {(x.fy, x.fp) for x in R.facts_of(asml, _filing())} == {(2026, "Q2")}
    assert len(R.facts_of(az, _filing())) == len(az) == 13


def _us_gaap(concept, start, end, value, fy, fp, form, filed, accn):
    return Fact("us-gaap", concept, "USD", start, end, value, fy, fp, form, filed, accn)


def test_its_annual_capex_reaches_the_line_items_and_a_us_gaap_figure_still_wins(store):
    filing = _filing("10-K", "0001045810-23-000017", "2023-02-24", "2023-01-29", "nvda-20230129.htm")
    store.write_report(NVDA, filing.accession, "10-K", filing.filed, filing.document,
                       R.facts_of(R._nvidia(_cash_flows(NEW_LAYOUT), filing), filing), None, R.READER, NOW)
    ppe, prod = "PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"
    revenue = "Revenues"
    sec = [
        _us_gaap(revenue, *FY21, 16.675e9, 2021, "FY", "10-K", "2021-02-26", "0001045810-21-000010"),
        _us_gaap(revenue, *FY22, 26.914e9, 2022, "FY", "10-K", "2022-03-18", "0001045810-22-000036"),
        _us_gaap(revenue, *FY23, 26.974e9, 2023, "FY", "10-K", "2023-02-24", "0001045810-23-000017"),
        _us_gaap(ppe, "2020-01-27", "2020-04-26", 155e6, 2021, "Q1", "10-Q", "2020-05-21", "q1"),
        _us_gaap(ppe, "2020-01-27", "2020-07-26", 372e6, 2021, "Q2", "10-Q", "2020-08-19", "q2"),
        _us_gaap(prod, "2020-01-27", "2020-10-25", 845e6, 2021, "Q3", "10-Q", "2020-11-18", "q3"),
        _us_gaap(prod, *FY22, 976e6, 2024, "FY", "10-K", "2024-02-21", "0001045810-24-000029")]
    with store.conn:
        store.conn.executemany(
            "INSERT INTO sec_facts (cik, taxonomy, concept, unit, period_start, period_end, value, fy, fp, form, filed, accn) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(NVDA, f.taxonomy, f.concept, f.unit, f.period_start, f.period_end, f.value, f.fy, f.fp, f.form, f.filed, f.accn)
             for f in sec])
    items = statements.rebuild(store.facts_for(NVDA), store.concept_rules())
    capex = {(i.period_kind, i.period_end): i for i in items if i.line_item == "capex"}
    fy21, fy22, fy23 = capex[("annual", FY21[1])], capex[("annual", FY22[1])], capex[("annual", FY23[1])]
    assert (fy21.value, fy21.concept, fy21.fiscal_year, fy21.period_start, fy21.accn) == \
        (1.128e9, "capex", 2021, FY21[0], "0001045810-23-000017")
    assert (fy22.value, fy22.concept, fy22.accn, fy22.first_filed) == (976e6, prod, "0001045810-24-000029", "2023-02-24")
    assert (fy23.value, fy23.concept, fy23.fiscal_year) == (1.833e9, "capex", 2023)
    q4 = capex[("quarter", FY21[1])]                       # the year less its nine months
    assert (q4.fiscal_quarter, q4.value, q4.is_derived) == (4, 1.128e9 - 845e6, True)


def test_older_filings_lists_are_read_back_to_the_window(store):
    """A company that files often has its older filings on pages of their own; they are read until one reaches back."""
    def ten_k(accession, filed, end):
        return ("10-K", accession, filed, end, f"nvda-{end.replace('-', '')}.htm", "10-K")
    recent = _submissions(ten_k("0001045810-23-000017", "2023-02-24", "2023-01-29"),
                          *[("4", f"0000000000-23-{i:06d}", "2023-01-01", "", "x.xml", "") for i in range(3)])
    recent["filings"]["files"] = [{"name": "CIK0001045810-submissions-001.json", "filingFrom": "2015-01-01",
                                   "filingTo": "2022-12-31"},
                                  {"name": "CIK0001045810-submissions-002.json", "filingTo": "2014-12-31"}]
    older = _submissions(ten_k("0001045810-21-000010", "2021-02-26", "2021-01-31"),
                         ten_k("0001045810-18-000010", "2018-02-28", "2018-01-28"))["filings"]["recent"]
    seen = []
    pages = {"CIK0001045810.json": recent, "submissions-001": older, "submissions-002": HttpError(500, "never asked"),
             "nvda-20230129.htm": _cash_flows(NEW_LAYOUT),
             "nvda-20210131.htm": _cash_flows([["Year Ended"], ["Jan 31, 2021", "Jan 26, 2020", "Jan 27, 2019"]],
                                              ("(1,128)", "(489)", "(600)"))}
    got = _collect(store, _web(pages, seen), [("NVDA", NVDA)])
    assert (got.listed, got.read, got.problems, got.facts) == (1, 2, [], 6)
    assert not any("submissions-002" in u for u in seen) and not any("20180128" in u for u in seen)
    assert {(f.period_end, f.fy, f.fp) for f in store.facts_for(NVDA)} >= {("2019-01-27", 2019, "FY"), ("2023-01-29", 2023, "FY")}
    broken = dict(pages, **{"submissions-001": HttpError(500, "x")})
    assert "NVDA older filings list" in _collect(store, _web(broken), [("NVDA", NVDA)]).problems[0]


# ---- TSMC: reviewed statements under Taiwan-IFRSs, in thousands of NT dollars ---------------------------------------

TSMC = "0001046179"
THOUSANDS = "(In Thousands of New Taiwan Dollars)"


def _title(text):
    return f"<p>{text}</p><p>{THOUSANDS}</p>"


def _tw_quarter(cash_flows=True, unit=THOUSANDS):
    """A third quarter's statements as the newer reports lay them out: the amounts with their percents, the statement of
    comprehensive income over two pages, the cash flows over two, and the share counts of the earnings note."""
    q = ["For the Three Months Ended September 30", "For the Nine Months Ended September 30"]
    years, pct = ["2026", "2025", "2026", "2025"], ["Amount", "%"] * 4
    doc = (_title("CONSOLIDATED BALANCE SHEETS").replace(THOUSANDS, unit)
           + _table(["September 30, 2026", "December 31, 2025", "September 30, 2025"], ["Amount", "%"] * 3, ["ASSETS"],
                    ["Cash and cash equivalents (Note 6)", "$500,000", "20", "$400,000", "19", "$300,000", "18"],
                    ["TOTAL", "$2,000,000", "100", "$1,900,000", "100", "$1,800,000", "100"],
                    ["Long-term liabilities - current portion (Notes 17, 18 and 29)", "50,000", "2", "40,000", "2", "1", "-"],
                    ["Bonds payable (Notes 17 and 29)", "300,000", "15", "290,000", "15", "280,000", "15"],
                    ["Long-term bank loans (Note 18)", "20,000", "1", "10,000", "-", "-", "-"],
                    ["Total liabilities", "700,000", "35", "690,000", "36", "680,000", "38"],
                    ["Equity attributable to shareholders of the parent", "1,280,000", "64", "1,190,000", "63", "1", "-"])
           + _title("CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME")
           + _table(q, years, pct,
                    ["NET REVENUE (Notes 20, 31 and 37)", "$400,000", "100", "$300,000", "100", "$1,100,000", "100", "$800,000", "100"],
                    ["COST OF REVENUE (Notes 12 and 27)", "160,000", "40", "120,000", "40", "440,000", "40", "320,000", "40"],
                    ["GROSS PROFIT", "240,000", "60", "180,000", "60", "660,000", "60", "480,000", "60"],
                    ["OTHER OPERATING INCOME AND EXPENSES, NET", "(1,000)", "-", "2,000", "1", "-", "-", "(3,000)", "(1)"],
                    ["INCOME FROM OPERATIONS (Note 37)", "200,000", "50", "150,000", "50", "540,000", "49", "390,000", "49"],
                    ["INCOME BEFORE INCOME TAX", "210,000", "52", "155,000", "52", "560,000", "51", "400,000", "50"],
                    ["INCOME TAX EXPENSE (Notes 4 and 24)", "30,000", "7", "15,000", "5", "60,000", "5", "40,000", "5"],
                    ["NET INCOME", "180,000", "45", "140,000", "47", "500,000", "45", "360,000", "45"])
           + _title("CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME")
           + _table(q, years, pct, ["NET INCOME ATTRIBUTABLE TO:"],
                    ["Shareholders of the parent", "$179,000", "45", "$140,500", "47", "$499,000", "45", "$361,000", "45"],
                    ["Non-controlling interests", "1,000", "-", "(500)", "-", "1,000", "-", "(1,000)", "-"],
                    ["TOTAL COMPREHENSIVE INCOME ATTRIBUTABLE TO:"],
                    ["Shareholders of the parent", "$170,000", "42", "$150,000", "50", "$490,000", "44", "$350,000", "44"])
           + _title("CONSOLIDATED STATEMENTS OF CHANGES IN EQUITY")
           + _table(["Net income for the nine months", "499,000", "1,000"]))
    if cash_flows:
        doc += (_title("CONSOLIDATED STATEMENTS OF CASH FLOWS")
                + _table(["Nine Months Ended September 30"], ["2026", "2025"], ["CASH FLOWS FROM OPERATING ACTIVITIES"],
                         ["Income before income tax", "$560,000", "$400,000"], ["Depreciation expense", "150,000", "120,000"],
                         ["Amortization expense", "5,000", "4,000"],
                         ["Net cash generated by operating activities", "700,000", "500,000"])
                + _title("CONSOLIDATED STATEMENTS OF CASH FLOWS")
                + _table(["Nine Months Ended September 30"], ["2026", "2025"], ["CASH FLOWS FROM INVESTING ACTIVITIES"],
                         ["Acquisitions of:"], ["Property, plant and equipment", "$(350,000)", "$(250,000)"],
                         ["Proceeds from disposal or redemption of:"], ["Property, plant and equipment", "2,000", "1,000"]))
    return doc + ("<p>25. EARNINGS PER SHARE</p>" + _table(
        ["Weighted average number of common shares outstanding used in the computation of basic EPS (in thousands)",
         "25,900", "25,800", "25,900", "25,800"],
        ["Weighted average number of common shares used in the computation of diluted EPS (in thousands)",
         "25,910", "25,810", "25,905", "25,805"]))


def _tw_year():
    """A year's audited statements as the older reports lay them out: `$` in a cell of its own, a negative figure's
    closing parenthesis in the next cell, no months above the columns, and one share count for basic and diluted."""
    return (_title("CONSOLIDATED BALANCE SHEETS")
            + _table(["December 31"], ["2019", "2018"], ["Amount", "%", "Amount", "%"],
                     ["Cash and cash equivalents (Note 6)", "$", "455,000", "20", "$", "577,000", "28"],
                     ["TOTAL", "$", "2,264,000", "100", "$", "2,090,000", "100"],
                     ["Bonds payable (Notes 18 and 30)", "25,000", "1", "56,000", "3"],
                     ["Total liabilities", "642,000", "28", "412,000", "20"],
                     ["Equity attributable to shareholders of the parent", "1,621,000", "72", "1,676,000", "80"])
            + _title("CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME")
            + _table(["2019", "2018"], ["Amount", "%", "Amount", "%"],
                     ["NET REVENUE (Notes 5, 22, 33 and 39)", "$", "1,069,000", "100", "$", "1,031,000", "100"],
                     ["INCOME FROM OPERATIONS (Note 39)", "372,000", "35", "383,000", "37"],
                     ["Share of other comprehensive income (loss) of associates", "(140", ")", "-", "93", "-"],
                     ["NET INCOME ATTRIBUTABLE TO:"],
                     ["Shareholders of the parent", "$", "345,000", "32", "$", "351,000", "34"])
            + _title("CONSOLIDATED STATEMENTS OF CASH FLOWS")
            + _table(["2019", "2018"], ["Net cash generated by operating activities", "615,000", "573,000"],
                     ["Acquisitions of:"], ["Property, plant and equipment", "(460,000", ")", "(315,000", ")"])
            + _table(["28.", "EARNINGS PER SHARE"], ["Years Ended December 31"], ["2019", "2018"],
                     ["Basic EPS", "$", "13.30", "$", "13.62"], ["EPS is computed as follows:"],
                     ["Year Ended December 31, 2019"], ["Basic/Diluted EPS"],
                     ["Net income available to common shareholders of the parent", "$", "345,000", "25,930", "$", "13.30"]))


def test_a_quarters_statements_are_read_in_thousands_of_nt_dollars():
    got = R._tsmc(_tw_quarter(), _filing(document="a2026q3consolidatedreport-.htm"))
    q, ytd, end = ("2026-07-01", "2026-09-30"), ("2026-01-01", "2026-09-30"), ("", "2026-09-30")
    assert _by(got) == {
        ("revenue", *q): 400e6, ("revenue", *ytd): 1100e6, ("cost_of_revenue", *q): 160e6,
        ("cost_of_revenue", *ytd): 440e6, ("gross_profit", *q): 240e6, ("gross_profit", *ytd): 660e6,
        ("operating_income", *q): 200e6, ("operating_income", *ytd): 540e6, ("pretax_income", *q): 210e6,
        ("pretax_income", *ytd): 560e6, ("income_tax", *q): 30e6, ("income_tax", *ytd): 60e6,
        ("net_income", *q): 179e6, ("net_income", *ytd): 499e6,          # the parent's share, not the group's
        ("ocf", *ytd): 700e6, ("capex", *ytd): 350e6, ("depreciation_amortization", *ytd): 155e6,
        ("cash", *end): 500e6, ("total_assets", *end): 2000e6, ("total_liabilities", *end): 700e6,
        ("stockholders_equity", *end): 1280e6,
        ("long_term_debt", *end): 320e6,                 # bonds and bank loans due after a year; the current part not
        ("shares_diluted", *end): 25.91e6}               # the quarter's diluted average
    assert {f.unit for f in got} == {"TWD", "shares"} and all(f.fp == "" for f in got)
    assert {(x.fy, x.fp) for x in R.facts_of(got, _filing())} == {(2026, "Q3")}


def test_a_title_sharing_its_cell_with_the_unit_and_a_net_income_or_loss_line_are_read_alike():
    income = "CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME"
    doc = (_tw_quarter()
           .replace(_title(income), f"<p>{income} (In Thousands of New Taiwan Dollars, Except Earnings Per Share)</p>")
           .replace("NET INCOME ATTRIBUTABLE TO:", "NET INCOME (LOSS) ATTRIBUTABLE TO:"))
    assert _title(income) not in doc
    assert _by(R._tsmc(doc, _filing())) == _by(R._tsmc(_tw_quarter(), _filing()))


def test_a_years_statements_in_the_older_layout():
    got = R._tsmc(_tw_year(), _filing(document="tsm-ex991_7.htm"))
    year, end = ("2019-01-01", "2019-12-31"), ("", "2019-12-31")
    assert _by(got) == {("revenue", *year): 1069e6, ("operating_income", *year): 372e6, ("net_income", *year): 345e6,
                        ("ocf", *year): 615e6, ("capex", *year): 460e6, ("cash", *end): 455e6,
                        ("total_assets", *end): 2264e6, ("total_liabilities", *end): 642e6,
                        ("stockholders_equity", *end): 1621e6, ("long_term_debt", *end): 25e6,
                        ("shares_diluted", *end): 25.93e6}
    assert {(x.fy, x.fp) for x in R.facts_of(got, _filing())} == {(2019, "FY")}


def test_an_attachment_without_its_statements_gives_nothing_and_one_short_of_them_says_so():
    assert R._tsmc("<p>TSMC Reports Third Quarter EPS</p>" + _table(["Net sales", "1,494,243"]), _filing()) == []
    with pytest.raises(R.NotRead, match="capex, ocf"):
        R._tsmc(_tw_quarter(cash_flows=False), _filing())
    with pytest.raises(R.NotRead, match="thousands of NT dollars"):
        R._tsmc(_tw_quarter(unit="(In Millions of New Taiwan Dollars)"), _filing())
    with pytest.raises(R.NotRead, match="runs 6 months"):
        R._tsmc(_tw_quarter().replace("Nine Months", "Six Months"), _filing())


@pytest.mark.parametrize("form, document, filed, wanted", [
    ("6-K", "tsm-fsx20261113x6k.htm", "2026-11-13", True),
    ("6-K", "tsm-6k_20210813.htm", "2021-08-13", True),
    ("6-K", "tsm-6k_20210226.htm", "2021-02-26", True),
    ("6-K", "tsm-6k_20210415.htm", "2021-04-15", False),      # an earnings release: no statements
    ("6-K", "tsm-revenue20261110.htm", "2026-11-10", False),
    ("6-K", "tsm-20261015x6k.htm", "2026-10-15", False),
    ("20-F", "tsm-20251231.htm", "2026-04-16", False),
])
def test_only_its_statements_6ks_are_read(form, document, filed, wanted):
    assert R.REPORTERS[TSMC].wanted(_filing(form, filed=filed, document=document)) is wanted


def test_its_statements_are_the_attachment_typed_ex_99_1_and_a_filing_without_one_is_read_as_nothing(store):
    filings = _submissions(("6-K", "0001046179-26-000801", "2026-11-13", "2026-09-30", "tsm-fsx20261113x6k.htm", "6-K"),
                           ("6-K", "0001564590-22-000002", "2022-02-15", "2022-02-15", "tsm-6k_20220215.htm", "6-K"))
    statements_index = _table(["Seq", "Description", "Document", "Type", "Size"],
                              ["1", "6-K", '<a href="/x/tsm-fsx20261113x6k.htm">tsm-fsx20261113x6k.htm</a>', "6-K", "1"],
                              ["2", "EX-99.1", '<a href="/x/a2026q3report-.htm">a2026q3report-.htm</a>', "EX-99.1", "2"])
    cover_only = _table(["Seq", "Description", "Document", "Type", "Size"],
                        ["1", "6-K", '<a href="/x/tsm-6k_20220215.htm">tsm-6k_20220215.htm</a>', "6-K", "1"])
    seen = []
    pages = {"submissions": filings, "000104617926000801/0001046179-26-000801-index.htm": statements_index,
             "000156459022000002/0001564590-22-000002-index.htm": cover_only, "a2026q3report-.htm": _tw_quarter()}
    got = _collect(store, _web(pages, seen), [("TSM", TSMC)])
    assert (got.read, got.problems, got.facts) == (2, [], 23)
    assert {f.unit for f in store.facts_for(TSMC)} == {"TWD", "shares"} and store.has_report_facts(TSMC)
    assert store.reports_read(TSMC, R.READER) == {"0001046179-26-000801", "0001564590-22-000002"}
    seen.clear()
    assert _collect(store, _web(pages, seen), [("TSM", TSMC)]).read == 0 and len(seen) == 1      # the list alone


def test_nt_dollars_are_quoted_per_dollar_and_turned_over_before_they_are_used():
    """FRED's DEXTAUS is NT dollars for one US dollar, where DEXUSEU is dollars for one euro."""
    assert currency.RATES["TWD"] == "DEXTAUS" and "TWD" in currency.PER_DOLLAR and "EUR" not in currency.PER_DOLLAR
    rates = {"TWD": [("2026-01-02", 32.0), ("2026-02-02", 0.0), ("2026-03-31", 30.0)]}      # a zero is no rate
    flow, balance = currency.to_dollars([_fact(960.0, "2026-01-01", unit="TWD"), _fact(960.0, unit="TWD")], rates)
    assert (flow.unit, balance.unit) == ("USD", "USD")
    assert flow.value == pytest.approx(960.0 * (1 / 32 + 1 / 30) / 2) and balance.value == pytest.approx(32.0)
    assert currency.dollars_per_unit("EUR", [("2026-01-02", 1.1)]) == [("2026-01-02", 1.1)]


def test_an_adrs_price_is_set_against_the_shares_it_stands_for():
    """One ADS is five common shares: a company of 50 common shares at 10 a depositary share is worth 100, not 500."""
    assert V.DEPOSITARY_SHARES[TSMC] == 5 and V.depositary("0000000001") is None and V.depositary(None) is None
    ttm = [dict(period_end="2026-09-30", available_from="2026-11-13", revenue=1000.0, net_income=100.0, ocf=1.0,
                fcf=50.0, eps_diluted=None, shares_outstanding=None, shares_diluted=50.0)]
    row, = [dict(zip(V.COLUMNS, r)) for r in V.build("TSM", [("2026-12-10", 10.0, 0.0, 1.0)], ttm, V.depositary(TSMC))]
    assert (row["shares"], row["market_cap"], row["eps_ttm"], row["pe"], row["ps"], row["p_fcf"]) == \
        pytest.approx((10.0, 100.0, 10.0, 1.0, 0.1, 2.0))

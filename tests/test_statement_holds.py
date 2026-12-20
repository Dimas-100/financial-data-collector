"""Statement-line holds (migration 0057): a line-item hold and a period-wide `lines:*` hold blank `company_lines` and
`statement_lines` (its computed rows too), and leave the valuation views and the engine exactly as they were.
`open_findings` lists every uncleared finding; `warehouse_freshness.last_full_check` dates the last full check run.
`run_check` takes a line-item or `lines:*` field only from a statement-line check, and only with a `date_to`.
Synthetic figures for made-up companies only."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import check, config as C
from financial_data_collector.check import Finding
from financial_data_collector.derive.engine import VALUE_FIELDS, apply_holds, statement_holds
from financial_data_collector.models import ENGINE_CHECK_NAMES, LineItem
from financial_data_collector.store import Store

CIK = "0000000011"                                      # a made-up company, AAA
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
FY20, FY21 = "2020-01-26", "2021-01-31"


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


@pytest.fixture(autouse=True)
def restore_checks():
    saved = dict(check.CHECKS)
    yield
    check.CHECKS.clear()
    check.CHECKS.update(saved)


def _company(store, *symbols, cik=CIK):
    for s in symbols:
        store.upsert_security(s, s, "stock")
        store.set_security_cik(s, cik, s)


VALUES = {"revenue": 100.0, "operating_expenses": 70.0, "operating_income": 30.0, "ocf": 40.0, "capex": 15.0,
          "cash": 50.0, "long_term_debt": 20.0, "net_income": 25.0}


def _statements(store, cik=CIK):
    """Every headline line (and net_income) for two annual periods and one quarter."""
    items = [LineItem(item, "annual", "", end, int(end[:4]), None, v * (1 if end == FY20 else 2), "us-gaap:X", end,
                      f"{cik}-{end[2:4]}-000001")
             for end in (FY20, FY21) for item, v in VALUES.items()]
    items += [LineItem(item, "quarter", "", "2020-10-25", 2021, 3, v / 4, "us-gaap:X", "2020-11-20", "q3")
              for item, v in VALUES.items()]
    store.replace_line_items(cik, items)


def _hold(store, symbol, field, date_from, date_to, message="held", name="repeats", severity="hold", cleared=None):
    store.conn.execute(
        "INSERT INTO check_findings (check_name, symbol, field, date_from, date_to, severity, message, evidence, "
        "first_seen, last_seen, cleared_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (name, symbol, field, date_from, date_to, severity, message, '{"n": 1}', "2026-12-12T00:00:00Z",
         "2026-12-12T00:00:00Z", cleared))
    store.conn.commit()
    return store.conn.execute("SELECT MAX(id) FROM check_findings").fetchone()[0]


def _sl(store, symbol="AAA", kind="annual"):
    """statement_lines as {(line_item, period_end): (value, hold_id, hold_message)}."""
    return {(r["line_item"], r["period_end"]): (r["value"], r["hold_id"], r["hold_message"])
            for r in store.query("SELECT * FROM statement_lines WHERE symbol = ? AND period_kind = ?", (symbol, kind))}


def _cl(store, symbol="AAA", kind="annual"):
    return {(r["line_item"], r["period_end"]): (r["value"], r["hold_id"], r["hold_message"])
            for r in store.query("SELECT * FROM company_lines WHERE symbol = ? AND period_kind = ?", (symbol, kind))}


# ---- the statement views ----------------------------------------------------------------------

def test_statement_lines_keeps_its_columns_and_adds_the_hold(store):
    _company(store, "AAA")
    _statements(store)
    cur = store.conn.execute("SELECT * FROM statement_lines")
    assert [d[0] for d in cur.description] == [
        "symbol", "line_item", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "value", "filed", "accn",
        "computed", "concept", "derived", "hold_id", "hold_message", "split_factor", "value_split_adjusted"]
    sl = _sl(store)
    assert sl[("fcf", FY20)] == (25.0, None, None) and sl[("revenue_less_opex", FY21)] == (60.0, None, None)


def test_company_lines_keeps_its_columns(store):
    cur = store.conn.execute("SELECT * FROM company_lines")
    assert [d[0] for d in cur.description] == [
        "symbol", "sic", "line_item", "period_kind", "period_end", "fiscal_year", "fiscal_quarter", "value",
        "filed", "first_filed", "accn", "concept", "derived", "currency", "hold_id", "hold_message",
        "split_factor", "value_split_adjusted"]                                             # 0058, at the end


def test_line_hold_blanks_statement_lines(store):
    _company(store, "AAA")
    _statements(store)
    hid = _hold(store, "AAA", "revenue", FY20, FY20, message="revenue carried over")
    sl = _sl(store)
    assert sl[("revenue", FY20)] == (None, hid, "revenue carried over")
    assert sl[("revenue", FY21)] == (200.0, None, None)                      # another period
    assert sl[("ocf", FY20)] == (40.0, None, None)                           # another line
    assert sl[("revenue_less_opex", FY20)] == (None, hid, "revenue carried over")   # a part is held
    assert _sl(store, kind="quarter")[("revenue", "2020-10-25")] == (25.0, None, None)   # outside the dates
    assert _cl(store)[("revenue", FY20)] == (None, hid, "revenue carried over")


def test_lines_star_blanks_every_item(store):
    _company(store, "AAA", "AAB")
    _statements(store)
    hid = _hold(store, "AAA", "lines:*", FY21, FY21, message="two periods labelled one fiscal year", name="years")
    for view in (_sl, _cl):
        rows = view(store)
        assert all(rows[k] == (None, hid, "two periods labelled one fiscal year") for k in rows if k[1] == FY21)
        assert all(rows[k][0] is not None and rows[k][1] is None for k in rows if k[1] == FY20)
        assert {k[0] for k in rows if k[1] == FY21} >= {"revenue", "cash", "long_term_debt"}
    assert _sl(store)[("fcf", FY21)][0] is None and _cl(store)[("net_income", FY21)][0] is None
    for view in (_sl, _cl):                                  # a hold is by symbol: the other class is not touched
        assert all(v[0] is not None for v in view(store, "AAB").values())


def test_fcf_blank_when_capex_held(store):
    _company(store, "AAA")
    _statements(store)
    hid = _hold(store, "AAA", "capex", FY20, FY20, message="capex off by a scale")
    sl = _sl(store)
    assert sl[("capex", FY20)] == (None, hid, "capex off by a scale")
    assert sl[("fcf", FY20)] == (None, hid, "capex off by a scale")
    assert sl[("ocf", FY20)] == (40.0, None, None)
    assert sl[("revenue_less_opex", FY20)] == (30.0, None, None)
    assert sl[("fcf", FY21)] == (50.0, None, None)
    opex = _hold(store, "AAA", "operating_expenses", FY21, FY21, message="opex held")
    assert _sl(store)[("revenue_less_opex", FY21)] == (None, opex, "opex held")


def test_fcf_names_the_lowest_hold_of_its_parts(store):
    _company(store, "AAA")
    _statements(store)
    first = _hold(store, "AAA", "ocf", FY20, FY20, message="ocf held")
    _hold(store, "AAA", "capex", FY20, FY20, message="capex held", name="scale")
    assert _sl(store)[("fcf", FY20)] == (None, first, "ocf held")


def test_a_cleared_or_warning_or_other_symbol_finding_blanks_nothing(store):
    _company(store, "AAA", "ZZZ")
    _statements(store)
    _hold(store, "AAA", "revenue", FY20, FY20, cleared="2026-12-12T01:00:00Z")
    _hold(store, "AAA", "lines:*", FY20, FY20, severity="warn", name="arithmetic")
    _hold(store, "ZZZ", "lines:*", FY20, FY20, name="years")
    _hold(store, "AAA", "revenue_ttm", FY20, FY20, name="figures")      # a valuation column, not a line
    for view in (_sl, _cl):
        assert all(v[0] is not None and v[1] is None for v in view(store).values())


def test_star_hold_still_blanks_both_views(store):
    _company(store, "AAA")
    _statements(store)
    hid = _hold(store, "AAA", "*", "2020-01-01", None, name="filings")
    assert _sl(store)[("revenue", FY21)] == (None, hid, "held") and _cl(store)[("cash", FY20)][1] == hid


def test_business_periods_reads_the_held_line_as_missing(store):
    _company(store, "AAA")
    _statements(store)
    _hold(store, "AAA", "revenue", FY20, FY20)
    (r,) = store.query("SELECT revenue, operating_income FROM business_periods WHERE symbol = 'AAA' "
                       "AND period_kind = 'annual' AND period_end = ?", (FY20,))
    assert (r["revenue"], r["operating_income"]) == (None, 30.0)


# ---- open_findings ----------------------------------------------------------------------------

def test_open_findings_lists_warnings(store):
    hold = _hold(store, "AAA", "debt_issued", FY20, FY20, message="carried over")
    _hold(store, "AAA", "gross_profit", FY21, FY21, message="does not add up", severity="warn", name="arithmetic")
    _hold(store, "AAA", "close", "2026-12-11", None, message="a note", severity="info", name="prices2")
    _hold(store, "AAA", "revenue", FY20, FY20, message="gone", cleared="2026-12-12T01:00:00Z")
    cur = store.conn.execute("SELECT * FROM open_findings ORDER BY check_name")
    assert [d[0] for d in cur.description] == ["symbol", "field", "date_from", "date_to", "severity", "check_name",
                                               "message", "evidence"]
    assert [tuple(r) for r in cur.fetchall()] == [
        ("AAA", "gross_profit", FY21, FY21, "warn", "arithmetic", "does not add up", '{"n": 1}'),
        ("AAA", "close", "2026-12-11", None, "info", "prices2", "a note", '{"n": 1}'),
        ("AAA", "debt_issued", FY20, FY20, "hold", "repeats", "carried over", '{"n": 1}')]
    assert hold


# ---- warehouse_freshness.last_full_check (R2) -------------------------------------------------

def _run_row(store, run_id, finished, checks_run, error=None):
    store.conn.execute("INSERT INTO check_runs (run_id, started_at, finished_at, checks_run, error) "
                       "VALUES (?,?,?,?,?)", (run_id, finished, finished, checks_run, error))
    store.conn.commit()


def test_warehouse_freshness_adds_last_full_check_at_the_end(store):
    cur = store.conn.execute("SELECT * FROM warehouse_freshness")
    assert [d[0] for d in cur.description] == ["last_ok_sync", "last_ok_statements", "last_full_check"]
    assert tuple(cur.fetchone()) == (None, None, None)


def test_last_full_check_mirrors_check_last_run(store):
    engine_only = len(ENGINE_CHECK_NAMES)
    _run_row(store, "a", "2026-12-10T07:00:00Z", engine_only + 1)                  # a full run
    _run_row(store, "b", "2026-12-11T07:00:00Z", engine_only)                      # the engine's own re-check
    assert store.query("SELECT last_full_check FROM warehouse_freshness")[0][0] == "2026-12-10T07:00:00Z"
    assert store.check_last_run()["finished_at"] == "2026-12-10T07:00:00Z"
    _run_row(store, "c", "2026-12-12T07:00:00Z", 1, error="fresh: boom")           # a run that failed shows
    assert store.query("SELECT last_full_check FROM warehouse_freshness")[0][0] == "2026-12-12T07:00:00Z"
    assert store.check_last_run()["finished_at"] == "2026-12-12T07:00:00Z"


def test_last_full_check_counts_the_engine_checks_in_its_sql():
    sql = (Path(check.__file__).parent.parent / "migrations" / "0057_statement_holds.sql").read_text(encoding="utf-8")
    assert f"checks_run > {len(ENGINE_CHECK_NAMES)} OR error IS NOT NULL" in sql


# ---- the valuation views and the engine do not move (Review Focus 5) --------------------------

def _valuation(store, symbol, day, **v):
    cols = {"symbol": symbol, "date": day, "close": 100.0, "shares": 1e9, "market_cap": 1e11, "revenue_ttm": 5e10,
            "net_income_ttm": 1e10, "ocf_ttm": 1.2e10, "fcf_ttm": 1e10, "eps_ttm": 10.0, "pe": 10.0, "ps": 2.0,
            "p_fcf": 10.0, "dividends_12m": 1.0, "dividend_yield": 0.01, "ttm_period_end": FY20,
            "available_from": "2020-02-20", **v}
    store.conn.execute(f"INSERT INTO valuation_daily ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       tuple(cols.values()))
    store.conn.commit()


def _scores_raw(store, symbol, day, metric, inputs):
    store.conn.execute("INSERT INTO valuation_scores_raw (symbol, date, metric, value, percentile_5y, band, status, "
                       "inputs) VALUES (?,?,?,?,?,?,?,?)", (symbol, day, metric, 10.0, 0.4, "usual", "ok", inputs))
    store.conn.commit()


def _snapshot(store, symbol="AAA"):
    holds = store.open_holds(symbol)
    return ([tuple(r) for r in store.query("SELECT * FROM valuation_latest WHERE symbol = ?", (symbol,))],
            [tuple(r) for r in store.query("SELECT * FROM valuation_scores WHERE symbol = ? ORDER BY metric",
                                           (symbol,))],
            [{k: v for k, v in r.items()} for r in apply_holds(store.valuation_rows(symbol), statement_holds(holds),
                                                               VALUE_FIELDS)])


def test_statement_holds_leave_valuation_alone(store):
    _company(store, "AAA")
    _statements(store)
    for day in (FY20, "2020-06-30", FY21, "2026-12-11"):
        _valuation(store, "AAA", day)
    # a score row dated inside the holds' dates: only its field decides, and no line names an input
    for metric, inputs in (("pe", ",pe,close,"), ("p_fcf", ",p_fcf,close,"), ("ps", ",ps,close,"),
                           ("ev_ebit", ",market_cap,close,"), ("fcf_growth_5y", ",,")):
        _scores_raw(store, "AAA", FY21, metric, inputs)
    before = _snapshot(store)
    assert all(not r["_held"] for r in before[2])
    # every line item, the computed rows and lines:*, each on the valuation rows' own dates
    fields = sorted(store.check_line_item_names()) + ["fcf", "revenue_less_opex", "lines:*"]
    for f in fields:
        _hold(store, "AAA", f, FY20, FY21, message=f"held {f}", name="years" if f == "lines:*" else "repeats")
    after = _snapshot(store)
    assert after == before
    assert _sl(store)[("revenue", FY20)][0] is None                   # while the statement views are held


def test_no_line_item_names_a_valuation_column(store):
    columns = set(store.check_valuation_columns())
    lines = store.check_line_item_names() | {"fcf", "revenue_less_opex", "lines:*"}
    assert lines and not lines & columns
    assert not lines & set(VALUE_FIELDS)
    assert "*" not in lines


# ---- run_check takes a line field only from a statement-line check, with a date_to (R5) ------

def _f(name, field, date_to=FY20, severity="hold"):
    return Finding(name, "AAA", field, FY20, date_to, severity, "odd", {"x": 1})


def _run(cfg, checks):
    check.CHECKS.clear()
    check.CHECKS.update(checks)
    return check.run_check(cfg, fetch=lambda u, h: b"", now=NOW)


def test_statement_checks_may_name_a_line_or_every_line(cfg):
    rep = _run(cfg, {"repeats": lambda ctx: [_f("repeats", "debt_issued")],
                     "years": lambda ctx: [_f("years", "lines:*")],
                     "arithmetic": lambda ctx: [_f("arithmetic", "gross_profit", severity="warn")]})
    assert (rep.errors, rep.holds, rep.warns) == ([], 2, 1)


@pytest.mark.parametrize("name,field,date_to", [
    ("fresh", "revenue", FY20),                  # a line item from a check that is not about statement lines
    ("figures", "lines:*", FY20),
    ("repeats", "revenue", None),                # open-ended: it could reach today's rows
    ("years", "lines:*", None),
    ("scale", "*", FY20),                        # a statement-line hold never uses '*' (it would move the bands)
    ("scale", "pe", FY20),                       # nor a valuation column
    ("years", "lines:revenue", FY20),            # 'lines:*' is the one period-wide form
])
def test_a_line_field_elsewhere_is_that_checks_error(cfg, name, field, date_to):
    rep = _run(cfg, {name: lambda ctx: [_f(name, field, date_to)], "other": lambda ctx: [_f("other", "pe", None)]})
    assert len(rep.errors) == 1 and rep.errors[0].startswith(f"{name}: ValueError"), rep.errors
    assert rep.holds == 1                                            # the other check still ran


def test_other_checks_keep_their_fields(cfg):
    rep = _run(cfg, {"fresh": lambda ctx: [_f("fresh", "*", None), _f("fresh", "pe", None)],
                     "scores": lambda ctx: [_f("scores", "score:pe", None)]})
    assert rep.errors == []

import hashlib
import sqlite3
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector import sync
from financial_data_collector.connections import keys as K
from financial_data_collector.collectors import market_history, sec_cik
from financial_data_collector.collectors.macro import SERIES as MACRO_SERIES
from financial_data_collector.http import HttpError
from financial_data_collector.store import Store

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
TIINGO = [{"date": "2026-01-02T00:00:00.000Z", "close": 1.0, "adjClose": 1.0, "divCash": 0, "splitFactor": 1}]


@pytest.fixture
def project(tmp_path: Path, fixtures: Path):
    C.init_project(tmp_path)
    (tmp_path / "config.toml").write_text('[sources.snaptrade]\nenabled = true\ndir = "snap"\n')
    (tmp_path / ".env").write_text("TIINGO_API_TOKEN=tok\nSEC_USER_AGENT=Sample Person s@example.com\n")
    shutil.copytree(fixtures / "snaptrade", tmp_path / "snap")
    shutil.copy(fixtures / "Portfolio_Positions_Jan-15-2026.csv", tmp_path / "inbox")
    return C.load_config(tmp_path)


def _fetch(fixtures: Path):
    def fetch(url, headers):
        if url == sec_cik.CIK_URL:
            return (fixtures / "sec" / "company_tickers.json").read_bytes()
        if "companyfacts/CIK0000000001" in url:
            return (fixtures / "sec" / "companyfacts_SAMPLE.json").read_bytes()
        if "tiingo" in url and "/AAPL/" in url:
            return json.dumps(TIINGO).encode()
        raise HttpError(404, url)
    return fetch


def _counts(cfg):
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return s.counts()
    finally:
        s.close()


def test_full_sync_then_noop(project, fixtures: Path):
    fetch = _with_submissions(fixtures, {"filings": {"recent": {}}})      # SEC answers the earnings step: no 8-Ks
    rep = sync.run_sync(project, fetch=fetch, now=NOW, yf=lambda s, d: [], index_yf=_IndexYf(), sleep=lambda s: None)
    assert [s.step for s in rep.steps] == ["connections", "ingest", "prices", "macro", "market", "reports", "sec", "filings", "funds", "earnings", "derive", "export", "bars", "check", "engine", "workbook"]
    # no connections, no FRED key, no Alpaca key; export disabled by default; no name has a workbook yet; the
    # fixture's Fidelity export is from 2026-01-16, weeks before NOW, and the ingest step says so (a warning)
    assert [s.status for s in rep.steps] == ["skipped", "warning", "ok", "skipped", "ok", "skipped", "ok", "ok", "ok", "ok", "ok", "skipped", "skipped", "ok", "ok", "ok"], rep.steps
    assert "sessions behind" in rep.steps[1].message
    assert rep.steps[7].message == "0 new filings listed, 0 documents fetched"      # the filings step: SEC lists none
    assert rep.exit_code == 0
    assert rep.steps[4].message.startswith(       # the market step: the closes arrived, no key, his page not known here
        "S&P 500: 2 closes new or revised; FRED_API_KEY not set; rates skipped; Shiller file not fetched; drop")
    c1 = _counts(project)
    assert c1["position_snapshots"] > 0 and c1["prices"] > 0 and c1["sec_facts"] == 35
    assert c1["financial_line_items"] > 0 and c1["sync_runs"] == 16 and c1["market_index_closes"] == 2
    assert c1["valuation_scores_raw"] > 0 and rep.steps[-2].message.endswith(
        "0 moves; picks: no [scoreboard] benchmark; scoreboard: no [scoreboard] go_live; "
        "figures: no tracking folder; news log: 0 new; checks: 0 holds, 0 warnings, 0 errors; split: no targets file; band record: 1 new of 1; checkpoints: 0 new")
    assert "without data" in rep.steps[2].message          # KO, VTI, BRK.B had no bars
    rep2 = sync.run_sync(project, fetch=fetch, now=NOW, yf=lambda s, d: [], index_yf=_IndexYf(), sleep=lambda s: None)
    assert rep2.steps[1].rows == 0 and rep2.steps[4].rows == 0
    c2 = _counts(project)
    logs = ("sync_runs", "check_runs")                   # each run logs itself; the data rows must not change
    assert {k: v for k, v in c2.items() if k not in logs} == {k: v for k, v in c1.items() if k not in logs}
    assert c2["check_runs"] == c1["check_runs"] + 2          # the check step, then the engine's re-check of its scores
    assert rep2.steps[-2].message.endswith("; band record: 0 new of 1; checkpoints: 0 new") and c2["band_history_raw"] == 1   # the day stands
    assert rep2.steps[6].message.startswith("0 fetched")


def test_only_and_skip(project, fixtures: Path):
    rep = sync.run_sync(project, only=["prices"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    assert [s.step for s in rep.steps] == ["prices"]
    rep = sync.run_sync(project, skip=["sec"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    assert [s.step for s in rep.steps] == ["connections", "ingest", "prices", "macro", "market", "reports", "filings", "funds", "earnings", "derive", "export", "bars", "check", "engine", "workbook"]


def test_dry_run_touches_nothing(project):
    rep = sync.run_sync(project, dry_run=True)
    assert rep.dry_run and [s.step for s in rep.steps] == ["connections", "ingest", "prices", "macro", "market", "reports", "sec", "filings", "funds", "earnings", "derive", "export", "bars", "check", "engine", "workbook"]
    assert not project.db_path.exists()


def test_step_failure_is_isolated(project, fixtures: Path):
    (project.snaptrade_dir / "snapshots" / "live-positions-2026-01-11.json").write_text("{not json")
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["ingest"].status == "error" and "JSONDecodeError" in by["ingest"].message
    assert by["prices"].status == "ok" and by["sec"].status == "ok"
    assert rep.exit_code == 0


def test_missing_user_agent_skips_sec(project, fixtures: Path):
    project.sec_user_agent = None
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["sec"].status == "skipped" and "SEC_USER_AGENT" in by["sec"].message
    assert rep.exit_code == 0


class _YahooDown:
    def fund_info(self, symbol):
        raise OSError("network down")

    def earnings_dates(self, symbol, limit):
        raise OSError("network down")

    def estimates(self, symbol):
        raise OSError("network down")


def test_network_down_exit_code(project):
    def down(url, headers):
        raise HttpError(500, url)
    rep = sync.run_sync(project, fetch=down, now=NOW, yf=lambda s, d: [], yahoo=_YahooDown(), sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["ingest"].status == "warning"          # it ran; the fixture's export is weeks old (see above)
    assert by["prices"].status == "error" and by["sec"].status == "error" and by["funds"].status == "error"
    assert by["market"].status == "error"             # no closes, no FRED key to ask with, his page down
    assert by["earnings"].status == "skipped"         # no company is typed a stock without SEC: nothing to ask
    assert rep.exit_code == 1


def test_quiet_morning_with_dead_symbol_is_ok(project, fixtures: Path):
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    s = Store.open(project.db_path, migrate=False)
    s.upsert_security("DEAD", first_seen="2026-01-01")
    s.close()

    def quiet(url, headers):
        if url == sec_cik.CIK_URL:
            return (fixtures / "sec" / "company_tickers.json").read_bytes()
        if "tiingo" in url:
            return b"[]"
        raise HttpError(404, url)

    rep = sync.run_sync(project, only=["prices"], fetch=quiet, now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    step = rep.steps[0]
    assert step.status == "ok", step
    assert "no new bars" not in step.message and "DEAD" in step.message


def test_derive_and_export_steps(project, fixtures: Path, tmp_path: Path):
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["derive"].status == "ok" and "holdings_daily" in by["derive"].message
    s = Store.open(project.db_path, migrate=False)
    assert s.query("SELECT COUNT(*) FROM holdings_daily")[0][0] > 0
    assert s.query("SELECT COUNT(*) FROM valuation_daily")[0][0] > 0
    assert s.query("SELECT COUNT(*) FROM portfolio_daily_full")[0][0] >= s.query("SELECT COUNT(*) FROM portfolio_daily")[0][0]
    s.close()
    assert by["export"].status == "skipped" and "disabled" in by["export"].message
    out = tmp_path / "cockpit"
    out.mkdir()
    project.export_cockpit = True
    project.export_dir = out
    rep = sync.run_sync(project, only=["export"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    assert rep.steps[0].status == "ok" and rep.steps[0].rows == 3
    assert sorted(p.name for p in out.iterdir()) == ["dividends.json", "fundamentals.json", "prices.json"]


def test_derive_reshapes_statements_from_stored_facts(project, fixtures: Path):
    # Line items are a function of the shaping code and the concept map, so derive
    # rebuilds them from sec_facts every run; a company fetched last week with an
    # older shaper must not keep stale rows.
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    s = Store.open(project.db_path, migrate=False)
    s.replace_line_items("0000000001", [])
    assert s.query("SELECT COUNT(*) FROM financial_line_items")[0][0] == 0
    s.close()
    rep = sync.run_sync(project, only=["derive"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    assert rep.steps[0].status == "ok" and "statements" in rep.steps[0].message
    assert "share splits 0" in rep.steps[0].message
    s = Store.open(project.db_path, migrate=False)
    assert s.query("SELECT COUNT(*) FROM financial_line_items")[0][0] > 0
    s.close()


def test_derive_isolates_a_company_whose_statements_fail(project, fixtures: Path, monkeypatch):
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    s = Store.open(project.db_path, migrate=False)
    s.write_sec_facts("0000000099", s.facts_for("0000000001")[:3])
    s.close()
    from financial_data_collector import statements as st
    real = st.rebuild

    def flaky(facts, rules):
        if len(facts) == 3:
            raise ValueError("odd filer")
        return real(facts, rules)

    monkeypatch.setattr(sync.statements, "rebuild", flaky)
    rep = sync.run_sync(project, only=["derive"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    assert rep.steps[0].status == "ok" and "1 failed" in rep.steps[0].message
    s = Store.open(project.db_path, migrate=False)
    assert s.query("SELECT COUNT(*) FROM financial_line_items WHERE cik='0000000001'")[0][0] > 0
    s.close()


def test_run_sync_reports_step_progress(project, fixtures: Path):
    seen = []
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None,
                  progress=lambda step, detail: seen.append((step, detail)))
    steps = [s for s, _ in seen]
    assert steps[0] == "connections" and "ingest" in steps and "prices" in steps and "sec" in steps and "derive" in steps
    assert any(step == "prices" and detail.endswith(" AAPL") for step, detail in seen)


def test_connections_step_runs_the_connections(project, fixtures: Path, tmp_path: Path):
    from tests.test_simplefin import ACCESS, ANSWER
    import json as _json

    home = K.KeyHome(K.MemoryKeyStore(), K.EnvFile(tmp_path / ".env", environ={"FDC_SIMPLEFIN_ACCESS_URL": ACCESS}))

    def fetch(url, headers):
        if "simplefin" in url:
            return _json.dumps(ANSWER).encode()
        return _fetch(fixtures)(url, headers)
    rep = sync.run_sync(project, only=["connections", "derive"], fetch=fetch, now=NOW, yf=lambda s, d: [],
                        sleep=lambda s: None, keys=home)
    by = {s.step: s for s in rep.steps}
    assert by["connections"].status == "ok" and "simplefin: 3 accounts" in by["connections"].message
    s = Store.open(project.db_path, migrate=False)
    assert s.query("SELECT COUNT(*) FROM accounts WHERE origin = 'simplefin'")[0][0] == 3
    assert s.query("SELECT COUNT(*) FROM cash_daily")[0][0] > 0
    assert s.query("SELECT COUNT(*) FROM reconciliation")[0][0] == 0
    s.close()


def test_a_skipped_connections_step_leaves_the_exit_code_to_the_other_network_steps(project):
    def down(url, headers):
        raise HttpError(500, url)
    rep = sync.run_sync(project, fetch=down, now=NOW, yf=lambda s, d: [], yahoo=_YahooDown(), sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["connections"].status == "skipped" and rep.exit_code == 1


def test_run_origin_is_logged(project, fixtures: Path):
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None,
                  only=["ingest"], origin="console")
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None, only=["ingest"])
    s = Store.open(project.db_path, migrate=False)
    try:
        assert [r[0] for r in s.query("SELECT origin FROM sync_runs ORDER BY id")] == ["console", "manual"]
    finally:
        s.close()
    assert sync.ORIGINS == ("scheduled", "manual", "console")
    assert sync.STALE_HOURS["sec"] == 336


def test_heartbeat_lives_during_the_run_and_not_after(project, fixtures: Path):
    from financial_data_collector import heartbeat as H
    seen: list[tuple[str, str, list[str]]] = []

    def progress(step: str, detail: str) -> None:
        hb = H.read(project.heartbeat_path)
        assert hb is not None, "the heartbeat exists while a step reports progress"
        seen.append((hb.step, hb.detail, list(hb.steps_done)))

    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None,
                        only=["ingest", "derive"], origin="console", progress=progress)
    assert [s.status for s in rep.steps] == ["warning", "ok"]   # the fixture's export is weeks old
    assert not project.heartbeat_path.exists()
    assert seen[0][0] == "ingest" and seen[0][2] == []
    assert any(step == "derive" and done == ["ingest"] for step, _, done in seen)


def test_dry_run_writes_no_heartbeat(project):
    rep = sync.run_sync(project, dry_run=True)
    assert rep.dry_run and not project.heartbeat_path.exists()


def test_sync_waits_for_another_live_sync(project, fixtures: Path, monkeypatch):
    from financial_data_collector import heartbeat as H
    other = H.Heartbeat("r0", 999999, "scheduled", "2026-03-01T11:59:00Z", "2026-03-01T11:59:50Z", "prices", "3/5")
    project.heartbeat_path.write_text(other.to_json(), encoding="utf-8")
    slept: list[float] = []
    monkeypatch.setattr(H, "pid_alive", lambda pid: pid == 999999 and len(slept) < 2)
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=slept.append,
                        only=["ingest"])
    assert slept == [5.0, 5.0]
    assert rep.steps[0].message.startswith("waited 10 s for another sync; ")
    assert not project.heartbeat_path.exists()


def test_the_heartbeat_is_up_before_the_store_opens_and_migrates(project, monkeypatch):
    """Opening the store applies migrations. A check started meanwhile waits only for a live heartbeat, so the
    heartbeat must exist while the store opens (found live 2026-10-31: a check 8 s after the logon sync ran the
    same migration and failed on 'duplicate column name')."""
    from financial_data_collector import heartbeat as H

    seen = []
    real_open = sync.Store.open

    def watching_open(*a, **k):
        seen.append(H.read(project.heartbeat_path))
        return real_open(*a, **k)

    monkeypatch.setattr(sync.Store, "open", watching_open)
    sync.run_sync(project, now=NOW, sleep=lambda s: None, only=["ingest"])
    assert seen and seen[0] is not None
    assert not project.heartbeat_path.exists()


def test_no_heartbeat_is_left_when_the_store_cannot_open(project, monkeypatch):
    def boom(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(sync.Store, "open", boom)
    with pytest.raises(sqlite3.OperationalError):
        sync.run_sync(project, now=NOW, sleep=lambda s: None, only=["ingest"])
    assert not project.heartbeat_path.exists()


def test_sync_runs_check_last_and_a_failing_check_does_not_fail_the_sync(project, fixtures: Path, monkeypatch):
    from financial_data_collector import check

    def boom(ctx):
        raise RuntimeError("check is broken")

    monkeypatch.setattr(check, "CHECKS", {"boom": boom})
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    last = rep.steps[-3]
    assert last.step == "check" and last.status == "ok" and rep.exit_code == 0
    assert "0 holds found, 0 open, 0 warnings, 1 errors" in last.message and "boom: RuntimeError" in last.message
    eng = rep.steps[-2]                                          # a check run with an error covers no derive
    assert (eng.step, eng.status) == ("engine", "skipped") and eng.message.startswith("waiting for a check run")
    s = Store.open(project.db_path, migrate=False)
    run = s.query("SELECT * FROM check_runs")[0]
    s.close()
    assert run["run_id"].startswith(rep.run_id[:-1]) and run["derive_run_id"] is None     # a run where a check failed covers no derive


def test_check_is_not_a_network_step_and_goes_stale_in_two_days():
    assert "check" not in sync.NETWORK_STEPS and sync.STALE_HOURS["check"] == 48


def test_engine_runs_after_check():
    assert sync.STEPS[-3:-1] == ("check", "engine")
    assert "engine" not in sync.NETWORK_STEPS and sync.STALE_HOURS["engine"] == 48


def test_the_workbooks_are_the_last_step_after_the_engine():
    assert sync.STEPS[-2:] == ("engine", "workbook")          # after the engine: a workbook holds this sync's tables
    assert "workbook" not in sync.NETWORK_STEPS and sync.STALE_HOURS["workbook"] == 48
    assert set(sync._RUNNERS) == set(sync.STEPS)


def _with_submissions(fixtures: Path, answer):
    inner = _fetch(fixtures)

    def fetch(url, headers):
        if "submissions/CIK0000000001" in url:
            return json.dumps(answer).encode()
        return inner(url, headers)
    return fetch


def test_sync_check_step_holds_a_company_for_a_filing_sec_lists_and_the_warehouse_lacks(project, fixtures: Path):
    answer = {"filings": {"recent": {
        "form": ["10-Q"], "accessionNumber": ["0000000001-26-000007"], "filingDate": ["2026-02-10"], "isXBRL": [1]}}}
    rep = sync.run_sync(project, fetch=_with_submissions(fixtures, answer), now=NOW, yf=lambda s, d: [],
                        sleep=lambda s: None)
    last = rep.steps[-3]
    assert last.step == "check" and last.status == "ok" and rep.exit_code == 0 and "filings:" not in last.message
    s = Store.open(project.db_path, migrate=False)
    rows = s.check_open_findings("filings")
    s.close()
    [hold] = [r for r in rows if r["severity"] == "hold"]
    assert (hold["symbol"], hold["field"], hold["date_from"]) == ("AAPL", "*", "2026-02-10")
    assert json.loads(hold["evidence"])["accession"] == "0000000001-26-000007"


def test_sync_check_step_when_sec_has_no_submissions_is_an_info_finding_and_no_error(project, fixtures: Path):
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    last = rep.steps[-3]
    assert last.status == "ok" and "0 errors" in last.message
    s = Store.open(project.db_path, migrate=False)
    rows = s.check_open_findings("filings")
    run = s.check_last_run()            # the newest FULL run: the engine's re-check runs `scores` alone and is passed over
    s.close()
    assert run["derive_run_id"] == rep.run_id                   # a clean run of every check covers the sync's derive
    assert [(r["symbol"], r["severity"]) for r in rows] == [("AAPL", "info")]


def _trust_fetch(fixtures: Path, bars=None):
    """AAPL's CIK as a company SEC names "... Royalty Trust", whose facts have no revenue: classify_filer calls it
    a fund unless [classify] says otherwise."""
    facts = json.loads((fixtures / "sec" / "companyfacts_SAMPLE.json").read_text())
    facts["facts"]["us-gaap"].pop("Revenues")
    tickers = json.loads((fixtures / "sec" / "company_tickers.json").read_text())
    tickers["0"]["title"] = "Sample Royalty Trust"
    bars = bars or [{"date": "2026-02-20T00:00:00.000Z", "close": 10.0, "adjClose": 10.0, "divCash": 0, "splitFactor": 1}]

    def fetch(url, headers):
        if url == sec_cik.CIK_URL:
            return json.dumps(tickers).encode()
        if "companyfacts/CIK0000000001" in url:
            return json.dumps(facts).encode()
        if "tiingo" in url and "/AAPL/" in url:
            return json.dumps(bars).encode()
        raise HttpError(404, url)
    return fetch


def _aapl(cfg):
    s = Store.open(cfg.db_path, migrate=False)
    try:
        kind = s.query("SELECT asset_type FROM securities WHERE symbol = 'AAPL'")[0][0]
        statuses = {r[0] for r in s.query("SELECT status FROM valuation_daily WHERE symbol = 'AAPL'")}
        items = s.query("SELECT COUNT(*) FROM financial_line_items WHERE cik = '0000000001'")[0][0]
        return kind, statuses, items
    finally:
        s.close()


def test_without_an_override_the_trust_is_typed_a_fund(project, fixtures: Path):
    sync.run_sync(project, only=["ingest"], fetch=_trust_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    sync.run_sync(project, only=["prices", "sec", "derive"], fetch=_trust_fetch(fixtures), now=NOW,
                  yf=lambda s, d: [], sleep=lambda s: None)
    kind, statuses, _ = _aapl(project)
    assert kind == "fund" and statuses == {"unsupported"}


def test_a_classify_override_survives_every_sec_refetch(project, fixtures: Path):
    project.classify = {"AAPL": "stock"}
    sync.run_sync(project, only=["ingest"], fetch=_trust_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    for days in (0, 2, 4):            # the SEC answer is refetched each time (max age 24 h)
        when = NOW + timedelta(days=days)
        rep = sync.run_sync(project, only=["prices", "sec", "derive"], fetch=_trust_fetch(fixtures), now=when,
                            yf=lambda s, d: [], sleep=lambda s: None)
        # the made-up bars stop before `when`: the prices step says the last session's close is missing
        assert [s.status for s in rep.steps] in (["ok", "ok", "ok"], ["warning", "ok", "ok"]), rep.steps
        kind, statuses, items = _aapl(project)
        assert kind == "stock", days
        assert statuses and "unsupported" not in statuses and items > 0


def test_derive_does_not_reshape_a_company_the_sec_step_typed_a_foreign_filer(project, fixtures: Path):
    sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    assert _aapl(project)[2] > 0                         # shaped as a company first

    def ifrs(url, headers):                              # its next filing is IFRS: a foreign filer from now on
        if "companyfacts/CIK0000000001" in url:
            return (fixtures / "sec" / "companyfacts_IFRS.json").read_bytes()
        return _fetch(fixtures)(url, headers)

    later = NOW + timedelta(days=2)
    rep = sync.run_sync(project, only=["sec", "derive"], fetch=ifrs, now=later, yf=lambda s, d: [], sleep=lambda s: None)
    assert [s.status for s in rep.steps] == ["ok", "ok"], rep.steps
    kind, statuses, items = _aapl(project)
    assert kind == "foreign_filer" and items == 0        # its old us-gaap facts are still in sec_facts, but not shaped
    rep = sync.run_sync(project, only=["derive"], fetch=ifrs, now=later, yf=lambda s, d: [], sleep=lambda s: None)
    assert _aapl(project)[2] == 0 and "statements reshaped 0" in rep.steps[0].message


def test_steps_include_funds_after_filings():
    assert sync.STEPS[sync.STEPS.index("sec") + 1] == "filings"
    assert sync.STEPS[sync.STEPS.index("filings") + 1] == "funds" and "funds" in sync.NETWORK_STEPS
    assert sync.STALE_HOURS["funds"] == 48


def test_engine_step_rechecks_what_it_wrote_and_does_not_stamp_checked_at(project):
    from financial_data_collector.derive import valuation as V
    from financial_data_collector.models import PriceBar
    covered_at = "2026-03-01T11:30:00Z"
    s = Store.open(project.db_path)
    s.upsert_security("AAA", asset_type="stock", first_seen="2025-01-01")
    day = datetime(2026, 2, 27)
    bars = []
    while len(bars) < 30:
        if day.weekday() < 5:
            bars.append(PriceBar(day.strftime("%Y-%m-%d"), 100.0, 100.0, 0.0, 1.0))
        day -= timedelta(days=1)
    s.write_prices("AAA", bars[::-1], "tiingo", fetched_at=datetime(2026, 2, 28, 12, 0, tzinfo=timezone.utc))
    s.replace_rows("valuation_daily", V.COLUMNS, [tuple(
        {"symbol": "AAA", "date": "2026-02-27", "close": 100.0, "status": "ok"}.get(c) for c in V.COLUMNS)])
    s.log_run("r1", "derive", "ok", 0, "", "2026-03-01T11:00:00Z", "2026-03-01T11:01:00Z", "manual")
    s.check_log_run("c1", started_at=covered_at, finished_at=covered_at, derive_run_id="r1", checks_run=9, holds=0,
                    warns=0, error=None)
    latest = s.query("SELECT checked_at FROM valuation_latest WHERE symbol = 'AAA'")[0][0]
    s.close()
    assert latest == covered_at

    rep = sync.run_sync(project, now=NOW, sleep=lambda s: None, only=["engine"])
    (step,) = rep.steps
    assert step.status == "ok" and step.message.endswith("; checks: 0 holds, 0 warnings, 0 errors; split: no targets file; band record: 1 new of 1; checkpoints: 0 new"), step.message
    s = Store.open(project.db_path, migrate=False)
    try:
        runs = s.query("SELECT checks_run, derive_run_id FROM check_runs ORDER BY run_id")
        assert sorted(tuple(r) for r in runs) == [(1, None), (9, "r1")]            # the re-check ran `scores` alone, covering no derive
        assert {r[0] for r in s.query("SELECT checked_at FROM valuation_scores_raw")} == {covered_at}
        assert s.query("SELECT checked_at FROM valuation_latest WHERE symbol = 'AAA'")[0][0] == covered_at
        assert s.engine_coverage()["check_run_id"] == "c1"
    finally:
        s.close()


def test_engine_step_skipped_runs_no_check(project):
    s = Store.open(project.db_path)
    s.log_run("r1", "derive", "ok", 0, "", "2026-03-01T11:00:00Z", "2026-03-01T11:01:00Z", "manual")
    s.close()
    (step,) = sync.run_sync(project, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "skipped" and "checks:" not in step.message
    s = Store.open(project.db_path, migrate=False)
    assert s.query("SELECT COUNT(*) FROM check_runs")[0][0] == 0
    s.close()


def _with_allocation(project, tmp_path: Path, targets: bool = True):
    """The project with an [allocation] table naming an invented targets file and one account."""
    doc = {"last_revised": "2026-10-01", "brokerage": [{"ticker": "VOO", "target": 60.0}]}
    path = tmp_path / "sizing-targets.json"
    if targets:
        path.write_text(json.dumps(doc), encoding="utf-8")
    cfg_path = project.root / "config.toml"
    cfg_path.write_text(cfg_path.read_text(encoding="utf-8") + f'\n[allocation]\ntargets = "{path.as_posix()}"\n'
                        '\n[allocation.accounts]\nbrokerage = "Sample Brokerage"\n', encoding="utf-8")
    return C.load_config(project.root)


def _brokerage_cash(cfg, day: str, amount: float) -> None:
    from financial_data_collector.models import AccountRef, CashRow, PositionRow, Snapshot
    acct = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
    s = Store.open(cfg.db_path)
    s.write_snapshot(Snapshot(day, "fidelity_csv", [PositionRow(acct, "VOO", None, 1.0, 400.0, 400.0)],
                              [CashRow(acct, amount)]))
    s.close()


def _proposals(cfg) -> list[tuple]:
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return [tuple(r) for r in s.query("SELECT * FROM allocation_proposals_raw ORDER BY id")]
    finally:
        s.close()


def test_engine_step_skipped_leaves_proposals_untouched(project, tmp_path: Path):
    from financial_data_collector.derive import split
    cfg = _with_allocation(project, tmp_path)
    _brokerage_cash(cfg, "2026-02-26", 500.0)
    s = Store.open(cfg.db_path)
    s.log_run("r1", "derive", "ok", 0, "", "2026-03-01T11:00:00Z", "2026-03-01T11:01:00Z", "manual")
    s.close()
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "skipped" and "split" not in step.message
    assert _proposals(cfg) == []                                   # no check covers the derive: no proposal opened
    s = Store.open(cfg.db_path)
    split.run(s, cfg, checked_at=None, now=NOW)                    # one open from an earlier, covered run
    s.close()
    before = _proposals(cfg)
    assert len(before) == 1
    _brokerage_cash(cfg, "2026-02-27", 0.0)                        # placed, but the gate is shut
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "skipped" and _proposals(cfg) == before   # neither closed nor replaced


def _covered_derive(cfg) -> None:
    """One scored stock and a full check run covering the newest derive, so the engine's gate is open."""
    from financial_data_collector.derive import valuation as V
    from financial_data_collector.models import PriceBar
    s = Store.open(cfg.db_path)
    s.upsert_security("AAA", asset_type="stock", first_seen="2025-01-01")
    day = datetime(2026, 2, 27)
    bars = []
    while len(bars) < 30:
        if day.weekday() < 5:
            bars.append(PriceBar(day.strftime("%Y-%m-%d"), 100.0, 100.0, 0.0, 1.0))
        day -= timedelta(days=1)
    s.write_prices("AAA", bars[::-1], "tiingo", fetched_at=datetime(2026, 2, 28, 12, 0, tzinfo=timezone.utc))
    s.replace_rows("valuation_daily", V.COLUMNS, [tuple(
        {"symbol": "AAA", "date": "2026-02-27", "close": 100.0, "status": "ok"}.get(c) for c in V.COLUMNS)])
    s.log_run("r1", "derive", "ok", 0, "", "2026-03-01T11:00:00Z", "2026-03-01T11:01:00Z", "manual")
    s.check_log_run("c1", started_at="2026-03-01T11:30:00Z", finished_at="2026-03-01T11:30:00Z", derive_run_id="r1",
                    checks_run=9, holds=0, warns=0, error=None)
    s.close()


def test_engine_step_message_names_the_split(project, tmp_path: Path):
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    _brokerage_cash(cfg, "2026-02-27", 500.0)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and step.message.endswith("; checks: 0 holds, 0 warnings, 0 errors; split: 1 new, 0 replaced, 0 spent; band record: 1 new of 1; split checks: 0 holds, 0 warnings, 0 errors; checkpoints: 0 new"), step.message
    (row,) = _proposals(cfg)
    s = Store.open(cfg.db_path, migrate=False)
    p = s.open_proposal("brokerage")
    s.close()
    assert p["checked_at"] == "2026-03-01T11:30:00Z" and p["created_at"] == "2026-03-01T12:00:00Z"
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.message.endswith("; split: 0 new, 0 replaced, 0 spent; band record: 0 new of 1; split checks: 0 holds, 0 warnings, 0 errors; checkpoints: 0 new") and _proposals(cfg) == [row]
    _brokerage_cash(cfg, "2026-02-28", 100.0)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.message.endswith("; split: 0 new, 0 replaced, 1 spent; band record: 0 new of 1; split checks: 0 holds, 0 warnings, 0 errors; checkpoints: 0 new")


def test_engine_step_message_says_why_the_split_was_skipped(project, tmp_path: Path):
    cfg = _with_allocation(project, tmp_path, targets=False)
    _covered_derive(cfg)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and step.message.endswith("; split: no targets file; band record: 1 new of 1; checkpoints: 0 new"), step.message


def test_engine_step_runs_the_score_recheck_then_the_split_then_the_split_recheck(project, tmp_path: Path, monkeypatch):
    from financial_data_collector import check as check_mod
    from financial_data_collector.derive import split
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    order = []
    real_check, real_split = check_mod.run_check, split.run
    monkeypatch.setattr(check_mod, "run_check",
                        lambda *a, **k: (order.append(("check", tuple(k["only"]))), real_check(*a, **k))[1])
    monkeypatch.setattr(split, "run", lambda *a, **k: (order.append("split"), real_split(*a, **k))[1])
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert order == [("check", ("scores",)), "split", ("check", ("split",))], order
    assert step.message.endswith("; split: 0 new, 0 replaced, 0 spent (notes: brokerage: no cash row); "
                                 "band record: 1 new of 1; split checks: 0 holds, 0 warnings, 0 errors; checkpoints: 0 new"), step.message
    assert len(step.message.splitlines()) == 1


def test_every_engine_check_name_is_rerun_by_the_engine_step(project, tmp_path: Path, monkeypatch):
    from financial_data_collector import check as check_mod
    from financial_data_collector.models import ENGINE_CHECK_NAMES
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    ran = []
    real_check = check_mod.run_check
    monkeypatch.setattr(check_mod, "run_check", lambda *a, **k: (ran.extend(k["only"]), real_check(*a, **k))[1])
    sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"])
    assert sorted(ran) == sorted(ENGINE_CHECK_NAMES), ran


def test_engine_step_skips_the_split_when_the_score_recheck_fails(project, tmp_path: Path, monkeypatch):
    from financial_data_collector import check as check_mod
    from financial_data_collector.derive import split
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    _brokerage_cash(cfg, "2026-02-27", 500.0)
    real_check = check_mod.run_check

    def fake(*a, **k):
        if list(k["only"]) == ["scores"]:
            return check_mod.CheckReport(run_id="x", holds=0, warns=0, errors=["scores: ValueError: boom"])
        return real_check(*a, **k)

    monkeypatch.setattr(check_mod, "run_check", fake)
    monkeypatch.setattr(split, "run", lambda *a, **k: pytest.fail("the split ran after a failed re-check"))
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and step.message.endswith("checks: 0 holds, 0 warnings, 1 errors; split: score re-check failed; checkpoints: 0 new"), step.message
    assert _proposals(cfg) == []


def test_engine_step_rechecks_what_the_split_wrote_and_reports_the_hold(project, tmp_path: Path, monkeypatch):
    from financial_data_collector.derive import split
    from financial_data_collector.models import AllocationProposal, SplitLine
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    real_split = split.run

    def bad(store, cfg, **k):       # the split wrote a line to a name the targets file has no entry for
        src = ({"kind": "derived", "label": "cash_balances", "date": "2026-02-27", "ref": "c"},)
        store.write_proposal(AllocationProposal("brokerage", "2026-02-27", 100.0, 100, 0.0,
                                                (SplitLine("ZZZ", 100, 1.0, "usual", 1.0, ()),), (src,), (), src),
                             created_at="2026-03-01T12:00:00Z", checked_at=None, replaces=None)
        return real_split(store, cfg, **k)

    monkeypatch.setattr(split, "run", bad)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.message.endswith("; split checks: 1 holds, 0 warnings, 0 errors; checkpoints: 0 new"), step.message
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert s.query("SELECT status FROM allocation_proposals")[0][0] == "held"
    finally:
        s.close()


def test_engine_step_rechecks_even_when_the_split_raises(project, tmp_path: Path, monkeypatch):
    from financial_data_collector import check as check_mod
    from financial_data_collector.derive import split
    from financial_data_collector.models import AllocationProposal, SplitLine
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    order = []
    real_check = check_mod.run_check
    monkeypatch.setattr(check_mod, "run_check",
                        lambda *a, **k: (order.append(("check", tuple(k["only"]))), real_check(*a, **k))[1])

    def broken(store, cfg, **k):    # wrote a bad proposal, then failed
        order.append("split")
        src = ({"kind": "derived", "label": "cash_balances", "date": "2026-02-27", "ref": "c"},)
        store.write_proposal(AllocationProposal("brokerage", "2026-02-27", 100.0, 100, 0.0,
                                                (SplitLine("ZZZ", 100, 1.0, "usual", 1.0, ()),), (src,), (), src),
                             created_at="2026-03-01T12:00:00Z", checked_at=None, replaces=None)
        raise RuntimeError("boom")

    monkeypatch.setattr(split, "run", broken)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert order == [("check", ("scores",)), "split", ("check", ("split",))], order
    assert step.status == "error", step.message
    assert step.message.startswith("1 symbols, ") and "; checks: 0 holds, 0 warnings, 0 errors" in step.message
    assert ("; split: RuntimeError: boom; band record: not recorded (split failed); "
            "split checks: 1 holds, 0 warnings, 0 errors") in step.message, step.message
    assert step.message.count("band record") == 1   # a split that raised: its band tables are not recorded, and said so
    assert len(step.message.splitlines()) == 1
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert s.query("SELECT status FROM allocation_proposals")[0][0] == "held"      # what it wrote is held
        assert s.query("SELECT COUNT(*) FROM band_history_raw")[0][0] == 0             # and no band day was written
    finally:
        s.close()


JOURNAL_LINE = {"date": "2026-01-15", "ticker": "AAPL", "band": "cheap", "close": 100.0, "call": "pass",
                "reason": "MY OWN WORDS", "moat": 2, "predictability": 3, "seen_summary": False}


def _with_scoreboard(cfg, tmp_path: Path, extra: str = 'benchmark = "SPY"\n'):
    """The project with an invented investing folder holding a picks journal (one call, one bad line) and a
    [scoreboard] table."""
    content = tmp_path / "content"
    (content / "journal").mkdir(parents=True)
    (content / "journal" / "picks.jsonl").write_text(json.dumps(JOURNAL_LINE) + "\n{bad\n", encoding="utf-8")
    cfg_path = cfg.root / "config.toml"
    cfg_path.write_text(cfg_path.read_text(encoding="utf-8").replace(
        "[sources.snaptrade]", f'[scoreboard]\n{extra}\n[sources.investing]\ncontent_dir = "{content.as_posix()}"\n\n'
                               "[sources.snaptrade]", 1), encoding="utf-8")
    return C.load_config(cfg.root)


def test_engine_step_reports_picks_before_the_checks(project, tmp_path: Path):
    cfg = _with_scoreboard(project, tmp_path)
    _covered_derive(cfg)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok", step.message
    assert "; picks: 0 of 1 scored, 1 problems; " in step.message                      # no SPY prices: no_prices
    assert step.message.index("; picks: ") < step.message.index("; checks: ")
    assert step.message.endswith("; checks: 0 holds, 0 warnings, 0 errors; split: no targets file; "
                                 "band record: 1 new of 1; checkpoints: 0 new"), step.message
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert [tuple(r) for r in s.query("SELECT line_no, horizon_months, status FROM pick_outcomes")] == \
               [(1, 6, "no_prices"), (1, 12, "no_prices")]
        assert s.query("SELECT line_no FROM pick_problems")[0][0] == 2
    finally:
        s.close()


def test_engine_step_reports_the_scoreboard_after_the_picks(project, tmp_path: Path):
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path, 'go_live = "2026-02-02"\nbenchmark = "AAA"\n')
    _covered_derive(cfg)                     # AAA's 30 weekday closes end 2026-02-27: 20 of them from go-live
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok", step.message
    assert "; picks: 0 of 1 scored, 1 problems; scoreboard: 20 days, 1 lines; figures: no tracking folder; news log: 0 new; checks: " in step.message, step.message
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert tuple(s.query("SELECT line, since, last_date, value, shadow_value FROM scoreboard_lines")[0]) == \
               ("picks", "2026-02-02", "2026-02-27", 0.0, 0.0)
    finally:
        s.close()


def test_engine_step_says_why_the_scoreboard_was_skipped(project, tmp_path: Path):
    cfg = _with_scoreboard(project, tmp_path, 'go_live = "2026-02-02"\nbenchmark = "AAA"\n')
    _covered_derive(cfg)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert "; scoreboard: no brokerage in [allocation.accounts]; figures: no tracking folder; news log: 0 new; checks: " in step.message, step.message


def test_engine_step_says_a_scoreboard_failure_after_the_split(project, tmp_path: Path, monkeypatch):
    from financial_data_collector.derive import scoreboard
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path, 'go_live = "2026-02-02"\nbenchmark = "AAA"\n')
    _covered_derive(cfg)

    def broken(store, cfg):
        raise ValueError("no luck")

    monkeypatch.setattr(scoreboard, "run", broken)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "error" and "; picks: 0 of 1 scored, 1 problems; scoreboard: ValueError: no luck; figures: no tracking folder; news log: 0 new; checks: " \
        in step.message, step.message
    assert "; split checks: 0 holds, 0 warnings, 0 errors; checkpoints: 0 new | " in step.message


def test_engine_step_says_when_the_scoreboards_go_live_moved(project, tmp_path: Path):
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path, 'go_live = "2026-02-02"\nbenchmark = "AAA"\n')
    _covered_derive(cfg)
    s = Store.open(cfg.db_path, migrate=False)
    try:
        s.scoreboard_first_go_live("2026-01-05")       # a first build made with another date
    finally:
        s.close()
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok", step.message
    assert "; scoreboard: 20 days, 1 lines, go_live moved since its first build; figures: no tracking folder; news log: 0 new; checks: " in step.message, step.message


def test_the_scoreboard_benchmark_is_collected_like_a_benchmark(project, tmp_path: Path):
    cfg = _with_scoreboard(project, tmp_path, 'benchmark = "VFIAX"\n')
    s = Store.open(cfg.db_path)
    try:
        universe = sync._universe(s, cfg)
        assert "VFIAX" in universe and "AAPL" in universe                       # the journal's ticker joins too
        assert s.query("SELECT benchmark FROM securities WHERE symbol = 'VFIAX'")[0][0] == 1
        assert s.query("SELECT benchmark FROM securities WHERE symbol = 'SPY'")[0][0] == 1   # [benchmarks] kept
    finally:
        s.close()


def test_engine_step_says_a_picks_failure_and_still_runs_the_split(project, tmp_path: Path, monkeypatch):
    from financial_data_collector import check as check_mod
    from financial_data_collector.derive import outcomes, split
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)
    order = []
    real_check, real_split = check_mod.run_check, split.run
    monkeypatch.setattr(check_mod, "run_check",
                        lambda *a, **k: (order.append(("check", tuple(k["only"]))), real_check(*a, **k))[1])
    monkeypatch.setattr(split, "run", lambda *a, **k: (order.append("split"), real_split(*a, **k))[1])

    def broken(store, cfg):
        raise RuntimeError("journal\nboom")

    monkeypatch.setattr(outcomes, "run", broken)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert order == [("check", ("scores",)), "split", ("check", ("split",))], order
    assert step.status == "error", step.message
    assert "; picks: RuntimeError: journal boom; scoreboard: no [scoreboard] go_live; figures: no tracking folder; news log: 0 new; checks: " in step.message, \
        step.message                                                # the scoreboard still ran
    assert "; split: 0 new, 0 replaced, 0 spent" in step.message and "split checks: 0 holds" in step.message
    assert len(step.message.splitlines()) == 1
    assert step.message.split("split checks: ", 1)[1].count(" | ") >= 1                # then the traceback's tail


def _with_ledgers(content: Path) -> None:
    """Three invented ledgers under the content folder's tracking/: AAPL (two figures, one watch entry) and KO, whose
    metric list cannot be read, both past his call (the journal's line on AAPL, and one added here on KO); and JNJ,
    which has no call and so is not read."""
    aapl, ko, jnj = content / "tracking" / "AAPL", content / "tracking" / "KO", content / "tracking" / "JNJ"
    aapl.mkdir(parents=True)
    ko.mkdir()
    jnj.mkdir()
    (jnj / "metrics.json").write_text("{not json either", encoding="utf-8")
    with (content / "journal" / "picks.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({**JOURNAL_LINE, "ticker": "KO"}) + "\n")
    (aapl / "metrics.json").write_text(json.dumps({
        "version": 1, "ticker": "AAPL", "status": "active", "confirmed": False,
        "metrics": [{"id": "units", "label": "Units sold", "kind": "metric", "unit": "millions", "definition": "x"}],
        "watch": [{"falsifier": 1, "metric": "units", "basis": "level", "comparison": "<", "threshold": 100,
                   "quarters": 2}]}), encoding="utf-8")
    (aapl / "figures.csv").write_text(
        "id,period_end,period,metric,kind,value,low,high,unit,source,checked,supersedes\n"
        "1,2026-06-30,Q2 FY2026,units,metric,120,,,millions,0000000000-26-000001 EX-99.1,2026-11-01,\n"
        "2,2026-09-30,Q3 FY2026,units,metric,95,,,millions,0000000000-26-000002 EX-99.1,2026-11-01,\n",
        encoding="utf-8")
    (ko / "metrics.json").write_text("{not json", encoding="utf-8")


def test_engine_step_reports_the_figures_after_the_scoreboard(project, tmp_path: Path):
    cfg = _with_scoreboard(project, tmp_path)
    _with_ledgers(cfg.investing_dir)
    _covered_derive(cfg)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok", step.message                       # a ledger that cannot be read is not an error
    assert "; scoreboard: no [scoreboard] go_live; figures: 2 rows, 1 watch, 1 problems, 1 before his call; " \
           "news log: 0 new; checks: " in step.message, step.message   # JNJ: no call, so not read, and said
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert tuple(s.query("SELECT symbol, latest_period, latest_value, distance, beyond, status "
                             "FROM falsifier_watch")[0]) == ("AAPL", "Q3 FY2026", 95.0, -5.0, 1, "ok")
        assert [tuple(r) for r in s.query("SELECT symbol, problem FROM ledger_problems")] == \
               [("KO", "metrics.json: not JSON")]
        c = s.counts()
        assert (c["company_figures_raw"], c["falsifier_watch_raw"], c["ledger_problems_raw"]) == (2, 1, 1)
    finally:
        s.close()


def test_engine_step_says_a_figures_failure_and_still_runs_the_split(project, tmp_path: Path, monkeypatch):
    from financial_data_collector.derive import figures
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)

    def broken(store, cfg, **_):
        raise OSError("disk\ngone")

    monkeypatch.setattr(figures, "run", broken)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "error", step.message
    assert "; picks: 0 of 1 scored, 1 problems; scoreboard: no [scoreboard] go_live; figures: OSError: disk gone; " \
           "news log: 0 new; checks: " in step.message, step.message                 # the picks and the scoreboard still ran
    assert "; split: 0 new, 0 replaced, 0 spent" in step.message and "split checks: 0 holds" in step.message
    assert len(step.message.splitlines()) == 1


def _with_news(cfg) -> None:
    """An invented 8-K, feed headline and wire story for VOO, the one name the sample brokerage holds, and a wire
    story for a name nobody tracks."""
    s = Store.open(cfg.db_path)
    from financial_data_collector.models import CurrentReport, Headline
    s.set_security_cik("VOO", "0000000007", None)
    s.write_current_reports([CurrentReport("0000000007", "0000000007-26-000001", "8-K", "2026-02-20", ("8.01",))])
    s.write_headlines([Headline("VOO", "2026-02-24", "A sample fund changes its fee", "reuters.com",
                                "https://www.example.com/fee", None, "2026-02-25")], "2026-02-25T00:00:00Z")
    s.news_upsert([(1, "2026-02-26T15:00:00Z", "2026-02-26T15:00:00Z", "A sample fund in the news", "", "benzinga",
                    "https://www.example.com/wire/1", '["VOO"]', ""),
                   (2, "2026-02-26T16:00:00Z", "2026-02-26T16:00:00Z", "A name nobody tracks", "", "benzinga",
                    "https://www.example.com/wire/2", '["ZZZZ"]', "")])
    s.close()


def test_engine_step_keeps_the_news_log_after_the_figures(project, tmp_path: Path):
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    _brokerage_cash(cfg, "2026-02-27", 500.0)
    _with_news(cfg)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok", step.message
    assert "; figures: no tracking folder; news log: 3 new; checks: " in step.message, step.message
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert [tuple(r) for r in s.query("SELECT symbol, date, tier, kind, first_seen FROM news_log ORDER BY date")] \
               == [("VOO", "2026-02-20", "primary", "filing", "2026-03-01T12:00:00Z"),
                   ("VOO", "2026-02-24", "tier1", "news", "2026-03-01T12:00:00Z"),
                   ("VOO", "2026-02-26", "tier2", "news", "2026-03-01T12:00:00Z")]
    finally:
        s.close()
    (step,) = sync.run_sync(cfg, now=NOW + timedelta(days=1), sleep=lambda s: None, only=["engine"]).steps
    assert "; news log: 0 new; checks: " in step.message, step.message            # a record: the rows stand
    assert _counts(cfg)["news_log_raw"] == 3


def test_engine_step_says_a_news_log_failure_and_still_runs_the_split(project, tmp_path: Path, monkeypatch):
    from financial_data_collector.derive import news_log
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)

    def broken(store, cfg, *, now):
        raise OSError("disk\ngone")

    monkeypatch.setattr(news_log, "run", broken)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "error", step.message
    assert "; picks: 0 of 1 scored, 1 problems; scoreboard: no [scoreboard] go_live; figures: no tracking folder; " \
           "news log: OSError: disk gone; checks: " in step.message, step.message    # the other records still ran
    assert "; split: 0 new, 0 replaced, 0 spent" in step.message and "split checks: 0 holds" in step.message
    assert "band record: " in step.message and len(step.message.splitlines()) == 1


def test_the_derive_step_publishes_the_exposure_figures_and_the_trading_days(project, fixtures: Path):
    """Mr. Buffett's panel and the price contract claude-os reads are published by `derive`, not by the engine
    step: no figure here reads a valuation score, and the panel must light up on a sync whose scores were held."""
    rep = sync.run_sync(project, fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [], sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["derive"].status == "ok" and "trading days" in by["derive"].message
    s = Store.open(project.db_path, migrate=False)
    try:
        assert s.query("SELECT COUNT(*) FROM trading_days")[0][0] > 0
        # No [allocation.accounts] in this project, so there is no Fidelity account to measure and no figure is
        # written - said in the step's own message rather than as five empty meters.
        assert s.query("SELECT COUNT(*) FROM exposure_figures")[0][0] == 0
        assert "no Fidelity account" in by["derive"].message
    finally:
        s.close()


def _checkpoints(cfg) -> list[dict]:
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return [dict(r) for r in s.query("SELECT * FROM checkpoints ORDER BY event_date, symbol, event")]
    finally:
        s.close()


def _call(cfg, tmp_path: Path, day: str, ticker: str) -> None:
    (tmp_path / "content" / "journal" / "picks.jsonl").write_text(
        json.dumps({**JOURNAL_LINE, "date": day, "ticker": ticker}) + "\n", encoding="utf-8")


def test_engine_step_keeps_the_checkpoints_last(project, tmp_path: Path):
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)
    _brokerage_cash(cfg, "2026-02-27", 500.0)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok", step.message
    # the first run: the day checkpoints began is recorded, and the journal's call of January gets no row
    assert step.message.endswith("; band record: 1 new of 1; split checks: 0 holds, 0 warnings, 0 errors; "
                                 "checkpoints: 0 new"), step.message
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert [tuple(r) for r in s.query("SELECT * FROM checkpoint_start")] == [("2026-03-01", "2026-03-01T12:00:00Z")]
    finally:
        s.close()
    assert _checkpoints(cfg) == []
    _call(cfg, tmp_path, "2026-03-01", "AAA")
    (step,) = sync.run_sync(cfg, now=NOW + timedelta(hours=3), sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and step.message.endswith("; checkpoints: 1 new"), step.message
    (row,) = _checkpoints(cfg)
    assert (row["symbol"], row["event"], row["event_date"], row["seen_at"], row["close"], row["close_date"]) == \
           ("AAA", "call", "2026-03-01", "2026-03-01T15:00:00Z", 100.0, "2026-02-27")
    (step,) = sync.run_sync(cfg, now=NOW + timedelta(days=1), sleep=lambda s: None, only=["engine"]).steps
    assert step.message.endswith("; checkpoints: 0 new"), step.message           # a record: the row stands
    assert _checkpoints(cfg) == [row]


def test_engine_step_says_a_checkpoint_waiting_on_a_ledger(project, tmp_path: Path):
    """A name whose ledger cannot be read this run gets no checkpoint yet (it would keep no tracked figures, for
    good): the step says how many events wait, and writes them once the ledger reads."""
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)
    _brokerage_cash(cfg, "2026-02-27", 500.0)
    sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"])
    _call(cfg, tmp_path, "2026-03-01", "AAA")
    folder = cfg.investing_dir / "tracking" / "AAA"
    folder.mkdir(parents=True)
    (folder / "metrics.json").write_text("{not json", encoding="utf-8")
    (step,) = sync.run_sync(cfg, now=NOW + timedelta(hours=3), sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and "; figures: 0 rows, 0 watch, 1 problems; " in step.message, step.message
    assert step.message.endswith("; checkpoints: 0 new, 1 waiting on a ledger"), step.message
    assert _checkpoints(cfg) == []
    (folder / "metrics.json").write_text(json.dumps({"version": 1, "ticker": "AAA", "status": "active",
                                                     "confirmed": True, "metrics": [], "watch": []}), encoding="utf-8")
    (step,) = sync.run_sync(cfg, now=NOW + timedelta(hours=6), sleep=lambda s: None, only=["engine"]).steps
    assert step.message.endswith("; checkpoints: 1 new"), step.message
    assert [(r["symbol"], r["event"], r["seen_at"]) for r in _checkpoints(cfg)] == [
        ("AAA", "call", "2026-03-01T18:00:00Z")]


def test_a_checkpoint_reads_the_band_day_its_own_step_recorded(project, tmp_path: Path):
    """Why the checkpoints run after the band record: the first engine step to score a day is the one that records
    its band, and a checkpoint written before that in the same step would keep no band for good."""
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)                                    # AAA's newest final close is 2026-02-27
    _brokerage_cash(cfg, "2026-02-27", 500.0)
    s = Store.open(cfg.db_path)
    s.checkpoint_first_day("2026-02-01", "2026-02-01T12:00:00Z")       # checkpoints began a month before this sync
    assert s.query("SELECT COUNT(*) FROM band_history")[0][0] == 0     # and no band day is recorded yet
    s.close()
    _call(cfg, tmp_path, "2026-02-27", "AAA")
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and step.message.endswith("; checkpoints: 1 new"), step.message
    (row,) = _checkpoints(cfg)
    s = Store.open(cfg.db_path, migrate=False)
    try:
        (band,) = [dict(r) for r in s.query("SELECT band, measures FROM band_history WHERE symbol = 'AAA'")]
    finally:
        s.close()
    assert band["band"] is not None and json.loads(band["measures"])
    assert (row["event_date"], row["close_date"], row["band"]) == ("2026-02-27", "2026-02-27", band["band"])
    assert json.loads(row["measures"]) == json.loads(band["measures"])


def test_engine_step_says_a_checkpoints_failure_and_stops_nothing(project, tmp_path: Path, monkeypatch):
    from financial_data_collector.derive import checkpoints
    cfg = _with_allocation(project, tmp_path)
    _covered_derive(cfg)
    _brokerage_cash(cfg, "2026-02-27", 500.0)

    def broken(store, cfg, *, now):
        raise OSError("disk\ngone")

    monkeypatch.setattr(checkpoints, "run", broken)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "error", step.message
    assert "; news log: 0 new; checks: 0 holds, 0 warnings, 0 errors; split: 1 new, 0 replaced, 0 spent; " \
           "band record: 1 new of 1; split checks: 0 holds, 0 warnings, 0 errors; checkpoints: OSError: disk gone | " \
           in step.message, step.message                    # everything before it ran, and it is named
    assert len(step.message.splitlines()) == 1 and _proposals(cfg) != []


def test_engine_step_keeps_the_checkpoints_when_the_split_did_not_run(project, tmp_path: Path, monkeypatch):
    from financial_data_collector import check as check_mod
    cfg = _with_scoreboard(_with_allocation(project, tmp_path), tmp_path)
    _covered_derive(cfg)
    _call(cfg, tmp_path, "2026-03-01", "AAA")
    real_check = check_mod.run_check

    def fake(*a, **k):                                      # the score re-check fails: no split, no band record
        if list(k["only"]) == ["scores"]:
            return check_mod.CheckReport(run_id="x", holds=0, warns=0, errors=["scores: ValueError: boom"])
        return real_check(*a, **k)

    monkeypatch.setattr(check_mod, "run_check", fake)
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "ok" and step.message.endswith("; split: score re-check failed; checkpoints: 1 new"), \
        step.message
    (row,) = _checkpoints(cfg)                              # the event is kept the first time it is seen,
    assert (row["event"], row["close"], row["band"], row["measures"]) == ("call", 100.0, None, None)   # with no band
    s = Store.open(cfg.db_path)                             # the engine's own gate shut: nothing of the step runs
    s.log_run("r2", "derive", "ok", 0, "", "2026-03-01T11:40:00Z", "2026-03-01T11:41:00Z", "manual")
    s.close()
    _call(cfg, tmp_path, "2026-03-02", "AAA")
    (step,) = sync.run_sync(cfg, now=NOW + timedelta(days=1), sleep=lambda s: None, only=["engine"]).steps
    assert step.status == "skipped" and "checkpoints" not in step.message and _checkpoints(cfg) == [row]


def test_the_derive_step_publishes_the_speculation_names_whatever_the_engine_gate(project, fixtures: Path, tmp_path: Path):
    """The speculation section's names reach speculation_members_raw in `derive`, which always runs, so a closed engine
    gate (no split) never leaves them stale (final review of the speculation section, 2026-11-22)."""
    import dataclasses
    from financial_data_collector.config import AllocationSettings
    targets = tmp_path / "sizing-targets.json"
    targets.write_text(json.dumps({"brokerage": [], "speculation": {"cap": 4.0, "of": "household", "rationale": "R",
                                   "names": [{"ticker": "DIS"}, {"ticker": "PFE"}]}}), encoding="utf-8")
    cfg = dataclasses.replace(project, allocation=AllocationSettings(targets=targets))
    rep = sync.run_sync(cfg, only=["ingest", "derive"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [],
                        sleep=lambda s: None)
    by = {s.step: s for s in rep.steps}
    assert by["derive"].status == "ok" and "speculation names 2" in by["derive"].message
    s = Store.open(cfg.db_path, migrate=False)
    try:
        assert [tuple(r) for r in s.query("SELECT symbol, cap FROM speculation_members_raw ORDER BY symbol")] == [
            ("DIS", 4.0), ("PFE", 4.0)]
    finally:
        s.close()


# ---- the market step: S&P 500 closes, FRED's history series, Shiller's file; each part on its own ----

FRED_KEY = "abc123secret"
FRED_HISTORY = {"observations": [{"date": "2026-02-01", "value": "4.72"}]}      # the month before NOW
SHILLER_FILE_URL = "https://files.example.com/downloads/ie_data.xls?ver=7"
SHILLER_PAGE = f'<a href="{SHILLER_FILE_URL}">U.S. Stock Markets 1871-Present and CAPE Ratio</a>'.encode()
SHILLER_SHEET = [["Date", "P", "D", "E", "CPI", "Fraction", "CAPE"],
                 [1871.01, 4.44, 0.26, 0.4, 12.46, 1871.04, ""],
                 [1871.02, 4.5, 0.26, 0.4, 12.84, 1871.13, ""]]
CLOSES = [("2026-02-26", 6900.0), ("2026-02-27", 6910.5)]       # NOW is the Sunday after: both are final
WHOLE = [(market_history.INDEX_START, 17.66)] + CLOSES            # a record that begins at the index's first close
MARKET_TABLES = ("market_index_closes", "macro_observations", "shiller_monthly")


class _IndexYf:
    """Stands in for the yfinance module the market step reads the S&P 500 through: hands back `closes` as a
    frame, or raises `error`; keeps the start of every ask."""

    def __init__(self, closes=CLOSES, error: Exception | None = None):
        self.closes, self.error, self.starts = list(closes), error, []

    def Ticker(self, symbol):
        outer = self

        class _Frame:
            def iterrows(self):
                return ((datetime.fromisoformat(day), {"Close": close}) for day, close in outer.closes)

        class _Ticker:
            def history(self, start, **kwargs):
                outer.starts.append((symbol, start))
                if outer.error is not None:
                    raise outer.error
                return _Frame()

        return _Ticker()


def _market_fetch(asked: list | None = None, *, fred: bool = True, shiller: bool = True, data: bytes = b"his file"):
    """FRED and Shiller's page and file; `fred=False` / `shiller=False` makes that source answer HTTP 500."""
    def fetch(url, headers=None):
        if asked is not None:
            asked.append(url)
        if "stlouisfed.org" in url and fred:
            return json.dumps(FRED_HISTORY).encode()
        if url == market_history.SHILLER_URL and shiller:
            return SHILLER_PAGE
        if url == SHILLER_FILE_URL and shiller:
            return data
        raise HttpError(500, url)
    return fetch


@pytest.fixture
def market(project, monkeypatch):
    """The project with a FRED key, and Shiller's sheet read without a real .xls."""
    project.fred_api_key = FRED_KEY
    monkeypatch.setattr(market_history, "xls_rows", lambda data: SHILLER_SHEET)
    return project


def _market(cfg, *, now=NOW, index_yf=None, fetch=None) -> sync.StepResult:
    rep = sync.run_sync(cfg, only=["market"], fetch=fetch or _market_fetch(), now=now,
                        index_yf=index_yf or _IndexYf(), sleep=lambda s: None)
    (step,) = rep.steps
    assert step.step == "market"
    return step


def _market_rows(cfg) -> dict[str, list[tuple]]:
    """Every row of the three source tables, stamps included."""
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return {t: [tuple(r) for r in s.query(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in MARKET_TABLES}
    finally:
        s.close()


def _shiller_files(cfg) -> list[tuple]:
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return [tuple(r) for r in s.query(
            "SELECT path, rows, ingested_at FROM ingested_files WHERE kind = 'shiller' ORDER BY ingested_at")]
    finally:
        s.close()


def test_market_step_in_order():
    assert sync.STEPS.index("market") == sync.STEPS.index("macro") + 1
    assert "market" in sync.NETWORK_STEPS and sync.STALE_HOURS["market"] == 48


def test_a_skipped_market_step_leaves_the_exit_code_to_the_other_network_steps():
    down = sync.SyncReport("r", [sync.StepResult("prices", "error"), sync.StepResult("market", "skipped")])
    assert down.exit_code == 1
    assert sync.SyncReport("r", [sync.StepResult("prices", "ok"), sync.StepResult("market", "error")]).exit_code == 0
    assert sync.SyncReport("r", [sync.StepResult("market", "error")]).exit_code == 1       # it is a network step


def test_market_step_writes_the_three_feeds(market):
    yf, asked = _IndexYf(), []
    step = _market(market, index_yf=yf, fetch=_market_fetch(asked))
    assert step.status == "ok" and step.rows == 2 + 4 + 2
    assert step.message == ("S&P 500: 2 closes new or revised; rates: 4 observations new or revised; "
                            "Shiller: 2 months new or revised")
    assert yf.starts == [("^GSPC", "1927-12-30")]                             # nothing stored: the whole record
    fred = [u for u in asked if "stlouisfed.org" in u]
    assert [u.split("series_id=")[1].split("&")[0] for u in fred] == list(market_history.HISTORY_SERIES)
    assert all(u.endswith("observation_start=1919-01-01") for u in fred)
    rows = _market_rows(market)
    stamp = "2026-03-01T12:00:00Z"
    assert rows["market_index_closes"] == [("^GSPC", day, close, stamp) for day, close in CLOSES]
    assert rows["macro_observations"] == [(s, "2026-02-01", 4.72, stamp) for s in sorted(market_history.HISTORY_SERIES)]
    assert [r[:2] for r in rows["shiller_monthly"]] == [("1871-01", 4.44), ("1871-02", 4.5)]
    assert _shiller_files(market) == [(market_history.SHILLER_URL, 2, stamp)]


def test_market_step_run_again_changes_no_row(market):
    _market(market, index_yf=_IndexYf(WHOLE))
    before = _market_rows(market)
    yf, asked = _IndexYf(WHOLE), []
    later = NOW + timedelta(days=1)
    step = _market(market, now=later, index_yf=yf, fetch=_market_fetch(asked))
    assert step.status == "ok" and step.rows == 0
    assert _market_rows(market) == before                                     # the stamps stay: nothing changed
    assert yf.starts == [("^GSPC", "2026-01-31")]                             # 30 days before the run's day
    assert all(u.endswith("observation_start=2025-01-26") for u in asked) and len(asked) == 4   # 400 days; no Shiller
    assert step.message.endswith("Shiller: not due (read 2026-03-01)")


def test_market_step_reaches_back_to_where_its_record_stops(market):
    # R35: no fetch for longer than the refresh windows (30 days of closes, 400 of FRED). Each feed starts at its
    # newest stored row, so the stretch between is read: a start 30 days back would leave a hole for good, since
    # the whole record is only asked again when its FIRST close is missing.
    _market(market, index_yf=_IndexYf(WHOLE))                # the newest close 2026-02-27, observation 2026-02-01
    late = WHOLE + [("2026-05-04", 7000.0), ("2027-07-09", 7400.0)]           # one inside the gap, one in the window
    yf, asked = _IndexYf(late), []
    step = _market(market, now=NOW + timedelta(days=500), index_yf=yf, fetch=_market_fetch(asked))
    assert yf.starts == [("^GSPC", "2026-02-27")]                             # not 2027-06-14, 30 days before the run
    fred = [u for u in asked if "stlouisfed.org" in u]
    assert len(fred) == 4 and all(u.endswith("observation_start=2026-02-01") for u in fred)   # not 2026-06-09
    assert step.status == "ok" and "S&P 500: 2 closes new or revised" in step.message
    assert [r[1] for r in _market_rows(market)["market_index_closes"]][-3:] == ["2026-02-27", "2026-05-04", "2027-07-09"]


def test_market_step_reads_inbox_file(market):
    (market.inbox / "ie_data.xls").write_bytes(b"dropped by hand")
    asked = []
    step = _market(market, fetch=_market_fetch(asked))
    assert step.status == "ok" and step.rows == 2 + 4 + 2
    assert "Shiller: ie_data.xls read from the inbox, 2 months new or revised" in step.message
    assert not (market.inbox / "ie_data.xls").exists()
    assert (market.processed_dir / "ie_data.xls").read_bytes() == b"dropped by hand"
    assert market_history.SHILLER_URL not in asked                            # a file in the inbox: no fetch
    s = Store.open(market.db_path, migrate=False)
    try:
        assert [m.month for m in s.shiller_rows()] == ["1871-01", "1871-02"]
        assert s.last_file_at("shiller") == "2026-03-01T12:00:00Z"
    finally:
        s.close()
    (path, rows, _at), = _shiller_files(market)
    assert Path(path).name == "ie_data.xls" and rows == 2


def test_market_step_moves_an_inbox_file_it_has_read_before(market):
    (market.inbox / "ie_data.xls").write_bytes(b"dropped by hand")
    _market(market)
    before = _market_rows(market)
    (market.inbox / "ie_data.xls").write_bytes(b"dropped by hand")           # the same file, dropped again
    step = _market(market, now=NOW + timedelta(days=1))
    assert step.status == "ok" and step.rows == 0 and _market_rows(market) == before
    assert "Shiller: ie_data.xls already read (same content)" in step.message
    assert not (market.inbox / "ie_data.xls").exists()                        # out of the way all the same
    again = f"ie_data-{hashlib.sha256(b'dropped by hand').hexdigest()[:8]}.xls"     # the name was taken
    assert sorted(p.name for p in market.processed_dir.glob("ie_data*.xls")) == sorted([again, "ie_data.xls"])
    (market.inbox / "ie_data.xls").write_bytes(b"next month's file")          # the name is taken in processed
    step = _market(market, now=NOW + timedelta(days=2))
    assert "Shiller: ie_data.xls read from the inbox, 0 months new or revised" in step.message
    assert not (market.inbox / "ie_data.xls").exists()
    assert sorted(p.read_bytes() for p in market.processed_dir.glob("ie_data*.xls")) == [
        b"dropped by hand", b"dropped by hand", b"next month's file"]         # an earlier month's copy is not lost
    assert len(_shiller_files(market)) == 2


def test_market_step_leaves_a_file_it_cannot_read_in_the_inbox(market, monkeypatch):
    """A bad drop (an error page saved under his file's name) stays in the inbox and is said on every sync, and it
    does not switch the automatic fetch off: with no dropped file read, the step asks his page as if none were there."""
    def xls_rows(data):
        if data.startswith(b"<html>"):
            raise ValueError("not an .xls workbook")
        return SHILLER_SHEET
    monkeypatch.setattr(market_history, "xls_rows", xls_rows)
    (market.inbox / "ie_data.xls").write_bytes(b"<html>an error page</html>")
    stays = "Shiller: ie_data.xls not read (ValueError: not an .xls workbook); it stays in the inbox"

    def run(days, **kw):
        asked = []
        step = _market(market, now=NOW + timedelta(days=days), fetch=_market_fetch(asked, **kw))
        assert (market.inbox / "ie_data.xls").exists() and not list(market.processed_dir.glob("ie_data*"))
        return step, market_history.SHILLER_URL in asked

    step, fetched = run(0)
    assert fetched and step.status == "ok" and step.rows == 2 + 4 + 2         # his page's file was read instead
    assert step.message.endswith(f"{stays}; Shiller: 2 months new or revised")
    assert _shiller_files(market) == [(market_history.SHILLER_URL, 2, "2026-03-01T12:00:00Z")]
    step, fetched = run(1)                                                    # the fetch's own clock still holds
    assert not fetched and step.message.endswith(f"{stays}; Shiller: not due (read 2026-03-01)")
    step, fetched = run(26)                                                   # and a month on it is asked again
    assert fetched and step.message.endswith(f"{stays}; Shiller: 0 months new or revised")
    step, fetched = run(60, shiller=False)                                    # both lines when the fetch fails too
    assert fetched and stays in step.message and "Shiller file not fetched; drop ie_data.xls into the inbox" in step.message
    assert [m[0] for m in _market_rows(market)["shiller_monthly"]] == ["1871-01", "1871-02"]


def test_market_step_with_only_a_bad_drop_and_no_answer_is_an_error(market, monkeypatch):
    def not_a_workbook(data):
        raise ValueError("not an .xls workbook")
    monkeypatch.setattr(market_history, "xls_rows", not_a_workbook)
    (market.inbox / "ie_data.xls").write_bytes(b"<html>an error page</html>")
    market.fred_api_key = None
    step = _market(market, index_yf=_IndexYf(error=OSError("down")), fetch=_market_fetch(shiller=False))
    assert step.status == "error" and (market.inbox / "ie_data.xls").exists()


def test_market_step_does_not_write_a_dropped_file_that_ends_before_the_stored_months(market, monkeypatch):
    # An older copy of his file: its newest month is before the stored newest, and that month had no dividend yet
    # when the copy was saved. Written, it would empty what he has filled in since.
    _market(market)                                                           # his page's file: 1871-01, 1871-02
    before, noted = _market_rows(market), _shiller_files(market)
    older = [SHILLER_SHEET[0], [1871.01, 4.44, "", "", 12.46, 1871.04, ""]]
    monkeypatch.setattr(market_history, "xls_rows", lambda data: older)
    (market.inbox / "ie_data.xls").write_bytes(b"last year's copy")
    asked = []
    step = _market(market, now=NOW + timedelta(days=1), fetch=_market_fetch(asked))
    assert step.status == "ok" and step.rows == 0
    assert ("Shiller: ie_data.xls not written: it ends 1871-01, before the stored 1871-02 (an older copy); "
            "moved to processed") in step.message
    assert _market_rows(market) == before                                     # 1871-01 keeps its dividend
    assert not (market.inbox / "ie_data.xls").exists()
    assert (market.processed_dir / "ie_data.xls").read_bytes() == b"last year's copy"
    # it is no read: nothing is noted, the 25 days run from the last real one, and his page is asked as ever
    assert _shiller_files(market) == noted and market_history.SHILLER_URL not in asked
    assert step.message.endswith("Shiller: not due (read 2026-03-01)")
    (market.inbox / "ie_data.xls").write_bytes(b"the same old copy, a month on")
    asked.clear()
    step = _market(market, now=NOW + timedelta(days=26), fetch=_market_fetch(asked))
    assert "Shiller: ie_data.xls not written: it ends 1871-01, before the stored 1871-02" in step.message
    assert market_history.SHILLER_URL in asked                                # due: the old copy stood in for nothing
    # ... and here his page's file is that older copy too (a newer one was dropped by hand): the same rule, but
    # this one is a read of his page, so it is noted and the 25 days start again
    assert step.message.endswith(
        "Shiller: his page's file not written: it ends 1871-01, before the stored 1871-02 (an older copy)")
    assert step.status == "ok" and _market_rows(market) == before
    assert _shiller_files(market)[-1] == (market_history.SHILLER_URL, 0, "2026-03-27T12:00:00Z")
    # a copy that ends in the stored newest month is no older one: it is written, a revision of that month included
    same = SHILLER_SHEET[:2] + [[1871.02, 4.51, 0.26, 0.4, 12.84, 1871.13, ""]]
    monkeypatch.setattr(market_history, "xls_rows", lambda data: same)
    (market.inbox / "ie_data.xls").write_bytes(b"this month's, revised")
    step = _market(market, now=NOW + timedelta(days=27))
    assert "Shiller: ie_data.xls read from the inbox, 1 months new or revised" in step.message
    assert [r[:2] for r in _market_rows(market)["shiller_monthly"]] == [("1871-01", 4.44), ("1871-02", 4.51)]


def test_market_step_partial_failure(market):
    _market(market)                                                           # a first good run: rows to keep
    kept = _market_rows(market)
    month = NOW + timedelta(days=26)                                          # Shiller's file is due again
    down = _IndexYf(error=OSError("Yahoo is down"))
    step = _market(market, now=month, index_yf=down, fetch=_market_fetch(shiller=False))
    assert step.status == "ok" and step.rows == 0                             # the rates arrived
    assert "S&P 500 closes failed: OSError: Yahoo is down" in step.message
    assert "Shiller file not fetched; drop ie_data.xls into the inbox" in step.message
    assert "rates: 0 observations new or revised" in step.message
    assert _market_rows(market) == kept
    step = _market(market, now=month, index_yf=down, fetch=_market_fetch(fred=False, shiller=False))
    assert step.status == "error" and step.rows == 0                          # every source failed
    assert "S&P 500 closes failed" in step.message and "rates failed: GS10 (" in step.message
    assert "Shiller file not fetched; drop ie_data.xls into the inbox" in step.message
    assert _market_rows(market) == kept                                       # and the stored rows stay


def test_market_step_keeps_the_series_that_arrived(market):
    def fetch(url, headers=None):
        if "series_id=USREC" in url:
            raise HttpError(500, url)
        return _market_fetch()(url, headers)
    step = _market(market, fetch=fetch)
    assert step.status == "ok" and step.rows == 2 + 3 + 2
    assert "rates: 3 observations new or revised; rates failed: USREC (" in step.message
    assert FRED_KEY not in step.message


def test_market_step_no_fred_key(market):
    market.fred_api_key = None
    asked = []
    step = _market(market, fetch=_market_fetch(asked))
    assert step.status == "ok" and step.rows == 2 + 2                         # the closes and Shiller's months
    assert "FRED_API_KEY not set; rates skipped" in step.message
    assert not [u for u in asked if "stlouisfed.org" in u]
    assert _market_rows(market)["macro_observations"] == []
    step = _market(market, now=NOW + timedelta(days=26), index_yf=_IndexYf(error=OSError("down")),
                   fetch=_market_fetch(shiller=False))
    assert step.status == "error"                                             # nothing that was asked answered


def test_market_step_never_shows_the_fred_key(market):
    def boom(url, headers=None):
        raise RuntimeError(f"connection reset talking to {url}")
    step = _market(market, index_yf=_IndexYf(error=OSError("down")), fetch=boom)
    assert step.status == "error" and FRED_KEY not in step.message and "rates failed" in step.message


def test_market_step_fetches_shillers_file_again_after_25_days(market):
    def run(days, **kw):
        asked = []
        step = _market(market, now=NOW + timedelta(days=days), fetch=_market_fetch(asked, **kw))
        return step, market_history.SHILLER_URL in asked
    for _ in range(2):                                                        # a failed fetch is tried again
        step, fetched = run(0, shiller=False)
        assert fetched and "Shiller file not fetched" in step.message and _shiller_files(market) == []
    step, fetched = run(1)
    assert fetched and "Shiller: 2 months new or revised" in step.message
    step, fetched = run(25)                                                   # 24 days after the read
    assert not fetched and step.message.endswith("Shiller: not due (read 2026-03-02)")
    step, fetched = run(27)                                                   # 26 days after: the same file again
    assert fetched and "Shiller: 0 months new or revised" in step.message
    assert [(rows, at) for _path, rows, at in _shiller_files(market)] == [(0, "2026-03-28T12:00:00Z")]
    step, fetched = run(40)                                                   # the clock moved though no row did
    assert not fetched and step.message.endswith("Shiller: not due (read 2026-03-28)")


def test_market_step_leaves_out_the_unfinished_session(market):
    closes = CLOSES + [("2026-03-02", 6950.0)]
    morning = datetime(2026, 3, 2, 15, 0, tzinfo=timezone.utc)                # Monday 10:00 in New York
    step = _market(market, now=morning, index_yf=_IndexYf(closes))
    assert "S&P 500: 2 closes new or revised" in step.message
    assert [r[1] for r in _market_rows(market)["market_index_closes"]] == ["2026-02-26", "2026-02-27"]
    evening = datetime(2026, 3, 2, 21, 30, tzinfo=timezone.utc)               # 16:30 in New York: the close is final
    step = _market(market, now=evening, index_yf=_IndexYf(closes))
    assert "S&P 500: 1 closes new or revised" in step.message
    assert _market_rows(market)["market_index_closes"][-1] == ("^GSPC", "2026-03-02", 6950.0, "2026-03-02T21:30:00Z")


def test_market_step_an_empty_answer_is_a_failure_unless_the_record_is_fresh(market):
    nothing = _IndexYf(closes=[])
    step = _market(market, index_yf=nothing)                                  # nothing stored, nothing came
    assert step.status == "ok" and "S&P 500 closes failed: no closes came back" in step.message
    _market(market)                                                           # the newest stored close: 2026-02-27
    step = _market(market, now=NOW + timedelta(days=1), index_yf=nothing)     # three days on: a weekend's quiet
    assert "S&P 500: 0 closes new or revised" in step.message and "failed" not in step.message
    step = _market(market, now=NOW + timedelta(days=9), index_yf=nothing)     # eleven days on: Yahoo failed
    assert "S&P 500 closes failed: no closes came back (the newest stored is 2026-02-27)" in step.message
    assert step.status == "ok"                                                # the rates still arrived


def test_market_step_leaves_out_a_close_of_zero_or_less(market):
    # An index never closes at zero: such a close is a bad answer, and every return measured against it would
    # divide by it and stop the whole rebuild. It is not written, and the message names its day.
    closes = [("2026-02-25", 0.0), ("2026-02-26", 6900.0), ("2026-02-27", -1.0)]
    rep = sync.run_sync(market, only=["market", "derive"], fetch=_market_fetch(), now=NOW, index_yf=_IndexYf(closes),
                        sleep=lambda s: None)
    step, derive = rep.steps
    assert step.status == "ok"
    assert step.message.startswith(
        "S&P 500: 1 closes new or revised; 2 closes of zero or less left out (2026-02-25, 2026-02-27); rates: ")
    assert [r[1:3] for r in _market_rows(market)["market_index_closes"]] == [("2026-02-26", 6900.0)]
    assert "market history failed" not in derive.message and "market today 1" in derive.message
    # a close already stored is not replaced by a zero for its day
    step = _market(market, now=NOW + timedelta(days=1), index_yf=_IndexYf([("2026-02-26", 0.0)]))
    assert "S&P 500: 0 closes new or revised; 1 closes of zero or less left out (2026-02-26)" in step.message
    assert [r[1:3] for r in _market_rows(market)["market_index_closes"]] == [("2026-02-26", 6900.0)]
    # more than a few: the first five are named. And with nothing left to keep once the record is old, a failure
    many = [(f"2026-03-{day:02d}", 0.0) for day in range(2, 9)]
    step = _market(market, now=NOW + timedelta(days=9), index_yf=_IndexYf(many))
    assert ("S&P 500 closes failed: no closes came back (the newest stored is 2026-02-26); 7 closes of zero or "
            "less left out (2026-03-02, 2026-03-03, 2026-03-04, 2026-03-05, 2026-03-06, ...)") in step.message


def test_the_market_steps_series_do_not_shorten_the_macro_steps_first_fetch(market):
    _market(market)                                                           # FRED's history series are stored first
    asked = []
    rep = sync.run_sync(market, only=["macro"], fetch=_market_fetch(asked), now=NOW, sleep=lambda s: None)
    asked = [u for u in asked if u.split("series_id=")[1].split("&")[0] in MACRO_SERIES]   # not the exchange rates
    assert rep.steps[0].status == "ok" and len(asked) == 6
    assert all(u.endswith("observation_start=2023-03-01") for u in asked)     # three years, not the 400-day refresh
    asked = []
    sync.run_sync(market, only=["macro"], fetch=_market_fetch(asked), now=NOW, sleep=lambda s: None)
    asked = [u for u in asked if u.split("series_id=")[1].split("&")[0] in MACRO_SERIES]
    assert len(asked) == 6 and all(u.endswith("observation_start=2025-01-25") for u in asked)  # now the refresh


def test_market_step_fetches_the_whole_record_when_the_store_begins_late(market):
    # R22: a record is a true all-time high only against every close since 1927. A store whose closes begin later
    # (filled when the fetch began later, or by a first fetch that came back short) is read from the start again.
    _market(market)                                                           # CLOSES begin 2026-02-26
    yf = _IndexYf(WHOLE)
    step = _market(market, now=NOW + timedelta(days=1), index_yf=yf)
    assert yf.starts == [("^GSPC", "1927-12-30")]                             # not the 30-day refresh
    assert "S&P 500: 1 closes new or revised" in step.message                 # the close of 1927 arrived
    assert _market_rows(market)["market_index_closes"][0][:3] == ("^GSPC", "1927-12-30", 17.66)
    yf = _IndexYf(WHOLE)
    step = _market(market, now=NOW + timedelta(days=2), index_yf=yf)
    assert yf.starts == [("^GSPC", "2026-02-01")]                             # the record is whole: the refresh again
    assert "S&P 500: 0 closes new or revised" in step.message


# ---- the derive step rebuilds the market history tables ----

def _market_today(cfg) -> list[tuple]:
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return [tuple(r) for r in s.query("SELECT symbol, as_of, close, prev_close FROM market_today")]
    finally:
        s.close()


def test_derive_step_rebuilds_the_market_history(market):
    rep = sync.run_sync(market, only=["market", "derive"], fetch=_market_fetch(), now=NOW, index_yf=_IndexYf(),
                        sleep=lambda s: None)
    derive = rep.steps[-1]
    assert derive.step == "derive" and derive.status == "ok"
    assert "market today 1" in derive.message and "history stats 1" in derive.message
    assert "market history failed" not in derive.message
    assert _market_today(market) == [("^GSPC", "2026-02-27", 6910.5, 6900.0)]
    again = sync.run_sync(market, only=["derive"], fetch=_market_fetch(), now=NOW, sleep=lambda s: None).steps[0]
    assert (again.status, again.rows, again.message) == (derive.status, derive.rows, derive.message)


def test_derive_step_without_closes_says_nothing_of_the_market_history(project, fixtures: Path):
    rep = sync.run_sync(project, only=["ingest", "derive"], fetch=_fetch(fixtures), now=NOW, yf=lambda s, d: [],
                        sleep=lambda s: None)
    derive = rep.steps[-1]
    assert derive.status == "ok" and "trading days" in derive.message
    assert not any(said in derive.message for said in ("market today", "history stats", "market history"))


def test_derive_step_survives_market_failure(market, monkeypatch):
    sync.run_sync(market, only=["market", "derive"], fetch=_market_fetch(), now=NOW, index_yf=_IndexYf(),
                  sleep=lambda s: None)
    before = _market_today(market)
    assert before

    def broken(store):
        raise ValueError("fed_turns.csv: not a kind: cut")

    monkeypatch.setattr(sync.market_history_mod, "rebuild", broken)
    later = NOW + timedelta(days=1)
    rep = sync.run_sync(market, only=["market", "derive"], fetch=_market_fetch(), now=later,
                        index_yf=_IndexYf(WHOLE + [("2026-03-02", 6950.0)]), sleep=lambda s: None)
    derive = rep.steps[-1]
    assert derive.status == "ok"                                              # every other derived table was rebuilt
    assert derive.message.endswith("; market history failed: ValueError: fed_turns.csv: not a kind: cut")
    assert "speculation names" in derive.message or "trading days" in derive.message
    assert _market_today(market) == before                                    # the old rows stay


def test_derive_step_cuts_a_long_market_failure(market, monkeypatch):
    # a failure's own text can be long (a row and all its columns): the message keeps its first 300 characters
    def broken(store):
        raise ValueError("history_stats_raw: " + "a row of 15 columns, not 16; " * 40)

    monkeypatch.setattr(sync.market_history_mod, "rebuild", broken)
    derive = sync.run_sync(market, only=["derive"], fetch=_market_fetch(), now=NOW, sleep=lambda s: None).steps[0]
    assert derive.status == "ok"
    said = derive.message.split("; market history failed: ")[1]
    assert len(said) == 300 and said.startswith("ValueError: history_stats_raw: a row of 15 columns, not 16; ")

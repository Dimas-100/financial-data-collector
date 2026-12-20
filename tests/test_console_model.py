"""The console's model: steps, sources, runs and the running state, assembled read-only from a project."""
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector import heartbeat as H
from financial_data_collector import sync
from financial_data_collector.console import model as M
from financial_data_collector.console.schedule import Schedule
from financial_data_collector.store import Store

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def project(tmp_path: Path, fixtures: Path):
    C.init_project(tmp_path)
    (tmp_path / "config.toml").write_text('[sources.snaptrade]\nenabled = true\ndir = "snap"\n')
    (tmp_path / ".env").write_text("SEC_USER_AGENT=Sample Person s@example.com\n")
    shutil.copytree(fixtures / "snaptrade", tmp_path / "snap")
    shutil.copy(fixtures / "Portfolio_Positions_Jan-15-2026.csv", tmp_path / "inbox")
    cfg = C.load_config(tmp_path)
    Store.open(cfg.db_path).close()        # as fdc init does: the database exists and is migrated
    return cfg


def _log(cfg, *rows):
    s = Store.open(cfg.db_path, migrate=False)
    try:
        for r in rows:
            s.log_run(*r)
    finally:
        s.close()


def test_helpers():
    assert M.parse_iso("2026-03-01T11:30:00Z") == datetime(2026, 3, 1, 11, 30, tzinfo=timezone.utc)
    assert M.parse_iso("2026-03-01") == datetime(2026, 3, 1, tzinfo=timezone.utc)
    assert M.parse_iso("") is None and M.parse_iso(None) is None
    assert M.seconds_between("2026-03-01T11:30:00Z", "2026-03-01T11:31:05Z") == 65.0
    assert M.fmt_age(None) == "" and M.fmt_age(0.4) == "<1 h ago" and M.fmt_age(6.0) == "6 h ago"
    assert M.fmt_age(47.9) == "48 h ago" and M.fmt_age(80.0) == "3.3 d ago"
    assert M.fmt_duration(42) == "42 s" and M.fmt_duration(185) == "3 min 05 s" and M.fmt_duration(3725) == "1 h 02 min"
    assert M.local_time("2026-03-01T11:30:00Z", tz=timezone.utc) == "03-01 11:30"
    assert M.local_time("", tz=timezone.utc) == "never" and M.local_time(None) == "never"


def test_overview_fresh_project(project):
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    assert [s.step for s in ov.steps] == list(sync.STEPS)
    assert all(s.status == "never" and not s.stale and s.now == "" for s in ov.steps)
    assert ov.running.state == "idle" and ov.runs == [] and ov.latest_snapshot is None
    assert ov.schedule is None and ov.schedule_reason == ""
    names = [s.name for s in ov.sources]
    assert names == ["inbox files", "broker export folder", "prices", "SEC EDGAR", "watchlist",
                     "research tickers", "-> cockpit feed files"]
    by = {s.name: s for s in ov.sources}
    assert by["inbox files"].state == "1 file waiting" and by["inbox files"].last == "never"
    assert by["broker export folder"].state == "present"
    assert by["prices"].where == "yfinance" and by["prices"].state == "never"
    assert by["SEC EDGAR"].state == "never"
    assert by["watchlist"].state == "missing"
    assert by["research tickers"].state in ("off", "missing")
    assert by["-> cockpit feed files"].state == "off"
    assert ov.universe_size == 0            # nothing ingested yet, no watchlist: nobody to follow


def test_shillers_file_in_the_inbox_is_not_a_file_waiting(project):
    """His file is the market step's to read, not the file router's: the inbox row counts what `ingest` will take."""
    (project.inbox / "ie_data.xls").write_bytes(b"his file")
    by = {s.name: s for s in M.load_overview(project, now=NOW, heartbeat_read=lambda p: None).sources}
    assert by["inbox files"].state == "1 file waiting"                  # the positions export alone
    (project.inbox / "Portfolio_Positions_Jan-15-2026.csv").unlink()
    by = {s.name: s for s in M.load_overview(project, now=NOW, heartbeat_read=lambda p: None).sources}
    assert by["inbox files"].state == "empty"


def test_overview_after_a_sync(project, fixtures: Path, monkeypatch):
    rep = sync.run_sync(project, fetch=lambda url, headers: (_ for _ in ()).throw(Exception("offline")),
                        now=NOW, yf=lambda s, d: [], sleep=lambda s: None, only=["ingest", "derive"], origin="console")
    assert [s.status for s in rep.steps] == ["warning", "ok"]          # the fixture's export is weeks old
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    by = {s.step: s for s in ov.steps}
    assert by["ingest"].status == "warning" and by["ingest"].rows > 0 and by["prices"].status == "never"
    assert ov.latest_snapshot is not None
    assert len(ov.runs) == 1
    run = ov.runs[0]
    assert run.origin == "console" and run.statuses == ("", "warning", "", "", "", "", "", "", "", "", "ok", "", "", "", "", "") and run.errors == 0
    src = {s.name: s for s in ov.sources}
    assert src["inbox files"].state == "empty" and src["inbox files"].last != "never"
    assert "file" in src["broker export folder"].last
    steps = M.load_run_steps(project, run.run_id)
    assert [s.step for s in steps] == ["ingest", "derive"] and steps[0].rows == by["ingest"].rows


def test_stale_steps_and_running_markers(project):
    _log(project,
         ("r1", "prices", "ok", 5, "", "2026-02-20T00:00:00Z", "2026-02-20T00:00:05Z", "scheduled"),
         ("r1", "sec", "ok", 1, "", "2026-02-20T00:00:05Z", "2026-02-20T00:00:06Z", "scheduled"))
    hb = H.Heartbeat("r2", 4242, "console", "2026-03-01T11:58:00Z", "2026-03-01T11:59:50Z", "prices", "3/5",
                     ["connections", "ingest"])
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: hb, alive=lambda pid: True)
    by = {s.step: s for s in ov.steps}
    assert by["prices"].stale and by["prices"].age_hours > 48 and not by["sec"].stale
    assert by["prices"].now == "running" and by["ingest"].now == "done" and by["derive"].now == ""
    assert ov.running.state == "running" and ov.running.elapsed_seconds == 120.0
    gone = M.load_overview(project, now=NOW, heartbeat_read=lambda p: hb, alive=lambda pid: False)
    assert gone.running.state == "stale" and all(s.now == "" for s in gone.steps)


def test_run_summary_marks_absent_steps():
    rows = [
        {"run_id": "a", "step": "prices", "status": "ok", "rows_written": 3, "message": "",
         "started_at": "2026-03-01T10:00:00Z", "finished_at": "2026-03-01T10:00:30Z", "origin": "manual"},
        {"run_id": "b", "step": "ingest", "status": "ok", "rows_written": 1, "message": "",
         "started_at": "2026-03-01T11:00:00Z", "finished_at": "2026-03-01T11:00:01Z", "origin": "scheduled"},
        {"run_id": "b", "step": "prices", "status": "error", "rows_written": 0, "message": "boom",
         "started_at": "2026-03-01T11:00:01Z", "finished_at": "2026-03-01T11:00:02Z", "origin": "scheduled"},
    ]
    runs = M.summarize_runs(rows)
    assert [r.run_id for r in runs] == ["b", "a"]
    assert runs[0].statuses == ("", "ok", "error", "", "", "", "", "", "", "", "", "", "", "", "", "") and runs[0].errors == 1 and runs[0].rows == 1
    assert runs[0].seconds == 2.0 and runs[1].statuses == ("", "", "ok", "", "", "", "", "", "", "", "", "", "", "", "", "")


def test_sources_inbox_missing_and_connections(project):
    shutil.rmtree(project.inbox)
    s = Store.open(project.db_path, migrate=False)
    try:
        s.save_connection("simplefin", "fdc-simplefin", "2026-02-01T00:00:00Z")
        s.mark_connection("simplefin", fetched_at="2026-02-28T00:00:00Z", ok=False, error="HTTP 503")
    finally:
        s.close()
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None,
                         schedule=Schedule("T", "Ready", None, None, None, ("daily 08:30",), None),
                         schedule_reason="")
    by = {s.name: s for s in ov.sources}
    assert by["inbox files"].state == "missing"
    assert by["connection: simplefin"].state == "error: HTTP 503" and by["connection: simplefin"].where == "0 accounts"
    assert ov.schedule.triggers == ("daily 08:30",)


def test_inbox_dotfiles_are_not_waiting(project):
    for p in project.inbox.iterdir():
        if p.is_file():
            p.unlink()
    (project.inbox / ".gitkeep").write_text("")
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    assert {s.name: s.state for s in ov.sources}["inbox files"] == "empty"


def test_overview_never_writes(project):
    """A refresh is a read: a watchlist name is counted in the universe but not written to securities, and the
    store the model opens refuses writes."""
    project.watchlist.write_text("VTI\n", encoding="utf-8")
    before = Store.open(project.db_path, migrate=False).query("SELECT COUNT(*) FROM securities")[0][0]
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    assert ov.universe_size == 1
    s = Store.open(project.db_path, migrate=False)
    try:
        assert s.query("SELECT COUNT(*) FROM securities")[0][0] == before
        assert s.query("SELECT COUNT(*) FROM securities WHERE symbol = 'VTI'")[0][0] == 0
    finally:
        s.close()
    opened = []

    def spy_open(path):
        st = M.Store.open(path, migrate=False)
        opened.append(st)
        return st

    M.load_overview(project, now=NOW, heartbeat_read=lambda p: None, store_open=spy_open)
    assert len(opened) == 1 and opened[0].conn is not None


def test_runs_window_keeps_the_last_days_but_never_fewer_than_the_minimum():
    def run(day: int, hour: int = 8) -> M.RunSummary:
        start = f"2026-02-{day:02d}T{hour:02d}:00:00Z"
        return M.RunSummary(start, "scheduled", start, start, 0.0, ("ok",) * 6, 1, 0)

    recent = [run(28), run(27), run(26), run(25), run(24), run(23), run(22, 13), run(22, 11), run(21), run(20),
              run(19), run(18), run(10), run(1)]
    kept = M.recent_window(recent, NOW, days=7, minimum=5)        # seven runs inside the week: the window rules
    assert [r.started_at[8:10] for r in kept] == ["28", "27", "26", "25", "24", "23", "22"]
    assert [r.started_at[8:10] for r in M.recent_window(recent, NOW, days=1, minimum=10)][:10] == \
        ["28", "27", "26", "25", "24", "23", "22", "22", "21", "20"]
    assert M.recent_window([], NOW) == []
    assert M.RUNS_DAYS == 7 and M.RUNS_MIN == 10


def test_sources_list_parked_symbols_with_their_reason(project):
    s = Store.open(project.db_path, migrate=False)
    try:
        s.upsert_security("PRIVCO", first_seen="2026-01-01")
        s.park("PRIVCO", "no price from any provider, no CIK, not held")
    finally:
        s.close()
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    names = [x.name for x in ov.sources]
    assert "Parked: PRIVCO (no price from any provider, no CIK, not held)" in names


def _check_run(cfg, finished_at, *, error=None, holds=0, warns=0):
    s = Store.open(cfg.db_path, migrate=False)
    try:
        from financial_data_collector.check import Finding

        found = [Finding("recompute", f"H{i}", "pe", "2026-02-01", None, "hold", "m", {}) for i in range(holds)]
        found += [Finding("figures", f"W{i}", "ps", "2026-02-01", None, "warn", "m", {}) for i in range(warns)]
        s.check_record("recompute", [f for f in found if f.check_name == "recompute"], finished_at)
        s.check_record("figures", [f for f in found if f.check_name == "figures"], finished_at)
        s.check_log_run("20260301T060000Z", started_at=finished_at, finished_at=finished_at, derive_run_id=None,
                        checks_run=2, holds=holds, warns=warns, error=error)
    finally:
        s.close()


def test_overview_checker_never_run_then_run(project):
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    assert ov.checker == M.CheckerState(None, 0, 0, False, False)
    _check_run(project, "2026-03-01T06:00:00Z", holds=2, warns=3)
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    assert ov.checker == M.CheckerState(6.0, 2, 3, False, False)


def test_overview_checker_is_stale_after_two_days_and_notes_errors(project):
    _check_run(project, "2026-02-25T06:00:00Z", error="figures: RuntimeError: boom")
    ov = M.load_overview(project, now=NOW, heartbeat_read=lambda p: None)
    assert ov.checker.stale and ov.checker.errored and ov.checker.age_hours == 102.0

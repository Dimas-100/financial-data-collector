"""The `filings` step in a sync: placed after `sec` (it needs CIKs), logs one sync_runs row, is skipped without a SEC
User-Agent or when switched off, and a second run asks SEC for the lists only. Synthetic fixtures, a fake fetch."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector import sync
from financial_data_collector.http import HttpError
from financial_data_collector.store import Store

FIXTURES = Path(__file__).parent / "fixtures"
CIK = "0000000042"
SUBMISSIONS = f"https://data.sec.gov/submissions/CIK{CIK}.json"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
AGENT = "Sample Person s@example.com"
DOCS = ["filr-20260930.htm", "filr-6k.htm", "filr-20260630.htm", "filr-20251231.htm"]


class _Fetch:
    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, url, headers):
        self.calls.append(url)
        answer = self.answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise HttpError(404, url)
        return answer


def _documents() -> dict:
    out = {SUBMISSIONS: (FIXTURES / "sec" / "submissions_FILER.json").read_bytes()}
    for name, accession in zip(DOCS, ["000000004226000040", "000000004226000035", "000000004226000020",
                                      "000000004226000010"]):
        out[f"https://www.sec.gov/Archives/edgar/data/42/{accession}/{name}"] = b"<html>" + name.encode() + b"</html>"
    return out


def _set_filings(root: Path, table: str) -> None:
    """Replace the [filings] table of the generated config.toml (the last one in the file) with `table`."""
    cfg_path = root / "config.toml"
    text = cfg_path.read_text(encoding="utf-8")
    cfg_path.write_text(text[:text.index("[filings]")] + table, encoding="utf-8")


def _cfg(tmp_path: Path, agent: str | None = AGENT, *, filings: str = "") -> C.Config:
    C.init_project(tmp_path)
    (tmp_path / ".env").write_text(f"SEC_USER_AGENT={agent}\n" if agent else "", encoding="utf-8")
    if filings:
        _set_filings(tmp_path, filings)
    cfg = C.load_config(tmp_path)
    s = Store.open(cfg.db_path)
    s.upsert_security("FILR", asset_type="stock", first_seen="2026-01-01")
    s.set_security_cik("FILR", CIK, "Synthetic Filer Co")
    s.upsert_security("VTI", asset_type="etf", first_seen="2026-01-01")
    s.set_security_cik("VTI", "0000000099", "An ETF Trust")                 # a fund is not asked
    s.close()
    return cfg


def _step(report, name="filings"):
    return next(s for s in report.steps if s.step == name)


def test_filings_comes_right_after_sec_and_is_a_network_step():
    assert sync.STEPS[sync.STEPS.index("sec") + 1] == "filings"
    assert "filings" in sync.NETWORK_STEPS and sync.STALE_HOURS["filings"] == 36


def test_sync_runs_filings_and_logs_a_row(tmp_path):
    cfg = _cfg(tmp_path)
    fetch = _Fetch({SUBMISSIONS: _documents()[SUBMISSIONS]})        # every document answers 404: noted as gone
    report = sync.run_sync(cfg, only=["filings"], fetch=fetch, now=NOW, sleep=lambda s: None)
    step = _step(report)
    assert (step.status, step.rows) == ("ok", 4) and step.message == "4 new filings listed, 0 documents fetched"
    store = Store.open(cfg.db_path)
    row = store.conn.execute("SELECT status, rows_written FROM sync_runs WHERE step='filings'").fetchone()
    assert row["status"] == "ok" and row["rows_written"] == 4
    store.close()
    assert fetch.calls[0] == SUBMISSIONS and not any("99" in u and "submissions" in u for u in fetch.calls)


def test_documents_are_written_to_the_filings_folder(tmp_path):
    folder = tmp_path / "saved"
    cfg = _cfg(tmp_path, filings=f'[filings]\ndir = "{folder.as_posix()}"\n')
    report = sync.run_sync(cfg, only=["filings"], fetch=_Fetch(_documents()), now=NOW, sleep=lambda s: None)
    step = _step(report)
    assert step.status == "ok" and step.rows == 8 and step.message == "4 new filings listed, 4 documents fetched"
    assert len(list(folder.glob("*.htm"))) == 4


def test_repeat_sync_changes_nothing_and_asks_for_the_list_only(tmp_path):
    cfg = _cfg(tmp_path, filings=f'[filings]\ndir = "{(tmp_path / "saved").as_posix()}"\n')
    sync.run_sync(cfg, only=["filings"], fetch=_Fetch(_documents()), now=NOW, sleep=lambda s: None)
    again = _Fetch(_documents())
    report = sync.run_sync(cfg, only=["filings"], fetch=again, now=NOW, sleep=lambda s: None)
    step = _step(report)
    assert (step.status, step.rows) == ("ok", 0) and step.message == "0 new filings listed, 0 documents fetched"
    assert again.calls == [SUBMISSIONS]


def test_filings_step_skipped_without_user_agent(tmp_path):
    cfg = _cfg(tmp_path, None)
    fetch = _Fetch({})
    step = _step(sync.run_sync(cfg, only=["filings"], fetch=fetch, now=NOW, sleep=lambda s: None))
    assert step.status == "skipped" and "SEC_USER_AGENT" in step.message and fetch.calls == []


def test_filings_step_switched_off_is_skipped(tmp_path):
    cfg = _cfg(tmp_path, filings="[filings]\nenabled = false\n")
    fetch = _Fetch({})
    step = _step(sync.run_sync(cfg, only=["filings"], fetch=fetch, now=NOW, sleep=lambda s: None))
    assert (step.status, step.rows, step.message) == ("skipped", 0, "filings off") and fetch.calls == []


def test_a_problem_makes_the_step_a_warning_and_never_names_the_agent(tmp_path):
    cfg = _cfg(tmp_path, filings=f'[filings]\ndir = "{(tmp_path / "saved").as_posix()}"\n')
    answers = _documents()
    broken = "https://www.sec.gov/Archives/edgar/data/42/000000004226000040/filr-20260930.htm"
    answers[broken] = HttpError(500, broken)
    step = _step(sync.run_sync(cfg, only=["filings"], fetch=_Fetch(answers), now=NOW, sleep=lambda s: None))
    assert step.status == "warning" and step.rows == 7
    assert step.message.startswith("4 new filings listed, 3 documents fetched; problems: ")
    assert "10-Q 0000000042-26-000040 download" in step.message and AGENT not in step.message


def test_no_company_with_a_cik_is_skipped_not_ok(tmp_path):
    cfg = _cfg(tmp_path)
    store = Store.open(cfg.db_path)
    store.conn.execute("UPDATE securities SET cik = NULL")
    store.conn.commit()
    store.close()
    fetch = _Fetch({})
    step = _step(sync.run_sync(cfg, only=["filings"], fetch=fetch, now=NOW, sleep=lambda s: None))
    assert step.status == "skipped" and "CIK" in step.message and fetch.calls == []


def test_sec_answering_nothing_is_an_error_not_a_warning(tmp_path):
    cfg = _cfg(tmp_path)
    fetch = _Fetch({SUBMISSIONS: HttpError(500, SUBMISSIONS)})
    report = sync.run_sync(cfg, only=["filings"], fetch=fetch, now=NOW, sleep=lambda s: None)
    step = _step(report)
    assert step.status == "error" and step.rows == 0 and "problems: FILR filings list" in step.message
    assert AGENT not in step.message and report.exit_code == 1


def test_a_skipped_filings_step_does_not_make_the_sync_fail():
    skipped = sync.StepResult("filings", "skipped")
    ok = sync.StepResult("sec", "error")
    assert sync.SyncReport("r", [ok, skipped]).exit_code == 1          # only the real network steps count
    assert sync.SyncReport("r", [sync.StepResult("sec", "ok"), skipped]).exit_code == 0
    assert sync.SyncReport("r", [skipped]).exit_code == 0


def test_the_settings_default_and_validation(tmp_path):
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)
    assert cfg.filings.enabled and cfg.filings.dir is not None and cfg.filings.dir.name == "default-filings"
    real = C.default_filings_dir({"LOCALAPPDATA": "C:/Users/x/AppData/Local"})
    assert real == Path("C:/Users/x/AppData/Local") / "financial-data-collector" / "filings"
    for bad, text in (("enabled = 1", "enabled must be true or false"), ("dir = 3", "dir must be a folder"),
                      ("colour = 1", "has no setting colour")):
        _set_filings(tmp_path, "[filings]" + chr(10) + bad + chr(10))
        with pytest.raises(C.ConfigError, match=text):
            C.load_config(tmp_path)


def test_the_message_names_at_most_eight_problems_and_counts_the_rest(tmp_path):
    cfg = _cfg(tmp_path)
    store = Store.open(cfg.db_path)
    answers = {}
    for n in range(12):
        store.upsert_security(f"S{n}", asset_type="stock", first_seen="2026-01-01")
        store.set_security_cik(f"S{n}", f"00000002{n:02d}", f"Co {n}")      # SEC has no list for any: 404 each
    store.conn.execute("UPDATE securities SET cik = NULL WHERE symbol = 'FILR'")
    store.conn.commit()
    store.close()
    step = _step(sync.run_sync(cfg, only=["filings"], fetch=_Fetch(answers), now=NOW, sleep=lambda s: None))
    assert step.message.count("HTTP 404") == 8 and step.message.endswith("; +4 more")

"""`fdc filing <SYMBOL> [<ACCESSION>]`: fetch one name's filings, or one filing, now. A fake fetch stands in for SEC
(patched over `http.fetch`), the pause is replaced, the clock is fixed."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import cli
from financial_data_collector import config as C
from financial_data_collector.http import HttpError
from financial_data_collector.store import Store

FIXTURES = Path(__file__).parent / "fixtures"
CIK = "0000000042"
SUBMISSIONS = f"https://data.sec.gov/submissions/CIK{CIK}.json"
TICKERS = "https://www.sec.gov/files/company_tickers.json"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
AGENT = "Sample Person s@example.com"
ACCESSIONS = ["0000000042-26-000040", "0000000042-26-000035", "0000000042-26-000020", "0000000042-26-000010"]
DOCS = ["filr-20260930.htm", "filr-6k.htm", "filr-20260630.htm", "filr-20251231.htm"]


class _Fetch:
    def __init__(self, answers: dict):
        self.answers, self.calls = answers, []

    def __call__(self, url, headers=None, **_):
        self.calls.append(url)
        answer = self.answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise HttpError(404, url)
        return answer


def _answers(tickers: dict | None = None) -> dict:
    out = {SUBMISSIONS: (FIXTURES / "sec" / "submissions_FILER.json").read_bytes()}
    for name, acc in zip(DOCS, ACCESSIONS):
        out[f"https://www.sec.gov/Archives/edgar/data/42/{acc.replace('-', '')}/{name}"] = b"<html>" + name.encode()
    if tickers is not None:
        out[TICKERS] = json.dumps(tickers).encode()
    return out


@pytest.fixture
def env(tmp_path, monkeypatch):
    C.init_project(tmp_path)
    (tmp_path / ".env").write_text(f"SEC_USER_AGENT={AGENT}\n", encoding="utf-8")
    cfg_path = tmp_path / "config.toml"
    text = cfg_path.read_text(encoding="utf-8")         # [filings] is the last table: point it at this test's folder
    saved = (tmp_path / "saved").as_posix()
    table = "[filings]" + chr(10) + f'dir = "{saved}"' + chr(10)
    cfg_path.write_text(text[:text.index("[filings]")] + table, encoding="utf-8")
    cfg = C.load_config(tmp_path)
    s = Store.open(cfg.db_path)
    s.upsert_security("FILR", asset_type="stock", first_seen="2026-01-01")
    s.set_security_cik("FILR", CIK, "Synthetic Filer Co")
    s.close()
    monkeypatch.setattr(cli, "_sleep", lambda s: None)
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    monkeypatch.setattr(cli.heartbeat, "wait_for_turn", lambda *a, **k: 0.0)

    def use(fetch):
        monkeypatch.setattr(cli.http, "fetch", fetch)
        return fetch

    return tmp_path, cfg, use


def _run(root, *args):
    return cli.main(["--root", str(root), "filing", *args])


def _runs(cfg):
    s = Store.open(cfg.db_path)
    try:
        return [tuple(r) for r in s.conn.execute("SELECT step, status, rows_written, origin FROM sync_runs")]
    finally:
        s.close()


def test_a_name_is_listed_and_its_newest_filings_fetched(env, capsys):
    root, cfg, use = env
    use(_Fetch(_answers()))
    assert _run(root, "FILR") == 0
    assert capsys.readouterr().out.strip() == "FILR: 4 new, 4 fetched"
    assert len(list(cfg.filings.dir.glob("*.htm"))) == 4
    assert _runs(cfg) == [("filing", "ok", 8, "manual")]


def test_at_most_six_documents_a_run(env, capsys, monkeypatch):
    root, cfg, use = env
    answers = _answers()
    use(_Fetch(answers))
    from financial_data_collector.collectors import filings
    seen = {}
    real = filings.collect_filings

    def spy(*a, **k):
        seen["max"] = k.get("max_downloads")
        return real(*a, **k)

    monkeypatch.setattr(filings, "collect_filings", spy)
    assert _run(root, "filr") == 0                    # the symbol is read in any case
    assert seen["max"] == 6


def test_one_accession_downloads_just_that_one(env, capsys):
    root, cfg, use = env
    fetch = use(_Fetch(_answers()))
    assert _run(root, "FILR", ACCESSIONS[2]) == 0
    assert capsys.readouterr().out.strip() == "FILR: 4 new, 1 fetched"
    assert [p.name for p in cfg.filings.dir.glob("*.htm")] == [f"{CIK}-{ACCESSIONS[2]}-filr-20260630.htm"]
    assert sum(u.endswith(".htm") for u in fetch.calls) == 1


def test_an_accession_that_is_not_the_names_is_refused(env, capsys):
    root, cfg, use = env
    use(_Fetch(_answers()))
    assert _run(root, "FILR", "0000000042-26-999999") == 1
    assert capsys.readouterr().out.strip() == "FILR: 0000000042-26-999999 is not one of FILR's filings"
    assert list(cfg.filings.dir.glob("*.htm")) == []
    assert _runs(cfg)[0][1] == "warning"      # the list was read; only the filing asked for was not found


def test_a_symbol_the_sec_does_not_know_is_no_filer(env, capsys):
    root, cfg, use = env
    fetch = use(_Fetch(_answers({"0": {"cik_str": 1, "ticker": "AAPL", "title": "Sample Corp"}})))
    assert _run(root, "NOPE") == 1
    assert capsys.readouterr().out.strip() == "NOPE: no SEC filer on record"
    assert SUBMISSIONS not in fetch.calls
    s = Store.open(cfg.db_path)
    assert s.query("SELECT 1 FROM securities WHERE symbol='NOPE'") == []
    s.close()


def test_a_symbol_with_no_cik_is_looked_up_at_sec(env, capsys):
    root, cfg, use = env
    s = Store.open(cfg.db_path)
    s.upsert_security("NEWC", asset_type="stock", first_seen="2026-01-01")     # on record, no CIK yet
    s.close()
    tickers = {"0": {"cik_str": 42, "ticker": "NEWC", "title": "New Company Inc"},
               "1": {"cik_str": 43, "ticker": "FRESH", "title": "Fresh Inc"}}
    use(_Fetch(_answers(tickers)))
    assert _run(root, "NEWC") == 0
    assert capsys.readouterr().out.strip() == "NEWC: 4 new, 4 fetched"
    s = Store.open(cfg.db_path)
    row = s.query("SELECT cik, sec_name FROM securities WHERE symbol='NEWC'")[0]
    assert (row["cik"], row["sec_name"]) == (CIK, "New Company Inc")
    s.close()
    assert (cfg.db_path.parent / "cache" / "company_tickers.json").is_file()


def test_a_symbol_not_on_record_at_all_is_added_when_sec_has_it(env, capsys):
    root, cfg, use = env
    use(_Fetch(_answers({"0": {"cik_str": 42, "ticker": "FRESH", "title": "Fresh Inc"}})))
    assert _run(root, "FRESH") == 0
    s = Store.open(cfg.db_path)
    row = s.query("SELECT cik, asset_type FROM securities WHERE symbol='FRESH'")[0]
    assert (row["cik"], row["asset_type"]) == (CIK, "stock")
    s.close()


def test_a_download_problem_exits_one_and_names_the_filing(env, capsys):
    root, cfg, use = env
    answers = _answers()
    broken = "https://www.sec.gov/Archives/edgar/data/42/000000004226000040/filr-20260930.htm"
    answers[broken] = HttpError(500, broken)
    use(_Fetch(answers))
    assert _run(root, "FILR") == 1
    out = capsys.readouterr().out
    assert "10-Q 0000000042-26-000040 download" in out and AGENT not in out
    assert _runs(cfg)[0][1] == "warning"


def test_no_user_agent_is_a_config_error(env, capsys):
    root, cfg, use = env
    (root / ".env").write_text("", encoding="utf-8")
    fetch = use(_Fetch(_answers()))
    assert _run(root, "FILR") == 2
    assert "SEC_USER_AGENT" in capsys.readouterr().err and fetch.calls == []


def test_it_waits_for_a_running_sync(env, monkeypatch, capsys):
    root, cfg, use = env
    use(_Fetch(_answers()))
    monkeypatch.setattr(cli.heartbeat, "wait_for_turn", lambda *a, **k: 12.0)
    assert _run(root, "FILR") == 0
    assert "waited 12 s for another sync" in capsys.readouterr().out


def test_every_sec_request_after_the_first_is_paced(env, monkeypatch, capsys):
    root, cfg, use = env
    s = Store.open(cfg.db_path)
    s.upsert_security("NEWC", asset_type="stock", first_seen="2026-01-01")     # no CIK yet: the ticker list is asked first
    s.close()
    tickers = {"0": {"cik_str": 42, "ticker": "NEWC", "title": "New Company Inc"}}
    inner = _Fetch(_answers(tickers))
    events = []

    def fetch(url, headers=None, **k):
        events.append(url.rsplit("/", 1)[-1])
        return inner(url, headers, **k)

    use(fetch)
    monkeypatch.setattr(cli, "_sleep", lambda s: events.append("pause"))
    assert _run(root, "NEWC", ACCESSIONS[2]) == 0
    assert events == ["company_tickers.json", "pause", f"CIK{CIK}.json", "pause", "filr-20260630.htm"]


def test_the_first_request_is_not_preceded_by_a_pause(env, monkeypatch):
    root, cfg, use = env
    events = []
    inner = _Fetch(_answers())

    def fetch(url, headers=None, **k):
        events.append("get")
        return inner(url, headers, **k)

    use(fetch)
    monkeypatch.setattr(cli, "_sleep", lambda s: events.append("pause"))
    assert _run(root, "FILR") == 0
    assert events[0] == "get"


def test_nothing_listed_and_nothing_fetched_is_an_error_and_other_problems_a_warning(env, capsys):
    root, cfg, use = env
    use(_Fetch({SUBMISSIONS: HttpError(500, SUBMISSIONS)}))
    assert _run(root, "FILR") == 1
    assert _runs(cfg)[0][1] == "error"
    use(_Fetch(_answers()))
    assert _run(root, "FILR", "0000000042-26-999999") == 1       # the list was read, only the filing asked for isn't there
    assert _runs(cfg)[1][1] == "warning"


def test_a_listing_problem_does_not_fail_an_accession_that_was_stored(env, capsys):
    root, cfg, use = env
    from financial_data_collector.models import FilingDoc
    s = Store.open(cfg.db_path)
    url = f"https://www.sec.gov/Archives/edgar/data/42/{ACCESSIONS[2].replace('-', '')}/{DOCS[2]}"
    s.upsert_filing_docs([FilingDoc("FILR", CIK, ACCESSIONS[2], "10-Q", "2026-06-30", "2026-07-30", DOCS[2], url)], NOW)
    s.close()
    answers = _answers()
    answers[SUBMISSIONS] = HttpError(503, SUBMISSIONS)
    use(_Fetch(answers))
    assert _run(root, "FILR", ACCESSIONS[2]) == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith("FILR: 0 new, 1 fetched; ") and "FILR filings list" in out
    assert _runs(cfg) == [("filing", "warning", 1, "manual")]


def test_an_accession_not_stored_is_exit_one(env, capsys):
    root, cfg, use = env
    answers = _answers()
    answers[f"https://www.sec.gov/Archives/edgar/data/42/{ACCESSIONS[2].replace('-', '')}/{DOCS[2]}"] = HttpError(
        500, "x")
    use(_Fetch(answers))
    assert _run(root, "FILR", ACCESSIONS[2]) == 1


def test_the_symbol_is_canonicalised(env, capsys):
    root, cfg, use = env
    s = Store.open(cfg.db_path)
    s.upsert_security("BRK.B", asset_type="stock", first_seen="2026-01-01")
    s.set_security_cik("BRK.B", CIK, "Berkshire")
    s.close()
    use(_Fetch(_answers()))
    assert _run(root, "brk-b") == 0
    assert capsys.readouterr().out.strip() == "BRK.B: 4 new, 4 fetched"

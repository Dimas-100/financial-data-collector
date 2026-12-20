"""The filings collector: lists periodic filings from SEC's submissions answer and downloads each primary document
once. Synthetic fixtures, a fake fetch, no network."""
import json
from datetime import date, datetime, timezone
from pathlib import Path

from financial_data_collector.collectors.filings import (
    FORMS, MAX_BYTES, collect_filings, file_name, listed)
from financial_data_collector.http import HttpError
from financial_data_collector.store import Store

FIXTURES = Path(__file__).parent / "fixtures"
FILER = json.loads((FIXTURES / "sec" / "submissions_FILER.json").read_text(encoding="utf-8"))
RECENT = FILER["filings"]["recent"]
CIK = "0000000042"
SUBMISSIONS = f"https://data.sec.gov/submissions/CIK{CIK}.json"
DOC_URL = "https://www.sec.gov/Archives/edgar/data/42/000000004226000040/filr-20260930.htm"
TODAY = date(2026, 12, 5)
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
AGENT = "Sample Person s@example.com"


class _Fetch:
    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        answer = self.answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise HttpError(404, url)
        return answer

    def asked(self, url: str) -> int:
        return sum(1 for u, _ in self.calls if u == url)


def _submissions() -> bytes:
    return (FIXTURES / "sec" / "submissions_FILER.json").read_bytes()


def _run(store, names, folder, fetch, max_downloads=40, sleep=lambda s: None):
    return collect_filings(store, names, folder, fetch=fetch, sleep=sleep, user_agent=AGENT, today=TODAY, now=NOW,
                           max_downloads=max_downloads)


def test_listed_keeps_annual_quarterly_and_foreign_forms_in_window():
    docs = listed("FILR", CIK, RECENT, TODAY)
    assert [d.form for d in docs] == ["10-Q", "6-K", "10-Q", "10-K"]       # no 8-K, no pdf 6-K, no old 10-Q
    assert docs[0].url == "https://www.sec.gov/Archives/edgar/data/42/000000004226000040/filr-20260930.htm"
    assert docs[0].period_end == "2026-09-30"
    assert docs[0].accession == "0000000042-26-000040" and docs[0].filed == "2026-10-30"
    assert docs[1].period_end is None                                      # an empty reportDate is no period
    assert {"10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "20-F/A", "40-F", "40-F/A", "6-K"} == FORMS


def test_listed_skips_a_row_it_cannot_read():
    recent = {"accessionNumber": ["bad", "0000000042-26-000040"], "filingDate": ["2026-10-30", "not a date"],
              "form": ["10-Q", "10-Q"], "primaryDocument": ["a.htm", "b.htm"]}
    assert listed("FILR", CIK, recent, TODAY) == []


def test_file_name_is_safe():
    assert file_name("0000000042", "0000000042-26-000040", "a b/../c.htm") == "0000000042-0000000042-26-000040-a_b_.._c.htm"


def test_collect_downloads_once_and_writes_atomically(tmp_path):
    store = Store.open(tmp_path / "w.db")
    folder = tmp_path / "filings"
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: b"<html>q3</html>"})
    r1 = _run(store, [("FILR", CIK)], folder, fetch, max_downloads=1)
    assert (r1.listed, r1.new, r1.fetched) == (4, 4, 1)
    assert not list(folder.glob("*.part"))
    saved = folder / "0000000042-0000000042-26-000040-filr-20260930.htm"
    assert saved.read_bytes() == b"<html>q3</html>"
    row = store.query("SELECT path, bytes FROM filing_documents_raw WHERE accession = ?", ["0000000042-26-000040"])[0]
    assert (Path(row["path"]), row["bytes"]) == (saved.resolve(), 15)
    assert fetch.calls[0][1]["Accept"] == "application/json"
    assert fetch.calls[1][1]["Accept"] == "text/html,application/xhtml+xml"
    assert fetch.calls[1][1]["User-Agent"] == AGENT
    r2 = _run(store, [("FILR", CIK)], folder, fetch, max_downloads=0)
    assert (r2.new, r2.fetched) == (0, 0)
    assert fetch.asked(DOC_URL) == 1


def test_periodic_reports_come_before_a_6k_in_the_download_order(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions()})
    _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=2)
    asked = [u for u, _ in fetch.calls if u != SUBMISSIONS]
    assert asked[0] == DOC_URL and asked[1].endswith("filr-20260630.htm")      # the 6-K waits for last


def test_404_marks_gone_and_is_not_retried(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: HttpError(404, DOC_URL)})
    _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    row = store.query("SELECT problem, path FROM filing_documents_raw WHERE accession = ?",
                      ["0000000042-26-000040"])[0]
    assert (row["problem"], row["path"]) == ("gone", None)
    _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    assert fetch.asked(DOC_URL) == 1


def test_a_failed_download_is_reported_and_asked_again(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: HttpError(500, DOC_URL)})
    r = _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    assert r.fetched == 0 and len(r.problems) == 1 and AGENT not in r.problems[0]
    assert store.query("SELECT problem FROM filing_documents_raw WHERE accession = ?",
                       ["0000000042-26-000040"])[0]["problem"] is None
    _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    assert fetch.asked(DOC_URL) == 2


def test_too_large_is_skipped(tmp_path):
    store = Store.open(tmp_path / "w.db")
    folder = tmp_path / "f"
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: b"x" * (MAX_BYTES + 1)})
    r = _run(store, [("FILR", CIK)], folder, fetch, max_downloads=1)
    row = store.query("SELECT problem, path FROM filing_documents_raw WHERE accession = ?",
                      ["0000000042-26-000040"])[0]
    assert (row["problem"], row["path"]) == ("too_large", None)
    assert r.fetched == 0 and any("too large" in p for p in r.problems)
    assert not list(folder.glob("*"))


def test_one_file_for_two_symbols_sharing_a_cik(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: b"<html>q3</html>"})
    r = _run(store, [("FILR", CIK), ("FILRB", CIK)], tmp_path / "f", fetch, max_downloads=1)
    assert (r.listed, r.new, r.fetched) == (8, 8, 1)
    assert fetch.asked(DOC_URL) == 1 and fetch.asked(SUBMISSIONS) == 1
    rows = store.query("SELECT symbol, path FROM filing_documents_raw WHERE accession = ?",
                       ["0000000042-26-000040"])
    assert sorted(r_["symbol"] for r_ in rows) == ["FILR", "FILRB"] and all(r_["path"] for r_ in rows)


def test_pauses_between_companies_and_between_downloads(tmp_path):
    store = Store.open(tmp_path / "w.db")
    other = "0000000043"
    fetch = _Fetch({SUBMISSIONS: _submissions(), f"https://data.sec.gov/submissions/CIK{other}.json": _submissions()})
    pauses: list[float] = []
    _run(store, [("FILR", CIK), ("OTHR", other)], tmp_path / "f", fetch, max_downloads=2, sleep=pauses.append)
    assert pauses and set(pauses) == {1.0}
    assert len(pauses) >= 3             # between the two companies, and before each of two downloads


def test_one_companys_failure_does_not_stop_the_others(tmp_path):
    store = Store.open(tmp_path / "w.db")
    bad = "0000000043"
    fetch = _Fetch({SUBMISSIONS: _submissions(), f"https://data.sec.gov/submissions/CIK{bad}.json": HttpError(500, "x")})
    r = _run(store, [("BAD", bad), ("FILR", CIK)], tmp_path / "f", fetch, max_downloads=0)
    assert r.new == 4 and len(r.problems) == 1 and "BAD" in r.problems[0]


HEAVY = "0000000077"
HEAVY_URL = f"https://data.sec.gov/submissions/CIK{HEAVY}.json"
PAGE1 = "https://data.sec.gov/submissions/CIK0000000077-submissions-001.json"
PAGE2 = "https://data.sec.gov/submissions/CIK0000000077-submissions-002.json"


def test_an_older_page_is_read_when_recent_stops_short_of_the_window(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({HEAVY_URL: (FIXTURES / "sec" / "submissions_HEAVY.json").read_bytes(),
                    PAGE1: (FIXTURES / "sec" / "submissions_HEAVY_page1.json").read_bytes()})
    r = _run(store, [("HVY", HEAVY)], tmp_path / "f", fetch, max_downloads=0)
    assert (r.listed, r.new) == (1, 1)                              # the 2024 10-K only: the 2023-05 10-Q is too old
    row = store.query("SELECT form, filed FROM filing_documents_raw")[0]
    assert (row["form"], row["filed"]) == ("10-K", "2024-02-15")
    assert fetch.asked(PAGE1) == 1 and fetch.asked(PAGE2) == 0      # newest page first, stopped once past the window
    assert fetch.calls[1][1]["Accept"] == "application/json"


def test_no_older_page_is_read_when_recent_already_reaches_past_the_window(tmp_path):
    store = Store.open(tmp_path / "w.db")
    answer = json.loads(_submissions())
    answer["filings"]["files"] = [{"name": "CIK0000000042-submissions-001.json", "filingTo": "2023-01-01"}]
    fetch = _Fetch({SUBMISSIONS: json.dumps(answer).encode()})
    r = _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=0)
    assert r.new == 4
    assert [u for u, _ in fetch.calls] == [SUBMISSIONS]


def test_a_failed_older_page_is_reported_and_keeps_what_was_listed(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({HEAVY_URL: (FIXTURES / "sec" / "submissions_HEAVY.json").read_bytes(),
                    PAGE1: HttpError(500, PAGE1)})
    r = _run(store, [("HVY", HEAVY)], tmp_path / "f", fetch, max_downloads=0)
    assert r.new == 0 and len(r.problems) == 1 and "HVY" in r.problems[0]
    assert fetch.asked(PAGE2) == 0


def test_a_failed_save_leaves_no_part_file(tmp_path, monkeypatch):
    from financial_data_collector.collectors import filings as F
    store = Store.open(tmp_path / "w.db")
    folder = tmp_path / "f"
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: b"<html>q3</html>"})

    def refuse(src, dst):
        raise OSError("disk says no")
    monkeypatch.setattr(F.os, "replace", refuse)
    r = _run(store, [("FILR", CIK)], folder, fetch, max_downloads=1)
    assert r.fetched == 0 and len(r.problems) == 1
    assert list(folder.glob("*")) == []
    assert store.query("SELECT path FROM filing_documents_raw WHERE accession = ?",
                       ["0000000042-26-000040"])[0]["path"] is None


def test_an_older_page_that_is_not_an_object_is_reported_and_skipped(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({HEAVY_URL: (FIXTURES / "sec" / "submissions_HEAVY.json").read_bytes(), PAGE1: b"[1, 2]"})
    r = _run(store, [("HVY", HEAVY)], tmp_path / "f", fetch, max_downloads=0)      # no AttributeError out of the run
    assert len(r.problems) == 1 and "HVY" in r.problems[0] and "older filings list" in r.problems[0]
    assert fetch.asked(PAGE2) == 0


def _listed_store(tmp_path):
    store = Store.open(tmp_path / "w.db")
    _run(store, [("FILR", CIK)], tmp_path / "f", _Fetch({SUBMISSIONS: _submissions()}), max_downloads=0)
    return store


ACC = "0000000042-26-000040"


def _fetch_one(store, tmp_path, fetch):
    from financial_data_collector.collectors.filings import fetch_one
    return fetch_one(store, "FILR", ACC, tmp_path / "f", fetch=fetch, user_agent=AGENT, now=NOW)


def _problem(store):
    return store.query("SELECT problem FROM filing_documents_raw WHERE accession = ?", [ACC])[0]["problem"]


def test_fetch_one_asks_again_for_a_filing_noted_gone_and_a_fresh_404_keeps_gone(tmp_path):
    store = _listed_store(tmp_path)
    store.set_filing_problem(ACC, "gone")
    fetch = _Fetch({DOC_URL: HttpError(404, DOC_URL)})
    why = _fetch_one(store, tmp_path, fetch)
    assert fetch.asked(DOC_URL) == 1
    assert why == "FILR 10-Q 0000000042-26-000040: SEC no longer has the document (404)"
    assert _problem(store) == "gone"
    fetch.answers[DOC_URL] = b"<html>q3</html>"             # SEC has it again: saved, the note cleared
    assert _fetch_one(store, tmp_path, fetch) is None
    assert _problem(store) is None and fetch.asked(DOC_URL) == 2


def test_fetch_one_on_a_filing_already_fetched_makes_no_request(tmp_path):
    store = _listed_store(tmp_path)
    fetch = _Fetch({DOC_URL: b"<html>q3</html>"})
    assert _fetch_one(store, tmp_path, fetch) is None
    assert _fetch_one(store, tmp_path, fetch) is None
    assert fetch.asked(DOC_URL) == 1


def test_a_failed_retry_keeps_the_old_problem_note(tmp_path):
    store = _listed_store(tmp_path)
    store.set_filing_problem(ACC, "gone")
    fetch = _Fetch({DOC_URL: HttpError(500, DOC_URL)})
    why = _fetch_one(store, tmp_path, fetch)
    assert why and "download" in why and AGENT not in why
    assert _problem(store) == "gone"


def test_three_transport_failures_in_a_row_stop_the_run(tmp_path):
    store = Store.open(tmp_path / "w.db")
    ciks = [f"00000001{n:02d}" for n in range(6)]
    answers = {f"https://data.sec.gov/submissions/CIK{c}.json": HttpError(0, "x", "ConnectionError") for c in ciks[:5]}
    answers[f"https://data.sec.gov/submissions/CIK{ciks[5]}.json"] = _submissions()
    fetch = _Fetch(answers)
    names = [(f"S{n}", c) for n, c in enumerate(ciks)]
    r = _run(store, names, tmp_path / "f", fetch, max_downloads=5)
    assert len(fetch.calls) == 3                                    # the other three companies were not asked
    assert r.problems[-1] == "SEC not answering; stopped after 3 companies"
    assert len(r.problems) == 4 and r.fetched == 0


def test_a_server_error_counts_and_a_good_answer_resets_the_count(tmp_path):
    store = Store.open(tmp_path / "w.db")
    ciks = [f"00000001{n:02d}" for n in range(5)]
    answers = {f"https://data.sec.gov/submissions/CIK{c}.json": HttpError(503, "x") for c in ciks}
    answers[f"https://data.sec.gov/submissions/CIK{ciks[2]}.json"] = _submissions()
    fetch = _Fetch(answers)
    r = _run(store, [(f"S{n}", c) for n, c in enumerate(ciks)], tmp_path / "f", fetch, max_downloads=0)
    assert len(fetch.calls) == 5 and not any("not answering" in p for p in r.problems)
    assert len(r.problems) == 4


def test_a_404_is_not_an_outage(tmp_path):
    store = Store.open(tmp_path / "w.db")
    ciks = [f"00000001{n:02d}" for n in range(5)]
    fetch = _Fetch({})
    r = _run(store, [(f"S{n}", c) for n, c in enumerate(ciks)], tmp_path / "f", fetch, max_downloads=0)
    assert len(fetch.calls) == 5 and not any("not answering" in p for p in r.problems)


def test_410_is_gone_like_404(tmp_path):
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: HttpError(410, DOC_URL)})
    r = _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    row = store.query("SELECT problem FROM filing_documents_raw WHERE accession = ?", ["0000000042-26-000040"])[0]
    assert row["problem"] == "gone" and r.problems == []


def test_a_recent_block_that_is_not_an_object_is_one_problem_for_that_company(tmp_path):
    store = Store.open(tmp_path / "w.db")
    bad = "0000000043"
    answers = {SUBMISSIONS: _submissions(),
               f"https://data.sec.gov/submissions/CIK{bad}.json": json.dumps({"filings": {"recent": [1, 2]}}).encode()}
    r = _run(store, [("BAD", bad), ("FILR", CIK)], tmp_path / "f", _Fetch(answers), max_downloads=0)
    assert r.new == 4 and len(r.problems) == 1 and "BAD" in r.problems[0]


def test_a_part_file_that_cannot_be_removed_never_escapes(tmp_path, monkeypatch):
    from financial_data_collector.collectors import filings as F
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: b"<html>q3</html>"})

    def refuse(src, dst):
        raise OSError("disk says no")

    def locked(self, missing_ok=False):
        raise PermissionError("locked")
    monkeypatch.setattr(F.os, "replace", refuse)
    monkeypatch.setattr(Path, "unlink", locked)
    r = _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    assert r.fetched == 0 and len(r.problems) == 1 and "save" in r.problems[0]


def test_the_temporary_name_belongs_to_this_process(tmp_path, monkeypatch):
    import os
    from financial_data_collector.collectors import filings as F
    store = Store.open(tmp_path / "w.db")
    fetch = _Fetch({SUBMISSIONS: _submissions(), DOC_URL: b"<html>q3</html>"})
    seen = []
    real = os.replace

    def spy(src, dst):
        seen.append(Path(src).name)
        return real(src, dst)
    monkeypatch.setattr(F.os, "replace", spy)
    _run(store, [("FILR", CIK)], tmp_path / "f", fetch, max_downloads=1)
    assert seen and seen[0].endswith(f".{os.getpid()}.part")


def test_fetch_one_fetches_again_when_the_saved_file_is_gone_from_disk(tmp_path):
    store = _listed_store(tmp_path)
    fetch = _Fetch({DOC_URL: b"<html>q3</html>"})
    assert _fetch_one(store, tmp_path, fetch) is None
    saved = Path(store.query("SELECT path FROM filing_documents_raw WHERE accession = ?", [ACC])[0]["path"])
    saved.unlink()
    assert _fetch_one(store, tmp_path, fetch) is None
    assert saved.read_bytes() == b"<html>q3</html>" and fetch.asked(DOC_URL) == 2


def test_three_silent_downloads_in_a_row_stop_the_downloading(tmp_path):
    store = Store.open(tmp_path / "w.db")
    docs = [f"https://www.sec.gov/Archives/edgar/data/42/{a}/{n}" for a, n in [
        ("000000004226000040", "filr-20260930.htm"), ("000000004226000020", "filr-20260630.htm"),
        ("000000004226000010", "filr-20251231.htm"), ("000000004226000035", "filr-6k.htm")]]
    answers = {SUBMISSIONS: _submissions(), **{u: HttpError(503, u) for u in docs}}
    fetch = _Fetch(answers)
    r = _run(store, [("FILR", CIK)], tmp_path / "f", fetch)
    assert len(fetch.calls) == 1 + 3 and r.problems[-1] == "SEC not answering; stopped after 3 documents"


# ---- earnings releases (8-K item 2.02) and proxies (DEF 14A), migration 0051 ----------------------------------

def _recent(*rows) -> dict:
    """A `filings.recent` block from (form, filed, document, items, accession) rows."""
    keys = ("form", "filingDate", "primaryDocument", "items", "accessionNumber")
    out = {k: [] for k in keys}
    out["reportDate"] = []
    for row in rows:
        for k, v in zip(keys, row):
            out[k].append(v)
        out["reportDate"].append("")
    return out


def test_listed_takes_8k_with_202_as_release():
    recent = _recent(("8-K", "2026-11-05", "form8-k.htm", "2.02,9.01", "0000000042-26-000050"))
    [doc] = listed("FILR", CIK, recent, TODAY)
    assert (doc.form, doc.kind, doc.primary_doc) == ("8-K", "earnings_release", "form8-k.htm")
    assert doc.url == "https://www.sec.gov/Archives/edgar/data/42/000000004226000050/0000000042-26-000050-index.htm"


def test_listed_skips_8k_without_202_and_old_releases():
    recent = _recent(("8-K", "2026-11-05", "a.htm", "5.02", "0000000042-26-000051"),
                     ("8-K", "2025-10-30", "b.htm", "2.02", "0000000042-25-000052"),     # 401 days before TODAY
                     ("8-K/A", "2026-11-06", "c.htm", "2.02", "0000000042-26-000053"))
    docs = listed("FILR", CIK, recent, TODAY)
    assert [(d.accession, d.kind) for d in docs] == [("0000000042-26-000053", "earnings_release")]


def test_listed_takes_def14a_as_proxy():
    recent = _recent(("DEF 14A", "2025-01-04", "proxy.htm", "", "0000000042-25-000060"),       # 700 days
                     ("DEF 14A", "2024-10-05", "old.htm", "", "0000000042-24-000061"),          # 791 days: kept
                     ("DEF 14A", "2024-09-25", "older.htm", "", "0000000042-24-000062"),        # 801 days
                     ("DEFA14A", "2025-01-04", "extra.htm", "", "0000000042-25-000063"))
    docs = listed("FILR", CIK, recent, TODAY)
    assert [(d.accession, d.kind) for d in docs] == [("0000000042-25-000060", "proxy"), ("0000000042-24-000061", "proxy")]
    assert docs[0].url == "https://www.sec.gov/Archives/edgar/data/42/000000004225000060/proxy.htm"


def test_periodic_rows_are_reports():
    assert {d.kind for d in listed("FILR", CIK, RECENT, TODAY)} == {"report"}


INDEX_HTML = b"""<html><body><table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>8-K</td><td><a href="/ix?doc=/Archives/edgar/data/42/000000004226000050/form8-k.htm">form8-k.htm</a></td><td>8-K</td><td>30000</td></tr>
<tr><td>2</td><td>EX-99.2</td><td><a href="/Archives/edgar/data/42/000000004226000050/ex992.htm">ex992.htm</a></td><td>EX-99.2</td><td>9000</td></tr>
<tr><td>3</td><td>EX-99.1</td><td><a href="/Archives/edgar/data/42/000000004226000050/q3letter.htm">q3letter.htm</a></td><td>EX-99.1</td><td>80000</td></tr>
</table></body></html>"""
RELEASE_ACC = "0000000042-26-000050"
RELEASE_INDEX = "https://www.sec.gov/Archives/edgar/data/42/000000004226000050/0000000042-26-000050-index.htm"
RELEASE_DOC = "https://www.sec.gov/Archives/edgar/data/42/000000004226000050/q3letter.htm"


def _release_only() -> bytes:
    return json.dumps({"filings": {"recent": _recent(("8-K", "2026-11-05", "form8-k.htm", "2.02,9.01", RELEASE_ACC)),
                                   "files": []}}).encode()


def test_exhibit_of_picks_ex991():
    from financial_data_collector.collectors.filings import exhibit_of
    assert exhibit_of(INDEX_HTML.decode()) == "q3letter.htm"


def test_exhibit_of_falls_back_to_ex99x():
    from financial_data_collector.collectors.filings import exhibit_of
    html = INDEX_HTML.decode().replace("<td>EX-99.1</td><td>80000", "<td>GRAPHIC</td><td>80000")
    assert exhibit_of(html) == "ex992.htm"


def test_exhibit_of_none_for_pdf():
    from financial_data_collector.collectors.filings import exhibit_of
    html = INDEX_HTML.decode().replace("ex992.htm", "ex992.pdf").replace("q3letter.htm", "q3letter.pdf")
    assert exhibit_of(html) is None


def test_release_download_saves_exhibit(tmp_path):
    store = Store.open(tmp_path / "w.db")
    folder = tmp_path / "f"
    fetch = _Fetch({SUBMISSIONS: _release_only(), RELEASE_INDEX: INDEX_HTML, RELEASE_DOC: b"<html>letter</html>"})
    r = _run(store, [("FILR", CIK)], folder, fetch)
    assert (r.new, r.fetched, r.problems) == (1, 1, [])
    saved = folder / f"{CIK}-{RELEASE_ACC}-q3letter.htm"
    assert saved.read_bytes() == b"<html>letter</html>"
    row = store.query("SELECT path, kind FROM filing_documents_raw WHERE accession = ?", [RELEASE_ACC])[0]
    assert (Path(row["path"]), row["kind"]) == (saved.resolve(), "earnings_release")


def test_release_without_html_exhibit_is_not_html(tmp_path):
    store = Store.open(tmp_path / "w.db")
    pdf = INDEX_HTML.replace(b"ex992.htm", b"ex992.pdf").replace(b"q3letter.htm", b"q3letter.pdf")
    fetch = _Fetch({SUBMISSIONS: _release_only(), RELEASE_INDEX: pdf})
    r = _run(store, [("FILR", CIK)], tmp_path / "f", fetch)
    assert r.fetched == 0
    row = store.query("SELECT problem, path FROM filing_documents_raw WHERE accession = ?", [RELEASE_ACC])[0]
    assert (row["problem"], row["path"]) == ("not_html", None)
    _run(store, [("FILR", CIK)], tmp_path / "f", fetch)
    assert fetch.asked(RELEASE_INDEX) == 1


def test_fetch_one_release(tmp_path):
    from financial_data_collector.collectors.filings import fetch_one
    store = Store.open(tmp_path / "w.db")
    _run(store, [("FILR", CIK)], tmp_path / "f", _Fetch({SUBMISSIONS: _release_only()}), max_downloads=0)
    fetch = _Fetch({RELEASE_INDEX: INDEX_HTML, RELEASE_DOC: b"<html>letter</html>"})
    assert fetch_one(store, "FILR", RELEASE_ACC, tmp_path / "f", fetch=fetch, user_agent=AGENT, now=NOW) is None
    assert store.filing_doc("FILR", RELEASE_ACC)["path"]

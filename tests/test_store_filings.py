"""The filing documents store methods (migration 0050). Synthetic filings, no network."""
from datetime import datetime, timezone
from pathlib import Path

from financial_data_collector.models import FilingDoc
from financial_data_collector.store import Store

NOW = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc)
ACCN = "0001652044-26-000100"


def _store(tmp_path: Path) -> Store:
    return Store.open(tmp_path / "w.db")


def _doc(symbol: str, accession: str = ACCN, filed: str = "2026-10-30") -> FilingDoc:
    return FilingDoc(symbol, "0001652044", accession, "10-Q", "2026-09-30", filed, "goog-20260930.htm",
                     "https://www.sec.gov/Archives/edgar/data/1652044/000165204426000100/goog-20260930.htm")


def test_upsert_inserts_once(tmp_path):
    store = _store(tmp_path)
    doc = FilingDoc("AMZN", "0001018724", "0001018724-26-000040", "10-Q", "2026-09-30", "2026-10-31",
                    "amzn-20260930.htm", "https://www.sec.gov/Archives/edgar/data/1018724/000101872426000040/amzn-20260930.htm")
    assert store.upsert_filing_docs([doc], NOW) == 1
    assert store.upsert_filing_docs([doc], NOW) == 0


def test_upsert_never_rewrites_a_listed_row(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_doc("GOOG")], NOW)
    changed = FilingDoc("GOOG", "0001652044", ACCN, "10-Q/A", None, "2026-11-30", "other.htm", "https://other")
    assert store.upsert_filing_docs([changed], NOW) == 0
    row = store.conn.execute("SELECT form, filed, primary_doc FROM filing_documents").fetchone()
    assert tuple(row) == ("10-Q", "2026-10-30", "goog-20260930.htm")


def test_fetched_marks_every_symbol_of_the_accession(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_doc("GOOG"), _doc("GOOGL")], NOW)      # same accession
    store.set_filing_fetched(ACCN, "C:/x.htm", 1234, NOW)
    rows = store.conn.execute("SELECT path, bytes FROM filing_documents").fetchall()
    assert [tuple(r) for r in rows] == [("C:/x.htm", 1234), ("C:/x.htm", 1234)]
    assert store.filing_docs_to_fetch(10) == []
    assert store.conn.execute("SELECT DISTINCT fetched_at FROM filing_documents").fetchall()[0][0] \
        == "2026-12-05T15:00:00Z"


def test_to_fetch_is_newest_first_limited_and_skips_problems(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_doc("AAA", "a-1", "2026-01-01"), _doc("BBB", "a-2", "2026-03-01"),
                              _doc("CCC", "a-3", "2026-02-01"), _doc("DDD", "a-4", "2026-04-01")], NOW)
    store.set_filing_problem("a-4", "too_large")
    assert [r["accession"] for r in store.filing_docs_to_fetch(10)] == ["a-2", "a-3", "a-1"]
    assert [r["accession"] for r in store.filing_docs_to_fetch(2)] == ["a-2", "a-3"]
    assert store.conn.execute("SELECT problem FROM filing_documents WHERE accession = 'a-4'").fetchone()[0] \
        == "too_large"


def test_to_fetch_can_be_limited_to_symbols(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_doc("AAA", "a-1", "2026-01-01"), _doc("BBB", "a-2", "2026-03-01"),
                              _doc("CCC", "a-3", "2026-02-01")], NOW)
    assert [r["symbol"] for r in store.filing_docs_to_fetch(10, ["AAA", "CCC"])] == ["CCC", "AAA"]
    assert [r["symbol"] for r in store.filing_docs_to_fetch(1, ["AAA", "CCC"])] == ["CCC"]
    assert store.filing_docs_to_fetch(10, []) == []
    assert len(store.filing_docs_to_fetch(10, None)) == 3


def _form_doc(symbol, accession, form, filed):
    return FilingDoc(symbol, "0001", accession, form, None, filed, "d.htm", "https://x/" + accession)


def test_to_fetch_gives_each_names_newest_periodic_report_first_and_6ks_last(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([
        _form_doc("AAA", "a-k", "10-K", "2026-02-01"), _form_doc("AAA", "a-q2", "10-Q", "2026-08-01"),
        _form_doc("AAA", "a-q1", "10-Q", "2026-05-01"), _form_doc("AAA", "a-6k", "6-K", "2026-11-20"),
        _form_doc("BBB", "b-k", "10-K", "2026-03-01"), _form_doc("BBB", "b-q2", "10-Q", "2026-09-01"),
        _form_doc("BBB", "b-q1", "10-Q", "2026-06-01"), _form_doc("BBB", "b-6k", "6-K", "2026-11-25")], NOW)
    assert [r["accession"] for r in store.filing_docs_to_fetch(2)] == ["b-q2", "a-q2"]
    assert [r["accession"] for r in store.filing_docs_to_fetch(20)] == [
        "b-q2", "a-q2", "b-q1", "a-q1", "b-k", "a-k", "b-6k", "a-6k"]


def test_a_problem_is_not_put_on_a_fetched_row_of_another_symbol(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_doc("GOOG"), _doc("GOOGL")], NOW)
    store.set_filing_fetched(ACCN, "C:/x.htm", 10, NOW)
    store.set_filing_problem(ACCN, "gone")
    assert [r[0] for r in store.conn.execute("SELECT problem FROM filing_documents")] == [None, None]


def test_filing_doc_and_security_cik(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_doc("GOOG")], NOW)
    assert store.filing_doc("GOOG", ACCN)["form"] == "10-Q"
    assert store.filing_doc("GOOG", "nope") is None and store.filing_doc("AMZN", ACCN) is None
    store.upsert_security("AAA", asset_type="stock", first_seen="2026-01-01")
    store.upsert_security("BBB", asset_type="stock", first_seen="2026-01-01")
    store.set_security_cik("AAA", "0000000042", "A Co")
    assert store.security_cik("AAA") == (True, "0000000042")
    assert store.security_cik("BBB") == (True, None)
    assert store.security_cik("ZZZ") == (False, None)


def test_to_fetch_puts_a_name_with_nothing_saved_before_a_newer_report_of_a_name_that_has_one(tmp_path):
    # Found live 2026-12-06: a foreign filer's 20-F (filed in February) lost to every US name's newer 10-Q on each
    # run, so ASML, AZN, ERIC and VALE had nothing saved after five runs of 40. A name's rank now counts the reports
    # of its kind it already has, so the queue goes round every name before any name gets a second one.
    store = _store(tmp_path)
    store.upsert_filing_docs([
        _form_doc("AAA", "a-q2", "10-Q", "2026-08-01"), _form_doc("AAA", "a-q1", "10-Q", "2026-05-01"),
        _form_doc("FFF", "f-f", "20-F", "2026-03-01"), _form_doc("FFF", "f-6k", "6-K", "2026-11-30"),
        _form_doc("GGG", "g-6k", "6-K", "2026-11-29")], NOW)
    store.set_filing_fetched("a-q2", "C:/a.htm", 10, NOW)
    assert [r["accession"] for r in store.filing_docs_to_fetch(1)] == ["f-f"]
    assert [r["accession"] for r in store.filing_docs_to_fetch(10)] == ["f-f", "a-q1", "f-6k", "g-6k"]
    store.set_filing_fetched("f-6k", "C:/f.htm", 10, NOW)
    assert [r["accession"] for r in store.filing_docs_to_fetch(10)][-1:] == ["g-6k"]
    assert [r["accession"] for r in store.filing_docs_to_fetch(10, ["FFF", "GGG"])] == ["f-f", "g-6k"]


def _kind_doc(symbol, accession, form, filed, kind):
    return FilingDoc(symbol, "0001", accession, form, None, filed, "d.htm", "https://x/" + accession, kind)


def test_kind_is_stored_and_the_view_has_it(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([_form_doc("AAA", "a-q", "10-Q", "2026-08-01"),
                              _kind_doc("AAA", "a-r", "8-K", "2026-08-02", "earnings_release")], NOW)
    rows = {r["accession"]: r["kind"] for r in store.query("SELECT accession, kind FROM filing_documents")}
    assert rows == {"a-q": "report", "a-r": "earnings_release"}


def test_queue_puts_reports_then_releases_and_proxies_then_6k(tmp_path):
    store = _store(tmp_path)
    store.upsert_filing_docs([
        _form_doc("AAA", "a-6k", "6-K", "2026-11-20"),
        _kind_doc("AAA", "a-r", "8-K", "2026-11-05", "earnings_release"),
        _kind_doc("AAA", "a-p", "DEF 14A", "2026-04-01", "proxy"),
        _form_doc("AAA", "a-q", "10-Q", "2026-11-04")], NOW)
    assert [r["accession"] for r in store.filing_docs_to_fetch(10)] == ["a-q", "a-r", "a-p", "a-6k"]

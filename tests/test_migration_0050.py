"""Migration 0050: the filing documents table and its view."""
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector.store import Store


def _store(tmp_path: Path) -> Store:
    return Store.open(tmp_path / "w.db")


def test_view_has_the_contract_columns(tmp_path):
    store = _store(tmp_path)
    cols = [r[1] for r in store.conn.execute("PRAGMA table_info(filing_documents)")]
    # columns are only ever added to the view (0051 appends `kind`): the contract's columns lead, in this order
    assert cols[:12] == ["symbol", "cik", "accession", "form", "period_end", "filed", "primary_doc", "url",
                         "path", "bytes", "fetched_at", "problem"]


def test_the_table_is_unique_per_symbol_and_accession_and_keeps_first_seen(tmp_path):
    store = _store(tmp_path)
    cols = [r[1] for r in store.conn.execute("PRAGMA table_info(filing_documents_raw)")]
    assert "first_seen" in cols
    row = ("AMZN", "0001018724", "0001018724-26-000040", "10-Q", None, "2026-10-31", "a.htm", "https://x", "t")
    sql = ("INSERT INTO filing_documents_raw (symbol, cik, accession, form, period_end, filed, primary_doc, url, "
           "first_seen) VALUES (?,?,?,?,?,?,?,?,?)")
    store.conn.execute(sql, row)
    with pytest.raises(sqlite3.IntegrityError):
        store.conn.execute(sql, row)


def test_a_problem_outside_the_three_is_refused(tmp_path):
    store = _store(tmp_path)
    store.conn.execute(
        "INSERT INTO filing_documents_raw (symbol, cik, accession, form, filed, primary_doc, url, first_seen) "
        "VALUES ('A','1','a-1','10-K','2026-01-01','a.htm','u','t')")
    for ok in ("too_large", "not_html", "gone"):
        store.conn.execute("UPDATE filing_documents_raw SET problem = ?", (ok,))
    with pytest.raises(sqlite3.IntegrityError):
        store.conn.execute("UPDATE filing_documents_raw SET problem = 'other'")

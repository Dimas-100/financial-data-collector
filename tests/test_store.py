import sqlite3
from pathlib import Path

import pytest

from financial_data_collector import migrate
from financial_data_collector.models import (
    AccountRef, CashRow, Fact, LineItem, PositionRow, PriceBar, Snapshot, TransactionRow,
)
from financial_data_collector.store import Store

ACCT = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
ROTH = AccountRef("Sample Roth", "roth", "fidelity", "roth_ira")


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _snap(date: str, qty: float = 10.0, cash: float = 5.0) -> Snapshot:
    return Snapshot(
        as_of_date=date,
        source="fidelity_csv",
        positions=[PositionRow(ACCT, "AAPL", "APPLE INC", qty, 100.0, qty * 100.0, 900.0, 90.0, 100.0)],
        cash=[CashRow(ACCT, cash)],
    )


def test_migrate_creates_schema_and_seeds(store: Store):
    versions = [r[0] for r in store.query("SELECT version FROM schema_version ORDER BY version")]
    assert versions[0] == 1
    tables = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"accounts", "securities", "position_snapshots", "cash_balances", "transactions",
            "prices", "sec_facts", "concept_map", "financial_line_items", "sync_runs",
            "ingested_files", "schema_version"} <= tables
    assert store.query("SELECT COUNT(*) FROM concept_map")[0][0] >= 60
    cols = {r[1] for r in store.query("PRAGMA table_info(financials_annual)")}
    assert {"cik", "symbol", "company", "fiscal_year", "revenue", "total_assets", "ocf",
            "capex", "fcf", "gross_margin", "net_margin"} <= cols
    qcols = {r[1] for r in store.query("PRAGMA table_info(financials_quarterly)")}
    assert "has_derived_items" in qcols and "is_derived_q4" not in qcols


def test_migrate_is_idempotent(store: Store):
    assert store.migrate() == []


def test_apply_migrations_backs_up_before_pending(tmp_path: Path):
    db = tmp_path / "w.db"
    s = Store.open(db)
    s.close()
    extra = tmp_path / "mig"
    extra.mkdir()
    (extra / "0001_init.sql").write_text((migrate.MIGRATIONS_DIR / "0001_init.sql").read_text())
    (extra / "9999_more.sql").write_text("CREATE TABLE extra_t (x INTEGER);")
    conn = sqlite3.connect(db)
    backup = tmp_path / "backups" / "w-backup.db"
    applied = migrate.apply_migrations(conn, extra, backup_to=backup)
    assert applied == [9999]
    assert backup.exists()
    assert conn.execute("SELECT COUNT(*) FROM extra_t").fetchone()[0] == 0
    conn.close()


def test_upsert_account_returns_same_id_and_keeps_earliest_first_seen(store: Store):
    a = store.upsert_account(ACCT, "2026-02-01")
    b = store.upsert_account(ACCT, "2026-01-01")
    assert a == b
    assert store.query("SELECT first_seen FROM accounts WHERE id=?", (a,))[0][0] == "2026-01-01"


def test_upsert_security_never_downgrades_asset_type(store: Store):
    store.upsert_security("AAPL", "APPLE INC", "stock", "2026-01-01")
    store.upsert_security("AAPL", None, None, "2026-01-02")
    row = store.query("SELECT description, asset_type FROM securities WHERE symbol='AAPL'")[0]
    assert (row[0], row[1]) == ("APPLE INC", "stock")


def test_write_snapshot_upserts(store: Store):
    assert store.write_snapshot(_snap("2026-01-02", 10)) == 2
    assert store.write_snapshot(_snap("2026-01-02", 12, 7)) == 2
    assert store.query("SELECT COUNT(*) FROM position_snapshots")[0][0] == 1
    assert store.query("SELECT quantity FROM position_snapshots")[0][0] == 12
    assert store.query("SELECT amount FROM cash_balances")[0][0] == 7
    assert store.latest_snapshot_date() == "2026-01-02"


def test_write_transactions_dedupes(store: Store):
    rows = [
        TransactionRow(ACCT, "2026-01-02", "buy", "AAPL", 1.0, 100.0, -100.0, 0.0, "YOU BOUGHT", "fidelity_csv"),
        TransactionRow(ROTH, "2026-01-03", "contribution", None, None, None, 500.0, None, "EFT", "fidelity_csv"),
    ]
    assert store.write_transactions(rows) == 2
    assert store.write_transactions(rows) == 0
    assert store.query("SELECT COUNT(*) FROM transactions")[0][0] == 2
    assert store.query("SELECT COUNT(*) FROM accounts")[0][0] == 2


def test_prices_roundtrip(store: Store):
    store.upsert_security("AAPL", first_seen="2026-01-01")
    assert store.last_price_date("AAPL") is None
    bars = [PriceBar("2026-01-02", 100.0, 99.0), PriceBar("2026-01-05", 101.0, 100.0, 0.25, 1.0)]
    assert store.write_prices("AAPL", bars, "tiingo") == 2
    assert store.last_price_date("AAPL") == "2026-01-05"
    assert store.write_prices("AAPL", bars, "tiingo") == 2
    assert store.query("SELECT COUNT(*) FROM prices")[0][0] == 2
    assert store.query("SELECT price_source FROM securities WHERE symbol='AAPL'")[0][0] == "tiingo"


def _fact(concept="Revenues", start="2025-01-01", end="2025-12-31", value=100.0, accn="a1", filed="2026-02-01"):
    return Fact("us-gaap", concept, "USD", start, end, value, 2025, "FY", "10-K", filed, accn)


def test_sec_facts_no_duplicates_on_refetch(store: Store):
    facts = [_fact(), _fact(concept="Assets", start="", value=500.0)]
    assert store.write_sec_facts("0000320193", facts) == 2
    assert store.write_sec_facts("0000320193", facts) == 2
    assert store.query("SELECT COUNT(*) FROM sec_facts")[0][0] == 2
    back = store.facts_for("0000320193")
    assert {f.concept for f in back} == {"Revenues", "Assets"}
    assert [f for f in back if f.concept == "Assets"][0].period_start == ""


def test_replace_line_items(store: Store):
    items = [LineItem("revenue", "annual", "2025-01-01", "2025-12-31", 2025, None, 100.0, "Revenues", "2026-02-01", "a1")]
    assert store.replace_line_items("0000320193", items) == 1
    assert store.replace_line_items("0000320193", items * 1) == 1
    assert store.query("SELECT COUNT(*) FROM financial_line_items")[0][0] == 1


def test_concept_rules_sorted(store: Store):
    rules = store.concept_rules()
    rev = [r for r in rules if r.line_item == "revenue"]
    assert [(r.taxonomy, r.priority) for r in rev] == [("us-gaap", n) for n in (1, 2, 3, 4)] + [("report", 9)]
    assert rev[0].kind == "duration" and rev[0].statement == "income"


def test_files_and_runs(store: Store):
    assert not store.file_seen("abc")
    store.record_file("abc", "inbox/x.csv", "fidelity_positions", 3)
    assert store.file_seen("abc")
    store.log_run("r1", "prices", "ok", 5, "", "2026-01-01T00:00:00Z", "2026-01-01T00:00:05Z")
    assert store.query("SELECT step, rows_written FROM sync_runs")[0][1] == 5
    counts = store.counts()
    assert counts["ingested_files"] == 1 and counts["sync_runs"] == 1


def test_counts_include_the_valuation_foundation_tables(store: Store):
    assert {"fund_snapshots", "earnings_events", "estimate_snapshots"} <= set(store.counts())


def test_security_sec_fields(store: Store):
    store.upsert_security("AAPL", first_seen="2026-01-01")
    store.set_security_cik("AAPL", "0000320193", "Apple Inc.")
    store.mark_sec_fetch("AAPL", "2026-01-02T00:00:00Z")
    store.set_asset_type("AAPL", "stock")
    row = store.query("SELECT cik, sec_name, last_sec_fetch, asset_type FROM securities WHERE symbol='AAPL'")[0]
    assert tuple(row) == ("0000320193", "Apple Inc.", "2026-01-02T00:00:00Z", "stock")


def test_newer_same_day_snapshot_drops_sold_positions_of_same_source(store: Store):
    two = Snapshot("2026-01-02", "snaptrade",
                   [PositionRow(ACCT, "AAPL", None, 10, 100.0, 1000.0), PositionRow(ACCT, "KO", None, 5, 50.0, 250.0)],
                   [CashRow(ACCT, 5.0)], fetched_at="2026-01-02T12:00:00.000Z")
    csv_row = Snapshot("2026-01-02", "fidelity_csv", [PositionRow(ROTH, "VTI", None, 1, 200.0, 200.0)], [])
    store.write_snapshot(two)
    store.write_snapshot(csv_row)
    later = Snapshot("2026-01-02", "snaptrade", [PositionRow(ACCT, "AAPL", None, 10, 101.0, 1010.0)],
                     [CashRow(ACCT, 255.0)], fetched_at="2026-01-02T20:00:00.000Z")
    store.write_snapshot(later)
    syms = [r[0] for r in store.query("SELECT symbol FROM position_snapshots ORDER BY symbol")]
    assert syms == ["AAPL", "VTI"]                       # KO gone, the CSV-sourced VTI row untouched
    assert store.query("SELECT amount FROM cash_balances")[0][0] == 255.0


def snap(source: str, fetched: str, symbols: list[str]) -> Snapshot:
    """One fictional Fidelity brokerage account's statement on 2026-03-02 from one feed."""
    return Snapshot("2026-03-02", source, [PositionRow(ACCT, s, None, 1, 10.0, 10.0) for s in symbols],
                    [CashRow(ACCT, 5.0)], fetched_at=fetched)


def test_a_plaid_snapshot_replaces_a_same_day_snaptrade_one(store: Store):
    store.write_snapshot(snap(source="snaptrade", fetched="2026-03-02T01:00:00Z", symbols=["AAA", "BBB"]))
    store.write_snapshot(snap(source="plaid", fetched="2026-03-02T13:00:00Z", symbols=["AAA"]))
    rows = store.query("SELECT symbol, source FROM position_snapshots WHERE as_of_date='2026-03-02'")
    assert [tuple(r) for r in rows] == [("AAA", "plaid")]


def test_an_older_feed_snapshot_arriving_late_is_ignored(store: Store):
    store.write_snapshot(snap(source="plaid", fetched="2026-03-02T13:00:00Z", symbols=["AAA"]))
    store.write_snapshot(snap(source="snaptrade", fetched="2026-03-02T01:00:00Z", symbols=["AAA", "BBB"]))
    assert {r[0] for r in store.query("SELECT symbol FROM position_snapshots WHERE as_of_date='2026-03-02'")} == {"AAA"}


def test_plaid_snapshots_count_as_pre_open(store: Store):
    store.write_snapshot(snap(source="plaid", fetched="2026-03-02T13:00:00Z", symbols=["AAA"]))
    assert set(store.snapshot_fetch_times().values()) == {store._FEED_PRE_OPEN}


def test_crypto_account_holdings_are_classified_crypto(store: Store):
    crypto = AccountRef("Webull Crypto", "other", "webull", "crypto")
    store.write_snapshot(Snapshot("2026-01-02", "snaptrade", [PositionRow(crypto, "BTC", "BITCOIN", 0.01, 60000.0, 600.0)], []))
    assert store.query("SELECT asset_type FROM securities WHERE symbol='BTC'")[0][0] == "crypto"


def test_same_trade_from_two_sources_is_stored_once(store: Store):
    csv_row = TransactionRow(ACCT, "2026-01-02", "buy", "AAPL", 10.0, 100.0, -1000.01, 0.01, "YOU BOUGHT", "fidelity_csv")
    feed_row = TransactionRow(ACCT, "2026-01-02", "buy", "AAPL", 10.0, 100.0, -1000.0, 0.0, "BUY", "snaptrade")
    other = TransactionRow(ACCT, "2026-01-02", "buy", "AAPL", 2.0, 100.0, -200.0, 0.0, "BUY", "snaptrade")
    assert store.write_transactions([csv_row]) == 1
    assert store.write_transactions([feed_row]) == 0          # same trade, fee rounding differs by a cent
    assert store.write_transactions([other]) == 1             # a different trade the same day still lands
    assert store.query("SELECT COUNT(*) FROM transactions")[0][0] == 2


def test_identical_rows_in_one_batch_are_separate_transactions(store: Store):
    deposit = TransactionRow(ACCT, "2026-01-05", "contribution", None, None, None, 100.0, None, "CONTRIBUTION", "snaptrade")
    assert store.write_transactions([deposit, deposit, deposit]) == 3   # three $100 deposits the same day
    assert store.write_transactions([deposit, deposit, deposit]) == 0   # the same file again changes nothing
    assert store.query("SELECT SUM(amount) FROM transactions")[0][0] == 300.0


def test_a_repeat_the_feed_no_longer_sends_is_removed(store: Store):
    # A file covers every transaction of the days it spans, so when it sends a deposit once that it once sent twice
    # (SnapTrade did, for Webull), the surplus "#2" row goes. The first row keeps the plain key, so rows stored before
    # the "#n" rule still match; another source's rows are never touched.
    deposit = TransactionRow(ACCT, "2026-01-05", "contribution", None, None, None, 100.0, None, "CONTRIBUTION", "snaptrade")
    csv_row = TransactionRow(ACCT, "2026-01-05", "dividend", "AAPL", None, None, 9.0, None, "DIVIDEND", "fidelity_csv")
    assert store.write_transactions([deposit, deposit]) == 2
    assert store.write_transactions([csv_row]) == 1
    assert store.write_transactions([deposit]) == 0
    assert [tuple(r) for r in store.query("SELECT type, amount FROM transactions ORDER BY type")] == \
        [("contribution", 100.0), ("dividend", 9.0)]
    assert store.write_transactions([deposit, deposit, deposit]) == 2    # three real deposits later: all kept
    assert store.query("SELECT COUNT(*) FROM transactions WHERE type = 'contribution'")[0][0] == 3


def test_a_transfer_already_stored_as_other_is_retyped_not_stored_twice(store: Store):
    # Before finance's export named Fidelity's "TRANSFERRED ..." rows, one arrived as OTHER and was stored `other`.
    # The same row now arrives as `transfer`: its type is in the dedupe key, so without this it would land a second
    # time and the replay would count the money twice (a deposit that reads as a gain).
    old = TransactionRow(ACCT, "2026-11-30", "other", None, None, None, 2000.0, None, "OTHER", "plaid")
    new = TransactionRow(ACCT, "2026-11-30", "transfer", None, None, None, 2000.0, None, "TRANSFER", "plaid")
    assert store.write_transactions([old]) == 1
    assert store.write_transactions([new]) == 0
    assert [tuple(r) for r in store.query("SELECT type, amount, description FROM transactions")] == \
        [("transfer", 2000.0, "TRANSFER")]
    assert store.write_transactions([new]) == 0                    # and the file again changes nothing
    assert store.query("SELECT COUNT(*) FROM transactions")[0][0] == 1


def test_retyping_a_transfer_keeps_repeats_and_other_sources_apart(store: Store):
    old = TransactionRow(ACCT, "2026-11-06", "other", None, None, None, 4000.0, None, "OTHER", "plaid")
    frozen = TransactionRow(ACCT, "2026-11-06", "other", None, None, None, -600.0, None, "TRANSFER", "snaptrade")
    assert store.write_transactions([old, old, frozen]) == 3       # two identical rows that day, and another feed's
    new = TransactionRow(ACCT, "2026-11-06", "transfer", None, None, None, 4000.0, None, "TRANSFER", "plaid")
    assert store.write_transactions([new, new]) == 0
    assert [tuple(r) for r in store.query("SELECT source, type, amount FROM transactions ORDER BY source, id")] == \
        [("plaid", "transfer", 4000.0), ("plaid", "transfer", 4000.0), ("snaptrade", "other", -600.0)]
    assert store.query("SELECT COUNT(DISTINCT dedupe_key) FROM transactions")[0][0] == 3


def test_a_twin_stored_both_ways_loses_its_other_copy(store: Store):
    # a warehouse that already took the row under both types (a sync between the two exports): one row is kept
    old = TransactionRow(ACCT, "2026-11-30", "other", None, None, None, 500.0, None, "OTHER", "plaid")
    new = TransactionRow(ACCT, "2026-11-30", "transfer", None, None, None, 500.0, None, "TRANSFER", "plaid")
    assert store.write_transactions([new]) == 1
    store.conn.execute("INSERT INTO transactions (account_id, trade_date, type, amount, description, source, dedupe_key) "
                       "SELECT account_id, trade_date, 'other', amount, 'OTHER', source, 'legacy' FROM transactions")
    from financial_data_collector.adapters.base import dedupe_key
    store.conn.execute("UPDATE transactions SET dedupe_key = ? WHERE dedupe_key = 'legacy'",
                       (dedupe_key(ACCT.label, "2026-11-30", "other", None, None, 500.0),))
    store.conn.commit()
    assert store.write_transactions([new]) == 0
    assert [tuple(r) for r in store.query("SELECT type, amount FROM transactions")] == [("transfer", 500.0)]


def test_a_stored_contribution_gains_its_tax_year(store: Store):
    # the export began saying which tax year an IRA contribution is for after some were stored: the tag is added to
    # the stored row's description (no key reads it), and nothing else about a stored description is rewritten
    plain = TransactionRow(ROTH, "2026-11-30", "contribution", None, None, None, 2000.0, None, "CONTRIBUTION", "plaid")
    tagged = TransactionRow(ROTH, "2026-11-30", "contribution", None, None, None, 2000.0, None,
                            "CONTRIBUTION PRIOR YEAR", "plaid")
    assert store.write_transactions([plain]) == 1
    assert store.write_transactions([tagged]) == 0
    assert store.query("SELECT description FROM transactions")[0][0] == "CONTRIBUTION PRIOR YEAR"
    assert store.write_transactions([plain]) == 0                  # a file without the tag never takes it away
    assert store.query("SELECT description FROM transactions")[0][0] == "CONTRIBUTION PRIOR YEAR"
    other = TransactionRow(ROTH, "2026-12-01", "contribution", None, None, None, 10.0, None, "EFT", "fidelity_csv")
    renamed = TransactionRow(ROTH, "2026-12-01", "contribution", None, None, None, 10.0, None, "SOMETHING ELSE", "fidelity_csv")
    assert store.write_transactions([other]) == 1 and store.write_transactions([renamed]) == 0
    assert store.query("SELECT description FROM transactions WHERE trade_date = '2026-12-01'")[0][0] == "EFT"


def test_sync_status_and_recent_runs(store: Store):
    store.log_run("r1", "prices", "error", 0, "boom", "2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z", origin="scheduled")
    store.log_run("r2", "ingest", "ok", 2, "", "2026-01-02T00:00:00Z", "2026-01-02T00:00:01Z", origin="console")
    store.log_run("r2", "prices", "ok", 3, "", "2026-01-02T00:00:01Z", "2026-01-02T00:00:04Z", origin="console")
    store.log_run("r3", "prices", "skipped", 0, "", "2026-01-03T00:00:00Z", "2026-01-03T00:00:01Z")
    status = {r["step"]: r for r in store.sync_status()}
    assert status["prices"]["status"] == "skipped" and status["ingest"]["rows_written"] == 2
    rows = store.recent_run_rows(limit=2)
    assert [(r["run_id"], r["step"]) for r in rows] == [("r2", "ingest"), ("r2", "prices"), ("r3", "prices")]
    assert rows[0]["origin"] == "console"
    assert [r["step"] for r in store.run_steps("r2")] == ["ingest", "prices"]
    assert store.run_steps("nope") == []
    assert [r["run_id"] for r in store.recent_run_rows(limit=1)] == ["r3"]


def test_source_facts_shapes(store: Store):
    facts = store.source_facts()
    assert facts["ingested"] == {} and facts["prices"] == {"symbols": 0, "latest": None}
    assert facts["sec"] == {"companies": 0, "latest_filed": None}
    assert facts["accounts_by_origin"] == {} and facts["connections"] == []
    store.record_file("a" * 64, "inbox/positions.csv", "fidelity_positions", 3)
    store.record_file("b" * 64, "snap/live-positions.json", "snaptrade_positions", 4)
    store.record_file("c" * 64, "inbox/history.csv", "fidelity_history", 7)
    store.write_snapshot(_snap("2026-01-02"))
    store.write_prices("AAPL", [PriceBar("2026-01-02", 100.0, 100.0)], "tiingo")
    store.write_prices("KO", [PriceBar("2026-01-03", 50.0, 50.0)], "tiingo")
    store.save_connection("simplefin", "fdc-simplefin", "2026-01-01T00:00:00Z")
    facts = store.source_facts()
    assert facts["ingested"]["fidelity_positions"]["count"] == 1
    assert facts["ingested"]["fidelity_history"]["last"] >= facts["ingested"]["fidelity_positions"]["last"]
    assert facts["prices"] == {"symbols": 2, "latest": "2026-01-03"}
    assert facts["accounts_by_origin"] == {"file": 1}
    assert [c["name"] for c in facts["connections"]] == ["simplefin"]
    assert facts["connections"][0]["last_ok_at"] is None and facts["connections"][0]["last_error"] == ""

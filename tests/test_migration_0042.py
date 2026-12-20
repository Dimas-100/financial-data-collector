"""A version-41 warehouse becomes version 42: `allocation_targets_raw.gate` may say `exiting` (his recorded decision
to sell out of a name), and the rows the table held are still there."""
import shutil
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector import migrate
from financial_data_collector.store import Store

COLUMNS = ["account_key", "account_type", "symbol", "rule", "kind", "target", "held_value", "gap", "side", "top",
           "date", "sources", "note", "maximum", "gate", "reported_after_review"]
ROWS = [("brokerage", "brokerage", "AAPL", "contributions", "pct_of_account", 20.0, 9000.0, 720.0, "short", 5580.0,
         "2026-10-30", '[{"kind": "feed"}]', None, 30.0, "low_conviction", "2026-10-10"),
        ("roth", None, "KO", "trades", "direct_passive_ratio", 1.2, 0.0, None, None, None, None, "[]",
         "no_look_through", 1.5, None, None)]


def _v41(tmp_path: Path) -> Path:
    older = tmp_path / "migrations"
    older.mkdir()
    for p in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.name[:4]) < 42:
            shutil.copy(p, older)
    db = tmp_path / "w.db"
    conn = sqlite3.connect(db)
    migrate.apply_migrations(conn, migrations_dir=older)
    conn.executemany(f"INSERT INTO allocation_targets_raw ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * 16)})", ROWS)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE allocation_targets_raw SET gate = 'exiting' WHERE symbol = 'AAPL'")
    conn.commit()
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 41
    conn.close()
    return db


def test_v41_becomes_v42_with_its_rows_and_the_gate_may_say_exiting(tmp_path: Path):
    s = Store.open(_v41(tmp_path))
    try:
        assert 42 in {r[0] for r in s.query("SELECT version FROM schema_version")}
        for name in ("allocation_targets_raw", "allocation_targets"):      # the same columns, in the same order
            assert [r[1] for r in s.query(f"PRAGMA table_info({name})")] == COLUMNS
            assert [tuple(r) for r in s.query(f"SELECT * FROM {name} ORDER BY account_key")] == ROWS
        s.conn.execute("UPDATE allocation_targets_raw SET gate = 'exiting' WHERE symbol = 'AAPL'")
        assert s.query("SELECT gate FROM allocation_targets WHERE symbol = 'AAPL'")[0][0] == "exiting"
        for column, value in (("gate", "sold"), ("side", "under"), ("gap", -1.0), ("rule", None), ("sources", None)):
            with pytest.raises(sqlite3.IntegrityError):                    # every other rule of the table still holds
                s.conn.execute(f"UPDATE allocation_targets_raw SET {column} = ? WHERE symbol = 'AAPL'", (value,))
        again = list(ROWS[0])
        again[COLUMNS.index("rule")], again[COLUMNS.index("kind")] = "hold", "pct_of_brokerage"
        with pytest.raises(sqlite3.IntegrityError):                        # one row per account and symbol
            s.conn.execute(f"INSERT INTO allocation_targets_raw ({', '.join(COLUMNS)}) "
                           f"VALUES ({', '.join('?' * 16)})", again)
        s.conn.rollback()
        left = {r[0] for r in s.query("SELECT name FROM sqlite_master WHERE name LIKE 'allocation_targets%'")}
        assert left == {"allocation_targets_raw", "allocation_targets"}    # nothing of the rebuild is left behind
    finally:
        s.close()

"""A version-64 warehouse becomes version 65: `allocation_targets_raw.gate` may say `held` (a name he holds after a
broken review: no new money until a review clears it), and the rows the table held are still there."""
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


def _v64(tmp_path: Path) -> Path:
    older = tmp_path / "migrations"
    older.mkdir()
    for p in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.name[:4]) < 65:
            shutil.copy(p, older)
    db = tmp_path / "w.db"
    conn = sqlite3.connect(db)
    migrate.apply_migrations(conn, migrations_dir=older)
    conn.executemany(f"INSERT INTO allocation_targets_raw ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * 16)})", ROWS)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE allocation_targets_raw SET gate = 'held' WHERE symbol = 'AAPL'")
    conn.commit()
    conn.close()
    return db


def test_v64_becomes_v65_with_its_rows_and_the_gate_may_say_held(tmp_path: Path):
    s = Store.open(_v64(tmp_path))
    try:
        assert 65 in {r[0] for r in s.query("SELECT version FROM schema_version")}
        for name in ("allocation_targets_raw", "allocation_targets"):
            assert [r[1] for r in s.query(f"PRAGMA table_info({name})")] == COLUMNS
            assert [tuple(r) for r in s.query(f"SELECT * FROM {name} ORDER BY account_key")] == ROWS
        for code in ("held", "exiting", "review_overdue"):
            s.conn.execute("UPDATE allocation_targets_raw SET gate = ? WHERE symbol = 'AAPL'", (code,))
        with pytest.raises(sqlite3.IntegrityError):
            s.conn.execute("UPDATE allocation_targets_raw SET gate = 'sold' WHERE symbol = 'AAPL'")
        s.conn.rollback()
        left = {r[0] for r in s.query("SELECT name FROM sqlite_master WHERE name LIKE 'allocation_targets%'")}
        assert left == {"allocation_targets_raw", "allocation_targets"}
    finally:
        s.close()

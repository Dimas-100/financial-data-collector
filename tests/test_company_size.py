"""The `company_size` view (migration 0053): one row per symbol, the newest valuation row, with a size group.
Synthetic symbols only."""
from __future__ import annotations

import pytest

from financial_data_collector.store import Store


@pytest.fixture
def store_with_caps(tmp_path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def put(store, symbol, day, cap):
    store.conn.execute("INSERT INTO valuation_daily (symbol, date, close, market_cap) VALUES (?,?,1.0,?)",
                       (symbol, day, cap))
    store.conn.commit()


def sizes(store):
    return {r[0]: (r[1], r[2], r[3]) for r in store.query(
        "SELECT symbol, date, market_cap, size_group FROM company_size")}


def test_size_groups_follow_the_cutoffs(store_with_caps):
    for sym, cap in [("MEGA", 3.3e12), ("LARGE", 9.7e10), ("MID", 2.3e9), ("SMALL", 1.0e9), ("MICRO", 2.0e8)]:
        put(store_with_caps, sym, "2026-12-04", cap)
    got = {k: v[2] for k, v in sizes(store_with_caps).items()}
    assert got == {"MEGA": "mega", "LARGE": "large", "MID": "mid", "SMALL": "small", "MICRO": "micro"}


def test_the_cutoffs_themselves_fall_in_the_bigger_group(store_with_caps):
    for sym, cap in [("A", 2e11), ("B", 1e10), ("C", 2e9), ("D", 3e8)]:
        put(store_with_caps, sym, "2026-12-04", cap)
    got = {k: v[2] for k, v in sizes(store_with_caps).items()}
    assert got == {"A": "mega", "B": "large", "C": "mid", "D": "small"}


def test_a_held_market_cap_gives_no_row(store_with_caps):
    put(store_with_caps, "OK", "2026-12-04", 5e9)
    put(store_with_caps, "NOCAP", "2026-12-04", None)
    put(store_with_caps, "HELD", "2026-12-04", 5e9)
    store_with_caps.conn.execute(
        "INSERT INTO check_findings (check_name, symbol, field, date_from, severity, message, first_seen, last_seen) "
        "VALUES ('x', 'HELD', 'market_cap', '2026-12-01', 'hold', 'held', '2026-12-04', '2026-12-04')")
    store_with_caps.conn.commit()
    assert set(sizes(store_with_caps)) == {"OK"}


def test_only_the_newest_date_per_symbol(store_with_caps):
    put(store_with_caps, "X", "2026-12-01", 3e12)          # an older, mega day
    put(store_with_caps, "X", "2026-12-04", 5e9)           # the newest says mid
    assert sizes(store_with_caps) == {"X": ("2026-12-04", 5e9, "mid")}

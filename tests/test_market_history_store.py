"""The market history tables, their views and the store methods over them (migration 0048). Every close and every
Shiller figure here is made up."""
from pathlib import Path

import pytest

from financial_data_collector.models import IndexClose, MacroObservation, ShillerMonth
from financial_data_collector.store import COUNT_TABLES, HISTORY_TABLES, Store

INDEX = "^GSPC"
T1, T2 = "2026-11-20T22:00:00Z", "2026-11-21T22:00:00Z"

# every `_raw` table is served by the view of the same name without `_raw`
DERIVED_VIEWS = ("history_stats", "history_midterm_path", "history_drawdowns", "history_drawdown_paths",
                 "history_drawdown_odds", "history_cape_fifths", "history_cape_returns", "history_events",
                 "market_today")
PLAIN_VIEWS = ("history_index", "history_index_monthly", "history_cape")

STATS_A = ("cycle", "midterm", "cal_year", "price", 3, 3, 2, 0.38, 0.236667, 0.45, "1954", -0.12, "1962", 0.333333,
           "1950-01-03", "2026-11-20")
STATS_B = ("cycle", "after_vote", "12M", "price", 2, 2, 2, 0.2, 0.2, 0.3, "1954", 0.1, "1958", 0.0,
           "1950-01-03", "2026-11-20")


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _columns(store: Store, name: str) -> list[str]:
    return [r[1] for r in store.query(f"PRAGMA table_info({name})")]


def _stats(store: Store) -> list[tuple]:
    return [tuple(r) for r in store.query("SELECT * FROM history_stats ORDER BY slice")]


def test_migration_creates_views(store):
    views = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type = 'view'")}
    assert set(DERIVED_VIEWS) | set(PLAIN_VIEWS) <= views
    tables = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"market_index_closes", "shiller_monthly"} | {f"{v}_raw" for v in DERIVED_VIEWS} <= tables


def test_source_tables_are_counted(store):
    """The two source tables are in the row counts the console and the status show; the derived ones are not."""
    assert {"market_index_closes", "shiller_monthly"} <= set(COUNT_TABLES) <= set(store.counts())
    assert not set(HISTORY_TABLES) & set(COUNT_TABLES)
    store.write_index_closes(INDEX, [IndexClose("2020-01-31", 1.0), IndexClose("2020-02-03", 2.0)], T1)
    store.write_shiller([ShillerMonth("1871-01", 4.44, 0.26, 0.4, 12.46, None)], T1)
    counts = store.counts()
    assert (counts["market_index_closes"], counts["shiller_monthly"]) == (2, 1)


def test_history_tables_match_the_schema(store):
    """HISTORY_TABLES is the column order the derive step builds its rows in: the table's own, key columns first, and
    the view serves the same columns in the same order."""
    assert set(HISTORY_TABLES) == {f"{v}_raw" for v in DERIVED_VIEWS}
    for table, (cols, n_key) in HISTORY_TABLES.items():
        names = list(cols)
        assert _columns(store, table) == names, table
        assert _columns(store, table.removesuffix("_raw")) == names, table
        key = [r[1] for r in sorted(store.query(f"PRAGMA table_info({table})"), key=lambda r: r[5]) if r[5]]
        assert key == names[:n_key], table


def test_plain_view_columns(store):
    assert _columns(store, "history_index") == ["symbol", "date", "close"]
    assert _columns(store, "history_index_monthly") == ["symbol", "month", "date", "close"]
    assert _columns(store, "history_cape") == ["month", "cape"]


def test_write_index_closes_idempotent(store):
    closes = [IndexClose("2020-01-30", 3283.66), IndexClose("2020-01-31", 3225.52), IndexClose("2020-02-03", 3248.92)]
    assert store.write_index_closes(INDEX, closes, T1) == 3
    assert store.write_index_closes(INDEX, closes, T2) == 0
    assert {r[0] for r in store.query("SELECT fetched_at FROM market_index_closes")} == {T1}    # untouched
    assert store.write_index_closes(INDEX, [IndexClose("2020-01-31", 3225.5)], T2) == 1          # a revised close
    assert store.index_closes(INDEX) == [("2020-01-30", 3283.66), ("2020-01-31", 3225.5), ("2020-02-03", 3248.92)]
    assert [tuple(r) for r in store.query("SELECT date, fetched_at FROM market_index_closes ORDER BY date")] == [
        ("2020-01-30", T1), ("2020-01-31", T2), ("2020-02-03", T1)]
    assert [tuple(r) for r in store.query("SELECT symbol, date, close FROM history_index ORDER BY date")][0] == (
        INDEX, "2020-01-30", 3283.66)


def test_index_closes_are_per_symbol_and_ascending(store):
    assert store.index_closes(INDEX) == [] and store.index_last_date(INDEX) is None
    store.write_index_closes(INDEX, [IndexClose("2020-02-03", 2.0), IndexClose("2020-01-31", 1.0)], T1)
    store.write_index_closes("^OTHER", [IndexClose("2020-03-02", 9.0)], T1)
    assert store.index_closes(INDEX) == [("2020-01-31", 1.0), ("2020-02-03", 2.0)]
    assert store.index_last_date(INDEX) == "2020-02-03" and store.index_last_date("^OTHER") == "2020-03-02"


def test_write_shiller_idempotent(store):
    rows = [ShillerMonth("1871-01", 4.44, 0.26, 0.4, 12.46, None),
            ShillerMonth("1871-10", 4.5, None, None, 12.5, None),
            ShillerMonth("1881-01", 6.19, 0.27, 0.49, 9.42, 18.47)]
    assert store.shiller_rows() == [] and store.shiller_last_month() is None
    assert store.write_shiller(rows, T1) == 3
    assert store.write_shiller(rows, T2) == 0
    assert {r[0] for r in store.query("SELECT fetched_at FROM shiller_monthly")} == {T1}       # untouched
    assert store.shiller_last_month() == "1881-01"
    assert store.shiller_rows() == rows                                                        # month ascending
    assert tuple(store.query("SELECT dividend, earnings, cape FROM shiller_monthly WHERE month = '1871-10'")[0]) == (
        None, None, None)                                                                      # None is NULL
    # a revised figure, and one that arrives where there was none, each rewrite their month and only it
    assert store.write_shiller([ShillerMonth("1871-01", 4.44, 0.26, 0.41, 12.46, None), rows[2]], T2) == 1
    assert store.write_shiller([ShillerMonth("1871-10", 4.5, 0.26, None, 12.5, None)], T2) == 1
    assert store.write_shiller([ShillerMonth("1871-10", 4.5, None, None, 12.5, None)], T2) == 1  # and one taken back
    assert [tuple(r) for r in store.query("SELECT month, fetched_at FROM shiller_monthly ORDER BY month")] == [
        ("1871-01", T2), ("1871-10", T2), ("1881-01", T1)]
    assert [tuple(r) for r in store.query("SELECT month, cape FROM history_cape")] == [("1881-01", 18.47)]


def test_index_monthly_view_last_close(store):
    store.write_index_closes(INDEX, [IndexClose("2020-01-30", 3283.66), IndexClose("2020-01-31", 3225.52),
                                     IndexClose("2020-02-03", 3248.92)], T1)
    store.write_index_closes("^OTHER", [IndexClose("2020-01-15", 9.0)], T1)
    rows = [tuple(r) for r in store.query(
        "SELECT month, date, close FROM history_index_monthly WHERE symbol = ? ORDER BY month", (INDEX,))]
    assert rows == [("2020-01", "2020-01-31", 3225.52), ("2020-02", "2020-02-03", 3248.92)]
    assert [tuple(r) for r in store.query("SELECT * FROM history_index_monthly WHERE symbol = '^OTHER'")] == [
        ("^OTHER", "2020-01", "2020-01-15", 9.0)]


def test_macro_series_reads_one_series_ascending(store):
    assert store.macro_series("GS10") == [] and store.macro_series_has_rows("GS10") is False
    store.write_macro([MacroObservation("GS10", "1962-02-01", 4.04), MacroObservation("GS10", "1962-01-01", 4.08),
                       MacroObservation("TB3MS", "1962-01-01", 2.72)], T1)
    assert store.macro_series("GS10") == [("1962-01-01", 4.08), ("1962-02-01", 4.04)]
    assert store.macro_series_has_rows("GS10") is True and store.macro_series_has_rows("USREC") is False


def test_macro_series_last_date_is_per_series(store):
    assert store.macro_series_last_date("GS10") is None
    store.write_macro([MacroObservation("GS10", "1962-02-01", 4.04), MacroObservation("GS10", "1962-01-01", 4.08),
                       MacroObservation("TB3MS", "1962-03-01", 2.72)], T1)
    assert store.macro_series_last_date("GS10") == "1962-02-01"
    assert store.macro_series_last_date("TB3MS") == "1962-03-01" and store.macro_series_last_date("USREC") is None


def test_replace_market_history_exact(store):
    key = lambda row: row[:4]                                     # noqa: E731  (tab, slice, horizon, basis)
    assert store.replace_market_history({"history_stats_raw": {key(STATS_A): STATS_A, key(STATS_B): STATS_B}}) == 2
    assert _stats(store) == [STATS_B, STATS_A]
    before = store.conn.total_changes
    assert store.replace_market_history({"history_stats_raw": {key(STATS_A): STATS_A, key(STATS_B): STATS_B}}) == 2
    assert store.conn.total_changes == before                     # rows already right are not rewritten
    assert store.replace_market_history({"history_stats_raw": {key(STATS_B): STATS_B}}) == 1
    assert _stats(store) == [STATS_B]


def test_replace_market_history_unknown_table(store):
    key = STATS_B[:4]
    store.replace_market_history({"history_stats_raw": {key: STATS_B}})
    with pytest.raises(ValueError, match="market_index_closes"):   # a source table is not a derived one
        store.replace_market_history({"history_stats_raw": {}, "market_index_closes": {}})
    assert _stats(store) == [STATS_B]                              # nothing was replaced: the name is checked first


def test_replace_market_history_leaves_other_tables(store):
    """A table the call does not name keeps its rows. A one-column key is the bare value."""
    today = ("^GSPC", "2026-11-20", 100.0) + (None,) * 22
    event = ("recession", "2020-02-01", "2020-04-01", None, None, None, None, None, "2020-02-19", "2020-03-23",
             -0.339, 1, "NBER")
    assert store.replace_market_history({
        "market_today_raw": {"^GSPC": today},
        "history_events_raw": {event[:2]: event},
        "history_drawdown_odds_raw": {(-0.1, -0.2): (-0.1, -0.2, 5, 3)},
    }) == 3
    assert store.replace_market_history({"history_drawdown_odds_raw": {}}) == 0
    assert [tuple(r) for r in store.query("SELECT * FROM market_today")] == [today]
    assert [tuple(r) for r in store.query("SELECT * FROM history_events")] == [event]
    assert store.query("SELECT depth FROM history_events")[0][0] == -0.339
    assert store.query("SELECT COUNT(*) FROM history_drawdown_odds")[0][0] == 0


# ---- the clock of Shiller's file: when a file of a kind was last read, whatever it changed ----

def test_last_file_at_is_the_newest_of_its_kind(store):
    assert store.last_file_at("shiller") is None
    store.record_file("a" * 64, "inbox/ie_data.xls", "shiller", 1860, at="2026-10-01T12:00:00Z")
    store.record_file("b" * 64, "https://example.com/", "shiller", 1, at="2026-10-27T12:00:00Z")
    store.record_file("c" * 64, "inbox/positions.csv", "fidelity_positions", 4, at="2026-11-20T12:00:00Z")
    assert store.last_file_at("shiller") == "2026-10-27T12:00:00Z"
    assert store.last_file_at("fidelity_history") is None


def test_the_same_file_read_again_moves_its_stamp(store):
    store.record_file("a" * 64, "https://example.com/", "shiller", 1860, at="2026-10-01T12:00:00Z")
    store.record_file("a" * 64, "https://example.com/", "shiller", 0, at="2026-10-27T12:00:00Z")
    assert store.last_file_at("shiller") == "2026-10-27T12:00:00Z"
    assert store.query("SELECT COUNT(*) FROM ingested_files")[0][0] == 1


def test_record_file_without_a_stamp_uses_the_clock(store):
    store.record_file("a" * 64, "inbox/ie_data.xls", "shiller", 2)
    assert store.last_file_at("shiller")[:2] == "20" and store.last_file_at("shiller").endswith("Z")

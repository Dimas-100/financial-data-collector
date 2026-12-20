"""The engine step publishes every final close with its split- and dividend-adjusted value (`adjusted_closes`,
migration 0060): the series every price window reads, so a reader outside the collector never re-derives it and
never reads the spliced `prices.adj_close`."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import engine
from financial_data_collector.models import PriceBar
from financial_data_collector.store import COUNT_TABLES, Store

NOW_S = "2026-10-30T12:00:00Z"
CHECKED = "2026-10-30T12:05:00Z"
FETCHED = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
END = "2026-10-29"


@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    return C.load_config(tmp_path)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path)
    yield s
    s.close()


def _weekdays(end: str, n: int) -> list[str]:
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def _bars(store: Store, symbol: str, n: int = 30, last_dividend: float = 0.0) -> list[str]:
    """n weekday bars at 100 ending END, the newest carrying `last_dividend`. Returns the dates."""
    dates = _weekdays(END, n)
    bars = [PriceBar(d, 100.0, 100.0, last_dividend if i == n - 1 else 0.0, 1.0) for i, d in enumerate(dates)]
    store.upsert_security(symbol, asset_type="stock", first_seen="2025-01-01")
    store.write_prices(symbol, bars, "tiingo", fetched_at=FETCHED)
    return dates


def _cover(store: Store) -> None:
    store.log_run("r1", "derive", "ok", 0, "", NOW_S, NOW_S, "manual")
    store.check_log_run("c-r1", started_at=NOW_S, finished_at=CHECKED, derive_run_id="r1",
                        checks_run=8, holds=0, warns=0, error=None)


def _rows(store: Store, symbol: str) -> dict[str, tuple[float, float]]:
    return {r["date"]: (r["close"], r["adj_close"]) for r in store.query(
        "SELECT date, close, adj_close FROM adjusted_closes WHERE symbol = ? ORDER BY date", (symbol,))}


def test_view_has_its_columns(store):
    cur = store.conn.execute("SELECT * FROM adjusted_closes LIMIT 0")
    assert [d[0] for d in cur.description] == ["symbol", "date", "close", "adj_close"]
    assert "adjusted_closes_raw" in COUNT_TABLES


def test_engine_writes_dividend_adjusted_closes(store, cfg):
    dates = _bars(store, "AAA", last_dividend=1.0)
    _cover(store)
    engine.run(store, cfg)
    rows = _rows(store, "AAA")
    assert len(rows) == len(dates)
    assert rows[dates[-1]] == (100.0, 100.0)                    # the ex-date itself is not scaled
    assert rows[dates[0]] == (100.0, 99.0)                      # every earlier close: (100 - 1) / 100
    assert rows[dates[-2]] == (100.0, 99.0)


def test_held_day_has_no_row(store, cfg):
    dates = _bars(store, "AAA", last_dividend=1.0)
    store.check_record("prices2", [Finding("prices2", "AAA", "close", dates[1], dates[1], "hold", "held for a test")],
                       NOW_S)
    _cover(store)
    engine.run(store, cfg)
    rows = _rows(store, "AAA")
    assert dates[1] not in rows
    assert rows[dates[0]] == (100.0, 99.0)                      # the dividend after the held day still applies


def test_a_symbol_no_longer_scored_loses_its_rows(store, cfg):
    _bars(store, "AAA")
    _cover(store)
    engine.run(store, cfg)
    assert _rows(store, "AAA")
    store.conn.execute("UPDATE securities SET parked_reason = 'test' WHERE symbol = 'AAA'")
    store.conn.commit()
    engine.run(store, cfg)
    assert _rows(store, "AAA") == {}

import json
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.collectors import prices as P
from financial_data_collector.http import HttpError
from financial_data_collector.models import PriceBar
from financial_data_collector.store import Store

TIINGO_AAPL = [
    {"date": "2026-01-02T00:00:00.000Z", "close": 100.0, "adjClose": 99.5, "divCash": 0.0, "splitFactor": 1.0},
    {"date": "2026-01-05T00:00:00.000Z", "close": 102.0, "adjClose": 101.5, "divCash": 0.25, "splitFactor": 1.0},
    {"date": "2026-01-06T00:00:00.000Z", "close": 51.0, "adjClose": 51.0, "divCash": 0.0, "splitFactor": 2.0},
]


def test_next_start():
    assert P.next_start(None, date(2026, 1, 15), 5) == "2021-01-15"
    assert P.next_start("2026-01-10", date(2026, 1, 15), 5) == "2026-01-05"     # re-fetch the trailing window so partial bars get corrected


def test_tiingo_bars_parses_and_sends_token():
    seen = {}

    def fetch(url, headers):
        seen["url"], seen["headers"] = url, headers
        return json.dumps(TIINGO_AAPL).encode()

    bars = P.tiingo_bars("BRK.B", "2026-01-01", "tok", fetch)
    assert "tiingo/daily/BRK-B/prices" in seen["url"] and "startDate=2026-01-01" in seen["url"]
    assert seen["headers"]["Authorization"] == "Token tok"
    assert bars[0] == PriceBar("2026-01-02", 100.0, 99.5, 0.0, 1.0)
    assert bars[2].split_factor == 2.0 and bars[1].dividend == 0.25


@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    (tmp_path / ".env").write_text("TIINGO_API_TOKEN=tok\n")
    return C.load_config(tmp_path)


def test_collect_prices_fallback_and_no_data(cfg, tmp_path: Path):
    store = Store.open(cfg.db_path)
    for s in ("AAPL", "KO", "VTI"):
        store.upsert_security(s, first_seen="2026-01-01")
    store.write_prices("AAPL", [PriceBar("2026-01-01", 99.0, 99.0)], "tiingo")

    def fetch(url, headers):
        if "/AAPL/" in url:
            assert "startDate=2025-12-27" in url          # last stored 2026-01-01 minus the 5-day refresh window
            return json.dumps(TIINGO_AAPL).encode()
        raise HttpError(404, url)

    def yf(symbol, start):
        return [PriceBar("2026-01-02", 60.0, 60.0)] if symbol == "KO" else []

    slept = []
    results = P.collect_prices(store, ["AAPL", "KO", "VTI"], cfg, fetch=fetch, today=date(2026, 1, 15), yf=yf, sleep=slept.append)
    by = {r.symbol: r for r in results}
    assert (by["AAPL"].source, by["AAPL"].rows) == ("tiingo", 3)
    assert (by["KO"].source, by["KO"].rows) == ("yfinance", 1)
    assert by["VTI"].rows == 0 and by["VTI"].source is None and "no bars" in by["VTI"].message
    assert store.query("SELECT COUNT(*) FROM prices WHERE symbol='AAPL'")[0][0] == 4
    assert store.query("SELECT price_source FROM securities WHERE symbol='KO'")[0][0] == "yfinance"
    assert slept and all(s == 0.5 for s in slept)
    store.close()


def test_collect_prices_refetches_trailing_window(cfg):
    store = Store.open(cfg.db_path)
    store.upsert_security("AAPL", first_seen="2026-01-01")
    store.write_prices("AAPL", [PriceBar("2026-01-15", 99.0, 99.0)], "tiingo")
    calls = []
    results = P.collect_prices(store, ["AAPL"], cfg, fetch=lambda u, h: calls.append(u) or b"[]", today=date(2026, 1, 15), yf=lambda s, d: [], sleep=lambda s: None)
    assert len(calls) == 1 and "startDate=2026-01-10" in calls[0]
    assert results[0].message == "no new bars" and results[0].failed is False
    store.close()


def test_collect_prices_without_token_uses_yfinance_only(cfg, tmp_path: Path):
    cfg.tiingo_token = None
    store = Store.open(cfg.db_path)
    store.upsert_security("AAPL", first_seen="2026-01-01")
    calls = []
    results = P.collect_prices(store, ["AAPL"], cfg, fetch=lambda u, h: calls.append(u), today=date(2026, 1, 15), yf=lambda s, d: [PriceBar("2026-01-02", 1.0, 1.0)], sleep=lambda s: None)
    assert calls == [] and results[0].source == "yfinance"
    store.close()


def test_collect_prices_reports_no_new_bars_when_history_exists(cfg):
    store = Store.open(cfg.db_path)
    store.upsert_security("AAPL", first_seen="2026-01-01")
    store.write_prices("AAPL", [PriceBar("2026-01-13", 99.0, 99.0)], "tiingo")
    results = P.collect_prices(store, ["AAPL"], cfg, fetch=lambda u, h: b"[]", today=date(2026, 1, 15), yf=lambda s, d: [], sleep=lambda s: None)
    assert results[0].rows == 0 and results[0].message == "no new bars"
    store.close()


def test_provider_errors_mark_result_failed(cfg):
    store = Store.open(cfg.db_path)
    store.upsert_security("AAPL", first_seen="2026-01-01")

    def boom(url, headers):
        raise HttpError(503, url)

    def yf_boom(symbol, start):
        raise RuntimeError("rate limited")

    r = P.collect_prices(store, ["AAPL"], cfg, fetch=boom, today=date(2026, 1, 15), yf=yf_boom, sleep=lambda s: None)[0]
    assert r.rows == 0 and r.failed is True and "503" in r.message and "rate limited" in r.message
    r2 = P.collect_prices(store, ["AAPL"], cfg, fetch=lambda u, h: b"[]", today=date(2026, 1, 15), yf=lambda s, d: [], sleep=lambda s: None)[0]
    assert r2.failed is False and "no bars" in r2.message
    store.close()


def test_collect_prices_reports_progress(cfg):
    store = Store.open(cfg.db_path)
    for s in ("AAPL", "KO"):
        store.upsert_security(s, first_seen="2026-01-01")
    seen = []
    P.collect_prices(store, ["AAPL", "KO"], cfg, fetch=lambda u, h: b"[]", today=date(2026, 1, 15), yf=lambda s, d: [],
                     sleep=lambda s: None, progress=seen.append)
    assert seen == ["1/2 AAPL", "2/2 KO"]
    store.close()


def test_bar_fetched_before_close_is_not_final():
    ny = ZoneInfo("America/New_York")
    assert not P.is_final("2026-10-30", datetime(2026, 10, 30, 15, 37, tzinfo=ny))
    assert P.is_final("2026-10-30", datetime(2026, 10, 30, 16, 15, tzinfo=ny))
    assert P.is_final("2026-10-29", datetime(2026, 10, 30, 9, 0, tzinfo=ny))


def test_later_fetch_makes_a_bar_final(tmp_path: Path):
    store = Store.open(tmp_path / "w.db")
    bar = PriceBar("2026-10-30", 10.0, 10.0)
    store.write_prices("KO", [bar], "yfinance", fetched_at=datetime(2026, 10, 30, 19, 37, tzinfo=timezone.utc))
    assert store.query("SELECT final FROM prices")[0][0] == 0
    store.write_prices("KO", [bar], "tiingo", fetched_at=datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc))
    assert tuple(store.query("SELECT final, source, fetched_at FROM prices")[0]) == (1, "tiingo", "2026-10-31T12:00:00Z")
    store.close()


def test_write_prices_without_a_time_writes_final(tmp_path: Path):
    store = Store.open(tmp_path / "w.db")
    store.write_prices("KO", [PriceBar("2026-10-30", 10.0, 10.0)], "tiingo")
    assert tuple(store.query("SELECT final, fetched_at FROM prices")[0]) == (1, None)
    store.close()


def test_collect_prices_marks_a_daytime_bar_not_final(cfg):
    store = Store.open(cfg.db_path)
    ny = ZoneInfo("America/New_York")
    now = datetime(2026, 10, 30, 15, 37, tzinfo=ny)
    P.collect_prices(store, ["AAPL"], cfg, fetch=lambda u, h: b"[]", today=now.date(), now=now,
                     yf=lambda s, d: [PriceBar("2026-10-29", 9.0, 9.0), PriceBar("2026-10-30", 10.0, 10.0)], sleep=lambda s: None)
    rows = {r["date"]: r["final"] for r in store.query("SELECT date, final FROM prices")}
    assert rows == {"2026-10-29": 1, "2026-10-30": 0}
    assert store.prices_series("AAPL", final_only=True) == [("2026-10-29", 9.0, 0.0, 1.0, "yfinance",
                                                             "2026-10-30T19:37:00Z")]
    assert len(store.prices_series("AAPL")) == 2
    store.close()


def test_migration_backfills_final_except_newest_date(tmp_path: Path):
    import sqlite3
    from financial_data_collector import migrate
    mig = tmp_path / "m"
    mig.mkdir()
    for p in sorted(migrate.MIGRATIONS_DIR.glob("*.sql")):
        if p.name < "0011":
            (mig / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
    conn = sqlite3.connect(tmp_path / "w.db")
    migrate.apply_migrations(conn, mig)
    conn.executemany("INSERT INTO prices (symbol, date, close, adj_close, source) VALUES (?,?,?,?,?)",
                     [("KO", "2026-10-29", 1.0, 1.0, "t"), ("KO", "2026-10-30", 1.0, 1.0, "t"), ("PEP", "2026-10-29", 1.0, 1.0, "t")])
    conn.commit()
    migrate.apply_migrations(conn)
    got = conn.execute("SELECT symbol, date, final FROM prices ORDER BY 1, 2").fetchall()
    assert got == [("KO", "2026-10-29", 1), ("KO", "2026-10-30", 0), ("PEP", "2026-10-29", 1)]
    conn.close()


# ---- the last completed session and Alpaca's closes (the audit of 2026-12-02: Tiingo answered the 17:00 run with
# the day before, and its free limit stopped it after 50 symbols, so half the book sat on an older close while
# Alpaca's bars already held the day's final ones)

NY = ZoneInfo("America/New_York")


def test_last_session_waits_for_the_close_and_skips_holidays():
    at = lambda y, m, d, h, mi=0: datetime(y, m, d, h, mi, tzinfo=NY)
    assert P.last_session(at(2026, 12, 2, 17, 0)) == date(2026, 12, 2)
    assert P.last_session(at(2026, 12, 2, 9, 0)) == date(2026, 12, 1)       # before its close: the day before
    assert P.last_session(at(2026, 11, 26, 18, 0)) == date(2026, 11, 25)    # Thanksgiving
    assert P.last_session(at(2026, 11, 30, 10, 0)) == date(2026, 11, 27)    # Monday morning: Friday


def _alpaca(bars_by_symbol, seen=None):
    def fetch(url, headers):
        if "data.alpaca.markets" not in url:
            raise HttpError(404, url)
        if seen is not None:
            seen.append(url)
        assert headers["APCA-API-KEY-ID"] == "kid"
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(url).query)
        assert q["adjustment"] == ["raw"]                 # prices holds closes as traded
        syms = q["symbols"][0].split(",")
        return json.dumps({"bars": {s: [{"t": f"{d}T05:00:00Z", "o": c, "h": c, "l": c, "c": c, "v": 10}
                                        for d, c in bars_by_symbol.get(s, [])] for s in syms}}).encode()
    return fetch


def test_alpaca_fills_the_session_tiingo_had_not_published(cfg):
    store = Store.open(cfg.db_path)
    for s, kind in (("GOOGL", "stock"), ("FXAIX", "mutual_fund")):
        store.upsert_security(s, first_seen="2026-01-01", asset_type=kind)
        store.write_prices(s, [PriceBar("2026-11-30", 100.0, 100.0)], "tiingo")
    tiingo_old = [{"date": "2026-12-01T00:00:00.000Z", "close": 101.0, "adjClose": 101.0}]

    def fetch(url, headers):
        if "tiingo" in url:
            return json.dumps(tiingo_old).encode()
        return _alpaca({"GOOGL": [("2026-12-01", 101.0), ("2026-12-02", 99.0)]})(url, headers)

    now = datetime(2026, 12, 2, 22, 0, tzinfo=timezone.utc)          # 17:00 New York
    results = P.collect_prices(store, ["FXAIX", "GOOGL"], cfg, fetch=fetch, today=now.date(), now=now,
                               yf=lambda s, d: [], sleep=lambda s: None, alpaca=("kid", "sec"))
    by = {r.symbol: r for r in results}
    row = store.query("SELECT close, adj_close, dividend, split_factor, source, final FROM prices "
                      "WHERE symbol='GOOGL' AND date='2026-12-02'")
    assert [tuple(r) for r in row] == [(99.0, 99.0, 0.0, 1.0, "alpaca", 1)]
    assert by["GOOGL"].filled == ["2026-12-02"] and "alpaca: 2026-12-02" in by["GOOGL"].message
    # Tiingo's own 12-01 row stays Tiingo's: Alpaca only fills what is missing
    assert [tuple(r) for r in store.query("SELECT source FROM prices WHERE symbol='GOOGL' AND date='2026-12-01'")] == [("tiingo",)]
    # a mutual fund has no exchange bars: it is never asked of Alpaca and waits for its NAV
    assert by["FXAIX"].filled == [] and by["FXAIX"].stale
    store.close()


def _fund(store, last="2026-11-30"):
    store.upsert_security("FXAIX", first_seen="2026-01-01", asset_type="mutual_fund")
    store.write_prices("FXAIX", [PriceBar(last, 255.59, 255.59)], "tiingo")


def test_yahoo_fills_a_fund_s_nav_when_tiingo_has_not_published_it(cfg):
    """Live 2026-12-02: at 19:00, 20:30 and 21:13 Tiingo answered for FXAIX with the day before, so Yahoo, which
    had the day's NAV by then, was never asked and the index fund sat a session behind all evening."""
    store = Store.open(cfg.db_path)
    _fund(store)
    asked: list[tuple[str, str]] = []

    def fetch(url, headers):
        assert "tiingo" in url                                       # a fund is never asked of Alpaca
        return json.dumps([{"date": "2026-12-01T00:00:00.000Z", "close": 257.68, "adjClose": 257.68}]).encode()

    def yf(symbol, start):
        asked.append((symbol, start))
        return [PriceBar("2026-12-01", 999.0, 999.0), PriceBar("2026-12-02", 257.61, 257.61),
                PriceBar("2026-12-03", 1.0, 1.0)]                    # only the missing sessions are taken

    now = datetime(2026, 12, 3, 1, 30, tzinfo=timezone.utc)          # 20:30 New York on the 2nd
    results = P.collect_prices(store, ["FXAIX"], cfg, fetch=fetch, today=date(2026, 12, 2), now=now, yf=yf,
                               sleep=lambda s: None, alpaca=("kid", "sec"))
    assert asked == [("FXAIX", "2026-12-02")]                        # from the day after Tiingo's newest close
    assert [tuple(r) for r in store.query("SELECT date, close, source, final FROM prices WHERE symbol='FXAIX' "
                                          "ORDER BY date")] == [
        ("2026-11-30", 255.59, "tiingo", 1), ("2026-12-01", 257.68, "tiingo", 1), ("2026-12-02", 257.61, "yfinance", 1)]
    r = results[0]
    assert r.nav_filled == ["2026-12-02"] and not r.stale and "yfinance: 2026-12-02" in r.message
    msg, status = P.summarize(results)
    assert status == "ok" and "Yahoo filled a fund's NAV for 1: FXAIX" in msg
    store.close()


def test_yahoo_is_not_asked_twice_and_a_fund_with_no_nav_yet_waits(cfg):
    store = Store.open(cfg.db_path)
    _fund(store, last="2026-12-01")
    asked: list[str] = []

    def fetch(url, headers):
        return json.dumps([]).encode()                               # Tiingo has nothing new: Yahoo is the provider

    def yf(symbol, start):
        asked.append(start)
        return []                                                    # no NAV for the 2nd yet

    now = datetime(2026, 12, 2, 23, 30, tzinfo=timezone.utc)         # 18:30 New York
    results = P.collect_prices(store, ["FXAIX"], cfg, fetch=fetch, today=date(2026, 12, 2), now=now, yf=yf,
                               sleep=lambda s: None)
    assert len(asked) == 1                                           # asked once, as the provider; not again to fill
    assert results[0].stale and results[0].expected and results[0].nav_filled == []
    assert P.summarize(results) == ("0 symbols updated; waiting on a fund's NAV: FXAIX", "ok")
    store.close()


def test_a_stock_or_a_long_dead_fund_is_never_asked_of_yahoo_to_fill(cfg):
    store = Store.open(cfg.db_path)
    store.upsert_security("GOOGL", first_seen="2026-01-01", asset_type="stock")
    store.write_prices("GOOGL", [PriceBar("2026-12-01", 100.0, 100.0)], "tiingo")
    store.upsert_security("OLDFX", first_seen="2026-01-01", asset_type="mutual_fund")
    store.write_prices("OLDFX", [PriceBar("2026-10-01", 10.0, 10.0)], "tiingo")
    asked: list[str] = []

    def fetch(url, headers):
        if "tiingo" in url:
            return json.dumps([]).encode()
        return _alpaca({})(url, headers)

    def yf(symbol, start):
        asked.append(symbol)
        return []

    now = datetime(2026, 12, 3, 1, 30, tzinfo=timezone.utc)
    P.collect_prices(store, ["GOOGL", "OLDFX"], cfg, fetch=fetch, today=date(2026, 12, 2), now=now, yf=yf,
                     sleep=lambda s: None, alpaca=("kid", "sec"))
    assert asked == ["GOOGL", "OLDFX"]             # once each, as the provider after Tiingo's empty answer; no fill call
    store.close()


def test_a_failing_yahoo_fill_leaves_the_fund_stale_and_says_so(cfg):
    store = Store.open(cfg.db_path)
    _fund(store)

    def fetch(url, headers):
        return json.dumps([{"date": "2026-12-01T00:00:00.000Z", "close": 257.68, "adjClose": 257.68}]).encode()

    def yf(symbol, start):
        raise RuntimeError("Yahoo is down")

    now = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)           # 22:00 New York: past the hour a NAV is due
    results = P.collect_prices(store, ["FXAIX"], cfg, fetch=fetch, today=date(2026, 12, 2), now=now, yf=yf,
                               sleep=lambda s: None)
    assert results[0].stale and not results[0].expected and "yfinance: RuntimeError" in results[0].message
    assert P.summarize(results)[1] == "warning"
    store.close()


def test_alpaca_is_not_asked_when_every_close_is_in(cfg):
    store = Store.open(cfg.db_path)
    store.upsert_security("MSFT", first_seen="2026-01-01", asset_type="stock")
    seen: list[str] = []

    def fetch(url, headers):
        if "tiingo" in url:
            return json.dumps([{"date": "2026-12-02T00:00:00.000Z", "close": 5.0, "adjClose": 5.0}]).encode()
        return _alpaca({}, seen)(url, headers)

    now = datetime(2026, 12, 2, 22, 0, tzinfo=timezone.utc)
    P.collect_prices(store, ["MSFT"], cfg, fetch=fetch, today=now.date(), now=now, yf=lambda s, d: [],
                     sleep=lambda s: None, alpaca=("kid", "sec"))
    assert seen == []
    store.close()


def test_tiingo_stops_being_asked_after_its_limit(cfg):
    store = Store.open(cfg.db_path)
    syms = ["AAA", "BBB", "CCC"]
    for s in syms:
        store.upsert_security(s, first_seen="2026-01-01", asset_type="stock")
    asked: list[str] = []

    def fetch(url, headers):
        asked.append(url)
        raise HttpError(429, url)

    now = datetime(2026, 12, 2, 22, 0, tzinfo=timezone.utc)
    results = P.collect_prices(store, syms, cfg, fetch=fetch, today=now.date(), now=now,
                               yf=lambda s, d: [PriceBar("2026-12-02", 1.0, 1.0)], sleep=lambda s: None)
    assert len(asked) == 1                                           # one 429 is enough for the run
    assert [r.source for r in results] == ["yfinance"] * 3
    assert all(r.limited for r in results)
    store.close()


def _r(sym, **kw):
    rows = kw.pop("rows", 1)
    return P.PriceResult(sym, kw.pop("source", "tiingo" if rows else None), rows, kw.pop("message", ""), **kw)


def test_summary_names_every_switch_and_what_is_still_missing():
    msg, status = P.summarize([
        _r("AAA"), _r("BBB", source="yfinance", limited=True),
        _r("GOOGL", source="tiingo", filled=["2026-12-02"], rows=2),
        _r("FXAIX", rows=0, message="no new bars", stale=True, expected=True),
    ])
    assert status == "ok"
    assert msg == ("3 symbols updated; Tiingo's limit reached: 1 from yfinance; "
                   "Alpaca filled the last session for 1: GOOGL; waiting on a fund's NAV: FXAIX")


def test_a_symbol_left_without_the_last_close_is_a_warning():
    msg, status = P.summarize([_r("AAA"), _r("DIS", rows=0, message="no new bars", stale=True)])
    assert status == "warning"
    assert msg.endswith("no close for the last session: DIS")


def test_every_symbol_failing_is_still_an_error():
    _msg, status = P.summarize([_r("AAA", rows=0, failed=True, message="tiingo: HTTP 500"),
                                _r("BBB", rows=0, failed=True, message="tiingo: HTTP 500")])
    assert status == "error"


def test_a_known_missing_dividend_is_put_back_and_kept(cfg, tmp_path):
    store = Store.open(cfg.db_path)
    store.write_prices("FXAIX", [PriceBar("2026-07-10", 263.26, 263.26), PriceBar("2026-07-13", 261.0, 261.0)], "tiingo")
    fixes = tmp_path / "fixes.csv"
    fixes.write_text('symbol,date,dividend,source\nFXAIX,2026-07-10,0.695,"a note"\nVTI,2026-01-02,0.5,"none stored"\n')
    assert P.apply_dividend_fixes(store, P.read_dividend_fixes(fixes)) == ["FXAIX 2026-07-10"]
    assert store.query("SELECT dividend FROM prices WHERE symbol='FXAIX' AND date='2026-07-10'")[0][0] == 0.695
    # a provider rewriting the row with no dividend is put right again; one with its own dividend is left alone
    store.write_prices("FXAIX", [PriceBar("2026-07-10", 263.26, 263.26)], "tiingo")
    assert P.apply_dividend_fixes(store, P.read_dividend_fixes(fixes)) == ["FXAIX 2026-07-10"]
    store.write_prices("FXAIX", [PriceBar("2026-07-10", 263.26, 263.26, 0.7)], "tiingo")
    assert P.apply_dividend_fixes(store, P.read_dividend_fixes(fixes)) == []
    store.close()


def test_the_shipped_fixes_read():
    rows = P.read_dividend_fixes(P.DIVIDEND_FIXES)
    assert ("FXAIX", "2026-07-10", 0.695) in rows

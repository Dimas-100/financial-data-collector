"""The `bars` step (collectors/bars.py): parsing, paging, the refresh window, a split restating the history, funds left
out, and a key that never reaches a message. Every symbol and price here is made up."""
import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from financial_data_collector.collectors import bars
from financial_data_collector.store import Store

NOW = datetime(2026, 11, 14, 14, 0, tzinfo=timezone.utc)     # a Saturday morning: every bar below is final
KEY, SECRET = "PKFAKEKEYID1234567890", "fakesecretvalue0987654321abcdef"


def bar(day: str, c: float, o=None, h=None, l=None, v=1000) -> dict:
    o = c if o is None else o
    return {"t": f"{day}T05:00:00Z", "o": o, "h": h or max(o, c) + 1, "l": l or min(o, c) - 1, "c": c, "v": v,
            "n": 12, "vw": c}


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store.open(tmp_path / "w.db")
    for sym, kind in (("AAA", "stock"), ("BBB", "etf"), ("FFF", "mutual_fund")):
        s.upsert_security(sym, asset_type=kind, first_seen="2026-01-01")
    return s


class Feed:
    """A fake Alpaca bars endpoint: `answer(params)` -> page dict; records every URL and header."""

    def __init__(self, answer, fail=False):
        self.answer, self.fail, self.urls, self.headers = answer, fail, [], []

    def __call__(self, url, headers):
        self.urls.append(url)
        self.headers.append(headers)
        if self.fail:
            raise RuntimeError(f"boom {KEY} {SECRET}")
        return json.dumps(self.answer({k: v[0] for k, v in parse_qs(urlsplit(url).query).items()})).encode()


def test_parse_bar_dates_in_new_york_and_drops_broken_bars():
    assert bars.parse_bar(bar("2026-11-13", 10.0))[0] == "2026-11-13"
    assert bars.parse_bar({"t": "2026-07-01T04:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 5})[0] == "2026-07-01"
    assert bars.parse_bar({"t": "2026-11-13T05:00:00Z", "o": 1, "h": 1, "l": 2, "c": 1, "v": 5}) is None   # h < l
    assert bars.parse_bar({"t": "2026-11-13T05:00:00Z", "o": 1, "h": 2, "l": 1, "v": 5}) is None           # no close
    assert bars.parse_bar({"t": "nope", "o": 1, "h": 2, "l": 1, "c": 1, "v": 5}) is None
    assert bars.parse_bar({"t": "2026-11-13T05:00:00Z", "o": 0, "h": 2, "l": 0, "c": 1, "v": 5}) is None   # zero price


def test_chart_symbols_leave_out_funds(store):
    assert bars.chart_symbols(store, ["AAA", "BBB", "FFF", "NEW"]) == ["AAA", "BBB", "NEW"]


def test_first_run_reads_from_2016_and_follows_pages(store):
    pages = {None: {"bars": {"AAA": [bar("2016-01-04", 10)]}, "next_page_token": "p2"},
             "p2": {"bars": {"AAA": [bar("2016-01-05", 11)], "BBB": [bar("2016-01-05", 20)]}, "next_page_token": None}}
    feed = Feed(lambda q: pages[q.get("page_token")])
    res = bars.collect_bars(store, ["AAA", "BBB"], KEY, SECRET, feed, NOW)
    q = parse_qs(urlsplit(feed.urls[0]).query)
    assert q["start"] == ["2016-01-01"] and q["adjustment"] == ["split"] and q["timeframe"] == ["1Day"]
    assert feed.headers[0] == {"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET}
    assert res.rows == 3 and sorted(res.updated) == ["AAA", "BBB"] and not res.error
    row = store.conn.execute("SELECT open, high, low, close, volume, source, final FROM daily_bars "
                             "WHERE symbol = 'AAA' AND date = '2016-01-05'").fetchone()
    assert tuple(row) == (11, 12, 10, 11, 1000, "alpaca", 1)


def test_a_later_run_rereads_the_last_week_only(store):
    store.write_daily_bars("AAA", [("2026-11-10", 1, 2, 1, 1.5, 9, None, None)], "alpaca", NOW)
    feed = Feed(lambda q: {"bars": {"AAA": [bar("2026-11-10", 1.5), bar("2026-11-13", 2)]}})
    res = bars.collect_bars(store, ["AAA"], KEY, SECRET, feed, NOW)
    assert parse_qs(urlsplit(feed.urls[0]).query)["start"] == ["2026-11-03"]
    assert res.updated == ["AAA"] and res.restated == []
    assert store.daily_bars_last("AAA") == "2026-11-13"


def test_a_split_restates_the_whole_history(store):
    store.write_daily_bars("AAA", [("2016-01-04", 100, 101, 99, 100, 9, None, None),
                                   ("2026-11-10", 100, 101, 99, 100, 9, None, None)], "alpaca", NOW)

    def answer(q):   # after a 2-for-1, every old close is halved
        if q["start"] == "2016-01-01":
            return {"bars": {"AAA": [bar("2016-01-04", 50), bar("2026-11-10", 50), bar("2026-11-13", 51)]}}
        return {"bars": {"AAA": [bar("2026-11-10", 50), bar("2026-11-13", 51)]}}

    res = bars.collect_bars(store, ["AAA"], KEY, SECRET, Feed(answer), NOW)
    assert res.restated == ["AAA"]
    assert store.daily_bars_closes("AAA", "2000-01-01") == {"2016-01-04": 50, "2026-11-10": 50, "2026-11-13": 51}


def test_a_bar_fetched_mid_session_is_not_final(store):
    mid = datetime(2026, 11, 13, 17, 0, tzinfo=timezone.utc)    # 12:00 New York on the bar's own day
    bars.collect_bars(store, ["AAA"], KEY, SECRET, Feed(lambda q: {"bars": {"AAA": [bar("2026-11-13", 2)]}}), mid)
    assert store.conn.execute("SELECT final FROM daily_bars WHERE symbol = 'AAA'").fetchone()[0] == 0


def test_a_symbol_with_nothing_is_named_and_a_failure_hides_the_key(store):
    res = bars.collect_bars(store, ["AAA", "ZZZ"], KEY, SECRET,
                            Feed(lambda q: {"bars": {"AAA": [bar("2026-11-13", 2)]}}), NOW)
    assert res.nodata == ["ZZZ"]
    res = bars.collect_bars(store, ["BBB"], KEY, SECRET, Feed(None, fail=True), NOW)
    assert res.error and KEY not in res.error and SECRET not in res.error and res.updated == []


def test_the_sync_step_skips_without_a_key(store, monkeypatch):
    from financial_data_collector import sync
    from financial_data_collector.config import ConfigError

    class Cfg:
        apca_key_id = apca_secret = None
    with pytest.raises(ConfigError):
        sync._step_bars(store, Cfg(), fetch=None, now=NOW, progress=lambda _: None)
    assert "bars" in sync.STEPS and sync.STEPS.index("bars") == sync.STEPS.index("export") + 1
    assert date(2016, 1, 1) == bars.FIRST_DAY


def test_a_bar_stored_mid_session_is_not_a_restatement(store):
    """Live 2026-12-01: a morning run stored that day's bar from its early trades (not final), the evening run's close
    differed by more than half a percent, and nearly every symbol read as split and was fetched again from 2016."""
    morning = NOW.replace(hour=14)                       # 09:00 New York, before the close: not final
    store.write_daily_bars("AAA", [("2026-11-10", 1, 2, 1, 1.5, 9, None, None)], "alpaca", NOW)
    store.write_daily_bars("AAA", [(morning.date().isoformat(), 1, 2, 1, 1.0, 9, None, None)], "alpaca", morning)
    feed = Feed(lambda q: {"bars": {"AAA": [bar("2026-11-10", 1.5), bar(morning.date().isoformat(), 2.0)]}})
    res = bars.collect_bars(store, ["AAA"], KEY, SECRET, feed, NOW)
    assert res.restated == [] and res.updated == ["AAA"]

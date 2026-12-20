"""The news wire (`fdc news`): parsing, the cursor, paging, the upsert, snapshots, the prune, and a key that never
reaches a message. Every symbol and story here is made up."""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from financial_data_collector import cli
from financial_data_collector import config as C
from financial_data_collector.collectors import news
from financial_data_collector.store import Store

NOW = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)
KEY, SECRET = "PKFAKEKEYID1234567890", "fakesecretvalue0987654321abcdef"


def story(i: int, created: str, symbols=("AAA",), headline=None, updated=None) -> dict:
    return {"id": i, "created_at": created, "updated_at": updated or created, "headline": headline or f"Story {i}",
            "summary": f"Summary {i}", "source": "benzinga", "url": f"https://www.example.com/{i}",
            "symbols": list(symbols), "author": "A. Writer"}


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store.open(tmp_path / "w.db")


class Feed:
    """A fake Alpaca: `pages` for the news endpoint in order, `snaps` for snapshots; records every URL and header."""

    def __init__(self, pages=None, snaps=None, fail_at=None):
        self.pages, self.snaps, self.fail_at, self.urls, self.headers = list(pages or [{"news": []}]), snaps or {}, fail_at, [], []

    def __call__(self, url, headers):
        self.urls.append(url)
        self.headers.append(headers)
        if self.fail_at is not None and len(self.urls) - 1 == self.fail_at:
            raise RuntimeError(f"boom with {KEY} in it")
        if url.startswith(news.SNAP_URL):
            return json.dumps(self.snaps).encode()
        return json.dumps(self.pages.pop(0) if self.pages else {"news": []}).encode()


def params(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_parse_story_keeps_https_and_drops_broken_rows():
    row = news.parse_story(story(7, "2026-11-11T14:00:00Z", symbols=("aaa", "", "BBB")))
    assert row[0] == 7 and json.loads(row[7]) == ["AAA", "BBB"]
    assert news.parse_story({**story(8, "2026-11-11T14:00:00Z"), "url": "http://x.example.com"})[6] == ""
    assert news.parse_story({"id": "x", "created_at": "t", "headline": "h"}) is None
    assert news.parse_story({**story(9, "2026-11-11T14:00:00Z"), "headline": "  "}) is None
    clean = news.parse_story({**story(10, "2026-11-11T14:00:00Z"), "summary": "<p>Meta&#39;s Muse &amp; more</p>"})
    assert clean[4] == "Meta's Muse & more"


def test_first_poll_looks_back_two_days_then_from_the_newest(store):
    feed = Feed(pages=[{"news": [story(1, "2026-11-11T14:00:00Z")]}])
    assert news.poll(store, feed, KEY, SECRET, NOW, symbols=set()) == (1, 0)
    assert params(feed.urls[0])["start"] == "2026-11-09T15:00:00Z"
    assert feed.headers[0] == {"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET}
    feed2 = Feed()
    news.poll(store, feed2, KEY, SECRET, NOW, symbols=set())
    assert params(feed2.urls[0])["start"] == "2026-11-11T13:55:00Z"


def test_paging_follows_tokens_and_stops_at_the_cap(store):
    pages = [{"news": [story(i, "2026-11-11T14:00:00Z")], "next_page_token": f"t{i}"} for i in range(30)]
    feed = Feed(pages=pages)
    written, _ = news.poll(store, feed, KEY, SECRET, NOW, symbols=set())
    news_calls = [u for u in feed.urls if u.startswith(news.NEWS_URL)]
    assert len(news_calls) == news.MAX_PAGES and written == news.MAX_PAGES
    assert params(news_calls[1])["page_token"] == "t0"


def test_a_revised_story_replaces_its_row(store):
    news.poll(store, Feed(pages=[{"news": [story(5, "2026-11-11T14:00:00Z", headline="First")]}]), KEY, SECRET, NOW, symbols=set())
    news.poll(store, Feed(pages=[{"news": [story(5, "2026-11-11T14:00:00Z", headline="Revised",
                                                  updated="2026-11-11T14:30:00Z")]}]), KEY, SECRET, NOW, symbols=set())
    rows = store.conn.execute("SELECT headline, updated_at FROM news_wire").fetchall()
    assert [tuple(r) for r in rows] == [("Revised", "2026-11-11T14:30:00Z")]


def test_snapshots_work_out_the_day_move_and_include_the_market(store):
    snaps = {"AAA": {"latestTrade": {"p": 110.0, "t": "2026-11-11T14:59:00Z"}, "prevDailyBar": {"c": 100.0},
                     "dailyBar": {"t": "2026-11-11T05:00:00Z"}},
             "SPY": {"latestTrade": {"p": 500.0, "t": "2026-11-11T14:59:30Z"}, "prevDailyBar": {"c": 0}},
             "QQQ": {"prevDailyBar": {"c": 400.0}}}
    feed = Feed(snaps=snaps)
    _, quotes = news.poll(store, feed, KEY, SECRET, NOW, symbols={"AAA"})
    assert quotes == 2
    news_calls = [params(u) for u in feed.urls if u.startswith(news.NEWS_URL)]
    assert "symbols" not in news_calls[0] and news_calls[1]["symbols"] == "AAA"      # the held pass
    snap_url = next(u for u in feed.urls if u.startswith(news.SNAP_URL))
    assert params(snap_url)["symbols"] == "AAA,QQQ,SPY"
    rows = {r["symbol"]: dict(r) for r in store.conn.execute("SELECT * FROM intraday_quotes")}
    assert rows["AAA"]["change_pct"] == pytest.approx(0.10) and rows["AAA"]["day"] == "2026-11-11"
    assert rows["SPY"]["change_pct"] is None


def test_before_the_open_the_move_is_against_the_last_session():
    pre = {"AAA": {"latestTrade": {"p": 101.0, "t": "2026-11-11T14:13:43.091053443Z"},
                   "dailyBar": {"t": "2026-11-10T05:00:00Z", "c": 100.0}, "prevDailyBar": {"c": 90.0}}}
    (row,) = news.parse_snapshots(pre)
    assert row[1] == "2026-11-11T14:13:43Z" and row[2] == "2026-11-11"
    assert row[4] == 100.0 and row[5] == pytest.approx(0.01)


def test_old_rows_are_pruned(store):
    store.news_upsert([news.parse_story(story(1, "2026-10-01T00:00:00Z"))])
    store.quotes_insert([("AAA", "2026-11-01T15:00:00Z", "2026-11-01", 1.0, 1.0, 0.0)])
    news.poll(store, Feed(), KEY, SECRET, NOW, symbols=set())
    assert store.conn.execute("SELECT COUNT(*) FROM news_wire").fetchone()[0] == 0
    assert store.conn.execute("SELECT COUNT(*) FROM intraday_quotes").fetchone()[0] == 0


def test_a_failure_keeps_what_arrived_and_never_shows_the_key(store):
    feed = Feed(pages=[{"news": [story(1, "2026-11-11T14:00:00Z")], "next_page_token": "t"}], fail_at=1)
    with pytest.raises(news.NewsError) as err:
        news.poll(store, feed, KEY, SECRET, NOW, symbols=set())
    assert KEY not in str(err.value)
    assert store.conn.execute("SELECT COUNT(*) FROM news_wire").fetchone()[0] == 1


def test_the_command_skips_without_a_key(tmp_path, capsys):
    C.init_project(tmp_path)
    (tmp_path / "config.toml").write_text("[sources.snaptrade]\nenabled = false\n")
    assert cli.main(["--root", str(tmp_path), "news"]) == 0
    assert "no Alpaca key" in capsys.readouterr().out


def test_the_command_records_its_run(tmp_path, monkeypatch):
    C.init_project(tmp_path)
    (tmp_path / "config.toml").write_text("[sources.snaptrade]\nenabled = false\n")
    (tmp_path / ".env").write_text(f"APCA_API_KEY_ID={KEY}\nAPCA_API_SECRET_KEY={SECRET}\n")
    feed = Feed(pages=[{"news": [story(1, "2026-11-11T14:00:00Z")]}])
    monkeypatch.setattr(cli.http, "fetch", lambda url, headers=None, **kw: feed(url, headers))
    assert cli.main(["--root", str(tmp_path), "news"]) == 0
    cfg = C.load_config(tmp_path)
    s = Store.open(cfg.db_path)
    row = s.conn.execute("SELECT step, status, rows_written FROM sync_runs WHERE step = 'news'").fetchone()
    assert tuple(row) == ("news", "ok", 1)

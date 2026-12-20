"""The news wire: Alpaca's news API (Benzinga) and intraday price snapshots, polled every 15 minutes (`fdc news`).

Why here: this is the data layer, so a feed other projects read lives here; they read the tables, never Alpaca. One
poll asks for every story since the cursor (the newest stored `created_at` minus a few minutes, so a late-indexed story
isn't missed; two days back on the first run), newest first, 50 a page, at most `MAX_PAGES` pages, and upserts them by
id (Benzinga revises stories). It then snapshots the held symbols plus the market's, so a reader can tell today's move.
Old rows are pruned. Nothing here interprets a story: sorting it into topics is the reader's job.

The key pair travels only in request headers and never reaches a message or the log.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ..connections.redact import redact

NEWS_URL = "https://data.alpaca.markets/v1beta1/news"
SNAP_URL = "https://data.alpaca.markets/v2/stocks/snapshots"
PAGE = 50
MAX_PAGES = 20
FIRST_LOOK = timedelta(days=2)
OVERLAP = timedelta(minutes=5)
KEEP_NEWS = timedelta(days=14)
KEEP_QUOTES = timedelta(days=3)
MARKET = ("SPY", "QQQ")
SNAP_CHUNK = 100
NY = ZoneInfo("America/New_York")
HEADLINE_MAX, SUMMARY_MAX = 400, 2000

Fetch = Callable[[str, dict], bytes]


class NewsError(Exception):
    """A poll that failed part-way; the message is safe to show (no key)."""


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


TAG = re.compile(r"<[^>]{0,200}>")


def _text(v, limit: int) -> str:
    """One line of plain text: tags dropped, HTML entities decoded (the feed's summaries carry both)."""
    return " ".join(html.unescape(TAG.sub(" ", str(v or ""))).split())[:limit]


def parse_story(item: dict) -> tuple | None:
    """One API story as a row, or None for one without an id, a time or a headline."""
    try:
        sid = int(item["id"])
    except (KeyError, TypeError, ValueError):
        return None
    created, headline = item.get("created_at"), _text(item.get("headline"), HEADLINE_MAX)
    if not isinstance(created, str) or not headline:
        return None
    symbols = [str(s).upper() for s in item.get("symbols") or [] if isinstance(s, str) and s.strip()]
    url = item.get("url") if isinstance(item.get("url"), str) and item["url"].startswith("https://") else ""
    return (sid, created, item.get("updated_at") if isinstance(item.get("updated_at"), str) else created, headline,
            _text(item.get("summary"), SUMMARY_MAX), _text(item.get("source"), 60), url, json.dumps(symbols),
            _text(item.get("author"), 120))


def _ny_day(stamp: str) -> str | None:
    """The New York date of an Alpaca timestamp (US sessions are dated in New York)."""
    try:
        return datetime.fromisoformat(stamp[:19] + "+00:00").astimezone(NY).date().isoformat()
    except ValueError:
        return None


def parse_snapshots(data: dict) -> list[tuple]:
    """{symbol: snapshot} -> rows (symbol, at, day, last, prev_close, change_pct); a snapshot without a trade is skipped.

    `day` is the latest trade's New York date and `prev_close` the last completed session's close: the previous daily
    bar's once today's bar exists, else (before the open, when the daily bar is still the last session's) that bar's own
    close, so a pre-market print is never measured against two sessions ago. `at` is kept to the second (Alpaca's
    nanoseconds don't parse everywhere)."""
    rows = []
    for symbol, snap in (data or {}).items() if isinstance(data, dict) else []:
        snap = snap or {}
        trade = snap.get("latestTrade") or {}
        price, at = trade.get("p"), trade.get("t")
        if not isinstance(price, (int, float)) or not isinstance(at, str) or len(at) < 19:
            continue
        day = _ny_day(at)
        if day is None:
            continue
        bar, prev_bar = snap.get("dailyBar") or {}, snap.get("prevDailyBar") or {}
        bar_day = _ny_day(str(bar.get("t") or "")) if bar.get("t") else None
        prev = prev_bar.get("c") if bar_day == day else bar.get("c")
        change = (price / prev - 1) if isinstance(prev, (int, float)) and prev else None
        rows.append((str(symbol).upper(), at[:19] + "Z", day, float(price), prev, change))
    return rows


def poll(store, fetch: Fetch, key_id: str, secret: str, now: datetime,
         symbols: set[str] | None = None) -> tuple[int, int]:
    """One poll: the stories since the cursor, then snapshots of `symbols` (default: the held symbols) and the market's,
    then the prune. Returns (stories written, quotes written). Raises NewsError (key scrubbed) when a request fails;
    the stories already fetched are written first."""
    headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}

    def get(url: str) -> dict:
        try:
            return json.loads(fetch(url, headers))
        except Exception as e:   # noqa: BLE001 - one safe line for the caller
            raise NewsError(redact(f"{type(e).__name__}: {e}", [key_id, secret])) from None

    newest = store.news_newest()
    start = (datetime.fromisoformat(newest.replace("Z", "+00:00")) - OVERLAP) if newest else now - FIRST_LOOK
    held = symbols if symbols is not None else store.held_symbols()
    rows, error = [], None
    # two passes: the whole feed (capped at MAX_PAGES, which a busy first run can reach), then the held symbols'
    # stories alone, so the stories that matter most are never crowded out by the cap
    for only in ([None, sorted(held)] if held else [None]):
        token = None
        for _ in range(MAX_PAGES):
            params = {"start": _iso(start), "sort": "desc", "limit": PAGE, "include_content": "false"}
            if only:
                params["symbols"] = ",".join(only)
            if token:
                params["page_token"] = token
            try:
                page = get(f"{NEWS_URL}?{urlencode(params)}")
            except NewsError as e:
                error = e
                break
            rows += [r for r in (parse_story(i) for i in page.get("news") or [] if isinstance(i, dict)) if r]
            token = page.get("next_page_token")
            if not token:
                break
        if error:
            break
    written = store.news_upsert(list({r[0]: r for r in rows}.values()))
    if error:
        raise error
    wanted = sorted(held | set(MARKET))
    quotes = []
    for i in range(0, len(wanted), SNAP_CHUNK):
        chunk = ",".join(wanted[i:i + SNAP_CHUNK])
        quotes += parse_snapshots(get(f"{SNAP_URL}?{urlencode({'symbols': chunk})}"))
    store.quotes_insert(quotes)
    store.news_prune(_iso(now - KEEP_NEWS), _iso(now - KEEP_QUOTES))
    return written, len(quotes)

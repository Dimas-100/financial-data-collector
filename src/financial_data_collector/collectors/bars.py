"""Daily OHLCV bars from Alpaca (`fdc sync`'s `bars` step), for readers that draw candles and volume.

Why here: this is the data layer, so a feed other projects read lives here; they read `daily_bars`, never Alpaca.
Why beside `prices`: `prices` holds closes (and adjusted closes for returns) and every derivation reads it; Alpaca adds
the open, high, low and full-market volume a candle chart needs, back to 2016. Only derive/levels.py reads them,
for the chart levels (the engine step's support and resistance zones and trend lines, from the final bars).

Bars are split-adjusted, the way a chart shows a history. A split restates every bar before it, so each run re-reads
the last `REFRESH_DAYS` and compares them with what is stored: a stored close that moved by more than `RESTATE_DRIFT`
means the history changed, and that symbol is read again from `FIRST_DAY` and replaced whole. Mutual funds, money
markets and crypto have no exchange bars and are left out (Alpaca simply answers nothing for a fund).

The key pair travels only in request headers and never reaches a message or the log.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ..connections.redact import redact

BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
FIRST_DAY = date(2016, 1, 1)          # Alpaca's full-market history starts 2016-01-04
REFRESH_DAYS = 7                      # re-read so a bar fetched mid-session gets its close, and a split shows
RESTATE_DRIFT = 0.005                 # a stored close this far off the new one = the history was restated
CHUNK = 50                            # symbols per request
PAGE_LIMIT = 10000                    # bars per page, across the request's symbols (Alpaca's maximum)
MAX_PAGES = 200
SKIP_TYPES = {"mutual_fund", "money_market", "crypto"}
SOURCE = "alpaca"
NY = ZoneInfo("America/New_York")

Fetch = Callable[[str, dict], bytes]
Row = tuple  # (date, open, high, low, close, volume, vwap, trades)


class BarsError(Exception):
    """A request that failed; the message is safe to show (no key)."""


@dataclass
class BarsResult:
    rows: int = 0
    updated: list[str] = field(default_factory=list)
    nodata: list[str] = field(default_factory=list)
    restated: list[str] = field(default_factory=list)
    error: str = ""
    asked: int = 0


def ny_day(stamp: str) -> str | None:
    """The New York date of an Alpaca bar time (a daily bar is stamped at New York midnight, in UTC)."""
    try:
        return datetime.fromisoformat(str(stamp)[:19] + "+00:00").astimezone(NY).date().isoformat()
    except ValueError:
        return None


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def parse_bar(b: dict) -> Row | None:
    """One API bar as a row, or None for one missing a price, a time, or with a high under its low."""
    if not isinstance(b, dict):
        return None
    day = ny_day(b.get("t") or "")
    o, h, l, c, v = (_num(b.get(k)) for k in ("o", "h", "l", "c", "v"))
    if day is None or None in (o, h, l, c, v) or h < l or min(o, h, l, c) <= 0 or v < 0:
        return None
    n = b.get("n")
    return (day, o, h, l, c, v, _num(b.get("vw")), int(n) if isinstance(n, int) and not isinstance(n, bool) else None)


def fetch_bars(get: Callable[[str], dict], symbols: list[str], start: date,
               adjustment: str = "split") -> dict[str, list[Row]]:
    """Every daily bar from `start` for `symbols`, following pages. A symbol Alpaca has nothing for is absent.
    `adjustment` is Alpaca's: "split" for the charts' history, "raw" for a close as traded (the prices step)."""
    out: dict[str, list[Row]] = {}
    for i in range(0, len(symbols), CHUNK):
        chunk = symbols[i:i + CHUNK]
        token = None
        for _ in range(MAX_PAGES):
            q = {"symbols": ",".join(chunk), "timeframe": "1Day", "start": start.isoformat(), "adjustment": adjustment,
                 "feed": "sip", "limit": PAGE_LIMIT, "sort": "asc"}
            if token:
                q["page_token"] = token
            page = get(f"{BARS_URL}?{urlencode(q)}")
            for sym, bars in (page.get("bars") or {}).items() if isinstance(page.get("bars"), dict) else []:
                rows = [r for r in (parse_bar(b) for b in bars or []) if r]
                if rows:
                    out.setdefault(str(sym).upper(), []).extend(rows)
            token = page.get("next_page_token")
            if not token:
                break
    return out


def _restated(stored: dict[str, float], rows: list[Row]) -> bool:
    for r in rows:
        old = stored.get(r[0])
        if old and abs(r[4] / old - 1) > RESTATE_DRIFT:
            return True
    return False


def chart_symbols(store, universe: list[str]) -> list[str]:
    """The universe minus the kinds that have no exchange bars."""
    kinds = dict(store.query("SELECT symbol, asset_type FROM securities"))
    return [s for s in universe if (kinds.get(s) or "") not in SKIP_TYPES]


def collect_bars(store, symbols: list[str], key_id: str, secret: str, fetch: Fetch, now: datetime,
                 progress: Callable[[str], None] = lambda _: None) -> BarsResult:
    """Fetch and store the bars of `symbols`. A request that fails ends the run with what was already stored and a
    safe `error`; it never raises."""
    headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}
    res = BarsResult(asked=len(symbols))

    def get(url: str) -> dict:
        try:
            data = json.loads(fetch(url, headers))
        except Exception as e:   # noqa: BLE001 - one safe line for the caller
            raise BarsError(redact(f"{type(e).__name__}: {e}", [key_id, secret])) from None
        if not isinstance(data, dict):
            raise BarsError("Alpaca answered something that isn't a bars page")
        return data

    groups: dict[date, list[str]] = {}
    for sym in symbols:
        last = store.daily_bars_last(sym)
        start = max(FIRST_DAY, date.fromisoformat(last) - timedelta(days=REFRESH_DAYS)) if last else FIRST_DAY
        groups.setdefault(start, []).append(sym)
    got: dict[str, list[Row]] = {}
    restate: list[str] = []
    try:
        for start, syms in sorted(groups.items()):
            progress(f"{len(syms)} symbols from {start.isoformat()}")
            fetched = fetch_bars(get, syms, start)
            for sym in syms:
                rows = fetched.get(sym) or []
                if start > FIRST_DAY and rows and _restated(store.daily_bars_closes(sym, start.isoformat()), rows):
                    restate.append(sym)
                else:
                    got[sym] = rows
        if restate:
            progress(f"{len(restate)} restated, reading again")
            fetched = fetch_bars(get, restate, FIRST_DAY)
            for sym in restate:
                rows = fetched.get(sym) or []
                if rows:
                    res.rows += store.replace_daily_bars(sym, rows, SOURCE, now)
                    res.restated.append(sym)
                    res.updated.append(sym)
    except BarsError as e:
        res.error = str(e)
    for sym, rows in got.items():
        if rows:
            res.rows += store.write_daily_bars(sym, rows, SOURCE, now)
            res.updated.append(sym)
        elif not res.error:
            res.nodata.append(sym)
    return res


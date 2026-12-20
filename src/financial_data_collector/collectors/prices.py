"""Daily closes: Tiingo when a token is configured, yfinance otherwise (or as fallback), then Alpaca for what is
still missing.

Why Alpaca last: Tiingo publishes a day's close around 17:30 New York and its free tier answers 429 after about 50
symbols an hour, so the 17:00 run left the rest of the names on the day before (found live 2026-12-02)
while Alpaca's bars, read by the `bars` step in the same run, already held that session's final close.
Once every symbol has been asked of Tiingo / yfinance, any exchange-traded symbol whose newest final close is older
than the last completed session (`last_session`) is asked of Alpaca (`adjustment=raw`: a close as traded, which is
what `prices` holds) for the missing days only; a row Tiingo or yfinance wrote is never replaced. An Alpaca row
carries no dividend or split (Alpaca's bars have none): Tiingo's trailing refresh (`REFRESH_DAYS`) rewrites the
row with them on a later run, so a split on the very day Alpaca filled reads as a drop until then. Mutual funds and
money markets have no exchange bars: a fund's NAV comes out about 18:00-19:00 New York, so a run before then waits
for it (`PriceResult.expected`). After Tiingo's first 429 it is not asked again in the run.
"""
from __future__ import annotations

import csv
import json
import math
import time
from pathlib import Path
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from typing import Callable

from ..check.calendar import is_trading_day
from ..config import Config
from ..connections.redact import redact
from ..http import Fetch, HttpError
from ..models import _FINAL_AFTER, _NEW_YORK, PriceBar, is_final  # noqa: F401  (is_final is part of this module's interface)
from . import bars as bars_mod
from ..store import Store
from ..symbols import to_tiingo, to_yfinance
from ..universe import PARK_AFTER, PARK_REASON

TIINGO_URL = "https://api.tiingo.com/tiingo/daily/{sym}/prices?startDate={start}&columns=date,close,adjClose,divCash,splitFactor"
TIINGO_PAUSE_SECONDS = 0.5
# Re-fetch this many trailing days every run so a partial intraday bar stored by a
# daytime run is overwritten by the real close later (write_prices upserts).
REFRESH_DAYS = 5
NO_EXCHANGE_BARS = bars_mod.SKIP_TYPES       # mutual funds, money markets, crypto: Alpaca has no bars for them
DIVIDEND_FIXES = Path(__file__).resolve().parent.parent / "seeds" / "dividend_fixes.csv"
NAV_BY = dtime(21, 0)                        # a fund's NAV for the day is expected by 21:00 New York
STALE_WINDOW_DAYS = 10   # a close missing longer than this is a dead or halted name: the checker's `fresh`, not a warning


@dataclass
class PriceResult:
    symbol: str
    source: str | None
    rows: int
    message: str = ""
    failed: bool = False  # a provider raised (not a 404 / empty answer)
    filled: list[str] = field(default_factory=list)   # the days Alpaca filled
    stale: bool = False      # still no final close for the last completed session after every provider
    expected: bool = False   # stale, but a fund whose NAV for the day isn't out yet
    limited: bool = False    # Tiingo was not asked (or answered 429): its limit was reached in this run
    asked_yf: bool = False   # yfinance was the provider asked for this symbol in the run
    nav_filled: list[str] = field(default_factory=list)   # the days of a fund's NAV Yahoo filled after Tiingo


def last_session(now: datetime) -> date:
    """The newest NYSE session whose close is final at `now` (16:15 New York, `models.is_final`'s rule)."""
    ny = now.astimezone(_NEW_YORK)
    day = ny.date()
    if not (is_trading_day(day) and ny.time() >= _FINAL_AFTER):
        day -= timedelta(days=1)
        while not is_trading_day(day):
            day -= timedelta(days=1)
    return day


def next_start(last_date: str | None, today: date, lookback_years: int) -> str:
    if last_date:
        return (date.fromisoformat(last_date) - timedelta(days=REFRESH_DAYS)).isoformat()
    try:
        return today.replace(year=today.year - lookback_years).isoformat()
    except ValueError:  # Feb 29
        return (today - timedelta(days=365 * lookback_years)).isoformat()


def tiingo_bars(symbol: str, start: str, token: str, fetch: Fetch) -> list[PriceBar]:
    url = TIINGO_URL.format(sym=to_tiingo(symbol), start=start)
    raw = fetch(url, {"Authorization": f"Token {token}", "Accept": "application/json"})
    data = json.loads(raw or b"[]")
    if not isinstance(data, list):
        return []
    bars: list[PriceBar] = []
    for o in data:
        if o.get("close") is None or o.get("adjClose") is None:
            continue
        bars.append(PriceBar(
            date=str(o["date"])[:10],
            close=float(o["close"]),
            adj_close=float(o["adjClose"]),
            dividend=float(o.get("divCash") or 0.0),
            split_factor=float(o.get("splitFactor") or 1.0),
        ))
    return bars


def yfinance_bars(symbol: str, start: str) -> list[PriceBar]:
    import yfinance as yf  # imported lazily: slow, and tests never need it

    hist = yf.Ticker(to_yfinance(symbol)).history(start=start, auto_adjust=False, actions=True)
    bars: list[PriceBar] = []
    for idx, row in hist.iterrows():
        close, adj = row.get("Close"), row.get("Adj Close", row.get("Close"))
        if close is None or (isinstance(close, float) and math.isnan(close)):
            continue
        div = row.get("Dividends", 0.0) or 0.0
        split = row.get("Stock Splits", 0.0) or 0.0
        bars.append(PriceBar(
            date=idx.strftime("%Y-%m-%d"),
            close=float(close),
            adj_close=float(adj if adj == adj else close),
            dividend=float(div if div == div else 0.0),
            split_factor=float(split) if split and split == split else 1.0,
        ))
    return bars


def collect_prices(
    store: Store,
    universe: list[str],
    cfg: Config,
    *,
    fetch: Fetch,
    today: date,
    now: datetime | None = None,
    yf: Callable[[str, str], list[PriceBar]] = yfinance_bars,
    sleep: Callable[[float], None] = time.sleep,
    progress: Callable[[str], None] | None = None,
    alpaca: tuple[str, str] | None = None,
) -> list[PriceResult]:
    results: list[PriceResult] = []
    limited = False
    for i, symbol in enumerate(universe, start=1):
        if progress:
            progress(f"{i}/{len(universe)} {symbol}")
        start = next_start(store.last_price_date(symbol), today, cfg.lookback_years)
        if start > today.isoformat():
            results.append(PriceResult(symbol, None, 0, "up to date"))
            continue
        bars: list[PriceBar] = []
        source: str | None = None
        notes: list[str] = []
        failed = False
        was_limited = limited
        if cfg.tiingo_token and not limited:
            try:
                bars = tiingo_bars(symbol, start, cfg.tiingo_token, fetch)
                source = "tiingo" if bars else None
            except HttpError as e:
                notes.append(f"tiingo: {e}")
                if e.status == 429:
                    limited = True             # its limit: no more Tiingo calls this run
                failed = failed or e.status != 404  # a 404 is "unknown symbol", not an outage
            except (ValueError, json.JSONDecodeError) as e:
                notes.append(f"tiingo: {e}")
                failed = True
            sleep(TIINGO_PAUSE_SECONDS)
        asked_yf = not bars
        if not bars:
            try:
                bars = yf(symbol, start)
                source = "yfinance" if bars else None
            except Exception as e:  # yfinance raises many types; a symbol miss must not stop the run
                notes.append(f"yfinance: {type(e).__name__}: {e}")
                failed = True
        if bars and source:
            n = store.write_prices(symbol, bars, source, fetched_at=now)
            store.reset_miss(symbol)
            results.append(PriceResult(symbol, source, n, "; ".join(notes)))
        elif failed:
            results.append(PriceResult(symbol, None, 0, "; ".join(notes), failed=True))
        elif store.last_price_date(symbol):
            # history exists and nothing newer is published yet (e.g. a mutual fund before its NAV posts)
            results.append(PriceResult(symbol, None, 0, "no new bars"))
        else:
            notes.append("no bars from any provider")
            if store.count_miss(symbol) >= PARK_AFTER and store.is_parkable(symbol):
                store.park(symbol, PARK_REASON)
                notes.append("parked")
            results.append(PriceResult(symbol, None, 0, "; ".join(notes)))
        results[-1].limited = bool(cfg.tiingo_token) and (was_limited or limited)
        results[-1].asked_yf = asked_yf
    if now is not None:
        _fill_and_mark(store, results, now, alpaca, fetch, yf)
    return results


def _note(r: PriceResult, note: str) -> None:
    r.message = "; ".join(m for m in (r.message, note) if m and m not in ("up to date", "no new bars"))


def _fill_and_mark(store: Store, results: list[PriceResult], now: datetime, alpaca: tuple[str, str] | None,
                   fetch: Fetch, yf: Callable[[str, str], list[PriceBar]] = yfinance_bars) -> None:
    """Fill each exchange-traded symbol's missing sessions from Alpaca and each fund's from Yahoo, then mark what
    is still stale. A fund has no exchange bars, and Tiingo publishes its NAV hours after Yahoo does (live
    2026-12-02: Tiingo still answered with the day before at 21:13, Yahoo had the day's NAV): when Tiingo was the
    provider and left a fund behind the last session, Yahoo is asked for the days after its newest final close.
    Only missing days are written; a fund Yahoo already answered for in this run is not asked again."""
    session = last_session(now)
    kinds = store.asset_types()
    behind: dict[date, list[str]] = {}
    for r in results:
        if (kinds.get(r.symbol) or "") in NO_EXCHANGE_BARS:
            continue
        last = store.last_final_price_date(r.symbol)
        if last is None or date.fromisoformat(last) >= session:
            continue                     # a symbol with no history at all is the providers' to start
        behind.setdefault(date.fromisoformat(last) + timedelta(days=1), []).append(r.symbol)
    if alpaca and behind:
        key_id, secret = alpaca
        headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}
        by_symbol = {r.symbol: r for r in results}

        def get(url: str) -> dict:
            data = json.loads(fetch(url, headers))
            if not isinstance(data, dict):
                raise ValueError("Alpaca answered something that isn't a bars page")
            return data

        for start, syms in sorted(behind.items()):
            try:
                fetched = bars_mod.fetch_bars(get, syms, start, adjustment="raw")
            except Exception as e:   # noqa: BLE001 - a fallback that fails leaves the symbols stale and says so
                why = redact(f"{type(e).__name__}: {e}", [key_id, secret])
                for sym in syms:
                    r = by_symbol[sym]
                    r.message = "; ".join(m for m in (r.message, f"alpaca: {why}") if m)
                continue
            for sym in syms:
                rows = [row for row in fetched.get(sym, []) if start.isoformat() <= row[0] <= session.isoformat()]
                if not rows:
                    continue
                bars = [PriceBar(d, c, c) for d, _o, _h, _l, c, *_ in rows]
                store.write_prices(sym, bars, bars_mod.SOURCE, fetched_at=now)
                r = by_symbol[sym]
                r.filled = [b.date for b in bars]
                r.rows += len(bars)
                _note(r, f"alpaca: {', '.join(r.filled)}")
    for r in results:
        if (kinds.get(r.symbol) or "") not in NO_EXCHANGE_BARS or r.asked_yf:
            continue
        last = store.last_final_price_date(r.symbol)
        if last is None or not 0 < (session - date.fromisoformat(last)).days <= STALE_WINDOW_DAYS:
            continue
        start = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
        try:
            bars = [b for b in yf(r.symbol, start) if start <= b.date <= session.isoformat()]
        except Exception as e:   # noqa: BLE001 - yfinance raises many types; the fund stays stale and says why
            _note(r, f"yfinance: {type(e).__name__}: {e}")
            continue
        if bars:
            store.write_prices(r.symbol, bars, "yfinance", fetched_at=now)
            r.nav_filled = [b.date for b in bars]
            r.rows += len(bars)
            _note(r, f"yfinance: {', '.join(r.nav_filled)}")
    ny = now.astimezone(_NEW_YORK)
    for r in results:
        last = store.last_final_price_date(r.symbol)
        if last is None or not 0 < (session - date.fromisoformat(last)).days <= STALE_WINDOW_DAYS:
            continue
        r.stale = True
        r.expected = ((kinds.get(r.symbol) or "") in NO_EXCHANGE_BARS
                      and ny.date() == session and ny.time() < NAV_BY)


def summarize(results: list[PriceResult]) -> tuple[str, str]:
    """The step's message and status. `error` only when every symbol hit a provider failure (an outage);
    `warning` when a symbol is still without the last completed session's close after every provider (a fund
    whose NAV isn't out yet is said, not warned about) or a provider failed for a symbol; else `ok`. Every source
    switch is named: the symbols yfinance took over after Tiingo's limit, the ones Alpaca filled, the funds whose
    NAV Yahoo filled."""
    updated = [r for r in results if r.rows > 0]
    failed = [r for r in results if r.failed]
    nodata = [r for r in results if r.rows == 0 and not r.failed and not r.stale
              and r.message not in ("up to date", "no new bars")]
    parts = [f"{len(updated)} symbols updated"]
    took_over = [r for r in results if r.limited and r.source == "yfinance"]
    if took_over:
        parts.append(f"Tiingo's limit reached: {len(took_over)} from yfinance")
    filled = [r.symbol for r in results if r.filled]
    if filled:
        parts.append(f"Alpaca filled the last session for {len(filled)}: " + ", ".join(filled))
    navs = [r.symbol for r in results if r.nav_filled]
    if navs:
        parts.append(f"Yahoo filled a fund's NAV for {len(navs)}: " + ", ".join(navs))
    if nodata:
        parts.append(f"{len(nodata)} without data: " + ", ".join(f"{r.symbol} ({r.message})" for r in nodata))
    if failed:
        parts.append(f"{len(failed)} failed: " + ", ".join(f"{r.symbol} ({r.message})" for r in failed))
    waiting = [r.symbol for r in results if r.stale and r.expected]
    if waiting:
        parts.append("waiting on a fund's NAV: " + ", ".join(waiting))
    missing = [r.symbol for r in results if r.stale and not r.expected]
    if missing:
        parts.append("no close for the last session: " + ", ".join(missing))
    if results and all(r.failed for r in results):
        status = "error"
    elif missing or failed:
        status = "warning"
    else:
        status = "ok"
    return "; ".join(parts), status


def read_dividend_fixes(path: Path) -> list[tuple[str, str, float]]:
    """(symbol, date, dividend per share) of `seeds/dividend_fixes.csv`: dividends a provider's row is known to lack.
    Each row names its source. A missing file is none."""
    if not Path(path).is_file():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [(r["symbol"].strip().upper(), r["date"].strip(), float(r["dividend"])) for r in csv.DictReader(f)]


def apply_dividend_fixes(store: Store, fixes: list[tuple[str, str, float]]) -> list[str]:
    """Put each known dividend on its stored row when that row has none (a provider's own dividend wins); runs
    every prices step, so a refetch that writes the row again without it is put right on the same run. Returns
    "SYMBOL DATE" of each row changed."""
    return [f"{sym} {day}" for sym, day, amount in fixes if store.fill_missing_dividend(sym, day, amount)]

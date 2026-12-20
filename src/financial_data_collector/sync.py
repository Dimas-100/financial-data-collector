"""fdc sync: run each step independently, log each to sync_runs, never let one failure stop the rest."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import check as check_mod, heartbeat, http, sectors as sectors_mod, statements
from .collectors import (bars as bars_mod, earnings as earnings_mod, filings as filings_mod, funds as funds_mod,
                         market_history as market_mod, prices as prices_mod, yahoo as yahoo_mod)
from .collectors.macro import SERIES as MACRO_SERIES, MacroError, collect_macro, collect_series, start_date as macro_start
from .collectors.reports import REPORTERS, collect_reports
from .collectors.sec_facts import FUND_TYPES, collect_sec
from .config import Config, ConfigError
from .connections.keys import KeyHome
from .connections.redact import redact
from .connections.service import run as run_connections
from .derive.targets import read_targets
from .derive import (band_history as band_history_mod, checkpoints as checkpoints_mod, currency, engine as engine_mod,
                     exposure, figures as figures_mod, history, market_history as market_history_mod,
                     returns as returns_mod, share_splits as share_splits_mod,
                     news_log as news_log_mod, outcomes as outcomes_mod, scoreboard as scoreboard_mod,
                     split as split_mod, valuation)
from .export import workbook as workbook_mod
from .export.cockpit import export_cockpit
from .ingest import export_freshness, ingest_inbox, ingest_news, ingest_snaptrade, news_feed
from .models import PriceBar, is_final
from .store import Store, utcnow
from .symbols import canonical
from .universe import build_universe

STEPS = ("connections", "ingest", "prices", "macro", "market", "reports", "sec", "filings", "funds", "earnings",
         "derive", "export", "bars", "check", "engine", "workbook")
NETWORK_STEPS = {"connections", "prices", "bars", "macro", "market", "reports", "sec", "filings", "funds",
                 "earnings"}
ORIGINS = ("scheduled", "manual", "console")       # who started a run: the task, a hand, fdc console
STALE_HOURS = {"ingest": 48, "prices": 48, "bars": 48, "macro": 48, "market": 48, "reports": 48, "sec": 336,
               "filings": 36,
               "funds": 48, "earnings": 48, "derive": 48,
               "export": 48, "check": 48, "engine": 48, "workbook": 48}
FAILURE_CHARS = 300      # how much of a failure's own text the derive step's message carries


@dataclass
class StepResult:
    step: str
    status: str  # ok | warning | skipped | error | dry-run  (warning: it ran, and something it should have got is missing)
    rows: int = 0
    message: str = ""
    started_at: str = ""
    finished_at: str = ""


@dataclass
class SyncReport:
    run_id: str
    steps: list[StepResult] = field(default_factory=list)
    dry_run: bool = False

    @property
    def exit_code(self) -> int:
        network = [s for s in self.steps if s.step in NETWORK_STEPS
                   and not (s.step in ("connections", "bars", "macro", "market", "reports", "filings", "funds",
                                            "earnings")
                            and s.status == "skipped")]
        if network and all(s.status == "error" for s in network):
            return 1
        return 0


def _select_steps(only, skip) -> list[str]:
    only = set(only or ())
    skip = set(skip or ())
    unknown = (only | skip) - set(STEPS)
    if unknown:
        raise ConfigError(f"unknown step(s): {', '.join(sorted(unknown))}; valid: {', '.join(STEPS)}")
    return [s for s in STEPS if (not only or s in only) and s not in skip]


Progress = Callable[[str], None]


def _step_connections(store: Store, cfg: Config, *, fetch, now, progress: Progress, keys=None,
                      **_) -> tuple[int, str, str]:
    home = keys or KeyHome.for_root(cfg.root)
    return run_connections(store, home, min_hours=cfg.connections_min_hours, fetch=fetch, now=now, progress=progress)


def _step_ingest(store: Store, cfg: Config, *, progress: Progress, now=None, **_) -> tuple[int, str, str]:
    progress("inbox")
    a = ingest_inbox(store, cfg)
    progress("broker feed")
    b = ingest_snaptrade(store, cfg)
    progress("news feed")
    news_rows, news_note = ingest_news(store, cfg)
    msgs = a.messages + b.messages
    if news_feed(cfg) is not None:
        msgs.append(f"{news_rows} headlines new")
    if news_note:
        msgs.append(news_note)
    # How old Fidelity's export is: a stale export is how a week's change goes wrong unseen (the audit of 2026-12-02).
    fresh, stale = export_freshness(store.newest_fidelity_fetch(), now or datetime.now(timezone.utc))
    if fresh:
        msgs.append(fresh)
    return a.rows + b.rows + news_rows, "; ".join(msgs), "warning" if stale else "ok"


def _universe(store: Store, cfg: Config) -> list[str]:
    """What the collecting steps work on: the benchmarks the config names are marked (and recorded) first, so they
    are collected like any symbol (the `[scoreboard]` benchmark is one of them); then the usual universe. The export
    builds its own, without the benchmarks."""
    marks = cfg.benchmarks.symbols + ((cfg.scoreboard.benchmark,) if cfg.scoreboard.benchmark else ())
    store.mark_benchmarks(marks)
    return build_universe(store, cfg.watchlist, classify=cfg.classify, investing_dir=cfg.investing_dir)


def _step_prices(store: Store, cfg: Config, *, fetch, now, yf, sleep, progress: Progress, **_) -> tuple[int, str, str]:
    universe = _universe(store, cfg)
    kwargs = {"fetch": fetch, "today": now.date(), "now": now, "sleep": sleep, "progress": progress}
    if yf is not None:
        kwargs["yf"] = yf
    if cfg.apca_key_id and cfg.apca_secret:
        kwargs["alpaca"] = (cfg.apca_key_id, cfg.apca_secret)
    results = prices_mod.collect_prices(store, universe, cfg, **kwargs)
    msg, status = prices_mod.summarize(results)
    fixed = prices_mod.apply_dividend_fixes(store, prices_mod.read_dividend_fixes(prices_mod.DIVIDEND_FIXES))
    if fixed:
        msg += "; dividends put back: " + ", ".join(fixed)
    return sum(r.rows for r in results), msg, status


def _step_bars(store: Store, cfg: Config, *, fetch, now, progress: Progress, **_) -> tuple[int, str, str]:
    """Alpaca's daily OHLCV bars for the charts (collectors/bars.py). Skipped without an Alpaca key."""
    if not (cfg.apca_key_id and cfg.apca_secret):
        raise ConfigError("no Alpaca key (APCA_API_KEY_ID / APCA_API_SECRET_KEY in .env); bars skipped")
    symbols = bars_mod.chart_symbols(store, _universe(store, cfg))
    res = bars_mod.collect_bars(store, symbols, cfg.apca_key_id, cfg.apca_secret, fetch, now, progress)
    msg = f"{len(res.updated)} of {res.asked} symbols updated"
    if res.restated:
        msg += ", restated (split): " + ", ".join(res.restated)
    if res.nodata:
        msg += f", {len(res.nodata)} without bars: " + ", ".join(res.nodata)
    if res.error:
        msg += f"; stopped: {res.error}"
    return res.rows, msg, "error" if res.error and not res.updated else "ok"


def _step_macro(store: Store, cfg: Config, *, fetch, now, progress: Progress, **_) -> tuple[int, str, str]:
    key = cfg.fred_api_key
    if not key:
        raise ConfigError("FRED_API_KEY is not set; get a free key at fred.stlouisfed.org and put it in .env")
    progress("FRED series")
    # Its own six decide the depth: the market step keeps other series in the same table, and theirs must not cut
    # this step's first fetch from three years to the refresh window.
    start = macro_start(now.date(), any(store.macro_series_has_rows(s) for s in MACRO_SERIES))
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        obs = collect_macro(key, lambda url: json.loads(fetch(url, None)), start)
        failed = ""
    except MacroError as e:       # the message is already scrubbed; what arrived is still kept
        obs, failed = e.observations, str(e)
    rows = store.write_macro(obs, stamp)
    fx_rows, fx_said, fx_obs = _peer_rates(store, cfg, fetch, now)
    rows += fx_rows
    if failed:
        return rows, failed + fx_said, "ok" if obs or fx_obs else "error"
    return rows, f"{rows} observations new or revised" + fx_said, "ok"


def _peer_rates(store: Store, cfg: Config, fetch, now: datetime) -> tuple[int, str, bool]:
    """The exchange rates a rival's figures are turned into the naming company's currency with (`peer_comparison`,
    migration 0064; `currency.FX`), from FRED, each series from its own start (`currency.rates_from`: its whole span
    the first time, then a month before its newest). Answers the rows written, the line worth adding to the message
    ("" when all came) and whether any arrived. A series that fails loses no other."""
    starts = {s: currency.rates_from(store.macro_series_last_date(s), now.date()) for s in currency.FX_SERIES}
    try:
        obs, said = collect_series(cfg.fred_api_key, lambda url: json.loads(fetch(url, None)), starts), ""
    except MacroError as e:       # the message is already scrubbed; what arrived is still kept
        obs, said = e.observations, f"; exchange rates {e}"
    return store.write_macro(obs, _stamp(now)), said, bool(obs)


def _stamp(now: datetime) -> str:
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


# One part of the market step: the rows it wrote, its line of the message, and whether its source answered (True),
# failed (False) or was not asked (None: no key, a file not due).
_Part = tuple[int, str, bool | None]
INDEX_QUIET_DAYS = 4     # an empty answer is "nothing new" only while the newest stored close is this fresh
INDEX_NAMED = 5          # how many of the closes left out a message names by their day


def _market_closes(store: Store, now: datetime, index_yf) -> _Part:
    """The S&P 500's closes: the whole record when none is stored or the stored one begins after the index's first
    close, else the last 30 days again, or from the newest stored close when that is older (no hole after a long
    stretch without a fetch). A close that is not final (the session still trading when the sync ran) is never
    written, and neither is one of zero or less: no index closes there, every return measured against it would
    divide by it, and the message names its day. yfinance hands back an empty frame when its request fails, so an
    answer with no close to keep is a failure once the record is more than a long weekend old."""
    last = store.index_last_date(market_mod.INDEX)
    start = market_mod.index_start(last, now.date(), store.index_first_date(market_mod.INDEX))
    answer = market_mod.index_closes(start, index_yf)
    closes = [c for c in answer if c.close > 0]
    bad = [c.date for c in answer if not c.close > 0]
    left_out = ""
    if bad:
        days = ", ".join(bad[:INDEX_NAMED]) + (", ..." if len(bad) > INDEX_NAMED else "")
        left_out = f"; {len(bad)} closes of zero or less left out ({days})"
    if not closes and (last is None or (now.date() - date.fromisoformat(last)).days > INDEX_QUIET_DAYS):
        newest = f" (the newest stored is {last})" if last else ""
        return 0, f"S&P 500 closes failed: no closes came back{newest}{left_out}", False
    rows = store.write_index_closes(market_mod.INDEX, [c for c in closes if is_final(c.date, now)], _stamp(now))
    return rows, f"S&P 500: {rows} closes new or revised{left_out}", True


def _market_rates(store: Store, cfg: Config, fetch, now: datetime) -> _Part:
    """FRED's history series, each from its own start: its whole record until it has rows, then the last 400 days,
    or from its newest stored observation when that is older. Without the key the part is not asked; a series that
    fails does not lose the others."""
    key = cfg.fred_api_key
    if not key:
        return 0, "FRED_API_KEY not set; rates skipped", None
    starts = {s: market_mod.series_start(store.macro_series_last_date(s), now.date())
              for s in market_mod.HISTORY_SERIES}
    try:
        obs, failed = market_mod.history_series(key, lambda url: json.loads(fetch(url, None)), starts), ""
    except MacroError as e:       # the message is already scrubbed; what arrived is still kept
        obs, failed = e.observations, str(e)
    if failed and not obs:
        return 0, f"rates {failed}", False
    rows = store.write_macro(obs, _stamp(now))
    return rows, f"rates: {rows} observations new or revised" + (f"; rates {failed}" if failed else ""), True


def _shiller_months(data: bytes) -> list:
    months = market_mod.shiller_rows(market_mod.xls_rows(data))
    if not months:
        raise ValueError("no months in the file")
    return months


def _older_copy(store: Store, months: list) -> str:
    """Why a file of his is not to be written, or "": it ends before the stored months do, so it is an older copy.
    Its own newest months had no dividend, earnings or CAPE yet when it was saved, and writing it would empty
    the figures he has filled in or revised since. A file that ends in the stored newest month, or later, is not
    one."""
    newest, stored = max(m.month for m in months), store.shiller_last_month()
    if stored is None or newest >= stored:
        return ""
    return f"it ends {newest}, before the stored {stored} (an older copy)"


def _shelve(path: Path, processed: Path, sha: str) -> None:
    """Move a read file out of the inbox. His file has the same name every month: when `processed` already holds
    that name, this one is kept beside it under the first eight hex digits of its content, so no earlier copy is
    lost (shutil.move onto an existing name would replace it without a word)."""
    processed.mkdir(parents=True, exist_ok=True)
    dest = processed / path.name
    if dest.exists():
        dest = processed / f"{path.stem}-{sha[:8]}{path.suffix}"
        dest.unlink(missing_ok=True)       # the same content, shelved before
    shutil.move(str(path), str(dest))


def _shiller_dropped(store: Store, path: Path, processed: Path, stamp: str) -> _Part:
    """One file of his from the inbox. Content already read is not read twice, and still leaves the inbox; a file
    that cannot be read stays where it is. An older copy (`_older_copy`) is not written and not noted as a read:
    it leaves the inbox and counts neither way, so his page is still asked and the 25 days do not start again."""
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if store.file_seen(sha):
        _shelve(path, processed, sha)
        return 0, f"Shiller: {path.name} already read (same content)", None
    try:
        months = _shiller_months(data)
    except Exception as e:
        return 0, f"Shiller: {path.name} not read ({type(e).__name__}: {e}); it stays in the inbox", False
    older = _older_copy(store, months)
    if older:
        _shelve(path, processed, sha)
        return 0, f"Shiller: {path.name} not written: {older}; moved to processed", None
    rows = store.write_shiller(months, stamp)
    store.record_file(sha, str(path), "shiller", rows, at=stamp)
    _shelve(path, processed, sha)
    return rows, f"Shiller: {path.name} read from the inbox, {rows} months new or revised", True


def _market_shiller(store: Store, cfg: Config, fetch, now: datetime) -> _Part:
    """Shiller's monthly file: a copy dropped into the inbox when one is read, else his page's (_shiller_fetched).
    A dropped file that could not be read stays in the inbox and is said on every sync, but it never stands in for
    a read: with no dropped file read this run, his page is asked as if the inbox held none, and both lines are
    given."""
    stamp = _stamp(now)
    dropped = ([p for p in cfg.inbox.iterdir() if p.is_file() and market_mod.is_shiller_file(p)]
               if cfg.inbox.is_dir() else [])
    # oldest first, so the newest copy's figures are the ones that stand
    parts = [_shiller_dropped(store, p, cfg.processed_dir, stamp)
             for p in sorted(dropped, key=lambda p: (p.stat().st_mtime, p.name))]
    if True not in [a for _, _, a in parts]:
        parts.append(_shiller_fetched(store, fetch, now, stamp))
    answered = [a for _, _, a in parts]
    return (sum(n for n, _, _ in parts), "; ".join(t for _, t, _ in parts),
            True if True in answered else False if False in answered else None)


def _shiller_fetched(store: Store, fetch, now: datetime, stamp: str) -> _Part:
    """His page's file, asked again once the last read is SHILLER_EVERY_DAYS old. Every read is noted in
    ingested_files (kind `shiller`), one that changed no row included: that note is the clock, since a file with
    nothing new moves no row's stamp. A fetch that fails is not noted, so the next sync asks again; the stored
    months stay either way. A file that is an older copy than the stored months (`_older_copy`: a newer one was
    dropped by hand) is noted as read and not written."""
    last = store.last_file_at("shiller")
    try:
        age = now - datetime.fromisoformat(last.replace("Z", "+00:00")) if last else None
    except ValueError:      # a stamp that cannot be read: ask
        age = None
    if age is not None and age < timedelta(days=market_mod.SHILLER_EVERY_DAYS):
        return 0, f"Shiller: not due (read {last[:10]})", None
    try:
        data = market_mod.shiller_file(fetch)
        months = _shiller_months(data)
    except Exception as e:
        return 0, f"Shiller file not fetched; drop ie_data.xls into the inbox ({type(e).__name__}: {e})", False
    older = _older_copy(store, months)
    rows = 0 if older else store.write_shiller(months, stamp)
    store.record_file(hashlib.sha256(data).hexdigest(), market_mod.SHILLER_URL, "shiller", rows, at=stamp)
    if older:
        return 0, f"Shiller: his page's file not written: {older}", True
    return rows, f"Shiller: {rows} months new or revised", True


def _step_market(store: Store, cfg: Config, *, fetch, now, progress: Progress, index_yf=None,
                 **_) -> tuple[int, str, str]:
    """The long market record (collectors/market_history.py): the S&P 500's closes, FRED's history series,
    Shiller's file. Three parts, each on its own: one that fails is a part of the message and never stops the
    others, and what is stored stays. `error` only when no source answered and at least one failed; a part that was
    not asked (no FRED key, his file not due) counts neither way. `index_yf` is the yfinance module the closes are
    read through (tests pass a stand-in)."""
    parts = (("S&P 500 closes", lambda: _market_closes(store, now, index_yf)),
             ("rates", lambda: _market_rates(store, cfg, fetch, now)),
             ("Shiller's file", lambda: _market_shiller(store, cfg, fetch, now)))
    rows, texts, answered = 0, [], []
    for name, part in parts:
        progress(name)
        try:
            n, text, ok = part()
        except Exception as e:      # whatever a part did not expect: said, and the next part still runs
            n, text, ok = 0, f"{name} failed: {type(e).__name__}: {e}", False
        rows += n
        texts.append(redact(text, [cfg.fred_api_key]))       # every line, as every fetcher's message is
        answered.append(ok)
    return rows, "; ".join(texts), "error" if False in answered and True not in answered else "ok"


def _report_rates(store: Store, cfg: Config, fetch, now: datetime) -> str:
    """The exchange rates figures stated in another currency are turned into dollars with (derive/currency.py), from
    FRED. The line worth showing: "" when they came, else why not; what is stored stays."""
    if not cfg.fred_api_key:
        return "; FRED_API_KEY not set, so no exchange rates: figures in another currency are left out"
    starts = {s: currency.rates_from(store.macro_series_last_date(s), now.date()) for s in currency.RATES.values()}
    try:
        obs, said = collect_series(cfg.fred_api_key, lambda url: json.loads(fetch(url, None)), starts), ""
    except MacroError as e:       # the message is already scrubbed; what arrived is still kept
        obs, said = e.observations, f"; exchange rates {e}"
    store.write_macro(obs, _stamp(now))
    return said


def _step_reports(store: Store, cfg: Config, *, fetch, now, sleep, progress: Progress, **_) -> tuple[int, str, str]:
    """The figures SEC's company facts lack, from the companies' own reports (collectors/reports.py). A company read
    this way is an ordinary stock from then on (the statements can shape it), unless [classify] says what it is. Before
    the `sec` step, which passes over a foreign filer. Nobody to read, or no SEC User-Agent: skipped."""
    if not cfg.sec_user_agent:
        raise ConfigError("SEC_USER_AGENT is not set; SEC refuses anonymous clients (see .env.example)")
    companies = [(symbol, cik, kind) for symbol, cik, kind in store.securities_with_cik() if cik in REPORTERS]
    if not companies:
        return 0, "no company read from its own reports", "skipped"
    progress(f"{len(companies)} companies")
    res = collect_reports(store, [(s, c) for s, c, _ in companies], cfg.filings.dir, fetch=fetch, sleep=sleep,
                          user_agent=cfg.sec_user_agent, today=now.date(), now=now)
    forced = {canonical(s) for s in cfg.classify}
    for symbol, cik, kind in companies:
        if kind == "foreign_filer" and symbol not in forced and store.has_report_facts(cik):
            store.set_asset_type(symbol, "stock")
    msg = f"{res.read} reports read, {res.facts} figures"
    if res.problems:
        shown = res.problems[:FILINGS_PROBLEMS_SHOWN]
        if len(res.problems) > len(shown):
            shown.append(f"+{len(res.problems) - len(shown)} more")
        msg += "; problems: " + "; ".join(shown)
    rates = _report_rates(store, cfg, fetch, now)
    status = "warning" if rates or res.problems else "ok"
    if res.problems and not res.listed:
        status = "error"
    return res.facts, redact(msg + rates, [cfg.sec_user_agent]), status


def _step_sec(store: Store, cfg: Config, *, fetch, now, sleep, progress: Progress, **_) -> tuple[int, str, str]:
    results = collect_sec(store, cfg, fetch=fetch, now=now, sleep=sleep, progress=progress)
    fetched = [r for r in results if r.facts and not r.message]
    failed = [r for r in results if r.message.startswith("fetch failed")]
    fresh = [r for r in results if r.message == "fresh"]
    nocik = [r for r in results if r.cik is None]
    msg = f"{len(fetched)} fetched, {len(fresh)} fresh, {len(nocik)} without CIK"
    if nocik:
        msg += " (" + ", ".join(r.symbol for r in nocik) + ")"
    if failed:
        msg += "; failed: " + ", ".join(f"{r.symbol} ({r.message})" for r in failed)
    status = "error" if results and failed and not fetched and not fresh else "ok"
    return sum(r.facts for r in results), msg, status


FILINGS_PROBLEMS_SHOWN = 8


def _step_filings(store: Store, cfg: Config, *, fetch, now, sleep, progress: Progress, **_) -> tuple[int, str, str]:
    """SEC's periodic reports of the tracked companies, listed and saved once each (collectors/filings.py). It needs
    the CIKs the `sec` step records, so it comes after it; with none yet it has nobody to ask and is skipped. Switched
    off, or with no folder, it is skipped too, and with no SEC User-Agent that is the usual ConfigError (also skipped)."""
    if not cfg.filings.enabled:
        return 0, "filings off", "skipped"
    if not cfg.sec_user_agent:
        raise ConfigError("SEC_USER_AGENT is not set; SEC refuses anonymous clients (see .env.example)")
    if cfg.filings.dir is None:
        return 0, "no filings folder", "skipped"
    names = [(symbol, cik) for symbol, cik, asset_type in store.securities_with_cik()
             if asset_type in filings_mod.TRACKED_TYPES]
    if not names:       # nobody to ask says nothing about the network (as the earnings step), so exit_code leaves it out
        return 0, "no tracked company has a CIK yet", "skipped"
    progress(f"{len(names)} companies")
    res = filings_mod.collect_filings(store, names, cfg.filings.dir, fetch=fetch, sleep=sleep,
                                      user_agent=cfg.sec_user_agent, today=now.date(), now=now)
    msg = f"{res.new} new filings listed, {res.fetched} documents fetched"
    if res.problems:
        shown = res.problems[:FILINGS_PROBLEMS_SHOWN]       # a run with SEC down can have hundreds of lines
        if len(res.problems) > len(shown):
            shown.append(f"+{len(res.problems) - len(shown)} more")
        msg += "; problems: " + "; ".join(shown)
    # a problem is a warning; SEC answering nothing at all (no list read, no document saved) is an error, as for `sec`
    status = "ok" if not res.problems else "error" if not (res.listed or res.fetched) else "warning"
    return res.new + res.fetched, redact(msg, [cfg.sec_user_agent]), status


def _step_funds(store: Store, cfg: Config, *, now, yahoo, sleep, progress: Progress, **_) -> tuple[int, str, str]:
    results = funds_mod.collect_funds(store, _universe(store, cfg), cfg, yahoo=yahoo, now=now, sleep=sleep,
                                      progress=progress)
    written = sum(r.written for r in results)
    nofigures = [r for r in results if r.source is None and not r.failed]
    failed = [r for r in results if r.failed]
    noted = [r for r in results if r.message and not r.failed and r.message != "no figures"]
    msg = f"{written} snapshots written, {len(nofigures)} without figures, {len(failed)} failed"
    if noted:
        msg += "; " + ", ".join(f"{r.symbol} ({r.message})" for r in noted)
    if failed:
        msg += "; failed: " + ", ".join(f"{r.symbol} ({r.message})" for r in failed)
    # No fund to ask (all asked today, or none typed a fund yet) is skipped, not ok, as in the earnings step: it says
    # nothing about the network, so exit_code leaves it out.
    status = "skipped" if not results else "error" if len(failed) == len(results) else "ok"
    return written, msg, status


def _step_earnings(store: Store, cfg: Config, *, fetch, now, yahoo, sleep, progress: Progress,
                   **_) -> tuple[int, str, str]:
    results = earnings_mod.collect_earnings(store, _universe(store, cfg), cfg, fetch=fetch, yahoo=yahoo, now=now,
                                            sleep=sleep, progress=progress)
    changed = sum(r.events for r in results)
    written = sum(r.estimates for r in results)
    reports = sum(r.reports for r in results)
    failed = [r for r in results if r.failed]
    again = [r for r in results if r.again]
    # Sectors need no network (stored SEC codes and the sibling feed), so the pass runs even when no company was asked.
    sector_pass = sectors_mod.assign_sectors(store, cfg)
    sectors_changed = sector_pass.changed
    msg = (f"{len(results)} companies asked, {changed} events changed, {written} estimate rows written, "
           f"{sectors_changed} sectors changed, {reports} 8-Ks new")
    if sector_pass.feed_kept:
        msg += "; " + sectors_mod.FEED_UNREADABLE
    if failed:
        msg += f"; {len(failed)} failed: " + ", ".join(f"{r.symbol} ({r.message})" for r in failed)
    if again:
        msg += f"; {len(again)} asked again next sync: " + ", ".join(f"{r.symbol} ({r.message})" for r in again)
    if not cfg.sec_user_agent:       # the Yahoo part still ran; the message says what was left out
        msg = earnings_mod.SEC_SKIPPED + msg
    # No company to ask (all asked today, or none typed a stock yet) is skipped, not ok: it says nothing about the
    # network, so exit_code leaves it out, as it does an unconfigured connections or macro step.
    status = "skipped" if not results else "error" if len(failed) == len(results) else "ok"
    return changed + written + sectors_changed + reports, msg, status


def _step_derive(store: Store, cfg: Config, *, progress: Progress, now=None, **_) -> tuple[int, str, str]:
    # Statements are a function of the shaper and the concept map, not of the fetch:
    # reshape every company from its stored facts so a code or seed change applies everywhere.
    # A company whose every symbol is of a type the statements never shape (a fund, a foreign filer) keeps its
    # old facts in sec_facts but is not shaped: its line items are cleared instead, so they cannot come back.
    rules = store.concept_rules()
    reshaped, cleared, failed = 0, 0, []
    kinds: dict[str, set[str]] = {}
    for _symbol, cik, asset_type in store.securities_with_cik():
        kinds.setdefault(cik, set()).add(asset_type)
    ciks = store.ciks_with_facts()
    rates = {unit: store.macro_series(series) for unit, series in currency.RATES.items()}
    for i, cik in enumerate(ciks, start=1):
        progress(f"statements {i}/{len(ciks)}")
        if kinds.get(cik) and kinds[cik] <= FUND_TYPES:
            store.replace_line_items(cik, [])
            cleared += 1
            continue
        try:
            facts = currency.to_dollars(store.facts_for(cik), rates)
            store.replace_line_items(cik, statements.rebuild(facts, rules))
            reshaped += 1
        except Exception as e:  # one odd filer keeps its previous rows; the rest still rebuild
            failed.append(f"{cik} ({type(e).__name__}: {e})")
    counts = {"statements reshaped": reshaped}
    if cleared:
        counts["statements cleared (fund or foreign filer)"] = cleared
    if failed:
        counts[f"statements {len(failed)} failed: " + "; ".join(failed)[:FAILURE_CHARS]] = len(failed)
    # The share splits each company's own filings show (derive/share_splits.py), for company_lines' and
    # statement_lines' split_factor and value_split_adjusted (migration 0058). Read from sec_facts alone; a failure is
    # a part of the message and leaves the last ones as they were.
    progress("share splits")
    splits_failed = ""
    try:
        counts.update(share_splits_mod.rebuild(store))
    except Exception as e:
        said = f"{type(e).__name__}: {e}"
        splits_failed = f"; share splits failed: {said[:FAILURE_CHARS]}"
    progress("replaying history")
    counts.update(history.rebuild(store))
    progress("valuation")
    counts["valuation_daily symbols"] = valuation.rebuild(store, cfg)
    # The exposure figures and the trading-day calendar: what a consumer in another repo reads over the read-only
    # connection. Here rather than in the engine step because no figure reads a valuation score, so neither needs
    # the engine's gate - and the panel they feed must light up even on a sync whose scores were held back.
    progress("exposure")
    exp = exposure.run(store, cfg)
    counts["exposure figures"] = exp.published
    counts["exposure breakdown"] = exp.breakdown
    counts["trading days"] = exposure.publish_trading_days(store)
    # The speculation section's names and counted entries, the small bets (investing decisions.md 2026-11-22 and
    # 2026-12-12), for the speculation_share view: here, where every sync reaches, so a closed engine gate never
    # leaves them stale. An unreadable file keeps the last list.
    try:
        spec_targets = read_targets(cfg.allocation.targets)
    except ValueError:
        pass
    else:
        counts["speculation names"] = store.replace_speculation_members(
            spec_targets.speculation if spec_targets is not None else None)
    # The long market record's statistics (derive/market_history.py), from what the market step stored. Built whole
    # before anything is written, so a builder that fails is a part of the message and the stored rows stay as they
    # were. The store then replaces the tables one at a time, each in its own transaction: a failure of the store
    # itself partway leaves the tables before it replaced and the rest as they were, until the next derive makes
    # them all again. The failure's own text is cut at FAILURE_CHARS, as the statements failures above are.
    # The return line of the Fidelity accounts (derive/returns.py), from the replay just rebuilt. Derived and rebuilt
    # whole: a failure is a part of the message and leaves the last line as it was.
    progress("returns")
    returns_failed = ""
    try:
        through = prices_mod.last_session(now).isoformat() if now is not None else None
        counts.update(returns_mod.rebuild(store, cfg.scoreboard.benchmark, through))
    except Exception as e:
        said = f"{type(e).__name__}: {e}"
        returns_failed = f"; returns failed: {said[:FAILURE_CHARS]}"
    progress("market history")
    market_failed = ""
    try:
        counts.update(market_history_mod.rebuild(store))
    except Exception as e:
        said = f"{type(e).__name__}: {e}"
        market_failed = f"; market history failed: {said[:FAILURE_CHARS]}"
    msg = ", ".join(f"{k} {v}" for k, v in counts.items())
    for note in (*exp.notes, *((exp.skipped,) if exp.skipped else ())):
        msg += f"; exposure: {note}"
    return sum(counts.values()), msg + splits_failed + returns_failed + market_failed, "ok"


def _step_export(store: Store, cfg: Config, *, now, progress: Progress, **_) -> tuple[int, str, str]:
    if not cfg.export_cockpit:
        return 0, "export.cockpit disabled in config.toml", "skipped"
    progress("writing feed files")
    universe = build_universe(store, cfg.watchlist, classify=cfg.classify, investing_dir=cfg.investing_dir,
                              include_benchmarks=False)
    results = export_cockpit(store, cfg, universe, now)
    written = sum(1 for _, s in results if s == "written")
    msg = ", ".join(f"{name} {status}" for name, status in results)
    if all(s == "skipped" for _, s in results):
        return 0, f"target folder missing ({cfg.export_dir}); " + msg, "skipped"
    return written, msg, "ok"


def _step_check(store: Store, cfg: Config, *, fetch, now, sleep, progress: Progress, **_) -> tuple[int, str, str]:
    # The checks' own failures are findings about the checks, not a failed sync: the step is ok unless the
    # frame itself breaks (that raises and run_sync records an error, which exit_code ignores).
    progress("checks")
    rep = check_mod.run_check(cfg, fetch=fetch, now=now, store=store, sleep=sleep)
    msg = f"{rep.holds} holds found, {rep.open_holds} open, {rep.warns} warnings, {len(rep.errors)} errors"
    if rep.errors:
        msg += ": " + "; ".join(rep.errors)
    return rep.holds + rep.warns, msg, "ok"


def _tail() -> str:
    """The last three lines of the traceback being handled, on one line."""
    return " | ".join(traceback.format_exc().strip().splitlines()[-3:])


def _records(store: Store, cfg: Config, now: datetime) -> tuple[str, str | None]:
    """The engine step's records, built under its gate right after the scores: the picks journal's outcomes
    (`outcomes.run`), then the scoreboard (`scoreboard.run`), then the company figures ledger (`figures.run`), then
    the news log (`news_log.run`, which only adds rows, each stamped `now`). Returns the message fragment (`; picks:
    S of N scored, P problems` or `; picks: <why skipped>`, then `; scoreboard: D days, L lines` or `; scoreboard:
    <why skipped>`, then `; figures: R rows, W watch, P problems` (with `, B reason watch` added only when B of his
    own bars were published, and `, N before his call` only when N symbols have a ledger folder that was not read:
    his call on them is owed) or `; figures: no tracking folder`,
    then `; news log: N new`) and, when one raised, the traceback's tail (the fragment then names the error); None
    when none did. One that raises never stops the others. A ledger that cannot be read is a problem row, not a
    failure."""
    fragment, tails = "", []
    try:
        rep = outcomes_mod.run(store, cfg)
    except Exception as e:  # named in the message; the step goes on and ends `error`
        fragment += f"; picks: {type(e).__name__}: {' '.join(str(e).split())}"
        tails.append(_tail())
    else:
        fragment += (f"; picks: {rep.skipped}" if rep.skipped
                     else f"; picks: {rep.scored} of {rep.calls} scored, {rep.problems} problems")
    try:
        board = scoreboard_mod.run(store, cfg)
    except Exception as e:
        fragment += f"; scoreboard: {type(e).__name__}: {' '.join(str(e).split())}"
        tails.append(_tail())
    else:
        fragment += (f"; scoreboard: {board.skipped}" if board.skipped
                     else f"; scoreboard: {board.days} days, {board.lines} lines"
                     + (", go_live moved since its first build" if board.go_live_moved else ""))
    try:
        figs = figures_mod.run(store, cfg, now=now)
    except Exception as e:
        fragment += f"; figures: {type(e).__name__}: {' '.join(str(e).split())}"
        tails.append(_tail())
    else:
        fragment += (f"; figures: {figs.skipped}" if figs.skipped
                     else f"; figures: {figs.rows} rows, {figs.watch} watch, {figs.problems} problems"
                     + (f", {figs.reasons} reason watch" if figs.reasons else "")
                     + (f", {figs.comparisons} peer comparison" if figs.comparisons else "")
                     + (f", {figs.waiting} before his call" if figs.waiting else ""))
    try:
        log = news_log_mod.run(store, cfg, now=now)
    except Exception as e:
        fragment += f"; news log: {type(e).__name__}: {' '.join(str(e).split())}"
        tails.append(_tail())
    else:
        fragment += f"; news log: {log.new} new"
    return fragment, (" | ".join(tails) if tails else None)


def _step_engine(store: Store, cfg: Config, *, progress: Progress, fetch=http.fetch, now=None, sleep=time.sleep,
                 **_) -> tuple[int, str, str]:
    # After the check: the engine builds only from a derive a full, error-free check run has covered, so a sync whose
    # check failed (or was left out) skips it and the previous scores stay, with their older checked_at.
    progress("scores")
    # One clock, read before the engine: the since-review window's day of his call (D8), the news log, the split, the
    # band record and the checkpoints, so no two of them can fall either side of New York midnight.
    at = now or datetime.now(timezone.utc)
    rep = engine_mod.run(store, cfg, now=at)
    if rep.skipped:
        return 0, rep.skipped, "skipped"
    msg = f"{rep.symbols} symbols, {rep.scores} scores ({rep.held} held), {rep.moves} moves"
    if rep.note:                                # a since-review window not read: said, the step still ok
        msg += f"; {rep.note}"
    # The records (pick outcomes, the scoreboard, the company figures, the news log), under the same gate. A failure
    # is said and makes the step an error, after the split has run as usual. (The band record is one more, kept
    # after a split that returned: it reads what the split publishes. The checkpoints are the last, kept in `done`.)
    progress("picks, scoreboard, figures and news log")
    fragment, records_failed = _records(store, cfg, at)
    msg += fragment

    def done(text: str, *failed: str | None) -> tuple[int, str, str]:
        # The checkpoints, the last thing the step does on every path where the engine ran: a checkpoint keeps the
        # band record's row for its close's day, and the first engine step to score a day is the one that records
        # it (below, after the split), so a checkpoint written any earlier in the step would keep no band for good.
        # Where no band day was recorded this run (the scores' re-check failed, the split raised) an event is still
        # kept the first time it is seen, with whatever band the record holds for its day. Only new events gain a
        # row; an event of a name whose ledger could not be read this run waits for one that reads it (counted in
        # the message); a failure is said, makes the step an error and undoes nothing above.
        progress("checkpoints")
        try:
            marks = checkpoints_mod.run(store, cfg, now=at)
        except Exception as e:
            failed = (*failed, _tail())
            text += f"; checkpoints: {type(e).__name__}: {' '.join(str(e).split())}"
        else:
            text += f"; checkpoints: {marks.new} new" + (f", {marks.waiting} waiting on a ledger"
                                                         if marks.waiting else "")
        tails = [t for t in (records_failed, *failed) if t is not None]
        if tails:
            return rep.scores + rep.moves, f"{text} | {' | '.join(tails)}", "error"
        return rep.scores + rep.moves, text, "ok"

    # What was just written is examined at once by the checker's scores check (the split is not yet written). A partial
    # run: it never stamps checked_at (only a full, error-free run records the derive it covered).
    progress("checking scores")
    chk = check_mod.run_check(cfg, fetch=fetch, now=now, store=store, sleep=sleep, only=["scores"])
    msg += f"; checks: {chk.holds} holds, {chk.warns} warnings, {len(chk.errors)} errors"
    if chk.errors:
        # The split reads scores a failed re-check could not vouch for: nothing is opened, replaced or closed.
        return done(msg + "; split: score re-check failed")
    # The weekly split, under the same gate and after the re-check, so it reads the scores with any hold that
    # re-check opened (the valuation_scores view applies it). Proposals only, never an order; a skipped split never
    # fails the step.
    progress("split")
    failed, record_failed, skipped = None, None, False
    try:
        sp = split_mod.run(store, cfg, checked_at=rep.checked_at, now=at)
    except Exception as e:  # what it wrote before failing is still re-checked below; the step then reports the error
        failed = _tail()
        msg += f"; split: {type(e).__name__}: {' '.join(str(e).split())}; band record: not recorded (split failed)"
    else:
        skipped = bool(sp.skipped)
        if skipped:
            msg += f"; split: {sp.skipped}"
        else:
            msg += f"; split: {sp.opened} new, {sp.replaced} replaced, {sp.spent} spent"
            if sp.notes:        # keys and counts only; one line
                msg += " (notes: " + "; ".join(" ".join(str(n).split()) for n in sp.notes) + ")"
        # The band record, only once split.run has RETURNED: its `publish` rebuilt both band tables before it decided
        # anything, so a skipped split published the day's bands too. A split that raised is not recorded, and the
        # step says so above (`not recorded (split failed)`): a raise cannot tell us the band tables are this run's
        # (it may have come before `publish`, or between its two tables), and a row written from an earlier run's
        # bands could never be put right. The returns above never reach it either: no band table was rebuilt. Only
        # the days not recorded yet are added, each stamped with the [engine] thresholds of this run's config; a band
        # left out for want of its day's scores is counted in the message; a failure is said and makes the step an
        # error, and the check of what the split wrote runs.
        progress("band record")
        try:
            rec = band_history_mod.run(store, cfg.engine, now=at)
        except Exception as e:
            record_failed = _tail()
            msg += f"; band record: {type(e).__name__}: {' '.join(str(e).split())}"
        else:
            msg += f"; band record: {rec.added} new of {rec.seen}"
            if rec.left_out:
                msg += f", {rec.left_out} left out"
    if skipped:
        return done(msg, record_failed)
    # What the split just wrote is examined at once, too: a proposal that breaks a rule is held before anyone reads it.
    progress("checking split")
    chk = check_mod.run_check(cfg, fetch=fetch, now=now, store=store, sleep=sleep, only=["split"])
    msg += f"; split checks: {chk.holds} holds, {chk.warns} warnings, {len(chk.errors)} errors"
    return done(msg, failed, record_failed)


def _step_workbook(store: Store, cfg: Config, *, now, progress: Progress, **_) -> tuple[int, str, str]:
    # The last step, after the engine, so a workbook holds this sync's band day, checkpoints, 52-week ranges,
    # earnings moves, figures and news log. It has no gate of its own: when the engine was skipped (its check did
    # not pass) or left out, the workbooks are still written, from the engine's tables as they last stood. A name
    # left (its file open in Excel, a name that could not be built) is a note in the message and the step is still
    # `ok`; only the run itself breaking is an error (run_sync names it). `skipped` when the setting is off or there
    # is no folder to write to.
    progress("workbooks")
    books = workbook_mod.run(store, cfg, now=now or datetime.now(timezone.utc))
    return books.written, workbook_mod.message(books), "skipped" if books.skipped else "ok"


_RUNNERS: dict[str, Callable] = {
    "connections": _step_connections, "ingest": _step_ingest, "prices": _step_prices, "bars": _step_bars,
    "macro": _step_macro, "market": _step_market, "reports": _step_reports, "sec": _step_sec,
    "filings": _step_filings,
    "funds": _step_funds, "earnings": _step_earnings, "derive": _step_derive, "export": _step_export,
    "check": _step_check, "engine": _step_engine, "workbook": _step_workbook,
}


def run_sync(
    cfg: Config,
    *,
    only: list[str] | None = None,
    skip: list[str] | None = None,
    dry_run: bool = False,
    fetch: http.Fetch = http.fetch,
    now: datetime | None = None,
    yf: Callable[[str, str], list[PriceBar]] | None = None,
    yahoo: yahoo_mod.YahooClient | None = None,
    index_yf=None,
    sleep: Callable[[float], None] = time.sleep,
    progress: Callable[[str, str], None] | None = None,
    keys: KeyHome | None = None,
    origin: str = "manual",
) -> SyncReport:
    """Run the selected steps. `progress(step, detail)` is called as work advances (for a live display). `keys`
    is where the connections step finds its keys; by default the key store, or .env, beside config.toml.
    `origin` says who started the run: `scheduled`, `manual` or `console`. `yahoo` is the Yahoo client the collectors
    ask; by default yfinance, looked up when the run starts. `yf` is the prices step's `(symbol, start) -> bars`;
    `index_yf` is a different thing, the yfinance module itself (or a stand-in) that the market step reads the S&P
    500's closes through, imported when that step runs if not given."""
    now = now or datetime.now(timezone.utc)
    yahoo = yahoo or yahoo_mod.default_client()
    run_id = now.strftime("%Y%m%dT%H%M%SZ")
    steps = _select_steps(only, skip)
    report = SyncReport(run_id=run_id, dry_run=dry_run)
    if dry_run:
        report.steps = [StepResult(s, "dry-run") for s in steps]
        return report
    waited = heartbeat.wait_for_turn(cfg.heartbeat_path, now=now, sleep=sleep)
    beat = heartbeat.Writer(cfg.heartbeat_path, run_id, origin)
    # Up before the store opens: opening applies migrations, and a check started meanwhile waits only for a live
    # heartbeat. The finally removes it again when the open fails.
    beat.start()
    store = None
    try:
        store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
        for step in steps:
            started = utcnow()

            def report_progress(detail: str, _step: str = step) -> None:
                beat.update(_step, detail)
                if progress:
                    progress(_step, detail)

            report_progress("starting")
            try:
                rows, message, status = _RUNNERS[step](store, cfg, fetch=fetch, now=now, yf=yf, yahoo=yahoo,
                                                       index_yf=index_yf, sleep=sleep, progress=report_progress,
                                                       keys=keys)
            except ConfigError as e:
                rows, message, status = 0, str(e), "skipped"
            except Exception as e:  # isolate: log and continue with the next step
                tb = traceback.format_exc().strip().splitlines()
                rows, message, status = 0, f"{type(e).__name__}: {e} | " + " | ".join(tb[-3:]), "error"
            if waited and not report.steps:
                message = f"waited {waited:.0f} s for another sync; {message}"
            finished = utcnow()
            store.log_run(run_id, step, status, rows, message, started, finished, origin)
            report.steps.append(StepResult(step, status, rows, message, started, finished))
    finally:
        if store is not None:
            store.close()
        beat.finish()
    return report

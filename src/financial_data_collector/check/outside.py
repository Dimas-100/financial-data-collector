"""Second opinions from outside: is the newest close what another provider says, and are our figures near
Yahoo's?

`prices2` compares the newest final close of every held symbol with the OTHER provider than the one the bar
came from (Tiingo or Alpaca bar -> Yahoo; Yahoo bar -> Tiingo, and Alpaca where Tiingo does not answer). Tiingo's free
tier answers 429 after about 50 requests an hour, and the sync's own prices step spends that hour just before this
check runs (so Tiingo can refuse every close of a run), so its first 429 ends the Tiingo calls for the run and the rest go
to Alpaca, one request per day's closes (a 401 or 403, the key refused, ends them too). Every close no second source
answered, for any reason, is named in ONE warning (symbol `*`, field `close`, evidence `unchecked`, `reason`,
`causes` and `why`), not a line per symbol, and its open holds and warnings stay open; when every close was compared
there is no warning, and an earlier one clears. `figures` compares trailing EPS, market cap and revenue with
Yahoo's, and our free cash flow with the four quarters of Yahoo's cash flow statement that end on our TTM's period end
(operating cash flow less purchases of property and equipment, as ours is; Yahoo's `freeCashflow` is a levered figure
and is never compared). Neither ever holds on an outside failure: when a provider cannot answer, the
symbol keeps the holds it already had (not asked is not cleared), named in `prices2`'s one warning or, for `figures`,
in an `info` finding.

`annual` compares the newest annual revenue, net income and operating cash flow of each own company (held, or a
candidate the collector bands: `lines.own_companies`) with Yahoo's annual statements for the period ending within
`ANNUAL_MATCH_DAYS` of ours, and warns over `annual_warn`. It never holds: Yahoo is a second opinion, not the filing.
Only a dollar filing is set against dollar statements (our lines are stored in dollars, Yahoo states a company's
statements in the currency it reports in): anything else is an `info` note.

`OutsideSource` is the seam: `YahooSource` is the real one (yfinance, imported only when it is first asked), and
tests pass a fake. The Tiingo side goes through `ctx.fetch` with the configured token.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ..connections.redact import redact
from ..http import HttpError
from ..symbols import to_tiingo, to_yfinance
from . import CHECKS, CheckContext, Finding
from .findings import still_open
from .lines import own_companies

TIINGO_DAY_URL = "https://api.tiingo.com/tiingo/daily/{sym}/prices?startDate={on}&endDate={on}"
PAUSE_SECONDS = 0.5                     # between symbols that are asked about
NOT_COVERED = frozenset({"money_market", "crypto"})
# Alpaca: the same bars endpoint the collector's bars step reads (built here: the checker imports no collector).
ALPACA_BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
ALPACA_CHUNK = 50                       # symbols per request
NO_ALPACA = frozenset({"mutual_fund", "money_market", "crypto"})    # no exchange bars: Alpaca has none for these
STOP_ASKING = frozenset({401, 403, 429})  # the key refused or the rate limit reached: not asked again in the run
NEW_YORK = ZoneInfo("America/New_York")
SPLIT_TOLERANCE = 0.10                  # the two closes differ by the split factor to within this fraction


@dataclass(frozen=True)
class Quote:
    close: float                        # that day's raw (unadjusted) close
    date: str


@dataclass(frozen=True)
class CashFlowQuarter:
    """One quarter of Yahoo's cash flow statement as it states it (spending negative); None where it is blank."""
    period_end: str
    operating: float | None
    ppe: float | None                   # "Purchase Of PPE"
    capex: float | None                 # "Capital Expenditure": may hold more than PPE (leased equipment, intangibles)


@dataclass(frozen=True)
class Figures:
    trailing_eps: float | None
    market_cap: float | None
    revenue: float | None
    free_cash_flow: float | None        # info's freeCashflow: levered (after interest), kept but never compared
    quarters: tuple[CashFlowQuarter, ...] = ()     # newest first


@dataclass(frozen=True)
class AnnualFigures:
    """One fiscal year of Yahoo's annual statements, in `currency` (the currency the company reports in); None where
    Yahoo leaves a line blank."""
    period_end: str
    currency: str
    revenue: float | None
    net_income: float | None
    ocf: float | None


class OutsideSource(Protocol):
    def quote(self, symbol: str, on: str) -> Quote | None:
        """The raw close on `on` (YYYY-MM-DD), or None when the provider has no bar for that day."""

    def figures(self, symbol: str) -> Figures | None:
        """The provider's headline figures, or None when it has none."""

    def annual(self, symbol: str) -> list[AnnualFigures]:
        """The provider's annual statements, newest first; empty (or None) when it has none."""


def _number(x: object) -> float | None:
    try:
        v = float(x)                   # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


class YahooSource:
    """Yahoo through yfinance, which is imported when first needed: tests and offline runs never load it.
    With `auto_adjust=False` the Close is split-adjusted but not dividend-adjusted, so it equals the day's
    printed close for the newest bar, the only one the checks ask about. yfinance logs each failed call as an
    error of its own; those lines are silenced, since a failure comes back to the check as an exception or None."""

    def quote(self, symbol: str, on: str) -> Quote | None:
        import yfinance as yf
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        end = (date.fromisoformat(on) + timedelta(days=1)).isoformat()
        hist = yf.Ticker(to_yfinance(symbol)).history(start=on, end=end, auto_adjust=False)
        if hist is None or len(hist) == 0:
            return None
        close = _number(hist["Close"].iloc[-1])
        return None if close is None else Quote(close, hist.index[-1].strftime("%Y-%m-%d"))

    def figures(self, symbol: str) -> Figures | None:
        import yfinance as yf
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        ticker = yf.Ticker(to_yfinance(symbol))
        info = ticker.info or {}
        # Yahoo gives a company's statements in the currency it reports in; ours are in dollars
        dollars = (info.get("financialCurrency") or "USD") == "USD"
        figs = Figures(_number(info.get("trailingEps")), _number(info.get("marketCap")),
                       _number(info.get("totalRevenue")) if dollars else None,
                       _number(info.get("freeCashflow")) if dollars else None,
                       _quarters_of(ticker.quarterly_cashflow) if dollars else ())
        return None if figs == Figures(None, None, None, None) else figs

    def annual(self, symbol: str) -> list[AnnualFigures]:
        import yfinance as yf
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        ticker = yf.Ticker(to_yfinance(symbol))
        currency = (ticker.info or {}).get("financialCurrency") or "USD"
        years: dict[str, dict[str, float | None]] = {}
        for frame, line, key in ((ticker.income_stmt, "Total Revenue", "revenue"),
                                 (ticker.income_stmt, "Net Income", "net_income"),
                                 (ticker.cashflow, "Operating Cash Flow", "ocf")):
            if frame is None or len(getattr(frame, "columns", ())) == 0 or line not in frame.index:
                continue
            for col in frame.columns:
                years.setdefault(col.strftime("%Y-%m-%d"), {})[key] = _number(frame.at[line, col])
        return [AnnualFigures(end, currency, v.get("revenue"), v.get("net_income"), v.get("ocf"))
                for end, v in sorted(years.items(), reverse=True)]


def _quarters_of(frame) -> tuple[CashFlowQuarter, ...]:
    """Yahoo's quarterly cash flow frame (rows by line name, a column per quarter end) as quarters, newest first."""
    if frame is None or len(getattr(frame, "columns", ())) == 0:
        return ()

    def cell(line: str, col) -> float | None:
        return _number(frame.at[line, col]) if line in frame.index else None

    out = [CashFlowQuarter(col.strftime("%Y-%m-%d"), cell("Operating Cash Flow", col), cell("Purchase Of PPE", col),
                           cell("Capital Expenditure", col)) for col in frame.columns]
    return tuple(sorted(out, key=lambda q: q.period_end, reverse=True))


def default_source() -> OutsideSource:
    return YahooSource()


# ---- helpers ---------------------------------------------------------------------------------------

def _num(x: float) -> str:
    return f"{x:.6g}"


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _failure(ctx: CheckContext, check_name: str, symbol: str, field: str, date_from: str, why: object) -> list[Finding]:
    """An outside source could not answer: one `info` finding, plus the symbol's open holds and warnings of
    this check so recording the run leaves them open. An info never takes the key of a finding kept open."""
    note = redact(why, _secrets(ctx))
    kept = still_open(ctx.store, check_name, symbol)
    info = Finding(check_name, symbol, field, date_from, None, "info", note, {})
    return kept if any((k.field, k.date_from) == (field, date_from) for k in kept) else kept + [info]


def _secrets(ctx: CheckContext) -> list[str | None]:
    return [ctx.cfg.tiingo_token, ctx.cfg.apca_key_id, ctx.cfg.apca_secret]


def _covered(ctx: CheckContext) -> list[str]:
    types = ctx.store.check_asset_types()
    return [s for s in ctx.store.check_held_symbols() if types.get(s) not in NOT_COVERED]


def _price_covered(ctx: CheckContext) -> list[str]:
    """Held symbols plus the benchmarks (a wrong SPY close would skew every measure built on it), each once."""
    types = ctx.store.check_asset_types()
    symbols = set(ctx.store.check_held_symbols()) | set(ctx.store.check_benchmark_symbols())
    return sorted(s for s in symbols if types.get(s) not in NOT_COVERED)


def _split_adjusted(ours: float, theirs: float, factor: float) -> tuple[float, float]:
    """On a split day one provider may still show the pre-split price: divide the pre-split side by the factor.
    Which side that is shows in the ratio, whichever way the split went."""
    if factor != 1 and factor > 0 and ours > 0 and theirs > 0:
        r = ours / theirs
        if abs(r / factor - 1) <= SPLIT_TOLERANCE:
            return ours / factor, theirs
        if abs(1 / r / factor - 1) <= SPLIT_TOLERANCE:
            return ours, theirs / factor
    return ours, theirs


def _difference(ours: float, theirs: float, factor: float, warn: float) -> tuple[float, bool]:
    """How far apart two closes are, as a fraction of `theirs`, and whether a split explains part of it. The raw
    closes are compared first; the split is allowed in only when the raw difference is over `warn` and the
    split-adjusted one is smaller (a 1.05 stock dividend must not turn two equal closes into a 5% difference)."""
    raw = abs(ours - theirs) / abs(theirs)
    if raw <= warn or factor == 1:
        return raw, False
    a, b = _split_adjusted(ours, theirs, factor)
    adjusted = abs(a - b) / abs(b)
    return (adjusted, True) if adjusted < raw else (raw, False)


def _tiingo_quote(ctx: CheckContext, symbol: str, on: str) -> Quote | None:
    raw = ctx.fetch(TIINGO_DAY_URL.format(sym=to_tiingo(symbol), on=on),
                    {"Authorization": f"Token {ctx.cfg.tiingo_token}", "Accept": "application/json"})
    data = json.loads(raw or b"[]")
    for o in data if isinstance(data, list) else []:
        close = _number(o.get("close")) if isinstance(o, dict) else None
        if close is not None:
            return Quote(close, str(o.get("date"))[:10])
    return None


def _ny_day(stamp: object) -> str | None:
    """The New York date of an Alpaca bar time (a daily bar is stamped at New York midnight, in UTC)."""
    try:
        return datetime.fromisoformat(str(stamp)[:19] + "+00:00").astimezone(NEW_YORK).date().isoformat()
    except ValueError:
        return None


def _alpaca_closes(ctx: CheckContext, symbols: list[str], on: str) -> dict[str, Quote]:
    """Alpaca's close as traded (`adjustment=raw`) on `on` for each of `symbols` it has one for, in one request per
    ALPACA_CHUNK symbols. The key pair travels only in the request headers."""
    headers = {"APCA-API-KEY-ID": ctx.cfg.apca_key_id or "", "APCA-API-SECRET-KEY": ctx.cfg.apca_secret or ""}
    out: dict[str, Quote] = {}
    for i in range(0, len(symbols), ALPACA_CHUNK):
        q = {"symbols": ",".join(symbols[i:i + ALPACA_CHUNK]), "timeframe": "1Day", "start": on,
             "adjustment": "raw", "feed": "sip", "limit": 10000}
        page = json.loads(ctx.fetch(f"{ALPACA_BARS_URL}?{urlencode(q)}", headers) or b"{}")
        bars = page.get("bars") if isinstance(page, dict) else None
        for sym, rows in (bars.items() if isinstance(bars, dict) else ()):
            for b in rows or ():
                close = _number(b.get("c")) if isinstance(b, dict) else None
                if close is not None and _ny_day(b.get("t")) == on:
                    out[str(sym).upper()] = Quote(close, on)
    return out


# ---- prices2 ---------------------------------------------------------------------------------------

Bar = tuple[str, float, float, str]     # (date, close, split factor, source)


@dataclass
class _Waiting:
    """A Yahoo close Tiingo did not check, waiting for Alpaca: why Tiingo did not (a short cause and the detail)."""
    symbol: str
    bar: Bar
    cause: str
    why: str


@dataclass(frozen=True)
class _Missed:
    """A close no second source answered for."""
    symbol: str
    on: str
    cause: str                          # short, counted in the warning's reason ("tiingo 429, no alpaca keys")
    why: str                            # the detail, redacted


def _compare(ctx: CheckContext, symbol: str, bar: Bar, quote: Quote, other: str) -> list[Finding] | _Missed:
    """One close against another provider's answer for the same day (`other` names it)."""
    cfg = ctx.cfg.check
    on, ours, factor, source = bar
    if quote.close == 0:
        return _Missed(symbol, on, f"{other.lower()} close is 0", f"not compared: {other}'s close for {on} is 0")
    diff, split_used = _difference(ours, quote.close, factor, cfg.price_warn)
    evidence = {"ours": ours, "theirs": quote.close, "source": source, "other": other.lower(), "date": on,
                "difference": round(diff, 6), "split_factor": factor, "split_adjusted": split_used}
    text = f"close {_num(ours)} on {on} ({source}) is {_pct(diff)} from {other}'s {_num(quote.close)}"
    if diff > cfg.price_hold:
        return [Finding("prices2", symbol, "*", on, None, "hold", text + f" (more than {_pct(cfg.price_hold)})", evidence)]
    if diff > cfg.price_warn:
        return [Finding("prices2", symbol, "close", on, None, "warn", text + f" (more than {_pct(cfg.price_warn)})", evidence)]
    return []


def _unusable(name: str, quote: Quote | None, on: str) -> tuple[str, str] | None:
    """(cause, detail) when a provider's answer is no close for `on`, else None."""
    if quote is None:
        return f"{name.lower()} no close", f"{name} has no close for {on}"
    if quote.date != on:
        return f"{name.lower()} wrong day", f"{name} answered for {quote.date}, not {on}"
    return None


def _http_cause(name: str, e: Exception) -> str:
    if isinstance(e, HttpError):
        return f"{name} {e.status}" if e.status else f"{name} unreachable"
    return f"{name} error"


def second_price(ctx: CheckContext) -> list[Finding]:
    """The newest final close of each held symbol and benchmark against another provider's, never the close's own:
    a Tiingo or Alpaca close against Yahoo's, a Yahoo close against Tiingo's, or Alpaca's where Tiingo does not
    answer. Over `price_hold` apart is a hold on every value ("*"); over `price_warn` is a warning on the close.
    A 429, 401 or 403 from Tiingo ends the Tiingo calls for the run (as from Alpaca, Alpaca's); every close no
    second source answered is one warning, symbol "*", with its symbol in the evidence and its open findings kept."""
    out: list[Finding] = []
    missed: list[_Missed] = []
    asked = 0
    tiingo_stop: str | None = None
    waiting: list[_Waiting] = []
    for symbol in _price_covered(ctx):
        bar = ctx.store.check_newest_final_bar(symbol)
        if bar is None:
            continue
        on, _ours, _factor, source = bar
        if source == "yfinance":
            if not ctx.cfg.tiingo_token:
                waiting.append(_Waiting(symbol, bar, "no tiingo token", "no Tiingo token"))
                continue
            if tiingo_stop:
                waiting.append(_Waiting(symbol, bar, tiingo_stop, f"Tiingo not asked again after its {tiingo_stop}"))
                continue
            if asked:
                ctx.sleep(PAUSE_SECONDS)
            asked += 1
            try:
                quote = _tiingo_quote(ctx, symbol, on)
            except Exception as e:           # one symbol Tiingo will not answer must not stop the rest
                cause = _http_cause("tiingo", e)
                if isinstance(e, HttpError) and e.status in STOP_ASKING:
                    tiingo_stop = cause          # the key refused or the limit reached: not asked again this run
                waiting.append(_Waiting(symbol, bar, cause, redact(f"Tiingo: {type(e).__name__}: {e}", _secrets(ctx))))
                continue
            bad = _unusable("Tiingo", quote, on)   # Tiingo posts a day's close hours after Alpaca has it
            if bad:
                waiting.append(_Waiting(symbol, bar, *bad))
                continue
            got = _compare(ctx, symbol, bar, quote, "Tiingo")
        else:
            if asked:
                ctx.sleep(PAUSE_SECONDS)
            asked += 1
            try:
                quote = ctx.outside.quote(symbol, on)
            except Exception as e:           # one symbol an outside source will not answer must not stop the rest
                missed.append(_Missed(symbol, on, "yahoo error",
                                      redact(f"Yahoo: {type(e).__name__}: {e}", _secrets(ctx))))
                continue
            bad = _unusable("Yahoo", quote, on)
            if bad:
                missed.append(_Missed(symbol, on, *bad))
                continue
            got = _compare(ctx, symbol, bar, quote, "Yahoo")
        if isinstance(got, _Missed):
            missed.append(got)
        else:
            out += got
    if waiting:
        found, more = _alpaca_round(ctx, waiting, asked)
        out += found
        missed += more
    return out + _unchecked(ctx, missed)


def _alpaca_round(ctx: CheckContext, waiting: list[_Waiting], asked: int) -> tuple[list[Finding], list[_Missed]]:
    """The Yahoo closes Tiingo did not check, asked of Alpaca, one request per day's closes; what it could not
    answer comes back as missed, its cause joined to Tiingo's."""
    types = ctx.store.check_asset_types()
    keys = bool(ctx.cfg.apca_key_id and ctx.cfg.apca_secret)
    out: list[Finding] = []
    why_not: dict[str, tuple[str, str]] = {}         # symbol -> (cause, detail) of Alpaca's not answering
    alpaca_stop: str | None = None
    by_day: dict[str, list[_Waiting]] = {}
    for w in waiting:
        kind = types.get(w.symbol)
        if not keys:
            why_not[w.symbol] = ("no alpaca keys", "no Alpaca key pair")
        elif kind in NO_ALPACA:
            why_not[w.symbol] = (f"no alpaca bars for a {kind}", f"Alpaca has no bars for a {kind}")
        else:
            by_day.setdefault(w.bar[0], []).append(w)
    for on, ws in sorted(by_day.items()):
        if alpaca_stop:
            why_not.update({w.symbol: (alpaca_stop, f"Alpaca not asked again after its {alpaca_stop}") for w in ws})
            continue
        if asked:
            ctx.sleep(PAUSE_SECONDS)
        asked += 1
        try:
            quotes = _alpaca_closes(ctx, [w.symbol for w in ws], on)
        except Exception as e:           # the fallback failing leaves these closes unchecked and says why
            cause = _http_cause("alpaca", e)
            if isinstance(e, HttpError) and e.status in STOP_ASKING:
                alpaca_stop = cause
            detail = redact(f"Alpaca: {type(e).__name__}: {e}", _secrets(ctx))
            why_not.update({w.symbol: (cause, detail) for w in ws})
            continue
        for w in ws:
            got = _compare(ctx, w.symbol, w.bar, quotes[w.symbol], "Alpaca") if w.symbol in quotes else \
                _Missed(w.symbol, on, "alpaca no close", f"Alpaca has no close for {on}")
            if isinstance(got, _Missed):
                why_not[w.symbol] = (got.cause, got.why)
            else:
                out += got
    missed = [_Missed(w.symbol, w.bar[0], f"{w.cause}, {why_not[w.symbol][0]}", f"{w.why}; {why_not[w.symbol][1]}")
              for w in waiting if w.symbol in why_not]
    return out, missed


def _unchecked(ctx: CheckContext, missed: list[_Missed]) -> list[Finding]:
    """The closes no second source answered: ONE warning naming them, with each one's open holds and warnings kept
    (not asked is not cleared). Nothing when every close was compared, so an earlier warning clears."""
    if not missed:
        return []
    kept = [f for m in missed for f in still_open(ctx.store, "prices2", m.symbol)]
    causes: dict[str, int] = {}
    for m in missed:
        causes[m.cause] = causes.get(m.cause, 0) + 1
    reason = "; ".join(f"{c}: {n}" for c, n in sorted(causes.items(), key=lambda kv: (-kv[1], kv[0])))
    n = len(missed)
    symbols = sorted(m.symbol for m in missed)
    return kept + [Finding("prices2", "*", "close", max(m.on for m in missed), None, "warn",
                           f"{n} close{'s' if n != 1 else ''} not compared with a second source ({reason})",
                           {"unchecked": symbols, "reason": reason, "causes": causes,
                            "why": {m.symbol: m.why for m in missed}, "dates": {m.symbol: m.on for m in missed}})]


# ---- figures ---------------------------------------------------------------------------------------

FIELDS = (("eps_ttm", "trailing_eps"), ("market_cap", "market_cap"), ("revenue_ttm", "revenue"))
# (our valuation column, the outside figure); fcf_ttm is compared with Yahoo's quarters (`_yahoo_fcf`)
DEPENDENTS = {"eps_ttm": ("pe",), "revenue_ttm": ("ps",), "market_cap": ("shares", "ps", "p_fcf"),
              "fcf_ttm": ("p_fcf",)}
# what is built on a figure, or it on: a hold on the figure holds them too, or they would show a number built on
# it. Our market cap is close x shares, so a market cap far from Yahoo's means the share count is suspect too.
SMALL_EPS = 0.25                # EPS this small on both sides: a few cents of rounding is a big fraction, warn only
QUARTER_MATCH_DAYS = 10         # Yahoo labels a quarter by month end; SEC's period end of a 52-53 week year is days off
QUARTER_DAYS = (75, 105)        # consecutive quarters are this many days apart
PPE_LINE, CAPEX_LINE = "Purchase Of PPE", "Capital Expenditure"


def _warn_only(column: str, ours: float, theirs: float, capex_line: str | None = None) -> str | None:
    """Why a comparison may warn but never hold, or None. Yahoo's Capital Expenditure may hold more than purchases of
    property and equipment (ours), so a free cash flow built on it can differ by definition alone."""
    if column == "fcf_ttm" and capex_line != PPE_LINE:
        return "Yahoo's capital expenditure may count more than purchases of property and equipment"
    if column == "eps_ttm" and max(abs(ours), abs(theirs)) < SMALL_EPS:
        return "EPS this small is mostly rounding"
    return None


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def _yahoo_fcf(quarters: tuple[CashFlowQuarter, ...], period_end: str | None) -> tuple[float | None, str, list[str]]:
    """Yahoo's free cash flow over the four quarters ending on our TTM's period end (within QUARTER_MATCH_DAYS):
    operating cash flow less purchases of property and equipment when it states them for all four, else less its
    capital expenditure. Returns (value, the spending line used, the quarter ends) or (None, why not, [])."""
    if not period_end:
        return None, "our TTM has no period end", []
    match = [i for i, q in enumerate(quarters) if abs(_days(q.period_end, period_end)) <= QUARTER_MATCH_DAYS]
    if not match:
        return None, f"Yahoo's newest quarter ends {quarters[0].period_end}, ours {period_end}", []
    four = quarters[match[0]:match[0] + 4]
    ends = [q.period_end for q in four]
    if len(four) < 4 or not all(QUARTER_DAYS[0] <= _days(a, b) <= QUARTER_DAYS[1] for a, b in zip(ends, ends[1:])):
        return None, f"Yahoo does not have the four quarters to {period_end}", []
    if any(q.operating is None for q in four):
        return None, f"Yahoo leaves an operating cash flow blank in the four quarters to {period_end}", []
    if all(q.ppe is not None for q in four):
        line, spent = PPE_LINE, [q.ppe for q in four]
    elif all(q.capex is not None for q in four):
        line, spent = CAPEX_LINE, [q.capex for q in four]
    else:
        return None, f"Yahoo leaves capital spending blank in the four quarters to {period_end}", []
    return sum(q.operating for q in four) - sum(abs(x) for x in spent), line, ends


def _not_compared(ctx: CheckContext, symbol: str, column: str, on: str, why: str,
                  holds_only: bool = False) -> list[Finding]:
    """A figure that could not be compared (Yahoo's value is 0): an info saying so, and the open findings on that
    figure and the ratios built on it, which this run could not re-examine. With `holds_only` (Yahoo has no quarters
    to set against ours: a warning made from other quarters says nothing now) only the holds are kept."""
    mine = {column, *DEPENDENTS.get(column, ())}
    kept = [k for k in still_open(ctx.store, "figures", symbol)
            if k.field in mine and (k.severity == "hold" or not holds_only)]
    info = Finding("figures", symbol, column, on, None, "info", f"not compared: {why}", {})
    return kept if any((k.field, k.date_from) == (column, on) for k in kept) else kept + [info]


def outside_figures(ctx: CheckContext) -> list[Finding]:
    """Held stocks whose newest valuation row is ok: each figure against Yahoo's. A figure we lack that Yahoo
    has is a warning on that field; one more than `figure_warn` away is a warning, more than `figure_hold` a
    hold on that field alone."""
    cfg = ctx.cfg.check
    held = set(_covered(ctx))
    out: list[Finding] = []
    asked = 0
    for row in ctx.store.check_newest_valuation():
        symbol = row["symbol"]
        if symbol not in held or row["asset_type"] != "stock" or row["status"] != "ok":
            continue
        if asked:
            ctx.sleep(PAUSE_SECONDS)
        asked += 1
        try:
            figs = ctx.outside.figures(symbol)
            if figs is None:
                raise LookupError("Yahoo has no figures")
        except Exception as e:
            out += _failure(ctx, "figures", symbol, "*", row["date"], f"could not ask Yahoo for figures: {type(e).__name__}: {e}")
            continue
        compared = [(column, getattr(figs, name), {"figure": name}, "") for column, name in FIELDS]
        if figs.quarters:
            theirs, line, ends = _yahoo_fcf(figs.quarters, row["ttm_period_end"])
            if theirs is None:
                out += _not_compared(ctx, symbol, "fcf_ttm", row["date"], line, holds_only=True)
            else:
                spend = "purchases of property and equipment" if line == PPE_LINE else "capital expenditure"
                compared.append(("fcf_ttm", theirs, {"figure": "operating cash flow less " + spend,
                                                     "capex_line": line, "quarters": ends},
                                 f" (four quarters to {ends[0]}, less {spend})"))
        for column, theirs, extra, what in compared:
            ours = row[column]
            if theirs is None:
                continue
            evidence = {"ours": ours, "theirs": theirs, **extra, "date": row["date"]}
            if ours is None:
                out.append(Finding("figures", symbol, column, row["date"], None, "warn",
                                   f"{column} is not known here, but Yahoo has {_num(theirs)}", evidence))
                continue
            if theirs == 0:
                out += _not_compared(ctx, symbol, column, row["date"], f"Yahoo's {extra['figure']} is 0")
                continue
            diff = abs(ours - theirs) / abs(theirs)
            evidence["difference"] = round(diff, 6)
            text = f"{column} {_num(ours)} is {_pct(diff)} from Yahoo's {_num(theirs)}{what}"
            warn_only = _warn_only(column, ours, theirs, extra.get("capex_line"))
            if diff > cfg.figure_hold and warn_only is None:
                out.append(Finding("figures", symbol, column, row["date"], None, "hold", text + f" (more than {_pct(cfg.figure_hold)})", evidence))
                out += [Finding("figures", symbol, dep, row["date"], None, "hold",
                                f"{'behind' if dep == 'shares' else 'built on'} {column}: {text} "
                                f"(more than {_pct(cfg.figure_hold)})", evidence)
                        for dep in DEPENDENTS.get(column, ())]
            elif diff > cfg.figure_warn:
                out.append(Finding("figures", symbol, column, row["date"], None, "warn", text + f" (more than {_pct(cfg.figure_warn)})", evidence))
    return out


# ---- annual ----------------------------------------------------------------------------------------

ANNUAL_ITEMS = ("revenue", "net_income", "ocf")
ANNUAL_MATCH_DAYS = 10          # Yahoo labels a fiscal year by month end; a 52-53 week year ends days off it


def _big(x: float) -> str:
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:.6g}"


def annual(ctx: CheckContext) -> list[Finding]:
    """Each own company's newest annual revenue, net income and operating cash flow against Yahoo's year ending within
    ANNUAL_MATCH_DAYS: more than `annual_warn` apart (as a fraction of Yahoo's) is a warning on that line and our
    period end, for every symbol of the company; never a hold. Yahoo is asked once per company, with a pause between
    companies. When it cannot answer, the company's open warnings are kept (not asked is not cleared)."""
    warn = ctx.cfg.check.annual_warn
    own = set(ctx.store.check_own_symbols())
    out: list[Finding] = []
    asked = 0
    for cik, symbols in own_companies(ctx.store):
        newest = {r["line_item"]: r for r in ctx.store.check_annual_lines(cik) if r["line_item"] in ANNUAL_ITEMS}
        if not newest:
            continue                                       # rows come by period end: the last of each item is newest
        items = [i for i in ANNUAL_ITEMS if i in newest]
        latest = max(newest[i]["period_end"] for i in items)
        if asked:
            ctx.sleep(PAUSE_SECONDS)
        asked += 1
        ask = min(s for s in symbols if s in own)
        try:
            years = ctx.outside.annual(ask)
            if not years:
                raise LookupError("Yahoo has no annual statements")
        except Exception as e:           # one company Yahoo will not answer for must not stop the rest
            item = next(i for i in items if newest[i]["period_end"] == latest)
            note = redact(f"not compared: could not ask Yahoo for {ask}'s annual statements: {type(e).__name__}: {e}",
                          [ctx.cfg.tiingo_token])
            for s in symbols:
                kept = still_open(ctx.store, "annual", s)
                out += kept
                if not any((k.field, k.date_from) == (item, latest) for k in kept):
                    out.append(Finding("annual", s, item, latest, latest, "info", note, {"cik": cik, "asked": ask}))
            continue
        for item in items:
            r = newest[item]
            end, ours = r["period_end"], r["value"]
            base = {"cik": cik, "line_item": item, "period_end": end, "accn": r["accn"], "ours": ours, "asked": ask}

            def finding(severity: str, message: str, evidence: dict) -> list[Finding]:
                return [Finding("annual", s, item, end, end, severity, message, evidence) for s in symbols]

            match = sorted((y for y in years if abs(_days(y.period_end, end)) <= ANNUAL_MATCH_DAYS),
                           key=lambda y: (abs(_days(y.period_end, end)), y.period_end))
            if not match:
                theirs_newest = max(y.period_end for y in years)
                out += finding("info", f"{item} not compared: Yahoo has no fiscal year ending within "
                                       f"{ANNUAL_MATCH_DAYS} days of {end} (its newest ends {theirs_newest})",
                               {**base, "yahoo_newest": theirs_newest})
                continue
            y = match[0]                                   # the nearest
            theirs = getattr(y, item)
            if theirs is None:
                continue
            filing = ctx.store.check_filing_currency(cik, r["accn"])
            evidence = {**base, "theirs": theirs, "yahoo_period_end": y.period_end, "filing_currency": filing,
                        "yahoo_currency": y.currency}
            if filing != "USD" or y.currency != "USD":
                out += finding("info", f"{item} not compared: the filing ({r['accn']}) reported in {filing}, stored "
                                       f"here in dollars, and Yahoo states {y.currency}", evidence)
                continue
            if theirs == 0:
                out += finding("info", f"{item} not compared: Yahoo's is 0 for the year to {y.period_end}", evidence)
                continue
            diff = abs(ours - theirs) / abs(theirs)
            if diff > warn:
                evidence["difference"] = round(diff, 6)
                out += finding("warn", f"{item} for the year to {end} reads {_big(ours)} (filing {r['accn']}), "
                                       f"{_pct(diff)} from Yahoo's {_big(theirs)} for the year to {y.period_end} "
                                       f"(more than {_pct(warn)})", evidence)
    return out


CHECKS["prices2"] = second_price
CHECKS["figures"] = outside_figures
CHECKS["annual"] = annual

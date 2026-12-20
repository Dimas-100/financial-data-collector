"""The valuation engine: fdc sync's `engine` step (no network, no AI).

It runs only once a full, error-free check run has covered the newest derive, so it builds from data the checker has
looked at; until then it writes nothing and says what it waits for. Every symbol's final bars (the benchmarks' too)
are read on their traded basis first (`adjust.traded_closes`: a yfinance close fetched after a split already carries
it), so every figure below takes a split out once. It reads the checker's open holds as missing
values (closes are adjusted over every final bar, then a held close is left out of every window; a held close on
the newest day holds every price-shape row), then
writes one `valuation_scores_raw` row per symbol and metric at the symbol's newest final close, and the symbol's drops
of the last `moves_days` with their causes into `price_moves` (`moves.py`), each stamped with the covering check run's
finish time. Holds opened after the build reach readers through the `valuation_scores` view. It also publishes the
52-week range of every final day of each of those symbols (`range52.py` -> `price_range_52w_raw`) and the move of
its close on each earnings report with the market fund's (`reactions.py` -> `earnings_reactions_raw`), from the same
bars and price holds, and, for each of them with final `daily_bars`, the support and resistance zones and trend lines
of its chart, daily and weekly (`levels.py` -> `price_levels_raw`, `trend_lines_raw`), from those bars. Last, the
50- and 200-day and 10- and 40-week averages of the same held-adjusted closes `shape.py` reads, and how far the
newest close sits from each average, the 52-week high and low and the Fidelity accounts' average cost
(`averages.py` -> `moving_averages_raw`, `price_distances_raw`), and the symbol's move against its sector fund and
the market fund by window, on the same closes, with the window since its thesis was last reviewed for a name past his
own call (`relative.py`, `thesis_dates.py` -> `relative_moves_raw`). And, for each company, its operating profit a share
beside its price week by week and where its price measures have been (`price_check.py` -> `business_price_raw`,
`valuation_ranges_raw`, `earnings_mix_raw`).

This module is the orchestrator: the coverage gate, the per-symbol loop, the hold helpers and the write. The metrics
themselves live in pure modules (`shape.py`, `scores.py`, ...) that the per-symbol loop calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from ..config import Config
from ..models import PriceMove, ScoreRow
from ..store import Store
from . import averages, levels, moves, price_check, range52, reactions, relative, scores, sources, thesis_dates
from .adjust import adjusted_closes, traded_closes
from .shape import INPUTS as PRICE_INPUTS, METRICS as PRICE_METRICS, price_shape
from .valuation import COLUMNS as VALUATION_COLUMNS

PRICE_CHECKS = ("prices2", "impossible", "closes")      # the checks whose '*' hold is about the close itself
_OPEN_END = "9999-12-31"
# The valuation_daily columns a hold can blank: every value, not the keys, period markers or status.
VALUE_FIELDS = tuple(c for c in VALUATION_COLUMNS
                     if c not in ("symbol", "date", "ttm_period_end", "available_from", "status", "status_reason"))


@dataclass(frozen=True)
class EngineReport:
    symbols: int
    scores: int
    held: int
    moves: int
    skipped: str | None
    checked_at: str | None = None    # the covering check run's finish time (set when the build ran)
    ranges: int = 0                  # the price_range_52w days built: every final bar of every scored symbol
    reactions: int = 0               # the earnings_reactions rows built: every report of every scored symbol
    levels: int = 0                  # the price_levels and trend_lines rows built, both frames of every symbol
    averages: int = 0                # the moving_averages rows built, both frames of every symbol
    distances: int = 0               # the price_distances rows built
    relative: int = 0                # the relative_moves rows built: every window of every symbol
    business: int = 0                # the business_price rows built: the weeks of every company measured
    note: str | None = None          # one short line the sync step adds to its message (a since-review window not read)


def _covers(hold: dict, day: str) -> bool:
    return hold["date_from"] <= day <= (hold["date_to"] or _OPEN_END)


def apply_holds(rows: list[dict], holds: list[dict], fields: tuple[str, ...]) -> list[dict]:
    """Copies of `rows` (each with a "date") where a value field is None on a date an open hold covers when the
    hold's field is that field or '*'; each copy gains "_held", the ids of the holds that blanked something."""
    out: list[dict] = []
    for row in rows:
        copy = dict(row)
        held: list[int] = []
        for h in holds:
            if (h["field"] == "*" or h["field"] in fields) and _covers(h, row["date"]):
                held.append(h["id"])
                for f in (fields if h["field"] == "*" else (h["field"],)):
                    if f in copy:
                        copy[f] = None
        copy["_held"] = held
        out.append(copy)
    return out


def price_holds(holds: list[dict]) -> list[dict]:
    """The holds that touch a close: field `close`, or '*' from a PRICE_CHECKS check. A '*' hold from fresh, filings
    or figures is about statements and leaves prices alone, as valuation_latest always shows `close`."""
    return [h for h in holds if h["field"] == "close" or (h["field"] == "*" and h["check_name"] in PRICE_CHECKS)]


def held_bars(bars, holds: list[dict]) -> list[tuple]:
    """`bars` (date first) without the ones on a date a price hold covers. Raw bars: a window over closes reads
    `held_adjusted_bars` instead, which adjusts before it drops, so a held ex-date keeps its split."""
    ph = price_holds(holds)
    return [b for b in bars if not any(_covers(h, b[0]) for h in ph)]


def held_dates(bars, holds: list[dict]) -> set[str]:
    """The dates of `bars` (date first) a price hold covers: the ones `held_bars` drops."""
    ph = price_holds(holds)
    return {b[0] for b in bars if any(_covers(h, b[0]) for h in ph)} if ph else set()


def held_adjusted_bars(bars, holds: list[dict]) -> list[tuple]:
    """The series every price window reads: `bars` (ascending (date, close, dividend, split_factor, source,
    fetched_at), every final bar, each on its traded basis: `adjust.traded_closes(store.final_bars(symbol),
    store.splits_of(symbol))`) adjusted for splits and dividends over ALL of them first, then the dates a price hold
    covers dropped. Each kept bar comes back as (date, adjusted close, 0.0, 1.0, source, fetched_at), so adjusting it
    again is a no-op. Adjusting before dropping keeps a held ex-date's split or dividend applied to every earlier close."""
    adjusted = adjusted_closes([(b[0], b[1], b[2], b[3]) for b in bars])
    ph = price_holds(holds)
    return [(b[0], adj, 0.0, 1.0, b[4], b[5]) for b, (_, adj) in zip(bars, adjusted)
            if not any(_covers(h, b[0]) for h in ph)]


def statement_holds(holds: list[dict]) -> list[dict]:
    """The holds as they apply to valuation_daily rows: every hold (a '*' from any check, statements included, as
    valuation_latest applies them), with a `close` hold widened to '*', since every valuation value of a day is built
    on its close."""
    return [dict(h, field="*") if h["field"] == "close" else h for h in holds]


ANNUAL_ROWS = 12                     # the newest annual rows read for 5-year growth (FY and FY - 5, with room)


def _company(store: Store, cfg: Config, symbol: str, cik: str, day: str, bar: tuple, holds: list[dict],
             insider: tuple[list[dict] | None, str | None] | str | None) -> list[ScoreRow]:
    """A company's scores from its held valuation_daily rows up to `day`: P/E, P/FCF, P/S, EV/EBIT and yield against
    its own history (scores.history_scores; nothing when it has no rows) and the ten fundamentals
    (scores.fundamental_scores, always)."""
    vrows = [r for r in store.valuation_rows(symbol) if r["date"] <= day]
    sh = statement_holds(holds)
    held = apply_holds(vrows, sh, VALUE_FIELDS)
    ttm = store.ttm_rows(cik)
    filings: dict[str, dict | None] = {}

    def filing_of(period_end: str) -> dict | None:
        if period_end not in filings:
            filings[period_end] = store.statement_filing(cik, period_end)
        return filings[period_end]

    out: list[ScoreRow] = []
    if vrows:
        period_end = vrows[-1]["ttm_period_end"]
        out += scores.history_scores(symbol, day, held, ttm, filing_of(period_end) if period_end else None, cik,
                                     cfg.engine, bar=bar, holds=sh)
    out += scores.fundamental_scores(
        symbol, day, held[-1] if held else None, ttm, store.annual_statement_rows(cik, ANNUAL_ROWS),
        store.earnings_events_of(symbol), store.estimate_rows(symbol, scores.ESTIMATE_PERIOD), insider, cik,
        cfg.engine, bar=bar, holds=holds, filing_of=filing_of)
    return out


def _price_check(store: Store, cfg: Config, symbol: str, cik: str, day: str, bars: list[tuple],
                 holds: list[dict]) -> int:
    """Publish the company's business_price, valuation_ranges and earnings_mix rows, from the same held valuation_daily rows
    `_company` ranks and its closes with only the splits taken out. Returns how many weeks it built."""
    vrows = [r for r in store.valuation_rows(symbol) if r["date"] <= day]
    held = apply_holds(vrows, statement_holds(holds), VALUE_FIELDS)
    ttm = store.ttm_rows(cik)
    closes = adjusted_closes([(b[0], b[1], 0.0, b[3]) for b in bars])
    built = price_check.series(closes, held, ttm, day, cfg.engine)
    store.replace_business_price(symbol, built)
    store.replace_valuation_ranges(symbol, price_check.ranges(held, ttm, day, cfg.engine))
    store.replace_earnings_mix(symbol, price_check.mix(held, ttm, day))
    return len(built)


def _insider_feed(cfg: Config):
    """The insider feed, read once per run: a function symbol -> what scores.fundamental_scores takes as `insider`
    (None when the feed is missing, scores.INSIDER_UNREADABLE when it is there but cannot be read, (None, as_of) when
    it does not name the symbol)."""
    path = cfg.investing_dir / "data" / scores.INSIDER_FILE if cfg.investing_dir is not None else None
    try:
        by_symbol, as_of = scores.read_insider(path) if path is not None else ({}, None)
    except scores.InsiderFeedUnreadable:
        return lambda symbol: scores.INSIDER_UNREADABLE
    found = bool(by_symbol) or as_of is not None
    return lambda symbol: (by_symbol.get(symbol), as_of) if found else None


def _held_price_rows(symbol: str, day: str, newest: tuple, on_day: list[dict]) -> list[ScoreRow]:
    reason = "; ".join(h["message"] for h in on_day)
    src = (sources.price(newest[4], newest[0], newest[5]),)
    return [ScoreRow(symbol, day, m, None, None, None, "held", reason, PRICE_INPUTS, src) for m in PRICE_METRICS]


def _moves(store: Store, cfg: Config, sec, day: str, series: list[tuple], market, sector,
           sector_name: str | None) -> list[PriceMove]:
    """The symbol's drops dated in the `moves_days` calendar days up to `day` (moves.find_moves over its held adjusted
    closes and the benchmarks'), each with its causes from the stored earnings events, 8-Ks and headlines."""
    since = (date.fromisoformat(day) - timedelta(days=cfg.engine.moves_days)).isoformat()
    found = moves.find_moves(sec["symbol"], series, market, sector, since, cfg.engine)
    if not found:
        return []
    start = min(m.start_date for m in found)
    cik = sec["cik"]
    events = store.earnings_events_of(sec["symbol"])
    reports = store.current_reports_of(cik, start, day) if cik else []
    headlines = store.headlines_of(sec["symbol"], start, day)
    return [moves.add_causes(m, events, reports, headlines, cik, sector_name) for m in found]


def _reviewed(store: Store, cfg: Config, now: datetime | None) -> tuple[dict[str, str], str | None]:
    """({symbol: last_reviewed}, note): the theses' days (investing's frontmatter, read-only) of the names past his
    own call on the New York day of `now` (the clock when not given): the one rule, `his_call` (decision D8), as the
    workbook and the published ledger ask it. None of the gate's files is read when no thesis gives a day. The window
    is optional: anything that raises here gives no names and a note saying why, never a failed engine step (which
    would lose this run's scores, moves and every other figure)."""
    try:
        from . import his_call   # here, not at the top: his_call -> outcomes -> engine would import a half module
        days = thesis_dates.read(cfg.investing_dir)
        if not days:
            return {}, None
        gate = his_call.read_gate(store, cfg)
        today = his_call.new_york_day(now or datetime.now(timezone.utc))
        return {symbol: day for symbol, day in days.items() if gate.past(symbol, today)}, None
    except Exception as e:
        return {}, f"since review: not measured ({type(e).__name__}: {' '.join(str(e).split())})"


def run(store: Store, cfg: Config, *, now: datetime | None = None) -> EngineReport:
    """The engine step (module docstring). `now` is the clock the since-review window's gate reads its day from (the
    wall clock when not given). A since-review window that cannot be read is left out of every symbol and said in
    `EngineReport.note`; the rest of the run is built as usual."""
    cov = store.engine_coverage()
    if cov is None:
        derive = store.engine_newest_derive()
        why = (f"waiting for a check run to cover derive {derive}" if derive
               else "waiting for a check run: no derive has finished yet")
        return EngineReport(0, 0, 0, 0, why)

    benches: dict[str, tuple[str, list]] = {}

    def benchmark(symbol: str | None) -> tuple[str, list] | None:
        if not symbol:
            return None
        if symbol not in benches:
            fund_bars = traded_closes(store.final_bars(symbol), store.splits_of(symbol))
            benches[symbol] = (symbol, held_adjusted_bars(fund_bars, store.open_holds(symbol)))
        return benches[symbol]

    insider_of = _insider_feed(cfg)
    symbols = store.engine_symbols()
    rows: list[ScoreRow] = []
    found: list[PriceMove] = []
    ranges = reacted = leveled = averaged = measured = related = weeks = 0
    with_bars: list[str] = []            # the scored symbols with final daily bars: the ones whose levels are kept
    # The market fund's final closes as traded and the dates a price hold covers on them: what an earnings report's
    # market move is measured on (split-adjusted between two days, as the name's own move is).
    market = cfg.benchmarks.market
    market_bars = traded_closes(store.final_bars(market), store.splits_of(market)) if market else []
    market_held = held_dates(market_bars, store.open_holds(cfg.benchmarks.market)) if market_bars else set()
    # The owner's average cost per share in the Fidelity brokerage and the Roth, read once per run: accounts chosen
    # by institution and type, never by label, so a position at another broker draws no cost line.
    costs = store.average_costs(averages.FIDELITY, (kind for kind, _ in averages.COST_ITEMS))
    reviewed, note = _reviewed(store, cfg, now)
    for sec in symbols:
        sym = sec["symbol"]
        bars = traded_closes(store.final_bars(sym), store.splits_of(sym))    # as traded: a split is taken out once
        day = bars[-1][0]                    # the newest final close, held or not
        holds = store.open_holds(sym)
        series = held_adjusted_bars(bars, holds)
        # Every final close with its adjusted value, the series above (published as `adjusted_closes`, migration
        # 0060, so a reader outside the collector never re-derives the adjustment). Kept the same way as the range.
        traded = {b[0]: b[1] for b in bars}
        store.replace_adjusted_closes(sym, [(b[0], traded[b[0]], b[1]) for b in series])
        sector_fund = cfg.benchmarks.sectors.get(sec["sector"]) if sec["sector"] else None
        on_day = [h for h in price_holds(holds) if _covers(h, day)]
        if on_day:
            rows += _held_price_rows(sym, day, bars[-1], on_day)
        else:
            rows += price_shape(sym, day, series, benchmark(cfg.benchmarks.market), benchmark(sector_fund))
        if sec["asset_type"] in scores.FUND_TYPES:
            rows += scores.fund_scores(sym, day, store.fund_snapshot_rows(sym), cfg.engine, holds=holds)
        if sec["asset_type"] == "stock" and sec["cik"]:
            rows += _company(store, cfg, sym, sec["cik"], day, bars[-1], holds, insider_of(sym))
            weeks += _price_check(store, cfg, sym, sec["cik"], day, bars, holds)
        found += _moves(store, cfg, sec, day, series, benchmark(cfg.benchmarks.market), benchmark(sector_fund),
                        sec["sector"] if sector_fund else None)
        # The 52-week range of every final day, from the same bars and price holds (the dates held_bars drops), one
        # symbol at a time: a day already right is not rewritten, so a run with nothing new writes nothing.
        held = held_dates(bars, holds)
        days = range52.series(bars, held)
        store.replace_range_52w(sym, days)
        ranges += len(days)
        # How the close moved on the session that first traded on each earnings report, and the market's move
        # between the same two days, kept the same way.
        reacts = reactions.build(store.earnings_reports(sym), bars, held, market_bars, market_held)
        store.replace_earnings_reactions(sym, reacts)
        reacted += len(reacts)
        # The chart's zones and trend lines, daily and weekly, from the symbol's final daily bars (split-adjusted
        # OHLC from the bars step; no price hold applies to them, see levels.py), kept the same way. A symbol with
        # no such bars (a mutual fund, a name the bars step has not read) has none.
        ohlc = store.daily_bars_final(sym)
        if ohlc:
            zone_rows, line_rows = levels.table_rows(ohlc)
            store.replace_price_levels(sym, zone_rows)
            store.replace_trend_lines(sym, line_rows)
            leveled += len(zone_rows) + len(line_rows)
            with_bars.append(sym)
        # The averages of the closes shape.py reads (one 200-day: its vs_200d divides by the newest D row's), and the
        # distances from the newest close, the 52-week ones from the range just built; nothing is measured from a
        # held newest close. Kept the same way.
        avg_rows, dist_rows = averages.table_rows([(b[0], b[1]) for b in series], day, days[-1] if days else None,
                                                  costs.get(sym, {}))
        store.replace_moving_averages(sym, avg_rows)
        store.replace_price_distances(sym, dist_rows)
        averaged += len(avg_rows)
        measured += len(dist_rows)
        # Its move against its sector fund and the market by window, on the same closes and the funds' own (their
        # holds dropped too), since its thesis's last review only once the name is past his call; nothing is
        # measured from a held newest close. Kept the same way.
        rel_rows = [(*r, day) for r in relative.moves(
            series, benchmark(cfg.benchmarks.market), benchmark(sector_fund),
            relative.window_starts(day, reviewed.get(sym)))] if series and series[-1][0] == day else []
        store.replace_relative_moves(sym, rel_rows)
        related += len(rel_rows)
    store.replace_scores(rows, cov["checked_at"])
    store.replace_moves(found, cov["checked_at"])
    store.keep_range_52w(sec["symbol"] for sec in symbols)
    store.keep_adjusted_closes(sec["symbol"] for sec in symbols)
    store.keep_earnings_reactions(sec["symbol"] for sec in symbols)
    store.keep_price_levels(with_bars)
    store.keep_trend_lines(with_bars)
    store.keep_moving_averages(sec["symbol"] for sec in symbols)
    store.keep_price_distances(sec["symbol"] for sec in symbols)
    store.keep_relative_moves(sec["symbol"] for sec in symbols)
    store.keep_price_check(sec["symbol"] for sec in symbols if sec["asset_type"] == "stock" and sec["cik"])
    return EngineReport(len(symbols), len(rows), sum(1 for r in rows if r.status == "held"), len(found), None,
                        cov["checked_at"], ranges, reacted, leveled, averaged, measured, related, weeks, note)

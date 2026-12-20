"""The index comparison (the opportunity system's decision D10): what the owner's picks did against the same dollars
in the benchmark.

Three kinds of line, each a value and its shadow per benchmark day:
  picks          - every stock purchase in the brokerage dated on or after `[scoreboard] go_live`, each matched by a
                   shadow purchase of the benchmark for the same dollars on the same day, every sale by a shadow sale of
                   the same fraction; exited names stay in the record (their proceeds stay as cash). From go-live.
  account        - the brokerage as a whole (its daily holdings plus cash) against its value at go-live and every
                   dollar moved in or out since put into or taken out of the benchmark on its day. Funds (SCHD and the
                   rest) and waiting cash are in this line only.
  legacy:<SYMBOL> - each stock still held on go-live from lots opened before it, from its own first purchase date.
Dividends count on both sides: the benchmark's are inside its adjusted closes, a stock's cash dividends come from the
transactions. A stock is valued at its raw final close (splits applied to the lots' units, never to the price), the
benchmark at its adjusted final close; the checker's open price holds are read as missing (a held benchmark day is
no day at all). Data only: the codes are facts about the book (`units_differ:`, `cost_unknown:`, `left_at_close:`,
`corporate_unmatched:`, ...), never a verdict.

`build_lines` is pure; `run` is the only part that reads or writes, from the `engine` step under its gate.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import date, timedelta

from ..config import Config
from ..models import ScoreboardDay, ScoreboardLine
from ..store import Store
from ..symbols import is_money_market
from . import sources
from .adjust import traded_closes
from .engine import held_adjusted_bars, held_bars
from .history import SPLIT_DAYS, split_recorded

LINES = ("picks", "account", "legacy")
STOCK_TYPES = ("stock", "foreign_filer")
UNITS_TOLERANCE = 0.005           # book units may differ from the positions' by this share of them before it is said
ACCOUNT_KEY = "brokerage"         # the [allocation.accounts] name whose account is measured
EPS = 1e-9
_CORPORATE = ("other", "transfer")      # with units on a stock: a split or corporate action written as a row
_CASH_ON_STOCK = ("dividend", "fee", "other")   # with no units on a stock: cash to its open lots by units


@dataclass(frozen=True)
class ScoreboardReport:
    days: int
    lines: int
    skipped: str | None
    go_live_moved: bool = False       # the configured go_live is not the one the first build used (decision D10)


@dataclass(eq=False)
class _Lot:
    symbol: str
    tag: str                      # pick | legacy
    opened: str
    units: float
    basis: float | None           # what the units still held cost (None: unknown); the value before a first close
    flow: float                   # the dollars it counts in `flows` (its cost; 0 when unknown)
    shadow_units: float = 0.0
    cash: float = 0.0             # its sale proceeds and dividends, kept
    shadow_cash: float = 0.0      # its shadow's sale proceeds, kept


class _Series:
    """An ascending (date, value) series read as "the newest value on or before a day"."""

    def __init__(self, points) -> None:
        pts = sorted((str(d), float(v)) for d, v in points if v is not None)
        self.dates = [d for d, _ in pts]
        self.values = [v for _, v in pts]

    def on(self, day: str) -> float | None:
        i = bisect_right(self.dates, day) - 1
        return self.values[i] if i >= 0 else None


def _r(x: float) -> float:
    return float(round(x, 6)) + 0.0         # sub-cent, and never -0.0


def build_lines(txs: list[dict], stocks: frozenset[str], go_live: str, closes: dict[str, list[tuple[str, float]]],
                bench: list[tuple[str, float]], splits: dict[str, list[tuple[str, float]]],
                account_values: list[tuple[str, float]], flows: list[tuple[str, float]], units_now: dict[str, float],
                *, benchmark: str = "") -> tuple[list[ScoreboardDay], list[ScoreboardLine]]:
    """The scoreboard's days and lines from one account's reconciled transactions (pure).

    The day axis is `bench`'s dates (the benchmark's adjusted final closes, held dates already dropped). A stock's
    close on a day is its newest close in `closes` on or before it; before its first, a lot is worth what it cost.
    Within one day: a price split first, then corporate-action rows, cash, reinvestments, purchases, sales.

    - A `buy` of a symbol in `stocks` opens a lot: its units, its cost (-amount, else units x price, else unknown:
      `cost_unknown:<SYMBOL>`, no shadow), tagged `pick` on or after `go_live`, else `legacy`. Its shadow buys the
      benchmark for the cost at the newest benchmark close on or before the trade date (none: `no_benchmark_close:`).
    - A `sell` takes units FIFO across all the symbol's lots, legacy and pick alike; each lot taken from gets the
      proceeds (amount, else units x price; neither: 0 and `proceeds_unknown:`) for the units it gave, and its shadow
      sells the same fraction of its shadow units at that day's benchmark close. Units the book does not hold are
      `units_short:`.
    - A cash `dividend` on a stock goes to its open lots by units; so does a `fee` or `other` row with cash and no
      units (a tax withheld, cash in lieu). A `reinvest` adds its units to those lots by units and takes its dollars
      from their cash the same way: the dividend became shares, counted once.
    - `other` / `transfer` rows with units on a stock, netted per symbol and day, add to its open lots by units, the
      shadow untouched: a split or corporate action written as a row, never a free pick. With no open lot, units
      arriving open a `legacy` lot of unknown cost, never a pick; on or after `go_live` the picks line says so
      (`corporate_unmatched:<SYMBOL>`: a spin-off's shares, say, are in no line). Units taken away leave the open lots
      by units as a sale at the day's close (no proceeds are known), each lot's shadow selling the same share of itself
      at the benchmark's close, coded `left_at_close:<SYMBOL>` (a transfer out, a merger's departing leg); within
      SPLIT_DAYS of a reverse split (factor under 1) they only take the lots' units, the split's own row. A split in
      `splits` multiplies the open lots' units on its ex-date unless `history.split_recorded` finds its new shares as
      one of those rows (the units held before it: the open units less the rows of the SPLIT_DAYS before the ex-date).
    - `picks` has a day for every benchmark day from `go_live` (0 against 0 before the first pick); `legacy`/<SYMBOL>
      for each symbol still holding legacy units on `go_live`, from its first legacy lot's date. A day's value is units
      x close plus the lots' cash, its shadow shadow units x the benchmark plus shadow cash, `flows` the cost of the
      lots opened so far.
    - `account` is `account_values` from `go_live` to its newest value: the shadow opens with the newest value on or
      before go-live at the benchmark's go-live close, then each of `flows` dated after that value buys (or sells) the
      benchmark on its day; `flows` = the opening value plus the net flows so far.
    - A line holding a symbol on the last benchmark day is coded `units_differ:<SYMBOL>` when the book's units of it
      differ from `units_now` by more than UNITS_TOLERANCE of them.
    The picks line is always returned (with no day from go-live yet: zeros, dated go-live)."""
    b = _Series(bench)
    close_of = {s: _Series(closes.get(s, [])) for s in stocks}
    ordered = sorted(enumerate(txs), key=lambda p: (p[1]["trade_date"], p[0]))
    corporate_rows = [t for _, t in ordered
                      if t.get("symbol") in stocks and t["type"] in _CORPORATE and t.get("units")]

    events: list[tuple] = []
    for sym in sorted(splits):
        if sym in stocks:
            for ex, factor in splits[sym]:
                if factor and factor > 0 and factor != 1:
                    events.append((ex, 0, -1, "split", (sym, float(factor))))
    netted: dict[tuple[str, str], list] = {}
    for seq, t in ordered:
        sym, kind, day = t.get("symbol"), t["type"], t["trade_date"]
        if sym not in stocks:
            continue
        if kind in _CORPORATE and t.get("units"):
            entry = netted.setdefault((day, sym), [seq, 0.0])
            entry[1] += float(t["units"])
        elif kind == "buy":
            events.append((day, 4, seq, "buy", t))
        elif kind == "sell":
            events.append((day, 5, seq, "sell", t))
        elif kind == "reinvest":
            events.append((day, 3, seq, "reinvest", t))
        elif kind in _CASH_ON_STOCK and not t.get("units") and t.get("amount"):
            events.append((day, 2, seq, "cash", (sym, float(t["amount"]))))
    for (day, sym), (seq, units) in netted.items():
        events.append((day, 1, seq, "corporate", (sym, units)))
    events.sort(key=lambda e: (e[0], e[1], e[2]))

    lots: dict[str, list[_Lot]] = {}
    pick_codes: set[str] = set()
    legacy_codes: dict[str, set[str]] = {}
    first_legacy: dict[str, str] = {}

    def code(tag: str, sym: str, what: str) -> None:
        (pick_codes if tag == "pick" else legacy_codes.setdefault(sym, set())).add(f"{what}:{sym}")

    def tag_of(day: str) -> str:
        return "pick" if day >= go_live else "legacy"

    def open_lots(sym: str) -> list[_Lot]:
        return [l for l in lots.get(sym, ()) if l.units > EPS]

    def new_lot(sym: str, tag: str, day: str, units: float, cost: float | None) -> _Lot:
        lot = _Lot(sym, tag, day, units, cost, cost if cost is not None else 0.0)
        lots.setdefault(sym, []).append(lot)
        if tag == "legacy":
            first_legacy.setdefault(sym, day)
        if cost is None:
            code(tag, sym, "cost_unknown")
        else:
            price = b.on(day)
            if price is None or price <= 0:
                code(tag, sym, "no_benchmark_close")
            else:
                lot.shadow_units = cost / price
        return lot

    def apply(event: tuple) -> None:
        day, _, _, kind, data = event
        if kind == "split":
            sym, factor = data
            held = open_lots(sym)
            window = (date.fromisoformat(day) - timedelta(days=SPLIT_DAYS)).isoformat()
            before = sum(l.units for l in held) - sum(float(t["units"]) for t in corporate_rows
                                                      if t["symbol"] == sym and window <= t["trade_date"] < day)
            if held and not split_recorded(corporate_rows, sym, day, before * (factor - 1)):
                for l in held:
                    l.units *= factor
        elif kind == "corporate":
            sym, units = data
            held = open_lots(sym)
            total = sum(l.units for l in held)
            if units > EPS and total > EPS:
                for l in held:
                    l.units += units * l.units / total
            elif units > EPS:
                new_lot(sym, "legacy", day, units, None)
                if day >= go_live:           # e.g. a spin-off's shares: no pick, no line; the picks line is incomplete
                    code("pick", sym, "corporate_unmatched")
            elif units < -EPS and total > EPS and _reverse_split_near(splits.get(sym, ()), day):
                keep = 1.0 - min(-units, total) / total
                for l in held:
                    l.units *= keep
            elif units < -EPS and total > EPS:
                # Shares leaving by a row (a transfer out, a merger's departing leg): a sale at the day's close, kept
                # as the lots' cash, each lot's shadow selling the same share of itself at the benchmark's close, so
                # neither side moves on the day. Said, as the close is not what was received.
                out, close, bclose = min(-units, total), close_of[sym].on(day), b.on(day)
                for l in held:
                    take = out * l.units / total
                    fraction = take / l.units
                    l.cash += take * close if close is not None else (l.basis or 0.0) * fraction
                    if bclose is not None:
                        l.shadow_cash += l.shadow_units * fraction * bclose
                        l.shadow_units *= 1.0 - fraction
                    if l.basis is not None:
                        l.basis *= 1.0 - fraction
                    l.units -= take
                    code(l.tag, sym, "left_at_close")
        elif kind == "cash":
            sym, amount = data
            held = open_lots(sym)
            total = sum(l.units for l in held)
            for l in held:
                l.cash += amount * l.units / total
        elif kind == "reinvest":
            t = data
            sym, units = t["symbol"], abs(float(t["units"] or 0.0))
            held = open_lots(sym)
            total = sum(l.units for l in held)
            if not held or units <= EPS:
                return
            amount, price = t.get("amount"), t.get("price")
            dollars = -float(amount) if amount is not None and amount < 0 else units * float(price) if price else None
            shares = [(l, l.units / total) for l in held]
            for l, share in shares:
                l.units += units * share
                if dollars is None:
                    code(l.tag, sym, "cost_unknown")
                    continue
                l.cash -= dollars * share
                if l.basis is not None:
                    l.basis += dollars * share
        elif kind == "buy":
            t = data
            sym, units = t["symbol"], abs(float(t["units"] or 0.0))
            if units <= EPS:
                code(tag_of(day), sym, "units_unknown")
                return
            amount, price = t.get("amount"), t.get("price")
            cost = -float(amount) if amount is not None and amount < 0 else units * float(price) if price else None
            new_lot(sym, tag_of(day), day, units, cost)
        elif kind == "sell":
            t = data
            sym, units = t["symbol"], abs(float(t["units"] or 0.0))
            if units <= EPS:
                code(tag_of(day), sym, "units_unknown")
                return
            amount, price = t.get("amount"), t.get("price")
            proceeds = float(amount) if amount is not None else units * float(price) if price else None
            per_unit = (proceeds or 0.0) / units
            close = b.on(day)
            need, took = units, []
            for l in open_lots(sym):
                if need <= EPS:
                    break
                take = min(l.units, need)
                fraction = take / l.units
                l.cash += per_unit * take
                if close is not None:
                    l.shadow_cash += l.shadow_units * fraction * close
                    l.shadow_units *= 1.0 - fraction
                if l.basis is not None:
                    l.basis *= 1.0 - fraction
                l.units -= take
                need -= take
                took.append(l.tag)
            tags = set(took) or {tag_of(day)}
            for tag in sorted(tags):
                if proceeds is None:
                    code(tag, sym, "proceeds_unknown")
                if need > max(EPS, 1e-6 * units):
                    code(tag, sym, "units_short")

    held_on_go_live: set[str] | None = None

    def snapshot() -> set[str]:
        return {sym for sym, ls in lots.items() if any(l.tag == "legacy" and l.units > EPS for l in ls)}

    nxt = 0

    def apply_while(keep_going) -> None:
        nonlocal nxt, held_on_go_live
        while nxt < len(events) and keep_going(events[nxt][0]):
            if held_on_go_live is None and events[nxt][0] >= go_live:
                held_on_go_live = snapshot()
            apply(events[nxt])
            nxt += 1

    def worth(group: list[_Lot], day: str) -> tuple[float, float, float]:
        value = shadow = spent = 0.0
        price = b.on(day) or 0.0
        for l in group:
            c = close_of[l.symbol].on(day)
            value += (l.units * c if c is not None else (l.basis or 0.0)) + l.cash
            shadow += l.shadow_units * price + l.shadow_cash
            spent += l.flow
        return value, shadow, spent

    pick_days: list[ScoreboardDay] = []
    legacy_days: dict[str, list[ScoreboardDay]] = {}
    for day in b.dates:
        apply_while(lambda d: d <= day)
        if day >= go_live:
            v, s, f = worth([l for ls in lots.values() for l in ls if l.tag == "pick"], day)
            pick_days.append(ScoreboardDay("picks", "", day, _r(v), _r(s), _r(f)))
        for sym in sorted(first_legacy):
            v, s, f = worth([l for l in lots[sym] if l.tag == "legacy"], day)
            legacy_days.setdefault(sym, []).append(ScoreboardDay("legacy", sym, day, _r(v), _r(s), _r(f)))

    # The book against the positions, as of the last benchmark day.
    for sym in sorted(lots):
        book = sum(l.units for l in lots[sym] if l.units > EPS)
        now = float(units_now.get(sym, 0.0) or 0.0)
        scale = max(abs(book), abs(now))
        if scale > EPS and abs(book - now) > UNITS_TOLERANCE * scale:
            for tag in sorted({l.tag for l in lots[sym] if l.units > EPS}):
                code(tag, sym, "units_differ")
    if held_on_go_live is None:          # go-live is past the last benchmark day: the book as of go-live
        apply_while(lambda d: d < go_live)
        held_on_go_live = snapshot()

    common = (sources.config("[scoreboard] go_live", go_live), sources.config("[scoreboard] benchmark", benchmark))

    def line(name: str, sym: str, since: str, days: list[ScoreboardDay], codes: set[str],
             src: tuple[dict, ...]) -> ScoreboardLine:
        last = days[-1] if days else None
        last_date = last.date if last else since
        return ScoreboardLine(name, sym, since, go_live, benchmark, last_date, last.value if last else 0.0,
                              last.shadow_value if last else 0.0, last.flows if last else 0.0, tuple(sorted(codes)),
                              (*src, sources.derived("adjusted close", benchmark, last_date), *common))

    out_days: list[ScoreboardDay] = list(pick_days)
    out_lines = [line("picks", "", go_live, pick_days, pick_codes,
                      (sources.derived("transactions", ACCOUNT_KEY, pick_days[-1].date if pick_days else go_live),))]
    for sym in sorted(held_on_go_live):
        days = legacy_days.get(sym, [])
        if not days:
            continue
        out_days += days
        out_lines.append(line("legacy", sym, first_legacy[sym], days, legacy_codes.get(sym, set()),
                              (sources.derived("transactions", f"{ACCOUNT_KEY}/{sym}", days[-1].date),)))
    account_days, since = _account_days(account_values, flows, go_live, b)
    if account_days:
        out_days += account_days
        last_date = account_days[-1].date
        out_lines.append(line("account", "", since, account_days, set(), tuple(
            sources.derived(label, ACCOUNT_KEY, last_date)
            for label in ("holdings_daily", "cash_daily", "transactions", "unexplained_daily"))))
    return out_days, out_lines


def _reverse_split_near(splits, day: str) -> bool:
    """Whether a split that takes shares away (factor under 1) has its ex-date within SPLIT_DAYS of `day`: a row
    taking shares away then is that split's, as `history.split_recorded` reads it, not shares leaving the account."""
    d = date.fromisoformat(day)
    return any(factor and 0 < factor < 1 and abs((date.fromisoformat(ex) - d).days) <= SPLIT_DAYS
               for ex, factor in splits)


def _account_days(account_values: list[tuple[str, float]], flows: list[tuple[str, float]], go_live: str,
                  b: _Series) -> tuple[list[ScoreboardDay], str]:
    """The whole account's days (see build_lines) and the day they run from."""
    values = _Series(account_values)
    if not values.dates:
        return [], go_live
    i = bisect_right(values.dates, go_live) - 1
    open_date, opening = (values.dates[i], values.values[i]) if i >= 0 else (values.dates[0], values.values[0])
    since = max(go_live, open_date)
    price = b.on(since)
    if price is None or price <= 0:
        return [], since
    units, moved = opening / price, opening
    pending = sorted((str(d), float(a)) for d, a in flows if a is not None and str(d) > open_date)
    j, out = 0, []
    for day in b.dates:
        if day < since or day > values.dates[-1]:
            continue
        while j < len(pending) and pending[j][0] <= day:
            flow_day, amount = pending[j]
            units += amount / (b.on(flow_day) or price)
            moved += amount
            j += 1
        out.append(ScoreboardDay("account", "", day, _r(values.on(day)), _r(units * b.on(day)), _r(moved)))
    return out, since


def run(store: Store, cfg: Config) -> ScoreboardReport:
    """Rebuild scoreboard_daily_raw and scoreboard_lines_raw for the `brokerage` account of `[allocation.accounts]`
    (rows already right are not rewritten). Skipped, both kept, with no `[scoreboard] go_live`, no benchmark, no
    `brokerage` account or no benchmark closes. A purchase on or after go-live of a symbol whose type the warehouse
    does not know is said on the picks line (`type_unknown:<SYMBOL>`): it is in no line until it is typed.

    The scoreboard cannot pick its own start (D10): the first build records its go_live (`scoreboard_start_raw`,
    never changed); a later build with another configured date still builds with it, codes every line
    `go_live_moved` and says so in its report; setting the date back removes the code."""
    sb = cfg.scoreboard
    if not sb.go_live:
        return ScoreboardReport(0, 0, "no [scoreboard] go_live")
    if not sb.benchmark:
        return ScoreboardReport(0, 0, "no [scoreboard] benchmark")
    label = cfg.allocation.accounts.get(ACCOUNT_KEY)
    if not label:
        return ScoreboardReport(0, 0, f"no {ACCOUNT_KEY} in [allocation.accounts]")
    bench_bars = traded_closes(store.final_bars(sb.benchmark), store.splits_of(sb.benchmark))
    bench = [(r[0], r[1]) for r in held_adjusted_bars(bench_bars, store.open_holds(sb.benchmark))]
    if not bench:
        return ScoreboardReport(0, 0, "no benchmark closes")
    txs = store.scoreboard_transactions(label)
    symbols = sorted({t["symbol"] for t in txs if t.get("symbol")})
    types = store.split_asset_types(symbols)
    stocks = frozenset(s for s in symbols if types.get(s) in STOCK_TYPES)
    # a stock at its close as traded: its splits act on the lots' units, never on a close
    closes = {s: [(r[0], r[1]) for r in held_bars(traded_closes(store.final_bars(s), store.splits_of(s)),
                                                  store.open_holds(s))] for s in stocks}
    splits = {s: v for s, v in store.splits_by_symbol().items() if s in stocks}
    units_now: dict[str, float] = {}
    for r in store.split_positions():
        if r["account"] == label and r["symbol"] in stocks and r.get("quantity") is not None:
            units_now[r["symbol"]] = units_now.get(r["symbol"], 0.0) + float(r["quantity"])
    days, lines = build_lines(txs, stocks, sb.go_live, closes, bench, splits, store.scoreboard_account_values(label),
                              store.scoreboard_flows(label), units_now, benchmark=sb.benchmark)
    untyped = {f"type_unknown:{t['symbol']}" for t in txs
               if t["type"] == "buy" and t.get("symbol") and t["trade_date"] >= sb.go_live
               and types.get(t["symbol"], "unknown") == "unknown" and not is_money_market(t["symbol"])}
    if untyped:
        lines = [replace(l, codes=tuple(sorted(set(l.codes) | untyped))) if l.line == "picks" else l for l in lines]
    moved = store.scoreboard_first_go_live(sb.go_live) != sb.go_live
    if moved:
        lines = [replace(l, codes=tuple(sorted(set(l.codes) | {"go_live_moved"}))) for l in lines]
    n_days, n_lines = store.replace_scoreboard(days, lines)
    return ScoreboardReport(n_days, n_lines, None, moved)

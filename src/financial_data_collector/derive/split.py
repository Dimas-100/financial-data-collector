"""The weekly split: how cash waiting in an account is shared across holdings.

`holding_band`: one band (`cheap`, `usual` or `premium`) for a holding, read from its primary valuation scores and
leaning careful; the rows are the symbol's `valuation_scores` view rows as dicts. `household_of` and `plan_split`:
the household's holdings with fund look-through, and the split of one account's waiting cash in whole dollars by
target gap and band, inside every band top, sleeve max and cap. Those are pure: no SQL, no store, no files.

`run` is the lifecycle, called by the engine step after the scores and their re-check (only when its gate is open): for each account
named in config `[allocation.accounts]` it reads the waiting cash, the targets file and the scores (through Store
reads) and opens, replaces or closes that account's proposal. Proposals are a record: a run only adds one or closes
one, never rewrites an open one, and a run with the same cash writes nothing. A proposal, never an order.

A name whose exit stands (his recorded decision to sell out, read by `exits.read_exits` from the investing folder's
research status files) gets nothing new: no line, a note `exiting`, and `exiting` as its gate in allocation_targets.
A name he holds, or trims, after a broken review (`exits.Exits.held`: reviews together, investing 2026-12-13) gets
nothing new either until a later review clears it: no line, a note `held`, and `held` as its gate, after `exiting`.
That gate is also how a reader counting names against the limit of held names leaves it out: the collector reads no
limit and counts none (the investing repo's enroll step and Claude OS do).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Iterable

from ..models import (FUND_TYPES, AllocationProposal, HoldingBandRow, SellFactRow, SplitLine, TargetEntry, TargetRow,
                      Targets)
from ..symbols import is_money_market
from . import sources, week
from .exits import NO_FOLDER, NOT_A_RECORD, UNREADABLE, Exits, folder_missing, read_exits
from .scores import NOT_COMPUTED
from .targets import read_look_through, read_targets

if TYPE_CHECKING:
    from ..config import Config
    from ..store import Store

PRIMARY_COMPANY = ("pe", "p_fcf", "ev_ebit", "ps")
PRIMARY_FUND = ("pe", "dividend_yield")
QUALITY = ("fcf_margin_change", "op_margin_change")
MIN_AVAILABLE = 2                     # fewer primary metrics with a band than this say nothing


def _status_code(row: dict, metric: str) -> str:
    """Why a primary row that is not `ok` with a band does not count."""
    status = row.get("status")
    if status == "held":
        return f"held:{metric}"
    if status == "not_enough_history":
        return f"no_history:{metric}"
    return f"unsupported:{metric}"


def _known(row: dict | None) -> bool:
    return row is not None and row.get("status") == "ok" and row.get("value") is not None


def holding_band(rows: list[dict], is_fund: bool) -> tuple[str, tuple[str, ...], tuple[dict, ...]]:
    """A holding's band, the reason codes, and the rows that decided it.

    rows: the symbol's `valuation_scores` rows ({metric, value, band, status, date, ...}). A company is read from
    `pe`, `p_fcf`, `ev_ebit` and `ps`, a fund from `pe` and `dividend_yield`; a metric counts only when its row is
    `ok` with a band. Fewer than two counted -> `usual` (`one_metric` / `no_metrics`). More than half `premium` ->
    `premium`. No `premium` and more than half `cheap` -> `cheap`, unless a company's free-cash-flow and operating
    margins are both known and both falling (-> `usual`, `quality_falling`); when either margin is not known `cheap`
    stands and says `quality_unknown`. Anything else -> `usual`, `disagree`.

    Reasons: primary metrics that did not count first, in PRIMARY order (`held:<m>`, `unsupported:<m>`,
    `no_history:<m>`, `missing:<m>`), then the verdict codes. The rows returned are the counted primary rows, plus the
    two quality rows when they changed or qualified the result. No code holds a comma (a line's reasons are stored
    comma-joined): `cheap_by:` / `premium_by:` join their metrics with `+` (`cheap_by:pe+p_fcf`).

    A company whose `p_fcf` row is `unsupported` because trailing free cash flow is not positive can never read cheap:
    a vote that would be `cheap` is `usual` with `fcf_not_positive` in place of `cheap_by:` (before the quality rows are
    looked at), any other result keeps its codes and gains `fcf_not_positive` last; the `p_fcf` row joins the rows
    returned either way. A missing free cash flow figure is not that: it says nothing and blocks nothing.
    """
    primary = PRIMARY_FUND if is_fund else PRIMARY_COMPANY
    by_metric = {r["metric"]: r for r in rows}
    fcf = by_metric.get("p_fcf")
    negative_fcf = (not is_fund and fcf is not None and fcf.get("status") == "unsupported"
                    and fcf.get("status_reason") == NOT_COMPUTED["p_fcf"])
    if negative_fcf:
        band, reasons, deciding = _holding_band(by_metric, primary, is_fund, True)
        return band, reasons + ("fcf_not_positive",), deciding + (fcf,)
    return _holding_band(by_metric, primary, is_fund, False)


def _holding_band(by_metric: dict[str, dict], primary: tuple[str, ...], is_fund: bool, negative_fcf: bool
                  ) -> tuple[str, tuple[str, ...], tuple[dict, ...]]:
    """`holding_band`'s vote. With `negative_fcf`, a cheap vote stops at `usual` without its own `cheap_by:` code
    (the caller adds `fcf_not_positive`) and the quality rows are not read."""
    reasons: list[str] = []
    counted: list[tuple[str, dict]] = []
    for metric in primary:
        row = by_metric.get(metric)
        if row is None:
            reasons.append(f"missing:{metric}")
        elif row.get("status") == "ok" and row.get("band") is not None:
            counted.append((metric, row))
        else:
            reasons.append(_status_code(row, metric))
    deciding = tuple(r for _, r in counted)

    n = len(counted)
    if n < MIN_AVAILABLE:
        reasons.append("one_metric" if n == 1 else "no_metrics")
        return "usual", tuple(reasons), deciding

    premium = [m for m, r in counted if r["band"] == "premium"]
    cheap = [m for m, r in counted if r["band"] == "cheap"]
    if 2 * len(premium) > n:
        reasons.append("premium_by:" + "+".join(premium))
        return "premium", tuple(reasons), deciding
    if not premium and 2 * len(cheap) > n:
        if negative_fcf:
            return "usual", tuple(reasons), deciding
        if is_fund:
            reasons.append("cheap_by:" + "+".join(cheap))
            return "cheap", tuple(reasons), deciding
        quality = [by_metric.get(m) for m in QUALITY]
        quality_rows = tuple(q for q in quality if q is not None)
        if all(_known(q) for q in quality) and all(q["value"] < 0 for q in quality):
            reasons.append("quality_falling")
            return "usual", tuple(reasons), deciding + quality_rows
        reasons.append("cheap_by:" + "+".join(cheap))
        if not all(_known(q) for q in quality):
            reasons.append("quality_unknown")
            return "cheap", tuple(reasons), deciding + quality_rows
        return "cheap", tuple(reasons), deciding
    reasons.append("disagree")
    return "usual", tuple(reasons), deciding


# ---------------------------------------------------------------------------------------------------------------------
# The split itself
# ---------------------------------------------------------------------------------------------------------------------

TOL = 0.005               # dollars: a top, a room or a remainder this close to zero is reached
_FLOOR_EPS = 1e-6         # a share of 149.9999999 dollars is 150 whole dollars, not 149
_FILL_RULES = ("trades", "contributions")

# D3 (opportunity system spec 2026-11-15), for gated entries only: an entry the targets file gives any of `tier`,
# `conviction`, `audited`, `reviewed`. An entry with none of them splits exactly as it did before D3.
REVIEW_DAYS = 14          # an earnings report after `reviewed` and more than this many days old bars new money
NAME_WEEK_CAP = 0.01      # new money to one name in a rolling 7 days: at most this share of the account's base
CAP_WINDOW_DAYS = 7       # that rolling window: the days up to and including the cash date, the 7th day back excluded
# Stock lifecycle spec 2026-11-18, section 9: `exiting` comes first and is the one code that is not D3's. It bars any
# entry of the name, with gate fields or without, in whichever account it is filed.
# Reviews together (investing, 2026-12-13): `held`, his hold or trim after a broken review, comes next, and also bars any
# entry of the name until a later review clears it.
GATE_CODES = ("exiting", "held", "not_audited", "low_conviction", "review_overdue")
_GOOD_CONVICTION = ("medium", "high")


def reported_after_review(reviewed: str | None, reports: Iterable[str], day: str) -> str | None:
    """The newest earnings report date after `reviewed` (any, when None) and on or before `day`; None for none. Dates
    are ISO strings and compare as such: a report on the `reviewed` day itself is not after it."""
    after = [r for r in reports if (reviewed is None or r > reviewed) and r <= day]
    return max(after) if after else None


def review_overdue(reviewed: str | None, reports: Iterable[str], day: str) -> bool:
    """Some earnings report dated after `reviewed` (any, when None) and more than REVIEW_DAYS days before `day`: a
    report exactly 14 days old is not overdue, 15 days is; a report on the `reviewed` day, or still ahead of `day`, is
    never overdue."""
    cutoff = (date.fromisoformat(day) - timedelta(days=REVIEW_DAYS)).isoformat()
    return any((reviewed is None or r > reviewed) and r < cutoff for r in reports)


def entry_gate(e: TargetEntry, reports: Iterable[str], day: str | None, exiting: bool = False,
               held: bool = False) -> str | None:
    """Why an entry gets no new money, the first of GATE_CODES that holds: `exiting` (the name's exit stands: his
    recorded decision to sell out, which bars an entry with no gate field too), then, for a gated entry only,
    `not_audited` (no `audited` date), `low_conviction` (conviction not `medium` or `high`, including one that did not
    read), `review_overdue` (only when `day` is given; `reports` are the name's earnings report dates). None for a
    clear entry, and for an ungated one whose name is not exiting. `held` (he holds or trims the name after a broken
    review, not yet cleared) comes after `exiting` and bars an ungated entry too."""
    if exiting:
        return "exiting"
    if held:
        return "held"
    if not e.gated:
        return None
    if e.audited is None:
        return "not_audited"
    if e.conviction not in _GOOD_CONVICTION:
        return "low_conviction"
    if day is not None and review_overdue(e.reviewed, reports, day):
        return "review_overdue"
    return None


@dataclass(frozen=True)
class Household:
    """Every counted account together: `total` (positions plus cash), each name's `direct` dollars, its `indirect`
    dollars through funds with a look-through file, the look-through itself, which symbols are funds, and the
    dollars held in each fund (`fund_values`, with a file or not) for the caps. `untyped`: symbols whose asset type is
    unknown or missing and that have no look-through file; they are in `funds` (for caps, a fund without a file, at
    the assumed weight) and their lines say `type_unknown`."""
    total: float
    direct: dict[str, float]
    indirect: dict[str, float]
    look_through: dict[str, dict[str, float]]
    funds: frozenset[str]
    fund_values: dict[str, float] = field(default_factory=dict)
    untyped: frozenset[str] = frozenset()


@dataclass(frozen=True)
class SplitPlan:
    """The split of one account's waiting cash: its lines (dollars descending, then symbol), what waits for next
    week, and a note `{"symbol", "reason"}` for every entry of the account that ended with no line."""
    lines: tuple[SplitLine, ...]
    waits: float
    notes: tuple[dict, ...]


def household_of(positions: list[dict], cash: dict[str, float], look_through: dict[str, dict[str, float]],
                 fund_symbols: frozenset[str], untyped: frozenset[str] = frozenset()) -> Household:
    """The household from the counted accounts' positions (`account`, `symbol`, `market_value`) and cash.

    A fund with a look-through file adds value x weight to each name it holds (`indirect`); the rest of the fund adds
    to no name. A fund without a file, and anything that is not a fund, counts as a direct holding of itself. Every
    fund's held dollars are also kept in `fund_values`. `untyped` (a subset of `fund_symbols`) is kept as given."""
    direct: dict[str, float] = {}
    indirect: dict[str, float] = {}
    fund_values: dict[str, float] = {}
    total = sum(float(v or 0.0) for v in cash.values())
    for row in positions:
        symbol, value = row["symbol"], float(row.get("market_value") or 0.0)
        total += value
        if symbol in fund_symbols:
            fund_values[symbol] = fund_values.get(symbol, 0.0) + value
        if symbol in fund_symbols and symbol in look_through:
            for name, weight in look_through[symbol].items():
                indirect[name] = indirect.get(name, 0.0) + value * weight
        else:
            direct[symbol] = direct.get(symbol, 0.0) + value
    return Household(total, direct, indirect, dict(look_through), frozenset(fund_symbols), fund_values,
                     frozenset(untyped))


def with_pending(household: Household, lines: Iterable[tuple[str, float]], *, add_to_total: bool) -> Household:
    """The household with another account's open proposal lines (symbol, dollars) counted as pending holdings, the
    way household_of counts a holding: a fund with a file through its weights (`indirect`), a fund without one as
    itself (`direct`) and in `fund_values` (so a cap charges it at the assumed weight), anything else `direct`. The
    total grows only with `add_to_total`: a line's dollars are that account's cash, already in the total when its cash
    row is counted. Returns a new Household; the one given is not changed."""
    direct, indirect, fund_values = dict(household.direct), dict(household.indirect), dict(household.fund_values)
    total = household.total
    for symbol, dollars in lines:
        d = float(dollars)
        if add_to_total:
            total += d
        if symbol in household.funds:
            fund_values[symbol] = fund_values.get(symbol, 0.0) + d
        if symbol in household.funds and symbol in household.look_through:
            for name, weight in household.look_through[symbol].items():
                indirect[name] = indirect.get(name, 0.0) + d * weight
        else:
            direct[symbol] = direct.get(symbol, 0.0) + d
    return Household(total, direct, indirect, household.look_through, household.funds, fund_values, household.untyped)


def _account_entries(account: str, targets: Targets) -> list[TargetEntry]:
    """The entries that send money to `account`: its own (not `pct_of_brokerage`), and every `pct_of_brokerage`
    entry wherever it is filed when the account is the brokerage."""
    return [e for e in targets.entries
            if (e.kind == "pct_of_brokerage" and account == "brokerage")
            or (e.kind != "pct_of_brokerage" and e.account == account)]


def _assumed_weight(household: Household, name: str) -> float:
    """The largest weight of `name` in any look-through file on record (0 when no file lists it): what a fund
    without a file is taken to hold of it."""
    return max((float(w.get(name, 0.0)) for w in household.look_through.values()), default=0.0)


def cap_used(household: Household, name: str) -> float:
    """Dollars of `name` the household already holds, for a cap: held directly, through funds with a file, its own
    value when `name` is itself a fund with a file (`direct` leaves such a fund out), and every held fund without a
    file taken at the assumed weight of `name` (conservative: missing look-through never makes room)."""
    used = household.direct.get(name, 0.0) + household.indirect.get(name, 0.0)
    if name in household.funds and name in household.look_through:
        used += household.fund_values.get(name, 0.0)
    weight = _assumed_weight(household, name)
    if weight > 0:
        for fund, value in household.fund_values.items():
            if fund != name and fund in household.funds and fund not in household.look_through:
                used += value * weight
    return used


@dataclass
class _Line:
    symbol: str
    gap: float
    top: float                 # the line's whole room: today's top; a gated line's add + build room
    band: str
    tilt: float
    weight: float              # the first fill's weight: gap x tilt
    reasons: list[str]
    gated: bool = False
    add: float = 0.0           # gated: room to its target, inside the weekly cap (the first fill)
    build: float = 0.0         # gated and cheap: room past its target to its maximum, inside the cap (the second fill)
    cap: float = 0.0           # gated: the weekly cap left for the name, NAME_WEEK_CAP x base less this week's purchases
    bound: str | None = None   # gated: what its whole room stops at (weekly_cap | at_target | band_top)


@dataclass(frozen=True)
class _Group:
    code: str                  # sleeve_cut:<label, any comma as +> | cap_cut:<symbol> (never a comma: reasons are comma-joined)
    room: float                # dollars (a cap's: dollars of the capped name), never below 0
    coef: dict[str, float]     # line symbol -> how much of the room one dollar on that line uses (only > 0)

    def used(self, amounts: dict[str, float]) -> float:
        return sum(c * amounts.get(s, 0.0) for s, c in self.coef.items())


def _groups(account: str, base: float, held: dict[str, float], household: Household, targets: Targets,
            lines: dict[str, _Line]) -> list[_Group]:
    """Each sleeve of this account with a max, then each cap, as `sum(coef x line) <= room`; a group no line is in
    is left out. A fund without a look-through file is taken at the largest weight of the capped name in any file
    on record (its line says `look_through_assumed`); a name that is neither the capped one nor a fund is not in it."""
    groups: list[_Group] = []
    for sleeve in targets.sleeves:
        if sleeve.account != account or sleeve.high is None:
            continue
        coef = {s: 1.0 for s in sorted(lines) if s in sleeve.members}
        if not coef:
            continue
        room = sleeve.high / 100 * base - sum(float(held.get(m, 0.0)) for m in set(sleeve.members))
        groups.append(_Group(f"sleeve_cut:{sleeve.label.replace(',', '+')}", max(room, 0.0), coef))
    for cap in targets.caps:
        name = cap.symbol
        coef = {}
        for s in sorted(lines):
            if s == name:
                c = 1.0
            elif s in household.funds and s in household.look_through:
                c = float(household.look_through[s].get(name, 0.0))
            elif s in household.funds:
                c = _assumed_weight(household, name)
                if c > 0 and "look_through_assumed" not in lines[s].reasons:
                    lines[s].reasons.append("look_through_assumed")
            else:
                c = 0.0
            if c > 0:
                coef[s] = c
        if not coef:
            continue
        room = cap.high / 100 * household.total - cap_used(household, name)
        groups.append(_Group(f"cap_cut:{name}", max(room, 0.0), coef))
    return groups


def _fill(cash: float, lines: dict[str, _Line], groups: list[_Group]) -> tuple[dict[str, float], dict[str, list[str]]]:
    """Progressive filling: every active line grows in proportion to its weight until a top or a group stops one;
    the stopped lines drop out and the rest share what is left. Returns each line's dollars (not yet rounded) and,
    for a stopped line, what stopped it (group codes, then `band_top`)."""
    syms = sorted(lines)
    x = {s: 0.0 for s in syms}
    stops: dict[str, list[str]] = {s: [] for s in syms}
    for s in syms:
        if lines[s].top <= TOL:
            stops[s].append("band_top")
    active = [s for s in syms if lines[s].weight > 0 and lines[s].top > TOL]
    remaining = cash
    for _ in range(len(syms) + 2):          # every round but the last stops at least one line
        if remaining <= TOL or not active:
            break
        total_weight = sum(lines[s].weight for s in active)
        inc = {s: remaining * lines[s].weight / total_weight for s in active}
        k = 1.0
        for s in active:
            k = min(k, (lines[s].top - x[s]) / inc[s])
        for g in groups:
            use = sum(g.coef.get(s, 0.0) * inc[s] for s in active)
            if use > 0:
                k = min(k, (g.room - g.used(x)) / use)
        k = max(k, 0.0)
        for s in active:
            x[s] += k * inc[s]
        remaining -= k * sum(inc.values())
        full = [g for g in groups if g.room - g.used(x) <= TOL]
        still = []
        for s in active:
            why = [g.code for g in full if s in g.coef]
            if lines[s].top - x[s] <= TOL:
                why.append("band_top")
            if why:
                stops[s] = why
            else:
                still.append(s)
        active = still
        if k >= 1.0:
            break
    return x, stops


def _within_cash(dollars: dict[str, int], kept: list[str], cash: float, min_line: int) -> list[str]:
    """Guard: trims the lines (smallest first) until they sum to at most the cash, and drops a line it trims under
    `min_line` (its dollars wait). Floors of shares that sum to at most the cash cannot pass it, so this never cuts
    in practice. Changes `dollars` in place; returns the lines kept."""
    over = sum(dollars[s] for s in kept) - int(math.floor(cash + 1e-9))
    for s in sorted(kept, key=lambda s: (dollars[s], s)):
        if over <= 0:
            break
        cut = min(over, dollars[s])
        dollars[s] -= cut
        over -= cut
    return [s for s in kept if dollars[s] >= min_line]


@dataclass(frozen=True)
class EntryGap:
    """Where one entry stands, in dollars: what is held (a ratio entry: held directly, household-wide), what the
    target asks for, and the room to the band top (negative past it). `short` is the gap plan_split fills."""
    held_value: float
    target_value: float
    top: float

    @property
    def short(self) -> float:
        return max(0.0, self.target_value - self.held_value)


def entry_gap(e: TargetEntry, base: float, held: dict[str, float], household: Household) -> EntryGap | None:
    """plan_split's gap and top of one entry: a percent entry against `base` (the account's positions plus its cash)
    and its own `held` value; a ratio entry against what the household holds of the name via funds, less what it
    holds directly. None for a ratio entry with nothing via funds (`no_look_through`)."""
    s = e.symbol
    if e.kind == "direct_passive_ratio":
        via_funds = household.indirect.get(s, 0.0)
        if via_funds <= 0:
            return None
        own = household.direct.get(s, 0.0)
        return EntryGap(own, e.target * via_funds, e.high * via_funds - own)
    own = float(held.get(s, 0.0))
    return EntryGap(own, e.target / 100 * base, e.high / 100 * base - own)


def destinations(account: str, base: float, held: dict[str, float], household: Household, targets: Targets,
                 bands: dict[str, tuple[str, tuple[str, ...]]], *, day: str | None = None,
                 reports: dict[str, tuple[str, ...]] | None = None, bought: dict[str, float] | None = None,
                 exiting: frozenset[str] = frozenset(),
                 held_after: frozenset[str] = frozenset()) -> list[tuple[str, float, str, tuple[str, ...]]]:
    """The entries plan_split could give money to (symbol, gap, band, band reasons), in entry order: not `hold`, a
    known rule, not exiting, short of target; a gated entry also past its gates with room inside its weekly cap (a
    cheap one past its target, with build room only, has gap 0). A symbol without a band is `usual` with no reasons.
    `day`, `reports`, `bought` and `exiting` as plan_split takes them."""
    _, _, lines = _candidates(account, base, held, household, targets, bands, {"cheap": 1.0, "usual": 1.0,
                                                                                "premium": 1.0},
                              day=day, reports=reports, bought=bought, exiting=exiting, held_after=held_after)
    return [(s, line.gap, line.band, bands.get(s, ("usual", ()))[1]) for s, line in lines.items()]


def _gated_line(e: TargetEntry, g: EntryGap, band: str, base: float, bought: dict[str, float]
                ) -> tuple[str | None, tuple[float, float, float, str | None]]:
    """D3 for a gated entry past its gates: (why it gets no line, None when it may get one) and its add room, build
    room, weekly cap and bound. Over its maximum -> `over_max`; premium -> `premium`; at or over its target and not
    cheap -> `at_or_over_target`; no room left inside the weekly cap -> `weekly_cap`. Add room: to its target, inside
    the cap; build room (cheap only): from its target to its maximum, inside what the cap leaves. A purchase is never
    counted below zero."""
    if g.top <= TOL:
        return "over_max", (0.0, 0.0, 0.0, None)
    if band == "premium":
        return "premium", (0.0, 0.0, 0.0, None)
    cheap = band == "cheap"
    if g.short <= TOL and not cheap:
        return "at_or_over_target", (0.0, 0.0, 0.0, None)
    cap = NAME_WEEK_CAP * base - max(0.0, float(bought.get(e.symbol, 0.0)))
    add = max(0.0, min(g.short, cap))
    build = max(0.0, min(g.top - g.short, cap - add)) if cheap else 0.0
    uncapped = g.top if cheap else g.short          # its whole room were there no cap
    if cap < uncapped:
        bound = "weekly_cap"
    else:
        bound = "at_target" if build <= TOL else "band_top"
    if add <= TOL and build <= TOL:
        # No room: the cap took it, or (cheap, within a cent of its maximum) the maximum did.
        return ("weekly_cap" if bound == "weekly_cap" else "over_max"), (0.0, 0.0, cap, None)
    return None, (add, build, cap, bound)


def _candidates(account: str, base: float, held: dict[str, float], household: Household, targets: Targets,
                bands: dict[str, tuple[str, tuple[str, ...]]], tilt: dict[str, float], *, day: str | None = None,
                reports: dict[str, tuple[str, ...]] | None = None, bought: dict[str, float] | None = None,
                exiting: frozenset[str] = frozenset(), held_after: frozenset[str] = frozenset()
                ) -> tuple[list[TargetEntry], dict[int, str], dict[str, _Line]]:
    """The account's entries, why each that gets no line was left out (by entry index), and the lines that may get
    money (by symbol, in entry order). An ungated entry whose name is not exiting is read exactly as before D3; a
    gated one meets its gates (`entry_gate`) and `_gated_line`. A name in `exiting` gets no line, gated or not."""
    reports = reports or {}
    bought = bought or {}
    entries = _account_entries(account, targets)
    on_hold = {e.symbol for e in entries if e.rule == "hold"}      # any hold entry of a name in this account wins
    reason_of: dict[int, str] = {}
    seen: set[str] = set()
    lines: dict[str, _Line] = {}
    for i, e in enumerate(entries):
        s = e.symbol
        if s in seen:
            reason_of[i] = "duplicate"
            continue
        seen.add(s)
        if s in on_hold:
            reason_of[i] = "hold"
            continue
        if e.rule not in _FILL_RULES:
            reason_of[i] = "unknown_rule"
            continue
        gate = entry_gate(e, reports.get(s, ()), day, s in exiting, s in held_after)   # None: ungated, not barred
        if gate is not None:
            reason_of[i] = gate
            continue
        g = entry_gap(e, base, held, household)
        if g is None:
            reason_of[i] = "no_look_through"
            continue
        gap, top = g.short, g.top
        rooms = None
        if e.gated:
            why, rooms = _gated_line(e, g, bands[s][0] if s in bands else "usual", base, bought)
            if why is not None:
                reason_of[i] = why
                continue
        elif gap <= TOL:
            reason_of[i] = "at_or_over_target"
            continue
        reasons: list[str] = []
        if s in bands:
            band, band_reasons = bands[s]
            reasons.extend(band_reasons)
        else:
            band = "usual"
        if e.rule == "trades":
            reasons.append("trades_as_contributions")
        if s not in bands:
            reasons.append("no_scores")
        if s in household.untyped:
            reasons.append("type_unknown")
        factor = float(tilt[band])
        if rooms is None:
            lines[s] = _Line(s, gap, top, band, factor, gap * factor, reasons)
        else:
            add, build, cap, bound = rooms
            lines[s] = _Line(s, gap, add + build, band, factor, gap * factor, reasons, True, add, build, cap, bound)
    return entries, reason_of, lines


def _two_fills(cash: float, lines: dict[str, _Line], groups: list[_Group]
               ) -> tuple[dict[str, float], dict[str, list[str]], set[str]]:
    """Adds, then builds (Ruling 5). The first fill shares `cash` over every line by gap x tilt, an ungated line to its
    top and a gated one to its add room (a gated line with none is left out); the second shares what is left over the
    gated lines with build room, by build room x tilt, each group's room less what the first fill used. Returns each
    line's dollars (the sum, not yet rounded, by symbol in sorted order), what stopped each line, and the lines the
    second fill gave money (`build`). An ungated line's stops are the first fill's, as before D3; a gated line's are
    decided once, from its whole room: the group codes of either fill, then its bound when it reached that room
    (the `band_top` mark `_fill` gives a line at its add room or its build room does not carry over)."""
    first = {s: (replace(line, top=line.add) if line.gated else line) for s, line in lines.items()
             if not line.gated or line.add > TOL}
    x1, s1 = _fill(cash, first, groups)
    builds = {s: replace(line, top=line.build, weight=line.build * line.tilt) for s, line in lines.items()
              if line.gated and line.build > TOL}
    x2: dict[str, float] = {}
    s2: dict[str, list[str]] = {}
    if builds:
        rest = [_Group(g.code, max(g.room - g.used(x1), 0.0), g.coef) for g in groups]
        x2, s2 = _fill(cash - sum(x1.values()), builds, rest)
    x = {s: x1.get(s, 0.0) + x2.get(s, 0.0) for s in sorted(lines)}
    stops: dict[str, list[str]] = {}
    built: set[str] = set()
    for s in sorted(lines):
        line = lines[s]
        if not line.gated:
            stops[s] = s1[s]
            continue
        codes: list[str] = []
        for code in s1.get(s, []) + s2.get(s, []):
            if code != "band_top" and code not in codes:
                codes.append(code)
        if line.top - x[s] <= TOL and line.bound is not None:
            codes.append(line.bound)
        stops[s] = codes
        if x2.get(s, 0.0) > TOL:
            built.add(s)
    return x, stops, built


def plan_split(account: str, cash: float, base: float, held: dict[str, float], household: Household,
               targets: Targets, bands: dict[str, tuple[str, tuple[str, ...]]], tilt: dict[str, float],
               min_line: int, *, day: str | None = None, reports: dict[str, tuple[str, ...]] | None = None,
               bought: dict[str, float] | None = None, exiting: frozenset[str] = frozenset(),
               held_after: frozenset[str] = frozenset()) -> SplitPlan:
    """Split `cash` waiting in `account` across its target entries, in whole dollars.

    account: the targets file's account name (`brokerage` also takes every `pct_of_brokerage` entry). base: the
    account's positions plus its cash. held: its positions by symbol. bands: {symbol: (band, reasons)}; a symbol
    without one is `usual` (`no_scores`). tilt: the factor per band. A percent entry's gap is target% x base - held
    and its top max% x base - held; a ratio entry's gap is target x via-funds - direct (household-wide) and its top
    max x via-funds - direct. Money goes by gap x tilt, never past a top, a sleeve's max (its members in this account)
    or a cap (the name household-wide, funds through their look-through; see `cap_used`). Whole dollars (floored);
    a line under `min_line` is folded into the largest line as far as that line's room allows; when no line reaches
    `min_line`, everything placed is folded into the largest share (ties alphabetical) within its room, and waits if
    that is still under `min_line`; the rest waits. A name with any `hold` entry in the account is `hold`, even after
    a duplicate that says otherwise. A name in `household.untyped` says `type_unknown`. Never
    more than the cash, never a `hold` or unknown-rule entry. With no cash (0.005 or less) every entry that could
    have had money is noted `no_cash`.

    D3, for a gated entry only (`TargetEntry.gated`; an entry with no gate field splits exactly as above, whatever
    `day`, `reports` and `bought` say). day: the split's day (the cash date); None skips the review check. reports:
    {symbol: earnings report dates}. bought: {symbol: dollars this account already put into the name in the 7 days
    ending `day`}. After `duplicate`, `hold` and `unknown_rule`, a gated entry gets no line, and a note, when
    `entry_gate` bars it (`not_audited`, `low_conviction`, `review_overdue`), when it is at or past its maximum
    (`over_max`), premium (`premium`: nothing, not a half-tilt line), at or over its target and not cheap
    (`at_or_over_target`), or out of room inside its weekly cap (`weekly_cap`): NAME_WEEK_CAP x `base` less `bought`.
    Its add room is its gap to target inside the cap; a cheap one also has build room, from its target to its maximum
    inside what the cap leaves. Two fills (`_two_fills`): every add first (gap x tilt), then the builds share what is
    left (build room x tilt); proportional, never strictly one name at a time. Its reasons: its band's codes, `build`
    when the second fill gave it money, then what stopped it (`weekly_cap` when the cap set its room, `at_target`
    with no build room at its target, `band_top` at its maximum, or a group's code), then `folded`.

    exiting: the names whose exit stands (`exits.Exits.exiting`). After `duplicate`, `hold` and `unknown_rule`, and
    before every D3 gate, any entry of such a name, gated or not, gets no line and the note `exiting`: its share of the
    cash goes to the other lines as far as their room allows, and the rest waits. What it holds still counts where
    holdings count (the base, a sleeve's room, a cap). With no name exiting the split is exactly what it was.

    held_after: the names he holds or trims after a broken review (`exits.Exits.held`), read the same way right after
    `exiting`, with the note `held`. With no name held the split is exactly what it was.
    """
    cash_in = max(float(cash), 0.0)
    entries, reason_of, lines = _candidates(account, base, held, household, targets, bands, tilt,
                                            day=day, reports=reports, bought=bought, exiting=exiting,
                                            held_after=held_after)
    groups = _groups(account, base, held, household, targets, lines)
    x, stops, built = _two_fills(cash_in, lines, groups)

    # Whole dollars; lines under the minimum go and their dollars fold into the largest line within its room.
    floors = {s: int(math.floor(x[s] + _FLOOR_EPS)) for s in sorted(lines)}
    dollars = dict(floors)
    kept = [s for s in sorted(lines) if dollars[s] >= min_line]
    pool = sum(dollars[s] for s in lines if s not in kept)
    folded = None
    if kept and pool > 0:
        r = min(kept, key=lambda s: (-dollars[s], s))
        on_kept = {s: float(dollars[s]) for s in kept}
        room = lines[r].top - dollars[r]
        for g in groups:
            if r in g.coef:
                room = min(room, (g.room - g.used(on_kept)) / g.coef[r])
        add = min(pool, max(0, int(math.floor(room + _FLOOR_EPS))))
        if add > 0:
            dollars[r] += add
            folded = r
    elif not kept and lines:
        # No line reaches the minimum: everything the fill placed goes to the largest share (ties alphabetical), as
        # far as its room allows (its top, every group over it); still under the minimum, everything waits.
        r = min(lines, key=lambda s: (-x[s], s))
        room = lines[r].top
        for g in groups:
            if r in g.coef:
                room = min(room, g.room / g.coef[r])
        amount = min(int(math.floor(sum(x.values()) + _FLOOR_EPS)), max(0, int(math.floor(room + _FLOOR_EPS))))
        if amount >= min_line:
            dollars[r] = amount
            kept, folded = [r], r
    kept = _within_cash(dollars, kept, cash_in, min_line)

    out = []
    for s in kept:
        line = lines[s]
        reasons = line.reasons + (["build"] if s in built else []) + stops[s] + (["folded"] if s == folded else [])
        out.append(SplitLine(s, dollars[s], round(line.gap, 2), line.band, line.tilt, tuple(reasons)))
    out.sort(key=lambda line: (-line.dollars, line.symbol))

    notes = []
    for i, e in enumerate(entries):
        s = e.symbol
        if i in reason_of:
            notes.append({"symbol": s, "reason": reason_of[i]})
        elif s not in kept:
            # No cash: that is why. A group or its top left it at nothing: that is why. Else its share was under
            # the minimum.
            if cash_in <= TOL:
                why = "no_cash"
            else:
                why = stops[s][0] if floors[s] == 0 and stops[s] else "under_min"
            notes.append({"symbol": s, "reason": why})
    waits = round(cash_in - sum(line.dollars for line in out), 2)
    return SplitPlan(tuple(out), waits, tuple(notes))


# ---------------------------------------------------------------------------------------------------------------------
# The lifecycle: open, replace and close proposals as each account's waiting cash moves
# ---------------------------------------------------------------------------------------------------------------------

_STAMP = "%Y-%m-%dT%H:%M:%SZ"     # Store.utcnow's format: created_at and closed_at
_CMP_EPS = 1e-6                   # dollars: 525.0 counts as 500 + 25 whatever the float leftovers


@dataclass(frozen=True)
class SplitReport:
    """What one run did: proposals opened (none was open), replaced (more cash over an open one) and closed as
    spent; notes for the step (counts and targets-file account names only, never a label); or why it was skipped."""
    opened: int
    replaced: int
    spent: int
    notes: tuple[str, ...]
    skipped: str | None


def _stamp(now: datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime(_STAMP)


def household_rows(positions: list[dict], cash: dict[str, tuple[str, float]], days: int
                   ) -> tuple[list[dict], dict[str, float], int, int]:
    """The household (Call 9, as ruled): investment accounts only, those with a positions snapshot, kept when their
    newest positions date is within `days` of the newest positions date of any account. A kept account's cash counts
    only when its own cash row is within the same cutoff (else 0). Cash-only accounts (a bank, a card) are not in it.

    Returns the kept accounts' positions, their counted cash by label, how many accounts were left out as old, and how
    many kept accounts' cash rows were too old to count."""
    newest_of: dict[str, str] = {}
    for r in positions:
        if r["as_of_date"] > newest_of.get(r["account"], ""):
            newest_of[r["account"]] = r["as_of_date"]
    if not newest_of:
        return [], {}, 0, 0
    cutoff = (date.fromisoformat(max(newest_of.values())) - timedelta(days=days)).isoformat()
    left_out = {a for a, d in newest_of.items() if d < cutoff}
    kept = [r for r in positions if r["account"] not in left_out]
    kept_cash: dict[str, float] = {}
    stale_cash = 0
    for label in sorted(set(newest_of) - left_out):
        if label not in cash:
            continue
        cash_date, amount = cash[label]
        if cash_date < cutoff:
            stale_cash += 1
        else:
            kept_cash[label] = float(amount or 0.0)
    return kept, kept_cash, len(left_out), stale_cash


def _household_notes(left_out: int, stale_cash: int, days: int) -> list[str]:
    notes = []
    if left_out:
        notes.append(f"{left_out} account{'' if left_out == 1 else 's'} older than {days} days left out")
    if stale_cash:
        what = "account's cash row" if stale_cash == 1 else "accounts' cash rows"
        notes.append(f"{stale_cash} {what} older than {days} days not counted")
    return notes


def _held_in(positions: list[dict], label: str) -> dict[str, float]:
    held: dict[str, float] = {}
    for r in positions:
        if r["account"] == label:
            held[r["symbol"]] = held.get(r["symbol"], 0.0) + float(r.get("market_value") or 0.0)
    return held


_NOT_KNOWN = ("one_metric", "no_metrics")
NO_EXITS = Exits({}, frozenset(), ())


def _new_proposal(store: Store, cfg: Config, key: str, label: str, cash_date: str, cash: float, targets: Targets,
                  household: Household, positions: list[dict], fund_symbols: frozenset[str],
                  extra_notes: list[dict], account_type: str | None = None,
                  waiting_since: str | None = None, exits: Exits = NO_EXITS) -> AllocationProposal:
    """One account's proposal for `cash`: the week score of its destinations (`week.week_score`; `waiting_since` is
    the cash date held-back money has waited from, None for none) decides the fraction of the cash that is split, then
    plan_split over its own positions, the household and the bands from its entries' scores, with every line's sources
    (its targets entry, the score rows that decided its band, its tilt) and the proposal's (the cash row, the targets
    file, the score's settings and the drops it counted). What the fraction leaves waits. A name whose exit stands in
    `exits` is no destination and gets no line; what could not be read of the exit of a name this account has an entry
    for is a note (`exits: <symbol>: <what>`), like the targets file's own problems."""
    alloc = cfg.allocation
    held = _held_in(positions, label)
    base = sum(held.values()) + cash
    entries = _account_entries(key, targets)
    entry_of: dict[str, TargetEntry] = {}
    for e in entries:                   # the first entry for a symbol is the one plan_split plans (later: `duplicate`)
        entry_of.setdefault(e.symbol, e)
    symbols = sorted(entry_of)
    rows_of = store.split_scores(symbols)
    bands: dict[str, tuple[str, tuple[str, ...]]] = {}
    deciding: dict[str, tuple[dict, ...]] = {}
    for s in symbols:
        if rows_of.get(s):              # no score row at all: plan_split says `no_scores`
            band, reasons, rows = holding_band(rows_of[s], s in fund_symbols)
            bands[s], deciding[s] = (band, reasons), rows

    # D3's inputs: each name's report dates, and what this account put into each in the 7 days ending on the cash date.
    reports = store.split_report_dates(symbols)
    week_start = (date.fromisoformat(cash_date) - timedelta(days=CAP_WINDOW_DAYS)).isoformat()
    bought = store.split_bought_between(label, week_start, cash_date)

    exiting, held_after = exits.exiting, exits.held
    dests = destinations(key, base, held, household, targets, bands, day=cash_date, reports=reports, bought=bought,
                         exiting=exiting, held_after=held_after)
    drops = store.split_drops([d[0] for d in dests], cash_date, week.DROP_DAYS)
    week_dests = [week.Destination(s, gap, band, s in bands and not any(r in _NOT_KNOWN for r in reasons),
                                   week.unexplained_drop(drops.get(s, []), cash_date))
                  for s, gap, band, reasons in dests]
    since = waiting_since or cash_date
    weeks = (date.fromisoformat(cash_date) - date.fromisoformat(since)).days // 7
    ws = week.week_score(week_dests, weeks_waited=weeks, go_from=alloc.go_from, half_from=alloc.half_from,
                         max_wait_weeks=alloc.max_wait_weeks)
    plan = plan_split(key, cash * ws.fraction, base, held, household, targets, bands, alloc.tilt, alloc.min_line,
                      day=cash_date, reports=reports, bought=bought, exiting=exiting, held_after=held_after)
    plan_notes = list(plan.notes)
    if ws.fraction == 0:                # nothing is split this week: an entry's "no cash" is that the week holds on
        plan_notes = [dict(n, reason="waits_this_week") if n["reason"] == "no_cash" else n for n in plan_notes]

    line_sources = []
    for line in plan.lines:
        # The entry's place in the file: the account it is filed under (a pct_of_brokerage entry filed under roth
        # sends money to the brokerage and is cited as roth/<symbol>).
        src = [sources.feed(targets.file_name, targets.last_revised, f"{entry_of[line.symbol].account}/{line.symbol}")]
        src += _score_sources(line.symbol, deciding.get(line.symbol, ()))
        src.append(sources.config(f"[allocation] tilt.{line.band}", line.tilt))
        line_sources.append(tuple(src))
    notes = (plan_notes + [{"symbol": None, "reason": f"targets: {p}"} for p in targets.problems]
             + [{"symbol": None, "reason": f"exits: {s}: {what}"} for s, what in exits.problems if s in entry_of]
             + extra_notes)
    proposal_sources = [sources.derived("cash_balances", key, cash_date),
                         sources.feed(targets.file_name, targets.last_revised, key)]
    proposal_sources += [sources.config(f"[allocation] {name}", getattr(alloc, name))
                         for name in ("go_from", "half_from", "max_wait_weeks")]
    dropped = {d.symbol: d.drop for d in week_dests if d.drop is not None}
    proposal_sources += [sources.derived("price_moves", p["symbol"], dropped[p["symbol"]]["date"])
                         for p in ws.parts if p["code"] == "drop_no_cause" and p["sign"] == "down"]
    placed = sum(line.dollars for line in plan.lines)          # the dollars placed: cash = placed + waits
    waits = round(cash - placed, 2)
    return AllocationProposal(key, cash_date, cash, placed, waits, plan.lines, tuple(line_sources),
                              tuple(notes), tuple(proposal_sources), account_type, ws.score, ws.verdict, ws.fraction,
                              ws.parts, weeks, ws.forced, since if ws.fraction < 1 else None, RULES_VERSION)


_STAYS_OPEN = "; its open proposal stays open"


def _untyped(asset_type: str | None) -> bool:
    """An asset type the warehouse does not know: missing, empty or `unknown`."""
    return asset_type in (None, "", "unknown")


RESCORE_DAYS = 7                  # a proposal that held money back is scored again once its cash date is this old
# The version of the rules that make a proposal (plan_split, the gates, the week score), stamped on each one written.
# Raise it whenever a change would split the same cash differently: an open proposal stamped older (or not stamped at
# all, as one written before migration 0033) is then made again for the same cash on the next run.
# It is also stamped on every band_history_raw row (derive/band_history.py), a permanent record of each day's band, as
# the only version of the rules that make a band. So raise it, too, whenever `holding_band` or the scores' band /
# percentile rule (derive/scores.py) changes, even when no cash would be split differently: a recorded band can then
# be told from one made under the rules before. (The owner's [engine] thresholds need no raise: each band row stores
# cheap_percentile, premium_percentile and history_years itself.)
# The exit rule (a name whose exit stands gets no line) needed no raise: no proposal made before it could have read
# an exit, the rule changes no band, and an open proposal an exit decision moves under is made again by its own test
# (`_exits_moved`), each time one is decided or taken back, which a version stamp could not do.
RULES_VERSION = 1


def _held_back(p: dict | None) -> bool:
    return p is not None and p.get("fraction") is not None and p["fraction"] < 1


def _older_rules(p: dict) -> bool:
    """An open proposal made under older rules than RULES_VERSION (no stamp counts as older)."""
    return p.get("rules_version") is None or p["rules_version"] < RULES_VERSION


def _exits_moved(p: dict, exits: Exits) -> bool:
    """An open proposal his exit decisions have moved under: it has a line to a name whose exit now stands, or it
    left a name out as `exiting` whose status file was read this run and shows no standing exit (he took it back, or
    `close` archived it). A name whose state is not known this run (no investing folder, no status file, a file that
    cannot be read) moves nothing: an exit is taken as lifted only when a file says so."""
    barred = {"exiting": exits.exiting, "held": exits.held}     # a hold after a broken review moves it the same way
    if any(line.get("symbol") in names for line in p.get("lines") or () for names in barred.values()):
        return True
    return any(isinstance(n, dict) and n.get("reason") in barred and n.get("symbol") in exits.known
               and n.get("symbol") not in barred[n["reason"]] for n in p.get("notes") or ())


def _exit_notes(exits: Exits, missing: bool = False) -> list[str]:
    """The step's notes on what could not be read of the exits: counts only, never a name or a path. `missing`: the
    investing folder config.toml names is not there, so no exit was read at all (`exits.folder_missing`)."""
    unread = sum(1 for _, what in exits.problems if what in (UNREADABLE, NOT_A_RECORD))
    odd = len(exits.problems) - unread
    notes = [f"exits: {NO_FOLDER}"] if missing else []
    if unread:
        notes.append(f"exits: {unread} status file{'' if unread == 1 else 's'} not read")
    if odd:
        notes.append(f"exits: {odd} exit record{'' if odd == 1 else 's'} not as written")
    return notes


def _week_turned(current: dict, cash_date: str) -> bool:
    """An open proposal that held money back, whose cash date is RESCORE_DAYS or more before `cash_date`."""
    days = (date.fromisoformat(cash_date) - date.fromisoformat(current["cash_date"])).days
    return _held_back(current) and days >= RESCORE_DAYS


def _waiting_since(prev: dict | None, left: float | None, min_new: float) -> str | None:
    """The cash date a new proposal's held-back money has waited from: `prev`'s (its `waiting_since`, else its cash
    date) when `prev` held money back and left at least `min_new` waiting; else None (a new wait starts now)."""
    if not _held_back(prev) or left is None or left < min_new - _CMP_EPS:
        return None
    return prev.get("waiting_since") or prev["cash_date"]


@dataclass(frozen=True)
class _State:
    """The warehouse as the split reads it this run: positions, cash rows, the household and which symbols are funds;
    and his exit decisions as the investing folder's status files hold them (`exits`)."""
    positions: list[dict]
    cash_rows: dict[str, tuple[str, float]]
    kept: list[dict]
    kept_cash: dict[str, float]
    n_left_out: int
    n_stale_cash: int
    types: dict[str, str]
    funds: frozenset[str]
    household: Household
    exits: Exits = NO_EXITS


def _state(store: Store, cfg: Config, targets: Targets | None) -> _State:
    alloc = cfg.allocation
    positions = store.split_positions()
    cash_rows = store.split_cash()
    kept, kept_cash, n_left_out, n_stale_cash = household_rows(positions, cash_rows, alloc.household_days)
    look_through = read_look_through(alloc.fund_holdings)
    entries = targets.entries if targets is not None else ()
    symbols = {r["symbol"] for r in positions} | {e.symbol for e in entries} | set(look_through)
    types = store.split_asset_types(sorted(symbols))
    # A fund: typed one, or a symbol with a look-through file whose type is unknown or missing (the file shows it holds
    # other names). Any other symbol of unknown or missing type is, for caps, a fund without a file (`type_unknown`).
    funds = frozenset(s for s in symbols
                      if types.get(s) in FUND_TYPES or (s in look_through and _untyped(types.get(s))))
    untyped = frozenset(s for s in symbols if _untyped(types.get(s)) and s not in look_through)
    household = household_of(kept, kept_cash, look_through, funds | untyped, untyped)
    return _State(positions, cash_rows, kept, kept_cash, n_left_out, n_stale_cash, types, funds, household,
                  read_exits(cfg.investing_dir))


def _score_sources(symbol: str, rows: Iterable[dict]) -> tuple[dict, ...]:
    return tuple(sources.derived(f"valuation_scores {r['metric']}", f"{symbol} {r['metric']}", r.get("date"))
                 for r in rows)


def band_counts(band: str, rows: Iterable[dict], is_fund: bool) -> tuple[int, int]:
    """(primary rows among `rows` whose own band is `band`, primary rows among `rows` that counted): a primary row
    counts when it is `ok` with a band, as `holding_band` counts it. `rows` is what `holding_band` returned as
    deciding; the quality rows and a `p_fcf` row that did not count are not primary rows that counted."""
    primary = PRIMARY_FUND if is_fund else PRIMARY_COMPANY
    counted = [r for r in rows if r["metric"] in primary and r.get("status") == "ok" and r.get("band") is not None]
    return sum(1 for r in counted if r["band"] == band), len(counted)


def band_rows(store: Store, symbols: list[str], funds: frozenset[str]) -> list[HoldingBandRow]:
    """holding_band of each symbol from its valuation_scores rows (holds applied), at its newest score date; a symbol
    with no score row is `usual` / `no_scores`. `agreed` / `counted` are `band_counts` of the deciding rows; for a
    company, the two quality values are those rows' values when `ok`."""
    rows_of = store.split_scores(symbols)
    out = []
    for s in symbols:
        rows = rows_of.get(s) or []
        if not rows:
            out.append(HoldingBandRow(s, None, "usual", ("no_scores",), (), ()))
            continue
        is_fund = s in funds
        band, reasons, deciding = holding_band(rows, is_fund)
        newest = max((r["date"] for r in rows if r.get("date")), default=None)
        agreed, counted = band_counts(band, deciding, is_fund)
        margins = {} if is_fund else {r["metric"]: r["value"] for r in rows
                                      if r["metric"] in QUALITY and _known(r)}
        out.append(HoldingBandRow(s, newest, band, reasons, tuple(r["metric"] for r in deciding),
                                  _score_sources(s, deciding), agreed, counted,
                                  margins.get("fcf_margin_change"), margins.get("op_margin_change")))
    return out


def target_rows(key: str, account_type: str | None, day: str | None, base: float, held: dict[str, float],
                household: Household, targets: Targets, extra_sources: tuple[dict, ...] = (),
                reports: dict[str, tuple[str, ...]] | None = None,
                exiting: frozenset[str] = frozenset(), held_after: frozenset[str] = frozenset()) -> list[TargetRow]:
    """One row per symbol of the account's entries (the first entry, as plan_split plans it; `rule` is `hold` when any
    entry of the name in the account is), with entry_gap's numbers: gap = |target - held| (0 within TOL), side short
    / over / on, top. A ratio entry with nothing via funds has no gap (`no_look_through`). Sources: the targets entry,
    then `extra_sources` (the positions and cash rows), then a ratio entry's look-through files that hold the name.

    D3's columns: `maximum` is the entry's `high` as the file states it (every entry, in the unit of `target`); `gate`
    is `entry_gate` at `day` with the name's `reports` and whether it is in `exiting` (`exiting` for any entry of a
    name whose exit stands; else None for an ungated entry or one in good standing); and `reported_after_review`, for
    a gated entry only, the newest report date after its `reviewed` date and on or before `day`. An exit changes the
    gate alone: what is held, the gap and the top are still the account's."""
    reports = reports or {}
    entries = _account_entries(key, targets)
    on_hold = {e.symbol for e in entries if e.rule == "hold"}
    out: list[TargetRow] = []
    seen: set[str] = set()
    for e in entries:
        s = e.symbol
        if s in seen:
            continue
        seen.add(s)
        src = [sources.feed(targets.file_name, targets.last_revised, f"{e.account}/{s}"), *extra_sources]
        rule = "hold" if s in on_hold else e.rule
        if e.kind == "direct_passive_ratio":
            src += [sources.feed(f"{fund}.csv", None, s) for fund in sorted(household.look_through)
                    if household.look_through[fund].get(s)]
        gate = entry_gate(e, reports.get(s, ()), day, s in exiting, s in held_after)
        after = reported_after_review(e.reviewed, reports.get(s, ()), day) if e.gated and day is not None else None
        g = entry_gap(e, base, held, household)
        if g is None:
            out.append(TargetRow(key, account_type, s, rule, e.kind, e.target, round(household.direct.get(s, 0.0), 2),
                                 None, None, None, day, tuple(src), "no_look_through", e.high, gate, after))
            continue
        diff = g.target_value - g.held_value
        side = "short" if diff > TOL else "over" if diff < -TOL else "on"
        out.append(TargetRow(key, account_type, s, rule, e.kind, e.target, round(g.held_value, 2),
                             round(abs(diff), 2) if side != "on" else 0.0, side, round(g.top, 2), day, tuple(src),
                             None, e.high, gate, after))
    return out


def _year_back(day: str) -> str:
    """The same calendar date a year earlier (29 February -> 28 February), ISO."""
    d = date.fromisoformat(day)
    try:
        return d.replace(year=d.year - 1).isoformat()
    except ValueError:
        return date(d.year - 1, 2, 28).isoformat()


def sell_fact_rows(key: str, day: str, base: float, held: dict[str, float], units: dict[str, float],
                   lots: list[dict], entries: dict[str, TargetEntry], stocks: frozenset[str]) -> list[SellFactRow]:
    """Facts about each stock held in one account (pure; data only, no proposal and no wording).

    One row per symbol of `stocks` that is in `held` (dollars by symbol), ascending. `weight_pct` = 100 x held / `base`
    (0 for a base of nothing). `target_pct` and `max_pct` come from the symbol's entry in `entries` when it is a
    percent entry (None without one, or for a ratio entry); `over_max` is 1 when held is more than `max_pct` of `base`
    by over TOL, 0 when not, None without a maximum. `lots` are the account's open lots ({symbol, open_date,
    units_left}): a lot is long-term when it was opened before the same calendar date a year before `day`; the
    symbol's `long_term_pct` is 100 x long units / lot units and `short_term_value` is held x the rest's share of lot
    units, both None (and `lot_units`) when it has no open lot units: unknown, not zero held over a year.
    `position_units` is `units[symbol]` (None when absent). Sources: the positions row and, with lots, the lots."""
    cutoff = _year_back(day)
    by_symbol: dict[str, list[dict]] = {}
    for lot in lots:
        if (lot.get("units_left") or 0.0) > 1e-9:
            by_symbol.setdefault(lot["symbol"], []).append(lot)
    out: list[SellFactRow] = []
    for s in sorted(stocks):
        if s not in held:
            continue
        value = float(held[s])
        weight = round(100 * value / base, 6) if base > 0 else 0.0
        e = entries.get(s)
        percent = e is not None and e.kind != "direct_passive_ratio"
        target = e.target if percent else None
        top = e.high if percent else None
        over = None if top is None else int(value > top / 100 * base + TOL)
        mine = by_symbol.get(s, [])
        total = sum(l["units_left"] for l in mine)
        src = [sources.derived("positions_latest", f"{key}/{s}", day)]
        long_pct = short_value = lot_units = None
        if total > 1e-9:
            long_units = sum(l["units_left"] for l in mine if str(l["open_date"])[:10] < cutoff)
            long_pct = round(100 * long_units / total, 6)
            short_value = round(value * (total - long_units) / total, 2)
            lot_units = round(total, 9)
            src.append(sources.derived("lots", f"{key}/{s}", day))
        qty = units.get(s)
        out.append(SellFactRow(key, s, day, round(value, 2), weight, target, top, over, long_pct, short_value,
                               lot_units, None if qty is None else float(qty), tuple(src)))
    return out


def publish(store: Store, cfg: Config, targets: Targets | None, state: _State, checked_at: str | None) -> None:
    """Rebuild the two tables the window's "This week" page reads besides the proposals: holding_bands_raw (one band
    per symbol held in a configured account, money market funds left out) and allocation_targets_raw (one row per
    entry per configured account that has positions or a cash row; none without a targets file). Derived: rebuilt
    from scratch, a row already right is not rewritten."""
    alloc = cfg.allocation
    labels = set(alloc.accounts.values())
    held_symbols = sorted({r["symbol"] for r in state.positions
                           if r["account"] in labels and r.get("asset_type") != "money_market"
                           and state.types.get(r["symbol"]) != "money_market" and not is_money_market(r["symbol"])})
    store.replace_holding_bands(band_rows(store, held_symbols, state.funds), checked_at)
    store.replace_candidate_bands(
        band_rows(store, [s for s in store.scored_companies() if s not in set(held_symbols)], state.funds), checked_at)
    rows: list[TargetRow] = []
    if targets is not None:
        account_types = store.split_account_types()
        reports = store.split_report_dates(sorted({e.symbol for e in targets.entries}))
        positions_date: dict[str, str] = {}
        for r in state.positions:
            positions_date[r["account"]] = max(r["as_of_date"], positions_date.get(r["account"], ""))
        for key, label in sorted(alloc.accounts.items()):
            cash_row = state.cash_rows.get(label)
            if label not in positions_date and cash_row is None:
                continue
            held = _held_in(state.positions, label)
            cash = float(cash_row[1] or 0.0) if cash_row is not None else 0.0
            extra = []
            if label in positions_date:
                extra.append(sources.derived("positions_latest", key, positions_date[label]))
            if cash_row is not None:
                extra.append(sources.derived("cash_balances", key, cash_row[0]))
            day = positions_date.get(label) or cash_row[0]
            rows += target_rows(key, account_types.get(label), day, sum(held.values()) + cash, held,
                                state.household, targets, tuple(extra), reports, state.exits.exiting,
                                state.exits.held)
    store.replace_allocation_targets(rows)
    # the speculation section's names and counted entries, for the speculation_share view (0047, 0061); never a
    # line, never a target
    store.replace_speculation_members(targets.speculation if targets is not None else None)

    # Facts for the sell side: one set per configured account that has positions (a targets file is not needed).
    facts: list[SellFactRow] = []
    dates: dict[str, str] = {}
    for r in state.positions:
        dates[r["account"]] = max(r["as_of_date"], dates.get(r["account"], ""))
    for key, label in sorted(alloc.accounts.items()):
        if label not in dates:
            continue
        held = _held_in(state.positions, label)
        cash_row = state.cash_rows.get(label)
        base = sum(held.values()) + (float(cash_row[1] or 0.0) if cash_row is not None else 0.0)
        units: dict[str, float] = {}
        for r in state.positions:
            if r["account"] == label and r.get("quantity") is not None:
                units[r["symbol"]] = units.get(r["symbol"], 0.0) + float(r["quantity"])
        entries: dict[str, TargetEntry] = {}
        if targets is not None:
            for e in _account_entries(key, targets):
                entries.setdefault(e.symbol, e)
        stocks = frozenset(sym for sym in held if state.types.get(sym) in ("stock", "foreign_filer"))
        for f in sell_fact_rows(key, dates[label], base, held, units, store.split_lots(label), entries, stocks):
            e = entries.get(f.symbol)
            if e is not None and targets is not None:
                f = replace(f, sources=(sources.feed(targets.file_name, targets.last_revised,
                                                     f"{e.account}/{f.symbol}"),) + f.sources)
            facts.append(f)
    store.replace_sell_facts(facts)


def run(store: Store, cfg: Config, *, checked_at: str | None, now: datetime) -> SplitReport:
    """Open, replace or close each configured account's proposal as its waiting cash moved (Call 12).

    Called by the engine step after the scores and their re-check, only when the engine's gate is open. Skipped,
    touching nothing, when there is no targets file, it cannot be read, or `[allocation.accounts]` is empty. For each
    account (by targets-file name, sorted), its newest USD cash row: with an open proposal, cash `min_new` or more
    above that proposal's cash makes a new proposal for all of it that replaces it, cash at least $1 below closes it as
    spent (placed, in full or in part), and so does a `buy` of a holding dated after its cash_date and on or before
    the current cash row's date (a placement a deposit hid from the cash; then a new proposal for all the cash opens
    when it is at least `min_new`), anything between changes nothing; with none open, cash `min_new` or more above
    the baseline (0 before any proposal; after a spent one, the lower of its closing cash and the lowest balance since
    that day) opens one. An account named twice on one label, with no entries in the targets file, with no cash row,
    or whose cash row is older than its newest positions (an account with no positions: any row counts) is left alone
    (an open proposal of it stays open, said in the notes), as is an open proposal whose name is no longer configured.
    Caps are household-wide across accounts: a new proposal counts every other account's open lines (earlier runs and
    earlier in this one) as pending holdings (`with_pending`). A fund is a symbol typed as one, or one with a
    look-through file whose type is unknown or missing; any other symbol of unknown or missing type is, for caps, a fund
    without a file (`type_unknown`). An open proposal's lines are never rewritten; the same cash writes nothing, except
    that a proposal that held money back (fraction under 1) is made again for the same cash once its cash date is
    RESCORE_DAYS or more before the newest cash row (the week turned: a new score, and the wait guard can fire),
    that an open proposal stamped with older rules than RULES_VERSION (or with none) is made again for it, and that
    one his exit decisions have moved under is (`_exits_moved`: a line to a name whose exit now stands, or a name left
    out as `exiting` whose status file now shows none standing). A status file that cannot be read never fails the
    run: it is read as no exit, moves no open proposal, and is counted in the notes (`_exit_notes`). The
    week score (`_new_proposal`) decides how much of the cash is split; `weeks_waited` runs on while each proposal
    replaces, or follows a spent one that left at least `min_new`, of one that held money back. `now` stamps
    created_at / closed_at, `checked_at` is the covering check run's finish. Notes name targets-file account names,
    never a label.

    First, whatever is skipped below: `publish` rebuilds holding_bands_raw (with configured accounts) and
    allocation_targets_raw (with a readable targets file too)."""
    alloc = cfg.allocation
    try:
        targets = read_targets(alloc.targets)
        unreadable = None
    except ValueError as e:
        targets, unreadable = None, f"targets file unreadable: {e}"
    state = _state(store, cfg, targets)
    publish(store, cfg, targets, state, checked_at)
    if unreadable is not None:
        return SplitReport(0, 0, 0, (), unreadable)
    if targets is None:
        return SplitReport(0, 0, 0, (), "no targets file")
    if not alloc.accounts:
        return SplitReport(0, 0, 0, (), "no accounts in [allocation.accounts]")

    stamp = _stamp(now)
    positions, cash_rows, household, funds = state.positions, state.cash_rows, state.household, state.funds
    kept, kept_cash, n_left_out, n_stale_cash = state.kept, state.kept_cash, state.n_left_out, state.n_stale_cash
    account_types = store.split_account_types()
    kept_labels = {r["account"] for r in kept}
    positions_labels = {r["account"] for r in positions}
    positions_date: dict[str, str] = {}
    for r in positions:
        positions_date[r["account"]] = max(r["as_of_date"], positions_date.get(r["account"], ""))

    exits = state.exits
    hh_notes = _household_notes(n_left_out, n_stale_cash, alloc.household_days)
    # A folder config.toml names that is not there is said; one that is only the default place to look is not.
    run_notes: list[str] = list(hh_notes) + _exit_notes(
        exits, cfg.investing_named and folder_missing(cfg.investing_dir))
    household_notes = [{"symbol": None, "reason": n} for n in hh_notes]
    open_keys = set(store.open_proposal_keys())
    for key in sorted(open_keys - set(alloc.accounts)):
        run_notes.append(f"{key}: not in [allocation.accounts]{_STAYS_OPEN}")

    # Two targets-file names on one fdc account would each propose the same cash: neither gets a proposal.
    keys_of: dict[str, list[str]] = {}
    for key, label in alloc.accounts.items():
        keys_of.setdefault(label, []).append(key)
    shared = {k for keys in keys_of.values() if len(keys) > 1 for k in keys}
    for keys in sorted(sorted(ks) for ks in keys_of.values() if len(ks) > 1):
        run_notes.append(f"{', '.join(keys)}: one account named more than once in [allocation.accounts]; no proposal")

    opened = replaced = spent = 0
    for key, label in sorted(alloc.accounts.items()):
        stays = _STAYS_OPEN if key in open_keys else ""
        if key in shared:
            if stays:
                run_notes.append(f"{key}: named with another on one account{stays}")
            continue
        if not _account_entries(key, targets):
            run_notes.append(f"no targets for {key}{stays}")
            continue
        if label not in cash_rows:
            run_notes.append(f"{key}: no cash row{stays}")
            continue
        cash_date, amount = cash_rows[label]
        if label in positions_date and cash_date < positions_date[label]:
            # A cash row older than the account's positions may not show what was just placed: it decides nothing.
            run_notes.append(f"{key}: cash row older than its positions{stays}")
            continue
        cash = float(amount or 0.0)
        current = store.open_proposal(key)
        prev, prev_left = current, cash          # the proposal a new one follows, and the cash it left waiting
        if current is not None:
            if cash <= current["cash"] - 1.0 + _CMP_EPS:
                store.close_proposal(current["id"], closed_at=stamp, closed_cash=cash)
                spent += 1
                continue
            if store.split_buys_between(label, current["cash_date"], cash_date):
                # A buy dated after the proposal's cash row (one on that day may already be in it) and on or before the
                # current row (so the row shows it, and the proposal made from it next is past that buy): placed,
                # though a deposit may have hidden it from the cash. Spent; all the cash makes a new proposal from
                # min_new (the baseline is this cash).
                store.close_proposal(current["id"], closed_at=stamp, closed_cash=cash)
                spent += 1
                current = None
                if cash < alloc.min_new - _CMP_EPS:
                    continue
            elif (cash < current["cash"] + alloc.min_new - _CMP_EPS and not _week_turned(current, cash_date)
                  and not _older_rules(current) and not _exits_moved(current, exits)):
                continue                                        # under min_new more: the open one stands
        else:
            prev = store.last_proposal(key)
            prev_left = None if prev is None else prev["closed_cash"]
            baseline = 0.0
            last = store.last_spent_proposal(key)
            if last is not None:
                low = store.split_cash_low_since(label, last["closed_at"][:10])
                baseline = float(last["closed_cash"]) if low is None else min(float(last["closed_cash"]), float(low))
            if cash < baseline + alloc.min_new - _CMP_EPS:
                continue
        extra = list(household_notes)
        if label in positions_labels and label not in kept_labels:
            extra.append({"symbol": None, "reason":
                          f"this account is older than {alloc.household_days} days and left out of the household"})
        # Caps are household-wide: every other account's open lines (earlier runs, and earlier in this one) are
        # pending holdings. This account's own open proposal, being replaced, does not count.
        pending = household
        for other in store.open_proposal_keys():
            if other == key:
                continue
            p = store.open_proposal(other)
            counted = alloc.accounts.get(other) in kept_cash
            pending = with_pending(pending, [(l["symbol"], l["dollars"]) for l in p["lines"]], add_to_total=not counted)
        proposal = _new_proposal(store, cfg, key, label, cash_date, cash, targets, pending, positions, funds, extra,
                                 account_types.get(label), _waiting_since(prev, prev_left, alloc.min_new), exits)
        store.write_proposal(proposal, created_at=stamp, checked_at=checked_at,
                             replaces=current["id"] if current is not None else None)
        if current is not None:
            replaced += 1
        else:
            opened += 1
    return SplitReport(opened, replaced, spent, tuple(run_notes), None)

"""Checkpoints: what the collector showed on the day of each decision about a name, kept (`checkpoints_raw`,
migration 0040).

It is a RECORD, kept like `band_history_raw` and `news_log_raw`, not derived: a row is written the first time the
engine step sees an event and nothing here updates, deletes or recomputes one. The rules that make a band change, so
a row rebuilt later would be a guess with a date on it. For the same reason events dated before the day checkpoints
began (`checkpoint_start_raw.first_day`, written by the first run) never get a row.

Ten events, each learned from a file the collector already reads (`events`, pure):

  research    the research status file (`research/pipeline/<T>.json` in the investing folder): a `researching`
              or `reporting` entry of its history that starts a run, i.e. the first entry or one that follows a
              stage outside RESEARCH_RUN (the gate run again on a draft is not a second start, and neither is
              the thesis built together after Claude's research: reported, creating, drafted_together)
  audited     the same history's `audited` entries
  review      the same history's `review_done` entries
  primer      the primer status file (`research/primers/<T>.json`): stage `primed`, its `updated` time
  call        the picks journal (`journal/picks.jsonl`): each line's own `date`
  enrolled    the targets file: a gated entry of the brokerage (one with any of tier / conviction / audited /
              reviewed) for a name that was not in the plan when the file was first read and has no `enrolled`
              checkpoint; dated the run's day. A name of his plan that he sold out of can come back: one whose
              newest `exit` checkpoint is later than its newest `enrolled` one (or that has none, being of the
              plan as first read) is enrolled again when it has a gated entry and its status file shows a
              research run started after that exit, which is how a name comes back (flagged again, researched,
              called, enrolled). Without one its entry is the old one: a name on its way out stays in the targets
              file until `close` takes it out, and that is not a second enrollment
  rescore     the targets file: a gated entry whose tier or target differs from what the name was last recorded
              with: the newest checkpoint of the name that carries a tier or a target (a row written while it had
              no entry carries neither and is passed over), or the plan as first read while it has none; dated the
              run's day
  first_fill  `transactions`: the first brokerage buy of the name dated from FILL_DAYS (3) days before its
              `enrolled` checkpoint. `enrolled` is dated the day a run saw the gate, which can be a day or a weekend
              after he set it and bought, so the buy of those days is the first fill and the next add is not. None
              when the replay shows the brokerage already held the name at the end of the day before that window:
              a position he had before it gained a gate was not first filled after it. While the replay ends
              before that day it cannot say, and the first fill waits for a run whose replay reaches it. Each
              enrollment of a name has its own first fill
  trim, exit  `transactions`: a brokerage sale, by what the replay (`holdings_daily`) says the account held at the
              end of that day: shares left, or none. A sale the replay has not reached waits for the next run; a
              day with a `trim` is read again, so a second sale of that day delivered late still gives its `exit`

Only the account named `brokerage` in `[allocation.accounts]` is read for trades, weight and plan; no other account
ever is. A status file's time is dated by its New York day, as the run's day is (`new_york_day`): the day whose close
the event saw. An event dated after the run's day waits for its day.

What a row holds is as of the event's date wherever the warehouse keeps history (`close_on`, `range_52w`,
`valuation_on`, `latest_metrics`, and the band record's row for the close's day, never recomputed: NULL when the
record has none), and as the run saw them where it does not (weight, target, maximum, tier). What the checker holds
when the row is written is not kept: a close under an open price hold is NULL (with its day, and so the band), a
held close is in no 52-week range, and a held valuation value is NULL. Both folders of the
investing repo are read through `[sources.investing] content_dir` with this module's own code; a missing folder or
file gives no events, and a file is a name's only when it is named by a ticker (`exits.status_symbol`: a close run's
`<T>-close.json` and a primer's `<T>.data.json` are no name). A row keeps the name's tracked figures for good, so an
event of a name whose ledger could not be read this run (`ledger_problems` names it and nothing of it is published)
waits for a run that can read it. Data only: nothing here says what an event means.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Collection, Iterable, Mapping

from ..config import Config
from ..models import CHECKPOINT_EVENTS, Checkpoint, JournalCall, TargetEntry
from ..store import Store
from .adjust import traded_closes
from .engine import apply_holds, held_bars, statement_holds
from .exits import status_symbol
from .figures import period_span
# `brokerage_entries` and `new_york_day` live with the call gate (`his_call`) and are read from here by name too.
from .his_call import brokerage_entries, new_york_day, read_calls
from .range52 import RANGE_DAYS, range_52w   # the range a checkpoint keeps: the one price_range_52w serves

EVENTS = CHECKPOINT_EVENTS
ACCOUNT_KEY = "brokerage"            # the [allocation.accounts] name whose trades, weight and plan are read; no other
PIPELINE = ("research", "pipeline")  # <content_dir>/research/pipeline/<T>.json: a name's research status file
PRIMERS = ("research", "primers")    # <content_dir>/research/primers/<T>.json: a name's primer status file
# the stages one run of research moves between; since 2026-12-13 Claude's research (reporting, reported) and the
# thesis built with him after it (creating, drafted_together) are steps of that one run
RESEARCH_RUN = ("researching", "drafted", "audit_failed", "reporting", "reported", "creating", "drafted_together")
RESEARCH_STARTS = ("researching", "reporting")
STAGE_EVENTS = {"audited": "audited", "review_done": "review"}
PRIMED = "primed"
UNITS_LEFT = 1e-6                    # a sale leaving more units than this is a trim; less is an exit
FILL_DAYS = 3                        # a buy up to this many days before `enrolled` is the first fill (see fill_window)
HELD_FIELDS = ("pe", "revenue_ttm", "fcf_ttm")   # the valuation values a checkpoint keeps; an open hold blanks them
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_ORDER = {event: i for i, event in enumerate(EVENTS)}


@dataclass(frozen=True)
class Event:
    """One decision event of a name: which (`EVENTS`) and its day."""
    symbol: str
    event: str
    event_date: str


@dataclass(frozen=True)
class CheckpointReport:
    """What one run did: `new` checkpoints written (events it had no row for yet), and `waiting`: events with no row
    yet that were left for a later run because their name's ledger could not be read this run."""
    new: int
    waiting: int = 0


# ---- days -------------------------------------------------------------------------------------------------------

def _stamp_day(stamp: object) -> str | None:
    """The New York day of a status file's time (`2026-11-17T00:04:27Z`), or None when it is not one: not written
    that way, no real time, or a time whose New York day is off the calendar (the first hours of year 1). One
    hand-edited time is passed over; it never stops the names beside it. (`new_york_day` is `his_call`'s.)"""
    if not isinstance(stamp, str) or not _STAMP.fullmatch(stamp):
        return None
    try:
        return new_york_day(datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, OverflowError):
        return None


# ---- the events (pure) ------------------------------------------------------------------------------------------

# A history entry that records his answer on a finished review (investing's `pipeline_status` `dispute`, `decide`,
# `reclass`; reviews together, 2026-12-13) carries the review's stage and one of these keys. It is no review of its own.
NOTE_KEYS = ("disputed", "decided", "reclassed")


def status_events(doc: object) -> list[tuple[str, str]]:
    """(event, day) for each entry of a research status file's history that is one: `research` for a `researching`
    or `reporting` entry that starts a run, `audited`, and `review` for `review_done`. An entry that is not an object, or has no
    stage or no UTC time, gives none."""
    history = doc.get("history") if isinstance(doc, dict) else None
    out: list[tuple[str, str]] = []
    previous: str | None = None
    for entry in history if isinstance(history, list) else ():
        stage = entry.get("stage") if isinstance(entry, dict) else None
        if not isinstance(stage, str) or any(key in entry for key in NOTE_KEYS):
            continue
        event = "research" if stage in RESEARCH_STARTS and previous not in RESEARCH_RUN else STAGE_EVENTS.get(stage)
        previous = stage
        day = _stamp_day(entry.get("at"))
        if event is not None and day is not None:
            out.append((event, day))
    return out


def primer_day(doc: object) -> str | None:
    """The day a primer landed: the status file's `updated` when its stage is `primed`, else None."""
    if not isinstance(doc, dict) or doc.get("stage") != PRIMED:
        return None
    return _stamp_day(doc.get("updated"))


def _differs(before: tuple, now: tuple) -> bool:
    """Whether two (tier, target) pairs are not the same plan."""
    if before[0] != now[0] or (before[1] is None) != (now[1] is None):
        return True
    return before[1] is not None and abs(float(before[1]) - float(now[1])) > 1e-9


def research_starts(statuses: Mapping[str, object]) -> dict[str, list[str]]:
    """symbol -> the days a research run of the name started, by its research status file (`status_events`)."""
    return {symbol: [day for event, day in status_events(doc) if event == "research"]
            for symbol, doc in statuses.items()}


def enrollable(entries: Iterable[str], known: Collection[str], recorded: Iterable[dict],
               researched: Mapping[str, Iterable[str]] | None = None) -> set[str]:
    """The names of `entries` (the gated brokerage entries read this run) that are newly in his plan: an `enrolled`
    event is theirs today. Pure.

    A name that was never in the plan: not in it as first read (`known`) and with no `enrolled` checkpoint. And a
    name of the plan he sold out of that is back: its newest `exit` checkpoint is dated after its newest `enrolled`
    one (a name of the plan as first read has none: an exit takes it out of what is known), and a research run of
    it started after that exit (`researched`: symbol -> those days, `research_starts`). The research is the sign
    that the entry is a new one: a name on its way out keeps its old entry until `close` archives it, and a name
    sold with nothing recorded keeps it for good, and neither is enrolled a second time by standing there. An exit
    dated on or before the enrollment (a position sold, then the name enrolled) changes nothing."""
    enrolled: dict[str, str] = {}
    left: dict[str, str] = {}
    for r in recorded:
        if r["event"] == "enrolled":
            enrolled[r["symbol"]] = max(enrolled.get(r["symbol"], ""), r["event_date"])
        elif r["event"] == "exit":
            left[r["symbol"]] = max(left.get(r["symbol"], ""), r["event_date"])
    out: set[str] = set()
    for symbol in entries:
        if symbol not in known and symbol not in enrolled:
            out.add(symbol)
        elif symbol in left and left[symbol] > enrolled.get(symbol, "") \
                and any(day > left[symbol] for day in (researched or {}).get(symbol, ())):
            out.add(symbol)
    return out


def _plan_events(entries: Mapping[str, tuple] | None, known: Mapping[str, tuple] | None, recorded: list[dict],
                 today: str, researched: Mapping[str, Iterable[str]] | None = None) -> set[Event]:
    """`enrolled` (`enrollable`) and `rescore`, both dated `today`. Neither without the targets file read this run
    (`entries`) and the plan as it was first read (`known`). A name enrolled today is not also rescored: its
    `enrolled` row carries the plan the next change is measured from."""
    if entries is None or known is None:
        return set()
    new = enrollable(entries, known, recorded, researched)
    last: dict[str, tuple] = {}             # the plan the newest checkpoint of each name was written with
    for r in recorded:
        if r["tier"] is not None or r["target"] is not None:
            last[r["symbol"]] = (r["tier"], r["target"])
    out: set[Event] = set()
    for symbol, plan in entries.items():
        if symbol in new:
            out.add(Event(symbol, "enrolled", today))
            continue
        before = last.get(symbol, known.get(symbol))
        if before is not None and _differs(tuple(before), tuple(plan)):
            out.add(Event(symbol, "rescore", today))
    return out


def fill_window(enrolled: str) -> tuple[str, str]:
    """(the first day a buy counts as the first fill of an enrollment dated `enrolled`, the day before it): FILL_DAYS
    before `enrolled`, because that date is the day a run saw the gate, not the day he set it. A gate set and a buy
    made on Friday evening, seen by Monday's run, are three days apart."""
    start = date.fromisoformat(enrolled) - timedelta(days=FILL_DAYS)
    return start.isoformat(), (start - timedelta(days=1)).isoformat()


def _fill_events(recorded: list[dict], enrolled_now: Iterable[Event], trades: list[dict],
                 held_before: Mapping[tuple[str, str], float | None],
                 behind: Collection[tuple[str, str]] = ()) -> set[Event]:
    """`first_fill`: for each `enrolled` checkpoint of a name (recorded, or found this run), its first buy dated
    inside or after that enrollment's window (`fill_window`). None when a first fill inside or after the window is
    recorded already (a buy the feed delivers late is not a second one), and none when `held_before` shows the
    account held the name at the end of the day before the window: it was held before it gained its gate. None this
    run when that day is in `behind`: the replay has not reached it, so what was held then is not known yet."""
    starts: dict[str, set[str]] = {}
    filled: dict[str, list[str]] = {}
    for r in recorded:
        if r["event"] == "enrolled":
            starts.setdefault(r["symbol"], set()).add(r["event_date"])
        elif r["event"] == "first_fill":
            filled.setdefault(r["symbol"], []).append(r["event_date"])
    for e in enrolled_now:
        starts.setdefault(e.symbol, set()).add(e.event_date)
    buys: dict[str, list[str]] = {}
    for t in trades:
        if t["type"] == "buy":
            buys.setdefault(t["symbol"], []).append(t["trade_date"])
    out: set[Event] = set()
    for symbol, days in starts.items():
        for enrolled in days:
            start, before = fill_window(enrolled)
            if any(day >= start for day in filled.get(symbol, ())):
                continue
            if (symbol, before) in behind or (held_before.get((symbol, before)) or 0.0) > UNITS_LEFT:
                continue
            first = min((day for day in buys.get(symbol, ()) if day >= start), default=None)
            if first is not None:
                out.add(Event(symbol, "first_fill", first))
    return out


def _sale_events(trades: list[dict], units_after: Mapping[tuple[str, str], float | None]) -> set[Event]:
    """`trim` or `exit` for each sale, by the units the account held at the end of its day; a sale whose day is not
    known yet (no key, or None) gives none this run."""
    out: set[Event] = set()
    for t in trades:
        if t["type"] != "sell":
            continue
        left = units_after.get((t["symbol"], t["trade_date"]))
        if left is not None:
            out.add(Event(t["symbol"], "trim" if left > UNITS_LEFT else "exit", t["trade_date"]))
    return out


def events(*, first_day: str, today: str, statuses: Mapping[str, object], primers: Mapping[str, object],
           calls: Iterable[JournalCall], entries: Mapping[str, tuple] | None, known: Mapping[str, tuple] | None,
           recorded: Iterable[dict], trades: Iterable[dict],
           units_after: Mapping[tuple[str, str], float | None],
           held_before: Mapping[tuple[str, str], float | None],
           behind: Collection[tuple[str, str]] = ()) -> list[Event]:
    """Every event the sources show, dated from `first_day` (the day checkpoints began) through `today`, by day,
    symbol and kind, each once. Pure.

    `statuses` and `primers` are the research and primer status files by symbol, as parsed JSON; `calls` the picks
    journal's lines; `entries` the gated brokerage entries of the targets file as read this run, {symbol: (tier,
    target)}, None when no file was read; `known` the same as the file was first read, None while that has not
    happened (this run remembers it: nothing in it is new); `recorded` the checkpoints already written ({symbol,
    event, event_date, tier, target}), oldest first; `trades` the brokerage's buys and sells ({trade_date, type,
    symbol}), from FILL_DAYS before `first_day` so that a first fill dated before checkpoints began is seen (it gets
    no row, and no later buy takes its place); `units_after` the units the brokerage held at the end of a sale's
    day, by (symbol, day); `held_before` the units it held at the end of the day before an enrollment's window, by
    (symbol, that day), None or absent when the replay does not reach back that far; `behind` the (symbol, that
    day) pairs the replay has not reached yet (its newest day is earlier), whose first fill waits.

    An event already recorded is returned again: the table's key, not this function, keeps it written once."""
    recorded, trades = list(recorded), list(trades)
    found: set[Event] = set()
    for symbol, doc in statuses.items():
        found |= {Event(symbol, event, day) for event, day in status_events(doc)}
    for symbol, doc in primers.items():
        day = primer_day(doc)
        if day is not None:
            found.add(Event(symbol, "primer", day))
    found |= {Event(call.symbol, "call", call.date) for call in calls}
    plan = _plan_events(entries, known, recorded, today, research_starts(statuses))
    found |= plan
    found |= _fill_events(recorded, (e for e in plan if e.event == "enrolled"), trades, held_before, behind)
    found |= _sale_events(trades, units_after)
    return sorted((e for e in found if first_day <= e.event_date <= today),
                  key=lambda e: (e.event_date, e.symbol, _ORDER[e.event]))


# ---- the values (pure) ------------------------------------------------------------------------------------------

def close_on(bars: list[tuple], day: str, held: Iterable[str] = ()) -> tuple[str, float] | None:
    """(date, close) of the newest of `bars` dated on or before `day`; None when there is none, and None when that
    bar's date is in `held` (the dates an open price hold covers): a close the checker holds is not shown, and an
    older close is not put in its place. `bars` are a symbol's final bars, ascending, each (date, close, dividend,
    split_factor, ...)."""
    at = [b for b in bars if b[0] <= day]
    if not at or at[-1][0] in set(held):
        return None
    return at[-1][0], float(at[-1][1])


def valuation_on(rows: list[dict], holds: list[dict], day: str) -> dict:
    """The HELD_FIELDS of the newest valuation row dated on or before `day`, a value an open hold covers read as
    None (as `valuation_latest` shows it); every field None when there is no such row."""
    at = [r for r in rows if r["date"] <= day]
    if not at:
        return dict.fromkeys(HELD_FIELDS)
    (row,) = apply_holds(at[-1:], statement_holds(holds), HELD_FIELDS)
    return {f: row.get(f) for f in HELD_FIELDS}


def _length(period: str) -> str:
    """The length of period a label names (`figures.period_span`); a label of no known form is a length of its own."""
    try:
        return period_span(period)
    except ValueError:
        return f"label:{period}"


def latest_metrics(figures: Iterable[dict]) -> dict[str, dict]:
    """metric -> {"value", "period"}: each metric's newest reported value, among its rows of one period length.
    `figures` are ledger rows with a value ({metric, period, period_end, value}), by period end then row id.

    The length is the one a watch on the metric runs over (`figures.watch_series`): its quarters when it has any,
    else its months when it has any, else the length of its newest row. So a year's total, a half or a cumulative
    period ending the same day as a quarter is never kept as the metric's newest value. (Unlike a watch, a row in
    another unit than the metric's is not left out: the unit of the metric list is not in the warehouse.)"""
    by_metric: dict[str, list[dict]] = {}
    for r in figures:
        by_metric.setdefault(r["metric"], []).append(r)
    out: dict[str, dict] = {}
    for metric, rows in by_metric.items():
        lengths = [_length(r["period"]) for r in rows]
        length = next((s for s in ("quarter", "month") if s in lengths), lengths[-1])
        newest = [r for r, s in zip(rows, lengths) if s == length][-1]
        out[metric] = {"value": newest["value"], "period": newest["period"]}
    return out


# ---- what the run reads -----------------------------------------------------------------------------------------

def status_files(folder: Path) -> dict[str, object]:
    """Each `<T>.json` directly in `folder` that is named by a ticker, by symbol, parsed (`exits.status_symbol`: the
    one rule, upper case and canonicalised, so a close run's `<T>-close.json`, a primer's `<T>.data.json` and a
    lower-case stem are no name's). A missing folder gives none; a file that cannot be read as JSON, and a folder
    of that name, are passed over. Never raises."""
    out: dict[str, object] = {}
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name) if folder.is_dir() else []
    except OSError:
        return out
    for entry in entries:
        symbol = status_symbol(entry.name)
        if symbol is None:
            continue
        try:
            if entry.is_file():
                out[symbol] = json.loads(entry.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            continue
    return out


def _percent(entry: TargetEntry, value: float) -> float | None:
    """A percent entry's figure; None for a ratio entry, whose target is not a share of the account."""
    return None if entry.kind == "direct_passive_ratio" else value


def _weights(store: Store, label: str | None) -> dict[str, float] | None:
    """Each held symbol's percent of the account labelled `label` (its newest positions plus its waiting cash, the
    base `sell_facts` uses). None when the account is not named, has no positions, or is worth nothing."""
    if not label:
        return None
    held: dict[str, float] = {}
    rows = [r for r in store.split_positions() if r["account"] == label]
    for r in rows:
        held[r["symbol"]] = held.get(r["symbol"], 0.0) + float(r.get("market_value") or 0.0)
    cash = store.split_cash().get(label)
    base = sum(held.values()) + (float(cash[1] or 0.0) if cash is not None else 0.0)
    if not rows or base <= 0:
        return None
    return {symbol: round(100 * value / base, 6) for symbol, value in held.items()}


def _row(store: Store, event: Event, weights: dict[str, float] | None,
         plan: dict[str, TargetEntry] | None) -> Checkpoint:
    symbol, day = event.symbol, event.event_date
    bars = traded_closes(store.final_bars(symbol), store.splits_of(symbol))          # each close as traded
    holds = store.open_holds(symbol)
    held = {b[0] for b in bars} - {b[0] for b in held_bars(bars, holds)}     # the dates an open price hold covers
    close = close_on(bars, day, held)
    high, low = range_52w(bars, day, held)
    band_day = store.checkpoint_band_day(symbol, close[0]) if close is not None else None
    valuation = valuation_on(store.valuation_rows(symbol), holds, day)
    entry = (plan or {}).get(symbol)
    return Checkpoint(
        symbol, event.event, day,
        close=None if close is None else close[1], close_date=None if close is None else close[0],
        high_52w=high, low_52w=low,
        band=None if band_day is None else band_day["band"],
        measures=None if band_day is None else json.loads(band_day["measures"]),
        pe=valuation["pe"], revenue_ttm=valuation["revenue_ttm"], fcf_ttm=valuation["fcf_ttm"],
        weight=None if weights is None else weights.get(symbol, 0.0),
        maximum=None if entry is None else _percent(entry, entry.high),
        tier=None if entry is None else entry.tier,
        target=None if entry is None else _percent(entry, entry.target),
        metrics=latest_metrics(store.checkpoint_figures(symbol, day)))


# ---- the run ----------------------------------------------------------------------------------------------------

def _stamp(now: datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(store: Store, cfg: Config, *, now: datetime) -> CheckpointReport:
    """Write a checkpoint for every event the sources show that has none yet, each stamped `now` (UTC) as its
    `seen_at`; a checkpoint already written is left exactly as it is.

    The first run records its New York day as the day checkpoints began, and no event dated before it ever gets a
    row. The first run that reads a targets file keeps its gated brokerage entries as the plan that stood then:
    nothing in it is `enrolled`, that run or later."""
    today, stamp = new_york_day(now), _stamp(now)
    first_day = store.checkpoint_first_day(today, stamp)
    label = cfg.allocation.accounts.get(ACCOUNT_KEY)
    plan = brokerage_entries(cfg)
    entries = None if plan is None else {s: (e.tier, _percent(e, e.target)) for s, e in plan.items() if e.gated}
    kept = store.checkpoint_entries()
    known = None if kept is None else {s: (v.get("tier"), v.get("target")) for s, v in kept.items()}
    if kept is None and entries is not None:
        store.checkpoint_remember_entries({s: {"tier": tier, "target": target}
                                           for s, (tier, target) in entries.items()})
    recorded = store.checkpoints_recorded()
    have = {(r["symbol"], r["event"], r["event_date"]) for r in recorded}
    statuses: dict[str, object] = {}
    primers: dict[str, object] = {}
    if cfg.investing_dir is not None:
        statuses = status_files(cfg.investing_dir.joinpath(*PIPELINE))
        primers = status_files(cfg.investing_dir.joinpath(*PRIMERS))
    # Trades from FILL_DAYS before the first day: a first fill dated before checkpoints began gets no row, and
    # must still be seen, or the next buy would be written as the first.
    trades = store.checkpoint_trades(label, fill_window(first_day)[0]) if label else []
    # A sale's day is read until it has its `exit`: a day with only a `trim` may gain a second sale, delivered late.
    units_after = {(t["symbol"], t["trade_date"]): store.checkpoint_units_after(label, t["symbol"], t["trade_date"])
                   for t in trades if t["type"] == "sell" and t["trade_date"] >= first_day
                   and (t["symbol"], "exit", t["trade_date"]) not in have}
    # What the brokerage held before each enrollment's window: the recorded ones, and one this run may find today.
    # A replay that ends before that eve cannot say (the positions feed is behind): the first fill waits for it.
    enrolled = {(r["symbol"], r["event_date"]) for r in recorded if r["event"] == "enrolled"}
    if entries is not None and known is not None:
        enrolled |= {(s, today) for s in enrollable(entries, known, recorded, research_starts(statuses))}
    held_before: dict[tuple[str, str], float | None] = {}
    behind: set[tuple[str, str]] = set()
    through = store.checkpoint_replayed_through(label) if label else None
    for symbol, day in sorted(enrolled) if label else ():
        before = fill_window(day)[1]
        if through is not None and through < before:
            behind.add((symbol, before))
        else:
            held_before[(symbol, before)] = store.checkpoint_units_before(label, symbol, before)
    found = [e for e in events(first_day=first_day, today=today, statuses=statuses, primers=primers,
                               calls=read_calls(cfg), entries=entries, known=known, recorded=recorded,
                               trades=trades, units_after=units_after, held_before=held_before, behind=behind)
             if (e.symbol, e.event, e.event_date) not in have]
    # A row keeps the name's tracked figures for good. A ledger that could not be read this run has none to keep,
    # so its name's events wait for a run that reads it rather than being recorded with none.
    unread = store.checkpoint_ledgers_unread() if found else set()
    fresh = [e for e in found if e.symbol not in unread]
    waiting = len(found) - len(fresh)
    if not fresh:
        return CheckpointReport(0, waiting)
    weights = _weights(store, label)
    return CheckpointReport(store.add_checkpoints([_row(store, e, weights, plan) for e in fresh], stamp), waiting)

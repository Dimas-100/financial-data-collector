"""His own call comes before the system's argument (decision D8): the one place that says whether a name is past it.

Two readers hold something back until then, and both ask here, so the rule cannot part in two: the workbook
(`export/workbook.py`: the ledger on Figures, My record, a checkpoint's tracked figures, a review's verdict) and the
published ledger (`derive/figures.py`: a name's `company_figures`, `falsifier_watch` and `reason_watch` rows, which
are its thesis's falsifiers and his own bars measured).

A name is past his call when the picks journal has a line for it (`shown_from`: that line's date), or when it is in
his plan with no journal line: a gated brokerage entry of the targets file now, when checkpoints began, or at an
`enrolled` / `rescore` checkpoint. Enrolling takes his add, and the names of the plan the journal found were his
already. A name he merely holds (bought outside the system) is not past its call, and neither is one with a primer,
a research run or a ledger folder: none of those is his word.

Read through `[sources.investing] content_dir` and the configured targets file with this module's own code. Of the
journal only what `outcomes.read_journal` keeps is read, never his own words or his two scores. Only the account
named `brokerage` in `[allocation.accounts]` has a plan here. Data only: nothing here says what a call means.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from ..config import Config
from ..models import JournalCall, TargetEntry
from ..store import Store
from .outcomes import JOURNAL, read_journal
from .targets import read_targets

ACCOUNT_KEY = "brokerage"                 # the [allocation.accounts] name whose plan is read; no other
PLAN_EVENTS = ("enrolled", "rescore")     # the checkpoints only a name in his plan gets
NEW_YORK = ZoneInfo("America/New_York")


def new_york_day(now: datetime) -> str:
    """The New York calendar day of `now` (taken as UTC when it names no zone)."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(NEW_YORK).date().isoformat()


def brokerage_entries(cfg: Config) -> dict[str, TargetEntry] | None:
    """The targets file's entries for the brokerage by symbol (its own, and every `pct_of_brokerage` entry wherever
    it is filed; the first of a name). None when no targets file is configured or there, or it cannot be read."""
    try:
        targets = read_targets(cfg.allocation.targets)
    except ValueError:
        return None
    if targets is None:
        return None
    out: dict[str, TargetEntry] = {}
    for e in targets.entries:
        if e.kind == "pct_of_brokerage" or e.account == ACCOUNT_KEY:
            out.setdefault(e.symbol, e)
    return out


def read_calls(cfg: Config) -> list[JournalCall]:
    """The picks journal's calls (`journal/picks.jsonl` of the investing folder), in file order; none without the
    folder or the file. A line that is not a call is skipped (`outcomes.read_journal` says which)."""
    if cfg.investing_dir is None:
        return []
    journal = cfg.investing_dir.joinpath(*JOURNAL)
    return read_journal(journal)[0] if journal.is_file() else []


def planned(store: Store, cfg: Config, entries: dict[str, TargetEntry] | None = None) -> frozenset[str]:
    """The names of his plan, now or once: a gated brokerage entry of the targets file as read now (`entries`, read
    here when not given), of the plan as checkpoints first read it, or of an `enrolled` / `rescore` checkpoint."""
    if entries is None:
        entries = brokerage_entries(cfg)
    gated = {symbol for symbol, entry in (entries or {}).items() if entry.gated}
    ever = set(store.checkpoint_entries() or {}) | {r["symbol"] for r in store.checkpoints_recorded()
                                                   if r["event"] in PLAN_EVENTS}
    return frozenset(gated | ever)


def shown_from(calls: Iterable[JournalCall], plan: Iterable[str], symbol: str, today: str) -> str | None:
    """The day from which what waits for his call may be shown: the date of his first journal call on the name (one
    dated after `today` does not count yet); "" (from the start) for a name of his plan with no journal line; None
    while his call is still owed, and then none of it is shown at all."""
    days = [call.date for call in calls if call.symbol == symbol and call.date <= today]
    if days:
        return min(days)
    return "" if symbol in plan else None


@dataclass(frozen=True)
class Gate:
    """What the rule is read from, once for a run: the journal's calls and the names of his plan."""
    calls: tuple[JournalCall, ...]
    planned: frozenset[str]

    def shown_from(self, symbol: str, today: str) -> str | None:
        return shown_from(self.calls, self.planned, symbol, today)

    def past(self, symbol: str, today: str) -> bool:
        """Whether the name is past his call on `today` (a YYYY-MM-DD day)."""
        return self.shown_from(symbol, today) is not None


def read_gate(store: Store, cfg: Config) -> Gate:
    """The gate as the journal, the targets file and the checkpoints stand now."""
    return Gate(tuple(read_calls(cfg)), planned(store, cfg))

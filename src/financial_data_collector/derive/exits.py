"""His decision to sell out of a name, read from the investing folder's research status files.

The investing repo records it in `research/pipeline/<T>.json` as `exit` (contract in its `scripts/pipeline_status.py`):
`{"reason", "decided", "cancelled", "closed"}`, the last three UTC times, or nothing. An exit STANDS while `cancelled`
and `closed` are both empty; a cancelled one is taken back (the name is ordinary again); a closed one is archived (the
shares are sold and the name is out of the targets file). That one test is used everywhere here, as it is there: an
`exit` that is merely present says nothing. `exit_earlier` (exits before a new research run) is never read.

The folder is read through `[sources.investing] content_dir` with this module's own code; nothing is imported from
investing and nothing here writes. Reading never raises: a file that cannot be read, or an `exit` that is no record,
is passed over and said in `Exits.problems`, which name the symbol and what was wrong and never carry what the file
holds; its name is then not among those whose state is known (`Exits.known`), which is not the same as having no
exit. A record whose times are not written as the contract writes them is still read by the rule above, and said.

Beside the exit, the same files say which names he holds after a broken review (reviews together, investing
2026-12-13): `after_review` is `{"choice", "reason", "date", "cleared"}`, written by its `pipeline_status decide`; a
name whose choice is `hold` or `trim` and whose `cleared` is empty (no later review has read intact or strike) is
`held` and takes no new money. Anything else there is read as not held, and said nowhere: it bars nothing.

The folder holds other files beside the status files (`<T>-close.json`, a close run's own status; each seat's report):
`status_symbol` is the one place that says which file is a name's. Data only: nothing here says what an exit means.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..symbols import ticker_stem

PIPELINE = ("research", "pipeline")   # <content_dir>/research/pipeline/<T>.json: a name's research status file
_SUFFIX = ".json"
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

UNREADABLE = "status file cannot be read"
NOT_A_RECORD = "exit is not a record"
BAD_DECIDED = "exit's decided time is not a UTC time"
BAD_END = "exit's cancelled or closed time is not a UTC time"
BOTH_ENDS = "exit is both cancelled and closed"
NO_FOLDER = "the investing folder is not there, none read"     # a step's note when `folder_missing`: never a path
HELD_CHOICES = ("hold", "trim")       # `after_review.choice` values that keep a name from new money until cleared


@dataclass(frozen=True)
class Exit:
    """One name's `exit` record as the collector uses it: the UTC day it was decided (None when that time did not
    read), and whether it was taken back or closed. `standing`: neither."""
    decided: str | None
    cancelled: bool
    closed: bool

    @property
    def standing(self) -> bool:
        return not self.cancelled and not self.closed


@dataclass(frozen=True)
class Exits:
    """Every `exit` record on file by symbol; the symbols whose state is `known` (a status file that was read: no
    exit, or a record); and what was wrong, as (symbol, what) by symbol, one per name. A name with a status file
    that is not in `known` could not be read: whether its exit stands is not known this run."""
    records: dict[str, Exit]
    known: frozenset[str]
    problems: tuple[tuple[str, str], ...]
    held: frozenset[str] = frozenset()   # held after a broken review: `after_review` hold or trim, not cleared

    @property
    def exiting(self) -> frozenset[str]:
        """The names whose exit stands: decided, not cancelled, not closed."""
        return frozenset(s for s, r in self.records.items() if r.standing)


def status_symbol(file_name: str) -> str | None:
    """The symbol whose research status file `file_name` is, or None for any other file of the folder.

    A status file is `<TICKER>.json` with the ticker as the investing repo writes one: upper case
    (`symbols.ticker_stem`, the rule a ledger's folder `tracking/<T>/` is read by too). Its spelling is
    canonicalised (`BRK-B`, `BRKB` and `BRK.B` are one name). A stem with a lower-case letter is not a ticker:
    `<T>-close.json` is a close run's own status, and would otherwise read as a share class of the name."""
    if not file_name.lower().endswith(_SUFFIX):
        return None
    return ticker_stem(file_name[:-len(_SUFFIX)])


def folder_missing(content_dir: Path | None) -> bool:
    """Whether an investing folder is configured and is not there (not a directory): a drive not mounted, a folder
    moved. Every read of it then finds nothing, which reads as no exit; it is the caller's to say (`NO_FOLDER`), so
    that an exit he decided is not dropped in silence. None configured is not missing, and neither is a folder that
    is there without a `research/pipeline/` in it yet. Never raises."""
    if content_dir is None:
        return False
    try:
        return not Path(content_dir).is_dir()
    except OSError:
        return True


def _day(stamp: object) -> str | None:
    """The UTC day of a status file's time (`2026-11-17T00:04:27Z`), or None when it is not one."""
    if not isinstance(stamp, str) or not _STAMP.fullmatch(stamp):
        return None
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").date().isoformat()
    except ValueError:
        return None


def _record(raw: dict) -> tuple[Exit, str | None]:
    """An `exit` object as an Exit, and what about it is not as the contract writes it (the first of: its decided
    time, a cancelled or closed time, both set). The state is the rule's whatever the times look like: empty means
    None or absent, and anything else is set."""
    decided = _day(raw.get("decided"))
    ends = (raw.get("cancelled"), raw.get("closed"))
    record = Exit(decided, ends[0] is not None, ends[1] is not None)
    if decided is None:
        return record, BAD_DECIDED
    if any(end is not None and _day(end) is None for end in ends):
        return record, BAD_END
    if record.cancelled and record.closed:
        return record, BOTH_ENDS
    return record, None


def _held(doc: dict) -> bool:
    """Whether a status file says he holds the name after a broken review, not yet cleared by a later one."""
    after = doc.get("after_review")
    return isinstance(after, dict) and after.get("choice") in HELD_CHOICES and after.get("cleared") is None


def _rank(record: Exit) -> int:
    return 2 if record.standing else 1 if record.closed else 0


def read_exits(content_dir: Path | None) -> Exits:
    """The `exit` record of every research status file under `content_dir` (the investing folder). No folder, no
    exits. Two files that spell one symbol read as the record that bars more: standing, then closed, then cancelled.
    Never raises."""
    folder = None if content_dir is None else Path(content_dir).joinpath(*PIPELINE)
    records: dict[str, Exit] = {}
    known: set[str] = set()
    unread: set[str] = set()
    problems: dict[str, str] = {}
    held: set[str] = set()
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name) if folder is not None and folder.is_dir() else []
    except OSError:
        entries = []
    for entry in entries:
        symbol = status_symbol(entry.name)
        if symbol is None:
            continue
        try:        # asking what the entry is can be refused too: then the name's state is not known, like any
            if not entry.is_file():                                    # other file of its that cannot be read
                continue
            doc = json.loads(entry.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            doc = None
        if not isinstance(doc, dict):
            unread.add(symbol)
            problems.setdefault(symbol, UNREADABLE)
            continue
        if _held(doc):
            held.add(symbol)
        raw = doc.get("exit")
        if raw is None:
            known.add(symbol)
            continue
        if not isinstance(raw, dict):
            unread.add(symbol)
            problems.setdefault(symbol, NOT_A_RECORD)
            continue
        known.add(symbol)
        record, problem = _record(raw)
        if symbol not in records or _rank(record) > _rank(records[symbol]):
            records[symbol] = record
        if problem is not None:
            problems.setdefault(symbol, problem)
    # Two files of one symbol, one of them unreadable: what the unreadable one says is not known, so the name is not.
    return Exits(records, frozenset(known - unread), tuple(sorted(problems.items())), frozenset(held))

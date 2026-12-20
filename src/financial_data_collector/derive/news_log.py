"""The news log: the filings and headlines of the tracked names, kept (`news_log_raw`, migration 0039).

It is a RECORD, kept like `band_history_raw`, not derived: each run adds the items it has not logged yet and nothing
here updates or deletes a row. It is built from what the collector already keeps: a company's 8-Ks with their item
numbers (`current_reports`), the news wire's stories (`news_wire`, which itself keeps only 14 days) and the sibling
feed's headlines (`news_headlines`). So a story is still in the log after the wire has pruned it, and a name that
stops being tracked keeps the rows it has.

Only the tracked names are logged (`tracked`): the names held in the `brokerage` account of `[allocation.accounts]`
(no other account is ever read), the names whose `tracking/<T>/metrics.json` in the investing folder says `active`,
and the names with a research status file there (`research/pipeline/<T>.json`), unless their metric list says
`archived` while that status file's exit is closed (or cannot be read): once he flags an archived name again its
closed exit is no longer the file's `exit`, and it is logged again. A name he has sold out of is logged for
EXIT_DAYS (90) days after the exit was DECIDED (not after it was closed, and not after the last share was sold) and
no longer: one whose `exit` in that status file is closed, or still stands while the brokerage holds none of it
(`exits.py`). Both folders are read through `[sources.investing] content_dir` with this module's own code; a
missing folder gives no names, and a file or folder is a name's only when a ticker names it, in upper case
(`symbols.ticker_stem`).

Three tiers, one per source of standing: an 8-K is `primary`, and so is a story published on a press-release wire or
on SEC's own site (`RELEASE_WIRES`: the company's own words); any other story is `tier1` when its outlet is on the
config's `[news] tier1` list at the time the row is written, else `tier2`. One item is one row per tracked symbol:
a filing by its accession; a story by its address, and by its day and lower-cased headline, so the same story from
two sources is one row (the higher tier's when both arrive in one run, else the first seen).

An 8-K's headline is written here from its item numbers by the fixed table `ITEMS`; no other text is written or
rewritten. Data only: a headline never changes a band, a score or a status, and nothing here says what an item
means.
"""
from __future__ import annotations

import json
import string
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from ..config import Config
from ..models import CurrentReport, Headline, NewsLogRow
from ..store import Store
from ..universe import _notebook_tickers
from ..symbols import canonical, ticker_stem
from .exits import Exits, read_exits, status_symbol
from .sources import filing_url, safe_link

ACCOUNT_KEY = "brokerage"           # the [allocation.accounts] name whose holdings are tracked; no other account is
TRACKING = "tracking"               # <content_dir>/tracking/<T>/metrics.json: the figures ledger's metric list
PIPELINE = ("research", "pipeline")  # <content_dir>/research/pipeline/<T>.json: a name's research status file
METRICS_FILE = "metrics.json"
EXIT_DAYS = 90                      # a name he sold out of is logged until this many days after the exit was decided
FILING_OUTLET = "SEC"

# The 8-K items a headline names, by SEC's item number, each with a short form of SEC's own title for it. Fixed:
# a headline is written once and kept, so a name changed here changes no row already logged. An item not listed is
# written as its number alone.
ITEMS: dict[str, str] = {
    "1.01": "Entry into a material definitive agreement",
    "1.02": "Termination of a material definitive agreement",
    "1.03": "Bankruptcy or receivership",
    "1.05": "Material cybersecurity incidents",
    "2.01": "Completion of acquisition or disposition of assets",
    "2.02": "Results of operations",
    "2.03": "Creation of a financial obligation",
    "2.04": "Triggering events that accelerate or increase a direct financial obligation",
    "2.05": "Exit or disposal costs",
    "2.06": "Material impairments",
    "3.01": "Delisting notice, listing-rule failure or transfer of listing",
    "3.02": "Unregistered sales of equity securities",
    "3.03": "Material modification to rights of security holders",
    "4.01": "Change of certifying accountant",
    "4.02": "Non-reliance on earlier financial statements",
    "5.01": "Change in control",
    "5.02": "Director or officer departure, election or appointment, or officer pay arrangements",
    "5.03": "Amendments to articles or bylaws, or change in fiscal year",
    "5.07": "Shareholder vote",
    "7.01": "Regulation FD disclosure",
    "8.01": "Other events",
    "9.01": "Financial statements and exhibits",
}

# The web address each outlet of the default Tier 1 list publishes under. The sibling headline feed names an outlet
# by its address (`reuters.com`), the config by its name: an outlet written as one of these addresses, or as a part
# of one (`markets.ft.com`), is read as the outlet of that name when the tier is decided. The row keeps the outlet
# as its source wrote it; the `news_log` view's `outlet_name` gives the name (its CASE in migration 0039 repeats
# this table and `RELEASE_WIRES`, and a test holds the two together).
OUTLET_DOMAINS: dict[str, str] = {
    "reuters.com": "Reuters",
    "bloomberg.com": "Bloomberg",
    "wsj.com": "The Wall Street Journal",
    "ft.com": "Financial Times",
    "apnews.com": "Associated Press",
    "cnbc.com": "CNBC",
    "barrons.com": "Barron's",
    "marketwatch.com": "MarketWatch",
    "nytimes.com": "The New York Times",
    "axios.com": "Axios",
}

# Where a company's own words are published: the three press-release wires and SEC's own site, as the headline feed
# names them. A story from one of these addresses, or from a part of one (`www.prnewswire.com`), is `primary`, like
# the company's 8-K, whatever the Tier 1 list says: it is the company's release, not an outlet's report of it.
RELEASE_WIRES: dict[str, str] = {
    "businesswire.com": "Business Wire",
    "prnewswire.com": "PR Newswire",
    "globenewswire.com": "GlobeNewswire",
    "sec.gov": "SEC",
}

_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_TIER_ORDER = {"primary": 0, "tier1": 1, "tier2": 2}


@dataclass(frozen=True)
class NewsLogReport:
    """What one run did: `new` rows added to the log (items of tracked names it did not hold yet)."""
    new: int


# ---- the tracked names ------------------------------------------------------------------------------------------

def _ledger_statuses(tracking: Path) -> tuple[set[str], set[str]]:
    """(the symbols whose `tracking/<T>/metrics.json` says `active`, those whose says `archived`). Only `status` is
    read; a folder that no ticker names (`symbols.ticker_stem`: upper case, canonicalised), or whose file is missing,
    unreadable, not a JSON object or says neither, is in neither. Never raises."""
    active: set[str] = set()
    archived: set[str] = set()
    try:
        entries = sorted(tracking.iterdir(), key=lambda p: p.name) if tracking.is_dir() else []
    except OSError:
        return active, archived
    for entry in entries:
        symbol = ticker_stem(entry.name)
        if symbol is None:
            continue
        try:
            doc = json.loads((entry / METRICS_FILE).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):       # no such folder or file, or a file that is not JSON
            continue
        status = doc.get("status") if isinstance(doc, dict) else None
        if status == "active":
            active.add(symbol)
        elif status == "archived":
            archived.add(symbol)
    return active - archived, archived          # two folders of one symbol that disagree: archived


def _pipeline_names(folder: Path) -> set[str]:
    """The symbols with a research status file: each `<T>.json` directly in `research/pipeline/` that is named by
    a ticker (`exits.status_symbol`: upper case, canonicalised; a close run's `<T>-close.json` is no name). The file
    is not opened: that it exists is the fact. Never raises."""
    names: set[str] = set()
    try:
        for entry in folder.iterdir() if folder.is_dir() else ():
            symbol = status_symbol(entry.name)
            if symbol is not None and entry.is_file():
                names.add(symbol)
    except OSError:
        pass
    return names


def _still_archived(archived: set[str], exits: Exits) -> set[str]:
    """The names of `archived` (a ledger that says so) that the log keeps out although they have a status file:
    those whose file's exit is closed, and those whose file could not be read (what it says is not known, so the
    ledger stands). A name he flagged again has a status file that reads with no closed `exit` (the closed one went
    to `exit_earlier`): it is researched anew, and logged."""
    return {s for s in archived if s not in exits.known or (s in exits.records and exits.records[s].closed)}


def exit_aged(decided: str, today: str) -> bool:
    """Whether `today` is EXIT_DAYS or more days after the day an exit was decided (both ISO days, UTC): the 90th
    day is the first the log no longer reads the name. The days are counted from the decision, the one date the
    record always has: not from the day it was closed, nor from the last sale. A decided day so late that no 90
    days can be added to it (a hand-edited time) is not yet 90 days on."""
    try:
        return date.fromisoformat(today) >= date.fromisoformat(decided) + timedelta(days=EXIT_DAYS)
    except OverflowError:
        return False


def tracked(store: Store, cfg: Config, today: str) -> set[str]:
    """The names whose filings and headlines are logged on `today` (an ISO day, UTC): those held in the `brokerage`
    account of `[allocation.accounts]` (its newest positions, the money market fund left out; no account named, none
    held), those whose figures ledger says `active`, and those with a research status file or a research notebook
    (`research/notebook/<T>.json`, made when he adds a name to his Inbox; since 2026-12-06), unless their ledger says
    `archived` while that file's exit is closed or the file cannot be read (`_still_archived`: a name flagged again
    is tracked again). A name the brokerage has shares of is tracked whatever its ledger or its exit says. Without
    an investing folder, or without either of its two folders, only the held names.

    A name he has sold out of: one the brokerage has no shares of (`Store.news_log_shares`: a position row with a
    quantity of zero is not shares) whose `exit` is closed, or still stands while a brokerage is named (with none
    named, whether the shares are gone is not known, and a standing exit changes nothing). It is tracked until
    EXIT_DAYS days after the exit was decided, whatever its ledger says, and not from that day on, whatever its
    ledger or status file says. A cancelled exit is no exit; one whose decided time did not read, or whose file
    cannot be read, changes nothing here (the split's notes say so)."""
    names: set[str] = set()
    held: set[str] = set()
    label = cfg.allocation.accounts.get(ACCOUNT_KEY)
    if label:
        names |= store.news_log_held(label)
        held = store.news_log_shares(label)
    if cfg.investing_dir is not None:
        active, archived = _ledger_statuses(cfg.investing_dir / TRACKING)
        exits = read_exits(cfg.investing_dir)
        names |= active
        names |= ((_pipeline_names(cfg.investing_dir.joinpath(*PIPELINE)) | _notebook_tickers(cfg.investing_dir))
                  - _still_archived(archived, exits))
        for symbol, record in exits.records.items():
            sold = record.closed or (record.standing and bool(label))
            if symbol in held or not sold or record.decided is None:
                continue
            if exit_aged(record.decided, today):
                names.discard(symbol)
            else:
                names.add(symbol)
    return names


# ---- the rows (pure) --------------------------------------------------------------------------------------------

def filing_headline(form: str, items: Iterable[str]) -> str:
    """An 8-K's headline, from its item numbers in the order SEC lists them: `8-K: 2.02 Results of operations; 9.01
    Financial statements and exhibits`. An item `ITEMS` does not name is its number alone; a filing listing no items
    is its form alone."""
    parts = [f"{item} {ITEMS[item]}" if item in ITEMS else item for item in items]
    return f"{form}: {'; '.join(parts)}" if parts else form


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold().replace("’", "'")


def tier_of(outlet: str | None, tier1: Iterable[str]) -> str:
    """A story's tier by its outlet. `primary` when `outlet` is one of the `RELEASE_WIRES` addresses or a part of one
    (the company's own release), whatever the list says. Else `tier1` when it is on the `tier1` list, else `tier2`.
    It is on the list when it is one of its entries (any case, spaces as one); or it is a web address of
    `OUTLET_DOMAINS`, or a part of one, whose outlet is on the list; or it is a part of an entry that is itself a web
    address (`www.example.org` for `example.org`). An address matches whole or after a dot, never by its ending
    alone (`notreuters.com` is not Reuters). No outlet is `tier2`."""
    name = _fold(outlet or "")
    if not name:
        return "tier2"
    listed = {_fold(entry) for entry in tier1}

    def under(domain: str) -> bool:
        return name == domain or name.endswith("." + domain)

    if any(under(domain) for domain in RELEASE_WIRES):
        return "primary"
    if name in listed:
        return "tier1"
    if any(under(domain) for domain, owner in OUTLET_DOMAINS.items() if _fold(owner) in listed):
        return "tier1"
    if any(under(entry) for entry in listed if "." in entry and " " not in entry):
        return "tier1"
    return "tier2"


def _filing_row(symbol: str, report: CurrentReport) -> NewsLogRow:
    try:
        url = filing_url(report.cik, report.accession)
    except ValueError:              # a CIK or accession no link can be built from: the row is kept without one
        url = ""
    return NewsLogRow(symbol, report.filed, "primary", "filing", FILING_OUTLET,
                      filing_headline(report.form, report.items), url, report.accession, ",".join(report.items),
                      report.form.endswith("/A"))


def _utc_day(stamp: object) -> str | None:
    """The UTC day of a wire timestamp (`2026-11-12T15:00:00Z`), or None when it is not one."""
    try:
        return date.fromisoformat(str(stamp)[:10]).isoformat()
    except ValueError:
        return None


def _story_symbols(listed: object) -> list[str]:
    """The symbols a wire story names (its stored JSON list), canonical, each once, in symbol order."""
    try:
        names = json.loads(listed) if isinstance(listed, str) else listed
    except (ValueError, RecursionError):
        return []
    if not isinstance(names, list):
        return []
    return sorted({canonical(n) for n in names if isinstance(n, str) and n.strip()})


def _news_rows(tracked_names: set[str], headlines: Iterable[Headline], stories: Iterable[dict],
               tier1: tuple[str, ...]) -> list[NewsLogRow]:
    """Every story of a tracked name as a row, before any is merged: the feed's headlines first, then the wire's
    stories, one row per tracked symbol a story names. A headline or story with no day or no headline gives none."""
    rows: list[NewsLogRow] = []
    for h in headlines:
        title = (h.title or "").strip()
        if h.symbol in tracked_names and title and _utc_day(h.date) == h.date:
            outlet = (h.outlet or "").strip()
            rows.append(NewsLogRow(h.symbol, h.date, tier_of(outlet, tier1), "news", outlet, title,
                                   safe_link(h.url) or "", None, "", False))
    for s in stories:
        title, day = str(s.get("headline") or "").strip(), _utc_day(s.get("created_at"))
        if not title or day is None:
            continue
        outlet = str(s.get("source") or "").strip()
        for symbol in _story_symbols(s.get("symbols")):
            if symbol in tracked_names:
                rows.append(NewsLogRow(symbol, day, tier_of(outlet, tier1), "news", outlet, title,
                                       safe_link(s.get("url")) or "", None, "", False))
    return rows


def build(tracked_names: Iterable[str], reports: Iterable[tuple[str, CurrentReport]], headlines: Iterable[Headline],
          stories: Iterable[dict], tier1: Iterable[str]) -> list[NewsLogRow]:
    """The log rows of the tracked names from what is stored: `reports` are (symbol, 8-K) pairs, `headlines` the
    sibling feed's, `stories` the news wire's rows ({id, created_at, headline, source, url, symbols}), `tier1` the
    config's outlet list. Pure.

    The filings come first, one per symbol and accession, by symbol, filing date and accession. Then the stories,
    a company's own releases (`primary`) before Tier 1 before Tier 2 and otherwise in the order given (the feed's
    headlines, then the wire's): a story is left out when a row kept before it has, for the same symbol, its
    address, or its day and headline (ASCII letters lower-cased, as the table's index compares them). So of two
    sources of one story the higher tier's is kept, and a row that is left out lends its address to no later one.
    Nothing of an untracked name is returned."""
    names = set(tracked_names)
    filings: dict[tuple[str, str], NewsLogRow] = {}
    for symbol, report in reports:
        if symbol in names:
            filings.setdefault((symbol, report.accession), _filing_row(symbol, report))
    out = [filings[key] for key in sorted(filings, key=lambda k: (k[0], filings[k].date, k[1]))]
    seen: set[tuple] = set()
    for row in sorted(_news_rows(names, headlines, stories, tuple(tier1)), key=lambda r: _TIER_ORDER[r.tier]):
        by_url = (row.symbol, "url", row.url) if row.url else None
        by_headline = (row.symbol, row.date, row.headline.translate(_ASCII_LOWER))
        if by_url in seen or by_headline in seen:
            continue
        seen.update(key for key in (by_url, by_headline) if key is not None)
        out.append(row)
    return out


# ---- the run ----------------------------------------------------------------------------------------------------

def _stamp(now: datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(store: Store, cfg: Config, *, now: datetime) -> NewsLogReport:
    """Log what the names tracked on `now`'s UTC day have that the log does not hold yet, each new row stamped
    `now` (UTC) as its `first_seen`; a row already logged is left exactly as it is. With no tracked name nothing is
    read or written."""
    names = tracked(store, cfg, _stamp(now)[:10])
    if not names:
        return NewsLogReport(0)
    reports, headlines, stories = store.news_log_sources(names)
    rows = build(names, reports, headlines, stories, cfg.news.tier1)
    return NewsLogReport(store.add_news_log(rows, _stamp(now)))

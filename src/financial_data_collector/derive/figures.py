"""The company figures ledger, published: each tracked company's own reported figures and its falsifier watch.

The ledger is the investing repo's `tracking/<TICKER>/` folder, read through the configured investing content
folder: `figures.csv` (an append-only list of fact-checked figures, a correction being a later row that names the
row it `supersedes`) and `metrics.json` (the metrics tracked for the company and the watch entries of its thesis's
falsifiers). The files' contract is investing's `scripts/ledger.py`; this module reads the same files with its own
code and imports nothing from there. Only current rows are published: a row a later row supersedes is left out.

The watch is computed here, so that no reader computes a financial figure: per watch entry, the metric's newest
value (`level`, in the metric's own unit) or its growth on the same period a year earlier (`yoy`, in percent: 5.9
is 5.9%, as a threshold is written), its distance from the entry's threshold, and how many of its newest periods meet
the entry's comparison. Data only: no verdict, and nothing here says a falsifier fired.

Combined watches and two more bases (investing design 2026-12-13; version 2 lists only, migration 0062). A version 2
`watch` or `reason_watch` entry names its measure by `metric` (one id) or by `metrics` (1 to COMBINED_MAX ids,
summed per period) with an optional `less` (ids whose sum is taken away) and `over` (ids summed as a divisor: the
value is then 100 x numerator / divisor, a percent). Every id is a live line or metric of the list (no guidance, no
retired), none comes twice across the three, the numerator's ids (`metrics` and `less`) are of one unit and the
divisor's of that unit too (`_combined`; the faults are investing's own words). A period has a combined value only
when every id named has a current row for it (the same period end and label) with a value in its metric's unit; a
ratio's period whose divisor is not above zero has none (`measure_series`). The sum is worked exactly from the
figures as written, then rounded once to PLACES places, so 0.1 + 0.2 is 0.3 and a share of 80 in 360 is 22.222222.
The published `metric` is then an expression of the ids (`expression`: `a+b`, `a-b`, `(a+b)/c`, `a/(c+d)`; a side of
more than one id in parentheses), `label` the same shape in the metrics' labels, and `unit` the metrics' (`percent`
for a ratio). Two bases join `level` and `yoy`:
`qoq`, growth on the quarter just before, in percent, worked as `yoy` is but read on quarters only, against the row
labelled as the quarter before (Q4 FY2026 before Q1 FY2027) that ends one quarter's length earlier (a gap breaks it:
`no_prior_quarter`); and `yoy_change`, the value less the year-earlier value, in the measure's own unit (on a percent
measure, percentage points), rounded once to PLACES. A version 1 list reads and publishes exactly as before.

A version 2 list's `reason_watch` entries (his own "working if" bars, each on a numbered reason of the thesis) are
computed the same way and published apart (`reason_watch_rows`, the view `reason_watch`): `reason` in place of
`falsifier`, and `his_bar`, his own words for the bar, carried verbatim and never checked here. Data only: nothing
says a reason works or fails.

His own call comes first (decision D8): a ledger is the thesis's falsifiers measured, so a name's folder is read and
published only once it is past his call, by the one rule the workbook uses (`his_call`: a journal line, or a name of
his plan). Before that nothing of it is published, not even a problem, whatever is on file for it; a name he merely
holds stays shut. A folder is a ledger only when it is named by a ticker (`symbols.ticker_stem`).

The reader is never stricter than investing's writer: a UTF-8 BOM, CRLF line ends, blank lines and a header whose
columns come in another order (or with others beside them) all read.

A folder that cannot be read by the rules publishes nothing for its symbol and one problem, which names the file,
the line or path and the field at fault, never a value. A row in another unit than its metric's is a problem too, of
a milder kind: the ledger publishes, the row with it, and the watch leaves that row out.

Watch points (migration 0063, the view `watch_points`): so that a reader can chart a watch or a bar over the
quarters without working out a figure, every period of an entry's series that can be measured on its basis is
published too (`watch_points`), with its value on the basis and whether it meets the bar, worked by the very
functions the watch row is (`entry_series`, `on_basis`): the newest point is the row's `latest_value`, and the points
of the row's newest run are its `counted` and `beyond`.

Key metrics (investing design 2026-12-12, 6.2 and 6.3; migration 0064). A version 2 list's plan is read too
(`read_plan`): each metric's `why` and `ties`, its `peers` (rivals: ticker, their `lines`, our `compare` ids, a
`kind` of share, growth or margin, and a `note` on how far the two compare) and its `outside` topics, published as
written (`ledger_metrics`, `ledger_peers`, `ledger_outside_topics`); an entry that breaks a rule is left out and said
as a problem, and the ledger still publishes. A rival's folder (`role: peer`) is published only while an active
tracked list that publishes names it (`build`). Each `peers` entry is compared period by period (`comparison_rows`,
the view `peer_comparison`): each side's named lines summed (every one of them present, or no value), the rival's
period paired with ours by the day it ends, each side's own growth in its own currency, and for a `share` entry the
share among the named companies only, the rival's figure turned into our currency at the period's average rate from
FRED's daily series (`currency.period_rate`; too few days and there is no share, never an estimate). A published
company's `outside.csv` (outside reports, never checked) is published as written (`read_outside`, `outside_rows`).

`read_ledger` only reads; `figure_rows`, `unit_problems`, `watch_rows`, `reason_watch_rows`, `watch_points`,
`metric_rows`, `peer_rows`, `topic_rows`, `comparison_rows` and `outside_rows` are pure; `run` is the only part that
writes, through the Store, from the `engine` step.
"""
from __future__ import annotations

import csv
import io
import json
import math
import operator
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Callable

from ..config import Config
from ..models import (COMPARE_KINDS, FigureRow, LedgerMetricRow, LedgerPeerRow, OutsideReportRow, OutsideTopicRow,
                      PeerComparisonRow, ReasonWatchRow, WatchPoint, WatchRow)
from ..store import Store
from ..symbols import canonical, ticker_stem
from . import currency, his_call

TRACKING = "tracking"
FIGURES_FILE = "figures.csv"
METRICS_FILE = "metrics.json"
COLUMNS = ("id", "period_end", "period", "metric", "kind", "value", "low", "high", "unit", "source", "checked",
           "supersedes")
KINDS = ("line", "metric", "guidance")
LEDGER_STATUSES = ("active", "archived")
BASES_V1 = ("level", "yoy")                  # a version 1 watch entry
BASES = BASES_V1 + ("qoq", "yoy_change")     # a version 2 watch or reason watch entry (migration 0062)
COMBINED = ("metrics", "less", "over")       # a version 2 entry's combined measure, in place of `metric`
COMBINED_MAX = 6                             # the most ids in each of `metrics`, `less` and `over`
RATIO_UNIT = "percent"                       # the unit of a combined measure with `over`
COMPARISONS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
ROLES = ("tracked", "peer")                 # version 2's `role`; a version 1 list is the tracked name's
MAX_METRICS = 12            # version 1: the whole list
MAX_LIVE = 12               # version 2: metrics that are neither guidance nor retired
MAX_GUIDANCE = 6            # version 2: guidance metrics that are not retired
MAX_ALL = 30                # version 2: every metric listed, retired ones too
MAX_WATCH = 8
MAX_REASON_WATCH = 6
MAX_FALSIFIER = 10 ** 9     # a numbered item of a thesis's list; the bound only keeps it a stored integer
PERCENT = 100                # a yoy value is stated in percent, the unit a yoy threshold is written in
PLACES = 6                  # growth, and every distance, is rounded once to this many decimal places
YEAR_AGO_DAYS = 10          # a year-earlier period may end this many days off the same date (52/53-week years)
MAX_PROBLEMS_SAID = 5       # a symbol's one problem row names this many faults, then counts the rest
# How many days after the period before it a period of each length ends, when none is missing between them (a quarter
# is 13 or 14 weeks, a month 28 to 31 days or 4 or 5 weeks). A cumulative period (9M FY2026) comes once a year.
STEP_DAYS = {"quarter": (76, 106), "month": (20, 40), "half": (162, 202), "year": (345, 385)}
PERIOD_FORMS = "Q<n> FY<yyyy>, H<n> FY<yyyy>, <n>M FY<yyyy>, FY<yyyy> or YYYY-MM"

_ID = re.compile(r"[a-z0-9_]{1,40}")
_CALENDAR_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")       # date.fromisoformat alone also takes week dates
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
_WHOLE = re.compile(r"[0-9]+")
# The five forms a period's label takes, whole: Q3 FY2026, H1 FY2026, 9M FY2026 (the first nine months of the year,
# cumulative), FY2026, 2026-10. Anything else is a fault of its row.
_PERIOD = re.compile(r"(?P<quarter>Q[1-4]) FY[0-9]{4}|(?P<half>H[12]) FY[0-9]{4}|(?P<months>[1-9]|1[0-2])M FY[0-9]{4}"
                     r"|(?P<year>FY)[0-9]{4}|(?P<month>[0-9]{4})-(?:0[1-9]|1[0-2])")


@dataclass(frozen=True)
class Ledger:
    """One company's ledger as read: the symbol, the metric list's `confirmed` and `status`, its metrics by id
    ({label, kind, unit, retired}), its watch entries in file order (each as `read_metrics` gives it), every row of
    `figures.csv` in file order (superseded ones included; `current` drops them) and its reason watch entries. A row
    is {id, period_end, period, metric, kind, value, low, high, unit, source, checked, supersedes, line}, numbers as
    floats or None, `line` the file's line the row begins on."""
    symbol: str
    confirmed: bool
    status: str
    metrics: dict[str, dict]
    watch: tuple[dict, ...]
    rows: tuple[dict, ...]
    reasons: tuple[dict, ...] = field(default=())     # a version 2 list's reason_watch entries, in file order
    role: str = "tracked"                             # version 2's `role`; a version 1 list is the tracked name's
    plan: dict = field(default_factory=dict)          # a version 2 list's plan as `read_plan` gives it
    plan_faults: tuple[str, ...] = field(default=())  # what of the plan could not be read (the ledger still publishes)


@dataclass(frozen=True)
class FiguresReport:
    rows: int           # current figures published
    watch: int          # watch entries published
    problems: int       # symbols with a problem: a folder that published nothing, or a row left out of the watch
    skipped: str | None
    waiting: int = 0    # symbols with a folder that was not read: not past his call yet (decision D8)
    reasons: int = 0    # reason watch entries published (his own bars, version 2 lists)
    comparisons: int = 0  # peer comparison rows published (migration 0064)


# ---- reading ----------------------------------------------------------------------------------------------------

def _is_date(value: object) -> bool:
    if not isinstance(value, str) or not _CALENDAR_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_number(value: object) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:                   # an integer too large for a float is no number
        return False


def _is_whole(value: object, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _text(path: Path) -> tuple[str | None, str | None]:
    """A file's text, or why it has none."""
    try:
        return path.read_bytes().decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return None, "not UTF-8 text"
    except OSError:
        return None, "cannot be read"


def read_metrics(path: Path, symbol: str) -> tuple[dict | None, list[str]]:
    """The metric list as ({confirmed, status, role, metrics: {id: {label, kind, unit, retired}}, watch: (entries),
    reasons: (entries)}, []), or (None, faults). Checked: `version` 1 or 2, `ticker` this folder's symbol, `status`,
    `confirmed`, and for version 2 a `role` of `tracked` or `peer` (a version 1 list has none and reads as `tracked`; a
    `role` key there is left alone). Metrics each have a unique id of `[a-z0-9_]{1,40}`, a label, a kind and a unit, and
    in version 2 may carry `retired` (true or false; a retired metric's rows still publish). The count: version 1 at
    most 12 metrics; version 2 at most 12 that are neither guidance nor retired, at most 6 guidance that are not
    retired, and at most 30 in all. At most 8 watch entries each name a metric of the list (a version 2 entry may not
    name a retired one; no `watch` key reads as none), with `stated`, the falsifier's own words for its bar, carried as
    text (none reads as ""; investing holds it against the thesis). A version 1 entry is on `level` or `yoy`; a version
    2 entry names `metric` or a combined measure (`metrics`, `less`, `over`: `_combined`) on any basis of `BASES`
    (`_entry`). A version 2 list's `reason_watch` (at most 6; none reads as none) is read by the same rules, each entry
    with a `reason` (a whole number from 1) and `his_bar`, his own words, carried as text; a version 1 list's is left
    alone. Each entry comes back as `_entry` gives it, with `falsifier` and `stated` or `reason` and `his_bar`. A
    metric's `definition` is never read, and a key this does not know (`compare_watch`, and any other) is left alone.
    A version 2 list's plan (`why`, `ties`, `peers`, `outside`) is read by `read_plan`, whose faults never stop the
    list from reading: they come back as `plan_faults`. A fault names its path (`watch[0].threshold`), never a
    value."""
    text, why = _text(path)
    if text is None:
        return None, [why]
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        return None, ["not JSON"]
    if not isinstance(doc, dict):
        return None, ["not a JSON object"]
    faults: list[str] = []
    version = doc.get("version")
    if not _is_whole(version, 1, 2):
        faults.append("version must be 1 or 2")
    v2 = version == 2 and not isinstance(version, bool)
    if v2 and doc.get("role") not in ROLES:
        faults.append("role must be tracked or peer")
    if not isinstance(doc.get("ticker"), str) or canonical(doc["ticker"]) != symbol:
        faults.append("ticker must be this folder's symbol")
    if doc.get("status") not in LEDGER_STATUSES:
        faults.append("status must be active or archived")
    if not isinstance(doc.get("confirmed"), bool):
        faults.append("confirmed must be true or false")

    metrics: dict[str, dict] = {}
    listed = doc.get("metrics")
    if not isinstance(listed, list) or len(listed) > (MAX_ALL if v2 else MAX_METRICS):
        faults.append(f"metrics must be a list of at most {MAX_ALL if v2 else MAX_METRICS}")
        listed = listed if isinstance(listed, list) else []
    retired_ids: set[str] = set()
    live = guidance = 0
    for i, m in enumerate(listed):
        at = f"metrics[{i}]"
        if not isinstance(m, dict):
            faults.append(f"{at} must be an object")
            continue
        mid = m.get("id")
        if not isinstance(mid, str) or not _ID.fullmatch(mid):
            faults.append(f"{at}.id must be 1 to 40 of a-z, 0-9 and _")
            mid = None
        elif mid in metrics:
            faults.append(f"{at}.id repeats an earlier id")
            mid = None
        if not isinstance(m.get("label"), str) or not m["label"].strip():
            faults.append(f"{at}.label must be text")
        if m.get("kind") not in KINDS:
            faults.append(f"{at}.kind must be line, metric or guidance")
        if not isinstance(m.get("unit"), str):
            faults.append(f"{at}.unit must be text")
        retired = m.get("retired", False) if v2 else False
        if not isinstance(retired, bool):
            faults.append(f"{at}.retired must be true or false")
            retired = False
        if v2 and not retired:
            if m.get("kind") == "guidance":
                guidance += 1
            else:
                live += 1
        if mid is not None:
            metrics[mid] = {"label": m.get("label"), "kind": m.get("kind"), "unit": m.get("unit"),
                            "retired": retired}
            if retired:
                retired_ids.add(mid)
    if v2 and (live > MAX_LIVE or guidance > MAX_GUIDANCE):
        faults.append(f"metrics must be at most {MAX_LIVE} that are not guidance or retired, {MAX_GUIDANCE} of "
                      f"guidance and {MAX_ALL} in all")

    live_ids = {mid for mid, m in metrics.items() if m["kind"] in ("line", "metric") and not m["retired"]}
    watch: list[dict] = []
    entries = doc.get("watch", [])
    if not isinstance(entries, list) or len(entries) > MAX_WATCH:
        faults.append(f"watch must be a list of at most {MAX_WATCH}")
        entries = entries if isinstance(entries, list) else []
    for i, w in enumerate(entries):
        at = f"watch[{i}]"
        if not isinstance(w, dict):
            faults.append(f"{at} must be an object")
            continue
        if not _is_whole(w.get("falsifier"), 1, MAX_FALSIFIER):
            faults.append(f"{at}.falsifier must be a whole number from 1")
        entry = _entry(w, at, v2, metrics, retired_ids, live_ids, faults)
        if not isinstance(w.get("stated", ""), str):
            faults.append(f"{at}.stated must be text")
        watch.append(entry | {"falsifier": w.get("falsifier"), "stated": w.get("stated", "")})

    reasons: list[dict] = []
    entries = doc.get("reason_watch", []) if v2 else []      # a version 1 list has none: the key is left alone
    if not isinstance(entries, list) or len(entries) > MAX_REASON_WATCH:
        faults.append(f"reason_watch must be a list of at most {MAX_REASON_WATCH}")
        entries = entries if isinstance(entries, list) else []
    for i, w in enumerate(entries):
        at = f"reason_watch[{i}]"
        if not isinstance(w, dict):
            faults.append(f"{at} must be an object")
            continue
        if not _is_whole(w.get("reason"), 1, MAX_FALSIFIER):
            faults.append(f"{at}.reason must be a whole number from 1")
        entry = _entry(w, at, True, metrics, retired_ids, live_ids, faults)
        if not isinstance(w.get("his_bar", ""), str):
            faults.append(f"{at}.his_bar must be text")
        reasons.append(entry | {"reason": w.get("reason"), "his_bar": w.get("his_bar", "")})
    if faults:
        return None, faults
    for w in watch + reasons:
        w["threshold"] = float(w["threshold"])
    plan, plan_faults = read_plan(doc, metrics) if v2 else (_NO_PLAN, [])
    return {"confirmed": doc["confirmed"], "status": doc["status"], "role": doc["role"] if v2 else "tracked",
            "metrics": metrics, "watch": tuple(watch), "reasons": tuple(reasons), "plan": plan,
            "plan_faults": tuple(plan_faults)}, []


def _entry(w: dict, at: str, v2: bool, metrics: dict[str, dict], retired_ids: set[str], live_ids: set[str],
           faults: list[str]) -> dict:
    """The measure and the bar of one watch or reason watch entry, as {metric, metrics, less, over, basis,
    comparison, threshold, quarters}: `metrics` / `less` / `over` the ids summed, taken away and divided by (a single
    `metric` is `metrics` of one), `metric` the published expression (`expression`). Its faults go to `faults`. A
    version 1 entry names one `metric` on `BASES_V1`, and a key it does not know (`metrics` included) is left alone;
    a version 2 entry names `metric` or a combined measure (`_combined`) on `BASES`."""
    bases = BASES if v2 else BASES_V1
    combined = v2 and "metric" not in w and "metrics" in w
    if v2:
        if "metric" in w and "metrics" in w:
            faults.append(f"{at}: names both metric and metrics; give one")
        elif "metric" not in w and "metrics" not in w:
            faults.append(f"{at}.metric: missing")
        faults.extend(f"{at}.{key}: needs metrics" for key in ("less", "over") if key in w and "metrics" not in w)
        _combined(w, at, metrics, live_ids, faults)
    if not combined and (v2 is False or "metric" in w):
        if not isinstance(w.get("metric"), str) or w["metric"] not in metrics:
            faults.append(f"{at}.metric is not a metric id")
        elif w["metric"] in retired_ids:
            faults.append(f"{at}.metric is a retired metric")
    if w.get("basis") not in bases:
        faults.append(f"{at}.basis must be " + ("one of " + ", ".join(bases) if v2 else "level or yoy"))
    if not isinstance(w.get("comparison"), str) or w["comparison"] not in COMPARISONS:
        faults.append(f"{at}.comparison must be one of < <= > >=")
    if not _is_number(w.get("threshold")):
        faults.append(f"{at}.threshold must be a number")
    if not _is_whole(w.get("quarters"), 1, 2):
        faults.append(f"{at}.quarters must be 1 or 2")
    if combined:
        parts = {key: tuple(w[key]) if isinstance(w.get(key), list) else () for key in COMBINED}
    else:
        parts = {"metrics": (w.get("metric"),), "less": (), "over": ()}
    return parts | {"metric": expression(**parts) if all(isinstance(i, str) for i in parts["metrics"]) else None,
                    **{k: w.get(k) for k in ("basis", "comparison", "threshold", "quarters")}}


def _combined(w: dict, at: str, metrics: dict[str, dict], live_ids: set[str], faults: list[str]) -> None:
    """A combined measure's three lists, by investing's rules and in its words (`scripts/ledger.py` `_combined`): each
    of `metrics`, `less` and `over` that is given is a list of 1 to COMBINED_MAX ids, each the id of a live line or
    metric entry (no guidance, no retired); no id comes twice across the three; the ids of `metrics` and `less` are of
    one unit, and those of `over` of that unit too. A list that is wrong is said, and the checks across the lists
    wait until it is right."""
    sound: dict[str, list[str]] = {}
    for key in COMBINED:
        if key not in w:
            continue
        value, why = w[key], None
        if not (isinstance(value, list) and value and all(isinstance(each, str) for each in value)):
            why = f"must be a list of 1 to {COMBINED_MAX} ids"
        elif len(value) > COMBINED_MAX:
            why = f"at most {COMBINED_MAX} ids, {len(value)} given"
        elif not all(_ID.fullmatch(each) for each in value):
            why = "must be ids of 1 to 40 of a-z, 0-9 and _"
        else:
            bad = list(dict.fromkeys(each for each in value if each not in live_ids))
            if len(bad) == 1:
                why = f"{bad[0]} is not the id of a live line or metric entry in metrics (no guidance, no retired)"
            elif bad:
                why = (f"{', '.join(bad)} are not ids of live line or metric entries in metrics (no guidance, "
                       "no retired)")
        if why:
            faults.append(f"{at}.{key}: {why}")
        else:
            sound[key] = value
    if len(sound) != sum(key in w for key in COMBINED):
        return
    named = [each for key in COMBINED for each in sound.get(key, [])]
    twice = [each for each in dict.fromkeys(named) if named.count(each) > 1]
    if twice:
        faults.append(f"{at}: {', '.join(twice)} named twice across metrics, less and over")
        return
    top = [metrics[each]["unit"] for key in ("metrics", "less") for each in sound.get(key, [])]
    bottom = [metrics[each]["unit"] for each in sound.get("over", [])]
    if not all(isinstance(unit, str) for unit in top + bottom):
        return                                      # a metric's unit that is wrong was said with the metrics
    top, bottom = list(dict.fromkeys(top)), list(dict.fromkeys(bottom))
    if len(top) > 1:
        faults.append(f"{at}.metrics: metrics and less must be of one unit; they hold {', '.join(top)}")
    if len(bottom) > 1:
        faults.append(f"{at}.over: must be of one unit; it holds {', '.join(bottom)}")
    elif len(top) == 1 and bottom and bottom != top:
        faults.append(f"{at}.over: must be in the unit of metrics and less ({top[0]}); it holds {bottom[0]}")


def expression(metrics: tuple[str, ...], less: tuple[str, ...] = (), over: tuple[str, ...] = ()) -> str:
    """What a watch row's `metric` says it measures: one id alone (`units`); a combined measure as its ids, the
    `metrics` joined by `+` and each of `less` after a `-` (`brand_a+brand_b`, `revenue-core`); with `over`, that
    numerator, `/`, and the `over` ids joined by `+`, a side of more than one id in parentheses (`(a+b)/revenue`,
    `a/(c+d)`). Its value is then 100 x the quotient, a percent."""
    return _shaped(list(metrics), list(less), list(over), "+", "-", "/", "({})")


def _shaped(metrics: list[str], less: list[str], over: list[str], plus: str, minus: str, by: str, group: str) -> str:
    top = plus.join(metrics) + "".join(minus + each for each in less)
    if not over:
        return top
    if len(metrics) + len(less) > 1:
        top = group.format(top)
    bottom = plus.join(over)
    return f"{top}{by}{group.format(bottom) if len(over) > 1 else bottom}"


def measure_label(ledger: Ledger, entry: dict) -> str:
    """The readable form of an entry's measure: its metric's label, or a combined measure in the shape of its
    `expression` with each id's label (`Brand A + Brand B`, `Revenue - Core area`, `(Brand A + Brand B) / Revenue`)."""
    def labels(key: str) -> list[str]:
        return [ledger.metrics[each]["label"] for each in entry[key]]
    return _shaped(labels("metrics"), labels("less"), labels("over"), " + ", " - ", " / ", "({})")


def measure_unit(ledger: Ledger, entry: dict) -> str:
    """The unit of an entry's measure: its metrics' unit, or RATIO_UNIT with `over`."""
    return RATIO_UNIT if entry["over"] else ledger.metrics[entry["metrics"][0]]["unit"]


# ---- the plan: why, rivals and outside topics (version 2 lists; migration 0064) -----------------------------------

_NO_PLAN: dict = {"why": {}, "ties": {}, "peers": (), "outside": ()}


def _id_list(value: object) -> bool:
    """A list of 1 or more ids of `[a-z0-9_]{1,40}`, none twice."""
    return (isinstance(value, list) and bool(value) and all(isinstance(each, str) and _ID.fullmatch(each)
                                                             for each in value) and len(set(value)) == len(value))


def read_plan(doc: dict, metrics: dict[str, dict]) -> tuple[dict, list[str]]:
    """A version 2 list's plan as ({why, ties, peers, outside}, faults): each metric's `why` (one line of text; "" when
    it gives none) and `ties` (its thesis items joined by ",": `r3,f1`; "" when none), by id; the `peers` entries and
    the `outside` topics, in file order. Read by investing's shapes (`scripts/ledger.py`), never more strictly: a
    peer is {ticker, lines, compare, kind, note} with `ticker` a ticker in upper case (canonicalised, not the list's
    own, once), `lines` and `compare` lists of ids (none twice; `compare`'s each a line or metric of this list, not
    guidance), `kind` one of COMPARE_KINDS and `note` text (none reads as ""); an outside topic is {id, question}, the
    id unique. An entry that breaks a rule is left out and its fault said (by its path, never a value), and the rest
    of the list still reads: a plan's fault is milder than the ledger's, and the ledger publishes. A `margin` entry
    whose `compare` names a measure not in percent is kept (investing allows it) and said, one fault per id, so its
    rows are not read as margins unawares. Each peer keeps its place in the file (`position`, from 1), as does each
    topic."""
    faults: list[str] = []
    why: dict[str, str] = {}
    ties: dict[str, str] = {}
    for i, m in enumerate(doc.get("metrics") or []):
        if not isinstance(m, dict) or m.get("id") not in metrics:
            continue
        said, tied = m.get("why", ""), m.get("ties", [])
        if not isinstance(said, str):
            faults.append(f"metrics[{i}].why must be text")
            said = ""
        if not (isinstance(tied, list) and all(isinstance(t, str) for t in tied)):
            faults.append(f"metrics[{i}].ties must be a list of thesis items (r<n>, f<n>)")
            tied = []
        why[m["id"]], ties[m["id"]] = said, ",".join(tied)

    own = canonical(doc["ticker"])
    live = {mid for mid, m in metrics.items() if m["kind"] in ("line", "metric")}
    peers: list[dict] = []
    entries = doc.get("peers", [])
    if not isinstance(entries, list):
        faults.append("peers must be a list")
        entries = []
    for i, e in enumerate(entries):
        at = f"peers[{i}]"
        if not isinstance(e, dict):
            faults.append(f"{at} must be an object")
            continue
        bad: list[str] = []
        symbol = ticker_stem(e["ticker"]) if isinstance(e.get("ticker"), str) else None
        if symbol is None:
            bad.append(f"{at}.ticker must be a ticker in upper case")
        elif symbol == own:
            bad.append(f"{at}.ticker is the company's own")
        elif any(p["ticker"] == symbol for p in peers):
            bad.append(f"{at}.ticker repeats an earlier peer")
        if not _id_list(e.get("lines")):
            bad.append(f"{at}.lines must be a list of ids, none twice")
        if not _id_list(e.get("compare")):
            bad.append(f"{at}.compare must be a list of ids, none twice")
        elif any(each not in live for each in e["compare"]):
            bad.append(f"{at}.compare must name lines or metrics of this list (no guidance)")
        if e.get("kind") not in COMPARE_KINDS:
            bad.append(f"{at}.kind must be " + ", ".join(COMPARE_KINDS))
        if not isinstance(e.get("note", ""), str):
            bad.append(f"{at}.note must be text")
        if bad:
            faults.extend(bad)
            continue
        peers.append({"position": i + 1, "ticker": symbol, "lines": tuple(e["lines"]), "compare": tuple(e["compare"]),
                      "kind": e["kind"], "note": e.get("note", "")})
        if e["kind"] == "margin":                       # read as investing reads it, and said: kept, never left out
            faults.extend(f"{at}.compare: {each} is not a percent measure, and a margin entry compares percentages"
                          for each in e["compare"] if metrics[each]["unit"] != RATIO_UNIT)

    topics: list[dict] = []
    entries = doc.get("outside", [])
    if not isinstance(entries, list):
        faults.append("outside must be a list")
        entries = []
    for i, e in enumerate(entries):
        at = f"outside[{i}]"
        if not isinstance(e, dict):
            faults.append(f"{at} must be an object")
        elif not (isinstance(e.get("id"), str) and _ID.fullmatch(e["id"])):
            faults.append(f"{at}.id must be 1 to 40 of a-z, 0-9 and _")
        elif any(t["topic"] == e["id"] for t in topics):
            faults.append(f"{at}.id repeats an earlier topic")
        elif not isinstance(e.get("question"), str):
            faults.append(f"{at}.question must be text")
        else:
            topics.append({"position": i + 1, "topic": e["id"], "question": e["question"]})
    return {"why": why, "ties": ties, "peers": tuple(peers), "outside": tuple(topics)}, faults


def _amount(cell: str) -> float | None:
    """A cell written as a plain number (digits, a decimal point, a sign, an exponent); None for anything else."""
    cell = cell.strip()
    if not _NUMBER.fullmatch(cell):
        return None
    value = float(cell)
    return value if math.isfinite(value) else None


def _row_id(cell: str) -> int:
    """A cell written as a whole number of at most nine digits; 0 (no row has it) for anything else."""
    return int(cell) if _WHOLE.fullmatch(cell) and len(cell) <= 9 else 0


def _read_row(cells: list[str], header: list[str], metric_ids: frozenset[str],
              seen: set[int]) -> tuple[dict | None, list[str]]:
    """One record of a `figures.csv` as (row, []) or (None, its faults), read by the header's column names, `seen`
    being the ids of the rows before it (the record's own id joins it). A fault names its field, never the cell."""
    if len(cells) != len(header):
        return None, [f"must have {len(header)} fields"]
    c = {k: v.strip() for k, v in zip(header, cells)}
    faults: list[str] = []
    row_id = _row_id(c["id"])
    if row_id < 1:
        faults.append("id must be a whole number from 1")
    elif row_id in seen:
        faults.append("id repeats an earlier id")
    if not _is_date(c["period_end"]):
        faults.append("period_end must be a date written YYYY-MM-DD")
    if not _PERIOD.fullmatch(c["period"]):
        faults.append(f"period must be {PERIOD_FORMS}")
    if c["metric"] not in metric_ids:
        faults.append("metric is not a metric id")
    value = low = high = None
    if c["kind"] not in KINDS:
        faults.append("kind must be line, metric or guidance")
    elif c["kind"] == "guidance":
        if c["value"]:
            faults.append("value must be empty")
        low, high = _amount(c["low"]), _amount(c["high"])
        faults.extend(f"{name} must be a number" for name, v in (("low", low), ("high", high)) if v is None)
    else:
        value = _amount(c["value"])
        if value is None:
            faults.append("value must be a number")
        faults.extend(f"{name} must be empty" for name in ("low", "high") if c[name])
    if not c["source"]:
        faults.append("source missing")
    if not _is_date(c["checked"]):
        faults.append("checked must be a date written YYYY-MM-DD")
    supersedes = None
    if c["supersedes"]:
        supersedes = _row_id(c["supersedes"])
        if supersedes not in seen:
            faults.append("supersedes must be empty or an earlier row's id")
    if row_id >= 1:
        seen.add(row_id)
    if faults:
        return None, faults
    return {"id": row_id, "period_end": c["period_end"], "period": c["period"], "metric": c["metric"],
            "kind": c["kind"], "value": value, "low": low, "high": high, "unit": c["unit"], "source": c["source"],
            "checked": c["checked"], "supersedes": supersedes}, []


def read_rows(path: Path, metric_ids: set[str] | frozenset[str]) -> tuple[list[dict], list[str]]:
    """Every row of a `figures.csv` in file order, and its problems (rows are only good when there are none).

    The header must name the twelve COLUMNS, each once, in any order (a column beside them is not read): cells are
    read by their column's name. A row needs: a whole-number `id` from 1 that no earlier row has, a
    `period_end` and a `checked` written YYYY-MM-DD, a `period` in one of the five PERIOD_FORMS, whole, a `metric` of
    `metric_ids`, a `kind` of KINDS, a `source`, a plain number in `value` with `low` / `high` empty (a `guidance`
    row: the reverse), and `supersedes` empty or the id of an earlier row. A blank line is skipped; a UTF-8 BOM and
    CRLF line ends read. Each row also carries `line`, the line of the file its record begins on. A problem reads
    "line N: <field> ...", N being that line, or names the file alone; it never quotes a cell."""
    text, why = _text(path)
    if text is None:
        return [], [why]
    reader = csv.reader(io.StringIO(text, newline=""))
    rows: list[dict] = []
    problems: list[str] = []
    seen: set[int] = set()
    ids = frozenset(metric_ids)
    header: list[str] | None = None
    while True:
        n = reader.line_num + 1                 # the line the record begins on (a quoted cell may run on)
        try:
            cells = next(reader, None)
        except csv.Error:
            problems.append(f"line {n}: not CSV; nothing after it was read")
            break
        if cells is None:
            break
        if not cells or all(not c.strip() for c in cells):
            continue
        if header is None:
            header = [c.strip() for c in cells]
            if any(header.count(name) != 1 for name in COLUMNS):
                return [], [f"line {n}: the header must name the twelve columns"]
            continue
        row, faults = _read_row(cells, header, ids, seen)
        if row is None:
            problems.append(f"line {n}: " + "; ".join(faults))
        else:
            rows.append(dict(row, line=n))
    if header is None:
        return [], ["line 1: the header must name the twelve columns"]
    return rows, problems


def current(rows: list[dict] | tuple[dict, ...]) -> list[dict]:
    """The rows no later row supersedes, in file order. A correction that was itself corrected stays out, and the row
    it corrected does not come back."""
    superseded = {r["supersedes"] for r in rows if r["supersedes"] is not None}
    return [r for r in rows if r["id"] not in superseded]


def read_ledger(folder: Path, symbol: str) -> tuple[Ledger | None, list[str]]:
    """One `tracking/<T>/` folder as (Ledger, []), or (None, problems), or (None, []) when it holds neither file (no
    ledger yet). A metric list with no `figures.csv` is a ledger with no rows; a `figures.csv` with no metric list is
    a problem. A metric list at fault is said alone: its rows cannot be read against it. Each problem starts with its
    file's name."""
    metrics_path, figures_path = folder / METRICS_FILE, folder / FIGURES_FILE
    has_metrics, has_figures = metrics_path.is_file(), figures_path.is_file()
    if not has_metrics and not has_figures:
        return None, []
    if not has_metrics:
        return None, [f"{METRICS_FILE}: missing"]
    doc, faults = read_metrics(metrics_path, symbol)
    if doc is None:
        return None, [f"{METRICS_FILE}: " + "; ".join(faults)]
    rows: list[dict] = []
    if has_figures:
        rows, problems = read_rows(figures_path, frozenset(doc["metrics"]))
        if problems:
            return None, [f"{FIGURES_FILE} {p}" if p.startswith("line ") else f"{FIGURES_FILE}: {p}" for p in problems]
    return Ledger(symbol, doc["confirmed"], doc["status"], doc["metrics"], doc["watch"], tuple(rows),
                  doc["reasons"], doc["role"], doc["plan"], doc["plan_faults"]), []


# ---- building (pure) --------------------------------------------------------------------------------------------

def figure_rows(ledger: Ledger) -> list[FigureRow]:
    """The ledger's current rows as `company_figures_raw` keeps them, in file order: each with its metric's label,
    its own kind and unit (the metric's unit when the row gives none), and the metric list's `confirmed` / `status`."""
    out: list[FigureRow] = []
    for r in current(ledger.rows):
        metric = ledger.metrics[r["metric"]]
        out.append(FigureRow(ledger.symbol, r["id"], r["metric"], metric["label"], r["kind"],
                             r["unit"] or metric["unit"], r["period_end"], r["period"], r["value"], r["low"],
                             r["high"], r["source"], r["checked"], ledger.confirmed, ledger.status))
    return out


def period_span(period: str) -> str:
    """What length of period a label names: `quarter` (Q1 FY2026), `half` (H1 FY2026), `<n>m` (9M FY2026, the first n
    months of the year, cumulative: `9m`), `year` (FY2026) or `month` (2026-10). Only the five whole label forms are
    labels (`read_rows` lets no other in); ValueError for anything else."""
    form = _PERIOD.fullmatch(period)
    if form is None:
        raise ValueError(f"a period must be {PERIOD_FORMS}")
    if form.group("months"):
        return f"{int(form.group('months'))}m"
    return form.lastgroup


_span = period_span         # the name it had before the checkpoints read it too


def _rounded(number: float) -> float:
    """`number` to PLACES decimal places, and never a negative zero."""
    return round(number, PLACES) + 0.0


def _year_before(day: str) -> date:
    d = date.fromisoformat(day)
    try:
        return d.replace(year=d.year - 1)
    except ValueError:                      # 29 February
        return d.replace(year=d.year - 1, day=28)


def _label_year_before(period: str) -> str:
    """The same period's label one year earlier: `Q3 FY2025` for `Q3 FY2026`, `9M FY2025` for `9M FY2026`, `FY2025`
    for `FY2026`, `2025-10` for `2026-10`."""
    if _span(period) == "month":
        return f"{int(period[:4]) - 1:04d}{period[4:]}"
    return f"{period[:-4]}{int(period[-4:]) - 1:04d}"


def unit_problems(ledger: Ledger) -> list[str]:
    """One problem per current row whose own unit is not its metric's: `figures.csv line N: unit ...`, by line, never
    the unit. Such a row is still a figure of the ledger, published in its own unit, but no watch reads it: a value in
    thousands is not a value in millions. A row with no unit of its own is in its metric's. A row a later row
    supersedes is not looked at, so a correction in the right unit ends the problem."""
    return [f"{FIGURES_FILE} line {r['line']}: unit is not its metric's unit (the row is left out of the watch)"
            for r in current(ledger.rows) if not _in_metric_unit(ledger, r)]


def _in_metric_unit(ledger: Ledger, row: dict) -> bool:
    return not row["unit"] or row["unit"] == ledger.metrics[row["metric"]]["unit"]


def watch_series(ledger: Ledger, metric: str) -> list[dict]:
    """The periods a watch on `metric` runs over, oldest first: its current rows with a reported value (guidance is no
    value) in the metric's unit, of one length: its quarters when it has any (a year's total, a half and a cumulative
    period beside them are then not watched), else its months when it has any, else the periods of the same length as
    its newest row (years, a foreign filer's halves or nine-month periods). A row is a figure by its period end and
    its label; two current rows for one such period: the later row."""
    return _one_length([dict(r, span=_span(r["period"])) for r in current(ledger.rows)
                        if r["metric"] == metric and r["value"] is not None and _in_metric_unit(ledger, r)])


def _one_length(rows: list[dict]) -> list[dict]:
    """`rows` (each with its `span`) cut to one length of period, as `watch_series` says, one row per (period end,
    label), oldest first."""
    if not rows:
        return []
    spans = {r["span"] for r in rows}
    newest = max(rows, key=lambda r: (r["period_end"], r["id"]))
    span = next((s for s in ("quarter", "month") if s in spans), newest["span"])
    by_period: dict[tuple[str, str], dict] = {}
    for r in rows:
        key = (r["period_end"], r["period"])
        if r["span"] == span and (key not in by_period or r["id"] > by_period[key]["id"]):
            by_period[key] = r
    return [by_period[k] for k in sorted(by_period)]


def measure_series(ledger: Ledger, entry: dict) -> list[dict]:
    """The periods an entry's measure runs over, oldest first, as {period_end, period, value, id, span}. One metric
    (`metrics` of one, no `less` or `over`): `watch_series`. A combined measure: the periods (period end and label)
    for which EVERY id named has a current row with a value in its metric's unit (of two for one period, the later
    row), its value there the sum of `metrics` less the sum of `less`, and with `over` 100 x that / the sum of `over`;
    a period whose divisor is not above zero is left out, as is a period an id has no row for. The arithmetic is exact
    on the figures as written (`repr` of each float, the shortest form that reads back as it), then rounded once to
    PLACES places like every other published number (80 / 360 as a percent is 22.222222); the bases work on that.
    `id` is the newest of its rows'. Then cut to one length of period, as `watch_series` cuts one metric's."""
    metrics, less, over = entry["metrics"], entry["less"], entry["over"]
    if len(metrics) == 1 and not less and not over:
        return watch_series(ledger, metrics[0])
    ids = (*metrics, *less, *over)
    rows = current(ledger.rows)
    found: dict[str, dict[tuple[str, str], dict]] = {}
    for each in ids:
        mine: dict[tuple[str, str], dict] = {}
        for r in rows:
            if r["metric"] == each and r["value"] is not None and _in_metric_unit(ledger, r):
                key = (r["period_end"], r["period"])
                if key not in mine or r["id"] > mine[key]["id"]:
                    mine[key] = r
        found[each] = mine
    periods = set.intersection(*(set(mine) for mine in found.values()))
    out: list[dict] = []
    for key in periods:
        def total(names: tuple[str, ...]) -> Fraction:
            return sum((Fraction(repr(found[n][key]["value"])) for n in names), Fraction(0))
        value = total(metrics) - total(less)
        if over:
            divisor = total(over)
            if divisor <= 0:
                continue
            value = value * PERCENT / divisor
        out.append({"period_end": key[0], "period": key[1], "value": _rounded(float(value)),
                    "id": max(found[n][key]["id"] for n in ids), "span": _span(key[1])})
    return _one_length(out)


def newest_run(series: list[dict], periods: int) -> list[dict]:
    """The newest `periods` rows of a watch's series, newest first, as far as none is missing between them: a row
    joins the run only when it ends one period's length before the row after it (STEP_DAYS; a cumulative period comes
    once a year). Q3 and Q1 with no Q2 are a run of one. The newest row is always in it."""
    run = series[-1:]
    for r in reversed(series[:-1]):
        if len(run) >= periods:
            break
        if not _follows(r, run[-1]):
            break
        run.append(r)
    return run[:periods]


def _follows(earlier: dict, later: dict) -> bool:
    """Whether `later` ends one period's length after `earlier` (STEP_DAYS by `earlier`'s span; a cumulative period
    comes once a year): none is missing between them. The rule `newest_run` joins a run by."""
    low, high = STEP_DAYS.get(earlier["span"], STEP_DAYS["year"])
    gap = (date.fromisoformat(later["period_end"]) - date.fromisoformat(earlier["period_end"])).days
    return low <= gap <= high


def growth(series: list[dict], row: dict) -> tuple[float | None, str]:
    """`row`'s growth on the same period a year earlier, in PERCENT (5.9 is 5.9%; a yoy threshold is written the same
    way), with how it came out: against the row of `series` that carries the same label one year earlier (`Q3 FY2025`
    for `Q3 FY2026`) and ends within YEAR_AGO_DAYS of the same date a year before. It is worked once, as (value -
    base) x 100 / base, and rounded to PLACES decimal places, so that 115 on 100 is 15 and not 14.999999999999991.
    (None, `no_prior_year`) without such a row; (None, `prior_not_positive`) when its value is not above zero: growth
    from nothing, or from a negative figure, is not a number this states."""
    earlier = _year_earlier(series, row)
    if earlier is None:
        return None, "no_prior_year"
    return _growth_on(row["value"], earlier["value"])


def _growth_on(value: float, base: float) -> tuple[float | None, str]:
    if base <= 0:
        return None, "prior_not_positive"
    return _rounded((value - base) * PERCENT / base), "ok"


def _year_earlier(series: list[dict], row: dict) -> dict | None:
    """The row of `series` that `growth` pairs `row` with, or None."""
    wanted = _label_year_before(row["period"])
    target = _year_before(row["period_end"])
    near = [(abs((date.fromisoformat(r["period_end"]) - target).days), -r["id"], r) for r in series
            if r["period"] == wanted]
    near = [n for n in near if n[0] <= YEAR_AGO_DAYS]
    return min(near, key=lambda n: n[:2])[2] if near else None


def year_change(series: list[dict], row: dict) -> tuple[float | None, str]:
    """`row`'s value less the value of the period `growth` pairs it with (the same label a year earlier), in the
    measure's OWN unit, rounded once to PLACES places: on a percent measure, percentage points (80.5 then 79.0 is
    -1.5). The earlier value may be anything, zero and below included. (None, `no_prior_year`) without such a row."""
    earlier = _year_earlier(series, row)
    if earlier is None:
        return None, "no_prior_year"
    return _rounded(row["value"] - earlier["value"]), "ok"


_QUARTER = re.compile(r"Q([1-4]) FY([0-9]{4})")


def quarter_growth(series: list[dict], row: dict) -> tuple[float | None, str]:
    """`row`'s growth on the quarter just before, in PERCENT, worked as `growth` is: against the row of `series`
    labelled as the quarter before (`Q2 FY2026` for `Q3 FY2026`, `Q4 FY2025` for `Q1 FY2026`) that ends one quarter's
    length earlier (STEP_DAYS, the rule `newest_run` uses; of two, the later). Quarters only: a row of another length
    has no quarter before. (None, `no_prior_quarter`) without such a row, so a missing quarter breaks it; (None,
    `prior_not_positive`) when its value is not above zero."""
    form = _QUARTER.fullmatch(row["period"])
    if form is None:
        return None, "no_prior_quarter"
    n, year = int(form.group(1)), int(form.group(2))
    wanted = f"Q{n - 1} FY{year:04d}" if n > 1 else f"Q4 FY{year - 1:04d}"
    low, high = STEP_DAYS["quarter"]
    end = date.fromisoformat(row["period_end"])
    near = [r for r in series if r["period"] == wanted
            and low <= (end - date.fromisoformat(r["period_end"])).days <= high]
    if not near:
        return None, "no_prior_quarter"
    return _growth_on(row["value"], max(near, key=lambda r: (r["period_end"], r["id"]))["value"])


def on_basis(basis: str, series: list[dict], row: dict) -> tuple[float | None, str]:
    """`row` measured on `basis`, with how it came out: `level` its value; `yoy` `growth`; `qoq` `quarter_growth`;
    `yoy_change` `year_change`."""
    if basis == "level":
        return row["value"], "ok"
    return {"yoy": growth, "qoq": quarter_growth, "yoy_change": year_change}[basis](series, row)


def entry_series(ledger: Ledger, entry: dict) -> list[dict]:
    """The periods an entry is read over, oldest first: its measure's series (`measure_series`), on `qoq` its quarters
    only. The one series both a watch row (`_computed`) and its points (`watch_points`) are worked from."""
    series = measure_series(ledger, entry)
    if entry["basis"] == "qoq":
        series = [r for r in series if r["span"] == "quarter"]
    return series


def _computed(ledger: Ledger, entry: dict) -> dict:
    """What a watch or reason watch row publishes for one entry, beside the entry's own fields: {metric, label, unit,
    latest_period, latest_value, distance, beyond, counted, status} (see `watch_rows`)."""
    out = {"metric": entry["metric"], "label": measure_label(ledger, entry), "unit": measure_unit(ledger, entry),
           "latest_period": None, "latest_value": None, "distance": None, "beyond": None, "counted": 0}
    series = entry_series(ledger, entry)
    if not series:
        return out | {"status": "no_data"}

    def measure(r: dict) -> tuple[float | None, str]:
        return on_basis(entry["basis"], series, r)

    newest = series[-1]
    latest, how = measure(newest)
    if latest is None:
        return out | {"status": how, "latest_period": newest["period"]}
    meets = COMPARISONS[entry["comparison"]]
    measured = [v for v, _ in map(measure, newest_run(series, entry["quarters"])) if v is not None]
    beyond = sum(1 for v in measured if meets(v, entry["threshold"]))
    return out | {"status": "ok", "latest_period": newest["period"], "latest_value": latest,
                  "distance": _rounded(latest - entry["threshold"]), "beyond": beyond, "counted": len(measured)}


def watch_rows(ledger: Ledger) -> list[WatchRow]:
    """One row per watch entry, in the file's order (`position` from 1).

    `metric`, `label` and `unit` name the measure: the metric's id, label and unit, or for a combined entry its
    `expression`, `measure_label` and `measure_unit` (`percent` for a ratio). `latest_value` is the newest period's
    value (`level`, the measure's unit), its growth on the year-earlier period (`yoy`) or on the quarter before
    (`qoq`), in percent rounded once to PLACES places, or its change on the year-earlier period (`yoy_change`, the
    measure's unit, rounded likewise): the unit its `threshold` is in. That one number is what is published, what is
    compared and what `distance` (latest_value - threshold, rounded to PLACES places) is taken from, so a value
    exactly at its bar is past only a bar that includes it. `stated` is the entry's own, carried. The periods looked
    at are the unbroken run of the newest `quarters` periods of the measure's series (`measure_series`; quarters only
    on `qoq`; `newest_run`): `counted` is how many of them could be measured on the entry's basis, `beyond` how many
    of those meet `comparison` against the threshold. `status`: `ok`; `no_data` when the measure has no value in its
    unit (on `qoq`, no quarterly one); `no_prior_year` when the newest period has no row a year earlier (`yoy`,
    `yoy_change`); `no_prior_quarter` when it has no value for the quarter just before (`qoq`); `prior_not_positive`
    when that earlier value is not above zero (`yoy`, `qoq`). Outside `ok`, latest_value, distance and beyond are None
    and counted is 0 (only `latest_period` is given, when there is one)."""
    out: list[WatchRow] = []
    for position, w in enumerate(ledger.watch, start=1):
        c = _computed(ledger, w)
        out.append(WatchRow(ledger.symbol, position, w["falsifier"], c["metric"], c["label"], c["unit"], w["basis"],
                            w["comparison"], w["threshold"], w["quarters"], c["latest_period"], c["latest_value"],
                            c["distance"], c["beyond"], c["status"], ledger.confirmed, w["stated"], c["counted"],
                            ledger.status))
    return out


def reason_watch_rows(ledger: Ledger) -> list[ReasonWatchRow]:
    """One row per reason watch entry (his own bars, a version 2 list's `reason_watch`), in the file's order
    (`position` from 1), computed exactly as `watch_rows` computes a watch entry, with `reason` and `his_bar` (his
    words, carried as they are written) in place of `falsifier` and `stated`. Data only: nothing says a reason works
    or fails."""
    out: list[ReasonWatchRow] = []
    for position, w in enumerate(ledger.reasons, start=1):
        c = _computed(ledger, w)
        out.append(ReasonWatchRow(ledger.symbol, position, w["reason"], c["metric"], c["label"], c["unit"],
                                  w["basis"], w["comparison"], w["threshold"], w["quarters"], c["latest_period"],
                                  c["latest_value"], c["distance"], c["beyond"], c["status"], ledger.confirmed,
                                  w["his_bar"], c["counted"], ledger.status))
    return out


def watch_points(ledger: Ledger) -> list[WatchPoint]:
    """Every measured period of every watch entry (`kind` `falsifier`) and reason watch entry (`reason`), each list in
    the file's order (`position` from 1, the watch row's own), each entry's periods oldest first. An entry's periods
    are its series (`entry_series`, the one its watch row reads); each is measured by the same function its watch row
    uses (`on_basis`), so `value` is exactly the number the row compares, rounded as it rounds it, in the threshold's
    unit, and `meets` is that number against the threshold by the entry's comparison. A period that cannot be measured
    on the basis (no year-earlier row, no quarter just before, an earlier value not above zero on `yoy` / `qoq`) has
    no point; nor has a period a combined measure has no value for (`measure_series`). So when the watch row is `ok`
    its `latest_value` is the newest point's value, and of the points in its newest run (`newest_run`) `counted` is
    how many there are and `beyond` how many meet the bar. When the newest period cannot be measured, the row says so
    by its status, and the points stop at the newest period that could.

    Two flags keep a chart from contradicting its row. `follows`: the series period just before this one ends one
    period's length earlier (`_follows`, the rule `newest_run` uses) AND has a point; the first point never does, and
    a gap, or a period before that could not be measured, breaks it. `in_run`: the point is one of the periods its row
    counted: of the newest `quarters` run (`newest_run`) when the row is `ok` (its newest period measured); when the
    row is not `ok`, no point is. So the `in_run` points are exactly the row's `counted`, and those that meet are its
    `beyond`. Data only."""
    out: list[WatchPoint] = []
    for kind, entries in (("falsifier", ledger.watch), ("reason", ledger.reasons)):
        for position, entry in enumerate(entries, start=1):
            series = entry_series(ledger, entry)
            meets = COMPARISONS[entry["comparison"]]
            values = [on_basis(entry["basis"], series, r)[0] for r in series]
            run: set[tuple[str, str]] = set()
            if values and values[-1] is not None:          # the row is `ok`: it counted its newest run
                run = {(r["period_end"], r["period"]) for r in newest_run(series, entry["quarters"])}
            for i, (r, value) in enumerate(zip(series, values)):
                if value is None:
                    continue
                follows = i > 0 and values[i - 1] is not None and _follows(series[i - 1], r)
                out.append(WatchPoint(ledger.symbol, kind, position, r["period_end"], r["period"], value,
                                      meets(value, entry["threshold"]), ledger.confirmed, ledger.status, follows,
                                      (r["period_end"], r["period"]) in run))
    return out


# ---- the plan, the rivals and the outside reports, published (pure; migration 0064) --------------------------------

# A rival's period pairs with ours when it ends this near (52/53-week calendars), by its end day and never by its label.
MATCH_DAYS = YEAR_AGO_DAYS
SPAN_MONTHS = {"quarter": 3, "month": 1, "half": 6, "year": 12}    # a cumulative `<n>m` period is n months
OUTSIDE_FILE = "outside.csv"
OUTSIDE_COLUMNS = ("id", "topic", "outlet", "published", "claim", "value", "unit", "address", "opened")
OUTSIDE_AGE_DAYS = 400      # investing's page shows a report published this many days before today or later ...
OUTSIDE_PER_TOPIC = 3       # ... at most this many a topic, the newest first (investing `scripts/outside.py` `current`)
_ADDRESS = re.compile(r"https?://\S+")


def metric_rows(ledger: Ledger) -> list[LedgerMetricRow]:
    """Every metric of the list, in its order (`position` from 1), with the plan's `why` and `ties` ("" on a version 1
    list, and where the plan gives none)."""
    return [LedgerMetricRow(ledger.symbol, position, mid, m["label"], m["kind"], m["unit"],
                            ledger.plan.get("why", {}).get(mid, ""), ledger.plan.get("ties", {}).get(mid, ""),
                            m["retired"], ledger.confirmed, ledger.status, ledger.role)
            for position, (mid, m) in enumerate(ledger.metrics.items(), start=1)]


def peer_rows(ledger: Ledger) -> list[LedgerPeerRow]:
    """The list's `peers` entries as written (each at its place in the file), our lines' labels beside our ids."""
    return [LedgerPeerRow(ledger.symbol, p["position"], p["ticker"], p["kind"], "+".join(p["compare"]),
                          " + ".join(ledger.metrics[i]["label"] for i in p["compare"]), "+".join(p["lines"]),
                          p["note"], ledger.confirmed, ledger.status)
            for p in ledger.plan.get("peers", ())]


def topic_rows(ledger: Ledger) -> list[OutsideTopicRow]:
    """The list's `outside` topics as written."""
    return [OutsideTopicRow(ledger.symbol, t["position"], t["topic"], t["question"], ledger.confirmed, ledger.status)
            for t in ledger.plan.get("outside", ())]


def _months(span: str) -> int:
    return SPAN_MONTHS[span] if span in SPAN_MONTHS else int(span[:-1])


def _side(ledger: Ledger | None, ids: tuple[str, ...]) -> dict:
    """One company's side of a comparison: the named ids summed per period, as {label, unit, span, periods, series,
    fault}. Its rows are its current ones with a value in their metric's unit, of one length of period (its quarters
    when any id has one, else its months, else the length of its newest row: `watch_series`'s rule); `periods` maps
    each (period end, label) any id has a row for to {period_end, period, value, exact, id, span}, or to None when an
    id has no row for it (a missing part is no value, never a part of a sum). `exact` is the sum worked exactly on the
    figures as written, `value` that rounded once to PLACES places. `series` is the periods with a value, oldest
    first, for growth. `fault` (None when there is none): `no_rival` (no list: `ledger` None), `line_unknown` (an id
    that is not a metric of the list), `unit_mismatch` (the ids are not of one unit), `not_summable` (more than one
    percent measure); with one, no period has a value."""
    out = {"label": " + ".join(ids), "unit": "", "span": None, "periods": {}, "series": [], "fault": None}
    if ledger is None:
        return out | {"fault": "no_rival"}
    known = [each for each in ids if each in ledger.metrics]
    units = list(dict.fromkeys(ledger.metrics[each]["unit"] for each in known))
    out["label"] = " + ".join(ledger.metrics[each]["label"] if each in ledger.metrics else each for each in ids)
    out["unit"] = units[0] if len(units) == 1 else ""
    if len(known) < len(ids):
        out["fault"] = "line_unknown"
    elif len(units) > 1:
        out["fault"] = "unit_mismatch"
    elif out["unit"] == RATIO_UNIT and len(ids) > 1:
        out["fault"] = "not_summable"
    rows = [dict(r, span=_span(r["period"])) for r in current(ledger.rows)
            if r["metric"] in known and r["value"] is not None and _in_metric_unit(ledger, r)]
    if not rows:
        return out
    spans = {r["span"] for r in rows}
    span = next((each for each in ("quarter", "month") if each in spans),
                max(rows, key=lambda r: (r["period_end"], r["id"]))["span"])
    found: dict[str, dict[tuple[str, str], dict]] = {each: {} for each in known}
    for r in rows:
        key = (r["period_end"], r["period"])
        if r["span"] == span and (key not in found[r["metric"]] or r["id"] > found[r["metric"]][key]["id"]):
            found[r["metric"]][key] = r
    periods: dict[tuple[str, str], dict | None] = {}
    for key in sorted({key for mine in found.values() for key in mine}):
        if out["fault"] is not None or not all(key in found[each] for each in ids):
            periods[key] = None
            continue
        exact = sum((Fraction(repr(found[each][key]["value"])) for each in ids), Fraction(0))
        periods[key] = {"period_end": key[0], "period": key[1], "value": _rounded(float(exact)), "exact": exact,
                        "id": max(found[each][key]["id"] for each in ids), "span": span}
    return out | {"span": span, "periods": periods, "series": [p for p in periods.values() if p is not None]}


def _pairs(ours: dict, theirs: dict) -> list[tuple[tuple[str, str] | None, tuple[str, str] | None]]:
    """Our periods each with the rival's that ends within MATCH_DAYS of it (the nearest; of two as near, the later),
    of the same length of period, each of theirs used once; then the rival's periods none of ours took, alone. By
    period end: a rival on another fiscal calendar is matched by the day its period ends, never by its label."""
    span = ours["span"] or theirs["span"]
    left = [k for k in theirs["periods"] if theirs["span"] == span]
    out: list[tuple[tuple[str, str] | None, tuple[str, str] | None]] = []
    for key in ours["periods"]:
        end = date.fromisoformat(key[0])
        near = sorted((abs((date.fromisoformat(k[0]) - end).days), k) for k in left)
        near = [n for n in near if n[0] <= MATCH_DAYS]
        if near:
            best = min(n[0] for n in near)
            match = max(k for gap, k in near if gap == best)
            left.remove(match)
            out.append((key, match))
        else:
            out.append((key, None))
    out.extend((None, k) for k in left)
    return sorted(out, key=lambda pair: (pair[0] or pair[1])[0])


def _span_fault(ours: dict, theirs: dict) -> str | None:
    """`span_mismatch` when both sides have periods and of different lengths (a rival reporting by half against our
    quarters); else None."""
    return "span_mismatch" if ours["span"] and theirs["span"] and ours["span"] != theirs["span"] else None


def _side_growth(side: dict, point: dict | None, basis: str) -> tuple[float | None, str]:
    """A side's own reading on the year before, in its own unit: `yoy` its growth in PERCENT (`growth`), `yoy_change`
    its change (`year_change`, on a margin: percentage points). (None, `no_value`) when the side has no value then."""
    if point is None:
        return None, "no_value"
    return (growth if basis == "yoy" else year_change)(side["series"], point)


def comparison_rows(ledger: Ledger, rivals: dict[str, Ledger],
                    rates: dict[str, list[tuple[str, float]]]) -> list[PeerComparisonRow]:
    """One row per period of each `peers` entry of an active tracked list (an archived or rival list compares nothing):
    ours the entry's `compare` ids summed, theirs its `lines` summed in the rival's own list (`rivals`, by symbol;
    none there is `no_rival`), periods paired by `_pairs`. Each value is the company's own, in its own unit, rounded
    once to PLACES places. Each side's growth on a year earlier is its own, in its own currency (`growth_basis` `yoy`,
    in percent; on a `margin` entry `yoy_change`, in points).

    A `share` entry works the share among the named companies only: 100 x ours / (ours + theirs in our unit), theirs
    turned at the period's average rate (`currency.period_rate` over the `currency.window` of our period's months) and
    from its unit's scale to ours, exactly, and rounded once. `fx_series`, `fx_rate` (units of our currency for one
    of theirs, rounded to currency.FX_PLACES places) and `fx_days` say the rate; none is needed when both report in one
    currency. `status`, the first that holds: the side's fault (`no_rival`, `line_unknown`, `unit_mismatch`,
    `not_summable`); `span_mismatch` (the rival's lines come by another length of period than ours, its halves
    against our quarters: `_pairs` pairs none, so each of our periods is listed alone); `part_missing` (either side
    has no value this period); then for a share `unit_unknown` (either
    unit is not money, `currency.money_unit`), `unknown_currency`, `no_rate`, `not_positive` (a value below zero, or
    nothing to share), else `ok`; for growth our growth's status, then theirs, else `ok`; for a margin `ok`."""
    if ledger.role != "tracked" or ledger.status != "active":
        return []
    out: list[PeerComparisonRow] = []
    for entry in ledger.plan.get("peers", ()):
        ours, theirs = _side(ledger, entry["compare"]), _side(rivals.get(entry["ticker"]), entry["lines"])
        basis = "yoy_change" if entry["kind"] == "margin" else "yoy"
        for mine, other in _pairs(ours, theirs):
            p = ours["periods"].get(mine) if mine else None
            q = theirs["periods"].get(other) if other else None
            own_growth = _side_growth(ours, p, basis)
            peer_growth = _side_growth(theirs, q, basis)
            fx_series = fx_rate = converted = share = None
            fx_days = 0
            status = ours["fault"] or theirs["fault"] or _span_fault(ours, theirs) or \
                ("part_missing" if p is None or q is None else None)
            if status is None and entry["kind"] == "share":
                o, t = currency.money_unit(ours["unit"]), currency.money_unit(theirs["unit"])
                if o is None or t is None:
                    status = "unit_unknown"
                else:
                    rate, fx_days, fx_series, how = currency.period_rate(t[0], o[0], p["period_end"],
                                                                         _months(ours["span"]), rates)
                    if how != "ok":
                        status = how
                    else:
                        if fx_series is not None:
                            fx_rate = round(float(rate), currency.FX_PLACES) + 0.0
                        theirs_ours = q["exact"] * rate * t[1] / o[1]
                        if p["exact"] < 0 or theirs_ours < 0 or p["exact"] + theirs_ours <= 0:
                            status = "not_positive"
                        else:
                            converted = _rounded(float(theirs_ours))
                            share = _rounded(float(p["exact"] * PERCENT / (p["exact"] + theirs_ours)))
                            status = "ok"
            elif status is None and entry["kind"] == "growth":
                status = next((how for _, how in (own_growth, peer_growth) if how != "ok"), "ok")
            elif status is None:
                status = "ok"
            out.append(PeerComparisonRow(
                ledger.symbol, entry["ticker"], entry["position"], entry["kind"],
                mine[0] if mine else other[0], mine[1] if mine else other[1],
                other[0] if other else None, other[1] if other else None,
                "+".join(entry["compare"]), ours["label"], p["value"] if p else None, ours["unit"],
                "+".join(entry["lines"]), theirs["label"], q["value"] if q else None, theirs["unit"],
                fx_series, fx_rate, fx_days, converted, share, basis, own_growth[0], own_growth[1], peer_growth[0],
                peer_growth[1], entry["note"], status, ledger.confirmed, ledger.status))
    return out


def _is_plain(cell: str) -> bool:
    return bool(_NUMBER.fullmatch(cell)) and math.isfinite(float(cell))


def read_outside(path: Path) -> tuple[list[dict], list[str]]:
    """The rows of a `tracking/<T>/outside.csv` as written, in file order, and a problem for each line left out
    (`outside.csv line N: ...`, never what it holds). Read by investing's contract (`scripts/outside.py`), never more
    strictly: the header names the nine OUTSIDE_COLUMNS, each once, in any order; a row has a whole-number `id` from 1
    no earlier row has, a `topic` id, an `outlet` and a `claim`, a `published` and an `opened` day written
    YYYY-MM-DD, an http(s) `address`, and `value` a plain number or empty, with `unit` given exactly when it is. A UTF-8
    BOM, CRLF line ends and blank lines read. A file that cannot be read at all is one problem and no rows."""
    text, why = _text(path)
    if text is None:
        return [], [f"{OUTSIDE_FILE}: {why}"]
    reader = csv.reader(io.StringIO(text, newline=""))
    rows: list[dict] = []
    problems: list[str] = []
    seen: set[int] = set()
    header: list[str] | None = None
    while True:
        n = reader.line_num + 1
        try:
            cells = next(reader, None)
        except csv.Error:
            problems.append(f"{OUTSIDE_FILE} line {n}: not CSV; nothing after it was read")
            break
        if cells is None:
            break
        if not cells or all(not c.strip() for c in cells):
            continue
        if header is None:
            header = [c.strip() for c in cells]
            if any(header.count(name) != 1 for name in OUTSIDE_COLUMNS):
                return [], [f"{OUTSIDE_FILE} line {n}: the header must name the nine columns"]
            continue
        if len(cells) != len(header):
            problems.append(f"{OUTSIDE_FILE} line {n}: must have {len(header)} fields")
            continue
        c = {k: v.strip() for k, v in zip(header, cells)}
        faults = []
        row_id = _row_id(c["id"])
        if row_id < 1 or row_id in seen:
            faults.append("id must be a whole number from 1 that no earlier row has")
        if not _ID.fullmatch(c["topic"]):
            faults.append("topic must be 1 to 40 of a-z, 0-9 and _")
        faults.extend(f"{name} is empty" for name in ("outlet", "claim") if not c[name])
        faults.extend(f"{name} must be a date written YYYY-MM-DD" for name in ("published", "opened")
                      if not _is_date(c[name]))
        if c["value"] and not _is_plain(c["value"]):
            faults.append("value must be a plain number or empty")
        if bool(c["value"]) != bool(c["unit"]):
            faults.append("value and unit must be given together or both left empty")
        if not _ADDRESS.fullmatch(c["address"]):
            faults.append("address must be an http(s) address")
        if faults:
            problems.append(f"{OUTSIDE_FILE} line {n}: " + "; ".join(faults))
            continue
        seen.add(row_id)
        rows.append({k: c[k] for k in OUTSIDE_COLUMNS} | {"id": row_id})
    if header is None:
        return [], [f"{OUTSIDE_FILE} line 1: the header must name the nine columns"]
    return rows, problems


def outside_rows(symbol: str, rows: list[dict], today: str) -> list[OutsideReportRow]:
    """The rows of `read_outside` as `outside_reports_raw` keeps them, as written; `shown` by investing's page rule
    (`scripts/outside.py` `current`): published OUTSIDE_AGE_DAYS before `today` or later, the newest OUTSIDE_PER_TOPIC
    of each topic (by published day, then id). Nothing here checks a claim: an outside report is a lead, labelled."""
    cutoff = (date.fromisoformat(today) - timedelta(days=OUTSIDE_AGE_DAYS)).isoformat()
    shown: set[int] = set()
    for topic in {r["topic"] for r in rows}:
        mine = sorted((r for r in rows if r["topic"] == topic and r["published"] >= cutoff),
                      key=lambda r: (r["published"], r["id"]), reverse=True)
        shown.update(r["id"] for r in mine[:OUTSIDE_PER_TOPIC])
    return [OutsideReportRow(symbol, r["id"], r["topic"], r["outlet"], r["published"], r["claim"],
                             float(r["value"]) if r["value"] else None, r["unit"], r["address"], r["opened"],
                             r["id"] in shown)
            for r in rows]


def folders(tracking: Path) -> dict[str, list[Path]]:
    """The ledger folders under `tracking` by symbol: each folder named by a ticker (`symbols.ticker_stem`: upper
    case, canonicalised, so `BRK-B` is BRK.B). Any other entry is no name's and is passed over: a file, a lower-case
    or stray folder (`aapl-old`, `KO-close`). Two folders that spell one symbol are both listed under it."""
    out: dict[str, list[Path]] = {}
    for entry in sorted(tracking.iterdir(), key=lambda p: p.name):
        symbol = ticker_stem(entry.name)
        if symbol is not None and entry.is_dir():
            out.setdefault(symbol, []).append(entry)
    return out


@dataclass(frozen=True)
class Published:
    """What one build publishes, table by table (`Store.replace_company_figures`), and `waiting`: the symbols with a
    folder that was not read because his call on them is owed (a rival folder published because a list names it is
    not one of them)."""
    figures: list[FigureRow]
    watch: list[WatchRow]
    problems: list[tuple[str, str]]
    reasons: list[ReasonWatchRow]
    points: list[WatchPoint]
    metrics: list[LedgerMetricRow]
    peers: list[LedgerPeerRow]
    topics: list[OutsideTopicRow]
    comparisons: list[PeerComparisonRow]
    outside: list[OutsideReportRow]
    waiting: list[str]


def _rival_problems(ledger: Ledger, entry: dict, published: dict[str, Ledger], missing: dict[str, str]) -> list[str]:
    """What keeps one `peers` entry of an active tracked list from comparing, said (a status alone would leave it
    silent): its rival is not there (`missing`'s reason), a line it names is not a metric of the rival's list, is
    guidance (a range given, never a value), or on a `margin` entry is not in percent; or the rival's lines come by
    another length of period than ours."""
    at = f"{METRICS_FILE}: peers[{entry['position'] - 1}]"
    rival = published.get(entry["ticker"])
    if entry["ticker"] in missing:
        return [f"{at}: {missing[entry['ticker']]}"]
    if rival is None:
        return []
    said = []
    for i in entry["lines"]:
        metric = rival.metrics.get(i)
        if metric is None:
            said.append(f"{at}.lines: {i} is not a metric of {entry['ticker']}'s list")
        elif metric["kind"] == "guidance":
            said.append(f"{at}.lines: {i} is guidance in {entry['ticker']}'s list, a range given, never compared")
        elif entry["kind"] == "margin" and metric["unit"] != RATIO_UNIT:
            said.append(f"{at}.lines: {i} is not a percent measure, and a margin entry compares percentages")
    if said:
        return said
    ours, theirs = _side(ledger, entry["compare"]), _side(rival, entry["lines"])
    if _span_fault(ours, theirs):
        said.append(f"{at}: {entry['ticker']}'s lines come by {theirs['span']}, ours by {ours['span']}: "
                    "no period is compared")
    return said


def build(tracking: Path, *, past_call: Callable[[str], bool] | None = None,
          rates: dict[str, list[tuple[str, float]]] | None = None, today: str | None = None) -> Published:
    """Every ledger under `tracking` (`folders`) that is published: its figures, its watch rows, its reason watch rows
    and the points of both (`watch_points`), its metrics with the plan's `why` (`metric_rows`), its `peers` and
    `outside` topics as written, its comparisons with its rivals (`comparison_rows`, at `rates`: by FRED series id,
    (date, value) oldest first) and its `outside.csv` rows (`outside_rows`, shown as of `today`, the New York day now
    when not given); and per symbol with a problem one (symbol, problem).

    Which folders publish. A folder holding neither file is passed over, and so is every folder of a symbol
    `past_call` says is not past his call (None: every symbol is): it is not read, so it publishes nothing and has no
    problem. A rival's folder (`role: peer`) publishes only while an active tracked list that publishes names it in
    `peers`, whether or not its name is past his call: a rival's filed figures are public facts, not his research, and
    its list holds nothing else (investing keeps a rival list's watches empty). A rival folder nobody names publishes
    nothing, and a name not past his call whose list is not a rival's stays shut even when a list names it.
    A rival folder published only because a list names it (its name not past his call) publishes its figures and the
    metric definitions that label them, and nothing else: no watch, no `why` or `ties`, no `peers`, no topic and none
    of its own outside.csv; its only problem can be a row in another unit.
    A folder that cannot be read publishes nothing and its problem says why (a metric list that is not a JSON object
    included); two folders for one symbol are that symbol's problem. A ledger that reads publishes, and its problem,
    when it has one, names the rows in another unit than their metric's (`unit_problems`), what of its plan could not
    be read (`read_plan`), each of its rivals that is not there to compare with or lacks a line it names, and the
    lines of its `outside.csv` left out (`_rival_problems` says the rival's). A problem names at most
    MAX_PROBLEMS_SAID faults and counts the rest."""
    rates = rates or {}
    today = today or his_call.new_york_day(datetime.now(timezone.utc))
    found = folders(tracking)
    read: dict[str, Ledger] = {}
    shut: list[str] = []
    faults: dict[str, list[str]] = {}
    for symbol in sorted(found):
        if past_call is not None and not past_call(symbol):
            shut.append(symbol)
            continue
        if len(found[symbol]) > 1:
            faults[symbol] = ["more than one folder for this symbol"]
            continue
        ledger, problems = read_ledger(found[symbol][0], symbol)
        if ledger is not None:
            read[symbol] = ledger
        elif problems:
            faults[symbol] = problems

    naming = [ledger for ledger in read.values() if ledger.role == "tracked" and ledger.status == "active"]
    named = {p["ticker"] for ledger in naming for p in ledger.plan["peers"]}
    rivals = dict(read)
    missing: dict[str, str] = {}             # a named rival that cannot be compared with, and why
    for symbol in sorted(named - set(read)):
        if symbol not in found:
            missing[symbol] = f"{symbol} has no folder under tracking"
        elif len(found[symbol]) > 1:
            missing[symbol] = f"{symbol} has more than one folder"
        elif symbol not in shut:
            missing[symbol] = f"{symbol}'s folder cannot be read"
        else:
            ledger, _ = read_ledger(found[symbol][0], symbol)
            if ledger is None:
                missing[symbol] = f"{symbol}'s folder cannot be read"
            elif ledger.role != "peer":
                missing[symbol] = f"{symbol}'s list is not a rival's (role peer), and its name is not past his call"
            else:
                rivals[symbol] = ledger
    published = {symbol: ledger for symbol, ledger in rivals.items() if ledger.role != "peer" or symbol in named}

    out = Published([], [], [], [], [], [], [], [], [], [], [s for s in shut if s not in published])
    for symbol in sorted(published):
        ledger = published[symbol]
        out.figures.extend(figure_rows(ledger))
        if symbol not in read:
            # admitted only because a list names it, its name not past his call: its filed figures and the metric
            # definitions that label them, nothing else (no watch, no `why` or `ties`, no topic, no outside.csv)
            out.metrics.extend(replace(m, why="", ties="") for m in metric_rows(ledger))
            if said := unit_problems(ledger):
                faults[symbol] = said
            continue
        out.watch.extend(watch_rows(ledger))
        out.reasons.extend(reason_watch_rows(ledger))
        out.points.extend(watch_points(ledger))
        out.metrics.extend(metric_rows(ledger))
        out.peers.extend(peer_rows(ledger))
        out.topics.extend(topic_rows(ledger))
        out.comparisons.extend(comparison_rows(ledger, published, rates))
        said = unit_problems(ledger) + [f"{METRICS_FILE}: {f}" for f in ledger.plan_faults]
        if ledger.role == "tracked" and ledger.status == "active":
            for p in ledger.plan["peers"]:
                said.extend(_rival_problems(ledger, p, published, missing))
        path = found[symbol][0] / OUTSIDE_FILE
        if path.is_file():
            rows, problems = read_outside(path)
            out.outside.extend(outside_rows(symbol, rows, today))
            said.extend(problems)
        if said:
            faults[symbol] = said
    for symbol in sorted(faults):
        said = faults[symbol][:MAX_PROBLEMS_SAID]
        more = len(faults[symbol]) - len(said)
        out.problems.append((symbol, "; ".join(said) + (f"; and {more} more" if more else "")))
    return out


# ---- the run ----------------------------------------------------------------------------------------------------

def tracking_dir(cfg: Config) -> Path | None:
    """Where the ledgers are: `<investing content_dir>/tracking`; None without a content folder."""
    return cfg.investing_dir / TRACKING if cfg.investing_dir is not None else None


def run(store: Store, cfg: Config, *, now: datetime | None = None) -> FiguresReport:
    """Rebuild company_figures_raw, falsifier_watch_raw, reason_watch_raw, watch_points_raw, ledger_problems_raw,
    ledger_metrics_raw, ledger_peers_raw, ledger_outside_topics_raw, peer_comparison_raw and outside_reports_raw from
    the tracking folder, in one transaction (rows already right are not rewritten; what a folder no longer gives is
    deleted). With no tracking folder nothing is published: the ten are made empty, and that is not an error.

    Only a name past his call on the New York day of `now` (the clock when not given) is read (`his_call.read_gate`,
    decision D8), and a rival's folder a published list names (`build`): the tables hold what the gate lets through
    this run, and `waiting` counts the symbols with a folder that it did not. A rival's figures are turned into the
    naming company's currency at FRED's rates as the macro step stored them (`currency.FX_SERIES`)."""
    folder = tracking_dir(cfg)
    if folder is None or not folder.is_dir():
        store.replace_company_figures([], [], [], [], [], metrics=[], peers=[], topics=[], comparisons=[], outside=[])
        return FiguresReport(0, 0, 0, "no tracking folder")
    gate = his_call.read_gate(store, cfg)
    today = his_call.new_york_day(now or datetime.now(timezone.utc))
    rates = {series: store.macro_series(series) for series in currency.FX_SERIES}
    got = build(folder, past_call=lambda symbol: gate.past(symbol, today), rates=rates, today=today)
    store.replace_company_figures(got.figures, got.watch, got.problems, got.reasons, got.points, metrics=got.metrics,
                                  peers=got.peers, topics=got.topics, comparisons=got.comparisons,
                                  outside=got.outside)
    return FiguresReport(len(got.figures), len(got.watch), len(got.problems), None, len(got.waiting),
                         len(got.reasons), len(got.comparisons))

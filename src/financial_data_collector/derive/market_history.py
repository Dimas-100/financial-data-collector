"""The long history of the S&P 500, measured: the statistics the `history_*` views and `market_today` serve
(migration 0048). Every function but the last is pure: it takes plain lists and returns the rows of one `_raw` table
as tuples in that table's column order (`store.HISTORY_TABLES`), every fraction rounded to six places, so a second
run over the same closes builds the same rows and the store rewrites none. `rebuild`, at the bottom, is the one
that reads the store and the two seed files and writes the nine tables.

`closes` is always an index's daily closes, `(date, close)` ascending, one per session: the price index as traded,
no dividends, so the basis of every row measured on them is `price`. The fetch starts 1927-12-30, the index's
first close, and a statistic's first case is 1950's: the closes before 1950 give it a prior year-end and are what a
record is measured against, and nothing else. `shiller` is Robert Shiller's monthly file (`ShillerMonth`,
ascending, from 1871-01), the only source with dividends and CPI: the holding periods of a year and longer.

What each statistic measures:

- **A close "on day X"** is the last close on or before X (`close_on_or_before`): the exchange was closed on
  election days until 1984, and a month's last day can be a weekend.
- **A window that is not over is no case.** A calendar year counts through `last_full_year`, a month through
  `last_full_month`, and a window that ends on a day (3 months after a vote, a year after a low) only once a close
  on or after that day exists. Nothing is measured to "the newest close so far".
- **A statistic with no case is no row.** `stat_row` itself can make the empty row; the builders here leave it out.
- **`span_start` / `span_end`** are the first and last close a row used: the oldest window's start and the newest
  window's end. A calendar year's start is the prior year's last close, so 1950's is in December 1949. A row
  measured on Shiller's months has months there ("1871-01").
- **Labels** (`best_from` / `worst_from`) are the year a window began in: a calendar year or a month by its own
  year, November to April and the year-end stretch by the year they start in. A window measured from every day or
  month is labelled by the day ("2020-03-23") or the month ("1929-09") it starts on, and one day's return by that
  day ("1987-10-19").
- **`n_independent`** is n_windows where each case is one event. Where a window starts on every day or month the
  windows share most of their days, and it is the greedy count (`independent`): the starts walked oldest first, one
  counted when it is at least the window's length after the last one counted.
- **A record** is a close strictly above every close before it in `closes` (`record_days`); the high a fall is
  measured from is the highest close so far. Both are measured over every close given, those before 1950
  included: the high of 1929 was not passed until 1954, so no close of 1950 to 1954 under it is a record or the
  peak of a fall. Only what is dated 1950-01-03 or later is reported: a record day, a fall by its peak, a window
  by its start.

The election cycle (`cycle_stats`, tab `cycle`): the four years of the cycle by `year % 4`, each year's last close
over the prior year's (horizon `cal_year`); `after_vote`, the close on each midterm vote day to the close 3, 6 and 12
months later to the day; `midterm_low`, the midterm year's lowest close to the close one year after it. The vote day
is computed (`vote_day`), never fetched.

The midterm year's path (`midterm_path`): each midterm year's return by session against the prior year's last close,
then per session the median and the middle half across those years. The year in progress is never one of the cases:
it is the line drawn over them (`this_year`).

The seasons (`season_stats`, tab `season`): each calendar month (its last close over the prior month's, horizon
`1M`); the two halves, `nov_apr` and `may_oct`, between the last closes of October and April (horizon `6M`); and
`year_end`, the close before December's last five sessions to January's second close (horizon `7D`: seven sessions).

Falls from a record (`drawdowns`, then `drawdown_paths` and `drawdown_odds`): an episode starts at a close at the
highest close so far that the next close is below, and ends at the first close at or above it; it is kept when its
lowest close is 10% or more under the peak and the peak is in 1950 or later. Days are sessions. A fall still going
has no recovery: it is listed, its path runs to the newest close, and it is in neither count of the odds, since
where it ends is not known.

After a record (`forward_stats`, tab `highs`): the close 21, 63 and 252 sessions on (horizons `1M`, `3M`, `12M`)
over the close of each session from 1950, for the sessions that closed at a record (slice `record`) and for every
session (slice `all`).

Holding periods (`holding_stats`, tab `holding`, slice `all`): horizon `1D`, each session of 1950 and later over
the close before it (basis `price`); horizons `1Y`, `5Y`, `10Y` and `20Y` from every month of
`total_return_index`, Shiller's price with each month's dividend put back, before inflation (basis `total_return`)
and after (`real_total_return`). The figures of a year and longer are a year's rate (annualised), a day's is the
day's return.

Valuation (`cape_cases`, then `cape_returns` and `cape_fifths`): a case is a month that has a CAPE (Shiller's price
over ten years of real earnings) and ten years of `total_return_index` after it, with the annualised real total
return of those ten years (basis `real_total_return`). `cape_returns` lists the cases one by one, the points of a
scatter; `cape_fifths` puts them in fifths by CAPE. The four boundaries between the fifths are the 20th, 40th, 60th
and 80th percentile of the cases' CAPE; a CAPE on a boundary is in the lower fifth (`cape_fifth_of`). A fifth's
`span_start` / `span_end` are the first and the last of its own case months: the months the CAPE is read on, where
a `history_stats_raw` row's span runs to its newest window's end.

Rates and recessions (`rate_events`: the `history_events_raw` rows, and tab `rates` of the statistics). `macro` is
FRED's series by id, each `(obs_date, value)` ascending, a monthly one dated the first of its month:

- **A Fed turn** is a row of `seeds/fed_turns.csv` and nothing else: the first cut after at least two hikes with no
  cut between (`first_cut`), or the first hike after at least two cuts (`first_hike`), each with its source. The
  event has the close on or before its date to the close 3, 6 and 12 months later to the day, once that day has
  come; the statistics are slices `first_cut` and `first_hike`, horizons `3M`, `6M`, `12M`, labels the turn's date.
  A turn before 1950-01-03 is not listed.
- **An inversion** is a month whose 10-year yield (`GS10`) is under the 3-month bill's (`TB3MS`). An episode starts
  on the first inverted month after at least twelve months that were not (`inversion_starts`), so two inverted
  stretches less than twelve months apart are one episode. Its event is dated the first of that month, with the
  months to the first recession that began in it or within the 36 months after (None with none), and the index
  from the inversion month's last close to the last close of the month that recession began in.
- **A recession** is a run of months FRED's `USREC` marks 1 (`recession_runs`), listed when it began in 1950 or
  later, from the first day of its first month (`event_date`) to the last day of its last (`end_date`). `peak_date`
  is the highest close from twelve months before its first month to the end of that first month: the index is
  often above its old high again before a recession ends (1980, 1991), and a rebound inside it is no peak.
  `low_date` is the lowest close from that peak to twelve months after its end; `depth` the low over the peak less
  one; `low_before_end` 1 when the low came on or before `end_date`, else 0, and None until those twelve months
  are over. One still going has no `end_date`: its low is the lowest so far.

Today (`today_row`): where the index stands at its newest close, the one row of `market_today_raw`.

Data only: no wording, no verdict.
"""
from __future__ import annotations

import calendar
import csv
import math
import statistics
from bisect import bisect_left, bisect_right
from datetime import date
from pathlib import Path
from typing import Iterator

from .. import migrate as _migrate
from ..collectors.market_history import INDEX
from ..models import ShillerMonth
from ..store import HISTORY_TABLES, Store

Close = tuple[str, float]            # (date, close)
Window = tuple[str, Close, Close]    # (label, the close it starts from, the close it ends on)

FIRST_YEAR = 1950                    # the daily statistics begin with 1950's cases
FIRST_SESSION = "1950-01-03"         # the first session of 1950: no fall peaks and no daily window starts before it
PLACES = 6                           # every fraction a row carries
PRICE = "price"                      # the basis of everything measured on the daily closes
TOTAL_RETURN = "total_return"        # Shiller's monthly price with dividends put back, before inflation
REAL_TOTAL_RETURN = "real_total_return"                                # the same after CPI

CYCLE = ("election", "post_election", "midterm", "pre_election")       # by year % 4
CYCLE_SLICES = ("post_election", "midterm", "pre_election", "election")  # the order a cycle runs in
AFTER_VOTE = (("3M", 3), ("6M", 6), ("12M", 12))                       # horizon, months after a midterm vote
YEAR_END_DECEMBER = 5                # the year-end stretch: December's last five sessions ...
YEAR_END_JANUARY = 2                 # ... and January's first two
MIN_DEPTH = -0.10                    # a fall is listed from 10% under its peak
DRAWDOWN_ODDS = ((-0.10, -0.20), (-0.10, -0.30), (-0.10, -0.40), (-0.20, -0.30), (-0.20, -0.40))  # reached, went on to
PATH_CAP = 1000                      # a fall's path: no more than this many sessions after its peak
FORWARD = (("1M", 21), ("3M", 63), ("12M", 252))                       # horizon, sessions after a close
HOLDING = (("1Y", 1), ("5Y", 5), ("10Y", 10), ("20Y", 20))             # horizon, years held
CAPE_YEARS = 10                      # a CAPE is set against the ten years after it
FIFTH_SHARES = (0.2, 0.4, 0.6, 0.8)  # where one fifth of the CAPE readings ends and the next begins
TURN_KINDS = ("first_cut", "first_hike")                               # the kinds seeds/fed_turns.csv may name
AFTER_TURN = AFTER_VOTE              # the same three horizons after a Fed turn
QUIET_MONTHS = 12                    # months not inverted before an inverted month starts a new episode
RECESSION_WITHIN = 36                # an inversion is set against a recession that began within this many months
AROUND_RECESSION = 12                # months before a recession's first month (its peak) and after its end (its low)
SESSIONS_52W = 252                   # the 52 weeks of market_today: this many sessions, the newest one of them
PERIOD_END_DAYS = 7                  # a month is stored to its end when its last close is this near its last day
MACRO = ("GS10", "TB3MS", "USREC", "T10Y3M", "DFEDTARU", "DFEDTARL")   # the FRED series rebuild reads
EVENT_COLUMNS = HISTORY_TABLES["history_events_raw"][0]
TODAY_COLUMNS = HISTORY_TABLES["market_today_raw"][0]


def _r(value: float | None) -> float | None:
    """The fraction to six places (None stays None). A negative zero is written as zero, so a row compares equal to
    its stored copy."""
    return None if value is None else round(value, PLACES) + 0.0


def close_on_or_before(closes: list[Close], day: str) -> Close | None:
    """The last of `closes` dated on or before `day` (an ISO date), or None when the first is after it. What every
    "close on day X" means: a holiday, a weekend or a closed exchange takes the close before it."""
    at = bisect_right(closes, (day, math.inf))
    return closes[at - 1] if at else None


def add_months(day: date, months: int) -> date:
    """The same day of the month `months` later, or that month's last day when it has no such day."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def percentile(values: list[float], share: float) -> float | None:
    """The value `share` of the way (0 to 1) through `values` in order, by linear interpolation between the two
    closest ranks; None with no value."""
    ordered = sorted(values)
    if not ordered:
        return None
    at = (len(ordered) - 1) * share
    low = math.floor(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def vote_day(year: int) -> date:
    """Election day of `year`: the first Tuesday after the first Monday in November (the 2nd to the 8th)."""
    first = date(year, 11, 1)
    return date(year, 11, 1 + (-first.weekday()) % 7 + 1)


def cycle_year(year: int) -> str:
    """Where `year` stands in the four-year presidential cycle: election, post_election, midterm or pre_election."""
    return CYCLE[year % 4]


def stat_row(tab: str, slice_: str, horizon: str, basis: str, values: list[tuple[str, float]], *,
             n_independent: int | None = None, span: tuple[str, str]) -> tuple:
    """One `history_stats_raw` row, in the table's column order, of `values`: a window's label (what it began at)
    and its return. `n_windows` is how many there are and `n_up` how many rose; the median, the mean, the best and
    the worst with their labels (the oldest of equals), and `share_down`, the share of the windows that ended
    lower, are None with no window. A window that ended where it began neither rose nor fell: it is in n_windows
    alone. `n_independent` is the caller's count of windows that do not overlap, and n_windows when it gives none
    (one case per event). `span` is the first and last day of the data measured."""
    n = len(values)
    n_up = sum(1 for _, ret in values if ret > 0)
    n_down = sum(1 for _, ret in values if ret < 0)
    if n:
        returns = [ret for _, ret in values]
        best = max(values, key=lambda v: v[1])
        worst = min(values, key=lambda v: v[1])
        figures = (_r(statistics.median(returns)), _r(statistics.fmean(returns)), _r(best[1]), best[0],
                   _r(worst[1]), worst[0], _r(n_down / n))
    else:
        figures = (None,) * 7
    return (tab, slice_, horizon, basis, n, n if n_independent is None else n_independent, n_up, *figures,
            span[0], span[1])


def _stat(tab: str, slice_: str, horizon: str, windows: list[Window], *,
          n_independent: int | None = None) -> tuple | None:
    """The price row of `windows` over the span from the oldest start to the newest end. Each is one case (an
    event: no two are counted as overlapping) unless the caller gives its own count of those that do not overlap.
    None with no window: a statistic with no case is no row."""
    if not windows:
        return None
    values = [(label, end[1] / start[1] - 1) for label, start, end in windows]
    span = (min(start[0] for _, start, _ in windows), max(end[0] for _, _, end in windows))
    return stat_row(tab, slice_, horizon, PRICE, values, n_independent=n_independent, span=span)


def _first_session(closes: list[Close]) -> int:
    """Where in `closes` the daily statistics begin: the position of the first close on or after 1950-01-03
    (their number, when every close is before it)."""
    return bisect_left(closes, (FIRST_SESSION,))


def independent(starts: list[int], length: int) -> int:
    """The greedy count of windows that do not overlap: `starts` are where the windows begin (positions in
    sessions or months, ascending) and each is `length` long. Walked oldest first, a start is counted when it is
    at least `length` after the last one counted."""
    count, last = 0, None
    for at in starts:
        if last is None or at - last >= length:
            count, last = count + 1, at
    return count


def _window(closes: list[Close], label: str, start: Close | None, end_day: date) -> Window | None:
    """The window from `start` to the close on or before `end_day`, or None while it is not over (no close on or
    after `end_day` yet) or it has no start."""
    day = end_day.isoformat()
    if start is None or not closes or closes[-1][0] < day:
        return None
    return label, start, close_on_or_before(closes, day)


def _grouped(closes: list[Close], width: int) -> dict[str, list[Close]]:
    """`closes` by the first `width` letters of their date (4 a year, 7 a month), each group ascending."""
    out: dict[str, list[Close]] = {}
    for close in closes:
        out.setdefault(close[0][:width], []).append(close)
    return out


def _whole_midterms(years: dict[str, list[Close]]) -> list[int]:
    """The midterm years from 1950 that `years` has closes for and a prior year-end to measure from, oldest
    first."""
    return [y for y in sorted(int(k) for k in years)
            if y >= FIRST_YEAR and cycle_year(y) == "midterm" and str(y - 1) in years]


def cycle_stats(closes: list[Close], last_full_year: int) -> list[tuple]:
    """The election cycle's `history_stats_raw` rows (tab `cycle`, basis `price`), labels a year ("1954"):

    - slices post_election, midterm, pre_election, election, horizon `cal_year`: the year's last close over the
      prior year's, for each year from 1950 to `last_full_year`;
    - slice after_vote, horizons 3M, 6M, 12M: the close on each midterm vote day to the close the same day 3, 6
      and 12 months later, once that day has come;
    - slice midterm_low, horizon 12M: the midterm year's lowest close (the first, of equals) to the close one year
      after it, once that day has come."""
    years = _grouped(closes, 4)
    by_slice: dict[str, list[Window]] = {name: [] for name in CYCLE_SLICES}
    for year in range(FIRST_YEAR, last_full_year + 1):
        if str(year) in years and str(year - 1) in years:
            by_slice[cycle_year(year)].append((str(year), years[str(year - 1)][-1], years[str(year)][-1]))
    rows = [_stat("cycle", name, "cal_year", windows) for name, windows in by_slice.items()]

    newest = int(closes[-1][0][:4]) if closes else FIRST_YEAR - 1
    votes = [vote_day(y) for y in range(FIRST_YEAR, newest + 1) if cycle_year(y) == "midterm"]
    for horizon, months in AFTER_VOTE:
        after = [_window(closes, str(vote.year), close_on_or_before(closes, vote.isoformat()),
                         add_months(vote, months)) for vote in votes]
        rows.append(_stat("cycle", "after_vote", horizon, [w for w in after if w]))

    lows = []
    for year in _whole_midterms(years):
        low = min(years[str(year)], key=lambda c: c[1])
        lows.append(_window(closes, str(year), low, add_months(date.fromisoformat(low[0]), 12)))
    rows.append(_stat("cycle", "midterm_low", "12M", [w for w in lows if w]))
    return [row for row in rows if row]


def midterm_path(closes: list[Close], this_year: int) -> list[tuple]:
    """The `history_midterm_path_raw` rows: (day_index, median, p25, p75, n, this_year), one per session of a year,
    0 the first. Each midterm year from 1950 that is before `this_year` gives its return at every session against
    the prior year's last close; a row is the median and the 25th and 75th percentile (`percentile`) of the `n`
    years that have that session. `this_year` (the current year) is never one of them: when it is a midterm year
    its own return fills the column up to its newest close, and the column is None after it and in any other
    year."""
    years = _grouped(closes, 4)

    def path(year: int) -> list[float]:
        base = years[str(year - 1)][-1][1]
        return [close / base - 1 for _, close in years[str(year)]]

    whole = _whole_midterms(years)
    history = [path(y) for y in whole if y < this_year]
    current = path(this_year) if this_year in whole else []
    rows = []
    for index in range(max([len(p) for p in history] + [len(current)], default=0)):
        at = [p[index] for p in history if index < len(p)]
        rows.append((index, _r(statistics.median(at)) if at else None, _r(percentile(at, 0.25)),
                     _r(percentile(at, 0.75)), len(at), _r(current[index]) if index < len(current) else None))
    return rows


def season_stats(closes: list[Close], last_full_month: str) -> list[tuple]:
    """The seasons' `history_stats_raw` rows (tab `season`, basis `price`), from 1950 through `last_full_month`
    ("YYYY-MM"), labels the year a window starts in:

    - slices "01" to "12", horizon `1M`: the month's last close over the prior month's;
    - slice nov_apr, horizon `6M`: April's last close over the October's before it (label: that October's year);
    - slice may_oct, horizon `6M`: October's last close over April's;
    - slice year_end, horizon `7D`: the close before December's last five sessions to January's second close, once
      that session has closed (label: the December's year)."""
    months = _grouped(closes, 7)

    def between(label: int, start: str, end: str) -> Window | None:
        """From the last close of the month `start` to the last close of the month `end`, when both have one and
        `end` is over."""
        if end > last_full_month or start not in months or end not in months:
            return None
        return str(label), months[start][-1], months[end][-1]

    by_month: dict[str, list[Window | None]] = {f"{m:02d}": [] for m in range(1, 13)}
    winters, summers, year_ends = [], [], []
    for year in range(FIRST_YEAR, int(last_full_month[:4]) + 1):
        for month in range(1, 13):
            prior = f"{year - 1}-12" if month == 1 else f"{year}-{month - 1:02d}"
            by_month[f"{month:02d}"].append(between(year, prior, f"{year}-{month:02d}"))
        summers.append(between(year, f"{year}-04", f"{year}-10"))
        winters.append(between(year, f"{year}-10", f"{year + 1}-04"))
        december, january = months.get(f"{year}-12", []), months.get(f"{year + 1}-01", [])
        if len(december) > YEAR_END_DECEMBER and len(january) >= YEAR_END_JANUARY:
            year_ends.append((str(year), december[-YEAR_END_DECEMBER - 1], january[YEAR_END_JANUARY - 1]))

    rows = [_stat("season", name, "1M", [w for w in windows if w]) for name, windows in by_month.items()]
    rows.append(_stat("season", "nov_apr", "6M", [w for w in winters if w]))
    rows.append(_stat("season", "may_oct", "6M", [w for w in summers if w]))
    rows.append(_stat("season", "year_end", "7D", year_ends))
    return [row for row in rows if row]


def drawdowns(closes: list[Close], min_depth: float = MIN_DEPTH) -> list[dict]:
    """Every fall of `min_depth` or more from a record close, oldest first. An episode starts at a close at the
    highest close so far (of all of `closes`: a close that only ties the high starts one too) that the next close
    is below, and ends at the first close at or above that peak. It is kept when its depth, to the six places a
    row carries, is `min_depth` or deeper and its peak is on or after 1950-01-03.

    Each is a dict in the order of `history_drawdowns_raw`'s first eight columns: peak_date, peak_close, low_date,
    low_close (the lowest close, the first of equals), depth (low_close / peak_close - 1), days_to_low (sessions
    from the peak), recovery_date and days_to_recover (sessions from the low). The last two are None while the
    fall is still going: it is listed all the same, to its lowest close so far."""
    episodes: list[dict] = []

    def episode(peak: int, low: int, recovery: int | None) -> None:
        depth = _r(closes[low][1] / closes[peak][1] - 1)
        if depth > min_depth or closes[peak][0] < FIRST_SESSION:
            return
        episodes.append({
            "peak_date": closes[peak][0], "peak_close": closes[peak][1],
            "low_date": closes[low][0], "low_close": closes[low][1],
            "depth": depth, "days_to_low": low - peak,
            "recovery_date": None if recovery is None else closes[recovery][0],
            "days_to_recover": None if recovery is None else recovery - low})

    peak = low = 0
    for at in range(1, len(closes)):
        if closes[at][1] >= closes[peak][1]:        # back at the high, or a new one: any fall from it is over
            if low != peak:
                episode(peak, low, at)
            peak = low = at
        elif closes[at][1] < closes[low][1]:
            low = at
    if low != peak:
        episode(peak, low, None)
    return episodes


def drawdown_paths(closes: list[Close], episodes: list[dict], cap: int = PATH_CAP) -> list[tuple]:
    """The `history_drawdown_paths_raw` rows: (peak_date, day_index, ret) for each of `episodes` (`drawdowns` of
    the same `closes`), one per session from the peak (day_index 0, ret 0) to the recovery close, or to the newest
    close while the fall is still going, and no further than `cap` sessions after the peak. `ret` is the close
    against the peak close."""
    at = {day: index for index, (day, _) in enumerate(closes)}
    rows = []
    for episode in episodes:
        peak = at[episode["peak_date"]]
        end = len(closes) - 1 if episode["recovery_date"] is None else at[episode["recovery_date"]]
        rows.extend((episode["peak_date"], index - peak, _r(closes[index][1] / episode["peak_close"] - 1))
                    for index in range(peak, min(end, peak + cap) + 1))
    return rows


def drawdown_odds(episodes: list[dict]) -> list[tuple]:
    """The `history_drawdown_odds_raw` rows: (from_depth, to_depth, reached, went_on) for each pair of
    `DRAWDOWN_ODDS`: of the finished falls, how many `reached` from_depth and how many of those `went_on` to
    to_depth. A depth counts as it is listed (six places), so the counts can be made again from the rows of
    `drawdowns`. A fall still going is in neither count: how deep it goes is not known yet."""
    finished = [e["depth"] for e in episodes if e["recovery_date"] is not None]
    return [(start, deeper, sum(1 for depth in finished if depth <= start),
             sum(1 for depth in finished if depth <= deeper)) for start, deeper in DRAWDOWN_ODDS]


def record_days(closes: list[Close]) -> list[int]:
    """Where in `closes` a record was set: the positions of the closes strictly above every close before them. A
    close that ties the high is no record, and neither is the first, which has no close before it."""
    out = []
    high = closes[0][1] if closes else None
    for at in range(1, len(closes)):
        if closes[at][1] > high:
            out.append(at)
            high = closes[at][1]
    return out


def forward_stats(closes: list[Close]) -> list[tuple]:
    """The `history_stats_raw` rows of what followed a close (tab `highs`, basis `price`): slice `record`, the
    sessions that closed at a record (`record_days`: against every earlier close, those before 1950 too), and slice
    `all`, every session; horizons `1M`, `3M`, `12M`, the close 21, 63 and 252 sessions later over the session's
    own. A window starts on a session from 1950-01-03 and counts once the later close exists. Labels are the
    start date; `n_independent` is the greedy count (`independent`) at the horizon's sessions, within the slice."""
    first = _first_session(closes)
    slices = (("record", [at for at in record_days(closes) if at >= first]), ("all", range(first, len(closes))))
    rows = []
    for name, starts in slices:
        for horizon, sessions in FORWARD:
            over = [at for at in starts if at + sessions < len(closes)]
            windows = [(closes[at][0], closes[at], closes[at + sessions]) for at in over]
            rows.append(_stat("highs", name, horizon, windows, n_independent=independent(over, sessions)))
    return [row for row in rows if row]


def total_return_index(shiller: list[ShillerMonth]) -> list[tuple[str, float, float | None]]:
    """Shiller's monthly price with dividends put back: (month, level, real level) per month, the first at 1.
    `TR[t] = TR[t-1] x (P[t] + D[t] / 12) / P[t-1]`: the month's price and a twelfth of its dividend (his is at an
    annual rate) over the month before's price. The real level is the level over the month's CPI, None for a
    month with no CPI; only a ratio of two of them means anything.

    The index runs over consecutive months that have both a price and a dividend: it begins at the first, and
    ends before the first month after it that lacks either (his newest months have a price and no dividend yet) or
    does not follow the month before. A month that is missing a figure is left out, never counted as zero."""
    out: list[tuple[str, float, float | None]] = []
    prior_price, prior_number = 0.0, 0
    for row in shiller:
        number = int(row.month[:4]) * 12 + int(row.month[5:7])
        if not row.price or row.dividend is None or (out and number != prior_number + 1):
            if out:
                break
            continue
        level = out[-1][1] * (row.price + row.dividend / 12) / prior_price if out else 1.0
        out.append((row.month, level, level / row.cpi if row.cpi else None))
        prior_price, prior_number = row.price, number
    return out


def holding_stats(closes: list[Close], shiller: list[ShillerMonth]) -> list[tuple]:
    """The holding periods' `history_stats_raw` rows (tab `holding`, slice `all`):

    - horizon `1D`, basis `price`: each session from 1950-01-03 over the close before it, labelled by its own
      date; the figures are the day's return, and no two days overlap;
    - horizons `1Y`, `5Y`, `10Y`, `20Y`, bases `total_return` and `real_total_return`: from every month of
      `total_return_index(shiller)` to the month that many years later, labelled by the start month ("1929-09"),
      the span in months. The median, the mean, the best and the worst are annualised (the yearly rate that
      compounds to the window's return); a window is up when it ended higher and down when it ended lower.
      `n_independent` is the greedy count at the window's months. A month with no CPI starts and ends no
      `real_total_return` window."""
    first = max(_first_session(closes), 1)
    days = [(closes[at][0], closes[at - 1], closes[at]) for at in range(first, len(closes))]
    rows = [_stat("holding", "all", "1D", days)]

    index = total_return_index(shiller)
    for horizon, years in HOLDING:
        months = 12 * years
        for basis, column in ((TOTAL_RETURN, 1), (REAL_TOTAL_RETURN, 2)):
            starts = [at for at in range(len(index) - months)
                      if index[at][column] is not None and index[at + months][column] is not None]
            if not starts:
                continue
            values = [(index[at][0], (index[at + months][column] / index[at][column]) ** (1 / years) - 1)
                      for at in starts]
            rows.append(stat_row("holding", "all", horizon, basis, values, n_independent=independent(starts, months),
                                 span=(index[starts[0]][0], index[starts[-1] + months][0])))
    return [row for row in rows if row]


def _month_number(month: str) -> int:
    """A count of months that two months ("YYYY-MM", or a date in one) differ in by the months between them."""
    return int(month[:4]) * 12 + int(month[5:7])


def _month_end(month: str) -> date:
    """The last day of the month "YYYY-MM"."""
    year, number = int(month[:4]), int(month[5:7])
    return date(year, number, calendar.monthrange(year, number)[1])


def _full_months(closes: list[Close]) -> Iterator[str]:
    """The months of `closes` that are over and stored to their end, newest first: a later close exists, and the
    month's own last close is within its last days (PERIOD_END_DAYS: December's is the 24th or later). A month the
    store only has the start of (a fetch that stopped, a gap) is not one."""
    newest = closes[-1][0] if closes else ""
    months = _grouped(closes, 7)
    for month in sorted(months, reverse=True):
        last = months[month][-1][0]
        if last < newest and (_month_end(month) - date.fromisoformat(last)).days <= PERIOD_END_DAYS:
            yield month


def last_full_month(closes: list[Close]) -> str:
    """The newest month ("YYYY-MM") of `closes` that is over and stored to its end: what `season_stats` counts
    through. "1949-12", the month before the first case, when none is."""
    return next(_full_months(closes), f"{FIRST_YEAR - 1}-12")


def last_full_year(closes: list[Close]) -> int:
    """The newest year of `closes` that is over and stored to its end (its December is: `_full_months`): what
    `cycle_stats` counts through. 1949, the year before the first case, when none is."""
    return next((int(month[:4]) for month in _full_months(closes) if month.endswith("-12")), FIRST_YEAR - 1)


def _fifth(value: float, bounds: list[float]) -> int:
    """Which fifth `value` is in, given the four boundaries between them, ascending: 1 at or under the first, 5 over
    the last. A value on a boundary is in the lower fifth."""
    return 1 + sum(1 for bound in bounds if value > bound)


def cape_cases(shiller: list[ShillerMonth]) -> list[tuple[int, str, float, float]]:
    """The months a CAPE can be set against what followed, oldest first: (where the month is in
    `total_return_index(shiller)`, the month, its CAPE, the annualised real total return of the ten years after
    it). A month is a case when it has a CAPE and the index has a real level for it and for the month ten years
    later; its return is the yearly rate that compounds to the real total return of those ten years. What both
    `cape_returns` and `cape_fifths` are built from, so the two always count the same months."""
    index = total_return_index(shiller)
    cape = {row.month: row.cape for row in shiller}
    months = 12 * CAPE_YEARS
    cases = []
    for at in range(len(index) - months):
        value, start, end = cape.get(index[at][0]), index[at][2], index[at + months][2]
        if value is not None and start is not None and end is not None:
            cases.append((at, index[at][0], value, (end / start) ** (1 / CAPE_YEARS) - 1))
    return cases


def cape_returns(shiller: list[ShillerMonth]) -> list[tuple]:
    """The `history_cape_returns_raw` rows: (month, cape, ret_10y_real), one per case of `cape_cases(shiller)`: the
    month, its CAPE as the file gives it, and the annualised real total return of the ten years after it, to six
    places. The points of a scatter of starting CAPE against the next ten years."""
    return [(month, value, _r(ret)) for _, month, value, ret in cape_cases(shiller)]


def cape_fifths(shiller: list[ShillerMonth]) -> list[tuple]:
    """The `history_cape_fifths_raw` rows: (fifth, cape_low, cape_high, basis, n_windows, n_independent, n_up,
    median, mean, best, worst, span_start, span_end), five of them, 1 the lowest CAPE; none when no month qualifies.
    The cases are `cape_cases(shiller)`; `basis` is `real_total_return` on every row.

    The boundaries are the 20th, 40th, 60th and 80th percentile (`percentile`) of the cases' CAPE, to six places,
    and a CAPE on one is in the lower fifth: `cape_high` of fifths 1 to 4 and `cape_low` of fifths 2 to 5 are those
    boundaries, `cape_low` of the first the lowest CAPE of all and `cape_high` of the last the highest.
    `n_independent` is the greedy count at 120 months among the fifth's own months; `n_up` the windows that ended
    higher. `span_start` / `span_end` are the first and the last of the fifth's own case months (the last one's ten
    years end 120 months after it). A fifth no month falls in (equal CAPEs) has zero counts and no figures or
    span."""
    cases = cape_cases(shiller)
    if not cases:
        return []
    months = 12 * CAPE_YEARS
    values = [value for _, _, value, _ in cases]
    bounds = [_r(percentile(values, share)) for share in FIFTH_SHARES]
    edges = [_r(min(values)), *bounds, _r(max(values))]
    rows = []
    for fifth in range(1, len(edges)):
        own = [case for case in cases if _fifth(case[2], bounds) == fifth]
        returns = [ret for _, _, _, ret in own]
        median, mean, best, worst, first, last = (
            (_r(statistics.median(returns)), _r(statistics.fmean(returns)), _r(max(returns)), _r(min(returns)),
             own[0][1], own[-1][1]) if own else (None,) * 6)
        rows.append((fifth, edges[fifth - 1], edges[fifth], REAL_TOTAL_RETURN, len(own),
                     independent([at for at, _, _, _ in own], months), sum(1 for ret in returns if ret > 0),
                     median, mean, best, worst, first, last))
    return rows


def cape_fifth_of(value: float, fifths: list[tuple]) -> int:
    """Which fifth of `fifths` (`cape_fifths` rows, in any order) a CAPE of `value` falls in: 5 above the top
    boundary, 1 at or below the bottom one, and the lower fifth on a boundary, as the months were sorted."""
    return _fifth(value, [row[2] for row in sorted(fifths)[:-1]])


def inversion_starts(macro: dict[str, list[tuple[str, float]]]) -> list[str]:
    """The months ("YYYY-MM") an inversion episode began in, oldest first. A month is inverted when `GS10` is
    under `TB3MS` (a month only one of them has is not); an inverted month starts an episode when none of the
    twelve months before it was inverted."""
    short = {day[:7]: value for day, value in macro.get("TB3MS", [])}
    inverted = sorted(day[:7] for day, value in macro.get("GS10", []) if day[:7] in short and value < short[day[:7]])
    starts, last = [], None
    for month in inverted:
        number = _month_number(month)
        if last is None or number - last > QUIET_MONTHS:
            starts.append(month)
        last = number
    return starts


def recession_runs(macro: dict[str, list[tuple[str, float]]]) -> list[tuple[str, str | None]]:
    """Every recession FRED's `USREC` marks: (first month, last month) of each run of months at 1, oldest first.
    The last month is None for a run that reaches the newest observation: it is not known to be over."""
    runs, start, prior = [], None, None
    for day, value in macro.get("USREC", []):
        if value == 1 and start is None:
            start = day[:7]
        elif value != 1 and start is not None:
            runs.append((start, prior))
            start = None
        prior = day[:7]
    if start is not None:
        runs.append((start, None))
    return runs


def _event(kind: str, event_date: str, **figures) -> tuple:
    """One `history_events_raw` row in the table's column order; a column the kind has no figure for is None."""
    row = {"kind": kind, "event_date": event_date, **figures}
    return tuple(row.get(column) for column in EVENT_COLUMNS)


def _around_recession(closes: list[Close], start: str, end: str | None) -> dict:
    """The index around the recession of the months `start` to `end` (None while it is going), as columns of its
    event: `end_date`, the end month's last day; `peak_date`, the highest close (the first, of equals) from twelve
    months before the first day of `start` to the last day of `start` (never later: a high the index reaches
    inside the recession is a rebound, no peak); `low_date`, the lowest close (the first) from that peak to twelve
    months after `end_date`; `depth`, the low over the peak less one; `low_before_end`, 1 when the low is on or
    before `end_date`, else 0, and None until a close on or after the end of those twelve months exists. A
    recession still going has no end: its low is the lowest so far. No close in the peak's window: only
    `end_date`."""
    ended = _month_end(end) if end else None
    figures = {"end_date": ended.isoformat() if ended else None}
    first = add_months(date.fromisoformat(f"{start}-01"), -AROUND_RECESSION).isoformat()
    low = bisect_left(closes, (first,))
    high = bisect_right(closes, (_month_end(start).isoformat(), math.inf))
    if low >= high:
        return figures
    peak = max(range(low, high), key=lambda at: closes[at][1])
    until = add_months(ended, AROUND_RECESSION).isoformat() if ended else None
    stop = bisect_right(closes, (until, math.inf)) if until else len(closes)
    bottom = min(range(peak, stop), key=lambda at: closes[at][1])
    over = until is not None and closes[-1][0] >= until
    return figures | {
        "peak_date": closes[peak][0], "low_date": closes[bottom][0],
        "depth": _r(closes[bottom][1] / closes[peak][1] - 1),
        "low_before_end": int(closes[bottom][0] <= ended.isoformat()) if over else None}


def rate_events(closes: list[Close], macro: dict[str, list[tuple[str, float]]],
                turns: list[dict]) -> tuple[list[tuple], list[tuple]]:
    """Fed turns, curve inversions and recessions: the `history_events_raw` rows and the `history_stats_raw` rows of
    tab `rates` (basis `price`), by the definitions at the top of this module.

    - `turns` are the rows of seeds/fed_turns.csv (`date`, `kind` first_cut or first_hike, `source`). Each from
      1950-01-03 is an event of its kind with `ret_3m`, `ret_6m`, `ret_12m`: the close on or before its date to the
      close the same day 3, 6 and 12 months later, None until that day has come. The statistics are those returns:
      slices first_cut and first_hike, horizons 3M, 6M, 12M, labels the turn's date, one case per turn.
    - Each of `inversion_starts(macro)` is an event `inversion` dated the first of its month:
      `months_to_recession` to the first of `recession_runs(macro)` that began in that month or within the 36 after
      (None with none), `ret_to_recession` from the inversion month's last close to that month's, None until the
      month is over.
    - Each of `recession_runs(macro)` that began in 1950 or later is an event `recession` dated the first of its
      first month, with the columns of `_around_recession`."""
    events: list[tuple] = []
    by_slice: dict[tuple[str, str], list[Window]] = {
        (kind, horizon): [] for kind in TURN_KINDS for horizon, _ in AFTER_TURN}
    for turn in sorted(turns, key=lambda t: t["date"]):
        if turn["date"] < FIRST_SESSION:
            continue
        start, day = close_on_or_before(closes, turn["date"]), date.fromisoformat(turn["date"])
        returns = {}
        for horizon, months in AFTER_TURN:
            window = _window(closes, turn["date"], start, add_months(day, months))
            if window:
                by_slice[turn["kind"], horizon].append(window)
            returns[f"ret_{horizon.lower()}"] = _r(window[2][1] / window[1][1] - 1) if window else None
        events.append(_event(turn["kind"], turn["date"], source=turn["source"], **returns))

    newest_month = closes[-1][0][:7] if closes else ""
    by_month = _grouped(closes, 7)

    def month_close(month: str | None) -> Close | None:
        """The month's last close, once the month is over."""
        return by_month[month][-1] if month in by_month and month < newest_month else None

    runs = recession_runs(macro)
    for month in inversion_starts(macro):
        began = next((start for start, _ in runs
                      if 0 <= _month_number(start) - _month_number(month) <= RECESSION_WITHIN), None)
        first, last = month_close(month), month_close(began)
        events.append(_event(
            "inversion", f"{month}-01",
            months_to_recession=_month_number(began) - _month_number(month) if began else None,
            ret_to_recession=_r(last[1] / first[1] - 1) if first and last else None))

    for start, end in runs:
        if start >= f"{FIRST_YEAR}-01":
            events.append(_event("recession", f"{start}-01", **_around_recession(closes, start, end)))

    stats = [_stat("rates", kind, horizon, windows) for (kind, horizon), windows in by_slice.items()]
    return events, [row for row in stats if row]


def _last_move(target: list[tuple[str, float]]) -> tuple[str | None, str | None]:
    """The newest change in the Fed's target (`DFEDTARU`, one value a day): ("cut" when it fell or "hike" when it
    rose, the day it changed); (None, None) when the stored days hold no change."""
    for at in range(len(target) - 1, 0, -1):
        if target[at][1] != target[at - 1][1]:
            return ("cut" if target[at][1] < target[at - 1][1] else "hike"), target[at][0]
    return None, None


def today_row(closes: list[Close], shiller: list[ShillerMonth], macro: dict[str, list[tuple[str, float]]],
              fifths: list[tuple], symbol: str = INDEX) -> tuple | None:
    """The `market_today_raw` row of `symbol` at its newest close, in the table's column order; None with no close.

    - as_of, close: the newest close. prev_close and day_ret: the close before it. ytd_ret: against the last close
      of the year before.
    - high_close, high_date: the highest close of all and the first day it was reached; off_high the close against
      it (0 at a record). high_52w, low_52w: the highest and lowest of the last 252 closes, the newest among them.
    - last_record_date, days_since_record: the newest of `record_days` and the sessions since it (0 on the day).
    - cycle_year of as_of's year; vote_date, that year's November vote in an even year and the year before's in an
      odd one; days_from_vote, the calendar days from it to as_of, negative before it.
    - cape, cape_month: the newest of Shiller's months that has a CAPE; cape_fifth where it falls in `fifths`
      (`cape_fifths` rows), None when there are none.
    - curve, curve_date: the newest `T10Y3M` observation. fed_last_move, fed_last_move_date: the newest change in
      `DFEDTARU` (`_last_move`); fed_low, fed_high: the newest `DFEDTARL` and `DFEDTARU`.

    A figure whose source has no row is None."""
    if not closes:
        return None
    as_of, close = closes[-1]
    day = date.fromisoformat(as_of)
    prior = closes[-2][1] if len(closes) > 1 else None
    year_end = close_on_or_before(closes, f"{day.year - 1}-12-31")
    high = max(closes, key=lambda c: c[1])                       # the first, of equals
    year = [c[1] for c in closes[-SESSIONS_52W:]]
    records = record_days(closes)
    vote = vote_day(day.year if day.year % 2 == 0 else day.year - 1)
    cape_month, cape = next(((row.month, row.cape) for row in reversed(shiller) if row.cape is not None),
                            (None, None))
    curve_date, curve = (macro.get("T10Y3M") or [(None, None)])[-1]
    move, moved = _last_move(macro.get("DFEDTARU", []))
    row = {
        "symbol": symbol, "as_of": as_of, "close": close, "prev_close": prior,
        "day_ret": _r(close / prior - 1) if prior else None,
        "ytd_ret": _r(close / year_end[1] - 1) if year_end else None,
        "high_close": high[1], "high_date": high[0], "off_high": _r(close / high[1] - 1),
        "high_52w": max(year), "low_52w": min(year),
        "last_record_date": closes[records[-1]][0] if records else None,
        "days_since_record": len(closes) - 1 - records[-1] if records else None,
        "cycle_year": cycle_year(day.year), "vote_date": vote.isoformat(), "days_from_vote": (day - vote).days,
        "cape": cape, "cape_month": cape_month,
        "cape_fifth": cape_fifth_of(cape, fifths) if cape is not None and fifths else None,
        "curve": curve, "curve_date": curve_date, "fed_last_move": move, "fed_last_move_date": moved,
        "fed_low": (macro.get("DFEDTARL") or [(None, None)])[-1][1],
        "fed_high": (macro.get("DFEDTARU") or [(None, None)])[-1][1]}
    return tuple(row[column] for column in TODAY_COLUMNS)


# ---- the seed files and the store -------------------------------------------------------------------------------

def _is_iso(text: str, width: int) -> bool:
    """Whether `text` is a real day ("YYYY-MM-DD", width 10) or month ("YYYY-MM", width 7), written exactly so."""
    try:
        return date.fromisoformat(f"{text}-01"[:10]).isoformat()[:width] == text
    except ValueError:
        return False


def _seed_rows(path: Path, columns: tuple[str, ...]) -> Iterator[dict[str, str]]:
    """The rows of a seed file, each {column: its cell, stripped}. The first line must be `columns` and nothing
    else, and every row must have a cell for each of them and no more: one short of a cell (a row with no source)
    or with one too many (a comma inside a name) is a slip in the seed, and stops here as a ValueError that says
    which file and which line. An empty line is no row."""
    name = Path(path).name
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError(f"{name}: the header is not {','.join(columns)}")
        for row in reader:
            if None in row or None in row.values():      # more cells than the header has, or fewer
                raise ValueError(f"{name}: line {reader.line_num}: not {len(columns)} cells "
                                 f"({','.join(columns)})")
            yield {column: row[column].strip() for column in columns}


def load_drawdown_names(path: Path = _migrate.SEEDS_DIR / "drawdown_names.csv") -> dict[str, tuple[str, str | None]]:
    """The names of the falls, from the package's seed file (`peak_month,name,source`): the month a fall peaked in
    ("YYYY-MM") -> (its name, the address the name is from). A month that is not one, or named twice, or a row
    that is not three cells (`_seed_rows`), is a slip in the seed and stops here."""
    names: dict[str, tuple[str, str | None]] = {}
    for row in _seed_rows(path, ("peak_month", "name", "source")):
        month = row["peak_month"]
        if not _is_iso(month, 7):
            raise ValueError(f"{Path(path).name}: not a month (YYYY-MM): {month}")
        if month in names:
            raise ValueError(f"{Path(path).name}: two rows for {month}")
        names[month] = (row["name"], row["source"] or None)
    return names


def load_fed_turns(path: Path = _migrate.SEEDS_DIR / "fed_turns.csv") -> list[dict]:
    """The Fed's turns, from the package's seed file (`date,kind,source`), oldest first: each a dict of `date`
    ("YYYY-MM-DD"), `kind` (first_cut or first_hike) and `source`. A date that is not one or is there twice, a
    kind that is neither, or a row that is not three cells (`_seed_rows`), is a slip in the seed and stops here."""
    turns: dict[str, dict] = {}
    for row in _seed_rows(path, ("date", "kind", "source")):
        day, kind = row["date"], row["kind"]
        if not _is_iso(day, 10):
            raise ValueError(f"{Path(path).name}: not a date (YYYY-MM-DD): {day}")
        if kind not in TURN_KINDS:
            raise ValueError(f"{Path(path).name}: not a kind ({' or '.join(TURN_KINDS)}): {kind}")
        if day in turns:
            raise ValueError(f"{Path(path).name}: two rows for {day}")
        turns[day] = {"date": day, "kind": kind, "source": row["source"] or None}
    return [turns[day] for day in sorted(turns)]


def _keyed(table: str, rows: list[tuple]) -> dict:
    """`rows` by their key, as Store.replace_market_history takes a table: the first key columns of each
    (`store.HISTORY_TABLES`), bare where there is one. A row of the wrong width, or a second row for a key, is a
    mistake in a builder and stops the rebuild before anything is written."""
    columns, n_key = HISTORY_TABLES[table]
    keyed: dict = {}
    for row in rows:
        key = row[0] if n_key == 1 else row[:n_key]
        if len(row) != len(columns):
            raise ValueError(f"{table}: a row of {len(row)} columns, not {len(columns)}, for {key}")
        if key in keyed:
            raise ValueError(f"{table}: two rows for {key}")
        keyed[key] = row
    return keyed


def _index_stop(shiller: list[ShillerMonth]) -> tuple[str, int] | None:
    """Where `total_return_index` stops short: (its last month, how many later months of the file have both a
    price and a dividend and are left out). None when it runs to the file's last such month: his newest months,
    which have no dividend yet, are no gap."""
    index = total_return_index(shiller)
    if not index:
        return None
    later = [row for row in shiller if row.month > index[-1][0] and row.price and row.dividend is not None]
    return (index[-1][0], len(later)) if later else None


def rebuild(store: Store, *, names: dict[str, tuple[str, str | None]] | None = None,
            turns: list[dict] | None = None) -> dict[str, int]:
    """Build every derived market history table from the store's S&P 500 closes, Shiller's months and FRED's series
    (`MACRO`), and make the nine tables of `store.HISTORY_TABLES` exactly those rows. All nine are passed on
    every run, an empty one included, so a table nothing is built for any more is emptied; a row already right is
    not rewritten, so a second run over the same data writes nothing. Everything is built before anything is
    written: a builder that fails leaves the stored rows as they were. The store then replaces the tables one at a
    time, each in its own transaction: should the store itself fail partway, the tables before it hold the new
    rows and the rest the old, until the next rebuild makes all nine again.

    `names` and `turns` are the two seed files (`load_drawdown_names`, `load_fed_turns`), read when not given. A
    fall takes its name and source by its peak's month, None where the file names none. The years and months the
    cycle and the seasons count through are read off the closes (`last_full_year`, `last_full_month`).

    Returns the rows of each table by a plain name ("history stats": n, ...), and one more entry when the
    Shiller index stops before the file's last month with a dividend (`_index_stop`): the later months left out.
    With no S&P 500 close it writes nothing and returns {}."""
    closes = store.index_closes(INDEX)
    if not closes:
        return {}
    shiller = store.shiller_rows()
    macro = {series: store.macro_series(series) for series in MACRO}
    names = load_drawdown_names() if names is None else names
    turns = load_fed_turns() if turns is None else turns

    episodes = drawdowns(closes)
    fifths = cape_fifths(shiller)
    events, rate_stats = rate_events(closes, macro, turns)
    tables = {
        "history_stats_raw": (cycle_stats(closes, last_full_year(closes))
                              + season_stats(closes, last_full_month(closes))
                              + forward_stats(closes) + holding_stats(closes, shiller) + rate_stats),
        "history_midterm_path_raw": midterm_path(closes, int(closes[-1][0][:4])),
        "history_drawdowns_raw": [(*episode.values(), *names.get(episode["peak_date"][:7], (None, None)))
                                  for episode in episodes],
        "history_drawdown_paths_raw": drawdown_paths(closes, episodes),
        "history_drawdown_odds_raw": drawdown_odds(episodes),
        "history_cape_fifths_raw": fifths,
        "history_cape_returns_raw": cape_returns(shiller),
        "history_events_raw": events,
        "market_today_raw": [today_row(closes, shiller, macro, fifths)],
    }
    store.replace_market_history({table: _keyed(table, tables[table]) for table in HISTORY_TABLES})
    counts = {table.removesuffix("_raw").replace("_", " "): len(tables[table]) for table in HISTORY_TABLES}
    stop = _index_stop(shiller)
    if stop:
        counts[f"market history: Shiller index stops at {stop[0]}, later months left out"] = stop[1]
    return counts

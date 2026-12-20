"""The market history statistics (derive/market_history.py): pure functions over a list of closes, each returning
the rows of its table in the table's column order. Every close here is made up: one per weekday, by a rule."""
import calendar
from datetime import date, timedelta
from pathlib import Path

import pytest

from financial_data_collector.derive import market_history as mh
from financial_data_collector.models import IndexClose, MacroObservation, ShillerMonth
from financial_data_collector.store import HISTORY_TABLES, Store

STATS = HISTORY_TABLES["history_stats_raw"][0]
PATH = HISTORY_TABLES["history_midterm_path_raw"][0]
FIFTHS = HISTORY_TABLES["history_cape_fifths_raw"][0]
CAPE_RETURNS = HISTORY_TABLES["history_cape_returns_raw"][0]
EVENTS = HISTORY_TABLES["history_events_raw"][0]
TODAY = HISTORY_TABLES["market_today_raw"][0]


def series(start: str, end: str, rule) -> list[tuple[str, float]]:
    """One close per weekday from `start` to `end` (both included), ascending: `rule(day)` is the day's close, and a
    day it answers None for has no close (a holiday)."""
    out = []
    day, last = date.fromisoformat(start), date.fromisoformat(end)
    while day <= last:
        close = rule(day) if day.weekday() < 5 else None
        if close is not None:
            out.append((day.isoformat(), float(close)))
        day += timedelta(days=1)
    return out


def named(row: tuple, columns: tuple = STATS) -> dict:
    """The row by column name; a row that is not the table's width fails here."""
    return dict(zip(columns, row, strict=True))


def stat(rows: list[tuple], slice_: str, horizon: str) -> dict:
    found = [named(r) for r in rows if (r[1], r[2]) == (slice_, horizon)]
    assert len(found) == 1, f"{slice_} {horizon}: {len(found)} rows"
    return found[0]


def slices(rows: list[tuple]) -> set[tuple[str, str]]:
    return {(r[1], r[2]) for r in rows}


def one_percent_a_month(day: date) -> float:
    """100 x 1.01^(months since 1949-12-01), a day counting as its fraction of its own month: the same day a year
    later is exactly twelve months on."""
    months = (day.year - 1949) * 12 + day.month - 12 + (day.day - 1) / calendar.monthrange(day.year, day.month)[1]
    return 100 * 1.01 ** months


def ten_a_year(day: date) -> float:
    """100 through 1949, 110 through 1950, 120 through 1951 and so on: a year's return is its step."""
    return 100 + 10 * (day.year - 1949)


def ten_a_month(day: date) -> float:
    """100 through 1949-12, 110 through 1950-01 and so on: a month's return is its step."""
    return 100 + 10 * ((day.year - 1949) * 12 + day.month - 12)


# ---- the general pieces ----------------------------------------------------

def test_vote_day():
    assert mh.vote_day(2022) == date(2022, 11, 8)
    assert mh.vote_day(2026) == date(2026, 11, 3)
    assert mh.vote_day(1950) == date(1950, 11, 7)
    assert mh.vote_day(2021) == date(2021, 11, 2)          # the 1st a Monday: the day after, the earliest it can be
    assert mh.vote_day(2022).weekday() == 1


def test_cycle_year():
    assert mh.cycle_year(2026) == "midterm"
    assert mh.cycle_year(2028) == "election"
    assert mh.cycle_year(2025) == "post_election"
    assert mh.cycle_year(2027) == "pre_election"


def test_close_on_or_before_holiday():
    # Review Focus 1: the exchange closed on election day until 1984, so 1968-11-05 has no close
    closes = series("1968-10-28", "1968-11-15", lambda d: None if d == date(1968, 11, 5) else d.day)
    assert mh.close_on_or_before(closes, "1968-11-05") == ("1968-11-04", 4.0)
    assert mh.close_on_or_before(closes, "1968-11-06") == ("1968-11-06", 6.0)      # a day with a close is itself
    assert mh.close_on_or_before(closes, "1968-11-10") == ("1968-11-08", 8.0)      # a Sunday: the Friday
    assert mh.close_on_or_before(closes, "1999-01-01") == ("1968-11-15", 15.0)
    assert mh.close_on_or_before(closes, "1968-10-27") is None                     # before the first close
    assert mh.close_on_or_before([], "1968-11-05") is None


def test_add_months_keeps_the_day_or_the_months_last():
    assert mh.add_months(date(2022, 11, 8), 3) == date(2023, 2, 8)
    assert mh.add_months(date(2022, 11, 8), 12) == date(2023, 11, 8)
    assert mh.add_months(date(2023, 11, 30), 3) == date(2024, 2, 29)
    assert mh.add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)


def test_percentile_interpolates_between_ranks():
    assert mh.percentile([4, 1, 3, 2], 0.25) == pytest.approx(1.75)
    assert mh.percentile([4, 1, 3, 2], 0.75) == pytest.approx(3.25)
    assert mh.percentile([1, 2, 3], 0.5) == 2
    assert mh.percentile([7], 0.25) == 7
    assert mh.percentile([], 0.25) is None


def test_stat_row_counts():
    row = mh.stat_row("cycle", "midterm", "cal_year", "price", [("1954", .45), ("1958", .38), ("1962", -.12)],
                      span=("1950-01-03", "2026-11-20"))
    assert row == ("cycle", "midterm", "cal_year", "price", 3, 3, 2, 0.38, 0.236667, 0.45, "1954", -0.12, "1962",
                   0.333333, "1950-01-03", "2026-11-20")
    got = named(row)
    assert (got["n_windows"], got["n_up"], got["median"]) == (3, 2, 0.38)
    assert (got["best_from"], got["best"]) == ("1954", 0.45)
    assert (got["worst_from"], got["worst"]) == ("1962", -0.12)
    assert got["share_down"] == 0.333333


def test_stat_row_independent_count_and_no_window():
    values = [("2020-01-02", 0.0), ("2020-01-03", 0.1234567)]
    got = named(mh.stat_row("highs", "all", "12M", "price", values, n_independent=1, span=("a", "b")))
    assert (got["n_windows"], got["n_independent"], got["n_up"]) == (2, 1, 1)       # a flat window did not rise
    assert (got["best"], got["median"], got["share_down"]) == (0.123457, 0.061728, 0.0)     # and it did not fall
    down = named(mh.stat_row("holding", "all", "1D", "price", [("a", 0.1), ("b", -0.1), ("c", 0.0), ("d", -0.2)],
                             span=("a", "d")))
    assert (down["n_windows"], down["n_up"], down["share_down"]) == (4, 1, 0.5)     # the share that ended lower
    empty = named(mh.stat_row("highs", "record", "12M", "price", [], span=("a", "b")))
    assert (empty["n_windows"], empty["n_independent"], empty["n_up"]) == (0, 0, 0)
    assert [empty[c] for c in ("median", "mean", "best", "best_from", "worst", "worst_from", "share_down")] == [None] * 7


# ---- the election cycle ----------------------------------------------------

def test_cycle_stats_calendar_years():
    closes = series("1949-12-01", "1958-12-31", ten_a_year)
    rows = mh.cycle_stats(closes, 1958)
    assert all(r[0] == "cycle" and r[3] == "price" for r in rows)
    midterm = stat(rows, "midterm", "cal_year")                                    # 1950, 1954, 1958
    assert (midterm["n_windows"], midterm["n_independent"], midterm["n_up"]) == (3, 3, 3)
    assert (midterm["best_from"], midterm["best"]) == ("1950", 0.1)                # 110 over 100
    assert (midterm["worst_from"], midterm["worst"]) == ("1958", 0.055556)         # 190 over 180
    assert (midterm["median"], midterm["share_down"]) == (0.071429, 0.0)           # 1954: 150 over 140
    assert (midterm["span_start"], midterm["span_end"]) == ("1949-12-30", "1958-12-31")
    assert stat(rows, "post_election", "cal_year")["best_from"] == "1953"
    assert stat(rows, "pre_election", "cal_year")["best_from"] == "1951"
    assert stat(rows, "election", "cal_year")["best_from"] == "1952"
    for other in ("post_election", "pre_election", "election"):
        assert stat(rows, other, "cal_year")["n_windows"] == 2
    # a year that is not over is not a calendar year yet
    assert stat(mh.cycle_stats(closes, 1957), "midterm", "cal_year")["n_windows"] == 2


def test_cycle_stats_after_vote():
    closes = series("1949-12-01", "2024-12-31", one_percent_a_month)
    rows = mh.cycle_stats(closes, 2024)
    year = stat(rows, "after_vote", "12M")
    assert year["n_windows"] == 19                                                 # 1950, 1954, ... 2022
    assert year["n_up"] == year["n_windows"] == year["n_independent"]
    for figure in ("median", "mean", "best", "worst"):
        assert year[figure] == pytest.approx(1.01 ** 12 - 1, abs=5e-5)             # 12.68%, to four places
    assert year["share_down"] == 0.0
    assert (year["span_start"], year["span_end"]) == ("1950-11-07", "2023-11-08")
    # three and six months on, the same day can be a weekend, and its close is the Friday's: to three places
    assert stat(rows, "after_vote", "3M")["median"] == pytest.approx(1.01 ** 3 - 1, abs=1e-3)
    assert stat(rows, "after_vote", "6M")["median"] == pytest.approx(1.01 ** 6 - 1, abs=1e-3)
    assert stat(rows, "after_vote", "3M")["n_windows"] == stat(rows, "after_vote", "6M")["n_windows"] == 19


def test_cycle_stats_after_vote_waits_for_the_day():
    # the 1950 vote was 1950-11-07: three months on is 1951-02-07, six 1951-05-07
    before = mh.cycle_stats(series("1949-12-01", "1951-02-06", one_percent_a_month), 1950)
    assert not {s for s in slices(before) if s[0] == "after_vote"}
    on = mh.cycle_stats(series("1949-12-01", "1951-02-07", one_percent_a_month), 1950)
    assert {s for s in slices(on) if s[0] == "after_vote"} == {("after_vote", "3M")}
    assert stat(on, "after_vote", "3M")["best_from"] == "1950"


def test_cycle_stats_midterm_low():
    marks = {date(1950, 6, 15): 80, date(1951, 6, 15): 120}
    rule = lambda d: marks.get(d, 100)                                             # noqa: E731
    low = stat(mh.cycle_stats(series("1949-12-01", "1951-12-31", rule), 1951), "midterm_low", "12M")
    assert (low["n_windows"], low["n_up"], low["best_from"], low["best"]) == (1, 1, "1950", 0.5)
    assert (low["span_start"], low["span_end"]) == ("1950-06-15", "1951-06-15")
    # a year after the low has not come: no case yet
    early = mh.cycle_stats(series("1949-12-01", "1951-06-14", rule), 1950)
    assert ("midterm_low", "12M") not in slices(early)


# ---- the midterm year's path -----------------------------------------------

def path_rule(day: date) -> float:
    """1950 and 1954 are the midterm years: 1950 is the day of the year in points over 100, 1954 four times the day
    of the year over 200, so the returns against the year before are day/100 and day/50."""
    if day.year == 1950:
        return 100 + day.timetuple().tm_yday
    if day.year == 1954:
        return 200 + 4 * day.timetuple().tm_yday
    return 100 if day.year < 1950 else 200


def test_midterm_path_this_year():
    closes = series("1949-12-01", "1954-03-12", path_rule)
    rows = [named(r, PATH) for r in mh.midterm_path(closes, 1954)]
    sessions = len([c for c in closes if c[0] >= "1954"])
    assert sessions == 51 and len(rows) == 260                                     # 1950 had 260 weekdays
    assert [r["day_index"] for r in rows] == list(range(260))
    # 1954 is the year in progress: drawn over the history, never one of its cases
    assert rows[0] == {"day_index": 0, "median": 0.02, "p25": 0.02, "p75": 0.02, "n": 1, "this_year": 0.02}
    assert all(r["n"] == 1 for r in rows)
    assert all(r["this_year"] is not None for r in rows[:sessions])
    assert all(r["this_year"] is None for r in rows[sessions:])                    # days that have not happened
    assert rows[sessions - 1]["this_year"] == round(closes[-1][1] / 200 - 1, 6)    # the newest close
    # a year that is not a midterm year has no line of its own
    assert all(r[PATH.index("this_year")] is None for r in mh.midterm_path(closes, 1953))
    assert all(r[PATH.index("this_year")] is None for r in mh.midterm_path(closes, 1955))


def test_midterm_path_median_and_middle_half():
    rows = [named(r, PATH) for r in mh.midterm_path(series("1949-12-01", "1955-06-30", path_rule), 1955)]
    assert len(rows) == 261                                                        # 1954 had one weekday more
    assert rows[0] == {"day_index": 0, "median": 0.02, "p25": 0.02, "p75": 0.02, "n": 2, "this_year": None}
    # the second session: 1950-01-03 is +3%, 1954-01-04 is +8%
    assert rows[1] == {"day_index": 1, "median": 0.055, "p25": 0.0425, "p75": 0.0675, "n": 2, "this_year": None}
    assert rows[260]["n"] == 1                                                     # only 1954 has a 261st session
    assert rows[260]["median"] == rows[260]["p25"] == rows[260]["p75"] == 7.3      # 1954-12-31: 4 x 365 over 200


def test_midterm_path_needs_the_year_before():
    assert mh.midterm_path(series("1950-01-02", "1950-12-29", path_rule), 1951) == []
    assert mh.midterm_path([], 2026) == []


# ---- the seasons -----------------------------------------------------------

def test_season_months_and_halves():
    closes = series("1949-12-01", "1951-04-30", ten_a_month)
    rows = mh.season_stats(closes, "1951-04")
    assert all(r[0] == "season" and r[3] == "price" for r in rows)
    assert {s for s, h in slices(rows) if h == "1M"} == {f"{m:02d}" for m in range(1, 13)}
    january = stat(rows, "01", "1M")
    assert (january["n_windows"], january["n_independent"], january["n_up"]) == (2, 2, 2)
    assert (january["best_from"], january["best"]) == ("1950", 0.1)                # 110 over 100
    assert (january["worst_from"], january["worst"]) == ("1951", 0.045455)         # 230 over 220
    assert (january["span_start"], january["span_end"]) == ("1949-12-30", "1951-01-31")
    assert stat(rows, "05", "1M")["n_windows"] == 1                                # May 1951 has not happened
    summer = stat(rows, "may_oct", "6M")                                           # end of April to end of October
    assert (summer["n_windows"], summer["best_from"], summer["best"]) == (1, "1950", 0.428571)      # 200 over 140
    assert (summer["span_start"], summer["span_end"]) == ("1950-04-28", "1950-10-31")
    winter = stat(rows, "nov_apr", "6M")                                           # end of October to end of April
    assert (winter["n_windows"], winter["best_from"], winter["best"]) == (1, "1950", 0.3)           # 260 over 200
    assert (winter["span_start"], winter["span_end"]) == ("1950-10-31", "1951-04-30")
    # April 1951 not over: it is no month yet, and the half that ends with it is no half
    partial = mh.season_stats(closes, "1951-03")
    assert stat(partial, "04", "1M")["n_windows"] == 1
    assert ("nov_apr", "6M") not in slices(partial)


def test_season_year_end_window():
    holidays = {date(2000, 12, 25), date(2001, 1, 1)}
    rule = lambda d: None if d in holidays else 1000 + (d - date(2000, 11, 1)).days                 # noqa: E731
    closes = series("2000-11-01", "2001-01-31", rule)
    december = [c for c in closes if c[0].startswith("2000-12")]
    january = [c for c in closes if c[0].startswith("2001-01")]
    assert [c[0] for c in december[-6:]] == ["2000-12-21", "2000-12-22", "2000-12-26", "2000-12-27", "2000-12-28",
                                             "2000-12-29"]
    assert [c[0] for c in january[:2]] == ["2001-01-02", "2001-01-03"]
    stretch = stat(mh.season_stats(closes, "2001-01"), "year_end", "7D")
    # from the close before December's last five sessions to January's second close
    assert (stretch["span_start"], stretch["span_end"]) == ("2000-12-21", "2001-01-03")
    assert (stretch["n_windows"], stretch["n_up"], stretch["best_from"]) == (1, 1, "2000")
    assert stretch["median"] == round(january[1][1] / december[-6][1] - 1, 6) == 0.012381           # 1063 over 1050
    # January's second session has not closed: the stretch is not over
    early = mh.season_stats([c for c in closes if c[0] <= "2001-01-02"], "2000-12")
    assert ("year_end", "7D") not in slices(early)


def test_rows_are_the_same_on_a_second_run():
    closes = series("1949-12-01", "1963-06-28", one_percent_a_month)
    assert mh.cycle_stats(closes, 1962) == mh.cycle_stats(closes, 1962)
    assert mh.midterm_path(closes, 1963) == mh.midterm_path(closes, 1963)
    assert mh.season_stats(closes, "1963-05") == mh.season_stats(closes, "1963-05")
    for row in mh.cycle_stats(closes, 1962) + mh.season_stats(closes, "1963-05"):
        assert isinstance(row, tuple) and len(row) == len(STATS)
        assert all(v == round(v, 6) for v in row if isinstance(v, float))
    for row in mh.midterm_path(closes, 1963):
        assert isinstance(row, tuple) and len(row) == len(PATH)
        assert all(v == round(v, 6) for v in row if isinstance(v, float))


# ---- drawdowns ---------------------------------------------------------------

def run(values, start: str = "1950-01-03") -> list[tuple[str, float]]:
    """`values` as closes on consecutive weekdays from `start`."""
    out, day = [], date.fromisoformat(start)
    for value in values:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        out.append((day.isoformat(), float(value)))
        day += timedelta(days=1)
    return out


def test_drawdowns_one_episode():
    closes = run([100, 110, 90, 95, 111])
    assert [c[0] for c in closes] == ["1950-01-03", "1950-01-04", "1950-01-05", "1950-01-06", "1950-01-09"]
    assert mh.drawdowns(closes) == [{
        "peak_date": "1950-01-04", "peak_close": 110.0, "low_date": "1950-01-05", "low_close": 90.0,
        "depth": -0.181818, "days_to_low": 1, "recovery_date": "1950-01-09", "days_to_recover": 2}]
    assert mh.drawdowns([]) == [] and mh.drawdowns(run([100])) == []


def test_drawdowns_shallow_left_out():
    assert mh.drawdowns(run([100, 95, 101])) == []                                 # a 5% dip
    assert [e["depth"] for e in mh.drawdowns(run([100, 95, 101]), min_depth=-0.05)] == [-0.05]
    # 10% exactly is a fall of 10% or more, and a close back AT the high is the recovery
    exact = mh.drawdowns(run([100, 90, 100]))
    assert [(e["depth"], e["recovery_date"], e["days_to_recover"]) for e in exact] == [(-0.1, "1950-01-05", 1)]


def test_drawdowns_lowest_close_and_a_tied_high():
    # two legs down to the same close: the low is the first of them. The recovery only ties the high, and the fall
    # after it starts there: a closing high that the next close is below.
    first, second = mh.drawdowns(run([100, 80, 90, 80, 100, 85, 100]))
    assert (first["peak_date"], first["low_date"], first["recovery_date"]) == ("1950-01-03", "1950-01-04", "1950-01-09")
    assert (first["depth"], first["days_to_low"], first["days_to_recover"]) == (-0.2, 1, 3)
    assert (second["peak_date"], second["low_date"], second["recovery_date"]) == ("1950-01-09", "1950-01-10",
                                                                                 "1950-01-11")
    assert (second["depth"], second["days_to_low"], second["days_to_recover"]) == (-0.15, 1, 1)
    # a lower high on the way back up is no new peak: one fall, measured from the record
    one = mh.drawdowns(run([100, 85, 95, 70, 100]))
    assert [(e["peak_date"], e["low_close"], e["depth"], e["days_to_low"]) for e in one] == [
        ("1950-01-03", 70.0, -0.3, 3)]


def test_drawdowns_from_1950_against_the_whole_series():
    # the record is the highest close since the series began, 1949 included: 150 in 1950 is no record under 200,
    # so its fall is part of the 1949 episode, and an episode whose peak is before 1950-01-03 is left out
    assert mh.drawdowns([("1949-12-30", 200.0)] + run([150, 100, 150])) == []
    # a peak on the first session of 1950 is in
    assert [e["peak_date"] for e in mh.drawdowns(run([100, 80]))] == ["1950-01-03"]


def test_ongoing_drawdown_excluded_from_odds():
    # Review Focus 2: a fall of 25% that came back, then one of 22% that is still going
    episodes = mh.drawdowns(run([100, 75, 100, 78]))
    assert [(e["depth"], e["recovery_date"], e["days_to_recover"]) for e in episodes] == [
        (-0.25, "1950-01-05", 1), (-0.22, None, None)]
    assert episodes[1] == {"peak_date": "1950-01-05", "peak_close": 100.0, "low_date": "1950-01-06",
                           "low_close": 78.0, "depth": -0.22, "days_to_low": 1, "recovery_date": None,
                           "days_to_recover": None}
    odds = mh.drawdown_odds(episodes)
    assert odds == [(-0.1, -0.2, 1, 1), (-0.1, -0.3, 1, 0), (-0.1, -0.4, 1, 0), (-0.2, -0.3, 1, 0),
                    (-0.2, -0.4, 1, 0)]
    assert all(len(row) == len(HISTORY_TABLES["history_drawdown_odds_raw"][0]) for row in odds)


def test_drawdown_odds_counts():
    # finished falls of 12%, 25%, 35% and 45%; a fall of 20% exactly has reached 20%
    episodes = mh.drawdowns(run([100, 88, 100, 75, 100, 65, 100, 55, 100]))
    assert [e["depth"] for e in episodes] == [-0.12, -0.25, -0.35, -0.45]
    assert mh.drawdown_odds(episodes) == [(-0.1, -0.2, 4, 3), (-0.1, -0.3, 4, 2), (-0.1, -0.4, 4, 1),
                                          (-0.2, -0.3, 3, 2), (-0.2, -0.4, 3, 1)]
    assert mh.drawdown_odds(mh.drawdowns(run([100, 80, 100])))[::3] == [(-0.1, -0.2, 1, 1), (-0.2, -0.3, 1, 0)]
    assert mh.drawdown_odds([]) == [(-0.1, -0.2, 0, 0), (-0.1, -0.3, 0, 0), (-0.1, -0.4, 0, 0), (-0.2, -0.3, 0, 0),
                                    (-0.2, -0.4, 0, 0)]


def test_drawdown_paths():
    closes = run([100, 110, 90, 95, 111, 120, 96])
    episodes = mh.drawdowns(closes)
    assert [e["peak_date"] for e in episodes] == ["1950-01-04", "1950-01-10"]      # the second still going
    # from the peak (0) to the recovery close; the fall still going, to the newest close
    assert mh.drawdown_paths(closes, episodes) == [
        ("1950-01-04", 0, 0.0), ("1950-01-04", 1, -0.181818), ("1950-01-04", 2, -0.136364),
        ("1950-01-04", 3, 0.009091), ("1950-01-10", 0, 0.0), ("1950-01-10", 1, -0.2)]
    # no more than `cap` sessions after the peak
    assert [r[1] for r in mh.drawdown_paths(closes, episodes[:1], cap=2)] == [0, 1, 2]
    assert mh.drawdown_paths(closes, []) == []


# ---- after a record close --------------------------------------------------

def test_independent_is_the_greedy_count():
    assert mh.independent([0, 5, 10, 11, 20], 10) == 3                             # 0, 10, 20
    assert mh.independent([3, 4, 5], 10) == 1
    assert mh.independent(list(range(348)), 252) == 2                              # 0 and 252
    assert mh.independent([], 21) == 0


def test_forward_greedy_independent():
    closes = run([100 + i for i in range(600)])
    rows = mh.forward_stats(closes)
    assert all(r[0] == "highs" and r[3] == "price" for r in rows)
    assert slices(rows) == {(s, h) for s in ("record", "all") for h in ("1M", "3M", "12M")}
    year = stat(rows, "all", "12M")                                                # 252 sessions on
    assert (year["n_windows"], year["n_independent"], year["n_up"]) == (348, 2, 348)
    assert (year["best_from"], year["best"]) == ("1950-01-03", 2.52)               # 352 over 100
    assert (year["worst_from"], year["worst"]) == (closes[347][0], round(699 / 447 - 1, 6))
    assert (year["span_start"], year["span_end"]) == ("1950-01-03", closes[-1][0])
    assert (stat(rows, "all", "1M")["n_windows"], stat(rows, "all", "1M")["n_independent"]) == (579, 28)
    assert (stat(rows, "all", "3M")["n_windows"], stat(rows, "all", "3M")["n_independent"]) == (537, 9)
    # every close but the first is a record: the first has no earlier close to be above
    record = stat(rows, "record", "12M")
    assert (record["n_windows"], record["n_independent"]) == (347, 2)
    assert (record["best_from"], record["span_start"]) == ("1950-01-04", "1950-01-04")
    # a window that is not over is no case
    assert mh.forward_stats(closes[:21]) == []
    assert slices(mh.forward_stats(closes[:22])) == {("all", "1M")}                # the first close, 21 sessions on
    assert slices(mh.forward_stats(closes[:23])) == {("record", "1M"), ("all", "1M")}


def test_record_days_strict():
    closes = run([100, 101, 101, 102, 100, 103] + [103] * 21)
    assert mh.record_days(closes) == [1, 3, 5]                                     # an equal close is no record
    rows = mh.forward_stats(closes)
    record = stat(rows, "record", "1M")
    assert (record["n_windows"], record["n_independent"], record["n_up"]) == (3, 1, 2)
    assert (record["best_from"], record["best"]) == ("1950-01-04", round(103 / 101 - 1, 6))
    assert (record["worst_from"], record["worst"]) == ("1950-01-10", 0.0)          # 103 to 103: flat, not up
    assert record["share_down"] == 0.0                                             # and not down: none ended lower
    assert (record["span_start"], record["span_end"]) == ("1950-01-04", closes[26][0])
    assert stat(rows, "all", "1M")["n_windows"] == 6
    assert mh.record_days([]) == []


def test_forward_starts_in_1950_and_records_know_1949():
    closes = [("1949-12-29", 150.0), ("1949-12-30", 200.0)] + run([160, 170, 210] + [210] * 21)
    rows = mh.forward_stats(closes)
    every = stat(rows, "all", "1M")
    assert (every["n_windows"], every["span_start"]) == (3, "1950-01-03")          # no window starts in 1949
    record = stat(rows, "record", "1M")                                            # 160 and 170 are under 1949's 200
    assert (record["n_windows"], record["best_from"]) == (1, "1950-01-05")


# ---- holding periods -------------------------------------------------------

def months(n: int, price, dividend, cpi=lambda i: 10.0, start: int = 1871,
           cape=lambda i: None) -> list[ShillerMonth]:
    """`n` months of Shiller's file from January of `start`: each figure is its rule's answer for the month's
    number, 0 the first."""
    return [ShillerMonth(f"{start + i // 12}-{i % 12 + 1:02d}", price(i), dividend(i), None, cpi(i), cape(i))
            for i in range(n)]


def holding(rows: list[tuple], horizon: str, basis: str) -> dict:
    found = [named(r) for r in rows if (r[2], r[3]) == (horizon, basis)]
    assert len(found) == 1, f"{horizon} {basis}: {len(found)} rows"
    return found[0]


def test_holding_one_day():
    closes = [("1949-12-29", 50.0), ("1949-12-30", 100.0)] + run([110, 99, 99])
    rows = mh.holding_stats(closes, [])
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [("holding", "all", "1D", "price")]
    day = holding(rows, "1D", "price")
    # 1950's sessions, each against the close before it: +10%, -10%, flat. The 1949 day's doubling is no case.
    assert (day["n_windows"], day["n_independent"], day["n_up"]) == (3, 3, 1)
    assert (day["best_from"], day["best"]) == ("1950-01-03", 0.1)                  # a day is labelled by its date
    assert (day["worst_from"], day["worst"]) == ("1950-01-04", -0.1)
    assert (day["median"], day["mean"], day["share_down"]) == (0.0, 0.0, 0.333333)  # an unchanged day is not down
    assert (day["span_start"], day["span_end"]) == ("1949-12-30", "1950-01-05")
    assert mh.holding_stats([], []) == []


def test_holding_total_return_index():
    # the price flat at 100 and a dividend of 12 a year: a point a month, 1% on the month before
    shiller = months(13, lambda i: 100.0, lambda i: 12.0, cpi=lambda i: 10.2 if i == 12 else 10.0)
    index = mh.total_return_index(shiller)
    assert [m for m, _, _ in index] == [s.month for s in shiller]
    assert index[0][1] == 1.0 and index[12][1] == pytest.approx(1.01 ** 12)
    assert index[12][2] / index[0][2] == pytest.approx(1.01 ** 12 / 1.02)
    rows = mh.holding_stats([], shiller)
    assert slices(rows) == {("all", "1Y")} and all(r[0] == "holding" for r in rows)
    nominal = holding(rows, "1Y", "total_return")
    assert (nominal["n_windows"], nominal["n_independent"], nominal["n_up"]) == (1, 1, 1)
    assert nominal["median"] == nominal["mean"] == nominal["best"] == nominal["worst"] == 0.126825   # 1.01^12 - 1
    assert (nominal["best_from"], nominal["worst_from"], nominal["share_down"]) == ("1871-01", "1871-01", 0.0)
    assert (nominal["span_start"], nominal["span_end"]) == ("1871-01", "1872-01")
    real = holding(rows, "1Y", "real_total_return")                                # prices up 2% over the year
    assert real["median"] == real["best"] == real["worst"] == 0.10473              # 1.01^12 / 1.02 - 1 = 0.1047304
    assert (real["n_windows"], real["span_start"], real["span_end"]) == (1, "1871-01", "1872-01")


def test_holding_years_are_annualised():
    # 10% a year in price, no dividend (a figure of zero, not a missing one), prices up 2% a year
    shiller = months(241, lambda i: 100 * 1.1 ** (i / 12), lambda i: 0.0, cpi=lambda i: 10 * 1.02 ** (i / 12))
    rows = mh.holding_stats([], shiller)
    assert slices(rows) == {("all", h) for h in ("1Y", "5Y", "10Y", "20Y")}
    counts = {"1Y": (229, 20), "5Y": (181, 4), "10Y": (121, 2), "20Y": (1, 1)}     # every start; 0, 12n, 24n, ...
    for horizon, (windows, independent) in counts.items():
        nominal, real = holding(rows, horizon, "total_return"), holding(rows, horizon, "real_total_return")
        assert (nominal["n_windows"], nominal["n_independent"], nominal["n_up"]) == (windows, independent, windows)
        assert (real["n_windows"], real["n_independent"]) == (windows, independent)
        for figure in ("median", "mean", "best", "worst"):                         # a year's rate, not the total
            assert nominal[figure] == pytest.approx(0.1, abs=1e-6)
            assert real[figure] == pytest.approx(1.1 / 1.02 - 1, abs=1e-6)
        assert nominal["share_down"] == 0.0
        assert nominal["span_start"] == "1871-01"
    assert holding(rows, "20Y", "total_return")["span_end"] == "1891-01"
    assert holding(rows, "1Y", "total_return")["span_end"] == "1891-01"


def test_holding_share_down_and_labels():
    price = {0: 100.0, 12: 90.0, 1: 100.0, 13: 110.0}
    rows = mh.holding_stats([], months(14, lambda i: price.get(i, 100.0), lambda i: 0.0))
    year = holding(rows, "1Y", "total_return")
    assert (year["n_windows"], year["n_independent"], year["n_up"], year["share_down"]) == (2, 1, 1, 0.5)
    assert (year["best_from"], year["best"]) == ("1871-02", 0.1)
    assert (year["worst_from"], year["worst"]) == ("1871-01", -0.1)


def test_holding_skips_months_without_dividend():
    # Review Focus 3: Shiller's newest months have a price and no dividend yet. They are in no window: a missing
    # dividend is never a dividend of zero.
    shiller = months(16, lambda i: 100.0, lambda i: 12.0 if i < 14 else None)
    assert [m for m, _, _ in mh.total_return_index(shiller)] == [s.month for s in shiller[:14]]
    rows = mh.holding_stats([], shiller)
    year = holding(rows, "1Y", "total_return")
    assert (year["n_windows"], year["span_end"]) == (2, "1872-02")                 # 16 months would make 4
    assert year["worst"] == year["best"] == 0.126825                               # no month counted without its point
    assert holding(rows, "1Y", "real_total_return")["n_windows"] == 2
    # a month with no CPI starts and ends no after-inflation window, and is still a month before inflation
    no_cpi = months(14, lambda i: 100.0, lambda i: 12.0, cpi=lambda i: None if i == 13 else 10.0)
    rows = mh.holding_stats([], no_cpi)
    assert holding(rows, "1Y", "total_return")["n_windows"] == 2
    real = holding(rows, "1Y", "real_total_return")
    assert (real["n_windows"], real["span_end"]) == (1, "1872-01")
    # months before the first with both figures are not in the index, and it ends where a month is missing
    late = months(30, lambda i: None if i == 0 else 100.0, lambda i: None if i in (1, 20) else 12.0)
    assert [m for m, _, _ in mh.total_return_index(late)] == [s.month for s in late[2:20]]
    assert mh.total_return_index([]) == []


def test_new_rows_are_the_same_on_a_second_run():
    closes = series("1949-12-01", "1956-06-29",
                    lambda d: 100 + 30 * ((d.toordinal() * 7919) % 13) / 13 + d.year - 1949)
    shiller = months(300, lambda i: 100 * 1.004 ** i * (1 + 0.2 * ((i * 31) % 7) / 7), lambda i: 3.0 + i / 100,
                     cpi=lambda i: 10 + i / 50)
    episodes = mh.drawdowns(closes)
    assert episodes and mh.drawdowns(closes) == episodes
    built = {
        "history_stats_raw": mh.forward_stats(closes) + mh.holding_stats(closes, shiller),
        "history_drawdown_paths_raw": mh.drawdown_paths(closes, episodes),
        "history_drawdown_odds_raw": mh.drawdown_odds(episodes),
    }
    again = {
        "history_stats_raw": mh.forward_stats(closes) + mh.holding_stats(closes, shiller),
        "history_drawdown_paths_raw": mh.drawdown_paths(closes, episodes),
        "history_drawdown_odds_raw": mh.drawdown_odds(episodes),
    }
    assert built == again
    for table, rows in built.items():
        columns, key = HISTORY_TABLES[table]
        assert rows and len({row[:key] for row in rows}) == len(rows)              # one row per key
        for row in rows:
            assert isinstance(row, tuple) and len(row) == len(columns)
            assert all(v == round(v, 6) for v in row if isinstance(v, float))
    drawdown = HISTORY_TABLES["history_drawdowns_raw"][0]
    for episode in episodes:                                                       # the table's first eight columns
        assert tuple(episode) == drawdown[:8]
        assert episode["depth"] == round(episode["depth"], 6) <= -0.1


# ---- a series that begins before 1950 (the stored one begins 1927-12-30) ----

def since_1927(day: date) -> float:
    """`one_percent_a_month` from December 1949; before it a 1929 high that 1950 is far under, then a long low."""
    if day >= date(1949, 12, 1):
        return one_percent_a_month(day)
    return 500.0 if day.year == 1929 else 20.0


def test_closes_before_1950_change_no_cycle_or_season_row():
    # the election cycle, the midterm path and the seasons measure 1950 and later, against 1949's last close: a
    # series that begins in 1927 gives the rows of one that begins in December 1949
    short = series("1949-12-01", "1963-06-28", one_percent_a_month)
    long = series("1927-12-30", "1963-06-28", since_1927)
    assert long[-len(short):] == short and long[0][0] == "1927-12-30"
    assert mh.cycle_stats(long, 1962) == mh.cycle_stats(short, 1962)
    assert mh.midterm_path(long, 1963) == mh.midterm_path(short, 1963)
    assert mh.midterm_path(long, 1962) == mh.midterm_path(short, 1962)             # a midterm year in progress
    assert mh.season_stats(long, "1963-05") == mh.season_stats(short, "1963-05")
    assert mh.holding_stats(long, []) == mh.holding_stats(short, [])               # a day needs only the day before
    assert stat(mh.cycle_stats(long, 1962), "midterm", "cal_year")["span_start"] == "1949-12-30"


def test_a_1929_high_not_regained_until_1954():
    # R22: an all-time high is one. The 1929 high stands until 1954, so 1950 to 1954 has highs since 1949 that
    # are no record and no peak, and the fall that began in 1929 (its peak before 1950) is not listed.
    before = [("1927-12-30", 17.0), ("1929-09-06", 30.0), ("1929-09-09", 31.0), ("1932-06-01", 5.0),
              ("1949-12-30", 16.0)]
    early = run([17, 20, 16, 21, 22], start="1950-01-03")                          # a 20% dip under the 1929 high
    regain = run([32, 33, 25, 34] + [34] * 21, start="1954-09-22")                 # past 31; then 33 to 25 and back
    closes = before + early + regain
    first, at_regain = len(before), len(before) + len(early)

    records = mh.record_days(closes)
    assert records == [1, 2, at_regain, at_regain + 1, at_regain + 3]              # 1929's two, then none until 1954
    assert not [at for at in records if first <= at < at_regain]

    assert mh.drawdowns(closes) == [{
        "peak_date": "1954-09-23", "peak_close": 33.0, "low_date": "1954-09-24", "low_close": 25.0,
        "depth": -0.242424, "days_to_low": 1, "recovery_date": "1954-09-27", "days_to_recover": 1}]
    assert mh.drawdown_odds(mh.drawdowns(closes))[0] == (-0.1, -0.2, 1, 1)
    # the same closes from December 1949 on would have called 1950's highs records, and its dip a fall
    assert [e["peak_date"] for e in mh.drawdowns(closes[first - 1:])][0] == "1950-01-04"

    rows = mh.forward_stats(closes)
    record = stat(rows, "record", "1M")                                            # the three of 1954, 21 sessions on
    assert (record["n_windows"], record["span_start"], record["best_from"]) == (3, "1954-09-22", "1954-09-22")
    every = stat(rows, "all", "1M")                                                # every session from 1950-01-03
    assert (every["n_windows"], every["span_start"]) == (len(early) + 4, "1950-01-03")
    day = holding(mh.holding_stats(closes, []), "1D", "price")
    assert (day["n_windows"], day["span_start"]) == (len(early) + len(regain), "1949-12-30")


# ---- valuation: CAPE in fifths ---------------------------------------------------

def fifths_of(shiller: list[ShillerMonth]) -> list[dict]:
    return [named(row, FIFTHS) for row in mh.cape_fifths(shiller)]


def test_cape_fifths_boundaries():
    # 600 months, CAPE 1 to 600: the 480 with ten years after them are CAPE 1 to 480, in five fifths of 96
    shiller = months(600, lambda i: 100 * 1.005 ** i, lambda i: 0.0, cape=lambda i: float(i + 1))
    fifths = fifths_of(shiller)
    assert [f["fifth"] for f in fifths] == [1, 2, 3, 4, 5]
    assert [f["n_windows"] for f in fifths] == [96] * 5
    assert [(f["cape_low"], f["cape_high"]) for f in fifths] == [
        (1.0, 96.8), (96.8, 192.6), (192.6, 288.4), (288.4, 384.2), (384.2, 480.0)]
    assert [f["n_independent"] for f in fifths] == [1] * 5         # 96 starts in a row: inside one ten years
    assert [f["n_up"] for f in fifths] == [96] * 5
    grew = round(1.005 ** 12 - 1, 6)                               # no dividend, flat CPI: the price's yearly rate
    assert all(f["median"] == f["mean"] == f["best"] == f["worst"] == grew for f in fifths)
    assert {f["basis"] for f in fifths} == {"real_total_return"}   # what the ten years after are measured on
    # the span is the fifth's own case months, first and last: CAPE rises by the month, so 96 months in a row each
    assert [(f["span_start"], f["span_end"]) for f in fifths] == [
        ("1871-01", "1878-12"), ("1879-01", "1886-12"), ("1887-01", "1894-12"), ("1895-01", "1902-12"),
        ("1903-01", "1910-12")]

    rows = mh.cape_fifths(shiller)
    assert mh.cape_fifth_of(10_000, rows) == 5 and mh.cape_fifth_of(0.5, rows) == 1
    assert mh.cape_fifth_of(96.8, rows) == 1 and mh.cape_fifth_of(96.9, rows) == 2     # a boundary is the lower fifth's
    assert mh.cape_fifth_of(300, rows) == 4
    assert mh.cape_fifth_of(300, list(reversed(rows))) == 4        # whatever order the rows come in


def test_cape_fifths_real_return_of_the_ten_years_after():
    # five months have a CAPE and ten years after them. No dividend, so the level follows the price: month 0 doubles
    # and so does CPI (nothing after inflation), month 1 doubles, months 2 and 3 halve, month 4 ends where it began
    price = {2: 200, 120: 200, 121: 200, 123: 50}
    shiller = months(125, lambda i: float(price.get(i, 100)), lambda i: 0.0,
                     cpi=lambda i: 20.0 if i == 120 else 10.0, cape=lambda i: 10.0 * (i + 1) if i < 5 else None)
    fifths = fifths_of(shiller)
    assert [(f["cape_low"], f["cape_high"]) for f in fifths] == [
        (10.0, 18.0), (18.0, 26.0), (26.0, 34.0), (34.0, 42.0), (42.0, 50.0)]
    assert [f["n_windows"] for f in fifths] == [1] * 5 == [f["n_independent"] for f in fifths]
    assert [f["median"] for f in fifths] == [0.0, 0.071773, -0.066967, -0.066967, 0.0]
    assert [f["median"] for f in fifths] == [f["best"] for f in fifths] == [f["worst"] for f in fifths]
    assert [f["mean"] for f in fifths] == [f["median"] for f in fifths]            # one case each
    assert [f["n_up"] for f in fifths] == [0, 1, 0, 0, 0]
    assert [(f["span_start"], f["span_end"]) for f in fifths] == [(f"1871-{m:02d}",) * 2 for m in range(1, 6)]
    for row in mh.cape_fifths(shiller):
        assert isinstance(row, tuple) and all(v == round(v, 6) for v in row if isinstance(v, float))


def test_cape_fifths_leaves_out_a_month_without_a_cape_or_a_real_level():
    # month 3 has no CAPE and month 124, where month 4's ten years end, has no CPI: three windows, CAPE 10, 20, 30
    shiller = months(125, lambda i: 100.0 + i, lambda i: 0.0, cpi=lambda i: None if i == 124 else 10.0,
                     cape=lambda i: 10.0 * (i + 1) if i < 5 and i != 3 else None)
    fifths = fifths_of(shiller)
    assert [f["n_windows"] for f in fifths] == [1, 0, 1, 0, 1]     # five rows all the same: 14, 18, 22, 26 between
    assert [f["cape_high"] for f in fifths] == [14.0, 18.0, 22.0, 26.0, 30.0]
    empty = fifths[1]
    assert (empty["n_independent"], empty["n_up"]) == (0, 0)
    assert (empty["median"], empty["mean"], empty["best"], empty["worst"]) == (None,) * 4
    assert (empty["span_start"], empty["span_end"], empty["basis"]) == (None, None, "real_total_return")
    assert [(f["span_start"], f["span_end"]) for f in fifths if f["n_windows"]] == [
        ("1871-01",) * 2, ("1871-02",) * 2, ("1871-03",) * 2]
    # no month with ten years after it: no row
    assert mh.cape_fifths(months(120, lambda i: 100.0, lambda i: 0.0, cape=lambda i: 20.0)) == []
    assert mh.cape_fifths([]) == []


def test_cape_fifths_independent_count_is_within_the_fifth():
    # CAPE alternates low and high by decade: the low fifth's starts are 0 to 47 and 240 to 287, two that do not overlap
    shiller = months(600, lambda i: 100.0, lambda i: 0.0,
                     cape=lambda i: (10.0 if (i // 120) % 2 == 0 else 30.0) + (i % 120) / 1000)
    low = fifths_of(shiller)[0]
    assert (low["n_windows"], low["n_independent"]) == (96, 2)
    assert (low["span_start"], low["span_end"]) == ("1871-01", "1894-12")          # months 0 to 47 and 240 to 287


def test_cape_fifths_mean_is_not_the_median():
    # three months have a CAPE and ten years after them. Their CAPEs are equal, so every boundary is that CAPE and
    # all three are in the first fifth. Their ten years: doubled, doubled, halved
    price = {120: 200, 121: 200, 122: 50}
    shiller = months(123, lambda i: float(price.get(i, 100)), lambda i: 0.0, cape=lambda i: 10.0 if i < 3 else None)
    first, *rest = fifths_of(shiller)
    up, down = 2 ** 0.1 - 1, 0.5 ** 0.1 - 1
    assert (first["n_windows"], first["n_up"], first["median"]) == (3, 2, round(up, 6))
    assert first["mean"] == round((2 * up + down) / 3, 6) != first["median"]
    assert (first["best"], first["worst"]) == (round(up, 6), round(down, 6))
    assert (first["span_start"], first["span_end"]) == ("1871-01", "1871-03")
    assert all(f["n_windows"] == 0 and f["mean"] is None and f["span_start"] is None for f in rest)


# ---- valuation: the cases one by one (the scatter) ---------------------------------

def test_cape_returns_one_row_per_case():
    # the same file as the fifths' test: five months have a CAPE and ten years after them
    price = {2: 200, 120: 200, 121: 200, 123: 50}
    shiller = months(125, lambda i: float(price.get(i, 100)), lambda i: 0.0,
                     cpi=lambda i: 20.0 if i == 120 else 10.0, cape=lambda i: 10.0 * (i + 1) if i < 5 else None)
    rows = mh.cape_returns(shiller)
    assert [named(row, CAPE_RETURNS) for row in rows] == [
        {"month": "1871-01", "cape": 10.0, "ret_10y_real": 0.0},           # doubled, and so did CPI
        {"month": "1871-02", "cape": 20.0, "ret_10y_real": 0.071773},      # doubled: 2 ** (1 / 10) - 1 a year
        {"month": "1871-03", "cape": 30.0, "ret_10y_real": -0.066967},
        {"month": "1871-04", "cape": 40.0, "ret_10y_real": -0.066967},
        {"month": "1871-05", "cape": 50.0, "ret_10y_real": 0.0}]
    for row in rows:
        assert isinstance(row, tuple) and all(v == round(v, 6) for v in row[2:])
    assert mh.cape_returns(shiller) == rows                        # the same rows on a second run


def test_cape_returns_are_the_cases_the_fifths_count():
    # month 3 has no CAPE, and month 124, where month 4's ten years end, has no CPI: neither is a row, in either
    shiller = months(125, lambda i: 100.0 + i, lambda i: 0.0, cpi=lambda i: None if i == 124 else 10.0,
                     cape=lambda i: 10.0 * (i + 1) if i < 5 and i != 3 else None)
    assert [row[0] for row in mh.cape_returns(shiller)] == ["1871-01", "1871-02", "1871-03"]
    assert sum(f["n_windows"] for f in fifths_of(shiller)) == 3
    # a longer file: every case is in exactly one fifth, and the fifths' spans are within the cases' months
    long = months(600, lambda i: 100 * 1.004 ** i * (1 + 0.2 * ((i * 31) % 7) / 7), lambda i: 3.0 + i / 100,
                  cpi=lambda i: 10 + i / 50, cape=lambda i: 10.0 + (i * 37) % 23 if i >= 120 else None)
    rows, fifths = mh.cape_returns(long), fifths_of(long)
    assert len(rows) == 360 == sum(f["n_windows"] for f in fifths)                 # months 120 to 479
    assert (rows[0][0], rows[-1][0]) == ("1881-01", "1910-12")
    assert min(f["span_start"] for f in fifths) == "1881-01" and max(f["span_end"] for f in fifths) == "1910-12"
    for f in fifths:
        own = [ret for _, cape, ret in rows if mh.cape_fifth_of(cape, mh.cape_fifths(long)) == f["fifth"]]
        assert len(own) == f["n_windows"] and (f["best"], f["worst"]) == (max(own), min(own))
    # no month with ten years after it: no row
    assert mh.cape_returns(months(120, lambda i: 100.0, lambda i: 0.0, cape=lambda i: 20.0)) == []
    assert mh.cape_returns([]) == []


# ---- rates and recessions ---------------------------------------------------------

def monthly(first: str, last: str, value) -> list[tuple[str, float]]:
    """A monthly FRED series: one observation dated the first of each month from `first` to `last` ("YYYY-MM"),
    `value(month)` its value."""
    out = []
    year, month = int(first[:4]), int(first[5:7])
    while f"{year}-{month:02d}" <= last:
        out.append((f"{year}-{month:02d}-01", float(value(f"{year}-{month:02d}"))))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def span(first: str, last: str) -> set[str]:
    return {day[:7] for day, _ in monthly(first, last, lambda m: 0)}


def curve(first: str, last: str, inverted: set[str]) -> dict[str, list[tuple[str, float]]]:
    """The 10-year at 4 and the 3-month bill at 3, or at 5 in the `inverted` months."""
    return {"GS10": monthly(first, last, lambda m: 4.0),
            "TB3MS": monthly(first, last, lambda m: 5.0 if m in inverted else 3.0)}


def events(rows: list[tuple], kind: str) -> list[dict]:
    return [named(row, EVENTS) for row in rows if row[0] == kind]


def test_inversion_episode_merge():
    macro = curve("2005-01", "2010-12", span("2006-08", "2007-05") | {"2007-08"})
    assert mh.inversion_starts(macro) == ["2006-08"]               # two months not inverted do not end the episode
    found, stats = mh.rate_events([], macro, [])
    assert [(e["kind"], e["event_date"]) for e in events(found, "inversion")] == [("inversion", "2006-08-01")]
    assert len(found) == 1 and stats == []
    # twelve months not inverted between two inverted months start a new episode, eleven do not
    assert mh.inversion_starts(curve("1999-01", "2003-12", {"2000-01", "2001-01"})) == ["2000-01"]
    assert mh.inversion_starts(curve("1999-01", "2003-12", {"2000-01", "2001-02"})) == ["2000-01", "2001-02"]
    # equal yields are not inverted, and neither is a month only one of the two series has
    level = {"GS10": monthly("2000-01", "2000-12", lambda m: 4.0),
             "TB3MS": monthly("2000-01", "2000-06", lambda m: 4.0) + monthly("2001-01", "2001-03", lambda m: 9.0)}
    assert mh.inversion_starts(level) == [] and mh.inversion_starts({}) == []


def test_inversion_months_and_return_to_the_recession():
    closes = series("1949-12-01", "1963-06-28", ten_a_month)
    macro = curve("1953-04", "1963-05", span("1956-12", "1957-03") | {"1958-09", "1960-03"})
    macro["USREC"] = monthly("1948-01", "1963-05", lambda m: 1 if "1957-09" <= m <= "1958-04" or m >= "1963-03" else 0)
    found, _ = mh.rate_events(closes, macro, [])
    inversions = events(found, "inversion")
    assert [(e["event_date"], e["months_to_recession"], e["ret_to_recession"]) for e in inversions] == [
        ("1956-12-01", 9, 0.095745),        # December 1956's last close 940, September 1957's 1030
        ("1958-09-01", None, None),         # the next recession began 54 months on: none within 36
        ("1960-03-01", 36, 0.270677)]       # exactly 36 months: 1330 to 1690
    for e in inversions:
        assert all(e[c] is None for c in ("end_date", "ret_3m", "ret_6m", "ret_12m", "peak_date", "low_date",
                                          "depth", "low_before_end", "source"))
    # the month the recession began in is not over yet: the months are known, the return is not
    early = [c for c in closes if c[0] <= "1963-03-15"]
    last = events(mh.rate_events(early, macro, [])[0], "inversion")[-1]
    assert (last["months_to_recession"], last["ret_to_recession"]) == (36, None)


def shaped(day: date) -> float:
    """100 on every day but a few: a high and a low around each recession, and two closes just outside a window."""
    return {date(1952, 7, 31): 150, date(1953, 1, 5): 120, date(1953, 9, 14): 80, date(1955, 6, 1): 70,
            date(1957, 7, 15): 130, date(1958, 10, 1): 90, date(1962, 12, 3): 110, date(1963, 4, 1): 95}.get(day, 100)


def in_recession(month: str) -> int:
    return int("1948-12" <= month <= "1949-10" or "1953-08" <= month <= "1954-05"
               or "1957-09" <= month <= "1958-04" or month >= "1963-03")


def test_recession_low_before_end():
    closes = series("1949-12-01", "1963-06-28", shaped)
    macro = {"USREC": monthly("1948-01", "1963-05", in_recession)}
    assert mh.recession_runs(macro) == [("1948-12", "1949-10"), ("1953-08", "1954-05"), ("1957-09", "1958-04"),
                                        ("1963-03", None)]
    found, stats = mh.rate_events(closes, macro, [])
    assert stats == [] and {row[0] for row in found} == {"recession"}
    assert [(e["event_date"], e["end_date"], e["peak_date"], e["low_date"], e["depth"], e["low_before_end"])
            for e in events(found, "recession")] == [
        # 1948's began before 1950: not listed. The 150 of 1952-07-31 is a day before the twelve months before
        # the start, and the 70 of 1955-06-01 a day after the twelve months after the end.
        ("1953-08-01", "1954-05-31", "1953-01-05", "1953-09-14", -0.333333, 1),      # the low inside the recession
        ("1957-09-01", "1958-04-30", "1957-07-15", "1958-10-01", -0.307692, 0),      # the low five months after it
        ("1963-03-01", None, "1962-12-03", "1963-04-01", -0.136364, None)]           # still going: so far
    for e in events(found, "recession"):
        assert all(e[c] is None for c in ("ret_3m", "ret_6m", "ret_12m", "months_to_recession", "ret_to_recession",
                                          "source"))
    # the twelve months after the end are not over: the low so far is listed, when it came is not said yet
    early = [c for c in closes if c[0] <= "1958-12-31"]
    macro = {"USREC": monthly("1948-01", "1958-11", in_recession)}
    second = events(mh.rate_events(early, macro, [])[0], "recession")[-1]
    assert (second["end_date"], second["low_date"], second["depth"], second["low_before_end"]) == (
        "1958-04-30", "1958-10-01", -0.307692, None)


def test_recession_peak_is_before_a_rebound_inside_it():
    # R29, the shape of 1990: the market peaks before the recession, falls, and is above the old high again
    # before the recession ends. The peak is looked for up to the end of the recession's FIRST month, so the
    # rebound is no peak and the fall is the one measured.
    shape = {date(1959, 8, 3): 120, date(1960, 10, 25): 85, date(1961, 2, 20): 125, date(1961, 3, 14): 118}
    macro = {"USREC": monthly("1958-01", "1963-05", lambda m: int("1960-05" <= m <= "1961-02"))}
    closes = series("1949-12-01", "1963-06-28", lambda d: shape.get(d, 100))
    (recession,) = events(mh.rate_events(closes, macro, [])[0], "recession")
    assert (recession["event_date"], recession["end_date"]) == ("1960-05-01", "1961-02-28")
    assert (recession["peak_date"], recession["low_date"], recession["depth"], recession["low_before_end"]) == (
        "1959-08-03", "1960-10-25", -0.291667, 1)
    # the first month's last day is still inside the window; the day after it is not
    shape |= {date(1960, 5, 31): 121, date(1960, 6, 1): 123}
    closes = series("1949-12-01", "1963-06-28", lambda d: shape.get(d, 100))
    (recession,) = events(mh.rate_events(closes, macro, [])[0], "recession")
    assert (recession["peak_date"], recession["low_date"], recession["depth"]) == (
        "1960-05-31", "1960-10-25", -0.297521)


def test_fed_turn_events_and_stats():
    closes = series("1949-12-01", "1963-06-28", ten_a_month)       # a month's closes are all its step
    turns = [{"date": "1960-06-10", "kind": "first_cut", "source": "https://example.com/1960"},
             {"date": "1954-02-10", "kind": "first_cut", "source": "https://example.com/1954"},
             {"date": "1958-08-16", "kind": "first_hike", "source": "https://example.com/1958"},    # a Saturday
             {"date": "1963-02-01", "kind": "first_cut", "source": "https://example.com/1963"},
             {"date": "1949-12-15", "kind": "first_hike", "source": "https://example.com/1949"}]    # before 1950
    found, stats = mh.rate_events(closes, {}, turns)
    assert [(e["event_date"], e["ret_3m"], e["ret_6m"], e["ret_12m"], e["source"])
            for e in events(found, "first_cut")] == [
        ("1954-02-10", 0.05, 0.1, 0.2, "https://example.com/1954"),                  # 600 to 630, 660, 720
        ("1960-06-10", 0.022059, 0.044118, 0.088235, "https://example.com/1960"),    # 1360 to 1390, 1420, 1480
        ("1963-02-01", 0.017857, None, None, "https://example.com/1963")]            # 1963-08-01 has not come
    assert [(e["event_date"], e["ret_3m"], e["ret_6m"], e["ret_12m"]) for e in events(found, "first_hike")] == [
        ("1958-08-16", 0.026316, 0.052632, 0.105263)]                                # 1140 to 1170, 1200, 1260
    assert len(found) == 4                                                           # the turn of 1949 is not listed
    for row in found:
        e = named(row, EVENTS)
        assert all(e[c] is None for c in ("end_date", "months_to_recession", "ret_to_recession", "peak_date",
                                          "low_date", "depth", "low_before_end"))

    assert {(row[0], row[3]) for row in stats} == {("rates", "price")}
    assert slices(stats) == {(kind, horizon) for kind in ("first_cut", "first_hike") for horizon in ("3M", "6M", "12M")}
    three = stat(stats, "first_cut", "3M")
    assert (three["n_windows"], three["n_independent"], three["n_up"], three["share_down"]) == (3, 3, 3, 0.0)
    assert (three["median"], three["best"], three["best_from"], three["worst"], three["worst_from"]) == (
        0.022059, 0.05, "1954-02-10", 0.017857, "1963-02-01")
    assert (three["span_start"], three["span_end"]) == ("1954-02-10", "1963-05-01")
    assert stat(stats, "first_cut", "12M")["n_windows"] == 2
    hike = stat(stats, "first_hike", "3M")                         # the closes on or before a Saturday and a Sunday
    assert (hike["n_windows"], hike["span_start"], hike["span_end"]) == (1, "1958-08-15", "1958-11-14")
    assert mh.rate_events(closes, {}, []) == ([], [])


# ---- today -------------------------------------------------------------------------

def today(closes, shiller=(), macro=None, fifths=()) -> dict:
    return named(mh.today_row(closes, list(shiller), macro or {}, list(fifths)), TODAY)


def test_today_row_vote_days():
    closes = [("2025-12-31", 100.0), ("2026-01-02", 110.0), ("2026-06-01", 125.0), ("2026-11-20", 118.0),
              ("2026-11-23", 120.0)]
    row = today(closes)
    assert (row["cycle_year"], row["vote_date"], row["days_from_vote"]) == ("midterm", "2026-11-03", 20)
    before = today([c for c in closes if c[0] <= "2026-06-01"] + [("2026-10-30", 119.0)])
    assert (before["vote_date"], before["days_from_vote"]) == ("2026-11-03", -4)
    odd = today(closes + [("2027-03-01", 121.0)])                  # an odd year: the vote before it
    assert (odd["cycle_year"], odd["vote_date"], odd["days_from_vote"]) == ("pre_election", "2026-11-03", 118)
    leap = today([("2028-11-08", 130.0)])
    assert (leap["cycle_year"], leap["vote_date"], leap["days_from_vote"]) == ("election", "2028-11-07", 1)


def test_today_row_where_the_index_stands():
    closes = [("2025-12-31", 100.0), ("2026-01-02", 110.0), ("2026-06-01", 125.0), ("2026-11-20", 118.0),
              ("2026-11-23", 120.0)]
    row = today(closes)
    assert (row["symbol"], row["as_of"], row["close"], row["prev_close"]) == ("^GSPC", "2026-11-23", 120.0, 118.0)
    assert (row["day_ret"], row["ytd_ret"]) == (0.016949, 0.2)     # 120 / 118, and 120 over 2025's last close
    assert (row["high_close"], row["high_date"], row["off_high"]) == (125.0, "2026-06-01", -0.04)
    assert (row["high_52w"], row["low_52w"]) == (125.0, 100.0)
    assert (row["last_record_date"], row["days_since_record"]) == ("2026-06-01", 2)
    # nothing but the closes: every figure from Shiller's file and from FRED is empty
    assert all(row[c] is None for c in ("cape", "cape_month", "cape_fifth", "curve", "curve_date", "fed_last_move",
                                        "fed_last_move_date", "fed_low", "fed_high"))
    assert isinstance(mh.today_row(closes, [], {}, []), tuple) and mh.today_row([], [], {}, []) is None

    at_record = today(closes + [("2026-11-24", 126.0)])
    assert (at_record["high_date"], at_record["off_high"], at_record["last_record_date"],
            at_record["days_since_record"]) == ("2026-11-24", 0.0, "2026-11-24", 0)
    single = today([("2026-11-23", 120.0)])                        # one close: no day before it, no year before it
    assert (single["prev_close"], single["day_ret"], single["ytd_ret"], single["last_record_date"],
            single["days_since_record"], single["high_close"], single["off_high"]) == (None, None, None, None, None,
                                                                                      120.0, 0.0)


def test_today_row_52_weeks_are_252_sessions():
    # the first close is the highest and 299 sessions old: it is the record close, and outside the 52 weeks
    closes = run([200] + [100] * 46 + [90] + [100] * 251 + [150], start="2025-01-02")
    assert len(closes) == 300 and closes[-253][1] == 90.0
    row = today(closes)
    assert (row["high_close"], row["high_date"], row["off_high"]) == (200.0, "2025-01-02", -0.25)
    assert (row["high_52w"], row["low_52w"]) == (150.0, 100.0)     # the 90 is the 253rd close back: just outside
    assert (row["last_record_date"], row["days_since_record"]) == (None, None)       # no close passed the first


def test_today_row_cape_curve_and_the_fed():
    closes = [("2026-11-20", 118.0), ("2026-11-23", 120.0)]
    shiller = months(4, lambda i: 100.0, lambda i: 3.0, start=2026,
                     cape=lambda i: (30.0, 31.5, None, None)[i])   # his newest months have no CAPE yet
    fifths = [(fifth, low, low + 5.0, 10, 1, 5, 0.05, 0.1, -0.02)
              for fifth, low in enumerate((5.0, 10.0, 15.0, 20.0, 25.0), 1)]
    macro = {"T10Y3M": [("2026-11-19", 0.5), ("2026-11-20", 0.55)],
             "DFEDTARU": [("2025-09-17", 4.25), ("2025-09-18", 4.0), ("2025-12-10", 4.0), ("2025-12-11", 3.75),
                          ("2026-11-23", 3.75)],
             "DFEDTARL": [("2025-12-11", 3.5), ("2026-11-23", 3.5)]}
    row = today(closes, shiller, macro, fifths)
    assert (row["cape"], row["cape_month"], row["cape_fifth"]) == (31.5, "2026-02", 5)
    assert (row["curve"], row["curve_date"]) == (0.55, "2026-11-20")
    assert (row["fed_last_move"], row["fed_last_move_date"], row["fed_low"], row["fed_high"]) == (
        "cut", "2025-12-11", 3.5, 3.75)
    assert today(closes, shiller, macro)["cape_fifth"] is None     # no fifths built: the CAPE stands alone

    macro["DFEDTARU"].append(("2026-11-24", 4.0))
    hike = today(closes, shiller, macro, fifths)
    assert (hike["fed_last_move"], hike["fed_last_move_date"], hike["fed_high"]) == ("hike", "2026-11-24", 4.0)
    still = today(closes, macro={"DFEDTARU": [("2026-11-20", 3.75), ("2026-11-23", 3.75)]})
    assert (still["fed_last_move"], still["fed_last_move_date"], still["fed_low"], still["fed_high"]) == (
        None, None, None, 3.75)                                    # no change in the stored days: no move to name


# ---- the periods that are over ------------------------------------------------------

def test_last_full_year_and_month():
    closes = series("2024-12-02", "2026-11-20", lambda d: 100.0)
    assert (mh.last_full_year(closes), mh.last_full_month(closes)) == (2025, "2026-10")
    year_end = [c for c in closes if c[0] <= "2025-12-31"]         # no close after it: 2025 is not known to be over
    assert (mh.last_full_year(year_end), mh.last_full_month(year_end)) == (2024, "2025-11")
    new_year = [c for c in closes if c[0] <= "2026-01-02"]
    assert (mh.last_full_year(new_year), mh.last_full_month(new_year)) == (2025, "2025-12")
    # a store that stops on December 10 and picks up in February never saw 2025 end
    gap = [c for c in closes if not "2025-12-10" < c[0] < "2026-02-02" and c[0] <= "2026-02-27"]
    assert (mh.last_full_year(gap), mh.last_full_month(gap)) == (2024, "2025-11")
    # no year or month over: one before 1950's first, so no case is counted
    assert (mh.last_full_year(closes[:5]), mh.last_full_month(closes[:5])) == (1949, "1949-12")
    assert (mh.last_full_year([]), mh.last_full_month([])) == (1949, "1949-12")


# ---- the seed files ------------------------------------------------------------------

def test_seed_files_load():
    seeds = Path(mh.__file__).parent.parent / "seeds"
    assert (seeds / "drawdown_names.csv").read_text(encoding="utf-8").splitlines()[0] == "peak_month,name,source"
    assert (seeds / "fed_turns.csv").read_text(encoding="utf-8").splitlines()[0] == "date,kind,source"
    assert isinstance(mh.load_drawdown_names(), dict) and isinstance(mh.load_fed_turns(), list)


def test_seed_loaders_stop_at_a_bad_row(tmp_path: Path):
    names = tmp_path / "names.csv"
    names.write_text("peak_month,name,source\n2007-10,A fall,https://example.com/a\n", encoding="utf-8")
    assert mh.load_drawdown_names(names) == {"2007-10": ("A fall", "https://example.com/a")}
    names.write_text("peak_month,name,source\n2007-10,A,https://example.com/a\n2007-10,B,https://example.com/b\n",
                     encoding="utf-8")
    with pytest.raises(ValueError, match="2007-10"):
        mh.load_drawdown_names(names)
    names.write_text("peak_month,name,source\n2007-10-09,A,https://example.com/a\n", encoding="utf-8")
    with pytest.raises(ValueError, match="2007-10-09"):
        mh.load_drawdown_names(names)

    turns = tmp_path / "turns.csv"
    turns.write_text("date,kind,source\n2007-09-18,first_cut,https://example.com/c\n"
                     "2004-06-30,first_hike,https://example.com/h\n", encoding="utf-8")
    assert mh.load_fed_turns(turns) == [
        {"date": "2004-06-30", "kind": "first_hike", "source": "https://example.com/h"},
        {"date": "2007-09-18", "kind": "first_cut", "source": "https://example.com/c"}]
    for bad, said in (("2007-09-18,cut,https://example.com/c", "cut"),
                      ("2007-9-18,first_cut,https://example.com/c", "2007-9-18"),
                      ("2007-09-18,first_cut,https://example.com/c\n2007-09-18,first_cut,https://example.com/d",
                       "2007-09-18")):
        turns.write_text(f"date,kind,source\n{bad}\n", encoding="utf-8")
        with pytest.raises(ValueError, match=said):
            mh.load_fed_turns(turns)


def test_seed_loaders_name_the_file_and_line_of_a_row_of_the_wrong_width(tmp_path: Path):
    # a row short of a cell (no source), or with one too many (a comma inside a name), is a slip in the seed like
    # any other: a ValueError that says which file and which line, never an AttributeError from a missing cell
    names, turns = tmp_path / "names.csv", tmp_path / "turns.csv"
    for bad in ("2007-10,A fall", "2007-10,A fall, and after,https://example.com/a"):
        names.write_text(f"peak_month,name,source\n2000-03,B,https://example.com/b\n{bad}\n", encoding="utf-8")
        with pytest.raises(ValueError, match=r"names\.csv: line 3: "):
            mh.load_drawdown_names(names)
    for bad in ("2007-09-18,first_cut", "2007-09-18,first_cut,https://example.com/c,extra"):
        turns.write_text(f"date,kind,source\n2004-06-30,first_hike,https://example.com/h\n{bad}\n", encoding="utf-8")
        with pytest.raises(ValueError, match=r"turns\.csv: line 3: "):
            mh.load_fed_turns(turns)

    # a header that is not the file's own (a column missing, renamed or out of place) stops it too
    names.write_text("peak_month,name\n2007-10,A fall\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"names\.csv: the header is not peak_month,name,source"):
        mh.load_drawdown_names(names)
    turns.write_text("day,kind,source\n2007-09-18,first_cut,https://example.com/c\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"turns\.csv: the header is not date,kind,source"):
        mh.load_fed_turns(turns)

    # an empty line between rows is no row
    names.write_text("peak_month,name,source\n\n2007-10,A fall,https://example.com/a\n\n", encoding="utf-8")
    assert mh.load_drawdown_names(names) == {"2007-10": ("A fall", "https://example.com/a")}


# ---- rebuild: every table, from the store ---------------------------------------------

STAMP = "2026-11-23T22:00:00Z"
TABLE_COUNTS = {"history stats", "history midterm path", "history drawdowns", "history drawdown paths",
                "history drawdown odds", "history cape fifths", "history cape returns", "history events",
                "market today"}


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def fill(store: Store, closes, shiller=(), macro=None) -> None:
    store.write_index_closes(mh.INDEX, [IndexClose(day, close) for day, close in closes], STAMP)
    store.write_shiller(list(shiller), STAMP)
    store.write_macro([MacroObservation(series_id, day, value)
                       for series_id, rows in (macro or {}).items() for day, value in rows], STAMP)


def wobble(day: date) -> float:
    return 100 + 30 * ((day.toordinal() * 7919) % 13) / 13 + day.year - 1949


def a_history():
    """Closes of 1949 to 1963 that fall and recover, 25 years of Shiller's months with a CAPE from the tenth, the
    curve inverted once before a recession, the Fed's range cut once, one Fed turn and a name for the first fall."""
    closes = series("1949-12-01", "1963-06-28", wobble)
    shiller = months(300, lambda i: 100 * 1.004 ** i * (1 + 0.2 * ((i * 31) % 7) / 7), lambda i: 3.0 + i / 100,
                     cpi=lambda i: 10 + i / 50, cape=lambda i: 10.0 + (i * 37) % 23 if i >= 120 else None)
    macro = curve("1953-04", "1963-05", span("1956-12", "1957-03"))
    macro["USREC"] = monthly("1948-01", "1963-05", lambda m: 1 if "1957-09" <= m <= "1958-04" else 0)
    macro["T10Y3M"] = [("1963-06-27", 0.9), ("1963-06-28", 0.95)]
    macro["DFEDTARU"] = [("1963-05-01", 3.5), ("1963-06-03", 3.25), ("1963-06-28", 3.25)]
    macro["DFEDTARL"] = [("1963-06-03", 3.0), ("1963-06-28", 3.0)]
    turns = [{"date": "1954-02-10", "kind": "first_cut", "source": "https://example.com/turn"}]
    names = {mh.drawdowns(closes)[0]["peak_date"][:7]: ("A named fall", "https://example.com/fall")}
    return closes, shiller, macro, turns, names


def view(store: Store, name: str) -> list[dict]:
    return [dict(row) for row in store.query(f"SELECT * FROM {name}")]


def test_market_rebuild_idempotent(store):
    closes, shiller, macro, turns, names = a_history()
    fill(store, closes, shiller, macro)
    start = store.conn.total_changes
    counts = mh.rebuild(store, names=names, turns=turns)
    built = store.conn.total_changes
    assert built > start
    assert set(counts) == TABLE_COUNTS and all(n > 0 for n in counts.values()) and counts["market today"] == 1
    for name, n in counts.items():                                 # each count is its view's rows
        assert len(view(store, name.replace(" ", "_"))) == n
    assert {row["tab"] for row in view(store, "history_stats")} == {"cycle", "season", "highs", "holding", "rates"}
    assert {row["kind"] for row in view(store, "history_events")} == {"first_cut", "inversion", "recession"}
    fifths = view(store, "history_cape_fifths")
    assert [row["fifth"] for row in fifths] == [1, 2, 3, 4, 5]
    # the scatter's rows are the fifths' cases: months 120 to 179 of the 300 have a CAPE and ten years after them
    points = view(store, "history_cape_returns")
    assert len(points) == counts["history cape returns"] == 60 == sum(row["n_windows"] for row in fifths)
    assert (points[0]["month"], points[-1]["month"]) == ("1881-01", "1885-12")
    assert all(set(point) == {"month", "cape", "ret_10y_real"} for point in points)
    assert {row["basis"] for row in fifths} == {"real_total_return"}
    assert min(row["span_start"] for row in fifths) == "1881-01" and max(row["span_end"] for row in fifths) == "1885-12"

    assert mh.rebuild(store, names=names, turns=turns) == counts   # the same data again
    assert store.conn.total_changes == built                       # ... writes no row


def test_rebuild_today_and_the_named_fall(store):
    closes, shiller, macro, turns, names = a_history()
    fill(store, closes, shiller, macro)
    mh.rebuild(store, names=names, turns=turns)
    (row,) = view(store, "market_today")
    assert (row["symbol"], row["as_of"], row["close"]) == ("^GSPC", "1963-06-28", closes[-1][1])
    assert (row["cycle_year"], row["vote_date"]) == ("pre_election", "1962-11-06")
    assert (row["cape_month"], row["curve"], row["curve_date"]) == ("1895-12", 0.95, "1963-06-28")
    assert row["cape_fifth"] == mh.cape_fifth_of(row["cape"], mh.cape_fifths(shiller))
    assert (row["fed_last_move"], row["fed_last_move_date"], row["fed_low"], row["fed_high"]) == (
        "cut", "1963-06-03", 3.0, 3.25)
    falls = view(store, "history_drawdowns")
    episodes = mh.drawdowns(closes)
    assert [f["peak_date"] for f in falls] == [e["peak_date"] for e in episodes] and len(falls) > 1
    assert (falls[0]["name"], falls[0]["source"]) == ("A named fall", "https://example.com/fall")
    assert all(f["name"] is None and f["source"] is None for f in falls[1:]
               if f["peak_date"][:7] != falls[0]["peak_date"][:7])
    assert {k: falls[0][k] for k in episodes[0]} == episodes[0]


def test_rebuild_names_every_table_and_clears_one_no_longer_built(store, monkeypatch):
    closes, shiller, macro, turns, names = a_history()
    fill(store, closes, shiller, macro)
    passed: list[set[str]] = []
    real = store.replace_market_history
    monkeypatch.setattr(store, "replace_market_history", lambda tables: (passed.append(set(tables)), real(tables))[1])
    mh.rebuild(store, names=names, turns=turns)
    assert view(store, "history_cape_fifths") and view(store, "history_events") and view(store, "history_cape_returns")
    # Shiller's months and FRED's series gone, no Fed turn: the tables built from them are passed empty, and emptied
    store.conn.execute("DELETE FROM shiller_monthly")
    store.conn.execute("DELETE FROM macro_observations")
    store.conn.commit()
    counts = mh.rebuild(store, names={}, turns=[])
    assert passed == [set(HISTORY_TABLES), set(HISTORY_TABLES)]
    assert len(HISTORY_TABLES) == 9                                # every derived table, the scatter's included
    assert set(counts) == TABLE_COUNTS and (counts["history cape fifths"], counts["history events"]) == (0, 0)
    assert counts["history cape returns"] == 0 and view(store, "history_cape_returns") == []
    assert view(store, "history_cape_fifths") == [] and view(store, "history_events") == []
    stats = view(store, "history_stats")
    assert "rates" not in {row["tab"] for row in stats}
    assert [row["horizon"] for row in stats if row["tab"] == "holding"] == ["1D"]
    assert all(f["name"] is None for f in view(store, "history_drawdowns"))
    (row,) = view(store, "market_today")
    assert row["as_of"] == "1963-06-28" and row["cape"] is None and row["curve"] is None


def test_rebuild_with_no_closes_replaces_nothing(store):
    odds = (-0.1, -0.2, 3, 1)
    store.replace_market_history({"history_drawdown_odds_raw": {odds[:2]: odds}})
    fill(store, [], months(300, lambda i: 100.0, lambda i: 3.0, cape=lambda i: 20.0))
    before = store.conn.total_changes
    assert mh.rebuild(store) == {}
    assert store.conn.total_changes == before
    assert [tuple(r) for r in store.query("SELECT * FROM history_drawdown_odds")] == [odds]


def test_rebuild_reads_the_seed_files_when_given_none(store):
    fill(store, [("2026-11-20", 118.0), ("2026-11-23", 120.0)])
    counts = mh.rebuild(store)                                     # two closes, the package's own seeds: no failure
    assert counts["market today"] == 1 and counts["history drawdown odds"] == 5
    assert counts["history stats"] == 1                            # one day's return: holding, 1D
    (row,) = view(store, "market_today")
    assert (row["as_of"], row["day_ret"], row["ytd_ret"]) == ("2026-11-23", 0.016949, None)


def test_rebuild_counts_only_the_years_and_months_that_are_over(store):
    # closes from December 2024 to 2026-11-20: 2025 is the one full year, October 2026 the last full month
    fill(store, series("2024-12-02", "2026-11-20", lambda d: 100.0 + d.month + d.day / 100 + 10 * (d.year - 2024)))
    mh.rebuild(store)
    stats = {(r["tab"], r["slice"], r["horizon"]): r for r in view(store, "history_stats")}
    year = stats["cycle", "post_election", "cal_year"]
    assert (year["n_windows"], year["best_from"], year["span_end"]) == (1, "2025", "2025-12-31")
    assert ("cycle", "midterm", "cal_year") not in stats           # 2026 is not over
    october, november = stats["season", "10", "1M"], stats["season", "11", "1M"]
    assert (october["n_windows"], october["span_end"]) == (2, "2026-10-30")
    assert (november["n_windows"], november["span_end"]) == (1, "2025-11-28")       # November 2026 is not over


def test_rebuild_says_where_shillers_index_stops(store):
    # month 20 of 30 has no dividend: the index ends the month before, and the nine months after it are left out
    shiller = months(30, lambda i: 100.0 + i, lambda i: None if i == 20 else 3.0)
    fill(store, [("2026-11-20", 118.0), ("2026-11-23", 120.0)], shiller)
    counts = mh.rebuild(store)
    assert counts["market history: Shiller index stops at 1872-08, later months left out"] == 9
    assert set(counts) - TABLE_COUNTS == {"market history: Shiller index stops at 1872-08, later months left out"}
    # his newest months have a price and no dividend yet: the index ends where the file's dividends do, no note
    store.write_shiller(months(30, lambda i: 100.0 + i, lambda i: None if i >= 20 else 3.0), STAMP)
    assert set(mh.rebuild(store)) == TABLE_COUNTS

"""The two market history seed files as they ship (seeds/drawdown_names.csv, seeds/fed_turns.csv): every row is
whole, dated the way its key is written, sourced by an https address, and there once. What the rows say (a name, a
turn's date) was checked by hand against each row's source; a test cannot do that, and this one holds the shape."""
import csv
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from financial_data_collector.derive import market_history as mh

SEEDS = Path(mh.__file__).parent.parent / "seeds"
NAMES = SEEDS / "drawdown_names.csv"
TURNS = SEEDS / "fed_turns.csv"

# The peak of every fall of 10% or more the derive step lists (`mh.drawdowns` over the S&P 500's closes since
# 1927-12-30, as fetched 2026-11-23): public index history, kept here so that a name filed under a month no fall
# peaked in fails a test, where in the warehouse it would only never show. A new fall is a new line here.
PEAKS = ("1955-09-23", "1956-08-03", "1959-08-03", "1961-12-12", "1966-02-09", "1967-09-25", "1968-11-29",
         "1973-01-11", "1980-11-28", "1983-10-10", "1987-08-25", "1989-10-09", "1990-07-16", "1997-10-07",
         "1998-07-17", "1999-07-16", "2000-03-24", "2007-10-09", "2015-05-21", "2018-01-26", "2018-09-20",
         "2020-02-19", "2022-01-03", "2025-02-19", "2026-10-06")

# A Fed turn is dated by the Federal Reserve itself: the Board's site, a Reserve Bank's, or Federal Reserve History.
FED_HOSTS = ("federalreserve.gov", "federalreservehistory.org", "stlouisfed.org", "newyorkfed.org")


def rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def host(address: str) -> str:
    return (urlsplit(address).hostname or "").removeprefix("www.")


@pytest.mark.parametrize("path, header", [(NAMES, "peak_month,name,source"), (TURNS, "date,kind,source")])
def test_every_row_is_whole_and_sourced(path: Path, header: str):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == header
    assert len(lines) > 1, f"{path.name} has no rows"
    assert all(line == line.strip() and line for line in lines), "a blank line or stray space"
    for row in rows(path):
        assert None not in row and None not in row.values(), row         # three cells, no more and no fewer
        assert all(cell and cell == cell.strip() for cell in row.values()), row
        source = urlsplit(row["source"])
        assert row["source"].startswith("https://") and "." in (source.hostname or ""), row
        assert " " not in row["source"], row


def test_drawdown_names_parse_and_are_keyed_once_by_a_month_a_fall_peaked_in():
    raw = rows(NAMES)
    names = mh.load_drawdown_names()                       # a month named twice or written wrong stops the loader
    assert len(names) == len(raw)                          # and no row is lost on the way in
    months = [row["peak_month"] for row in raw]
    assert months == sorted(months) and len(set(months)) == len(months)
    for month in months:
        assert date.fromisoformat(f"{month}-01").isoformat()[:7] == month          # "YYYY-MM"
    assert set(months) <= {peak[:7] for peak in PEAKS}, "a name for a month no listed fall peaked in"
    assert len({peak[:7] for peak in PEAKS}) == len(PEAKS)                           # so a month is one fall
    for name, source in names.values():
        assert name and len(name) <= 40 and source


def test_fed_turns_parse_and_are_dated_once_by_the_fed():
    raw = rows(TURNS)
    turns = mh.load_fed_turns()                            # a date there twice, or an unknown kind, stops the loader
    assert len(turns) == len(raw)
    days = [row["date"] for row in raw]
    assert days == sorted(days) and len(set(days)) == len(days)
    for row in raw:
        assert date.fromisoformat(row["date"]).isoformat() == row["date"]            # "YYYY-MM-DD"
        assert row["date"] >= mh.FIRST_SESSION                                       # an earlier one is never listed
        assert date.fromisoformat(row["date"]).weekday() < 5, row                    # the Committee acts on a weekday
        assert row["kind"] in mh.TURN_KINDS
        assert host(row["source"]).endswith(FED_HOSTS), row
    assert {turn["kind"] for turn in turns} == set(mh.TURN_KINDS)                    # both kinds are there


def test_no_two_turns_stand_a_few_days_apart():
    # a turn needs two moves the other way before it, so at least two more decisions lie between one turn and the
    # next: two rows inside a month are one turn entered twice, by the day of the statement and by the day after
    # (the day the new target took effect, which is how the Board's own table dates the changes since 2015)
    days = [date.fromisoformat(turn["date"]) for turn in mh.load_fed_turns()]
    for earlier, later in zip(days, days[1:]):
        assert (later - earlier).days > 30, f"{earlier} and {later}"

"""Earnings-day reactions (derive/reactions.py, migration 0041), the pure part: which session a report is read on,
and a move between two closes. The engine's build and the view are in tests/test_views.py. Every close is made up."""
from financial_data_collector.derive import reactions as R

BARS = [("2026-10-22", 100.0, 0.0, 1.0), ("2026-10-23", 99.0, 0.0, 1.0), ("2026-10-26", 92.07, 0.0, 1.0)]
DATES = [b[0] for b in BARS]


def test_the_session_a_report_is_read_on():
    assert R.reaction_date(DATES, "2026-10-23", "before_open") == "2026-10-23"
    assert R.reaction_date(DATES, "2026-10-23", "during") == "2026-10-23"
    assert R.reaction_date(DATES, "2026-10-23", "after_close") == "2026-10-26"      # the weekend has no close
    assert R.reaction_date(DATES, "2026-10-23", None) == "2026-10-26"               # only the day known: as after
    assert R.reaction_date(DATES, "2026-10-24", "during") is None                   # a Saturday
    assert R.reaction_date(DATES, "2026-10-24", "after_close") == "2026-10-26"
    assert R.reaction_date(DATES, "2026-10-26", "after_close") is None              # no session after it yet
    assert R.reaction_date([], "2026-10-23", None) is None


def test_a_move_is_on_the_later_days_share_basis_and_never_from_a_held_close():
    split = [("2026-10-22", 400.0, 0.0, 1.0), ("2026-10-23", 200.0, 0.0, 2.0), ("2026-10-26", 51.0, 0.0, 4.0)]
    dates = [b[0] for b in split]
    assert R.move_between(split, dates, "2026-10-23", "2026-10-26") == 0.02        # 200 is 50 after the 4-for-1
    assert R.move_between(split, dates, "2026-10-22", "2026-10-26") == 0.02        # 400 is 50 after both splits
    assert R.move_between(split, dates, "2026-10-22", "2026-10-23") == 0.0         # the later split is not its own
    assert R.move_between(BARS, DATES, "2026-10-23", "2026-10-26") == -0.07
    assert R.move_between(BARS, DATES, "2026-10-23", "2026-10-26", {"2026-10-23"}) is None
    assert R.move_between(BARS, DATES, "2026-10-23", "2026-10-26", {"2026-10-26"}) is None
    assert R.move_between(BARS, DATES, "2026-10-23", "2026-10-26", {"2026-10-22"}) == -0.07     # another day's hold
    assert R.move_between(BARS, DATES, "2026-10-24", "2026-10-26") is None         # no close that day
    assert R.move_between(BARS, DATES, "2026-10-26", "2026-10-26") is None
    assert R.move_between([("2026-10-22", 0.0, 0.0, 1.0), ("2026-10-23", 5.0, 0.0, 1.0)],
                          ["2026-10-22", "2026-10-23"], "2026-10-22", "2026-10-23") is None


def test_every_report_gets_a_row_in_its_order():
    market = [("2026-10-23", 400.0, 0.0, 1.0), ("2026-10-26", 396.0, 0.0, 1.0)]
    got = R.build([("2026-10-23", "after_close"), ("2026-10-22", "during"), ("2026-11-20", None)], BARS, (), market)
    assert got == [("2026-10-23", "after_close", "2026-10-26", -0.07, -0.01),
                   ("2026-10-22", "during", "2026-10-22", None, None),            # the first close: nothing before it
                   ("2026-11-20", None, None, None, None)]
    assert R.build([], BARS) == [] and R.build([("2026-10-23", "during")], []) == [("2026-10-23", "during", None, None,
                                                                                    None)]

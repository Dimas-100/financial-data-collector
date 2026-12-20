"""Pick outcomes (opportunity system plan 2, task 10): every call of the picks journal, add or pass, scored against
the configured benchmark at 6 and 12 months on adjusted (total-return) closes; a journal line typed wrong is named by
its number and skipped, never fatal and never quoted."""
import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import outcomes as O
from financial_data_collector.models import JournalCall, PriceBar
from financial_data_collector.store import Store

GOOD = {"date": "2026-01-15", "ticker": "AAPL", "band": "cheap", "close": 100.0, "call": "pass",
        "reason": "MY OWN WORDS", "moat": 2, "predictability": 3, "seen_summary": False}
CLOSES = {"AAPL": [("2026-01-15", 100.0), ("2026-07-15", 110.0), ("2027-01-15", 120.0)],
          "SPY": [("2026-01-15", 400.0), ("2026-07-15", 420.0), ("2027-01-15", 440.0)]}


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    yield s
    s.close()


def _journal(tmp_path, *lines) -> Path:
    p = tmp_path / "picks.jsonl"
    p.write_text("\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines) + "\n", encoding="utf-8")
    return p


def test_read_journal_keeps_the_calls_and_names_each_bad_line(tmp_path):
    p = _journal(tmp_path, GOOD, "{not json", dict(GOOD, date="01/15/2026"), dict(GOOD, call="hold"),
                 dict(GOOD, seen_summary="yes"), {k: v for k, v in GOOD.items() if k != "ticker"}, "", dict(GOOD, ticker="ko"))
    calls, problems = O.read_journal(p)
    assert [(c.line_no, c.symbol, c.call, c.band) for c in calls] == [(1, "AAPL", "pass", "cheap"), (8, "KO", "pass", "cheap")]
    assert [n for n, _ in problems] == [2, 3, 4, 5, 6]
    assert not any("MY OWN WORDS" in why or "hold" in why for _, why in problems)


def test_a_call_after_reading_the_thesis_counts(tmp_path):
    p = _journal(tmp_path, dict(GOOD, seen_summary=True), dict(GOOD, ticker="KO", seen_summary="yes"),
                 dict(GOOD, ticker="MSFT", seen_summary=1))
    calls, problems = O.read_journal(p)
    assert [(c.line_no, c.symbol) for c in calls] == [(1, "AAPL")]
    assert [n for n, _ in problems] == [2, 3]
    assert all("seen_summary must be true or false" in why for _, why in problems)


def test_each_problem_names_its_line_and_field_and_never_a_value(tmp_path):
    p = _journal(tmp_path, dict(GOOD, date="2026-02-30", call="BUY IT", seen_summary="no", reason="SECRET"),
                 [1, 2], dict(GOOD, ticker=7), dict(GOOD, band="cheapish"))
    calls, problems = O.read_journal(p)
    assert dict(problems)[1].startswith("line 1: ") and all(f in dict(problems)[1] for f in ("date", "call", "seen_summary"))
    assert dict(problems)[2] == "line 2: not a JSON object" and dict(problems)[3].startswith("line 3: ticker")
    assert not any(v in why for _, why in problems for v in ("2026-02-30", "BUY IT", "SECRET", "no,", "7"))
    assert [(c.line_no, c.band) for c in calls] == [(4, None)]          # a band not on the list is dropped, not fatal


def test_a_close_too_large_to_be_a_number_is_a_problem_of_its_line_not_a_crash(tmp_path):
    huge = json.dumps(GOOD).replace("100.0", "1" + "0" * 400)          # a whole number no float can hold
    p = _journal(tmp_path, huge, dict(GOOD, ticker="KO", close=41.5), dict(GOOD, ticker="MSFT", close="41.5"),
                 dict(GOOD, ticker="NVDA", close=-3), dict(GOOD, ticker="AMZN", close=True))
    calls, problems = O.read_journal(p)
    assert [(c.symbol, c.close) for c in calls] == [("KO", 41.5), ("MSFT", None), ("NVDA", None), ("AMZN", None)]
    assert problems == [(1, "line 1: close must be a number a price could be")]      # named by its field, never its value


def test_a_journal_that_is_not_utf8_is_one_problem_at_line_zero(tmp_path):
    p = tmp_path / "picks.jsonl"
    p.write_bytes(b'{"ticker": "\xff\xfe"}\n')
    assert O.read_journal(p) == ([], [(0, "line 0: file is not UTF-8 text")])


def test_a_call_is_scored_at_six_and_twelve_months_against_the_benchmark():
    rows = {r.horizon_months: r for r in O.pick_outcomes([JournalCall(1, "2026-01-15", "AAPL", "pass", "cheap")],
                                                         lambda s: CLOSES.get(s, []), "SPY")}
    assert (rows[6].status, rows[6].ret, rows[6].benchmark_ret) == ("scored", pytest.approx(0.10), pytest.approx(0.05))
    assert (rows[12].start_date, rows[12].end_date, rows[12].ret) == ("2026-01-15", "2027-01-15", pytest.approx(0.20))


def test_a_call_whose_horizon_has_not_come_is_not_yet():
    short = {s: c[:2] for s, c in CLOSES.items()}
    rows = {r.horizon_months: r for r in O.pick_outcomes([JournalCall(1, "2026-01-15", "AAPL", "add", None)],
                                                         lambda s: short.get(s, []), "SPY")}
    assert (rows[6].status, rows[12].status, rows[12].ret) == ("scored", "not_yet", None)
    assert (rows[12].start_date, rows[12].end_date, rows[12].benchmark_ret) == ("2026-01-15", None, None)


def test_not_yet_until_the_benchmark_too_has_a_close_past_the_horizon():
    closes = {"AAPL": CLOSES["AAPL"], "SPY": CLOSES["SPY"][:1] + [("2026-07-14", 419.0)]}
    (six, _) = O.pick_outcomes([JournalCall(1, "2026-01-15", "AAPL", "pass", None)], lambda s: closes.get(s, []), "SPY")
    assert (six.status, six.ret) == ("not_yet", None)


def test_a_horizon_on_a_weekend_reads_the_close_before_it():
    closes = {"AAPL": [("2025-08-14", 50.0), ("2026-02-13", 55.0), ("2026-02-16", 60.0)],
              "SPY": [("2025-08-14", 400.0), ("2026-02-13", 404.0), ("2026-02-16", 410.0)]}
    (six, _) = O.pick_outcomes([JournalCall(1, "2025-08-14", "AAPL", "pass", None)], lambda s: closes.get(s, []), "SPY")
    assert (six.end_date, six.ret) == ("2026-02-13", pytest.approx(0.10))          # 2026-02-14 is a Saturday
    assert six.benchmark_ret == pytest.approx(0.01)                                # 404 / 400 - 1, the same Friday


def test_months_clamp_to_a_short_months_end_and_an_unpriced_name_says_so():
    assert O.add_months("2025-08-31", 6) == "2026-02-28"
    assert (O.add_months("2023-08-31", 6), O.add_months("2026-01-31", 1), O.add_months("2026-07-15", 12)) == \
           ("2024-02-29", "2026-02-28", "2027-07-15")
    rows = O.pick_outcomes([JournalCall(1, "2026-01-15", "ZZZZ", "pass", None)], lambda s: CLOSES.get(s, []), "SPY")
    assert {r.status for r in rows} == {"no_prices"}
    assert all((r.start_date, r.end_date, r.ret, r.benchmark_ret) == (None, None, None, None) for r in rows)


def test_six_months_from_the_31st_clamps_and_scores_on_the_last_close_before_it():
    closes = {"AAPL": [("2025-08-29", 80.0), ("2026-02-27", 88.0), ("2026-03-02", 90.0)],
              "SPY": [("2025-08-29", 500.0), ("2026-02-27", 510.0), ("2026-03-02", 515.0)]}
    (six, _) = O.pick_outcomes([JournalCall(1, "2025-08-31", "AAPL", "add", None)], lambda s: closes.get(s, []), "SPY")
    # the call is on a Sunday (start: Friday 08-29); its horizon is 2026-02-28, a Saturday (end: Friday 02-27)
    assert (six.start_date, six.end_date, six.ret, six.benchmark_ret) == \
           ("2025-08-29", "2026-02-27", pytest.approx(0.10), pytest.approx(0.02))


def test_passes_are_scored_exactly_like_adds():
    as_pass, as_add = (O.pick_outcomes([JournalCall(1, "2026-01-15", "AAPL", c, "usual")], lambda s: CLOSES.get(s, []),
                                       "SPY") for c in ("pass", "add"))
    assert [dataclasses.replace(r, call="add") for r in as_pass] == as_add


def test_the_benchmark_is_measured_over_the_same_two_dates_as_the_name():
    # AAPL has no close on the call day or on the horizon: it is measured 01-14 to 07-14, and so is SPY, even though
    # SPY has closes on 01-15 and 07-15 (taking those would measure SPY over different days than the name)
    closes = {"AAPL": [("2026-01-14", 100.0), ("2026-07-14", 110.0), ("2026-07-16", 111.0)],
              "SPY": [("2026-01-14", 400.0), ("2026-01-15", 300.0), ("2026-07-14", 440.0), ("2026-07-15", 999.0),
                      ("2026-07-16", 441.0)]}
    (six, _) = O.pick_outcomes([JournalCall(1, "2026-01-15", "AAPL", "pass", None)], lambda s: closes.get(s, []), "SPY")
    assert (six.start_date, six.end_date, six.ret, six.benchmark_ret) == \
           ("2026-01-14", "2026-07-14", pytest.approx(0.10), pytest.approx(0.10))


def test_rows_come_in_call_order_then_horizon_and_carry_their_sources():
    rows = O.pick_outcomes([JournalCall(3, "2026-01-15", "AAPL", "pass", None), JournalCall(1, "2026-01-15", "SPY",
                                                                                            "add", None)],
                           lambda s: CLOSES.get(s, []), "SPY")
    assert [(r.line_no, r.horizon_months) for r in rows] == [(3, 6), (3, 12), (1, 6), (1, 12)]
    kinds = [s["kind"] for s in rows[0].sources]
    assert "feed" in kinds and "config" in kinds and rows[0].sources[0]["ref"] == "line 3"


# ---- the store-backed run --------------------------------------------------------------------------------------

def _content(tmp_path: Path, *lines) -> Path:
    """An investing content folder whose journal/picks.jsonl holds `lines`."""
    content = tmp_path / "investing"
    (content / "journal").mkdir(parents=True)
    (content / "journal" / "picks.jsonl").write_text(
        "\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines) + "\n", encoding="utf-8")
    return content


def _cfg(tmp_path: Path, content: Path | None, benchmark: str | None = "SPY") -> C.Config:
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)
    return dataclasses.replace(cfg, investing_dir=content, scoreboard=C.ScoreboardSettings(benchmark=benchmark))


def _bars(store: Store, symbol: str, *bars: tuple) -> None:
    store.write_prices(symbol, [PriceBar(d, c, c, div, 1.0) for d, c, div in bars], "tiingo")   # no time: final


def _worked_example(store: Store) -> None:
    # AAPL: 100 on the call day; 108 the day before its ex-dividend date; on the ex-date it closes at 105 and pays 3.
    # Total return by hand: the 3 reinvested at the ex-date's 105 buys 3/105 of a share, so one share bought at 100
    # is 1 + 3/105 shares worth (1 + 3/105) x 105 = 108 on 07-15: +8%. The adjusted closes say the same: every close
    # before the ex-date is scaled by (108 - 3) / 108, so 01-15 adjusts to 97.2222 and 105 / 97.2222 - 1 = 0.08.
    _bars(store, "AAPL", ("2026-01-15", 100.0, 0.0), ("2026-07-14", 108.0, 0.0), ("2026-07-15", 105.0, 3.0))
    # SPY: 400 -> 420 over the same two dates, no dividend: +5%.
    _bars(store, "SPY", ("2026-01-15", 400.0, 0.0), ("2026-07-14", 410.0, 0.0), ("2026-07-15", 420.0, 0.0))


def test_run_publishes_outcomes_and_problems_read_only(store: Store, tmp_path: Path):
    _worked_example(store)
    content = _content(tmp_path, GOOD, dict(GOOD, date="2026-13-01", reason="PRIVATE"), dict(GOOD, ticker="ZZZZ"))
    rep = O.run(store, _cfg(tmp_path, content))
    assert rep == O.OutcomesReport(calls=2, scored=1, problems=1, skipped=None)
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        cols = [r[1] for r in ro.execute("PRAGMA table_info(pick_outcomes)")]
        assert cols == ["line_no", "call_date", "symbol", "call", "band", "horizon_months", "start_date", "end_date",
                        "ret", "benchmark", "benchmark_ret", "status", "sources"]
        rows = ro.execute("SELECT line_no, symbol, call, band, horizon_months, start_date, end_date, ret, benchmark, "
                          "benchmark_ret, status FROM pick_outcomes ORDER BY line_no, horizon_months").fetchall()
        assert [r[:7] for r in rows] == [(1, "AAPL", "pass", "cheap", 6, "2026-01-15", "2026-07-15"),
                                         (1, "AAPL", "pass", "cheap", 12, "2026-01-15", None),
                                         (3, "ZZZZ", "pass", "cheap", 6, None, None),
                                         (3, "ZZZZ", "pass", "cheap", 12, None, None)]
        assert rows[0][7] == pytest.approx(0.08, abs=1e-5) and rows[0][8:] == ("SPY", pytest.approx(0.05), "scored")
        assert [r[10] for r in rows[1:]] == ["not_yet", "no_prices", "no_prices"]
        assert ro.execute("SELECT line_no, problem FROM pick_problems").fetchall() == [(2, "line 2: date must be a date written YYYY-MM-DD")]
        assert "PRIVATE" not in json.dumps(ro.execute("SELECT * FROM pick_outcomes").fetchall())
    finally:
        ro.close()


def test_run_reads_held_closes_as_missing(store: Store, tmp_path: Path):
    _worked_example(store)
    store.check_record("closes", [Finding("closes", "AAPL", "close", "2026-07-15", "2026-07-15", "hold", "bad close")],
                       "2026-07-16T00:00:00Z")
    O.run(store, _cfg(tmp_path, _content(tmp_path, GOOD)))
    row = store.query("SELECT end_date, ret FROM pick_outcomes WHERE horizon_months = 6")[0]
    # the held 07-15 close is left out: AAPL has no close on or after the horizon, so nothing is scored yet
    assert tuple(row) == (None, None)


def test_a_second_run_with_nothing_new_rewrites_no_row(store: Store, tmp_path: Path):
    _worked_example(store)
    cfg = _cfg(tmp_path, _content(tmp_path, GOOD, "{bad"))
    O.run(store, cfg)

    def snap():
        return ([tuple(r) for r in store.query("SELECT rowid, * FROM pick_outcomes_raw ORDER BY rowid")],
                [tuple(r) for r in store.query("SELECT rowid, * FROM pick_problems_raw ORDER BY rowid")])

    before = snap()
    assert before[0] and before[1]
    O.run(store, cfg)
    assert snap() == before


def test_run_skips_without_a_benchmark_and_keeps_its_rows(store: Store, tmp_path: Path):
    _worked_example(store)
    content = _content(tmp_path, GOOD, "{bad")
    O.run(store, _cfg(tmp_path, content))
    kept = ([tuple(r) for r in store.query("SELECT * FROM pick_outcomes_raw")],
            [tuple(r) for r in store.query("SELECT * FROM pick_problems_raw")])
    assert kept[0] and kept[1]
    rep = O.run(store, _cfg(tmp_path, content, benchmark=None))
    assert rep == O.OutcomesReport(calls=0, scored=0, problems=0, skipped="no [scoreboard] benchmark")
    (content / "journal" / "picks.jsonl").unlink()
    assert O.run(store, _cfg(tmp_path, content)).skipped == "no journal file"
    assert O.run(store, _cfg(tmp_path, None)).skipped == "no journal file"
    assert ([tuple(r) for r in store.query("SELECT * FROM pick_outcomes_raw")],
            [tuple(r) for r in store.query("SELECT * FROM pick_problems_raw")]) == kept


def test_a_problem_fixed_in_the_journal_leaves_the_problems_view(store: Store, tmp_path: Path):
    _worked_example(store)
    content = _content(tmp_path, GOOD, "{bad")
    O.run(store, _cfg(tmp_path, content))
    assert store.query("SELECT COUNT(*) FROM pick_problems")[0][0] == 1
    (content / "journal" / "picks.jsonl").write_text(json.dumps(GOOD) + "\n", encoding="utf-8")
    O.run(store, _cfg(tmp_path, content))
    assert store.query("SELECT COUNT(*) FROM pick_problems")[0][0] == 0
    assert store.query("SELECT COUNT(*) FROM pick_outcomes")[0][0] == 2

"""The stock against its sector fund and the market, by window and since its thesis was last reviewed
(derive/relative.py, derive/thesis_dates.py, migration 0046).

Every return is on the closes `derive/shape.py` reads (the engine's held-adjusted final closes). Every symbol, date,
price and file here is made up.
"""
import dataclasses
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import engine, relative, thesis_dates
from financial_data_collector.models import PriceBar
from financial_data_collector.store import COUNT_TABLES, Store

NOW_S = "2026-10-30T12:00:00Z"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
FETCHED = NOW                                                      # after every bar's close below: all final
END = "2026-10-29"                                                 # a Thursday

COLUMNS = ["symbol", "window", "start_date", "end_date", "ret", "sector_fund", "sector_ret", "market_fund",
           "market_ret", "market_part", "sector_part", "company_part", "as_of"]


def _weekdays(end: str, n: int) -> list[str]:
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


# ---- the windows and the returns (pure) --------------------------------------------------------------------------------

def test_the_windows_are_bars_back_then_the_year_and_the_review():
    assert relative.WINDOWS == {"1D": 1, "1W": 5, "1M": 21, "3M": 63, "6M": 126, "1Y": 252}
    assert relative.window_starts(END) == {**relative.WINDOWS, "YTD": "2025-12-31"}
    assert list(relative.window_starts(END, "2026-09-18")) == ["1D", "1W", "1M", "3M", "6M", "1Y", "YTD",
                                                                "SINCE_REVIEW"]
    assert relative.window_starts(END, "2026-09-18")["SINCE_REVIEW"] == "2026-09-18"
    assert relative.window_starts("2027-01-04")["YTD"] == "2026-12-31"


DATES7 = _weekdays(END, 7)               # 10-21 .. 10-29: the 1W start (5 bars back) is 10-22, the 1D start 10-28
STOCK7 = [99.0, 100.0, 101.0, 102.0, 103.0, 104.0, 106.0]
SPY7 = [399.0, 400.0, 401.0, 401.0, 402.0, 402.0, 404.0]
XLK7 = [199.0, 200.0, 201.0, 202.0, 202.0, 203.0, 206.0]


def _series(dates, closes):
    return list(zip(dates, closes))


def test_one_day_and_one_week_by_hand_against_spy_and_xlk():
    rows = relative.moves(_series(DATES7, STOCK7), ("SPY", _series(DATES7, SPY7)), ("XLK", _series(DATES7, XLK7)),
                          relative.window_starts(END))
    # 1D: 106/104 - 1, 206/203 - 1, 404/402 - 1, each to six places; the parts from those.
    # 1W: 106/100 - 1 = 6%, 206/200 - 1 = 3%, 404/400 - 1 = 1%: market 1%, sector 3 - 1 = 2%, company 6 - 3 = 3%.
    # 1M and longer need more closes, and no close is dated in the year before: those windows are left out.
    assert rows == [
        ("1D", "2026-10-28", END, 0.019231, "XLK", 0.014778, "SPY", 0.004975, 0.004975, 0.009803, 0.004453),
        ("1W", "2026-10-22", END, 0.06, "XLK", 0.03, "SPY", 0.01, 0.01, 0.02, 0.03),
    ]


def test_the_engines_bar_shape_is_read_too():
    """The engine passes (date, adjusted close, 0.0, 1.0, source, fetched_at) bars; only the first two are read."""
    def bars(dates, closes):
        return [(d, c, 0.0, 1.0, "tiingo", NOW_S) for d, c in zip(dates, closes)]
    assert relative.moves(bars(DATES7, STOCK7), ("SPY", bars(DATES7, SPY7)), ("XLK", bars(DATES7, XLK7)),
                          relative.window_starts(END)) == relative.moves(
        _series(DATES7, STOCK7), ("SPY", _series(DATES7, SPY7)), ("XLK", _series(DATES7, XLK7)),
        relative.window_starts(END))


def _wavy(n: int, base: float, step: float, swing: float, period: float) -> list[float]:
    return [round(base + step * i + swing * math.sin(i / period), 2) for i in range(n)]


def test_the_three_parts_sum_to_the_return_in_every_window():
    dates = _weekdays(END, 300)
    stock = _series(dates, _wavy(300, 100, 0.07, 9, 7))
    spy = _series(dates, _wavy(300, 400, 0.10, 12, 11))
    xlk = _series(dates, _wavy(300, 200, 0.09, 10, 5))
    rows = relative.moves(stock, ("SPY", spy), ("XLK", xlk), relative.window_starts(END, "2026-09-18"))
    assert [r[0] for r in rows] == ["1D", "1W", "1M", "3M", "6M", "1Y", "YTD", "SINCE_REVIEW"]
    closes = dict(stock)
    for (window, start, end, ret, sfund, sret, mfund, mret, mpart, spart, cpart) in rows:
        assert end == END and (sfund, mfund) == ("XLK", "SPY")
        assert ret == round(closes[END] / closes[start] - 1, 6)
        assert mpart == mret
        assert spart == pytest.approx(sret - mret, abs=1e-12)
        assert cpart == pytest.approx(ret - sret, abs=1e-12)
        assert mpart + spart + cpart == pytest.approx(ret, abs=1e-12)
    by = {r[0]: r for r in rows}
    assert by["1M"][1] == dates[-22] and by["1Y"][1] == dates[-253]
    assert by["YTD"][1] == "2025-12-31" and by["SINCE_REVIEW"][1] == "2026-09-18"


def test_a_fund_with_no_sector_fund_is_measured_against_the_market_alone():
    rows = relative.moves(_series(DATES7, STOCK7), ("SPY", _series(DATES7, SPY7)), None, relative.window_starts(END))
    assert rows == [
        ("1D", "2026-10-28", END, 0.019231, None, None, "SPY", 0.004975, 0.004975, None, 0.014256),
        ("1W", "2026-10-22", END, 0.06, None, None, "SPY", 0.01, 0.01, None, 0.05),
    ]
    for r in rows:
        assert r[8] + r[10] == pytest.approx(r[3], abs=1e-12)          # market part + company part = the return


def test_the_year_to_date_starts_at_the_last_close_of_the_year_before():
    # New Year's Day is no session: the year opens on 2 January, and its start is 31 December's close.
    dates = ["2025-12-29", "2025-12-30", "2025-12-31", "2026-01-02", "2026-01-05"]
    stock, spy = [50.0, 51.0, 52.0, 53.0, 55.0], [400.0, 401.0, 402.0, 404.0, 406.02]
    windows = relative.window_starts(dates[-1])
    (ytd,) = [r for r in relative.moves(_series(dates, stock), ("SPY", _series(dates, spy)), None, windows)
              if r[0] == "YTD"]
    assert ytd[:4] == ("YTD", "2025-12-31", "2026-01-05", round(55 / 52 - 1, 6))
    assert ytd[7] == round(406.02 / 402 - 1, 6) == 0.01
    # A year whose 31 December falls on a Saturday: its last session, Friday the 30th, is the start.
    dates = ["2022-12-28", "2022-12-29", "2022-12-30", "2023-01-03", "2023-01-04"]
    (ytd,) = [r for r in relative.moves(_series(dates, stock), ("SPY", _series(dates, spy)), None,
                                        relative.window_starts(dates[-1])) if r[0] == "YTD"]
    assert ytd[1:3] == ("2022-12-30", "2023-01-04")
    # No close in the year before (a listing of this year): no YTD row.
    assert "YTD" not in [r[0] for r in relative.moves(_series(dates[3:], stock[3:]),
                                                      ("SPY", _series(dates[3:], spy[3:])), None,
                                                      relative.window_starts(dates[-1]))]


def test_since_review_starts_at_the_last_close_on_or_before_the_review():
    dates = ["2026-09-16", "2026-09-17", "2026-09-18", "2026-09-21", "2026-09-22"]
    stock, spy = [80.0, 81.0, 82.0, 84.0, 86.1], [500.0, 501.0, 502.0, 503.0, 504.0]

    def since(reviewed):
        rows = relative.moves(_series(dates, stock), ("SPY", _series(dates, spy)), None,
                              relative.window_starts(dates[-1], reviewed))
        return next((r for r in rows if r[0] == "SINCE_REVIEW"), None)

    assert since("2026-09-18")[1:4] == ("2026-09-18", "2026-09-22", round(86.1 / 82 - 1, 6))
    assert since("2026-09-19")[1] == "2026-09-18"                   # a Saturday review: Friday's close
    assert since("2026-09-01") is None                              # before the first close
    assert since("2026-09-22")[1:4] == ("2026-09-22", "2026-09-22", 0.0)     # reviewed on the last close: nothing yet
    assert since(None) is None


def test_a_window_missing_a_close_of_any_symbol_present_is_left_out():
    spy = [(d, c) for d, c in _series(DATES7, SPY7) if d != "2026-10-22"]       # the market lacks the 1W start
    rows = relative.moves(_series(DATES7, STOCK7), ("SPY", spy), ("XLK", _series(DATES7, XLK7)),
                          relative.window_starts(END))
    assert [r[0] for r in rows] == ["1D"]
    xlk = _series(DATES7[:-1], XLK7[:-1])                                       # the sector fund lacks the end
    assert relative.moves(_series(DATES7, STOCK7), ("SPY", _series(DATES7, SPY7)), ("XLK", xlk),
                          relative.window_starts(END)) == []
    zero = [(d, 0.0 if d == "2026-10-28" else c) for d, c in _series(DATES7, SPY7)]   # a close not above zero
    assert [r[0] for r in relative.moves(_series(DATES7, STOCK7), ("SPY", zero), None,
                                         relative.window_starts(END))] == ["1W"]
    assert relative.moves([], ("SPY", _series(DATES7, SPY7)), None, relative.window_starts(END)) == []
    assert relative.moves(_series(DATES7[-1:], STOCK7[-1:]), ("SPY", _series(DATES7, SPY7)), None,
                          relative.window_starts(END)) == []


# ---- the thesis's last review, read off investing's frontmatter (read-only) ------------------------------------------

THESIS = """---
ticker: {ticker}
asset_type: stock
accounts: [brokerage]
thesis_status: active
last_reviewed: {reviewed}
conviction: medium
---

# {ticker}

Invented text.
"""


def _thesis(content: Path, stem: str, reviewed: str = "2026-09-18", text: str | None = None) -> Path:
    folder = content / "theses"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}.md"
    path.write_text(text if text is not None else THESIS.format(ticker=stem, reviewed=reviewed), encoding="utf-8")
    return path


def test_thesis_dates_reads_each_theses_last_review(tmp_path):
    content = tmp_path / "investing"
    _thesis(content, "ABC")
    _thesis(content, "BRK.B", '"2026-11-03"  # quoted, with a comment')
    _thesis(content, "MSFT", "2026-11-09 # a comment")
    _thesis(content, "_template_stock", "2026-01-01")                  # a template: not a name
    _thesis(content, "README", "2026-01-01")
    _thesis(content, "lower", "2026-01-01")                            # no ticker names it
    _thesis(content, "KO", "2026-13-45")                               # no such day
    _thesis(content, "PG", "Sept 18")                                  # not a date
    _thesis(content, "XOM", "")                                        # empty
    _thesis(content, "JNJ", text="# JNJ\n\nlast_reviewed: 2026-09-18\n")          # no frontmatter
    _thesis(content, "PEP", text="---\nticker: PEP\nconviction: low\n---\n\nlast_reviewed: 2026-09-18\n")
    _thesis(content, "WMT", text="---\nticker: WMT\nlast_reviewed: 2026-09-18\n")   # never closed
    (content / "theses" / "V.md").write_bytes(b"---\nticker: V\nlast_reviewed: 2026-10-02\nnote: \xff\xfe\n---\n")
    (content / "theses" / "HD.txt").write_text("---\nlast_reviewed: 2026-10-02\n---\n", encoding="utf-8")
    (content / "theses" / "MA.md").mkdir()                             # a folder, not a file
    assert thesis_dates.read(content) == {"ABC": "2026-09-18", "BRK.B": "2026-11-03", "MSFT": "2026-11-09",
                                          "V": "2026-10-02"}


def test_thesis_dates_without_a_folder_is_nothing(tmp_path):
    assert thesis_dates.read(None) == {}
    assert thesis_dates.read(tmp_path / "nowhere") == {}
    (tmp_path / "investing").mkdir()
    assert thesis_dates.read(tmp_path / "investing") == {}             # no theses folder


def test_a_byte_order_mark_does_not_hide_the_frontmatter(tmp_path):
    content = tmp_path / "investing"
    path = _thesis(content, "ABC")
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert thesis_dates.read(content) == {"ABC": "2026-09-18"}


# ---- the engine step publishes them -----------------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    return dataclasses.replace(C.load_config(tmp_path), investing_dir=None)


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path)
    yield s
    s.close()


DATES = _weekdays(END, 300)


def _symbol(store: Store, symbol: str, closes: list[float], *, dates: list[str] = DATES, asset_type: str = "stock",
            sector: str | None = None, dividends: dict[str, float] | None = None,
            splits: dict[str, float] | None = None) -> None:
    dividends, splits = dividends or {}, splits or {}
    store.upsert_security(symbol, asset_type=asset_type, first_seen="2016-01-01")
    store.write_prices(symbol, [PriceBar(d, c, c, dividends.get(d, 0.0), splits.get(d, 1.0))
                                for d, c in zip(dates, closes)], "tiingo", fetched_at=FETCHED)
    if sector:
        store.set_sector(symbol, sector, "test")


def _benchmarks(store: Store) -> None:
    _symbol(store, "SPY", _wavy(300, 400, 0.10, 12, 11), asset_type="etf")
    _symbol(store, "XLK", _wavy(300, 200, 0.09, 10, 5), asset_type="etf")
    store.mark_benchmarks(["SPY", "XLK"])


def _cover(store: Store, derive_id: str = "r1") -> None:
    store.log_run(derive_id, "derive", "ok", 0, "", NOW_S, NOW_S, "manual")
    store.check_log_run(f"c-{derive_id}", started_at=NOW_S, finished_at="2026-10-30T12:05:00Z",
                        derive_run_id=derive_id, checks_run=8, holds=0, warns=0, error=None)


def _holds(store: Store, *held: tuple[str, str, str | None]) -> None:
    """The closes check's open holds, exactly `held` ((symbol, date_from, date_to) each): a check run records all it
    found at once and clears the rest."""
    store.check_record("closes", [Finding("closes", symbol, "close", date_from, date_to, "hold", "a bad close")
                                  for symbol, date_from, date_to in held], NOW_S)


def _rows(store: Store, symbol: str) -> dict[str, dict]:
    return {r["window"]: dict(r) for r in store.query(
        f"SELECT {', '.join(COLUMNS)} FROM relative_moves WHERE symbol = ?", (symbol,))}


def _journal(content: Path, *calls: tuple[str, str]) -> None:
    (content / "journal").mkdir(parents=True, exist_ok=True)
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": day, "ticker": ticker, "call": "add", "band": "usual", "reason": "INVENTED", "moat": 2,
         "predictability": 3, "seen_summary": False}) + "\n" for day, ticker in calls), encoding="utf-8")


def test_the_view_serves_these_columns_and_its_table_is_counted(store):
    assert [r[1] for r in store.query("PRAGMA table_info(relative_moves)")] == COLUMNS
    assert store.query("SELECT type FROM sqlite_master WHERE name = 'relative_moves'")[0][0] == "view"
    assert "relative_moves_raw" in COUNT_TABLES and "relative_moves_raw" in store.counts()


def test_the_engine_publishes_each_window_against_the_sector_fund_and_the_market(store, cfg):
    _benchmarks(store)
    _symbol(store, "ABC", _wavy(300, 100, 0.07, 9, 7), sector="Technology")
    _cover(store)
    rep = engine.run(store, cfg, now=NOW)
    rows = _rows(store, "ABC")
    assert set(rows) == {"1D", "1W", "1M", "3M", "6M", "1Y", "YTD"}           # no thesis read: no SINCE_REVIEW
    expected = relative.moves(
        engine.held_adjusted_bars(store.final_bars("ABC"), []),
        ("SPY", engine.held_adjusted_bars(store.final_bars("SPY"), [])),
        ("XLK", engine.held_adjusted_bars(store.final_bars("XLK"), [])), relative.window_starts(END))
    assert {w: tuple(r[c] for c in COLUMNS[1:-1]) for w, r in rows.items()} == {r[0]: r for r in expected}
    assert {r["as_of"] for r in rows.values()} == {END} and rows["1W"]["start_date"] == DATES[-6]
    assert (rows["1D"]["sector_fund"], rows["1D"]["market_fund"]) == ("XLK", "SPY")
    assert rep.relative == 7
    assert _rows(store, "SPY") == {} and _rows(store, "XLK") == {}          # a benchmark only is not scored


def test_a_split_or_a_dividend_inside_a_window_is_taken_out_as_shape_takes_it_out(store, cfg):
    _benchmarks(store)
    closes = _wavy(300, 100, 0.07, 9, 7)
    traded = [c * 2 if i < 285 else c for i, c in enumerate(closes)]   # a 2-for-1 inside the month, none in the week
    _symbol(store, "ABC", traded, sector="Technology", splits={DATES[285]: 2.0})
    _symbol(store, "DEF", closes, sector="Technology", dividends={DATES[-3]: 1.5})
    _cover(store)
    engine.run(store, cfg, now=NOW)
    abc = _rows(store, "ABC")
    assert abc["1M"]["start_date"] == DATES[-22]
    assert abc["1M"]["ret"] == round(closes[-1] / closes[-22] - 1, 6)       # the split is no -50%
    adjusted = dict((b[0], b[1]) for b in engine.held_adjusted_bars(store.final_bars("DEF"), []))
    week = _rows(store, "DEF")["1W"]
    assert week["ret"] == round(adjusted[END] / adjusted[week["start_date"]] - 1, 6)
    assert week["ret"] > round(closes[-1] / closes[-6] - 1, 6)                # the dividend is in the return


def test_a_fund_with_no_sector_gets_null_sector_columns(store, cfg):
    _benchmarks(store)
    _symbol(store, "VTI", _wavy(300, 250, 0.08, 6, 13), asset_type="etf")
    _cover(store)
    engine.run(store, cfg, now=NOW)
    rows = _rows(store, "VTI")
    assert rows and all(r["sector_fund"] is None and r["sector_ret"] is None and r["sector_part"] is None
                        for r in rows.values())
    for r in rows.values():
        assert r["market_fund"] == "SPY" and r["market_part"] == r["market_ret"]
        assert r["company_part"] == pytest.approx(r["ret"] - r["market_ret"], abs=1e-12)


def test_since_review_is_published_only_for_a_name_past_his_call(store, cfg, tmp_path):
    content = tmp_path / "investing"
    _thesis(content, "ABC", "2026-09-18")
    _thesis(content, "DEF", "2026-09-18")                              # a thesis, and no call of his on it
    _journal(content, ("2026-09-01", "ABC"))
    cfg = dataclasses.replace(cfg, investing_dir=content)
    _benchmarks(store)
    _symbol(store, "ABC", _wavy(300, 100, 0.07, 9, 7), sector="Technology")
    _symbol(store, "DEF", _wavy(300, 60, 0.02, 4, 9), sector="Technology")
    _cover(store)
    engine.run(store, cfg, now=NOW)
    since = _rows(store, "ABC")["SINCE_REVIEW"]
    closes = dict((b[0], b[1]) for b in store.final_bars("ABC"))
    assert (since["start_date"], since["end_date"]) == ("2026-09-18", END)
    assert since["ret"] == round(closes[END] / closes["2026-09-18"] - 1, 6)
    assert since["market_part"] + since["sector_part"] + since["company_part"] == pytest.approx(since["ret"],
                                                                                                abs=1e-12)
    assert "SINCE_REVIEW" not in _rows(store, "DEF") and "1D" in _rows(store, "DEF")
    # Before the day of his call (the clock says late August), the name is not past it yet: the row goes.
    engine.run(store, cfg, now=datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc))
    assert "SINCE_REVIEW" not in _rows(store, "ABC") and "1D" in _rows(store, "ABC")


def test_a_gate_that_raises_loses_only_the_since_review_window(store, cfg, tmp_path, monkeypatch):
    """The window is optional: a his_call gate (or a thesis read) that raises leaves it out and says so in the
    report's note, and every other figure of the run is still built (the sync step adds the note to its message)."""
    from financial_data_collector import sync
    from financial_data_collector.derive import his_call
    content = tmp_path / "investing"
    _thesis(content, "ABC", "2026-09-18")
    _journal(content, ("2026-09-01", "ABC"))
    cfg = dataclasses.replace(cfg, investing_dir=content)
    _benchmarks(store)
    _symbol(store, "ABC", _wavy(300, 100, 0.07, 9, 7), sector="Technology")
    _cover(store)

    def boom(store, cfg):
        raise RuntimeError("an invented   unreadable\njournal")
    monkeypatch.setattr(his_call, "read_gate", boom)
    rep = engine.run(store, cfg, now=NOW)
    assert rep.note == "since review: not measured (RuntimeError: an invented unreadable journal)"
    assert rep.scores > 0 and store.query("SELECT COUNT(*) FROM valuation_scores_raw WHERE symbol = 'ABC'")[0][0]
    rows = _rows(store, "ABC")
    assert set(rows) == {"1D", "1W", "1M", "3M", "6M", "1Y", "YTD"} and rep.relative == 7      # no SINCE_REVIEW
    assert store.query("SELECT COUNT(*) FROM relative_moves WHERE window = 'SINCE_REVIEW'")[0][0] == 0
    assert rep.averages and rep.distances and rep.ranges                     # the rest of the run is built
    _, msg, _ = sync._step_engine(store, cfg, progress=lambda d: None, now=NOW)
    assert "; since review: not measured (RuntimeError: an invented unreadable journal); picks: " in msg, msg
    # A thesis read that raises is the same.
    monkeypatch.undo()

    def unreadable(content_dir):
        raise OSError("an invented disk error")
    monkeypatch.setattr(thesis_dates, "read", unreadable)
    rep = engine.run(store, cfg, now=NOW)
    assert rep.note == "since review: not measured (OSError: an invented disk error)" and rep.relative == 7
    # And with nothing raising there is no note.
    monkeypatch.undo()
    rep = engine.run(store, cfg, now=NOW)
    assert rep.note is None and "SINCE_REVIEW" in _rows(store, "ABC")


def test_no_investing_folder_no_since_review(store, cfg, tmp_path):
    _benchmarks(store)
    _symbol(store, "ABC", _wavy(300, 100, 0.07, 9, 7), sector="Technology")
    _cover(store)
    engine.run(store, cfg, now=NOW)                                    # investing_dir is None
    assert _rows(store, "ABC") and "SINCE_REVIEW" not in _rows(store, "ABC")
    gone = dataclasses.replace(cfg, investing_dir=tmp_path / "nowhere")    # named, and not there
    engine.run(store, gone, now=NOW)
    assert _rows(store, "ABC") and "SINCE_REVIEW" not in _rows(store, "ABC")


def test_a_held_date_is_dropped_as_shape_drops_it(store, cfg):
    _benchmarks(store)
    _symbol(store, "ABC", _wavy(300, 100, 0.07, 9, 7), sector="Technology")
    _holds(store, ("ABC", DATES[-3], DATES[-3]))                       # inside the week
    _cover(store)
    engine.run(store, cfg, now=NOW)
    rows = _rows(store, "ABC")
    assert rows["1W"]["start_date"] == DATES[-7]                       # 5 kept closes back: the held one is not one
    assert rows["1D"]["start_date"] == DATES[-2]
    # A held market close on the week's start: the week cannot be measured, the day still can.
    _holds(store, ("ABC", DATES[-3], DATES[-3]), ("SPY", DATES[-7], DATES[-7]))
    engine.run(store, cfg, now=NOW)
    rows = _rows(store, "ABC")
    assert "1W" not in rows and "1D" in rows
    # A held newest close: nothing is measured from it, as the engine holds every price-shape row then.
    _holds(store, ("ABC", DATES[-3], DATES[-3]), ("SPY", DATES[-7], DATES[-7]), ("ABC", END, None))
    engine.run(store, cfg, now=NOW)
    assert _rows(store, "ABC") == {}


def test_a_rerun_writes_nothing_and_a_symbol_no_longer_scored_loses_its_rows(store, cfg, tmp_path):
    content = tmp_path / "investing"
    _thesis(content, "ABC", "2026-09-18")
    _journal(content, ("2026-09-01", "ABC"))
    cfg = dataclasses.replace(cfg, investing_dir=content)
    _benchmarks(store)
    _symbol(store, "ABC", _wavy(300, 100, 0.07, 9, 7), sector="Technology")
    _symbol(store, "VTI", _wavy(300, 250, 0.08, 6, 13), asset_type="etf")
    _cover(store)
    rep = engine.run(store, cfg, now=NOW)
    first = (_rows(store, "ABC"), _rows(store, "VTI"))
    assert len(first[0]) == 8 and len(first[1]) == 7 and rep.relative == 15
    before = store.conn.total_changes
    again = engine.run(store, cfg, now=NOW)
    assert store.conn.total_changes == before and again.relative == rep.relative
    store.conn.execute("UPDATE securities SET parked_reason = 'delisted' WHERE symbol = 'VTI'")
    store.conn.commit()
    engine.run(store, cfg, now=NOW)
    assert _rows(store, "VTI") == {} and _rows(store, "ABC") == first[0]


def test_a_changed_or_dropped_row_is_put_right(store):
    row = ("1D", "2026-10-28", END, 0.01, "XLK", 0.008, "SPY", 0.005, 0.005, 0.003, 0.002, END)
    assert store.replace_relative_moves("ABC", [row]) == 1 and store.replace_relative_moves("ABC", [row]) == 0
    moved = ("1D", "2026-10-28", END, 0.012, "XLK", 0.008, "SPY", 0.005, 0.005, 0.003, 0.004, END)
    week = ("1W", "2026-10-22", END, 0.06, None, None, "SPY", 0.01, 0.01, None, 0.05, END)
    assert store.replace_relative_moves("ABC", [moved, week]) == 2
    assert store.replace_relative_moves("ABC", [week]) == 1 and list(_rows(store, "ABC")) == ["1W"]
    assert store.replace_relative_moves("DEF", [row]) == 1
    assert store.keep_relative_moves(["ABC"]) == 1 and _rows(store, "DEF") == {} and _rows(store, "ABC")

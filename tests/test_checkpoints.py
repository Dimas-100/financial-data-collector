"""Checkpoints (derive/checkpoints.py, migration 0040): one permanent row per decision event of a name, holding what
the collector showed on the event's day. A row is written once, the first time the engine step sees the event, and is
never updated, deleted or recomputed; events dated before the day checkpoints began get none. Every company, date,
price and figure here is made up."""
import dataclasses
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import checkpoints as CP
from financial_data_collector.derive import history
from financial_data_collector.derive import valuation as V
from financial_data_collector.models import (AccountRef, BandDay, CashRow, Checkpoint, FigureRow, HoldingBandRow,
                                             PositionRow, PriceBar, ScoreRow, Snapshot, TransactionRow)
from financial_data_collector.store import Store

FIRST = "2026-11-20"                                     # the day checkpoints begin in these tests (a Friday)
NOW = datetime(2026, 11, 20, 14, 0, tzinfo=timezone.utc)
STAMP = "2026-11-20T14:00:00Z"
MON = datetime(2026, 11, 23, 14, 0, tzinfo=timezone.utc)
TUE = datetime(2026, 11, 24, 14, 0, tzinfo=timezone.utc)
WED = datetime(2026, 11, 25, 14, 0, tzinfo=timezone.utc)
FETCHED = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)      # long after every bar below: each is a final close
BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
TRADING = AccountRef("Sample Trading", "trading", "other", "brokerage")
RETIREMENT = AccountRef("Sample Retirement", "retirement", "fidelity", "roth_ira")
MEASURES = {"pe": {"value": 25.0, "percentile_5y": 0.4, "band": "usual", "status": "ok"},
            "p_fcf": {"value": 30.0, "percentile_5y": 0.5, "band": "usual", "status": "ok"}}


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    for symbol in ("AAPL", "MSFT", "KO"):
        s.upsert_security(symbol, asset_type="stock", first_seen="2025-01-01")
    yield s
    s.close()


@pytest.fixture
def content(tmp_path: Path) -> Path:
    """An invented investing folder, empty to begin with."""
    folder = tmp_path / "investing"
    folder.mkdir()
    return folder


def _cfg(tmp_path: Path, content: Path | None, *, brokerage: bool = True) -> C.Config:
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)
    accounts = {"brokerage": BROKERAGE.label, "roth": RETIREMENT.label} if brokerage else {}
    return dataclasses.replace(cfg, investing_dir=content, allocation=dataclasses.replace(
        cfg.allocation, accounts=accounts, targets=tmp_path / "sizing-targets.json"))


def _targets(tmp_path: Path, *entries: dict, roth: tuple[dict, ...] = ()) -> None:
    """The invented targets file: `entries` filed under the brokerage, `roth` under the other account."""
    (tmp_path / "sizing-targets.json").write_text(json.dumps(
        {"last_revised": "2026-11-01", "brokerage": list(entries), "roth": list(roth)}), encoding="utf-8")


def _gated(ticker: str, tier: str = "core", target: float = 8.0, top: float | None = None) -> dict:
    entry = {"ticker": ticker, "target": target, "tier": tier, "conviction": "medium", "audited": "2026-10-01",
             "reviewed": "2026-10-01"}
    return entry if top is None else {**entry, "max": top}


def _status(content: Path, symbol: str, *history_: tuple[str, str], kind: str = "candidate") -> None:
    """A research status file with its history, as the investing repo writes one."""
    folder = content / "research" / "pipeline"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{symbol}.json").write_text(json.dumps(
        {"ticker": symbol, "kind": kind, "stage": history_[-1][0], "started": history_[0][1],
         "updated": history_[-1][1], "history": [{"stage": stage, "at": at} for stage, at in history_]}),
        encoding="utf-8")


def _primer(content: Path, symbol: str, stage: str, updated: str) -> None:
    folder = content / "research" / "primers"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{symbol}.json").write_text(json.dumps(
        {"ticker": symbol, "stage": stage, "started": updated, "updated": updated, "error": None}), encoding="utf-8")


def _journal(content: Path, *calls: tuple[str, str, str]) -> None:
    """The picks journal with one line per (date, ticker, call)."""
    (content / "journal").mkdir(exist_ok=True)
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": day, "ticker": ticker, "call": call, "band": "usual", "reason": "MY OWN WORDS", "moat": 2,
         "predictability": 3, "seen_summary": False}) + "\n" for day, ticker, call in calls), encoding="utf-8")


def _bars(store: Store, symbol: str, closes: dict[str, float], splits: dict[str, float] | None = None,
          fetched: datetime = FETCHED) -> None:
    store.write_prices(symbol, [PriceBar(day, close, close, 0.0, (splits or {}).get(day, 1.0))
                                for day, close in sorted(closes.items())], "tiingo", fetched_at=fetched)


def _snapshot(store: Store, day: str, held: dict[str, tuple[float, float]], cash: float = 0.0,
              account: AccountRef = BROKERAGE) -> None:
    """The account's positions on `day`: {symbol: (units, dollars)}, and its waiting cash."""
    store.write_snapshot(Snapshot(day, "fidelity_csv",
                                  [PositionRow(account, s, None, units, None, value) for s, (units, value)
                                   in held.items()], [CashRow(account, cash)]))


def _trade(store: Store, day: str, kind: str, symbol: str, units: float, account: AccountRef = BROKERAGE) -> None:
    amount = units * 10.0 if kind == "sell" else -units * 10.0
    store.write_transactions([TransactionRow(account, day, kind, symbol, units, 10.0, amount, None, "", "test")])


def _band(store: Store, symbol: str, day: str, band: str | None, measures: dict | None = None) -> None:
    store.add_band_days([BandDay(symbol, day, True, band, (), ("pe", "p_fcf"), 2, 2, None, measures or MEASURES, 1,
                                 25.0, 75.0, 5)], "2026-11-01T00:00:00Z")


def _valuation(store: Store, *rows: dict) -> None:
    store.replace_rows("valuation_daily", V.COLUMNS,
                       [tuple({"status": "ok", **row}.get(c) for c in V.COLUMNS) for row in rows])


def _figure(row_id: int, metric: str, period_end: str, period: str, value: float | None,
            symbol: str = "AAPL") -> FigureRow:
    guidance = value is None
    return FigureRow(symbol, row_id, metric, metric.title(), "guidance" if guidance else "metric", "units",
                     period_end, period, value, 1.0 if guidance else None, 2.0 if guidance else None,
                     "0000000001-26-000001 exhibit 99.1", "2026-11-01", True, "active")


def _rows(store: Store, where: str = "1 = 1") -> list[dict]:
    return [dict(r) for r in store.query(f"SELECT * FROM checkpoints WHERE {where} ORDER BY event_date, symbol, event")]


def _keys(store: Store) -> list[tuple[str, str, str]]:
    return [(r["symbol"], r["event"], r["event_date"]) for r in _rows(store)]


def _raw(store: Store) -> list[tuple]:
    return [tuple(r) for r in store.query("SELECT rowid, * FROM checkpoints_raw ORDER BY rowid")]


def _start(store: Store) -> list[tuple]:
    return [tuple(r) for r in store.query("SELECT * FROM checkpoint_start")]


# ---- the plan's six ---------------------------------------------------------------------------------------------

def test_events_before_the_baseline_get_no_checkpoint(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    # everything a checkpoint is made from, all of it dated before the first run
    _status(content, "AAPL", ("researching", "2026-11-16T15:00:00Z"), ("drafted", "2026-11-16T15:30:00Z"),
            ("audited", "2026-11-17T15:00:00Z"))
    _status(content, "KO", ("reviewing", "2026-11-18T15:00:00Z"), ("review_done", "2026-11-18T16:00:00Z"),
            kind="review")
    _primer(content, "KO", "primed", "2026-11-18T15:00:00Z")
    _journal(content, ("2026-11-18", "AAPL", "add"))
    _targets(tmp_path, _gated("MSFT"))                      # in his plan before checkpoints began
    _snapshot(store, "2026-11-17", {"MSFT": (10.0, 100.0), "KO": (5.0, 50.0)})
    _trade(store, "2026-11-18", "buy", "MSFT", 1.0)
    _trade(store, "2026-11-18", "sell", "KO", 2.0)
    _snapshot(store, "2026-11-19", {"MSFT": (11.0, 110.0), "KO": (3.0, 30.0)})
    history.rebuild(store)
    assert CP.run(store, cfg, now=NOW) == CP.CheckpointReport(new=0)
    assert _raw(store) == [] and _start(store) == [(FIRST, STAMP)]      # the first run records the day they began

    assert CP.run(store, cfg, now=MON).new == 0             # and no later run goes back for them
    assert _raw(store) == [] and _start(store) == [(FIRST, STAMP)]      # the baseline is written once

    # an event dated the baseline day itself is the first one kept; the same kind a day earlier is not
    _journal(content, ("2026-11-18", "AAPL", "add"), ("2026-11-19", "KO", "pass"), (FIRST, "MSFT", "add"))
    assert CP.run(store, cfg, now=TUE).new == 1
    assert _keys(store) == [("MSFT", "call", FIRST)]


def test_a_checkpoint_is_written_once(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("AAPL", "starter", 2.0, 3.0))
    _bars(store, "AAPL", {"2026-11-19": 150.0, "2026-11-20": 160.0})
    _band(store, "AAPL", "2026-11-20", "usual")
    _snapshot(store, "2026-11-20", {"AAPL": (1.0, 300.0)}, cash=700.0)
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "AAPL", "add"))
    assert CP.run(store, cfg, now=MON) == CP.CheckpointReport(new=1)
    before = _raw(store)
    assert [(r["symbol"], r["event"], r["event_date"], r["seen_at"], r["close"], r["band"], r["weight"])
            for r in _rows(store)] == [("AAPL", "call", "2026-11-20", "2026-11-23T14:00:00Z", 160.0, "usual", 30.0)]

    # everything it was made from changes: a restated close, another weight; the event is seen again and again
    _bars(store, "AAPL", {"2026-11-20": 999.0})
    _snapshot(store, "2026-11-24", {"AAPL": (1.0, 900.0)}, cash=100.0)
    assert CP.run(store, cfg, now=TUE).new == 0
    assert CP.run(store, cfg, now=WED).new == 0
    assert _raw(store) == before                            # not one cell rewritten

    # the store itself adds only a (symbol, event, event_date) it does not hold
    again = Checkpoint("AAPL", "call", "2026-11-20", 1.0, "2026-11-20", 1.0, 1.0, "premium", {}, 1.0, 1.0, 1.0, 1.0,
                       1.0, "core", 1.0, {})
    other = dataclasses.replace(again, event="audited")
    assert store.add_checkpoints([again, other], "2026-12-01T00:00:00Z") == 1
    assert _raw(store)[0] == before[0] and len(_raw(store)) == 2
    for sql in ("UPDATE checkpoints SET close = 1", "DELETE FROM checkpoints"):
        with pytest.raises(sqlite3.OperationalError):       # a view: nothing is written through it
            store.conn.execute(sql)


def _research(store, content, tmp_path, cfg):
    # a second `researching` the next day is the gate run again on the draft, not a second start
    _status(content, "AAPL", ("researching", "2026-11-23T15:00:00Z"), ("drafted", "2026-11-23T15:30:00Z"),
            ("audit_failed", "2026-11-23T16:00:00Z"), ("researching", "2026-11-24T15:00:00Z"),
            ("drafted", "2026-11-24T15:00:00Z"))
    return WED, [("AAPL", "research", "2026-11-23")]


def _primer_event(store, content, tmp_path, cfg):
    _primer(content, "AAPL", "primed", "2026-11-23T15:00:00Z")
    _primer(content, "KO", "priming", "2026-11-23T15:00:00Z")           # a run still going: no primer yet
    return TUE, [("AAPL", "primer", "2026-11-23")]


def _audited(store, content, tmp_path, cfg):
    _status(content, "AAPL", ("researching", "2026-11-18T15:00:00Z"), ("drafted", "2026-11-18T15:30:00Z"),
            ("audited", "2026-11-23T15:00:00Z"))                         # its research began before the baseline
    return TUE, [("AAPL", "audited", "2026-11-23")]


def _call(store, content, tmp_path, cfg):
    _journal(content, ("2026-11-23", "aapl", "pass"))
    return TUE, [("AAPL", "call", "2026-11-23")]


def _enrolled(store, content, tmp_path, cfg):
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0, 3.0), {"ticker": "KO", "target": 5.0},
             roth=(_gated("VOO"),))                # MSFT was there at the start; KO has no gate; VOO is another account's
    return MON, [("AAPL", "enrolled", "2026-11-23")]


def _first_fill(store, content, tmp_path, cfg):
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0, 3.0))
    assert CP.run(store, cfg, now=MON).new == 1                          # enrolled on the 23rd
    _trade(store, "2026-11-23", "buy", "AAPL", 1.0, account=TRADING)     # another account's buy is never read
    _trade(store, "2026-11-24", "buy", "AAPL", 1.0)
    _trade(store, "2026-11-25", "buy", "AAPL", 1.0)                      # the second buy is not a first fill
    _trade(store, "2026-11-24", "buy", "MSFT", 1.0)                      # MSFT was never enrolled here
    return WED, [("AAPL", "first_fill", "2026-11-24")]


def _review(store, content, tmp_path, cfg):
    _status(content, "MSFT", ("reviewing", "2026-11-23T14:00:00Z"), ("audit_failed", "2026-11-23T14:30:00Z"),
            ("reviewing", "2026-11-23T15:00:00Z"), ("review_done", "2026-11-23T16:00:00Z"), kind="review")
    return TUE, [("MSFT", "review", "2026-11-23")]


def _rescore(store, content, tmp_path, cfg):
    _targets(tmp_path, _gated("MSFT", "core", 6.0))                      # 8 at the start, 6 now
    return MON, [("MSFT", "rescore", "2026-11-23")]


def _sale(units: float, left: dict):
    def scenario(store, content, tmp_path, cfg):
        _trade(store, "2026-11-23", "sell", "MSFT", units)
        _trade(store, "2026-11-23", "sell", "MSFT", 3.0, account=TRADING)       # another account's sale: never read
        _snapshot(store, "2026-11-24", {**left, "KO": (5.0, 50.0)})
        _snapshot(store, "2026-11-24", {"MSFT": (1.0, 10.0)}, account=TRADING)
        history.rebuild(store)
        return scenario.now, scenario.expected
    return scenario


_trim = _sale(4.0, {"MSFT": (6.0, 60.0)})
_trim.now, _trim.expected = TUE, [("MSFT", "trim", "2026-11-23")]
_exit = _sale(10.0, {})
_exit.now, _exit.expected = TUE, [("MSFT", "exit", "2026-11-23")]
SCENARIOS = {"research": _research, "primer": _primer_event, "audited": _audited, "call": _call,
             "enrolled": _enrolled, "first_fill": _first_fill, "review": _review, "rescore": _rescore,
             "trim": _trim, "exit": _exit}


def test_every_event_kind_has_a_scenario():
    assert tuple(SCENARIOS) == CP.EVENTS == (
        "research", "primer", "audited", "call", "enrolled", "first_fill", "review", "rescore", "trim", "exit")


@pytest.mark.parametrize("kind", list(SCENARIOS))
def test_each_event_kind_is_detected_from_its_source(kind: str, store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    # the start: MSFT in his plan and held in the brokerage (and in a trading account that is never read)
    _targets(tmp_path, _gated("MSFT"))
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 100.0), "KO": (5.0, 50.0)})
    _snapshot(store, "2026-11-20", {"MSFT": (4.0, 40.0)}, account=TRADING)
    _bars(store, "MSFT", {d: 10.0 for d in ("2026-11-20", "2026-11-23", "2026-11-24")})
    history.rebuild(store)
    assert CP.run(store, cfg, now=NOW).new == 0
    now, expected = SCENARIOS[kind](store, content, tmp_path, cfg)
    known = _keys(store)
    report = CP.run(store, cfg, now=now)
    assert [k for k in _keys(store) if k not in known] == expected
    assert report == CP.CheckpointReport(new=len(expected))
    assert {r["seen_at"] for r in _rows(store, f"event = '{kind}'")} == {now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    assert CP.run(store, cfg, now=datetime(2026, 11, 27, 14, 0, tzinfo=timezone.utc)).new == 0     # seen again: nothing


def test_values_are_as_of_the_event_date(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("AAPL", "starter", 2.0, 3.0))
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-22", "AAPL", "add"))        # a Sunday: the newest final close is Friday's
    _bars(store, "AAPL", {
        "2025-11-10": 500.0,                                # more than 365 days before the event: outside the range
        "2025-12-01": 210.0, "2026-06-01": 120.0, "2026-11-19": 150.0, "2026-11-20": 160.0,
        "2026-11-23": 170.0, "2026-11-24": 300.0})          # after the event: never read
    _band(store, "AAPL", "2026-11-19", "cheap", {"pe": {"value": 1.0, "percentile_5y": 0.1, "band": "cheap",
                                                        "status": "ok"}})
    _band(store, "AAPL", "2026-11-20", "usual")
    _band(store, "AAPL", "2026-11-24", "premium")
    _valuation(store,
               {"symbol": "AAPL", "date": "2026-11-19", "close": 150.0, "pe": 20.0, "revenue_ttm": 900.0,
                "fcf_ttm": 90.0},
               {"symbol": "AAPL", "date": "2026-11-20", "close": 160.0, "pe": 25.0, "revenue_ttm": 1000.0,
                "fcf_ttm": 100.0},
               {"symbol": "AAPL", "date": "2026-11-24", "close": 300.0, "pe": 40.0, "revenue_ttm": 2000.0,
                "fcf_ttm": 200.0})
    store.replace_company_figures([
        _figure(1, "units", "2026-06-30", "Q2 FY2026", 10.0),
        _figure(2, "units", "2026-09-30", "Q3 FY2026", 12.0),
        _figure(3, "units", "2026-12-31", "Q4 FY2026", 99.0),           # a period ending after the event
        _figure(4, "units", "2026-10-31", "FY2027", None),              # guidance: a range, no value
        _figure(5, "margin", "2026-09-30", "Q3 FY2026", 41.5),
        _figure(6, "units", "2026-09-30", "Q3 FY2026", 77.0, symbol="KO"),
        _figure(7, "units", "2026-09-30", "FY2026", 46.0),              # the year ending that day: not a quarter
        _figure(8, "units", "2026-09-30", "9M FY2026", 34.0),           # nor are its first nine months
    ], [], [])
    _snapshot(store, "2026-11-24", {"AAPL": (1.0, 300.0), "KO": (5.0, 500.0)}, cash=200.0)   # as seen on the run's day
    _snapshot(store, "2026-11-24", {"AAPL": (9.0, 9000.0)}, account=TRADING)                 # never in his weight
    assert CP.run(store, cfg, now=WED).new == 1
    (row,) = _rows(store)
    measures, metrics = json.loads(row.pop("measures")), json.loads(row.pop("metrics"))
    assert row == {"symbol": "AAPL", "event": "call", "event_date": "2026-11-22", "seen_at": "2026-11-25T14:00:00Z",
                   "close": 160.0, "high_52w": 210.0, "low_52w": 120.0, "band": "usual", "pe": 25.0,
                   "revenue_ttm": 1000.0, "fcf_ttm": 100.0, "weight": 30.0, "maximum": 3.0, "tier": "starter",
                   "target": 2.0, "close_date": "2026-11-20"}
    assert measures == MEASURES                             # the band record's measures of the close's day, as kept
    assert metrics == {"units": {"value": 12.0, "period": "Q3 FY2026"},
                       "margin": {"value": 41.5, "period": "Q3 FY2026"}}


def test_a_missing_band_day_is_null_not_recomputed(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "AAPL", "add"))
    _bars(store, "AAPL", {"2026-11-19": 150.0, "2026-11-20": 160.0})
    _band(store, "AAPL", "2026-11-19", "cheap")             # the day before has a row; the close's day has none
    # the band views show a band for the 20th right now: it is not the record, and is not read
    score = ScoreRow("AAPL", "2026-11-20", "pe", 25.0, 0.9, "premium", "ok", None, ("pe", "close"),
                     ({"kind": "derived", "label": "valuation_daily pe", "date": "2026-11-20", "ref": "AAPL"},))
    store.replace_scores([score, dataclasses.replace(score, metric="p_fcf")], "2026-11-20T13:00:00Z")
    store.replace_holding_bands([HoldingBandRow("AAPL", "2026-11-20", "premium", ("premium_by:pe+p_fcf",),
                                                ("pe", "p_fcf"), (), 2, 2)], "2026-11-20T13:00:00Z")
    assert CP.run(store, cfg, now=MON).new == 1
    (row,) = _rows(store)
    assert (row["close"], row["close_date"], row["band"], row["measures"]) == (160.0, "2026-11-20", None, None)
    before = _raw(store)
    _band(store, "AAPL", "2026-11-20", "premium")           # the record gains the day later: the checkpoint stands
    assert CP.run(store, cfg, now=TUE).new == 0 and _raw(store) == before


def test_the_views_read_read_only(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "AAPL", "add"))
    CP.run(store, cfg, now=MON)
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        columns = ["symbol", "event", "event_date", "seen_at", "close", "high_52w", "low_52w", "band", "measures",
                   "pe", "revenue_ttm", "fcf_ttm", "weight", "maximum", "tier", "target", "metrics", "close_date"]
        assert [r[1] for r in ro.execute("PRAGMA table_info(checkpoints)")] == columns
        assert [r[1] for r in ro.execute("PRAGMA table_info(checkpoints_raw)")] == columns
        assert [r[1] for r in ro.execute("PRAGMA table_info(checkpoint_start)")] == ["first_day", "recorded_at"]
        assert ro.execute("SELECT name, type FROM sqlite_master WHERE name IN ('checkpoints', 'checkpoint_start') "
                          "ORDER BY name").fetchall() == [("checkpoint_start", "view"), ("checkpoints", "view")]
        assert ro.execute("SELECT symbol, event, event_date, seen_at FROM checkpoints").fetchall() == \
               [("AAPL", "call", "2026-11-20", "2026-11-23T14:00:00Z")]
        assert ro.execute("SELECT first_day, recorded_at FROM checkpoint_start").fetchall() == [(FIRST, STAMP)]
        for table in ("checkpoints_raw", "checkpoint_start_raw"):
            with pytest.raises(sqlite3.OperationalError):   # the connection itself refuses a write to a real table
                ro.execute(f"DELETE FROM {table}")
    finally:
        ro.close()


# ---- the rules behind them --------------------------------------------------------------------------------------

def _events(**kw) -> list[tuple[str, str, str]]:
    args = dict(first_day=FIRST, today="2026-11-25", statuses={}, primers={}, calls=[], entries=None, known=None,
                recorded=[], trades=[], units_after={}, held_before={})
    args.update(kw)
    return [(e.symbol, e.event, e.event_date) for e in CP.events(**args)]


def test_events_is_pure_and_ordered_by_day():
    from financial_data_collector.models import JournalCall
    got = _events(
        statuses={"AAPL": {"history": [{"stage": "researching", "at": "2026-11-23T15:00:00Z"},
                                       {"stage": "drafted", "at": "2026-11-23T15:10:00Z"},
                                       {"stage": "audited", "at": "2026-11-24T15:00:00Z"}]},
                  "KO": {"history": "not a list"}, "MSFT": ["not", "an", "object"]},
        primers={"AAPL": {"stage": "primed", "updated": "2026-11-21T15:00:00Z"}, "KO": {"stage": "primed"}},
        calls=[JournalCall(1, "2026-11-24", "AAPL", "add", None), JournalCall(2, "2026-11-19", "KO", "pass", None),
               JournalCall(3, "2026-11-26", "MSFT", "add", None)])           # dated after today: not yet
    assert got == [("AAPL", "primer", "2026-11-21"), ("AAPL", "research", "2026-11-23"),
                   ("AAPL", "audited", "2026-11-24"), ("AAPL", "call", "2026-11-24")]


def test_a_status_time_is_dated_by_its_new_york_day():
    # 00:04 UTC on the 24th is the evening of the 23rd in New York, whose close that day's audit saw
    got = _events(statuses={"AAPL": {"history": [{"stage": "audited", "at": "2026-11-24T00:04:27Z"}]},
                            "KO": {"history": [{"stage": "audited", "at": "2026-11-24"},      # not a UTC time
                                               {"stage": "audited"}, "x", {"at": "2026-11-24T15:00:00Z"}]}})
    assert got == [("AAPL", "audited", "2026-11-23")]
    assert CP.new_york_day(datetime(2026, 11, 24, 3, 0, tzinfo=timezone.utc)) == "2026-11-23"
    assert CP.new_york_day(datetime(2026, 11, 24, 14, 0, tzinfo=timezone.utc)) == "2026-11-24"


def test_research_is_the_start_of_a_run_not_each_pass_of_the_gate():
    stages = ["researching", "drafted", "audit_failed", "researching", "drafted", "audited", "enrolled",
              "reviewing", "review_done", "review_read", "researching", "drafted"]
    days = [f"2026-11-{d:02d}T15:00:00Z" for d in range(10, 10 + len(stages))]
    got = _events(first_day="2026-11-01", statuses={"AAPL": {"history": [{"stage": s, "at": at}
                                                                            for s, at in zip(stages, days)]}})
    # the first entry, and the one after a finished review: the gate run again on the 13th is not a start
    assert got == [("AAPL", "research", "2026-11-10"), ("AAPL", "audited", "2026-11-15"),
                   ("AAPL", "review", "2026-11-18"), ("AAPL", "research", "2026-11-20")]



def test_a_report_start_is_a_research_checkpoint_and_create_stages_are_not_new_starts():
    """Claude's research and the thesis built together (investing, 2026-12-13): `reporting` starts a run as
    `researching` does; reported, creating and drafted_together are steps of that one run."""
    stages = ["reporting", "reported", "creating", "drafted_together", "audited"]
    days = [f"2026-12-{d:02d}T15:00:00Z" for d in range(1, 1 + len(stages))]
    got = _events(first_day="2026-11-01", today="2026-12-31", statuses={"ADSK": {"history": [{"stage": s, "at": at}
                                                                            for s, at in zip(stages, days)]}})
    assert got == [("ADSK", "research", "2026-12-01"), ("ADSK", "audited", "2026-12-05")]
    # a create that stopped goes back to reported, and is run again: still the one run
    stages = ["reporting", "reported", "creating", "reported", "creating", "drafted_together", "audited",
              "enrolled", "reviewing", "review_done", "review_read", "reporting"]
    days = [f"2026-12-{d:02d}T15:00:00Z" for d in range(1, 1 + len(stages))]
    got = _events(first_day="2026-11-01", today="2026-12-31", statuses={"ADSK": {"history": [{"stage": s, "at": at}
                                                                            for s, at in zip(stages, days)]}})
    assert got == [("ADSK", "research", "2026-12-01"), ("ADSK", "audited", "2026-12-07"),
                   ("ADSK", "review", "2026-12-10"), ("ADSK", "research", "2026-12-12")]
    assert CP.RESEARCH_RUN == ("researching", "drafted", "audit_failed", "reporting", "reported", "creating",
                               "drafted_together")

def test_the_plan_seen_first_is_remembered_and_never_reads_as_enrolled(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    assert CP.run(store, cfg, now=NOW).new == 0             # no targets file yet: nothing to remember
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0))
    assert CP.run(store, cfg, now=MON).new == 0             # the first time it is read: his plan as it stood
    assert CP.run(store, cfg, now=TUE).new == 0
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0), _gated("KO", "starter", 2.0))
    assert CP.run(store, cfg, now=WED).new == 1
    assert _keys(store) == [("KO", "enrolled", "2026-11-25")]
    (row,) = _rows(store)
    assert (row["tier"], row["target"], row["maximum"]) == ("starter", 2.0, 2.0)    # no `max`: its target


def test_rescore_compares_with_the_last_checkpoint_recorded_for_the_name():
    known = {"MSFT": ("core", 8.0)}
    same = dict(known=known, today="2026-11-25")
    assert _events(entries={"MSFT": ("core", 8.0)}, **same) == []
    assert _events(entries={"MSFT": ("core", 6.0)}, **same) == [("MSFT", "rescore", "2026-11-25")]
    assert _events(entries={"MSFT": ("starter", 8.0)}, **same) == [("MSFT", "rescore", "2026-11-25")]
    # once a checkpoint holds the new plan, that is what the next change is measured from
    recorded = [{"symbol": "MSFT", "event": "review", "event_date": "2026-11-21", "tier": "core", "target": 8.0},
                {"symbol": "MSFT", "event": "rescore", "event_date": "2026-11-23", "tier": "core", "target": 6.0},
                {"symbol": "MSFT", "event": "research", "event_date": "2026-11-24", "tier": None, "target": None}]
    assert _events(entries={"MSFT": ("core", 6.0)}, recorded=recorded, **same) == []
    assert _events(entries={"MSFT": ("core", 8.0)}, recorded=recorded, **same) == [("MSFT", "rescore", "2026-11-25")]
    # a name enrolled after the start has its `enrolled` row to be measured from, and is enrolled once
    enrolled = [{"symbol": "AAPL", "event": "enrolled", "event_date": "2026-11-23", "tier": "starter", "target": 2.0}]
    assert _events(entries={"AAPL": ("starter", 2.0)}, recorded=enrolled, **same) == []
    assert _events(entries={"AAPL": ("core", 4.0)}, recorded=enrolled, **same) == [("AAPL", "rescore", "2026-11-25")]
    # no targets file read this run, or the plan not remembered yet: neither event
    assert _events(entries=None, **same) == []
    assert _events(entries={"AAPL": ("starter", 2.0)}, known=None, today="2026-11-25") == []


def test_a_first_fill_is_the_first_buy_from_three_days_before_enrollment_once():
    enrolled = [{"symbol": "AAPL", "event": "enrolled", "event_date": "2026-11-24", "tier": "starter", "target": 2.0}]
    buys = [{"trade_date": d, "type": "buy", "symbol": "AAPL"} for d in ("2026-11-20", "2026-11-23", "2026-11-25")]
    assert CP.fill_window("2026-11-24") == ("2026-11-21", "2026-11-20")
    # bought on the 23rd, the gate seen on the 24th: the buy of the 23rd is the first fill, not the next add
    assert _events(recorded=enrolled, trades=buys) == [("AAPL", "first_fill", "2026-11-23")]
    assert _events(recorded=enrolled, trades=buys[2:]) == [("AAPL", "first_fill", "2026-11-25")]
    assert _events(recorded=enrolled, trades=buys[:1]) == []             # four days before: outside the window
    assert _events(recorded=enrolled, trades=[{"trade_date": "2026-11-24", "type": "reinvest", "symbol": "AAPL"}]) == []
    assert _events(trades=buys) == []                                    # never enrolled here: no first fill
    # the name was held at the end of the day before the window: it was not first filled after its gate, ever
    held = {("AAPL", "2026-11-20"): 5.0}
    assert _events(recorded=enrolled, trades=buys, held_before=held) == []
    assert _events(recorded=enrolled, trades=buys, held_before={("AAPL", "2026-11-20"): 0.0}) == \
           [("AAPL", "first_fill", "2026-11-23")]
    assert _events(recorded=enrolled, trades=buys, held_before={("AAPL", "2026-11-20"): None}) == \
           [("AAPL", "first_fill", "2026-11-23")]                        # the replay does not reach back: not shown held
    # a buy the feed delivers late, dated before the fill already recorded, is not a second first fill
    filled = enrolled + [{"symbol": "AAPL", "event": "first_fill", "event_date": "2026-11-25", "tier": "starter",
                          "target": 2.0}]
    assert _events(recorded=filled, trades=buys) == []
    # an enrollment found this run is dated today, and a buy of the days just before it is its first fill
    assert _events(today="2026-11-24", known={}, entries={"AAPL": ("starter", 2.0)}, trades=buys) == \
           [("AAPL", "first_fill", "2026-11-23"), ("AAPL", "enrolled", "2026-11-24")]


def test_a_buy_just_before_the_gate_is_seen_is_the_first_fill(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("MSFT"))
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 100.0)})
    history.rebuild(store)
    CP.run(store, cfg, now=NOW)
    # Monday: he enrolls the name and buys it, and no engine step runs before New York's midnight
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0, 3.0))
    _trade(store, "2026-11-23", "buy", "AAPL", 1.0)
    _snapshot(store, "2026-11-23", {"MSFT": (10.0, 100.0), "AAPL": (1.0, 10.0)})
    history.rebuild(store)
    assert CP.run(store, cfg, now=TUE).new == 2
    assert _keys(store) == [("AAPL", "first_fill", "2026-11-23"), ("AAPL", "enrolled", "2026-11-24")]
    _trade(store, "2026-11-25", "buy", "AAPL", 1.0)         # the next add is not a first fill
    _trade(store, "2026-11-19", "buy", "AAPL", 1.0)         # nor is a buy from before checkpoints began, delivered late
    assert CP.run(store, cfg, now=datetime(2026, 11, 26, 14, 0, tzinfo=timezone.utc)).new == 0


def test_a_buy_before_checkpoints_began_is_never_replaced_by_a_later_one(store: Store, content: Path,
                                                                         tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("MSFT"))
    CP.run(store, cfg, now=NOW)                             # checkpoints begin on the 20th
    _trade(store, "2026-11-19", "buy", "AAPL", 1.0)         # the first fill, a day before they began: it gets no row
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0))
    assert CP.run(store, cfg, now=datetime(2026, 11, 21, 14, 0, tzinfo=timezone.utc)).new == 1
    _trade(store, "2026-11-23", "buy", "AAPL", 1.0)
    assert CP.run(store, cfg, now=TUE).new == 0             # and the add of the 23rd is not labelled the first
    assert _keys(store) == [("AAPL", "enrolled", "2026-11-21")]


def test_a_name_already_held_when_it_gains_a_gate_has_no_first_fill(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("MSFT"), {"ticker": "AAPL", "target": 2.0})        # held, in the file, no gate yet
    for day in ("2026-11-17", "2026-11-19", "2026-11-20"):
        _snapshot(store, day, {"MSFT": (10.0, 100.0), "AAPL": (3.0, 30.0)})
    history.rebuild(store)
    CP.run(store, cfg, now=NOW)
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0, 3.0))
    assert CP.run(store, cfg, now=MON).new == 1 and _keys(store) == [("AAPL", "enrolled", "2026-11-23")]
    assert store.checkpoint_units_before(BROKERAGE.label, "AAPL", "2026-11-19") == 3.0
    assert store.checkpoint_units_before(BROKERAGE.label, "KO", "2026-11-19") == 0.0
    assert store.checkpoint_units_before(BROKERAGE.label, "AAPL", "2026-11-16") is None      # before the replay begins
    _trade(store, "2026-11-24", "buy", "AAPL", 1.0)         # an add to a position he already had
    _snapshot(store, "2026-11-24", {"MSFT": (10.0, 100.0), "AAPL": (4.0, 40.0)})
    history.rebuild(store)
    assert CP.run(store, cfg, now=WED).new == 0
    assert _keys(store) == [("AAPL", "enrolled", "2026-11-23")]


def test_a_sale_waits_until_the_replay_knows_what_it_left():
    sale = [{"trade_date": "2026-11-23", "type": "sell", "symbol": "MSFT"}]
    assert _events(trades=sale, units_after={}) == []                    # the day is not replayed yet: next run
    assert _events(trades=sale, units_after={("MSFT", "2026-11-23"): None}) == []
    assert _events(trades=sale, units_after={("MSFT", "2026-11-23"): 2.5}) == [("MSFT", "trim", "2026-11-23")]
    assert _events(trades=sale, units_after={("MSFT", "2026-11-23"): 0.0}) == [("MSFT", "exit", "2026-11-23")]


def test_the_52_week_range_is_on_the_days_share_basis():
    # a 2-for-1 split on 2026-06-01: the 400 close before it is 200 on the basis the event day's close is on
    bars = [("2025-11-01", 900.0, 0.0, 1.0), ("2025-12-01", 400.0, 0.0, 1.0), ("2026-06-01", 150.0, 0.0, 2.0),
            ("2026-11-20", 180.0, 0.0, 1.0), ("2026-11-23", 500.0, 0.0, 1.0)]
    assert CP.close_on(bars, "2026-11-22") == ("2026-11-20", 180.0)
    assert CP.range_52w(bars, "2026-11-22") == (200.0, 150.0)
    assert CP.close_on(bars, "2025-10-31") is None and CP.range_52w(bars, "2025-10-31") == (None, None)
    assert CP.range_52w(bars, "2027-12-31") == (None, None)             # no close in the 365 days: no range
    # a close under a price hold is in no range, and is not the day's close; its split still applies
    assert CP.range_52w(bars, "2026-11-22", {"2025-12-01"}) == (180.0, 150.0)
    assert CP.range_52w(bars, "2026-11-22", {"2026-06-01"}) == (200.0, 180.0)
    assert CP.close_on(bars, "2026-11-22", {"2026-11-20"}) is None
    assert CP.close_on(bars, "2026-11-22", {"2026-06-01"}) == ("2026-11-20", 180.0)


def test_only_a_final_close_is_read(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _bars(store, "AAPL", {"2026-11-20": 160.0})
    _bars(store, "AAPL", {"2026-11-23": 170.0}, fetched=datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc))
    _journal(content, ("2026-11-23", "AAPL", "add"))        # seen at 10:00 in New York: Monday's bar is not final
    assert CP.run(store, cfg, now=datetime(2026, 11, 23, 15, 5, tzinfo=timezone.utc)).new == 1
    (row,) = _rows(store)
    assert (row["close"], row["close_date"]) == (160.0, "2026-11-20")


def test_a_value_under_an_open_hold_is_null(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _bars(store, "AAPL", {"2026-11-20": 160.0})
    _valuation(store, {"symbol": "AAPL", "date": "2026-11-20", "close": 160.0, "pe": 25.0, "revenue_ttm": 1000.0,
                       "fcf_ttm": 100.0})
    store.check_record("figures", [Finding("figures", "AAPL", "fcf_ttm", "2026-11-01", None, "hold", "differs")],
                       "2026-11-20T13:00:00Z")
    _journal(content, ("2026-11-20", "AAPL", "add"))
    assert CP.run(store, cfg, now=MON).new == 1
    (row,) = _rows(store)
    assert (row["pe"], row["revenue_ttm"], row["fcf_ttm"]) == (25.0, 1000.0, None)   # held is not shown, so not kept


def test_a_name_with_nothing_on_record_still_gets_its_row(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content, brokerage=False)          # no account named: no weight, no trades read
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "ZZZZ", "pass"))
    assert CP.run(store, cfg, now=MON).new == 1
    (row,) = _rows(store)
    assert {k: row[k] for k in ("close", "close_date", "high_52w", "low_52w", "band", "measures", "pe",
                                "revenue_ttm", "fcf_ttm", "weight", "maximum", "tier", "target")} == \
           dict.fromkeys(("close", "close_date", "high_52w", "low_52w", "band", "measures", "pe", "revenue_ttm",
                          "fcf_ttm", "weight", "maximum", "tier", "target"))
    assert row["metrics"] == "{}"


def test_a_name_not_held_weighs_nothing_in_a_brokerage_with_positions(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 1000.0)})
    _snapshot(store, "2026-11-20", {"AAPL": (10.0, 1000.0)}, account=RETIREMENT)     # another account's: not his weight
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "AAPL", "pass"), ("2026-11-20", "MSFT", "add"))
    assert CP.run(store, cfg, now=MON).new == 2
    assert [(r["symbol"], r["weight"]) for r in _rows(store)] == [("AAPL", 0.0), ("MSFT", 100.0)]


def test_without_an_investing_folder_only_the_warehouse_is_read(store: Store, tmp_path: Path):
    cfg = _cfg(tmp_path, None)
    _targets(tmp_path, _gated("MSFT"))
    assert CP.run(store, cfg, now=NOW).new == 0
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0))
    assert CP.run(store, cfg, now=MON).new == 1 and _keys(store) == [("AAPL", "enrolled", "2026-11-23")]


def test_the_table_refuses_what_is_not_a_checkpoint(store: Store):
    good = Checkpoint("AAPL", "call", "2026-11-20", None, None, None, None, None, None, None, None, None, None, None,
                      None, None, {})
    with pytest.raises(sqlite3.IntegrityError):
        store.add_checkpoints([good, dataclasses.replace(good, event="promoted")], STAMP)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_checkpoints([dataclasses.replace(good, band="pricey")], STAMP)
    assert _raw(store) == []                                # one transaction: nothing of a refused call is written
    assert store.checkpoint_first_day("2026-11-20", STAMP) == "2026-11-20"
    assert store.checkpoint_first_day("2026-12-25", "2026-12-25T00:00:00Z") == "2026-11-20"   # written once
    with pytest.raises(sqlite3.IntegrityError):
        store.conn.execute("INSERT INTO checkpoint_start_raw (id, first_day, recorded_at) VALUES (2, 'x', 'y')")
    assert store.counts()["checkpoints_raw"] == 0 and store.counts()["checkpoint_start_raw"] == 1


def test_a_sale_is_kept_once_the_replay_has_reached_its_day(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 100.0)})
    history.rebuild(store)
    CP.run(store, cfg, now=NOW)
    _trade(store, "2026-11-23", "sell", "MSFT", 10.0)       # in the feed, but no replayed day on or after the 23rd
    assert store.checkpoint_units_after(BROKERAGE.label, "MSFT", "2026-11-23") is None
    assert CP.run(store, cfg, now=MON).new == 0 and _keys(store) == []
    _snapshot(store, "2026-11-24", {"KO": (1.0, 10.0)})
    history.rebuild(store)
    assert store.checkpoint_units_after(BROKERAGE.label, "MSFT", "2026-11-23") == 0.0
    assert store.checkpoint_units_after("No Such Account", "MSFT", "2026-11-23") is None
    assert CP.run(store, cfg, now=TUE).new == 1 and _keys(store) == [("MSFT", "exit", "2026-11-23")]
    (row,) = _rows(store)
    assert (row["weight"], row["seen_at"]) == (0.0, "2026-11-24T14:00:00Z")      # as seen: it is no longer held


def test_the_documented_queries_run(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "AAPL", "add"))
    _bars(store, "AAPL", {"2026-11-20": 160.0})
    _band(store, "AAPL", "2026-11-20", "usual")
    store.replace_company_figures([_figure(1, "units", "2026-09-30", "Q3 FY2026", 12.0)], [], [])
    CP.run(store, cfg, now=MON)
    text = (Path(__file__).parent.parent / "docs" / "QUERIES.md").read_text(encoding="utf-8")
    block = text[text.index("-- the checkpoints of one name"):text.index("-- the targets: furthest under first")]
    queries = [q for q in ("\n".join(l for l in block.splitlines() if not l.startswith("--"))).split(";") if q.strip()]
    assert len(queries) == 4
    results = [[tuple(r) for r in store.query(q)] for q in queries]
    assert results[0] == [("2026-11-20", "call", 160.0, "2026-11-20", 160.0, 160.0, "usual", None, None, None, None,
                           None)]
    assert results[1] == [("2026-11-20", "call", 160.0, None, "usual", None)]
    assert results[2] == [("2026-11-20", "call", 0.4, 12.0, "Q3 FY2026")]
    assert results[3] == [(FIRST, STAMP)]


def test_a_close_under_a_price_hold_is_null_and_in_no_range(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _bars(store, "AAPL", {"2026-11-19": 150.0, "2026-11-20": 9999.0, "2026-11-23": 170.0})
    _band(store, "AAPL", "2026-11-20", "usual")
    _band(store, "AAPL", "2026-11-23", "usual")
    store.check_record("prices2", [Finding("prices2", "AAPL", "close", "2026-11-20", "2026-11-20", "hold", "differs")],
                       "2026-11-23T13:00:00Z")
    _journal(content, ("2026-11-20", "AAPL", "add"), ("2026-11-23", "AAPL", "add"))
    assert CP.run(store, cfg, now=TUE).new == 2
    friday, monday = _rows(store)
    # the day's own close is held: no close, no day, and so no band of that day; the range is of the closes not held
    assert [friday[k] for k in ("close", "close_date", "band", "measures", "high_52w", "low_52w")] == \
           [None, None, None, None, 150.0, 150.0]
    # a later day: its own close, and the held bar is not its 52-week high
    assert [monday[k] for k in ("close", "close_date", "band", "high_52w", "low_52w")] == \
           [170.0, "2026-11-23", "usual", 170.0, 150.0]


def test_a_metrics_newest_value_is_of_its_own_period_length():
    rows = [{"metric": "units", "period": "Q3 FY2026", "period_end": "2026-06-30", "value": 28.0},
            {"metric": "units", "period": "Q4 FY2026", "period_end": "2026-09-30", "value": 30.0},
            {"metric": "units", "period": "FY2026", "period_end": "2026-09-30", "value": 110.0},     # written later
            {"metric": "subs", "period": "2026-08", "period_end": "2026-08-31", "value": 5.0},
            {"metric": "subs", "period": "FY2026", "period_end": "2026-09-30", "value": 55.0},
            {"metric": "sales", "period": "FY2025", "period_end": "2025-12-31", "value": 70.0},
            {"metric": "sales", "period": "H1 FY2026", "period_end": "2026-06-30", "value": 40.0},
            {"metric": "odd", "period": "not a label", "period_end": "2026-09-30", "value": 1.0}]
    assert CP.latest_metrics(rows) == {
        "units": {"value": 30.0, "period": "Q4 FY2026"},    # quarters when the metric has any
        "subs": {"value": 5.0, "period": "2026-08"},        # else months
        "sales": {"value": 40.0, "period": "H1 FY2026"},    # else the periods of its newest row's length
        "odd": {"value": 1.0, "period": "not a label"}}     # a label of no known form is its own length
    assert CP.latest_metrics([]) == {}


def test_a_second_sale_of_the_day_delivered_late_is_still_the_exit(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 100.0), "KO": (5.0, 50.0)})
    _bars(store, "MSFT", {d: 10.0 for d in ("2026-11-20", "2026-11-23")})
    history.rebuild(store)
    CP.run(store, cfg, now=NOW)
    _trade(store, "2026-11-23", "sell", "MSFT", 4.0)
    history.rebuild(store)
    assert CP.run(store, cfg, now=TUE).new == 1 and _keys(store) == [("MSFT", "trim", "2026-11-23")]
    _trade(store, "2026-11-23", "sell", "MSFT", 6.0)        # the rest, sold the same day, in the feed a run later
    history.rebuild(store)
    assert CP.run(store, cfg, now=WED).new == 1
    assert sorted(_keys(store)) == [("MSFT", "exit", "2026-11-23"), ("MSFT", "trim", "2026-11-23")]
    assert [r["seen_at"] for r in _rows(store, "event = 'exit'")] == ["2026-11-25T14:00:00Z"]
    assert CP.run(store, cfg, now=datetime(2026, 11, 27, 14, 0, tzinfo=timezone.utc)).new == 0


# ---- the final wave: a name can come back, one ticker rule, and nothing recorded on a guess ---------------------

THU = datetime(2026, 11, 26, 14, 0, tzinfo=timezone.utc)


def test_a_name_enrolled_again_after_an_exit_gets_new_checkpoints():
    recorded = [{"symbol": "AAPL", "event": "enrolled", "event_date": "2026-12-01", "tier": "starter", "target": 2.0},
                {"symbol": "AAPL", "event": "first_fill", "event_date": "2026-12-02", "tier": "starter", "target": 2.0},
                {"symbol": "AAPL", "event": "exit", "event_date": "2027-03-01", "tier": "starter", "target": 2.0}]
    trades = [{"trade_date": "2026-12-02", "type": "buy", "symbol": "AAPL"},
              {"trade_date": "2027-03-01", "type": "sell", "symbol": "AAPL"},
              {"trade_date": "2027-09-03", "type": "buy", "symbol": "AAPL"}]
    plan = {"MSFT": ("core", 5.0)}
    first = {"AAPL": {"history": [{"stage": "researching", "at": "2026-11-25T15:00:00Z"},
                                  {"stage": "audited", "at": "2026-11-26T15:00:00Z"}]}}
    back = {"AAPL": {"history": first["AAPL"]["history"] + [{"stage": "researching", "at": "2027-08-20T15:00:00Z"},
                                                            {"stage": "audited", "at": "2027-08-21T15:00:00Z"}]}}
    common = dict(first_day="2027-09-01", known=plan, recorded=recorded, trades=trades,
                  held_before={("AAPL", "2026-11-27"): 0.0})
    with_aapl = {**plan, "AAPL": ("starter", 2.0)}
    # sold out, the entry still in the targets file until `close` archives the name: that is not a second enrollment
    assert _events(today="2027-09-05", entries=with_aapl, statuses=first, **common) == []
    assert _events(today="2027-09-05", entries=with_aapl, **common) == []            # nor with no status file at all
    # archived: its entry is gone, and nothing more is found
    assert _events(today="2027-09-05", entries=plan, statuses=back, **common) == []
    # flagged again, researched after the exit, and in his plan again: enrolled a second time, with its own first fill
    again = [("AAPL", "first_fill", "2027-09-03"), ("AAPL", "enrolled", "2027-09-05")]
    assert _events(today="2027-09-05", entries=with_aapl, statuses=back, **common) == again
    assert _events(today="2027-09-05", entries={**plan, "AAPL": ("core", 4.0)}, statuses=back, **common) == again
    assert CP.enrollable(with_aapl, plan, recorded, CP.research_starts(back)) == {"AAPL"}
    assert CP.enrollable(with_aapl, plan, recorded, CP.research_starts(first)) == set()
    # once that second enrollment is recorded it is not found a third time, and its plan is the one to measure from
    second = recorded + [{"symbol": "AAPL", "event": "first_fill", "event_date": "2027-09-03", "tier": "core",
                          "target": 4.0},
                         {"symbol": "AAPL", "event": "enrolled", "event_date": "2027-09-05", "tier": "core",
                          "target": 4.0}]
    later = dict(common, recorded=second, today="2027-09-08", statuses=back)
    assert _events(entries={**plan, "AAPL": ("core", 4.0)}, **later) == []
    assert _events(entries={**plan, "AAPL": ("core", 6.0)}, **later) == [("AAPL", "rescore", "2027-09-08")]
    # a name of the plan as first read is no longer known once it has an exit: researched and back, it is enrolled
    sold = [{"symbol": "MSFT", "event": "exit", "event_date": "2027-03-01", "tier": "core", "target": 5.0}]
    msft = dict(first_day="2027-09-01", today="2027-09-05", entries={"MSFT": ("starter", 2.0)}, known=plan,
                recorded=sold, trades=[{"trade_date": "2027-09-03", "type": "buy", "symbol": "MSFT"}])
    assert _events(statuses={"MSFT": {"history": [{"stage": "researching", "at": "2027-08-20T15:00:00Z"}]}},
                   **msft) == [("MSFT", "first_fill", "2027-09-03"), ("MSFT", "enrolled", "2027-09-05")]
    assert _events(**msft) == [("MSFT", "rescore", "2027-09-05")]        # not researched since: the entry he had
    # an exit recorded before the enrollment (he sold a position, then enrolled the name) leaves it enrolled once
    early = [{"symbol": "KO", "event": "exit", "event_date": "2026-11-23", "tier": None, "target": None},
             {"symbol": "KO", "event": "enrolled", "event_date": "2026-11-24", "tier": "starter", "target": 2.0}]
    assert _events(today="2026-11-25", entries={**plan, "KO": ("starter", 2.0)}, known=plan, recorded=early) == []
    # and a name never in his plan is enrolled as before, whatever it was sold of earlier and with no research since
    assert _events(today="2026-11-25", entries={**plan, "KO": ("starter", 2.0)}, known=plan, recorded=early[:1]) == \
           [("KO", "enrolled", "2026-11-25")]


def test_a_name_enrolled_again_after_an_exit_is_seen_by_a_run(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("MSFT"))
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 100.0)})
    history.rebuild(store)
    CP.run(store, cfg, now=NOW)
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0))
    _trade(store, "2026-11-23", "buy", "AAPL", 2.0)
    _snapshot(store, "2026-11-23", {"MSFT": (10.0, 100.0), "AAPL": (2.0, 20.0)})
    history.rebuild(store)
    assert CP.run(store, cfg, now=MON).new == 2
    # he sells out: the entry is still in the targets file until `close` archives the name
    _trade(store, "2026-11-24", "sell", "AAPL", 2.0)
    _snapshot(store, "2026-11-24", {"MSFT": (10.0, 100.0)})
    history.rebuild(store)
    assert CP.run(store, cfg, now=WED).new == 1
    assert _keys(store) == [("AAPL", "enrolled", "2026-11-23"), ("AAPL", "first_fill", "2026-11-23"),
                            ("AAPL", "exit", "2026-11-24")]
    assert CP.run(store, cfg, now=THU).new == 0             # the old entry standing there is not a way back in
    _targets(tmp_path, _gated("MSFT"))                      # archived
    assert CP.run(store, cfg, now=datetime(2026, 11, 30, 14, 0, tzinfo=timezone.utc)).new == 0
    # weeks on he flags it again: researched, called, enrolled and bought between two runs
    _status(content, "AAPL", ("researching", "2027-01-11T15:00:00Z"), ("drafted", "2027-01-11T15:30:00Z"),
            ("audited", "2027-01-11T16:00:00Z"))
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "core", 4.0))
    _trade(store, "2027-01-11", "buy", "AAPL", 3.0)
    _snapshot(store, "2027-01-11", {"MSFT": (10.0, 100.0), "AAPL": (3.0, 30.0)})
    history.rebuild(store)
    assert CP.run(store, cfg, now=datetime(2027, 1, 12, 14, 0, tzinfo=timezone.utc)).new == 4
    assert _keys(store)[3:] == [("AAPL", "audited", "2027-01-11"), ("AAPL", "first_fill", "2027-01-11"),
                                ("AAPL", "research", "2027-01-11"), ("AAPL", "enrolled", "2027-01-12")]
    assert {(r["tier"], r["target"]) for r in _rows(store, "event_date >= '2027-01-01'")} == {("core", 4.0)}
    assert CP.run(store, cfg, now=datetime(2027, 1, 13, 14, 0, tzinfo=timezone.utc)).new == 0


def test_close_status_files_are_no_name(store: Store, content: Path, tmp_path: Path):
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    at = "2026-11-23T15:00:00Z"
    _status(content, "AAPL", ("audited", at))
    for junk in ("AAPL-close", "msft", "KO-audit"):         # a close run's own status, a seat's file: no name's
        _status(content, junk, ("audited", at))
    _primer(content, "AAPL", "primed", at)
    for junk in ("AAPL-close", "ko"):
        _primer(content, junk, "primed", at)
    (content / "research" / "primers" / "AAPL.data.json").write_text(json.dumps({"stage": "primed", "updated": at}),
                                                                     encoding="utf-8")
    (content / "research" / "pipeline" / "VOO.json").mkdir()            # a folder, whatever its name
    assert set(CP.status_files(content / "research" / "pipeline")) == {"AAPL"}
    assert set(CP.status_files(content / "research" / "primers")) == {"AAPL"}
    assert CP.run(store, cfg, now=TUE).new == 2
    assert _keys(store) == [("AAPL", "audited", "2026-11-23"), ("AAPL", "primer", "2026-11-23")]


def test_an_out_of_range_time_skips_that_file_only(store: Store, content: Path, tmp_path: Path):
    """A hand-edited time whose New York day is before the calendar begins: that entry is passed over, and every
    other name still gets its checkpoints."""
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _status(content, "KO", ("audited", "0001-01-01T00:00:00Z"), ("review_done", "2026-11-23T15:00:00Z"))
    _primer(content, "KO", "primed", "0001-01-01T03:00:00Z")
    _status(content, "AAPL", ("audited", "2026-11-23T15:00:00Z"))
    assert CP.status_events({"history": [{"stage": "audited", "at": "0001-01-01T00:00:00Z"}]}) == []
    assert CP.primer_day({"stage": "primed", "updated": "0001-01-01T00:00:00Z"}) is None
    assert CP.run(store, cfg, now=TUE).new == 2             # never raises
    assert _keys(store) == [("AAPL", "audited", "2026-11-23"), ("KO", "review", "2026-11-23")]


def test_an_event_waits_while_its_ledger_is_unreadable(store: Store, content: Path, tmp_path: Path):
    """A checkpoint keeps the name's tracked figures for good. While the ledger cannot be read there are none to
    keep, so the event waits for a run that can read it instead of being recorded with none."""
    cfg = _cfg(tmp_path, content)
    CP.run(store, cfg, now=NOW)
    _journal(content, ("2026-11-20", "AAPL", "add"), ("2026-11-20", "KO", "add"), ("2026-11-20", "MSFT", "add"))
    figure = _figure(1, "units", "2026-09-30", "Q3 FY2026", 12.0)
    # AAPL's folder cannot be read; KO's reads, with a row in another unit (said, and published); MSFT has none
    store.replace_company_figures([dataclasses.replace(figure, symbol="KO")], [],
                                  [("AAPL", "figures.csv line 2: value must be a number"),
                                   ("KO", "figures.csv line 2: unit is not its metric's unit")])
    report = CP.run(store, cfg, now=MON)
    assert report == CP.CheckpointReport(new=2, waiting=1)
    assert [(r["symbol"], r["metrics"]) for r in _rows(store)] == [
        ("KO", json.dumps({"units": {"period": "Q3 FY2026", "value": 12.0}})), ("MSFT", "{}")]
    assert CP.run(store, cfg, now=TUE) == CP.CheckpointReport(new=0, waiting=1)      # still unreadable: still waits
    store.replace_company_figures([figure, dataclasses.replace(figure, symbol="KO")], [], [])      # he mends it
    assert CP.run(store, cfg, now=WED) == CP.CheckpointReport(new=1)
    (row,) = _rows(store, "symbol = 'AAPL'")
    assert (row["event"], row["event_date"], row["seen_at"]) == ("call", "2026-11-20", "2026-11-25T14:00:00Z")
    assert json.loads(row["metrics"]) == {"units": {"period": "Q3 FY2026", "value": 12.0}}


def test_a_stale_replay_is_unknown(store: Store, content: Path, tmp_path: Path):
    """What the brokerage held on the eve of an enrollment's window is read from the replay. A replay that ends
    before that eve cannot say, so the first fill waits for one that reaches it."""
    cfg = _cfg(tmp_path, content)
    _targets(tmp_path, _gated("MSFT"))
    _snapshot(store, "2026-11-17", {"MSFT": (10.0, 100.0)})
    history.rebuild(store)
    CP.run(store, cfg, now=NOW)
    _trade(store, "2026-11-19", "buy", "AAPL", 3.0)         # bought before the window: a position he already had
    _trade(store, "2026-11-24", "buy", "AAPL", 1.0)         # an add, inside the window
    _trade(store, "2026-11-24", "buy", "KO", 2.0)           # KO he did not hold: this is its first fill
    _targets(tmp_path, _gated("MSFT"), _gated("AAPL", "starter", 2.0), _gated("KO", "starter", 2.0))
    assert store.checkpoint_replayed_through(BROKERAGE.label) == "2026-11-17"       # days behind the eve, the 21st
    assert store.checkpoint_replayed_through("No Such Account") is None
    assert CP.run(store, cfg, now=WED).new == 2
    assert _keys(store) == [("AAPL", "enrolled", "2026-11-25"), ("KO", "enrolled", "2026-11-25")]
    _snapshot(store, "2026-11-20", {"MSFT": (10.0, 100.0), "AAPL": (3.0, 30.0)})
    _snapshot(store, "2026-11-24", {"MSFT": (10.0, 100.0), "AAPL": (4.0, 40.0), "KO": (2.0, 20.0)})
    history.rebuild(store)                                  # the feed catches up: the replay now reaches the eve
    assert store.checkpoint_units_before(BROKERAGE.label, "AAPL", "2026-11-21") == 3.0
    assert CP.run(store, cfg, now=THU).new == 1
    assert _keys(store) == [("KO", "first_fill", "2026-11-24"), ("AAPL", "enrolled", "2026-11-25"),
                            ("KO", "enrolled", "2026-11-25")]
    # the rule itself: an eve the replay has not reached gives no first fill that run, whatever `held_before` holds
    enrolled = [{"symbol": "AAPL", "event": "enrolled", "event_date": "2026-11-24", "tier": "starter", "target": 2.0}]
    buys = [{"trade_date": "2026-11-23", "type": "buy", "symbol": "AAPL"}]
    assert _events(recorded=enrolled, trades=buys) == [("AAPL", "first_fill", "2026-11-23")]
    assert _events(recorded=enrolled, trades=buys, behind={("AAPL", "2026-11-20")}) == []


def test_a_note_on_a_finished_review_is_no_second_review():
    """Reviews together (investing, 2026-12-13): `dispute`, `decide` and `reclass` add a history entry that carries the
    review's stage and a note key (`disputed`, `decided`, `reclassed`). It records his answer on that review; it is no
    review of its own."""
    doc = {"history": [
        {"stage": "reviewing", "at": "2026-12-01T10:00:00Z"},
        {"stage": "review_done", "at": "2026-12-01T12:00:00Z", "verdict": "broken"},
        {"stage": "review_done", "at": "2026-12-03T09:00:00Z", "review": "2026-12-01T12:00:00Z", "disputed": "why"},
        {"stage": "review_done", "at": "2026-12-04T09:00:00Z", "review": "2026-12-01T12:00:00Z", "decided": "hold"},
        {"stage": "review_done", "at": "2026-12-05T09:00:00Z", "review": "2026-12-01T12:00:00Z",
         "reclassed": "broken -> strike", "why": "a watch-line"},
    ]}
    assert CP.status_events(doc) == [("review", "2026-12-01")]

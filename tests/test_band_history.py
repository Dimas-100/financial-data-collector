"""The band record (derive/band_history.py, migration 0036): one permanent row per scored symbol per score date, as
the band views showed it that day. The first row written for a day stands; nothing updates or deletes one. Every
symbol, date and value here is made up."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from financial_data_collector import check as check_mod
from financial_data_collector import config as C
from financial_data_collector import sync
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import band_history as BH
from financial_data_collector.derive import split
from financial_data_collector.derive import valuation as V
from financial_data_collector.models import (AccountRef, BandDay, CashRow, HoldingBandRow, PositionRow, PriceBar,
                                             ScoreRow, Snapshot)
from financial_data_collector.store import Store

NOW = datetime(2026, 11, 14, 14, 0, tzinfo=timezone.utc)
DAY1, DAY2 = "2026-11-12", "2026-11-13"
CHECKED = "2026-11-14T13:00:00Z"
ENGINE = C.EngineSettings()                     # the thresholds in force: the defaults (25, 75, 5 years)
OTHER = C.EngineSettings(history_years=3, cheap_percentile=20.0, premium_percentile=80.0)


def _score(symbol: str, day: str, metric: str, value: float, pct: float, band: str) -> ScoreRow:
    return ScoreRow(symbol, day, metric, value, pct, band, "ok", None, (metric, "close"),
                    ({"kind": "derived", "label": f"valuation_daily {metric}", "date": day, "ref": symbol},))


def _seed(store: Store, day: str, aapl_band: str = "usual", aapl_pe: float = 28.0) -> None:
    """AAPL held (`aapl_band`, 2 of 3 primary metrics agreed) and KO a candidate (cheap), both scored on `day`."""
    store.replace_scores([
        _score("AAPL", day, "pe", aapl_pe, 0.55, "usual"),
        _score("AAPL", day, "p_fcf", 31.0, 0.6, "usual"),
        _score("AAPL", day, "ev_ebit", 24.0, 0.9, "premium"),
        _score("KO", day, "pe", 19.0, 0.1, "cheap"),
        _score("KO", day, "p_fcf", 21.0, 0.15, "cheap"),
    ], CHECKED)
    store.replace_holding_bands([HoldingBandRow("AAPL", day, aapl_band, ("missing:ps", "disagree"),
                                                ("pe", "p_fcf", "ev_ebit"), (), 2, 3)], CHECKED)
    store.replace_candidate_bands([HoldingBandRow("KO", day, "cheap", ("cheap_by:pe+p_fcf", "quality_unknown"),
                                                  ("pe", "p_fcf"), (), 2, 2)], CHECKED)


def _reseed_same_day(store: Store, aapl_band: str) -> None:
    _seed(store, DAY1, aapl_band=aapl_band, aapl_pe=44.0)


def _reseed_next_day(store: Store) -> None:
    _seed(store, DAY2)


def _open_hold(store: Store, symbol: str, field: str) -> None:
    store.check_record("scores", [Finding("scores", symbol, field, DAY1, None, "hold", "bad")], CHECKED)


def _clear_hold(store: Store) -> None:
    store.check_record("scores", [], "2026-11-14T13:30:00Z")      # the check ran again and found nothing: cleared


def _rows(store: Store) -> list[dict]:
    return [dict(r) for r in store.query("SELECT * FROM band_history ORDER BY symbol, date")]


def _row(store: Store, symbol: str) -> dict:
    (row,) = [r for r in _rows(store) if r["symbol"] == symbol]
    return row


def _rows_with_rowid(store: Store) -> list[tuple]:
    return [tuple(r) for r in store.query("SELECT rowid, * FROM band_history_raw ORDER BY rowid")]


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    _seed(s, DAY1)
    yield s
    s.close()


def test_a_day_is_recorded_from_the_views_with_its_measures(store):
    # AAPL held: usual, 2 of 3 agreed; KO a candidate: cheap
    rep = BH.run(store, ENGINE, now=NOW)
    assert (rep.seen, rep.added, rep.left_out) == (2, 2, 0)
    rows = {r["symbol"]: r for r in _rows(store)}
    assert rows["AAPL"]["held"] == 1 and rows["AAPL"]["band"] == "usual" and rows["AAPL"]["agreed"] == 2
    assert rows["KO"]["held"] == 0 and rows["KO"]["band"] == "cheap"
    assert json.loads(rows["AAPL"]["measures"])["pe"] == {"value": 28.0, "percentile_5y": 0.55,
                                                         "band": "usual", "status": "ok"}
    assert rows["AAPL"]["rules_version"] == split.RULES_VERSION
    # the rest of the row: the day, the codes as codes, the deciding metrics, every measure of the day, the stamp
    a, k = rows["AAPL"], rows["KO"]
    assert (a["date"], a["reasons"], a["deciding"], a["counted"], a["hold_ids"]) == \
           (DAY1, "missing:ps,disagree", "pe,p_fcf,ev_ebit", 3, None)
    assert sorted(json.loads(a["measures"])) == ["ev_ebit", "p_fcf", "pe"]
    assert (k["reasons"], k["deciding"], k["agreed"], k["counted"]) == ("cheap_by:pe+p_fcf,quality_unknown",
                                                                       "pe,p_fcf", 2, 2)
    assert a["recorded_at"] == k["recorded_at"] == "2026-11-14T14:00:00Z"


def test_a_row_keeps_the_thresholds_in_force_when_it_was_recorded(store):
    # the split's rules version does not cover the owner's [engine] thresholds, so each row carries them itself
    BH.run(store, OTHER, now=NOW)
    _reseed_next_day(store)
    assert BH.run(store, ENGINE, now=NOW).added == 2            # the config changed between the two days
    assert BH.run(store, ENGINE, now=NOW).added == 0
    got = [(r["symbol"], r["date"], r["rules_version"], r["cheap_percentile"], r["premium_percentile"],
            r["history_years"]) for r in _rows(store)]
    v = split.RULES_VERSION
    assert got == [("AAPL", DAY1, v, 20.0, 80.0, 3), ("AAPL", DAY2, v, 25.0, 75.0, 5),
                   ("KO", DAY1, v, 20.0, 80.0, 3), ("KO", DAY2, v, 25.0, 75.0, 5)]     # DAY1 keeps what it was made under
    cols = [r[1] for r in store.query("PRAGMA table_info(band_history)")]
    assert cols[cols.index("rules_version"):] == ["rules_version", "cheap_percentile", "premium_percentile",
                                                  "history_years", "recorded_at"]
    assert {r[1]: r[3] for r in store.query("PRAGMA table_info(band_history_raw)")
            if r[1] in ("cheap_percentile", "premium_percentile", "history_years")} == \
           {"cheap_percentile": 1, "premium_percentile": 1, "history_years": 1}        # NOT NULL, all three


def test_one_row_per_symbol_per_day_and_the_first_stands(store):
    BH.run(store, ENGINE, now=NOW)
    before = _rows_with_rowid(store)
    _reseed_same_day(store, aapl_band="premium")     # same date, a different band
    for _ in range(3):
        assert BH.run(store, ENGINE, now=NOW).added == 0
    assert _rows_with_rowid(store) == before
    # one row per symbol in the pure builder too: a symbol in both lists is taken from the held one, once
    both = {"symbol": "AAPL", "date": DAY1, "reasons": "", "deciding": "", "agreed": 0, "counted": 0,
            "hold_ids": None}
    scores = {("AAPL", DAY1): [{"metric": "pe", "value": 28.0, "percentile_5y": 0.55, "band": "usual",
                                "status": "ok"}]}
    days = BH.band_days([{**both, "band": "usual"}], [{**both, "band": "cheap"}], scores, 7, OTHER)
    assert [(d.symbol, d.held, d.band, sorted(d.measures), d.rules_version, d.cheap_percentile,
             d.premium_percentile, d.history_years) for d in days] == \
           [("AAPL", True, "usual", ["pe"], 7, 20.0, 80.0, 3)]


def test_a_new_score_date_adds_a_row_and_keeps_the_old(store):
    BH.run(store, ENGINE, now=NOW)
    _reseed_next_day(store)
    assert BH.run(store, ENGINE, now=NOW).added == 2
    assert [r["date"] for r in _rows(store) if r["symbol"] == "AAPL"] == [DAY1, DAY2]


def test_a_held_band_is_recorded_as_shown_and_kept(store):
    _open_hold(store, "AAPL", field="score:pe")
    BH.run(store, ENGINE, now=NOW)
    row = _row(store, "AAPL")
    assert row["band"] is None and row["hold_ids"] is not None
    assert json.loads(row["measures"])["pe"] == {"value": None, "percentile_5y": None, "band": None,
                                                 "status": "held"}
    assert _row(store, "KO")["band"] == "cheap"       # a hold on one symbol blanks nothing of another
    _clear_hold(store)
    assert store.query("SELECT band FROM holding_bands WHERE symbol = 'AAPL'")[0][0] == "usual"   # the view moved on
    BH.run(store, ENGINE, now=NOW)
    assert _row(store, "AAPL")["band"] is None        # the day's row is what the page showed first


def test_a_band_with_no_date_is_not_recorded(store):
    # a held symbol with no score rows: holding_bands_raw date NULL, reason no_scores
    store.replace_scores([], CHECKED)
    store.replace_candidate_bands([], CHECKED)
    store.replace_holding_bands([HoldingBandRow("VOO", None, "usual", ("no_scores",), (), ())], CHECKED)
    rep = BH.run(store, ENGINE, now=NOW)        # no day, so not "left out" either: there was no day to record
    assert (rep.seen, rep.added, rep.left_out) == (0, 0, 0) and _rows(store) == []


def test_a_band_row_without_its_scores_is_left_out(store):
    # a day's band is recorded only with the measures it was made from: a band row whose (symbol, date) has no
    # valuation_scores rows (the scores have moved on to another day) is no row, and is counted nowhere
    row = {"reasons": "", "deciding": "pe", "agreed": 1, "counted": 1, "hold_ids": None, "band": "usual"}
    pe = {"metric": "pe", "value": 28.0, "percentile_5y": 0.55, "band": "usual", "status": "ok"}
    held = [{**row, "symbol": "AAPL", "date": DAY1}, {**row, "symbol": "MSFT", "date": DAY1}]
    candidates = [{**row, "symbol": "KO", "date": DAY1}, {**row, "symbol": "VOO", "date": DAY2}]
    scores = {("AAPL", DAY1): [pe], ("MSFT", DAY1): [], ("VOO", DAY2): [pe]}        # MSFT: an empty list; KO: no key
    assert [(d.symbol, d.date, d.held) for d in BH.band_days(held, candidates, scores, 7, ENGINE)] == \
           [("AAPL", DAY1, True), ("VOO", DAY2, False)]
    # through the store: the bands stay on DAY1 while the scores move to DAY2, so nothing is seen and nothing written
    store.replace_scores([_score("AAPL", DAY2, "pe", 28.0, 0.55, "usual"),
                          _score("KO", DAY2, "pe", 19.0, 0.1, "cheap")], CHECKED)
    rep = BH.run(store, ENGINE, now=NOW)
    assert (rep.seen, rep.added, rep.left_out) == (0, 0, 2) and _rows(store) == []      # both said, neither written
    # one of the two has its scores back on the bands' day: it is recorded, the other is still counted as left out
    store.replace_scores([_score("AAPL", DAY1, "pe", 28.0, 0.55, "usual"),
                          _score("KO", DAY2, "pe", 19.0, 0.1, "cheap")], CHECKED)
    rep = BH.run(store, ENGINE, now=NOW)
    assert (rep.seen, rep.added, rep.left_out) == (1, 1, 1) and [r["symbol"] for r in _rows(store)] == ["AAPL"]


BAND_ROW = {"symbol": "AAPL", "date": DAY1, "band": "usual", "reasons": "", "deciding": "pe", "agreed": 1,
            "counted": 1, "hold_ids": None}
SCORE_ROW = {"metric": "pe", "value": 28.0, "percentile_5y": 0.55, "band": "usual", "status": "ok"}


@pytest.mark.parametrize("missing", sorted(BAND_ROW))
def test_a_band_row_missing_a_view_column_raises(missing):
    # the views guarantee every column the record reads: one gone (renamed, dropped) is a broken contract, and must
    # not be written as NULL (a blank band reads as a hold) or pass the row over (a blank date reads as no day)
    row = {k: v for k, v in BAND_ROW.items() if k != missing}
    for held, candidates in (([row], []), ([], [row])):
        with pytest.raises(KeyError, match=missing):
            BH.band_days(held, candidates, {("AAPL", DAY1): [SCORE_ROW]}, 7, ENGINE)


@pytest.mark.parametrize("missing", sorted(SCORE_ROW))
def test_a_score_row_missing_a_view_column_raises(missing):
    score = {k: v for k, v in SCORE_ROW.items() if k != missing}
    with pytest.raises(KeyError, match=missing):
        BH.band_days([BAND_ROW], [], {("AAPL", DAY1): [score]}, 7, ENGINE)
    (day,) = BH.band_days([BAND_ROW], [], {("AAPL", DAY1): [SCORE_ROW]}, 7, ENGINE)       # whole rows: one day
    assert day.measures == {"pe": {"value": 28.0, "percentile_5y": 0.55, "band": "usual", "status": "ok"}}


def test_the_view_reads_read_only(store):
    BH.run(store, ENGINE, now=NOW)
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        assert [r[1] for r in ro.execute("PRAGMA table_info(band_history)")][:4] == ["symbol", "date", "held", "band"]
        assert ro.execute("SELECT COUNT(*) FROM band_history").fetchone()[0] == 2
    finally:
        ro.close()
    assert store.counts()["band_history_raw"] == 2


def test_a_row_the_table_refuses_raises_and_writes_nothing(store):
    # only a day already recorded is skipped: a band the table does not allow is an error, not a silent gap
    good = BandDay("MSFT", DAY1, False, "usual", (), (), 0, 0, None, {}, split.RULES_VERSION, 25.0, 75.0, 5)
    bad = BandDay("AAPL", DAY1, True, "fair", (), (), 0, 0, None, {}, split.RULES_VERSION, 25.0, 75.0, 5)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_band_days([good, bad], "2026-11-14T14:00:00Z")
    assert _rows(store) == []                         # one transaction: the good row before it is not kept either
    for at in (11, 12, 13):                           # a row with a threshold missing is refused too: none is optional
        values = ["KO", DAY1, False, "cheap", (), (), 0, 0, None, {}, split.RULES_VERSION, 25.0, 75.0, 5]
        values[at] = None
        with pytest.raises(sqlite3.IntegrityError):
            store.add_band_days([good, BandDay(*values)], "2026-11-14T14:00:00Z")
        assert _rows(store) == []


# ---- the engine step (sync._step_engine): the day is recorded right after the split published its bands ------------

def _scored_stock(s: Store, symbol: str) -> None:
    s.upsert_security(symbol, asset_type="stock", first_seen="2025-01-01")
    day, bars = datetime(2026, 11, 13), []
    while len(bars) < 30:
        if day.weekday() < 5:
            bars.append(PriceBar(day.strftime("%Y-%m-%d"), 100.0, 100.0, 0.0, 1.0))
        day -= timedelta(days=1)
    s.write_prices(symbol, bars[::-1], "tiingo", fetched_at=datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc))


def _project(root: Path, targets: bool = True, engine: str = ""):
    """A project whose engine gate is open: AAPL held in the one configured account and KO held nowhere, both stocks
    with a close on DAY2, and a full check run covering the newest derive. `targets=False`: the targets file the
    config names is not there, so the split publishes its bands and then skips. `engine`: the lines of an [engine]
    section, when the thresholds are not the defaults."""
    C.init_project(root)
    path = root / "sizing-targets.json"
    if targets:
        path.write_text(json.dumps({"last_revised": "2026-11-01", "brokerage": [{"ticker": "AAPL", "target": 60.0}]}),
                        encoding="utf-8")
    (root / "config.toml").write_text(f'[allocation]\ntargets = "{path.as_posix()}"\n'
                                      '\n[allocation.accounts]\nbrokerage = "Sample Brokerage"\n'
                                      + (f"\n[engine]\n{engine}" if engine else ""), encoding="utf-8")
    cfg = C.load_config(root)
    acct = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
    s = Store.open(cfg.db_path)
    try:
        for symbol in ("AAPL", "KO"):
            _scored_stock(s, symbol)
        s.replace_rows("valuation_daily", V.COLUMNS, [tuple(
            {"symbol": symbol, "date": DAY2, "close": 100.0, "status": "ok"}.get(c) for c in V.COLUMNS)
            for symbol in ("AAPL", "KO")])
        s.write_snapshot(Snapshot(DAY2, "fidelity_csv", [PositionRow(acct, "AAPL", None, 1.0, 100.0, 100.0)],
                                  [CashRow(acct, 500.0)]))
        s.log_run("r1", "derive", "ok", 0, "", "2026-11-14T13:00:00Z", "2026-11-14T13:01:00Z", "manual")
        s.check_log_run("c1", started_at="2026-11-14T13:30:00Z", finished_at="2026-11-14T13:30:00Z",
                        derive_run_id="r1", checks_run=9, holds=0, warns=0, error=None)
    finally:
        s.close()
    return cfg


def _engine(cfg) -> tuple[str, str]:
    (step,) = sync.run_sync(cfg, now=NOW, sleep=lambda s: None, only=["engine"]).steps
    assert len(step.message.splitlines()) == 1, step.message
    return step.status, step.message


def _recorded(cfg) -> list[dict]:
    s = Store.open(cfg.db_path, migrate=False)
    try:
        return _rows(s)
    finally:
        s.close()


def test_the_engine_step_records_the_day_after_the_split(tmp_path: Path):
    cfg = _project(tmp_path)
    status, message = _engine(cfg)              # a sync whose check and split both run
    assert "band record: 2 new of 2" in message and status == "ok", message
    # said between the split and the check of what the split wrote, where it ran
    assert message.endswith("; split: 1 new, 0 replaced, 0 spent; band record: 2 new of 2; "
                            "split checks: 0 holds, 0 warnings, 0 errors; checkpoints: 0 new"), message
    assert [(r["symbol"], r["date"], r["held"], r["recorded_at"]) for r in _recorded(cfg)] == \
           [("AAPL", DAY2, 1, "2026-11-14T14:00:00Z"), ("KO", DAY2, 0, "2026-11-14T14:00:00Z")]
    assert {(r["rules_version"], r["cheap_percentile"], r["premium_percentile"], r["history_years"])
            for r in _recorded(cfg)} == {(split.RULES_VERSION, 25.0, 75.0, 5)}        # the config's defaults
    before = _recorded(cfg)
    status, message = _engine(cfg)              # the same day again: seen, nothing new, no row touched
    assert "; band record: 0 new of 2; " in message and status == "ok", message
    assert _recorded(cfg) == before


def test_the_engine_step_stamps_the_thresholds_of_its_config(tmp_path: Path):
    cfg = _project(tmp_path, engine="history_years = 3\ncheap_percentile = 20\npremium_percentile = 80\n")
    status, message = _engine(cfg)
    assert "; band record: 2 new of 2; " in message and status == "ok", message
    assert [(r["symbol"], r["rules_version"], r["cheap_percentile"], r["premium_percentile"], r["history_years"])
            for r in _recorded(cfg)] == [("AAPL", split.RULES_VERSION, 20.0, 80.0, 3),
                                         ("KO", split.RULES_VERSION, 20.0, 80.0, 3)]


def test_the_engine_step_says_how_many_bands_were_left_out(tmp_path: Path, monkeypatch):
    cfg = _project(tmp_path)
    seen = []

    def some_left_out(store, engine, *, now):   # two band rows whose scores are not on their date
        seen.append(engine)
        return BH.BandRecordReport(seen=3, added=1, left_out=2)

    monkeypatch.setattr(BH, "run", some_left_out)
    status, message = _engine(cfg)
    assert "; split: 1 new, 0 replaced, 0 spent; band record: 1 new of 3, 2 left out; split checks: 0 holds, " \
           "0 warnings, 0 errors" in message and status == "ok", message      # said, and not an error
    assert seen == [cfg.engine]                 # the record is handed the engine settings of the run's config


def test_no_record_when_the_split_did_not_run(tmp_path: Path, monkeypatch):
    cfg = _project(tmp_path)
    s = Store.open(cfg.db_path)
    _seed(s, DAY1)                              # bands an earlier run left in the views: not this run's, not recorded
    s.close()
    real_check = check_mod.run_check

    def fake(*a, **k):                          # the score re-check fails: the step returns before the split
        if list(k["only"]) == ["scores"]:
            return check_mod.CheckReport(run_id="x", holds=0, warns=0, errors=["scores: ValueError: boom"])
        return real_check(*a, **k)

    monkeypatch.setattr(check_mod, "run_check", fake)
    status, message = _engine(cfg)
    assert message.endswith("; split: score re-check failed; checkpoints: 0 new") and status == "ok", message
    assert "band record" not in message and _recorded(cfg) == []
    monkeypatch.setattr(check_mod, "run_check", real_check)
    s = Store.open(cfg.db_path)                 # and the engine's own gate shut: no check run covers the newest derive
    s.log_run("r2", "derive", "ok", 0, "", "2026-11-14T13:40:00Z", "2026-11-14T13:41:00Z", "manual")
    s.close()
    status, message = _engine(cfg)
    assert status == "skipped" and "band record" not in message and _recorded(cfg) == [], message


def test_no_record_after_a_split_error(tmp_path: Path, monkeypatch):
    # a split that raised cannot say the band tables are this run's: it may have failed before it published, and
    # the tables then hold an earlier run's bands. Nothing is recorded, and the step says so.
    cfg = _project(tmp_path)
    s = Store.open(cfg.db_path)
    _seed(s, DAY2)                              # an earlier run's bands in both band tables, not recorded yet, on the
    s.close()                                   # date this run scores: a record would find measures and write them

    def broken(*a, **k):                        # split.run raises before it publishes anything
        raise RuntimeError("boom")

    monkeypatch.setattr(split, "run", broken)
    status, message = _engine(cfg)
    assert status == "error" and message.count("band record") == 1, message
    assert "; split: RuntimeError: boom; band record: not recorded (split failed); split checks: 0 holds, " \
           "0 warnings, 0 errors; checkpoints: 0 new | " in message, message
    assert _recorded(cfg) == []
    s = Store.open(cfg.db_path, migrate=False)  # the stale bands were there to be recorded
    try:
        assert [r[0] for r in s.query("SELECT symbol FROM holding_bands UNION SELECT symbol FROM candidate_bands "
                                      "ORDER BY 1")] == ["AAPL", "KO"]
    finally:
        s.close()


def test_a_skipped_split_still_records_the_bands_it_published(tmp_path: Path):
    cfg = _project(tmp_path, targets=False)     # no targets file: split.run publishes the bands, then skips
    status, message = _engine(cfg)
    assert "band record: 2 new of 2" in message and "split: no targets file" in message, message
    assert message.endswith("; split: no targets file; band record: 2 new of 2; checkpoints: 0 new") and status == "ok", message
    assert [(r["symbol"], r["held"]) for r in _recorded(cfg)] == [("AAPL", 1), ("KO", 0)]


def test_a_record_error_is_said_and_the_split_check_still_runs(tmp_path: Path, monkeypatch):
    cfg = _project(tmp_path)
    ran = []
    real_check = check_mod.run_check
    monkeypatch.setattr(check_mod, "run_check", lambda *a, **k: (ran.extend(k["only"]), real_check(*a, **k))[1])

    def broken(store, engine, *, now):
        raise RuntimeError("no\nluck")

    monkeypatch.setattr(BH, "run", broken)
    status, message = _engine(cfg)
    assert "band record: RuntimeError" in message and "split checks:" in message and status == "error", message
    assert "; split: 1 new, 0 replaced, 0 spent; band record: RuntimeError: no luck; split checks: 0 holds, " \
           "0 warnings, 0 errors; checkpoints: 0 new | " in message, message          # named in one line, then the traceback's tail
    assert ran == ["scores", "split"] and _recorded(cfg) == []


def test_a_record_error_after_a_skipped_split_makes_the_step_an_error(tmp_path: Path, monkeypatch):
    cfg = _project(tmp_path, targets=False)     # the split skips: the step returns right after the record

    def broken(store, engine, *, now):
        raise RuntimeError("no luck")

    monkeypatch.setattr(BH, "run", broken)
    status, message = _engine(cfg)
    assert status == "error" and "split checks" not in message, message
    assert "; split: no targets file; band record: RuntimeError: no luck; checkpoints: 0 new | " in message, message
    assert _recorded(cfg) == []

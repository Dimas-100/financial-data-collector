"""The workbooks (export/xlsx.py, export/workbook.py): one Excel file per name, rebuilt by the sync's last step from
the warehouse and the investing folder, written outside every repo. A workbook is a view: nothing reads one back.
Before the owner's journal call on a name nothing of a thesis, a brief, a red-team report or a suggested score is in
it (decision D8); his reason and his scores are never in it; no account is named and only the brokerage is read.
Every company, date, price, figure and file here is made up, and every workbook is written under tmp_path."""
import dataclasses
import json
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from financial_data_collector import config as C
from financial_data_collector import sync
from financial_data_collector.check.findings import Finding
from financial_data_collector.derive import valuation as V
from financial_data_collector.export import workbook as W
from financial_data_collector.export import xlsx as X
from financial_data_collector.models import (AccountRef, BandDay, CashRow, Checkpoint, EarningsEvent, FigureRow,
                                             JournalCall, LineItem, NewsLogRow, PositionRow, PriceBar, Snapshot,
                                             TransactionRow)
from financial_data_collector.store import Store

M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NOW = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)
TODAY = "2026-11-19"
FETCHED = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)      # long after every bar below: each is a final close
BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage", external_key="X99887766")
TRADING = AccountRef("Sample Trading", "trading", "other", "brokerage", external_key="W55443322")
RETIREMENT = AccountRef("Sample Retirement", "retirement", "fidelity", "roth_ira", external_key="R11223344")
MEASURES = {"pe": {"value": 25.0, "percentile_5y": 40.0, "band": "usual", "status": "ok"},
            "p_fcf": {"value": 30.0, "percentile_5y": 50.0, "band": "usual", "status": "ok"}}
ARGUMENT = ("THESIS WORDS", "BRIEF WORDS", "RED TEAM WORDS", "SUGGESTED SCORE", "PROPOSED NOTE")
BLOCK = {
    "version": 1, "ticker": "AAPL",
    "revenue_lines": [{"basis": "year", "unit": "USD millions", "periods": ["FY2024", "FY2025"],
                       "lines": [{"name": "Devices", "values": [300.0, 320.0], "refs": ["F1"]},
                                 {"name": "Services", "values": [None, 95.0], "refs": ["F2"]}]}],
    "metrics": [{"name": "Paid accounts", "definition": "accounts that paid in the quarter", "unit": "millions",
                 "periods": ["Q1 FY2026", "Q2 FY2026"], "values": [61.0, 63.5], "refs": ["F3"]}],
    "guidance": [{"given": "2026-10-29", "measure": "Total revenue", "covers": "FY2026", "low": 410.0, "high": 425.0,
                  "unit": "USD millions", "refs": ["F4"]}],
    "peers_named_in": ["F5"],
    "peers": [{"name": "Example Peer", "filing": "10-K FY2025", "revenue": 900.0, "revenue_period": "FY2025",
               "unit": "USD millions", "size": {"name": "Customer accounts", "value": 4.1, "unit": "millions"},
               "refs": ["F6"]}]}


# ---- reading a written file back (tests only: the collector itself never does) ----------------------------------

def _open(path: Path) -> dict[str, SimpleNamespace]:
    """A written workbook as {sheet name: (cells {A1: value}, formulas {A1: text}, root, part)}, in sheet order.
    A cell in a date style reads back as a date; a string through the shared strings."""
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        parts = {name: z.read(name) for name in z.namelist()}
    for name, raw in parts.items():
        ET.fromstring(raw)                                           # every part is well-formed XML
    strings = ["".join(t.text or "" for t in si.iter(f"{M}t"))
               for si in ET.fromstring(parts["xl/sharedStrings.xml"]).findall(f"{M}si")]
    styles = ET.fromstring(parts["xl/styles.xml"])
    codes = {f.get("numFmtId"): f.get("formatCode") for f in styles.iter(f"{M}numFmt")}
    dated = {i for i, xf in enumerate(styles.find(f"{M}cellXfs")) if "yy" in codes.get(xf.get("numFmtId"), "")}
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(parts["xl/_rels/workbook.xml.rels"])}
    out: dict[str, SimpleNamespace] = {}
    for sheet in ET.fromstring(parts["xl/workbook.xml"]).find(f"{M}sheets"):
        part = "xl/" + rels[sheet.get(f"{R}id")]
        root = ET.fromstring(parts[part])
        cells, formulas = {}, {}
        for c in root.iter(f"{M}c"):
            f, v = c.find(f"{M}f"), c.find(f"{M}v")
            if f is not None:
                formulas[c.get("r")] = f.text
            if v is None:
                continue
            if c.get("t") == "s":
                cells[c.get("r")] = strings[int(v.text)]
            elif c.get("t") == "b":
                cells[c.get("r")] = v.text == "1"
            elif int(c.get("s", "0")) in dated:
                cells[c.get("r")] = date(1899, 12, 30) + timedelta(days=int(float(v.text)))
            else:
                cells[c.get("r")] = float(v.text)
        out[sheet.get("name")] = SimpleNamespace(cells=cells, formulas=formulas, root=root, part=part, parts=parts)
    return out


def _split(ref: str) -> tuple[str, int]:
    letters = "".join(ch for ch in ref if ch.isalpha())
    return letters, int(ref[len(letters):])


def _records(sheet: SimpleNamespace) -> list[dict]:
    """The sheet's data rows as {header: value}, a blank cell left out."""
    header = {_split(ref)[0]: value for ref, value in sheet.cells.items() if _split(ref)[1] == 1}
    rows: dict[int, dict] = {}
    for ref, value in sheet.cells.items():
        column, row = _split(ref)
        if row > 1:
            rows.setdefault(row, {})[header[column]] = value
    return [rows[n] for n in sorted(rows)]


def _column(sheet: SimpleNamespace, title: str) -> str:
    return next(_split(ref)[0] for ref, value in sheet.cells.items() if _split(ref)[1] == 1 and value == title)


def _texts(path: Path) -> str:
    """Everything a person could read in the file: every part's text, joined."""
    with zipfile.ZipFile(path) as z:
        return "\n".join(z.read(name).decode("utf-8") for name in z.namelist())


# ---- an invented warehouse and investing folder -----------------------------------------------------------------

@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    for symbol in ("AAPL", "MSFT", "KO", "NVDA"):
        s.upsert_security(symbol, asset_type="stock", first_seen="2025-01-01")
    s.set_security_cik("AAPL", "0000000001", "Sample Devices Inc")
    yield s
    s.close()


@pytest.fixture
def content(tmp_path: Path) -> Path:
    folder = tmp_path / "investing"
    folder.mkdir()
    return folder


@pytest.fixture
def cfg(tmp_path: Path, content: Path) -> C.Config:
    C.init_project(tmp_path)
    loaded = C.load_config(tmp_path)
    return dataclasses.replace(
        loaded, investing_dir=content, workbook=C.WorkbookSettings(enabled=True, dir=tmp_path / "out" / "workbooks"),
        allocation=dataclasses.replace(loaded.allocation, targets=tmp_path / "sizing-targets.json",
                                       accounts={"brokerage": BROKERAGE.label, "roth": RETIREMENT.label}))


def _days(first: str, last: str) -> list[str]:
    day, end, out = date.fromisoformat(first), date.fromisoformat(last), []
    while day <= end:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def _bars(store: Store, symbol: str, closes: dict[str, float]) -> None:
    store.write_prices(symbol, [PriceBar(day, close, close, 0.0, 1.0) for day, close in sorted(closes.items())],
                       "tiingo", fetched_at=FETCHED)


def _snapshot(store: Store, day: str, held: dict[str, tuple[float, float]], account: AccountRef = BROKERAGE) -> None:
    store.write_snapshot(Snapshot(day, "fidelity_csv", [PositionRow(account, s, None, units, None, value)
                                                         for s, (units, value) in held.items()],
                                  [CashRow(account, 50.0)]))


def _trade(store: Store, day: str, kind: str, symbol: str, units: float, price: float,
           account: AccountRef = BROKERAGE) -> None:
    amount = units * price if kind == "sell" else -units * price
    store.write_transactions([TransactionRow(account, day, kind, symbol, units, price, amount, None,
                                             f"YOU {kind.upper()} {account.external_key}", "test")])


def _primer(content: Path, symbol: str, block: dict | None = BLOCK, stage: str = "primed") -> None:
    folder = content / "research" / "primers"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{symbol}.json").write_text(json.dumps(
        {"ticker": symbol, "stage": stage, "started": "2026-11-10T15:00:00Z", "updated": "2026-11-10T16:00:00Z"}),
        encoding="utf-8")
    (folder / f"{symbol}.md").write_text("# A primer\n", encoding="utf-8")
    if block is not None:
        (folder / f"{symbol}.data.json").write_text(json.dumps(dict(block, ticker=symbol)), encoding="utf-8")


def _status(content: Path, symbol: str, *history: tuple[str, str], kind: str = "candidate",
            verdict: str | None = None) -> None:
    folder = content / "research" / "pipeline"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{symbol}.json").write_text(json.dumps(
        {"ticker": symbol, "kind": kind, "stage": history[-1][0], "started": history[0][1],
         "updated": history[-1][1], "verdict": verdict, "red_team": {"points": 4, "open": 0},
         "proposed": {"conviction": "SUGGESTED SCORE", "note": "PROPOSED NOTE"},
         "history": [{"stage": stage, "at": at} for stage, at in history]}), encoding="utf-8")
    (folder / f"{symbol}-redteam.md").write_text("RED TEAM WORDS\n", encoding="utf-8")


def _journal(content: Path, *calls: tuple[str, str, str]) -> None:
    (content / "journal").mkdir(exist_ok=True)
    (content / "journal" / "picks.jsonl").write_text("".join(json.dumps(
        {"date": day, "ticker": ticker, "band": "usual", "close": 131.25, "call": call, "reason": "MY OWN WORDS",
         "moat": 2, "predictability": 3, "seen_summary": False}) + "\n" for day, ticker, call in calls),
        encoding="utf-8")


def _ledger(store: Store, content: Path, symbol: str = "AAPL", confirmed: bool = True,
            status: str = "active") -> None:
    """A figures ledger: the folder that makes it a tracked name, and its rows as the engine step publishes them."""
    folder = content / "tracking" / symbol
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "metrics.json").write_text(json.dumps({"ticker": symbol, "status": "active", "confirmed": True,
                                                     "metrics": [], "watch": []}), encoding="utf-8")
    source = "0000000001-26-000009 exhibit 99.1"
    store.replace_company_figures([
        FigureRow(symbol, 1, "seats", "Seats sold", "metric", "thousands", "2026-06-30", "Q3 FY2026", 410.0, None,
                  None, source, "2026-11-12", confirmed, status),
        FigureRow(symbol, 2, "seats", "Seats sold", "metric", "thousands", "2026-09-30", "Q4 FY2026", 432.0, None,
                  None, source, "2026-11-12", confirmed, status),
        FigureRow(symbol, 3, "cloud", "Cloud revenue", "line", "USD millions", "2026-09-30", "Q4 FY2026", 77.0, None,
                  None, source, "2026-11-12", confirmed, status),
        FigureRow(symbol, 4, "outlook", "Revenue outlook", "guidance", "USD millions", "2027-09-30", "FY2027", None,
                  450.0, 470.0, source, "2026-11-12", confirmed, status)], [], [])


def _statements(store: Store) -> None:
    """Twelve quarters and five years of the sample company: revenue, operating income, cash from operations and
    capital spending, each a round invented number that grows."""
    items: list[LineItem] = []
    ends = ["2023-12-31", "2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30",
            "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
    for i, end in enumerate(ends):
        year, quarter = int(end[:4]), (int(end[5:7]) - 1) // 3 + 1
        for line, value in (("revenue", 1000.0 + 50 * i), ("operating_income", 200.0 + 20 * i),
                            ("ocf", 300.0 + 10 * i), ("capex", 40.0)):
            filed = (date.fromisoformat(end) + timedelta(days=28)).isoformat()
            items.append(LineItem(line, "quarter", "", end, year, quarter, value, "Sample", filed,
                                  f"0000000001-26-{i:06d}"))
    for i, year in enumerate(range(2021, 2026)):
        for line, value in (("revenue", 4000.0 + 400 * i), ("operating_income", 800.0 + 100 * i),
                            ("ocf", 1200.0 + 50 * i), ("capex", 160.0)):
            items.append(LineItem(line, "annual", "", f"{year}-12-31", year, None, value, "Sample",
                                  f"{year + 1}-02-01", f"0000000001-22-{i:06d}"))
    store.replace_line_items("0000000001", items)


def _valuation(store: Store, *rows: dict) -> None:
    store.replace_rows("valuation_daily", V.COLUMNS,
                       [tuple({"status": "ok", **row}.get(c) for c in V.COLUMNS) for row in rows])


def _checkpoint(symbol: str, event: str, day: str, **over) -> Checkpoint:
    base = dict(close=120.0, close_date=day, high_52w=140.0, low_52w=90.0, band="usual", measures=MEASURES, pe=25.0,
                revenue_ttm=4000.0, fcf_ttm=900.0, weight=4.0, maximum=6.0, tier="core", target=4.0,
                metrics={"seats": {"value": 432.0, "period": "Q4 FY2026"}})
    return Checkpoint(symbol, event, day, **{**base, **over})


def _full(store: Store, content: Path) -> None:
    """AAPL with everything: 14 months of closes, ranges, a band record of its last days, valuations, statements, a
    ledger, a primer, a research run, news, an earnings report, checkpoints and trades in three accounts."""
    days = _days("2025-10-01", "2026-11-18")
    closes = {day: 100.0 + i * 0.1 for i, day in enumerate(days)}
    _bars(store, "AAPL", closes)
    store.replace_range_52w("AAPL", [(day, closes[day] + 5.0, 95.0) for day in days])
    store.add_band_days([BandDay("AAPL", day, True, "usual", (), ("pe", "p_fcf"), 2, 2, None, MEASURES, 1, 25.0,
                                 75.0, 5) for day in ("2026-11-17", "2026-11-18")], "2026-11-18T22:00:00Z")
    _valuation(store, *[{"symbol": "AAPL", "date": day, "close": closes[day], "pe": 24.0 + i * 0.01,
                         "revenue_ttm": 4000.0, "fcf_ttm": 900.0} for i, day in enumerate(days)])
    _statements(store)
    _ledger(store, content)
    _primer(content, "AAPL")
    _status(content, "AAPL", ("researching", "2026-11-11T15:00:00Z"), ("audited", "2026-11-12T15:00:00Z"))
    (content / "theses").mkdir()
    (content / "theses" / "AAPL.md").write_text("THESIS WORDS\n", encoding="utf-8")
    (content / "research" / "AAPL-2026-11-12-review.md").write_text("BRIEF WORDS\n", encoding="utf-8")
    store.add_news_log([
        NewsLogRow("AAPL", "2026-10-29", "primary", "filing", "SEC", "8-K: 2.02 Results of operations",
                   "https://www.sec.gov/Archives/edgar/data/1/000000000126000009-index.htm", "0000000001-26-000009",
                   "2.02", False),
        NewsLogRow("AAPL", "2026-11-03", "tier1", "news", "reuters.com", "Sample Devices opens a plant",
                   "https://example.org/a", None, "", False),
        NewsLogRow("AAPL", "2026-11-04", "primary", "news", "businesswire.com", "Sample Devices names a new chair",
                   "https://example.org/c", None, "", False),
        NewsLogRow("AAPL", "2026-11-05", "tier2", "news", "Benzinga", "=HYPERLINK(\"x\") and <b> & more",
                   "https://example.org/b", None, "", False)], "2026-11-06T00:00:00Z")
    store.replace_earnings("AAPL", [EarningsEvent("AAPL", "2026-10-29", "after_close", "0000000001-26-000009", 1.0,
                                                  1.1, 10.0, "sec", "yahoo", "yahoo")])
    store.replace_earnings_reactions("AAPL", [("2026-10-29", "after_close", "2026-10-30", 0.031, -0.004)])
    store.add_checkpoints([_checkpoint("AAPL", "audited", "2026-11-12"), _checkpoint("AAPL", "call", "2026-11-16")],
                          "2026-11-16T22:00:00Z")
    _snapshot(store, "2026-11-18", {"AAPL": (3.0, 435.0), "SPAXX": (50.0, 50.0)})
    _snapshot(store, "2026-11-18", {"AAPL": (40.0, 5800.0), "NVDA": (2.0, 300.0)}, TRADING)
    _snapshot(store, "2026-11-18", {"MSFT": (1.0, 400.0)}, RETIREMENT)
    _trade(store, "2026-11-17", "buy", "AAPL", 3.0, 140.5)
    _trade(store, "2026-11-14", "buy", "AAPL", 40.0, 139.0, TRADING)
    _trade(store, "2026-11-13", "buy", "AAPL", 7.0, 138.0, RETIREMENT)


# ---- the writer -------------------------------------------------------------------------------------------------

def test_the_file_opens_as_a_valid_xlsx(tmp_path: Path):
    first = X.Sheet("First", ["Day", "Words", "Count", "Share", "Sum"],
                    [[date(2026, 11, 19), "plain", 3, 0.25, None],
                     [None, "=NOT(A1) <b> & \"quoted\"\x0b", 4.5, None, 7.5],
                     [date(2025, 1, 2), "", True, float("nan"), None]],
                    {2: "integer", 3: "percent"}, {(0, 4): "C2+D2", (1, 4): "=C3+D3"})
    path = tmp_path / "deep" / "book.xlsx"
    path.parent.mkdir()
    X.write(path, [first, X.Sheet("Second sheet", ["Only"], [])])

    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        types = ET.fromstring(z.read("[Content_Types].xml"))
    assert {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/_rels/workbook.xml.rels", "xl/styles.xml",
            "xl/sharedStrings.xml", "xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"} <= names
    overrides = {o.get("PartName") for o in types if o.tag.endswith("Override")}
    assert {"/xl/workbook.xml", "/xl/worksheets/sheet1.xml", "/xl/worksheets/sheet2.xml"} <= overrides
    assert len([n for n in names if n.startswith("xl/worksheets/")]) == 2          # one part per sheet

    book = _open(path)
    assert list(book) == ["First", "Second sheet"]
    cells, formulas = book["First"].cells, book["First"].formulas
    assert [cells[r] for r in ("A1", "B1", "C1", "D1", "E1")] == ["Day", "Words", "Count", "Share", "Sum"]
    assert cells["A2"] == date(2026, 11, 19) and cells["A4"] == date(2025, 1, 2)   # dates as dates
    assert cells["C2"] == 3.0 and cells["D2"] == 0.25 and cells["C3"] == 4.5       # numbers as numbers
    assert cells["B2"] == "plain" and cells["B3"] == "=NOT(A1) <b> & \"quoted\""   # a string stays a string
    assert cells["C4"] is True
    assert "A3" not in cells and "B4" not in cells and "D4" not in cells          # nothing, "" and NaN: no cell value
    assert formulas == {"E2": "C2+D2", "E3": "C3+D3"}                               # formulas as formulas
    assert cells["E3"] == 7.5 and "E2" not in cells                                 # with the value given, when one is

    root = book["First"].root
    pane = root.find(f"{M}sheetViews/{M}sheetView/{M}pane")
    assert (pane.get("ySplit"), pane.get("topLeftCell"), pane.get("state")) == ("1", "A2", "frozen")
    assert root.find(f"{M}autoFilter").get("ref") == "A1:E4"
    assert len(root.find(f"{M}cols")) == 5 and all(float(c.get("width")) > 0 for c in root.find(f"{M}cols"))
    assert book["Second sheet"].cells == {"A1": "Only"}
    assert book["Second sheet"].root.find(f"{M}autoFilter").get("ref") == "A1:A1"
    assert not list(path.parent.glob("*.tmp"))                                      # the temporary file is gone


def test_a_sheet_name_excel_would_refuse_is_refused(tmp_path: Path):
    for bad in ("", "x" * 32, "a/b", "a[b]", "one:two"):
        with pytest.raises(ValueError):
            X.write(tmp_path / "b.xlsx", [X.Sheet(bad, ["A"], [])])
    with pytest.raises(ValueError):
        X.write(tmp_path / "b.xlsx", [X.Sheet("Same", ["A"], []), X.Sheet("same", ["A"], [])])
    assert not list(tmp_path.glob("b.xlsx*"))


def test_the_same_sheets_give_the_same_bytes(tmp_path: Path):
    sheets = [X.Sheet("One", ["A", "B"], [["x", 1.5], ["y", date(2026, 1, 1)]], {}, {(0, 1): "1+1"})]
    assert X.to_bytes(sheets) == X.to_bytes(sheets)
    assert X.ref(0, 0) == "A2" and X.ref(3, 27) == "AB5"


# ---- which names ------------------------------------------------------------------------------------------------

def test_names_are_those_with_a_primer_a_ledger_or_a_brokerage_position(store, content, cfg):
    _primer(content, "KO", None)
    _primer(content, "ZZZZ", None, stage="failed")                  # a primer that did not land is not one
    _ledger(store, content, "MSFT")
    _snapshot(store, "2026-11-18", {"AAPL": (3.0, 435.0), "SPAXX": (50.0, 50.0)})       # the cash fund is not a name
    _snapshot(store, "2026-11-18", {"NVDA": (2.0, 300.0)}, TRADING)                      # another account: never
    assert W.names(store, cfg) == ["AAPL", "KO", "MSFT"]
    no_folder = dataclasses.replace(cfg, investing_dir=None)
    assert W.names(store, no_folder) == ["AAPL"]
    unnamed = dataclasses.replace(cfg, allocation=dataclasses.replace(cfg.allocation, accounts={}))
    assert W.names(store, unnamed) == ["KO", "MSFT"]


# ---- the sheets -------------------------------------------------------------------------------------------------

def test_sheets_are_the_specs_nine_in_order(store, content, cfg):
    _full(store, content)
    expected = ["Summary", "Statements Q", "Statements FY", "Figures", "Guidance", "Market", "Events", "News",
                "My record"]
    assert list(W.SHEETS) == expected
    assert [s.name for s in W.build(store, cfg, "AAPL", TODAY)] == expected
    assert [s.name for s in W.build(store, cfg, "KO", TODAY)] == expected       # a name with nothing: nine all the same
    report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left, report.notes) == (1, 0, [])
    path = cfg.workbook.dir / "AAPL.xlsx"
    book = _open(path)
    assert list(book) == expected
    assert sorted(n for n in next(iter(book.values())).parts if n.startswith("xl/worksheets/")) == [
        f"xl/worksheets/sheet{i}.xml" for i in range(1, 10)]
    for sheet in book.values():                                       # each: a frozen header and a filter on it
        assert sheet.root.find(f"{M}sheetViews/{M}sheetView/{M}pane").get("state") == "frozen"
        assert sheet.root.find(f"{M}autoFilter") is not None

    summary = {r["Item"]: r for r in _records(book["Summary"])}
    newest = 100.0 + (len(_days("2025-10-01", "2026-11-18")) - 1) * 0.1
    assert summary["Symbol"]["Value"] == "AAPL" and summary["As of"]["Value"] == date(2026, 11, 19)
    assert summary["Latest close"]["Value"] == pytest.approx(newest)
    assert summary["Latest close"]["Date or period"] == date(2026, 11, 18)
    assert summary["52-week high"]["Value"] == pytest.approx(newest + 5.0) and summary["52-week low"]["Value"] == 95.0
    assert summary["Band"]["Value"] == "usual" and summary["Band"]["Date or period"] == date(2026, 11, 18)
    assert summary["52-week high"]["Date or period"] == date(2026, 11, 18)        # the range says the day it is of
    # where a name stands is not this module's to say: no stage row, and none of its words anywhere in the file
    assert "Stage" not in summary and not hasattr(W, "stage")
    assert not any(word in _texts(path) for word in ("Stage", "Your call", "Your plan", "Decided", "Flagged"))
    assert "Shares" not in "".join(summary) and "Cost" not in "".join(summary)

    news = _records(book["News"])
    assert [r["Date"] for r in news] == [date(2026, 11, 5), date(2026, 11, 4), date(2026, 11, 3),
                                         date(2026, 10, 29)]                                           # newest first
    assert news[2]["Outlet"] == "Reuters" and news[2]["Tier"] == "tier1" and news[1]["Outlet"] == "Business Wire"
    assert "Amended" not in news[3] and news[3]["Items"] == "2.02" and news[3]["Link"].startswith("https://www.sec.gov/")
    assert news[0]["Headline"] == "=HYPERLINK(\"x\") and <b> & more" and not book["News"].formulas     # words, not a formula

    events = _records(book["Events"])
    kinds = [(r["Date"], r["Kind"], r["Event"]) for r in events]
    assert (date(2026, 10, 29), "earnings", "earnings report, after_close") in kinds
    assert (date(2026, 10, 29), "filing", "8-K: 2.02 Results of operations") in kinds                    # Primary only:
    assert (date(2026, 11, 4), "release", "Sample Devices names a new chair") in kinds                   # its 8-K, its release
    assert not any("plant" in r["Event"] or "HYPERLINK" in r["Event"] for r in events)                   # never a story
    assert (date(2026, 11, 12), "checkpoint", "audited") in kinds and (date(2026, 11, 17), "fill", "buy") in kinds
    assert kinds == sorted(kinds, key=lambda k: k[0])
    report_row = next(r for r in events if r["Kind"] == "earnings")
    assert (report_row["Move"], report_row["Market move"], report_row["Reaction day"]) == (0.031, -0.004,
                                                                                         date(2026, 10, 30))


def test_margins_and_growth_are_formulas(store, content, cfg):
    _full(store, content)
    W.run(store, cfg, now=NOW)
    book = _open(cfg.workbook.dir / "AAPL.xlsx")
    for name, count, back in (("Statements Q", 12, 4), ("Statements FY", 5, 1)):
        sheet = book[name]
        rows = _records(sheet)
        assert len(rows) == count
        assert [r["Period end"] for r in rows] == sorted(r["Period end"] for r in rows)        # oldest first
        rev, inc, fcf = (_column(sheet, t) for t in ("Revenue", "Operating income", "Free cash flow"))
        margin, fcf_margin, growth, inc_growth = (_column(sheet, t) for t in (
            "Operating margin", "Free cash flow margin", "Revenue growth, year over year",
            "Operating income growth, year over year"))
        last = count + 1                                                # the newest period's row on the sheet
        assert isinstance(sheet.cells[f"{rev}{last}"], float) and f"{rev}{last}" not in sheet.formulas   # a value
        assert sheet.formulas[f"{margin}{last}"] == (
            f'IF(AND(ISNUMBER({rev}{last}),ISNUMBER({inc}{last}),{rev}{last}<>0),{inc}{last}/{rev}{last},"")')
        assert sheet.formulas[f"{fcf_margin}{last}"] == (
            f'IF(AND(ISNUMBER({rev}{last}),ISNUMBER({fcf}{last}),{rev}{last}<>0),{fcf}{last}/{rev}{last},"")')
        prior = last - back                                             # the same period a year earlier
        assert sheet.formulas[f"{growth}{last}"] == (
            f'IF(AND(ISNUMBER({rev}{last}),ISNUMBER({rev}{prior}),{rev}{prior}>0),{rev}{last}/{rev}{prior}-1,"")')
        assert f"{inc}{last}/{inc}{prior}-1" in sheet.formulas[f"{inc_growth}{last}"]
        # the value Excel will show, kept beside the formula for a reader that does not compute
        assert sheet.cells[f"{margin}{last}"] == pytest.approx(sheet.cells[f"{inc}{last}"] / sheet.cells[f"{rev}{last}"])
        assert sheet.cells[f"{growth}{last}"] == pytest.approx(
            sheet.cells[f"{rev}{last}"] / sheet.cells[f"{rev}{prior}"] - 1)
        # a period with no year-earlier row on the sheet has no growth; every row has its margins
        assert all(f"{growth}{n}" not in sheet.formulas for n in range(2, 2 + back))
        assert all(f"{margin}{n}" in sheet.formulas for n in range(2, last + 1))
    quarter = _records(book["Statements Q"])[-1]
    assert (quarter["Period end"], quarter["Fiscal year"], quarter["Fiscal quarter"]) == (date(2026, 9, 30), 2026, 3)
    assert quarter["Revenue"] == 1550.0 and quarter["Free cash flow"] == 410.0 - 40.0
    assert quarter["Filed"] == date(2026, 10, 28)
    assert b"fullCalcOnLoad" in sheet.parts["xl/workbook.xml"]        # Excel works the formulas out when it opens


def test_a_missing_quarter_gets_no_growth_from_the_wrong_row(store, content, cfg):
    _full(store, content)
    items = [LineItem("revenue", "quarter", "", end, int(end[:4]), q, value, "Sample", end, "0000000001-26-000001")
             for end, q, value in (("2025-03-31", 1, 100.0), ("2025-06-30", 2, 110.0), ("2025-12-31", 4, 130.0),
                                   ("2026-03-31", 1, 150.0), ("2026-06-30", 2, 0.0))]
    store.replace_line_items("0000000001", items)
    sheet = next(s for s in W.build(store, cfg, "AAPL", TODAY) if s.name == "Statements Q")
    growth = sheet.header.index("Revenue growth, year over year")
    revenue = X.column_letter(sheet.header.index("Revenue"))
    assert {row: text for (row, column), text in sheet.formulas.items() if column == growth} == {
        3: f'IF(AND(ISNUMBER({revenue}5),ISNUMBER({revenue}2),{revenue}2>0),{revenue}5/{revenue}2-1,"")',
        4: f'IF(AND(ISNUMBER({revenue}6),ISNUMBER({revenue}3),{revenue}3>0),{revenue}6/{revenue}3-1,"")'}
    assert sheet.rows[3][growth] == pytest.approx(0.5) and sheet.rows[4][growth] == pytest.approx(-1.0)
    margin = sheet.header.index("Operating margin")
    assert all(row[margin] is None for row in sheet.rows)             # no operating income filed: nothing to show yet


def test_market_sheet_is_monthly_raw_closes_with_the_recorded_band(store, content, cfg):
    _full(store, content)
    sheet = next(s for s in W.build(store, cfg, "AAPL", TODAY) if s.name == "Market")
    rows = [dict(zip(sheet.header, row)) for row in sheet.rows]
    assert len(rows) == 14                                                         # October 2025 .. November 2026
    assert rows[0]["Month end"] == date(2025, 10, 31) and rows[-1]["Month end"] == date(2026, 11, 18)
    assert rows[0]["Close"] == pytest.approx(100.0 + 22 * 0.1)                     # the month's last close, as traded
    assert rows[0]["52-week high"] == pytest.approx(105.0 + 22 * 0.1) and rows[0]["52-week low"] == 95.0
    assert sheet.header[-2:] == ["P/E (close day)", "P/E percentile (as recorded)"]      # two sources, two names
    # the band record began in November 2026. A month before it still has its P/E, the close day's own (the
    # warehouse keeps that history), and no band and no percentile: none is worked out for a day not recorded
    assert rows[0]["P/E (close day)"] == pytest.approx(24.22)
    days = _days("2025-10-01", "2026-11-18")
    for r in rows[:-1]:
        assert r["P/E (close day)"] == pytest.approx(24.0 + days.index(r["Month end"].isoformat()) * 0.01)
        assert r["Band"] is None and r["Band as of"] is None and r["P/E percentile (as recorded)"] is None
    # the newest month: the close day's P/E again (not the 25 the record's measures hold), and the recorded percentile
    assert (rows[-1]["Band"], rows[-1]["Band as of"], rows[-1]["P/E percentile (as recorded)"]) == (
        "usual", date(2026, 11, 18), 40.0)
    assert rows[-1]["P/E (close day)"] == pytest.approx(24.0 + (len(days) - 1) * 0.01)


def test_a_held_valuation_shows_no_pe_on_market(store, content, cfg):
    _full(store, content)
    store.check_record("fresh", [Finding("fresh", "AAPL", "*", "2026-10-01", None, "hold",
                                         "the newest statements are too old for this price")], "2026-11-19T00:00:00Z")
    sheet = next(s for s in W.build(store, cfg, "AAPL", TODAY) if s.name == "Market")
    rows = [dict(zip(sheet.header, row)) for row in sheet.rows]
    assert [r["P/E (close day)"] is None for r in rows[-3:]] == [False, True, True]     # September kept; held since October
    assert rows[-1]["Close"] is not None and rows[-1]["P/E percentile (as recorded)"] == 40.0   # a statement hold: the close stays


def test_a_close_newer_than_the_engines_last_run_shows_the_range_before_it(store, content, cfg):
    _full(store, content)
    _bars(store, "AAPL", {"2026-11-19": 150.0})          # today's close; the engine has built no range for it yet
    sheets = {s.name: s for s in W.build(store, cfg, "AAPL", TODAY)}
    summary = {row[0]: row for row in sheets["Summary"].rows}
    newest = 100.0 + (len(_days("2025-10-01", "2026-11-18")) - 1) * 0.1
    assert summary["Latest close"][1:3] == [150.0, date(2026, 11, 19)]
    assert summary["52-week high"][1:3] == [pytest.approx(newest + 5.0), date(2026, 11, 18)]     # under its own day
    assert summary["52-week low"][1:3] == [95.0, date(2026, 11, 18)]
    market = dict(zip(sheets["Market"].header, sheets["Market"].rows[-1]))
    assert market["Month end"] == date(2026, 11, 19) and market["Close"] == 150.0
    assert market["52-week high"] == pytest.approx(newest + 5.0) and market["52-week low"] == 95.0
    assert W.range_on({}, "2026-11-19") is None and W.range_on({"2026-11-20": (1.0, 1.0)}, "2026-11-19") is None


def test_a_ledger_whose_list_is_not_confirmed_or_is_archived_says_so_on_figures(store, content, cfg):
    _full(store, content)
    _journal(content, ("2026-11-16", "AAPL", "add"))

    def marks() -> set:
        sheet = next(s for s in W.build(store, cfg, "AAPL", TODAY) if s.name == "Figures")
        assert sheet.header[:5] == ["Figure", "Kind", "Unit", "Source", "List"]
        return {row[4] for row in sheet.rows}

    assert marks() == {None}                                        # confirmed and active: nothing to say
    _ledger(store, content, confirmed=False)
    assert marks() == {"proposed"}
    _ledger(store, content, status="archived")
    assert marks() == {"archived"}
    _ledger(store, content, confirmed=False, status="archived")
    assert marks() == {"archived, proposed"}


# ---- decision D8 ------------------------------------------------------------------------------------------------

def test_before_his_call_the_workbook_has_no_argument(store, content, cfg):
    _full(store, content)
    path = cfg.workbook.dir / "AAPL.xlsx"
    _status(content, "AAPL", ("reviewing", "2026-11-13T15:00:00Z"), ("review_done", "2026-11-14T15:00:00Z"),
            kind="review", verdict="strike")
    W.run(store, cfg, now=NOW)
    book, text = _open(path), _texts(path)
    assert not any(words in text for words in ARGUMENT)
    assert "strike" not in text and "Seats sold" not in text and "Cloud revenue" not in text      # no verdict, no ledger

    figures = _records(book["Figures"])                              # only the primer's checked block
    assert {r["Source"] for r in figures} == {"primer"}
    assert [(r["Figure"], r["Kind"], r["Unit"]) for r in figures] == [
        ("Devices", "line", "USD millions"), ("Services", "line", "USD millions"),
        ("Paid accounts", "metric", "millions"), ("Example Peer: revenue", "peer", "USD millions"),
        ("Example Peer: Customer accounts", "peer", "millions")]
    assert figures[0]["FY2024"] == 300.0 and figures[0]["FY2025"] == 320.0 and "FY2024" not in figures[1]
    assert figures[2]["Q2 FY2026"] == 63.5 and figures[3]["FY2025"] == 900.0 and figures[4]["FY2025"] == 4.1
    assert _records(book["Guidance"]) == [{"Given": date(2026, 10, 29), "Measure": "Total revenue",
                                           "Covers": "FY2026", "Low": 410.0, "High": 425.0, "Unit": "USD millions",
                                           "Source": "primer"}]
    record = _records(book["My record"])                             # empty, with one line saying why
    assert len(record) == 1 and list(record[0]) == ["Date"] and "No call" in record[0]["Date"]
    events = _records(book["Events"])                                # the checkpoints, without their tracked figures
    assert [r["Event"] for r in events if r["Kind"] == "checkpoint"] == ["audited", "call"]
    assert not any("Tracked figures" in r for r in events)
    summary = {r["Item"]: r for r in _records(book["Summary"])}      # the primer's own measures, never the ledger's
    assert (summary["Paid accounts"]["Value"], summary["Paid accounts"]["Date or period"]) == (63.5, "Q2 FY2026")
    assert "Seats sold" not in summary

    # his call: the ledger, his record and the reviews from that day on
    _journal(content, ("2026-11-16", "AAPL", "add"))
    W.run(store, cfg, now=NOW)
    book = _open(path)
    figures = _records(book["Figures"])
    assert {r["Source"] for r in figures} == {"ledger"}
    assert [(r["Figure"], r["Kind"], r["Unit"]) for r in figures] == [("Seats sold", "metric", "thousands"),
                                                                     ("Cloud revenue", "line", "USD millions")]
    assert figures[0]["Q3 FY2026"] == 410.0 and figures[0]["Q4 FY2026"] == 432.0 and figures[1]["Q4 FY2026"] == 77.0
    guidance = _records(book["Guidance"])
    assert [g["Source"] for g in guidance] == ["primer", "0000000001-26-000009 exhibit 99.1"]
    assert (guidance[1]["Measure"], guidance[1]["Covers"], guidance[1]["Low"], guidance[1]["High"],
            guidance[1]["Checked"]) == ("Revenue outlook", "FY2027", 450.0, 470.0, date(2026, 11, 12))
    events = {r["Event"]: r for r in _records(book["Events"]) if r["Kind"] == "checkpoint"}
    assert "Tracked figures" not in events["audited"]               # a checkpoint dated before his call: still without
    assert events["call"]["Tracked figures"] == "seats 432 (Q4 FY2026)"
    summary = {r["Item"]: r for r in _records(book["Summary"])}
    assert (summary["Seats sold"]["Value"], summary["Seats sold"]["Date or period"], summary["Seats sold"]["Unit"]) == (
        432.0, "Q4 FY2026", "thousands")
    assert not any(words in _texts(path) for words in ARGUMENT)     # and still no thesis, brief or report text, ever
    # the review of two days before his call stays out of his record; one after it is there with its word
    assert [r["Record"] for r in _records(book["My record"])] == ["call", "buy"]
    _status(content, "AAPL", ("review_done", "2026-11-14T15:00:00Z"), ("reviewing", "2026-11-18T15:00:00Z"),
            ("review_done", "2026-11-18T16:00:00Z"), kind="review", verdict="intact")
    W.run(store, cfg, now=NOW)
    record = _records(_open(path)["My record"])
    assert [(r["Date"], r["Record"], r.get("Verdict")) for r in record] == [
        (date(2026, 11, 16), "call", None), (date(2026, 11, 17), "buy", None), (date(2026, 11, 18), "review", "intact")]


def test_a_name_in_his_plan_before_the_journal_began_is_past_its_call(store, content, cfg, tmp_path):
    _full(store, content)
    (tmp_path / "sizing-targets.json").write_text(json.dumps({"last_revised": "2026-11-01", "roth": [], "brokerage": [
        {"ticker": "AAPL", "target": 8.0, "tier": "core", "conviction": "medium", "audited": "2026-10-01",
         "reviewed": "2026-10-01"}]}), encoding="utf-8")
    sheets = {s.name: s for s in W.build(store, cfg, "AAPL", TODAY)}
    assert {row[sheets["Figures"].header.index("Source")] for row in sheets["Figures"].rows} == {"ledger"}
    assert [row[1] for row in sheets["My record"].rows] == ["buy"]            # no call row: he never wrote one
    # held with no gate and no call (bought outside the system): his call is still owed, so it stays shut
    (tmp_path / "sizing-targets.json").write_text(json.dumps({"last_revised": "2026-11-01", "roth": [],
                                                              "brokerage": []}), encoding="utf-8")
    sheets = {s.name: s for s in W.build(store, cfg, "AAPL", TODAY)}
    assert {row[sheets["Figures"].header.index("Source")] for row in sheets["Figures"].rows} == {"primer"}
    assert len(sheets["My record"].rows) == 1 and "No call" in sheets["My record"].rows[0][0]
    fills = [row for row in sheets["Events"].rows if row[1] == "fill"]         # his fill is still on Events
    assert len(fills) == 1


def test_shown_from_is_his_first_call_and_a_later_dated_line_does_not_count_yet():
    def context(calls=(), planned=(), statuses=None):
        return W.Context("Sample Brokerage", frozenset(), tuple(calls), statuses or {}, frozenset({"AAPL"}),
                         frozenset(), frozenset(planned), None)

    calls = [JournalCall(1, "2026-11-20", "AAPL", "pass", None), JournalCall(2, "2026-11-16", "AAPL", "add", "usual"),
             JournalCall(3, "2026-11-10", "KO", "add", None)]
    assert W.shown_from(context(calls), "AAPL", "2026-11-19") == "2026-11-16"
    assert W.shown_from(context(calls), "AAPL", "2026-11-15") is None           # a line dated after today: not yet
    assert W.shown_from(context(calls), "MSFT", "2026-11-19") is None           # another name's call is not this one's
    assert W.shown_from(context(planned=["MSFT"]), "MSFT", "2026-11-19") == ""  # in his plan, no line: from the start
    assert W.shown_from(context(calls, planned=["AAPL"]), "AAPL", "2026-11-19") == "2026-11-16"   # a line wins
    # a status file's verdict is shown only as one of three words, and only on the newest finished review
    status = {"kind": "review", "verdict": "strike", "history": [
        {"stage": "review_done", "at": "2026-08-14T15:00:00Z"}, {"stage": "reviewing", "at": "2026-11-17T15:00:00Z"},
        {"stage": "review_done", "at": "2026-11-18T02:30:00Z"}]}
    assert W.reviews(status) == [("2026-08-14", None), ("2026-11-17", "strike")]          # New York days
    assert W.reviews(dict(status, verdict="BUY MORE, it is cheap")) == [("2026-08-14", None), ("2026-11-17", None)]
    assert W.reviews(None) == [] and W.reviews({"history": "x"}) == []


def test_my_record_never_holds_his_reason_or_scores(store, content, cfg):
    _full(store, content)
    _journal(content, ("2026-11-16", "AAPL", "add"), ("2026-11-16", "KO", "pass"))
    W.run(store, cfg, now=NOW)
    path = cfg.workbook.dir / "AAPL.xlsx"
    book = _open(path)
    sheet = book["My record"]
    header = [sheet.cells[ref] for ref in sorted(sheet.cells) if _split(ref)[1] == 1]
    assert header == ["Date", "Record", "Call", "Band", "Close", "Shares", "Price", "Amount", "Verdict"]
    assert not any(word in " ".join(header).lower() for word in ("reason", "moat", "predictab", "score"))
    assert _records(sheet) == [
        {"Date": date(2026, 11, 16), "Record": "call", "Call": "add", "Band": "usual", "Close": 131.25},
        {"Date": date(2026, 11, 17), "Record": "buy", "Shares": 3.0, "Price": 140.5, "Amount": 421.5}]
    text = _texts(path)
    assert "MY OWN WORDS" not in text and "moat" not in text.lower() and "predictab" not in text.lower()
    assert "reason" not in text.lower()
    source = Path(W.__file__).read_text(encoding="utf-8")            # the module never names those journal keys
    assert '"reason"' not in source and '"moat"' not in source and '"predictability"' not in source


def test_no_account_number_or_webull_row(store, content, cfg):
    _full(store, content)
    _journal(content, ("2026-11-16", "AAPL", "add"))
    assert W.names(store, cfg) == ["AAPL"]                # NVDA (the trading account) and MSFT (the Roth): no workbook
    report = W.run(store, cfg, now=NOW)
    assert report.written == 1 and sorted(p.name for p in cfg.workbook.dir.iterdir()) == ["AAPL.xlsx"]
    path = cfg.workbook.dir / "AAPL.xlsx"
    book, text = _open(path), _texts(path)
    for account in (BROKERAGE, TRADING, RETIREMENT):
        assert account.label not in text and account.external_key not in text
    assert "YOU BUY" not in text                                     # a transaction's own description never travels
    fills = [r for r in _records(book["Events"]) if r["Kind"] == "fill"]
    assert [(r["Date"], r["Event"], r["Shares"], r["Price"], r["Amount"]) for r in fills] == [
        (date(2026, 11, 17), "buy", 3.0, 140.5, 421.5)]                # the brokerage's one buy: not 40, not 7
    trades = [r for r in _records(book["My record"]) if r["Record"] in ("buy", "sell")]
    assert [(r["Shares"], r["Amount"]) for r in trades] == [(3.0, 421.5)]
    # his share count and cost are on those two sheets and nowhere else
    for name, sheet in book.items():
        if name not in ("Events", "My record"):
            header = [str(v) for ref, v in sheet.cells.items() if _split(ref)[1] == 1]
            assert not any(word in " ".join(header) for word in ("Shares", "Amount", "Cost", "Weight"))
            assert 421.5 not in sheet.cells.values() and 140.5 not in sheet.cells.values()


# ---- the run ----------------------------------------------------------------------------------------------------

def test_a_locked_workbook_is_left_and_said(store, content, cfg, monkeypatch):
    _full(store, content)
    _primer(content, "KO", None)
    assert W.run(store, cfg, now=NOW).written == 2
    path = cfg.workbook.dir / "AAPL.xlsx"
    before = path.read_bytes()
    _journal(content, ("2026-11-16", "AAPL", "add"))                 # so the next build differs from the file
    real = X.os.replace

    def replace(src, dst):
        if Path(dst).name == "AAPL.xlsx":                            # what Windows answers while Excel has it open
            raise PermissionError(13, "The process cannot access the file because it is being used", str(dst))
        return real(src, dst)

    monkeypatch.setattr(X.os, "replace", replace)
    report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left) == (1, 1)
    assert report.notes == ["AAPL: open in another program, the old file is kept"]
    assert path.read_bytes() == before                               # the old file, whole
    assert sorted(p.name for p in cfg.workbook.dir.iterdir()) == ["AAPL.xlsx", "KO.xlsx"]     # no temporary file
    assert str(cfg.workbook.dir) not in " ".join(report.notes)       # a note names the symbol, never a path


@pytest.mark.skipif(sys.platform != "win32", reason="an open handle refuses a replace only on Windows")
def test_a_workbook_held_open_on_windows_is_left(store, content, cfg):
    _full(store, content)
    assert W.run(store, cfg, now=NOW).written == 1
    path = cfg.workbook.dir / "AAPL.xlsx"
    before = path.read_bytes()
    _journal(content, ("2026-11-16", "AAPL", "add"))
    with open(path, "rb"):
        report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left) == (0, 1) and path.read_bytes() == before
    assert sorted(p.name for p in cfg.workbook.dir.iterdir()) == ["AAPL.xlsx"]
    assert W.run(store, cfg, now=NOW).written == 1 and path.read_bytes() != before   # closed: the next run writes it


def test_one_name_that_cannot_be_built_never_stops_the_others(store, content, cfg, monkeypatch):
    _full(store, content)
    _primer(content, "KO", None)
    real = W.build

    def build(store_, cfg_, symbol, today, **kwargs):
        if symbol == "AAPL":
            raise RuntimeError("a private detail C:/Users/someone")
        return real(store_, cfg_, symbol, today, **kwargs)

    monkeypatch.setattr(W, "build", build)
    report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left, report.notes) == (1, 1, ["AAPL: not built (RuntimeError)"])
    assert [p.name for p in cfg.workbook.dir.iterdir()] == ["KO.xlsx"]
    # the same for a write that fails in a way nobody listed: one note, the symbol and the error's kind, KO still written
    monkeypatch.setattr(W, "build", real)
    wrote = X.write

    def write(path, sheets):
        if Path(path).name == "AAPL.xlsx":
            raise KeyError("a private detail C:/Users/someone")
        return wrote(path, sheets)

    monkeypatch.setattr(X, "write", write)
    (cfg.workbook.dir / "KO.xlsx").unlink()
    report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left, report.notes) == (1, 1, ["AAPL: not written (KeyError)"])
    assert [p.name for p in cfg.workbook.dir.iterdir()] == ["KO.xlsx"]


def test_the_run_can_be_switched_off_and_needs_a_folder(store, content, cfg, tmp_path):
    _full(store, content)
    off = dataclasses.replace(cfg, workbook=C.WorkbookSettings(enabled=False, dir=cfg.workbook.dir))
    report = W.run(store, off, now=NOW)
    assert (report.written, report.left, report.skipped) == (0, 0, "disabled in config.toml")
    assert not cfg.workbook.dir.exists()
    nowhere = dataclasses.replace(cfg, workbook=C.WorkbookSettings())
    assert W.run(store, nowhere, now=NOW).skipped == "no folder set"
    blocked = tmp_path / "a-file"
    blocked.write_text("x", encoding="utf-8")
    report = W.run(store, dataclasses.replace(cfg, workbook=C.WorkbookSettings(dir=blocked / "under")), now=NOW)
    assert report.written == 0 and report.skipped == "the folder cannot be made"


def test_the_workbook_step_writes_the_workbooks_and_says_so(store, content, cfg, monkeypatch):
    _full(store, content)
    step = lambda config=cfg: sync._step_workbook(store, config, now=NOW, progress=lambda text: None)   # noqa: E731
    assert step() == (1, "workbooks: 1 written, 0 left", "ok") and (cfg.workbook.dir / "AAPL.xlsx").is_file()
    real = X.os.replace
    monkeypatch.setattr(X.os, "replace", lambda src, dst: (_ for _ in ()).throw(PermissionError(13, "in use")))
    assert step() == (0, "workbooks: 0 written, 1 left (AAPL: open in another program, the old file is kept)", "ok")
    monkeypatch.setattr(X.os, "replace", real)                        # a name left is a line, never a failed step
    off = dataclasses.replace(cfg, workbook=C.WorkbookSettings(enabled=False, dir=cfg.workbook.dir))
    assert step(off) == (0, "workbooks: disabled in config.toml", "skipped")
    # the feed files' step is what it was: it writes no workbook and says nothing of one
    assert sync._step_export(store, cfg, now=NOW, progress=lambda text: None) == (
        0, "export.cockpit disabled in config.toml", "skipped")
    many = W.WorkbookReport(0, 7, [f"S{i}: not built (ValueError)" for i in range(7)])
    assert W.message(many).endswith("S4: not built (ValueError); and 2 more)")


def test_a_sync_writes_the_workbooks_last_from_the_engines_newest_tables(tmp_path: Path, content: Path):
    """The step order, end to end: the engine builds a new close's 52-week range and the same sync's workbook has
    it. And with the engine skipped (no check has covered the newest derive) the workbooks are still written, from
    the tables as the engine last left them."""
    C.init_project(tmp_path)
    cfg = dataclasses.replace(C.load_config(tmp_path), investing_dir=content,
                              workbook=C.WorkbookSettings(dir=tmp_path / "out"))
    _primer(content, "AAA", None)
    days = _days("2026-01-15", "2026-02-27")
    s = Store.open(cfg.db_path)
    s.upsert_security("AAA", asset_type="stock", first_seen="2025-01-01")
    s.write_prices("AAA", [PriceBar(day, 100.0 + i, 100.0 + i, 0.0, 1.0) for i, day in enumerate(days)], "tiingo",
                   fetched_at=datetime(2026, 2, 28, 12, 0, tzinfo=timezone.utc))
    s.replace_rows("valuation_daily", V.COLUMNS, [tuple(
        {"symbol": "AAA", "date": days[-1], "close": 100.0, "status": "ok"}.get(c) for c in V.COLUMNS)])
    s.log_run("r1", "derive", "ok", 0, "", "2026-03-01T11:00:00Z", "2026-03-01T11:01:00Z", "manual")
    s.check_log_run("c1", started_at="2026-03-01T11:30:00Z", finished_at="2026-03-01T11:30:00Z", derive_run_id="r1",
                    checks_run=9, holds=0, warns=0, error=None)
    s.close()

    def synced(now: datetime) -> tuple[list, dict]:
        rep = sync.run_sync(cfg, now=now, sleep=lambda seconds: None, only=["engine", "workbook"])
        summary = {r["Item"]: r for r in _records(_open(tmp_path / "out" / "AAA.xlsx")["Summary"])}
        return [(step.step, step.status) for step in rep.steps], summary

    top = 100.0 + len(days) - 1
    steps, summary = synced(datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc))
    assert steps == [("engine", "ok"), ("workbook", "ok")]
    assert (summary["Latest close"]["Value"], summary["Latest close"]["Date or period"]) == (top, date(2026, 2, 27))
    assert (summary["52-week high"]["Value"], summary["52-week high"]["Date or period"]) == (top, date(2026, 2, 27))

    # a new close; nothing has checked the derive that followed it, so the engine is skipped: the workbook is written
    # all the same, the new close on it, the range the engine last built under its own day
    s = Store.open(cfg.db_path)
    s.write_prices("AAA", [PriceBar("2026-03-02", 200.0, 200.0, 0.0, 1.0)], "tiingo",
                   fetched_at=datetime(2026, 3, 3, 12, 0, tzinfo=timezone.utc))
    s.log_run("r2", "derive", "ok", 0, "", "2026-03-03T12:00:00Z", "2026-03-03T12:01:00Z", "manual")
    s.close()
    steps, summary = synced(datetime(2026, 3, 3, 13, 0, tzinfo=timezone.utc))
    assert steps == [("engine", "skipped"), ("workbook", "ok")]
    assert (summary["Latest close"]["Value"], summary["Latest close"]["Date or period"]) == (200.0, date(2026, 3, 2))
    assert (summary["52-week high"]["Value"], summary["52-week high"]["Date or period"]) == (top, date(2026, 2, 27))

    # the check covers that derive: the engine runs, builds the new day's range, and this sync's workbook holds it
    s = Store.open(cfg.db_path)
    s.check_log_run("c2", started_at="2026-03-03T12:30:00Z", finished_at="2026-03-03T12:30:00Z", derive_run_id="r2",
                    checks_run=9, holds=0, warns=0, error=None)
    s.close()
    steps, summary = synced(datetime(2026, 3, 3, 14, 0, tzinfo=timezone.utc))
    assert steps == [("engine", "ok"), ("workbook", "ok")]
    assert (summary["52-week high"]["Value"], summary["52-week high"]["Date or period"]) == (200.0, date(2026, 3, 2))
    assert summary["52-week low"]["Value"] == 100.0


def test_a_sync_of_a_project_writes_no_workbook_outside_the_test_folder(tmp_path: Path, tmp_path_factory):
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)                      # no [workbook] dir, as a project just made has none
    # conftest keeps the default folder under pytest's own temporary directory, never this computer's data folder
    assert cfg.workbook.enabled and tmp_path_factory.getbasetemp() in cfg.workbook.dir.parents
    report = sync.run_sync(cfg, only=["workbook"], now=NOW, sleep=lambda s: None)
    assert [(s.step, s.status, s.message) for s in report.steps] == [("workbook", "ok", "workbooks: 0 written, 0 left")]


# ---- the final wave: which names, and which files are a name's --------------------------------------------------

def _targets(tmp_path: Path, *entries: dict) -> None:
    (tmp_path / "sizing-targets.json").write_text(json.dumps({"last_revised": "2026-11-01", "roth": [],
                                                              "brokerage": list(entries)}), encoding="utf-8")


def test_workbook_names_include_planned_and_called_names(store, content, cfg, tmp_path):
    """A workbook is for a name at the primer stage or later (spec 7.6). A name he has called, and a name of his
    plan he has not bought yet, are past that stage with no primer, no ledger and no shares."""
    _primer(content, "AAPL", None)
    assert W.names(store, cfg) == ["AAPL"]
    _journal(content, ("2026-11-16", "KO", "pass"))                                    # called: decided
    _targets(tmp_path, {"ticker": "MSFT", "target": 2.0, "tier": "starter", "conviction": "medium",
                        "audited": "2026-11-10", "reviewed": "2026-11-10"},           # enrolled, not yet bought
             {"ticker": "VOO", "target": 20.0})                                        # a fund line: no gate, no name
    assert W.names(store, cfg) == ["AAPL", "KO", "MSFT"]
    report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left) == (3, 0)
    assert sorted(p.name for p in cfg.workbook.dir.iterdir()) == ["AAPL.xlsx", "KO.xlsx", "MSFT.xlsx"]
    # a name that was in his plan when checkpoints began, or at an enrolled checkpoint, stays one after it leaves
    store.checkpoint_first_day("2026-11-01", "2026-11-01T12:00:00Z")
    store.checkpoint_remember_entries({"PG": {"tier": "starter", "target": 2.0}})
    _targets(tmp_path)
    assert W.names(store, cfg) == ["AAPL", "KO", "PG"]


def test_close_status_files_are_no_name(store, content, cfg):
    """Only a file named by a ticker, in upper case, is a name's status file: a close run's `<T>-close.json` in
    either folder is not, and neither is a primer's data block or a lower-case stem."""
    _primer(content, "AAPL")
    for junk in ("AAPL-close", "ko", "MSFT-audit"):
        _primer(content, junk, None)
    _status(content, "AAPL", ("reviewing", "2026-11-17T15:00:00Z"), ("review_done", "2026-11-18T15:00:00Z"),
            verdict="intact")
    _status(content, "AAPL-close", ("review_done", "2026-11-18T16:00:00Z"), verdict="broken")
    context = W.read_context(store, cfg)
    assert context.primed == frozenset({"AAPL"}) and set(context.statuses) == {"AAPL"}
    assert W.names(store, cfg) == ["AAPL"]
    assert W.run(store, cfg, now=NOW).written == 1
    assert [p.name for p in cfg.workbook.dir.iterdir()] == ["AAPL.xlsx"]


def test_junk_tracking_folders_are_no_name(store, content, cfg):
    """A ledger is a folder named by a ticker that holds a metric list which is a JSON object. A stray folder, a
    lower-case one and a metric list that is not an object are no ledger: no workbook is written for them."""
    _ledger(store, content, "AAPL")
    for name, text in (("QQQ", "null"), ("XOM", "[]"), ("PG", "{not json"), ("NOTASYMBOL-x", "{}"),
                       ("aapl-old", "{}"), ("KO-close", "{}")):
        (content / "tracking" / name).mkdir(parents=True)
        (content / "tracking" / name / "metrics.json").write_text(text, encoding="utf-8")
    (content / "tracking" / "JNJ").mkdir()                           # a folder with no metric list
    (content / "tracking" / "stray.txt").write_text("x", encoding="utf-8")
    assert W.read_context(store, cfg).ledgers == frozenset({"AAPL"})
    assert W.names(store, cfg) == ["AAPL"]


def test_a_device_name_ticker_is_skipped_with_a_note(store, content, cfg, tmp_path, monkeypatch):
    """Windows keeps a few names for devices whatever the extension: a file called PRN.xlsx is the printer. A ticker
    spelled like one gets no workbook, and the run says so once."""
    _primer(content, "AAPL", None)
    _snapshot(store, "2026-11-18", {"PRN": (2.0, 300.0), "AAPL": (3.0, 435.0)})          # PRN is a real fund's ticker
    _journal(content, ("2026-11-16", "CON", "pass"), ("2026-11-16", "LPT1.A", "pass"))
    assert W.names(store, cfg) == ["AAPL", "CON", "LPT1.A", "PRN"]
    wrote: list[str] = []
    real = X.write
    monkeypatch.setattr(X, "write", lambda path, sheets: (wrote.append(Path(path).name), real(path, sheets))[1])
    report = W.run(store, cfg, now=NOW)
    assert (report.written, report.left) == (1, 3) and wrote == ["AAPL.xlsx"]            # never even tried
    assert report.notes == ["CON: a Windows device name, no file is written",
                            "LPT1.A: a Windows device name, no file is written",
                            "PRN: a Windows device name, no file is written"]
    assert [X.device_name(n) for n in ("CON", "prn", "AUX", "NUL", "COM1", "COM9", "LPT1", "LPT9", "NUL.A")] == \
           [True] * 9
    assert [X.device_name(n) for n in ("AAPL", "COM", "COM0", "COM10", "LPT", "CONE", "A.CON", "")] == [False] * 8
    monkeypatch.setattr(X, "write", real)
    with pytest.raises(ValueError):                                  # and the writer itself refuses such a file
        X.write(tmp_path / "NUL.xlsx", [X.Sheet("A", ["x"], [[1]])])
    assert not (tmp_path / "NUL.xlsx.tmp").is_file()

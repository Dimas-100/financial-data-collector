"""The market history feeds: S&P 500 closes, the FRED history series, Shiller's file, and an inbox that leaves his
file for the market step."""
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest
import xlwt

from financial_data_collector import config as C
from financial_data_collector import ingest
from financial_data_collector.collectors import macro
from financial_data_collector.collectors import market_history as M
from financial_data_collector.collectors.macro import MacroError
from financial_data_collector.models import IndexClose, MacroObservation, ShillerMonth
from financial_data_collector.store import Store

TODAY = date(2026, 11, 23)
KEY = "abc123secret"
FRED_OK = {"observations": [{"date": "1960-01-01", "value": "4.72"}, {"date": "1960-02-01", "value": "."}]}
HEADER = ["Date", "P", "D", "E", "CPI", "Fraction", "CAPE"]
TITLES = [["", "Stock Market Data Used in a book", "", "", "", "", ""],
          ["", "", "", "", "", "", ""],
          ["", "S&P", "", "", "Consumer", "Date", "Cyclically"]]


# ---- S&P 500 closes ----

class _FakeYf:
    """Stands in for the yfinance module: records what was asked and hands back one frame."""

    def __init__(self, frame):
        self.frame, self.asked = frame, []

    def Ticker(self, symbol):
        outer = self

        class _Ticker:
            def history(self, **kwargs):
                outer.asked.append((symbol, kwargs))
                return outer.frame

        return _Ticker()


def test_index_closes_skips_nan():
    import pandas as pd

    frame = pd.DataFrame({"Close": [16.66, float("nan"), 16.98]},
                         index=pd.to_datetime(["1950-01-03", "1950-01-04", "1950-01-05"]))
    yf = _FakeYf(frame)
    got = M.index_closes("1949-12-01", yf=yf)
    assert got == [IndexClose("1950-01-03", 16.66), IndexClose("1950-01-05", 16.98)]
    assert all(type(c.close) is float for c in got)
    assert yf.asked == [("^GSPC", {"start": "1949-12-01", "auto_adjust": False})]


def test_index_start_first_and_refresh():
    assert M.index_start(None, TODAY) == "1927-12-30"                    # the index's first close: its whole record
    assert M.index_start("2026-11-20", TODAY) == "2026-10-24"
    # a store whose first close is the index's first is refreshed; one that begins later is read whole again
    assert M.index_start("2026-11-20", TODAY, "1927-12-30") == "2026-10-24"
    assert M.index_start("2026-11-20", TODAY, "1950-01-03") == "1927-12-30"


def test_index_start_reaches_back_to_the_last_close_after_a_long_outage():
    # R35: the newest stored close is older than the 30 days. The fetch starts at that close, not 30 days back,
    # so the sessions between them are read and no hole is left for the session counts to fall into.
    assert M.index_start("2026-09-01", TODAY, "1927-12-30") == "2026-09-01"
    assert M.index_start("2026-09-01", TODAY) == "2026-09-01"
    assert M.index_start("2026-10-24", TODAY, "1927-12-30") == "2026-10-24"      # on the window's first day
    assert M.index_start("2026-10-25", TODAY, "1927-12-30") == "2026-10-24"      # inside it: the 30 days
    assert M.index_start("2026-09-01", TODAY, "1950-01-03") == "1927-12-30"      # a late record is still read whole


# ---- FRED history series ----

def test_history_series_reads_each_series_from_its_own_start():
    urls = []

    def fetch(url):
        urls.append(url)
        return FRED_OK

    starts = {s: "1919-01-01" for s in M.HISTORY_SERIES} | {"GS10": "2025-10-19"}
    got = M.history_series(KEY, fetch, starts)
    assert M.HISTORY_SERIES == ("GS10", "TB3MS", "T10Y3M", "USREC")       # each one read by a statistic
    assert got == [MacroObservation(s, "1960-01-01", 4.72) for s in M.HISTORY_SERIES]   # the "." row is not stored
    assert len(urls) == 4 and all(u.startswith(macro.FRED_URL.split("{id}")[0]) and f"api_key={KEY}" in u for u in urls)
    assert [u.split("observation_start=")[1] for u in urls] == ["2025-10-19"] + ["1919-01-01"] * 3


def test_history_series_partial_failure():
    def fetch(url):
        if "series_id=USREC" in url:
            raise RuntimeError(f"HTTP 500 for {url}")          # the address carries the key
        return FRED_OK

    with pytest.raises(MacroError) as e:
        M.history_series(KEY, fetch, {s: "1919-01-01" for s in M.HISTORY_SERIES})
    message = str(e.value)
    assert KEY not in message and "USREC" in message and "HTTP 500" in message
    assert all(s not in message for s in ("GS10", "TB3MS", "T10Y3M"))
    assert [o.series_id for o in e.value.observations] == ["GS10", "TB3MS", "T10Y3M"]


def test_series_start_first_and_refresh():
    assert M.series_start(None, TODAY) == "1919-01-01"          # no observation stored: the whole record
    assert M.series_start("2026-11-20", TODAY) == "2025-10-19"  # 400 days back, which picks up FRED's revisions
    assert M.series_start("2026-10-01", TODAY) == "2025-10-19"  # a monthly series' newest month: still the 400 days


def test_series_start_reaches_back_to_the_last_observation_after_a_long_outage():
    # R35: a series not fetched for longer than the 400 days is read from its newest stored observation
    assert M.series_start("2025-06-01", TODAY) == "2025-06-01"
    assert M.series_start("2025-10-19", TODAY) == "2025-10-19"
    assert M.series_start("2025-10-20", TODAY) == "2025-10-19"


def test_history_series_are_separate_from_the_macro_six():
    assert macro.SERIES == ("CPIAUCSL", "CPILFESL", "DFEDTARL", "DFEDTARU", "DGS10", "UNRATE")
    assert not set(M.HISTORY_SERIES) & set(macro.SERIES)


# ---- Shiller's file ----

def test_shiller_month_decoding():
    rows = [HEADER,
            [1871.01, 4.44, 0.26, 0.4, 12.46, "", "NA"],
            [1871.1, 4.5, "", "", 12.5, "", ""]]
    assert M.shiller_rows(rows) == [
        ShillerMonth("1871-01", 4.44, 0.26, 0.4, 12.46, None),
        ShillerMonth("1871-10", 4.5, None, None, 12.5, None),     # 1871.1 is October, not January
    ]


def test_shiller_every_month_of_a_year_decodes():
    rows = [HEADER] + [[float(f"2024.{m:02d}"), 5000.0 + m, 70.0, 190.0, 310.0, "", 34.0] for m in range(1, 13)]
    assert [r.month for r in M.shiller_rows(rows)] == [f"2024-{m:02d}" for m in range(1, 13)]


def test_shiller_tail_rows_without_dividend():
    rows = [HEADER,
            [2026.09, 6500.0, 80.5, 250.25, 330.1, 2026.71, 38.2],
            [2026.1, 6600.0, "", "", 331.0, 2026.79, 38.9],
            [2026.11, 6700.0, "", "", "", "", ""]]
    got = M.shiller_rows(rows)
    assert got[0] == ShillerMonth("2026-09", 6500.0, 80.5, 250.25, 330.1, 38.2)
    assert got[1] == ShillerMonth("2026-10", 6600.0, None, None, 331.0, 38.9)
    assert got[2] == ShillerMonth("2026-11", 6700.0, None, None, None, None)   # never zero


def test_shiller_header_found_below_title_rows():
    rows = TITLES + [[" date ", " p ", "d", "e", "cpi", "Fraction", " cape "],
                     [1871.01, 4.44, 0.26, 0.4, 12.46, 1871.04, "NA"],
                     ["", "", "", "", "", "", ""],
                     ["Note: a footnote under the table", "", "", "", "", "", ""]]
    assert M.shiller_rows(rows) == [ShillerMonth("1871-01", 4.44, 0.26, 0.4, 12.46, None)]


def test_shiller_columns_are_found_by_header_text_not_position():
    rows = [["Date", "P", "D", "E", "CPI", "Fraction", "Rate GS10", "Price", "Dividend", "Price", "Earnings",
             "Earnings", "CAPE", "", "TR CAPE"],
            [1881.01, 6.19, 0.265, 0.4858, 9.42, 1881.04, 3.7, 211.7, 9.06, 4000.0, 16.6, 300.0, 18.47, "", 24.1]]
    assert M.shiller_rows(rows) == [ShillerMonth("1881-01", 6.19, 0.265, 0.4858, 9.42, 18.47)]


def test_shiller_without_a_header_or_a_column_says_so():
    with pytest.raises(ValueError, match="Date"):
        M.shiller_rows(TITLES)
    with pytest.raises(ValueError, match="CAPE"):
        M.shiller_rows([["Date", "P", "D", "E", "CPI"], [1871.01, 4.44, 0.26, 0.4, 12.46]])


def _shiller_xls() -> bytes:
    """An invented workbook: a first sheet that is not the data, then "Data" laid out as Shiller's is: title rows, the
    header on the eighth row, four months, a footnote. Built here, so the repo holds no binary file."""
    sheet = {
        0: ["", "Synthetic sample laid out like the monthly stock market file"],
        4: ["", "S&P"],
        5: ["", "Comp.", "Dividend", "Earnings"],
        6: ["", "", "", "", "Consumer"],
        7: ["Date", "P", "D", "E", "CPI", "Fraction", "Rate GS10", "Price", "Dividend", "Price", "Earnings", "Earnings",
            "CAPE", "", "TR CAPE"],
        8: [1871.01, 4.44, 0.26, 0.4, 12.46, 1871.04, 5.32, 100.0, 5.0, 100.0, 9.0, 9.0, "NA", "", "NA"],
        9: [1871.1, 4.59, 0.26, 0.4, 12.37, 1871.79, 5.33, 104.0, 5.1, 108.0, 9.1, 9.5, "NA", "", "NA"],
        10: [2026.1, 6600.0, 80.5, "", 331.0, 2026.79, 4.1, 6600.0, 80.5, 4000000.0, "", "", 38.9, "", 41.2],
        11: [2026.11, 6700.0, "", "", "", 2026.88, 4.2],
        14: ["A footnote under the table"],
    }
    book = xlwt.Workbook()
    book.add_sheet("Notes").write(0, 0, "A sheet that is not the data")
    data = book.add_sheet("Data")
    for r, cells in sheet.items():
        for c, value in enumerate(cells):
            if value != "":
                data.write(r, c, value)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def test_xls_rows_reads_the_data_sheet():
    rows = M.xls_rows(_shiller_xls())
    assert rows[7][:5] == ["Date", "P", "D", "E", "CPI"]
    assert M.shiller_rows(rows) == [
        ShillerMonth("1871-01", 4.44, 0.26, 0.4, 12.46, None),
        ShillerMonth("1871-10", 4.59, 0.26, 0.4, 12.37, None),
        ShillerMonth("2026-10", 6600.0, 80.5, None, 331.0, 38.9),
        ShillerMonth("2026-11", 6700.0, None, None, None, None),
    ]


def test_is_shiller_file():
    assert M.SHILLER_GLOB == "ie_data*.xls"
    assert M.is_shiller_file(Path("inbox/ie_data.xls"))
    assert M.is_shiller_file(Path("inbox/IE_Data (1).XLS"))
    assert not M.is_shiller_file(Path("inbox/ie_data.xlsx"))
    assert not M.is_shiller_file(Path("inbox/my_ie_data.xls"))
    assert not M.is_shiller_file(Path("inbox/Portfolio_Positions_Jan-15-2026.csv"))


# ---- the inbox ----

def test_ingest_inbox_skips_shiller(tmp_path: Path):
    C.init_project(tmp_path)
    (tmp_path / "config.toml").write_text("[sources.snaptrade]\nenabled = false\n")
    cfg = C.load_config(tmp_path)
    (cfg.inbox / "ie_data.xls").write_bytes(b"not for the file router")
    (cfg.inbox / "junk.csv").write_text("a,b\n1,2\n")
    store = Store.open(cfg.db_path)
    try:
        summary = ingest.ingest_inbox(store, cfg)
    finally:
        store.close()
    assert [Path(r.path).name for r in summary.results] == ["junk.csv"]     # no "unrecognized file" for his file
    assert (cfg.inbox / "ie_data.xls").exists() and not (cfg.processed_dir / "ie_data.xls").exists()


# ---- where his file lives: the address moves with every monthly upload, so it is read off his page ----

FILE_LINK = "https://img1.wsimg.com/blobby/go/site-id/downloads/upload-2/ie_data.xls?ver=1794837439406"
PAGE = (b'<html><body><a href="/about">About</a>'
        b'<a class="x" href="//img1.wsimg.com/blobby/go/site-id/downloads/upload-1/Fig3-1%20(1).xls?ver=1794837439406">'
        b'Figure</a>'
        b'<a class="x" href="//img1.wsimg.com/blobby/go/site-id/downloads/upload-2/ie_data.xls?ver=1794837439406">'
        b'U.S. Stock Markets 1871-Present and CAPE Ratio</a></body></html>')


def test_shiller_link_found_on_the_page():
    assert M.shiller_link(PAGE) == FILE_LINK


def test_shiller_link_missing_says_so():
    with pytest.raises(ValueError, match="ie_data"):
        M.shiller_link(b"<html><a href='/about'>About</a><a href='/other.xls'>x</a></html>")


def test_shiller_link_is_https_only():
    # a link that is not https is never followed, whatever its file is called
    for href in (b"http://files.example.com/ie_data.xls", b"ftp://files.example.com/ie_data.xls",
                 b"file:///C:/ie_data.xls", b"javascript:ie_data.xls"):
        with pytest.raises(ValueError, match="no https link"):
            M.shiller_link(b'<a href="' + href + b'">his file</a>')
    page = (b'<a href="http://old.example.com/ie_data.xls">old</a>'
            b'<a href="https://files.example.com/a/ie_data.xls?ver=2">new</a>')
    assert M.shiller_link(page) == "https://files.example.com/a/ie_data.xls?ver=2"
    assert M.shiller_link(b'<a href="/downloads/ie_data.xls">on his own site</a>') == (
        "https://shillerdata.com/downloads/ie_data.xls")


def test_shiller_link_prefers_the_exact_name():
    # an older copy or another sheet of the same stem linked first: the file named exactly ie_data.xls is the one
    page = (b'<a href="https://files.example.com/1/ie_data_2023.xls">archive</a>'
            b'<a href="https://files.example.com/2/ie_data%20(1).xls">a second copy</a>'
            b'<a href="https://files.example.com/3/IE_DATA.xls?ver=9">U.S. Stock Markets 1871-Present</a>'
            b'<a href="https://files.example.com/4/ie_data.xls">the same name again</a>')
    assert M.shiller_link(page) == "https://files.example.com/3/IE_DATA.xls?ver=9"      # the first of that name
    only = b'<a href="https://files.example.com/1/ie_data_2023.xls">archive</a>'
    assert M.shiller_link(only) == "https://files.example.com/1/ie_data_2023.xls"       # none exact: the first match


def test_shiller_file_follows_the_page_to_the_file():
    asked = []

    def fetch(url, headers=None):
        asked.append((url, headers))
        return PAGE if url == M.SHILLER_URL else b"\xd0\xcf\x11\xe0 the workbook"

    assert M.shiller_file(fetch) == b"\xd0\xcf\x11\xe0 the workbook"
    assert asked == [(M.SHILLER_URL, None), (FILE_LINK, None)]

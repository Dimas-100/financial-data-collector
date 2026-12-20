"""The news log (derive/news_log.py, migration 0039): a permanent record of the filings and headlines of the tracked
names, built from what the collector already keeps (8-Ks, the news wire, the sibling feed's headlines). A row is
written once and never updated or deleted. Every company, story, outlet address and number here is made up."""
import dataclasses
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import config as C
from financial_data_collector.derive import news_log as N
from financial_data_collector.models import (AccountRef, CurrentReport, Headline, NewsLogRow, PositionRow,
                                             Snapshot)
from financial_data_collector.store import Store

NOW = datetime(2026, 11, 14, 14, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 12, 20, 14, 0, tzinfo=timezone.utc)
STAMP = "2026-11-14T14:00:00Z"
TODAY = "2026-11-14"                                  # NOW's UTC day
BROKERAGE = AccountRef("Sample Brokerage", "brokerage", "fidelity", "brokerage")
TRADING = AccountRef("Sample Trading", "trading", "other", "brokerage")
CIKS = {"AAPL": "0000000001", "MSFT": "0000000002", "KO": "0000000003"}
TIER1 = C.NewsSettings().tier1


@pytest.fixture
def store(tmp_path: Path):
    s = Store.open(tmp_path / "w.db")
    for symbol, cik in CIKS.items():
        s.upsert_security(symbol, asset_type="stock", first_seen="2025-01-01")
        s.set_security_cik(symbol, cik, None)
    yield s
    s.close()


def _cfg(tmp_path: Path, content: Path | None = None, *, brokerage: bool = True, tier1=None) -> C.Config:
    C.init_project(tmp_path)
    cfg = C.load_config(tmp_path)
    accounts = {"brokerage": BROKERAGE.label} if brokerage else {}
    news = cfg.news if tier1 is None else C.NewsSettings(tier1=tuple(tier1))
    return dataclasses.replace(cfg, investing_dir=content, news=news,
                               allocation=dataclasses.replace(cfg.allocation, accounts=accounts))


def _hold(store: Store, *symbols: str, account: AccountRef = BROKERAGE, day: str = "2026-11-13") -> None:
    store.write_snapshot(Snapshot(day, "fidelity_csv", [PositionRow(account, s, None, 1.0, 100.0, 100.0)
                                                        for s in symbols], []))


def _filing(store: Store, symbol: str, n: int, filed: str, items: tuple[str, ...], form: str = "8-K") -> str:
    accession = f"{CIKS[symbol]}-26-{n:06d}"
    store.write_current_reports([CurrentReport(CIKS[symbol], accession, form, filed, items)])
    return accession


def _headline(store: Store, symbol: str, day: str, title: str, outlet: str | None = "reuters.com",
              url: str | None = None) -> None:
    store.write_headlines([Headline(symbol, day, title, outlet, url, f"{day}T12:00:00Z", day)], STAMP)


def _story(store: Store, i: int, created: str, headline: str, symbols=("AAPL",), url: str | None = None,
           source: str = "benzinga") -> None:
    link = f"https://www.example.com/wire/{i}" if url is None else url
    store.news_upsert([(i, created, created, headline, "A summary that is never logged.", source, link,
                        json.dumps(list(symbols)), "A. Writer")])


def _rows(store: Store, where: str = "1 = 1", order: str = "id") -> list[dict]:
    return [dict(r) for r in store.query(f"SELECT * FROM news_log WHERE {where} ORDER BY {order}")]


def _raw(store: Store) -> list[tuple]:
    return [tuple(r) for r in store.query("SELECT rowid, * FROM news_log_raw ORDER BY rowid")]


def _content(tmp_path: Path, *, active=(), archived=(), pipeline=()) -> Path:
    """An invented investing folder: `tracking/<T>/metrics.json` with a status, and `research/pipeline/<T>.json`."""
    content = tmp_path / "investing"
    for names, status in ((active, "active"), (archived, "archived")):
        for name in names:
            folder = content / "tracking" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "metrics.json").write_text(json.dumps({"version": 1, "ticker": name, "status": status}),
                                                 encoding="utf-8")
    for name in pipeline:
        (content / "research" / "pipeline").mkdir(parents=True, exist_ok=True)
        (content / "research" / "pipeline" / f"{name}.json").write_text("{}", encoding="utf-8")
    content.mkdir(exist_ok=True)
    return content


# ---- the plan's eight -------------------------------------------------------------------------------------------

def test_one_story_from_two_feeds_is_one_row(store: Store, tmp_path: Path):
    _hold(store, "AAPL")
    same = "https://www.example.com/story/plant"
    # the same address from the wire and from the headline feed
    _story(store, 1, "2026-11-12T15:00:00Z", "Sample Co opens a plant", url=same)
    _headline(store, "AAPL", "2026-11-12", "Sample Co Opens A Plant - update", url=same)
    # the same headline on one day, in another case, under two addresses (the wire's has none)
    _story(store, 2, "2026-11-13T09:00:00Z", "SAMPLE CO NAMES A NEW FINANCE CHIEF", url="")
    _headline(store, "AAPL", "2026-11-13", "Sample Co names a new finance chief",
              url="https://www.example.com/story/chief")
    # the same headline on another day is another story
    _story(store, 3, "2026-11-10T09:00:00Z", "Sample Co names a new finance chief", url="")
    # one address under two outlets of the feed itself, the unlisted one stored first
    deal = "https://www.example.com/story/deal"
    _headline(store, "AAPL", "2026-11-14", "A deal, as an unlisted outlet words it", outlet="Sample Gazette", url=deal)
    _headline(store, "AAPL", "2026-11-14", "The deal, as a listed outlet words it", outlet="cnbc.com", url=deal)
    assert N.run(store, _cfg(tmp_path), now=NOW) == N.NewsLogReport(new=4)
    got = [(r["date"], r["tier"], r["outlet"], r["headline"], r["url"]) for r in _rows(store)]
    # of two sources of one story the higher tier is the row that is kept, as that source wrote it
    assert sorted(got) == [
        ("2026-11-10", "tier2", "benzinga", "Sample Co names a new finance chief", ""),
        ("2026-11-12", "tier1", "reuters.com", "Sample Co Opens A Plant - update", same),
        ("2026-11-13", "tier1", "reuters.com", "Sample Co names a new finance chief",
         "https://www.example.com/story/chief"),
        ("2026-11-14", "tier1", "cnbc.com", "The deal, as a listed outlet words it", deal),
    ]
    assert {(r["kind"], r["accession"], r["items"], r["amended"]) for r in _rows(store)} == {("news", None, "", 0)}


def test_a_story_is_logged_once_per_tracked_symbol_it_names(store: Store, tmp_path: Path):
    _hold(store, "AAPL", "MSFT")
    _story(store, 7, "2026-11-12T15:00:00Z", "Two sample companies sign a supply deal",
           symbols=("aapl", "MSFT", "KO", "ZZZZ"))
    assert N.run(store, _cfg(tmp_path), now=NOW).new == 2
    got = [(r["symbol"], r["date"], r["headline"], r["url"], r["first_seen"]) for r in _rows(store)]
    assert got == [("AAPL", "2026-11-12", "Two sample companies sign a supply deal",
                    "https://www.example.com/wire/7", STAMP),
                   ("MSFT", "2026-11-12", "Two sample companies sign a supply deal",
                    "https://www.example.com/wire/7", STAMP)]            # KO and ZZZZ are not tracked: no row


def test_an_amendment_is_its_own_row(store: Store, tmp_path: Path):
    _hold(store, "AAPL")
    first = _filing(store, "AAPL", 11, "2026-10-29", ("2.02", "9.01"))
    cfg = _cfg(tmp_path)
    assert N.run(store, cfg, now=NOW).new == 1
    before = _raw(store)
    amended = _filing(store, "AAPL", 12, "2026-11-05", ("2.02",), form="8-K/A")
    assert N.run(store, cfg, now=LATER).new == 1
    assert _raw(store)[:1] == before                                 # the original is exactly as it was written
    a, b = _rows(store)
    assert (a["accession"], a["amended"], a["date"], a["items"], a["first_seen"]) == \
           (first, 0, "2026-10-29", "2.02,9.01", STAMP)
    assert a["headline"] == "8-K: 2.02 Results of operations; 9.01 Financial statements and exhibits"
    assert (b["accession"], b["amended"], b["date"], b["items"], b["first_seen"]) == \
           (amended, 1, "2026-11-05", "2.02", "2026-12-20T14:00:00Z")
    assert b["headline"] == "8-K/A: 2.02 Results of operations"
    assert a["url"] == f"https://www.sec.gov/Archives/edgar/data/1/{first.replace('-', '')}/{first}-index.htm"
    assert {(r["tier"], r["kind"], r["outlet"]) for r in (a, b)} == {("primary", "filing", "SEC")}


def test_tiers_come_from_the_config_list_and_filings_are_primary(store: Store, tmp_path: Path):
    _hold(store, "AAPL")
    _filing(store, "AAPL", 21, "2026-11-03", ("8.01",))
    _headline(store, "AAPL", "2026-11-04", "Listed by its name", outlet="Reuters")
    _headline(store, "AAPL", "2026-11-05", "Listed in another case", outlet="the wall street JOURNAL")
    _headline(store, "AAPL", "2026-11-06", "Named by its web address", outlet="reuters.com")
    _headline(store, "AAPL", "2026-11-07", "Named by a part of its web address", outlet="markets.ft.com")
    _headline(store, "AAPL", "2026-11-08", "An outlet that is not on the list", outlet="Sample Gazette")
    _headline(store, "AAPL", "2026-11-09", "An address that only ends like a listed one", outlet="notreuters.com")
    _headline(store, "AAPL", "2026-11-10", "No outlet at all", outlet=None)
    _story(store, 5, "2026-11-11T10:00:00Z", "From the wire")
    N.run(store, _cfg(tmp_path), now=NOW)
    assert [(r["headline"], r["tier"], r["outlet"]) for r in _rows(store, "kind = 'news'", "date")] == [
        ("Listed by its name", "tier1", "Reuters"),
        ("Listed in another case", "tier1", "the wall street JOURNAL"),
        ("Named by its web address", "tier1", "reuters.com"),
        ("Named by a part of its web address", "tier1", "markets.ft.com"),
        ("An outlet that is not on the list", "tier2", "Sample Gazette"),
        ("An address that only ends like a listed one", "tier2", "notreuters.com"),
        ("No outlet at all", "tier2", ""),
        ("From the wire", "tier2", "benzinga"),
    ]
    assert [(r["tier"], r["kind"]) for r in _rows(store, "kind = 'filing'")] == [("primary", "filing")]
    # the list is the config's: another list gives other tiers (to rows not yet recorded)
    other = Store.open(tmp_path / "other.db")
    try:
        other.upsert_security("AAPL", asset_type="stock", first_seen="2025-01-01")
        _hold(other, "AAPL")
        _headline(other, "AAPL", "2026-11-04", "Listed by its name", outlet="Reuters")
        _headline(other, "AAPL", "2026-11-08", "An outlet that is not on the list", outlet="sample gazette")
        _headline(other, "AAPL", "2026-11-09", "A listed web address", outlet="www.example.org")
        N.run(other, _cfg(tmp_path, tier1=["Sample Gazette", "example.org"]), now=NOW)
        assert [(r["outlet"], r["tier"]) for r in _rows(other, order="date")] == \
               [("Reuters", "tier2"), ("sample gazette", "tier1"), ("www.example.org", "tier1")]
    finally:
        other.close()
    assert C.NewsSettings().tier1 == ("Reuters", "Bloomberg", "The Wall Street Journal", "Financial Times",
                                      "Associated Press", "CNBC", "Barron's", "MarketWatch", "The New York Times",
                                      "Axios")


def test_untracked_names_are_not_logged(store: Store, tmp_path: Path):
    # KO: held only in an account that is not the brokerage, with a filing, a headline and a wire story of its own
    store.upsert_security("SPAXX", asset_type="money_market", first_seen="2025-01-01")
    _hold(store, "AAPL", "SPAXX")
    _hold(store, "KO", account=TRADING)
    _filing(store, "KO", 31, "2026-11-03", ("5.02",))
    _headline(store, "KO", "2026-11-04", "Sample Drinks Co changes its chief")
    _story(store, 9, "2026-11-05T10:00:00Z", "Sample Drinks Co in talks", symbols=("KO",))
    _story(store, 10, "2026-11-05T11:00:00Z", "A money fund story", symbols=("SPAXX",))
    _filing(store, "MSFT", 32, "2026-11-03", ("7.01",))
    content = _content(tmp_path, active=("MSFT",), archived=("XOM", "PG"), pipeline=("xom", "JNJ", "BRK-B"))
    (content / "research" / "pipeline" / "JNJ-audit.md").write_text("not a status file", encoding="utf-8")
    (content / "research" / "pipeline" / "notes").mkdir()
    cfg = _cfg(tmp_path, content)
    # held in the brokerage (its cash fund left out), an active ledger, a research status file; an archived name
    # with no status file of its own (`xom.json` is no name's) is not tracked
    assert N.tracked(store, cfg, TODAY) == {"AAPL", "MSFT", "JNJ", "BRK.B"}
    assert N.run(store, cfg, now=NOW).new == 1
    assert [(r["symbol"], r["kind"]) for r in _rows(store)] == [("MSFT", "filing")]
    # no investing folder, or none of its two folders: the brokerage's names alone; no brokerage named: none
    assert N.tracked(store, _cfg(tmp_path, None), TODAY) == {"AAPL"}
    assert N.tracked(store, _cfg(tmp_path, tmp_path / "missing"), TODAY) == {"AAPL"}
    assert N.tracked(store, _cfg(tmp_path, None, brokerage=False), TODAY) == set()
    assert N.run(store, _cfg(tmp_path, None, brokerage=False), now=NOW) == N.NewsLogReport(new=0)
    # a name that was archived while held is still held: tracked
    _hold(store, "AAPL", "PG", day="2026-11-14")
    assert N.tracked(store, cfg, TODAY) == {"AAPL", "PG", "MSFT", "JNJ", "BRK.B"}


def test_only_a_readable_metric_list_that_says_active_tracks_a_name(store: Store, tmp_path: Path):
    content = _content(tmp_path, active=("AAPL", "BRK.B", "not a symbol"), archived=("BRK-B",))
    for name, text in (("MSFT", "{not json"), ("KO", "[]"), ("JNJ", json.dumps({"status": "paused"})),
                       ("PG", "﻿" + json.dumps({"status": "active"}))):
        (content / "tracking" / name).mkdir()
        (content / "tracking" / name / "metrics.json").write_text(text, encoding="utf-8")
    (content / "tracking" / "XOM").mkdir()                              # a folder with no metric list
    (content / "tracking" / "VOO.json").write_text("{}", encoding="utf-8")     # a file, not a ledger folder
    # two folders of one symbol that disagree are archived; a byte-order mark still reads
    assert N.tracked(store, _cfg(tmp_path, content, brokerage=False), TODAY) == {"AAPL", "PG"}


def test_a_second_run_inserts_nothing_new(store: Store, tmp_path: Path):
    _hold(store, "AAPL", "MSFT")
    _filing(store, "AAPL", 41, "2026-11-03", ("2.02", "9.01"))
    _headline(store, "AAPL", "2026-11-04", "Sample Co raises its outlook", url="https://www.example.com/a")
    _headline(store, "MSFT", "2026-11-04", "Sample Software Co raises its outlook")
    _story(store, 3, "2026-11-05T10:00:00Z", "Two sample companies in talks", symbols=("AAPL", "MSFT"))
    _story(store, 4, "2026-11-04T10:00:00Z", "SAMPLE CO RAISES ITS OUTLOOK", url="")       # the headline's twin
    cfg = _cfg(tmp_path)
    assert N.run(store, cfg, now=NOW).new == 5
    before, changes = _raw(store), store.conn.total_changes
    assert N.run(store, cfg, now=LATER) == N.NewsLogReport(new=0)
    assert _raw(store) == before and store.conn.total_changes == changes     # nothing written, nothing rewritten
    assert store.counts()["news_log_raw"] == 5
    # what a source says later never changes a row: a revised wire story, a filing listed with other items
    store.news_upsert([(3, "2026-11-05T10:00:00Z", "2026-11-06T08:00:00Z", "Two sample companies end talks", "",
                        "benzinga", "https://www.example.com/wire/3", json.dumps(["AAPL", "MSFT"]), "")])
    store.conn.execute("UPDATE current_reports SET items = '8.01'")
    store.conn.execute("UPDATE news_headlines SET outlet = 'Sample Gazette'")
    store.conn.commit()
    assert N.run(store, cfg, now=LATER).new == 0 and _raw(store) == before


def test_rows_outlive_the_wires_fourteen_days(store: Store, tmp_path: Path):
    _hold(store, "AAPL")
    _story(store, 1, "2026-11-01T10:00:00Z", "Sample Co opens a plant")
    cfg = _cfg(tmp_path)
    assert N.run(store, cfg, now=NOW).new == 1
    before = _raw(store)
    store.news_prune("2026-12-06T14:00:00Z", "2026-12-17T14:00:00Z")           # the wire's own prune, weeks later
    assert store.query("SELECT COUNT(*) FROM news_wire")[0][0] == 0
    assert N.run(store, cfg, now=LATER).new == 0
    assert _raw(store) == before and _rows(store)[0]["first_seen"] == STAMP
    # and a name that stops being tracked keeps the rows it has
    _hold(store, "MSFT", day="2026-12-19")
    assert N.tracked(store, cfg, TODAY) == {"MSFT"}
    assert N.run(store, cfg, now=LATER).new == 0 and _raw(store) == before


def test_the_view_reads_read_only(store: Store, tmp_path: Path):
    _hold(store, "AAPL")
    _filing(store, "AAPL", 51, "2026-11-03", ("2.02",))
    _story(store, 1, "2026-11-04T10:00:00Z", "Sample Co opens a plant")
    N.run(store, _cfg(tmp_path), now=NOW)
    ro = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
    try:
        assert [r[1] for r in ro.execute("PRAGMA table_info(news_log)")] == [
            "id", "symbol", "date", "tier", "kind", "outlet", "headline", "url", "accession", "items", "amended",
            "first_seen", "outlet_name"]                       # outlet_name is computed by the view: nothing stored
        assert [r[1] for r in ro.execute("PRAGMA table_info(news_log_raw)")] == [
            "id", "symbol", "date", "tier", "kind", "outlet", "headline", "url", "accession", "items", "amended",
            "first_seen"]
        assert ro.execute("SELECT type FROM sqlite_master WHERE name = 'news_log'").fetchall() == [("view",)]
        assert ro.execute("SELECT symbol, date, tier, kind, outlet, outlet_name FROM news_log ORDER BY date"
                          ).fetchall() == [("AAPL", "2026-11-03", "primary", "filing", "SEC", "SEC"),
                                           ("AAPL", "2026-11-04", "tier2", "news", "benzinga", "benzinga")]
        with pytest.raises(sqlite3.OperationalError):          # the connection itself refuses a write to a real table
            ro.execute("DELETE FROM news_log_raw")
    finally:
        ro.close()


def test_a_companys_own_release_is_primary_news(store: Store, tmp_path: Path):
    _hold(store, "AAPL")
    release = "https://www.example.com/release/results"
    _headline(store, "AAPL", "2026-11-03", "Sample Co reports third quarter results", outlet="businesswire.com",
              url=release)
    _headline(store, "AAPL", "2026-11-03", "A listed outlet on the same release", outlet="reuters.com", url=release)
    _headline(store, "AAPL", "2026-11-04", "Sample Co names a director", outlet="www.PRNewswire.com")
    _headline(store, "AAPL", "2026-11-05", "Sample Co prices its notes", outlet="ir.globenewswire.com")
    _headline(store, "AAPL", "2026-11-06", "A notice on the regulator's site", outlet="sec.gov")
    _headline(store, "AAPL", "2026-11-07", "An address that only ends like a wire's", outlet="notbusinesswire.com")
    _headline(store, "AAPL", "2026-11-08", "An address that only ends like the regulator's", outlet="notsec.gov")
    # a company's release is primary whatever the Tier 1 list says, an empty one included
    assert N.run(store, _cfg(tmp_path, tier1=[]), now=NOW).new == 6
    assert [(r["date"], r["tier"], r["kind"], r["outlet"], r["accession"]) for r in _rows(store, order="date")] == [
        ("2026-11-03", "primary", "news", "businesswire.com", None),       # kept over the outlet's report of it
        ("2026-11-04", "primary", "news", "www.PRNewswire.com", None),
        ("2026-11-05", "primary", "news", "ir.globenewswire.com", None),
        ("2026-11-06", "primary", "news", "sec.gov", None),
        ("2026-11-07", "tier2", "news", "notbusinesswire.com", None),
        ("2026-11-08", "tier2", "news", "notsec.gov", None),
    ]
    assert sorted(N.RELEASE_WIRES) == ["businesswire.com", "globenewswire.com", "prnewswire.com", "sec.gov"]
    # a release outranks a Tier 1 report of the same address, whichever is stored first
    rows = N.build({"AAPL"}, [], [Headline("AAPL", "2026-11-03", "A report", "Reuters", release, None, None),
                                  Headline("AAPL", "2026-11-03", "The release", "prnewswire.com", release, None,
                                           None)], [], TIER1)
    assert [(r.tier, r.outlet, r.headline) for r in rows] == [("primary", "prnewswire.com", "The release")]


def test_the_view_names_an_outlet_the_source_wrote_as_an_address(store: Store):
    names = {**N.OUTLET_DOMAINS, **N.RELEASE_WIRES}
    assert len(names) == 14 and sorted(set(names.values())) == sorted([
        "Reuters", "Bloomberg", "The Wall Street Journal", "Financial Times", "Associated Press", "CNBC", "Barron's",
        "MarketWatch", "The New York Times", "Axios", "Business Wire", "PR Newswire", "GlobeNewswire", "SEC"])
    assert set(N.OUTLET_DOMAINS.values()) == set(TIER1)                   # the ten default Tier 1 outlets
    want: dict[str, str] = {}
    for domain, name in names.items():                # the address, a part of it, another case: the outlet's name
        want.update({domain: name, f"www.{domain}": name, f"Markets.{domain.upper()}": name,
                     f"not{domain}": f"not{domain}", f"{domain}.example.org": f"{domain}.example.org"})
    want.update({"Reuters": "Reuters", "Sample Gazette": "Sample Gazette", "benzinga": "benzinga", "": ""})
    rows = [NewsLogRow("AAPL", "2026-11-06", "tier2", "news", outlet, f"Headline {n}", "", None, "", False)
            for n, outlet in enumerate(want)]
    assert store.add_news_log(rows, STAMP) == len(want)
    assert {r["outlet"]: r["outlet_name"] for r in _rows(store)} == want
    # the view's CASE is what `tier_of` reads as an address: the same fourteen, matched the same way
    for outlet, name in want.items():
        known = name != outlet
        assert (N.tier_of(outlet, TIER1) != "tier2") == (known or outlet == "Reuters"), outlet
    assert store.query("SELECT COUNT(*) FROM pragma_table_info('news_log_raw') WHERE name = 'outlet_name'")[0][0] == 0


# ---- the pure builder -------------------------------------------------------------------------------------------

def test_the_item_table_is_the_fixed_one_and_an_unlisted_item_is_only_its_number():
    assert N.ITEMS == {
        "1.01": "Entry into a material definitive agreement",
        "1.02": "Termination of a material definitive agreement",
        "1.03": "Bankruptcy or receivership",
        "1.05": "Material cybersecurity incidents",
        "2.01": "Completion of acquisition or disposition of assets",
        "2.02": "Results of operations",
        "2.03": "Creation of a financial obligation",
        "2.04": "Triggering events that accelerate or increase a direct financial obligation",
        "2.05": "Exit or disposal costs",
        "2.06": "Material impairments",
        "3.01": "Delisting notice, listing-rule failure or transfer of listing",
        "3.02": "Unregistered sales of equity securities",
        "3.03": "Material modification to rights of security holders",
        "4.01": "Change of certifying accountant",
        "4.02": "Non-reliance on earlier financial statements",
        "5.01": "Change in control",
        "5.02": "Director or officer departure, election or appointment, or officer pay arrangements",
        "5.03": "Amendments to articles or bylaws, or change in fiscal year",
        "5.07": "Shareholder vote",
        "7.01": "Regulation FD disclosure",
        "8.01": "Other events",
        "9.01": "Financial statements and exhibits",
    }
    assert list(N.ITEMS) == sorted(N.ITEMS)                                # in item order
    assert all(name and ";" not in name and name[0].isupper() for name in N.ITEMS.values())
    assert N.filing_headline("8-K", ("5.02", "9.01")) == (
        "8-K: 5.02 Director or officer departure, election or appointment, or officer pay arrangements; "
        "9.01 Financial statements and exhibits")
    assert N.filing_headline("8-K", ("3.01",)) == (
        "8-K: 3.01 Delisting notice, listing-rule failure or transfer of listing")
    assert N.filing_headline("8-K", ("6.01", "8.01")) == "8-K: 6.01; 8.01 Other events"      # 6.01 is not in the table
    assert N.filing_headline("8-K/A", ()) == "8-K/A"


def test_build_is_pure_and_gives_filings_then_news_by_tier():
    reports = [("AAPL", CurrentReport("0000000001", "0000000001-26-000002", "8-K", "2026-11-05", ("8.01",))),
               ("AAPL", CurrentReport("0000000001", "0000000001-26-000001", "8-K", "2026-11-03", ("2.02",))),
               ("KO", CurrentReport("0000000003", "0000000003-26-000001", "8-K", "2026-11-03", ("2.02",)))]
    headlines = [Headline("AAPL", "2026-11-06", "  From a listed outlet ", "CNBC", "https://www.example.com/c",
                          None, None),
                 Headline("AAPL", "2026-11-06", "From an unlisted outlet", "Sample Gazette", None, None, None),
                 Headline("KO", "2026-11-06", "An untracked name", "CNBC", None, None, None)]
    stories = [{"id": 2, "created_at": "2026-11-07T01:00:00Z", "headline": "From the wire", "source": "benzinga",
                "url": "https://www.example.com/w", "symbols": '["AAPL", "AAPL", "KO"]'},
               {"id": 3, "created_at": "not a time", "headline": "A story with no day", "source": "benzinga",
                "url": "", "symbols": '["AAPL"]'},
               {"id": 4, "created_at": "2026-11-07T02:00:00Z", "headline": "A story naming nothing readable",
                "source": "benzinga", "url": "", "symbols": "{not json"}]
    rows = N.build({"AAPL"}, reports, headlines, stories, TIER1)
    assert all(isinstance(r, NewsLogRow) for r in rows)
    assert [(r.symbol, r.date, r.tier, r.kind, r.outlet, r.headline, r.url, r.accession, r.items, r.amended)
            for r in rows] == [
        ("AAPL", "2026-11-03", "primary", "filing", "SEC", "8-K: 2.02 Results of operations",
         "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/0000000001-26-000001-index.htm",
         "0000000001-26-000001", "2.02", False),
        ("AAPL", "2026-11-05", "primary", "filing", "SEC", "8-K: 8.01 Other events",
         "https://www.sec.gov/Archives/edgar/data/1/000000000126000002/0000000001-26-000002-index.htm",
         "0000000001-26-000002", "8.01", False),
        ("AAPL", "2026-11-06", "tier1", "news", "CNBC", "From a listed outlet", "https://www.example.com/c", None,
         "", False),
        ("AAPL", "2026-11-06", "tier2", "news", "Sample Gazette", "From an unlisted outlet", "", None, "", False),
        ("AAPL", "2026-11-07", "tier2", "news", "benzinga", "From the wire", "https://www.example.com/w", None, "",
         False),
    ]
    assert N.build(set(), reports, headlines, stories, TIER1) == []


def test_a_story_is_one_row_by_its_address_or_by_its_day_and_headline():
    def head(title, url=None, day="2026-11-06", outlet="Sample Gazette"):
        return Headline("AAPL", day, title, outlet, url, None, None)

    a, b = "https://www.example.com/a", "https://www.example.com/b"
    rows = N.build({"AAPL"}, [], [head("One", a), head("Two", a), head("ONE", b), head("Three", b),
                                  head("One", None, day="2026-11-07")], [], TIER1)
    # "Two" shares One's address and "ONE" its day and headline; "Three" has the address of a row that was not kept
    assert [(r.date, r.headline, r.url) for r in rows] == [("2026-11-06", "One", a), ("2026-11-06", "Three", b),
                                                           ("2026-11-07", "One", "")]


# ---- the table --------------------------------------------------------------------------------------------------

def test_the_table_refuses_what_is_not_a_log_row_and_the_store_adds_only_new_rows(store: Store):
    row = NewsLogRow("AAPL", "2026-11-06", "tier2", "news", "Sample Gazette", "A headline", "", None, "", False)
    assert store.add_news_log([row, row], STAMP) == 1
    assert store.add_news_log([dataclasses.replace(row, headline="a HEADLINE", outlet="Reuters", tier="tier1")],
                              "2026-12-01T00:00:00Z") == 0
    assert [(r["outlet"], r["tier"], r["first_seen"]) for r in _rows(store)] == [("Sample Gazette", "tier2", STAMP)]
    for bad in (dataclasses.replace(row, tier="tier3", headline="x"), dataclasses.replace(row, kind="rumour",
                                                                                         headline="y")):
        with pytest.raises(sqlite3.IntegrityError):
            store.add_news_log([dataclasses.replace(row, headline="kept back"), bad], STAMP)
    assert len(_rows(store)) == 1                              # a refused call writes none of its rows
    # a story may be primary (a company's own release); a filing is nothing else, and a story has no accession
    release = dataclasses.replace(row, tier="primary", outlet="businesswire.com", headline="A release")
    assert store.add_news_log([release], STAMP) == 1
    for bad in (NewsLogRow("AAPL", "2026-11-03", "tier2", "filing", "SEC", "8-K", "", "0000000009-26-000002", "",
                           False),
                dataclasses.replace(row, headline="z", accession="0000000009-26-000003")):
        with pytest.raises(sqlite3.IntegrityError):
            store.add_news_log([bad], STAMP)
    # one filing is one row per symbol: a company with two tracked symbols has it under each
    filing = NewsLogRow("GOOGL", "2026-11-03", "primary", "filing", "SEC", "8-K", "", "0000000009-26-000001", "",
                        False)
    assert store.add_news_log([filing, dataclasses.replace(filing, symbol="GOOG"), filing], STAMP) == 2


# ---- the settings -----------------------------------------------------------------------------------------------

def test_the_tier_one_list_is_a_config_setting(tmp_path: Path):
    C.init_project(tmp_path)
    assert C.load_config(tmp_path).news == C.NewsSettings()                 # the example names the defaults
    assert 'tier1 = ["Reuters", "Bloomberg", "The Wall Street Journal"' in C.CONFIG_EXAMPLE
    path = tmp_path / "config.toml"
    path.write_text('[news]\ntier1 = [" Sample Gazette ", "example.org"]\n', encoding="utf-8")
    assert C.load_config(tmp_path).news.tier1 == ("Sample Gazette", "example.org")
    path.write_text("[news]\ntier1 = []\n", encoding="utf-8")               # no Tier 1 at all is his to choose
    assert C.load_config(tmp_path).news.tier1 == ()
    path.write_text("[paths]\n", encoding="utf-8")                          # no [news] table: the defaults
    assert C.load_config(tmp_path).news == C.NewsSettings()
    for text, said in (('[news]\ntier1 = "Reuters"\n', "tier1 must be a list"),
                       ('[news]\ntier1 = ["Reuters", 3]\n', "tier1 must be a list"),
                       ('[news]\ntier1 = ["Reuters", " "]\n', "tier1 must be a list"),
                       ('[news]\ntier2 = ["Reuters"]\n', "[news] has no setting tier2"),
                       ('news = 3\n', "[news] must be a table")):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(C.ConfigError, match="news") as e:
            C.load_config(tmp_path)
        assert said in str(e.value), text


# ---- stock lifecycle plan 5, Task 3: the log stops 90 days after his exit was decided, once the shares are gone ----

def _exit(decided: str, cancelled: str | None = None, closed: str | None = None) -> dict:
    return {"reason": "harvest", "decided": decided, "cancelled": cancelled, "closed": closed}


def _statuses(content: Path, **exits: object) -> None:
    """`research/pipeline/<T>.json` for each keyword: a status file with that `exit` (a string: the file's text)."""
    folder = content / "research" / "pipeline"
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in exits.items():
        text = body if isinstance(body, str) else json.dumps({"ticker": name, "stage": "review_done", "exit": body})
        (folder / f"{name}.json").write_text(text, encoding="utf-8")


DAY_90 = "2026-08-16T23:59:59Z"       # 90 days before TODAY, to the day: the first day the log no longer reads it
DAY_89 = "2026-08-17T00:00:00Z"
ENDED = "2026-09-01T12:00:00Z"


def test_news_stops_ninety_days_after_exit(store: Store, tmp_path: Path):
    assert N.EXIT_DAYS == 90
    _hold(store, "AAPL", "PG")
    content = _content(tmp_path, active=("JNJ",), archived=("KO", "MSFT", "XOM"))
    _statuses(content,
              KO=_exit(DAY_90, closed=ENDED),        # sold and archived, 90 days on: no longer logged
              MSFT=_exit(DAY_89, closed=ENDED),      # sold and archived, 89 days on: still logged
              JNJ=_exit(DAY_90),                     # exit stands, no shares left, never closed: no longer logged
              VOO=_exit(DAY_89),                     # the same, a day short: still logged
              AAPL=_exit(DAY_90),                    # exit stands and the shares are still there: logged
              PG=_exit(DAY_90, closed=ENDED),        # archived, and bought again since: held, so logged
              GLD=_exit(DAY_90, cancelled=ENDED),    # taken back: an ordinary name with a status file
              XOM=_exit("2025-01-02T00:00:00Z", cancelled=ENDED))    # taken back: no exit, so its status file
    cfg = _cfg(tmp_path, content)                                    # tracks it, whatever its ledger says
    assert N.tracked(store, cfg, TODAY) == {"AAPL", "PG", "MSFT", "VOO", "GLD", "XOM"}
    assert N.tracked(store, cfg, "2026-11-13") == {"AAPL", "PG", "MSFT", "VOO", "GLD", "XOM", "KO", "JNJ"}  # day 89
    assert N.tracked(store, cfg, "2026-11-15") == {"AAPL", "PG", "GLD", "XOM"}                       # their day 90
    # the run uses its own clock's UTC day, and a name that stops keeps the rows it has
    _story(store, 1, "2026-11-12T15:00:00Z", "Sample Drinks Co opens a plant", symbols=("KO",))
    _story(store, 2, "2026-11-12T16:00:00Z", "Sample Software Co opens a plant", symbols=("MSFT",))
    early = datetime(2026, 11, 13, 23, 0, tzinfo=timezone.utc)
    assert N.run(store, cfg, now=early).new == 2
    before = _raw(store)
    _story(store, 3, "2026-11-14T09:00:00Z", "Sample Drinks Co names a chief", symbols=("KO",))
    _story(store, 4, "2026-11-14T10:00:00Z", "Sample Software Co names a chief", symbols=("MSFT",))
    assert N.run(store, cfg, now=NOW).new == 1
    assert [(r["symbol"], r["headline"]) for r in _rows(store)][2:] == [("MSFT", "Sample Software Co names a chief")]
    assert _raw(store)[:2] == before


def test_an_exit_the_log_cannot_date_or_read_stops_nothing(store: Store, tmp_path: Path):
    content = _content(tmp_path, pipeline=())
    _statuses(content, KO=_exit("last summer"), MSFT="{not json", JNJ=json.dumps({"exit": "yes"}),
              AAPL=_exit("last summer", closed=ENDED))
    # each has a status file and no archived ledger: tracked as before, whatever its exit record looks like
    assert N.tracked(store, _cfg(tmp_path, content), TODAY) == {"KO", "MSFT", "JNJ", "AAPL"}


def test_without_a_brokerage_named_a_standing_exit_is_not_known_to_be_sold(store: Store, tmp_path: Path):
    content = _content(tmp_path, archived=("MSFT",))
    _statuses(content, KO=_exit(DAY_90), MSFT=_exit(DAY_90, closed=ENDED))
    # no account to read shares from: a standing exit may still be held, so it is logged; a closed one was sold
    assert N.tracked(store, _cfg(tmp_path, content, brokerage=False), TODAY) == {"KO"}
    assert N.tracked(store, _cfg(tmp_path, content), TODAY) == set()      # the brokerage is named and holds none


def test_a_close_runs_own_status_file_is_no_name(store: Store, tmp_path: Path):
    content = _content(tmp_path, pipeline=("KO", "KO-close", "msft", "BRK-B"))
    (content / "research" / "pipeline" / "KO-audit.md").write_text("a seat's report", encoding="utf-8")
    assert N.tracked(store, _cfg(tmp_path, content), TODAY) == {"KO", "BRK.B"}


def test_a_position_row_with_no_shares_is_not_held_for_an_exit(store: Store, tmp_path: Path):
    """The feed can go on listing a name he sold with a quantity of zero. That row is not shares."""
    store.write_snapshot(Snapshot("2026-11-13", "fidelity_csv",
                                  [PositionRow(BROKERAGE, "JNJ", None, 0.0, 100.0, 0.0),
                                   PositionRow(BROKERAGE, "AAPL", None, 2.0, 100.0, 200.0),
                                   PositionRow(TRADING, "PG", None, 3.0, 100.0, 300.0)], []))
    assert store.news_log_held(BROKERAGE.label) == {"JNJ", "AAPL"}
    assert store.news_log_shares(BROKERAGE.label) == {"AAPL"} and store.news_log_shares("Nobody") == set()
    content = _content(tmp_path)
    _statuses(content, JNJ=_exit(DAY_90), AAPL=_exit(DAY_90), PG=_exit(DAY_90))
    cfg = _cfg(tmp_path, content)
    assert N.tracked(store, cfg, TODAY) == {"AAPL"}                  # PG's shares are in another account: not read
    assert N.tracked(store, cfg, "2026-11-13") == {"AAPL", "JNJ", "PG"}
    # with no exit on file a listed name is tracked as before, shares or none
    assert N.tracked(store, _cfg(tmp_path, tmp_path / "missing"), TODAY) == {"AAPL", "JNJ"}


# ---- the final wave: a name can come back, and only a ticker names a file or a folder ---------------------------

def test_a_reflagged_name_is_tracked_again(store: Store, tmp_path: Path):
    """An archived ledger keeps a name with a status file out of the log only while that file's exit is closed. Once
    he flags it again the closed exit moves to `exit_earlier`, `exit` is empty, and the name is researched anew: its
    news is logged again although its old ledger still says archived."""
    content = _content(tmp_path, archived=("KO", "MSFT", "JNJ", "PG", "XOM"))
    closed = _exit("2026-01-05T00:00:00Z", closed="2026-02-01T12:00:00Z")           # long past its 90 days
    _statuses(content, KO=closed,
              MSFT=json.dumps({"ticker": "MSFT", "stage": "researching", "exit": None, "exit_earlier": [closed]}),
              PG="{not json",                       # what its exit says is not known: the archived ledger stands
              XOM=json.dumps({"ticker": "XOM", "exit": "yes"}))
    cfg = _cfg(tmp_path, content)
    assert N.tracked(store, cfg, TODAY) == {"MSFT"}             # JNJ: archived, and no status file at all
    # the same name before he flagged it again: closed, so the archived ledger keeps it out
    _statuses(content, MSFT=closed)
    assert N.tracked(store, cfg, TODAY) == set()
    # and a closed exit still inside its 90 days is logged, as before, archived or not
    _statuses(content, MSFT=_exit(DAY_89, closed=ENDED))
    assert N.tracked(store, cfg, TODAY) == {"MSFT"}


def test_junk_tracking_folders_are_no_name(store: Store, tmp_path: Path):
    """A ledger's folder is named by a ticker in upper case, as a status file is (`symbols.ticker_stem`). A stray or
    lower-case folder is no name, and a metric list that is not a JSON object says nothing."""
    content = _content(tmp_path, active=("AAPL", "BRK-B", "aapl-old", "Ko", "NOTASYMBOL-x", "MSFT-close"),
                       archived=("msft",))
    for name, text in (("QQQ", "null"), ("XOM", '"active"'), ("PG", "[]")):
        (content / "tracking" / name).mkdir()
        (content / "tracking" / name / "metrics.json").write_text(text, encoding="utf-8")
    (content / "tracking" / "stray.txt").write_text("x", encoding="utf-8")
    assert N.tracked(store, _cfg(tmp_path, content), TODAY) == {"AAPL", "BRK.B"}


def test_an_exit_dated_at_the_end_of_the_calendar_stops_nothing(store: Store, tmp_path: Path):
    """A hand-edited time no 90 days can be added to: read as not yet 90 days on, never an error."""
    content = _content(tmp_path, archived=("KO",))
    _statuses(content, KO=_exit("9999-12-31T23:59:59Z", closed="9999-12-31T23:59:59Z"),
              MSFT=_exit("0001-01-01T00:00:00Z", closed=ENDED), JNJ=None)
    assert N.exit_aged("9999-12-31", TODAY) is False and N.exit_aged("0001-01-01", TODAY) is True
    assert N.tracked(store, _cfg(tmp_path, content), TODAY) == {"KO", "JNJ"}


def test_a_name_with_a_research_notebook_is_tracked(store: Store, tmp_path: Path):
    """The research room's notebook (`research/notebook/<T>.json`, written when he adds a name to his Inbox) makes a
    name tracked, as a status file does, so a name he only added gets its filings and headlines logged too. Found live
    2026-12-06: a name had a notebook, prices and filings, and no news."""
    content = _content(tmp_path, archived=("KO",), pipeline=("MSFT",))
    notebook = content / "research" / "notebook"
    notebook.mkdir(parents=True)
    for name in ("PFE", "BRK.B", "KO", "lower", "NOTE-x"):
        (notebook / f"{name}.json").write_text("{}", encoding="utf-8")
    (notebook / "README.md").write_text("not a name", encoding="utf-8")
    cfg = _cfg(tmp_path, content)
    assert N.tracked(store, cfg, TODAY) == {"MSFT", "PFE", "BRK.B"}     # KO: an archived ledger keeps it out, as before
    # an exit long past its 90 days still ends it, notebook or not
    _statuses(content, PFE=_exit("2026-01-05T00:00:00Z", closed="2026-02-01T12:00:00Z"))
    assert "PFE" not in N.tracked(store, cfg, TODAY)

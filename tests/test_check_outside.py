"""The outside checks: a second price source for the newest close, and Yahoo's figures against ours."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from financial_data_collector import check, config as C
from financial_data_collector.check import CheckContext, outside
from financial_data_collector.derive import valuation as V
from financial_data_collector.http import HttpError
from financial_data_collector.models import AccountRef, LineItem, PositionRow, PriceBar, Snapshot
from financial_data_collector.store import Store

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=timezone.utc)
DAY = "2026-10-28"
TOKEN = "tk-secret-12345"


class FakeOutside:
    """Yahoo, as a check sees it. quotes: symbol -> Quote | Exception | None; figs and years likewise."""

    def __init__(self, quotes=None, figs=None, years=None):
        self.quotes, self.figs, self.years, self.asked = quotes or {}, figs or {}, years or {}, []

    def quote(self, symbol, on):
        self.asked.append(("quote", symbol, on))
        got = self.quotes.get(symbol)
        if isinstance(got, Exception):
            raise got
        return got

    def figures(self, symbol):
        self.asked.append(("figures", symbol))
        got = self.figs.get(symbol)
        if isinstance(got, Exception):
            raise got
        return got

    def annual(self, symbol):
        self.asked.append(("annual", symbol))
        got = (self.years or {}).get(symbol)
        if isinstance(got, Exception):
            raise got
        return got


@pytest.fixture
def cfg(tmp_path: Path):
    C.init_project(tmp_path)
    Store.open(tmp_path / "data" / "warehouse.db").close()
    c = C.load_config(tmp_path)
    c.tiingo_token = TOKEN
    c.apca_key_id = c.apca_secret = None        # never the machine's own keys: a test sets fake ones when it wants Alpaca
    return c


@pytest.fixture
def store(cfg):
    s = Store.open(cfg.db_path, migrate=False)
    yield s
    s.close()


def _held(store, symbol="AAA", close=100.0, source="tiingo", split=1.0, asset_type="stock", day=DAY):
    store.upsert_security(symbol, symbol, asset_type)
    acct = AccountRef(label=f"Account {symbol}", institution="fidelity", account_type="brokerage")
    store.write_snapshot(Snapshot(day, "test", [PositionRow(acct, symbol, symbol, 10.0, close, 10 * close)], []))
    store.write_prices(symbol, [PriceBar(day, close, close, 0.0, split)], source)


def _valuation(store, symbol="AAA", d=DAY, **kw):
    base = dict(symbol=symbol, date=d, close=100.0, shares=None, market_cap=None, revenue_ttm=None,
                net_income_ttm=None, ocf_ttm=None, fcf_ttm=None, eps_ttm=None, pe=None, ps=None, p_fcf=None,
                dividends_12m=None, dividend_yield=None, ttm_period_end="2026-06-30", available_from="2026-08-01",
                status="ok", status_reason=None)
    base.update(kw)
    store.replace_rows("valuation_daily", V.COLUMNS, [tuple(base[c] for c in V.COLUMNS)])


def _ctx(store, cfg, out=None, fetch=None, sleep=None):
    return CheckContext(store=store, cfg=cfg, fetch=fetch, outside=out, now=NOW, sleep=sleep or (lambda s: None))


def _tiingo(close, date=DAY):
    return lambda url, headers=None: json.dumps([{"date": f"{date}T00:00:00.000Z", "close": close}]).encode()


def _prices2(store, cfg, out=None, fetch=None):
    return check.CHECKS["prices2"](_ctx(store, cfg, out or FakeOutside(), fetch))


def _figures(store, cfg, out):
    return check.CHECKS["figures"](_ctx(store, cfg, out))


Q = outside.Quote
F = outside.Figures


# ---- prices2 -----------------------------------------------------------------------------------------

def test_closes_within_half_a_percent_are_fine(store, cfg):
    _held(store, close=100.0)
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(100.49, DAY)})) == []
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(100.0, DAY)})) == []


def test_closes_over_half_a_percent_warn_over_3pct_hold(store, cfg):
    _held(store, close=100.0)
    [w] = _prices2(store, cfg, FakeOutside({"AAA": Q(101.0, DAY)}))
    assert (w.check_name, w.symbol, w.field, w.date_from, w.severity) == ("prices2", "AAA", "close", DAY, "warn")
    assert w.evidence["ours"] == 100.0 and w.evidence["theirs"] == 101.0 and w.evidence["source"] == "tiingo"
    [h] = _prices2(store, cfg, FakeOutside({"AAA": Q(105.0, DAY)}))
    assert (h.field, h.date_from, h.date_to, h.severity) == ("*", DAY, None, "hold")      # a wrong close blanks everything built on it
    assert "100" in h.message and "105" in h.message


def test_compares_the_other_provider_than_the_bar_came_from(store, cfg):
    _held(store, "TII", close=100.0, source="tiingo")
    _held(store, "YFI", close=100.0, source="yfinance")
    yahoo = FakeOutside({"TII": Q(100.0, DAY), "YFI": Q(1.0, DAY)})
    seen = []

    def fetch(url, headers=None):
        seen.append((url, headers))
        return _tiingo(100.0)(url, headers)

    assert _prices2(store, cfg, yahoo, fetch) == []
    assert yahoo.asked == [("quote", "TII", DAY)]                      # the yfinance-sourced bar never asked Yahoo
    [(url, headers)] = seen
    assert url == f"https://api.tiingo.com/tiingo/daily/YFI/prices?startDate={DAY}&endDate={DAY}"
    assert headers["Authorization"] == f"Token {TOKEN}"


def test_a_yfinance_bar_against_a_tiingo_close_that_differs_holds(store, cfg):
    _held(store, close=100.0, source="yfinance")
    [h] = _prices2(store, cfg, fetch=_tiingo(110.0))
    assert (h.severity, h.field, h.evidence["source"]) == ("hold", "*", "yfinance")


def _unchecked_warning(found):
    """The one prices2 warning naming the closes no second source answered (asserting there is exactly one)."""
    [w] = [f for f in found if f.symbol == "*"]
    assert (w.check_name, w.field, w.severity) == ("prices2", "close", "warn")
    assert not [f for f in found if f.severity == "info"]          # no line per symbol any more
    return w


def test_no_second_source_is_the_one_warning_never_a_hold(store, cfg):
    _held(store, close=100.0, source="yfinance")
    cfg.tiingo_token = None
    w = _unchecked_warning(_prices2(store, cfg))
    assert w.evidence["unchecked"] == ["AAA"] and w.evidence["reason"] == "no tiingo token, no alpaca keys: 1"


def test_split_day_compares_split_adjusted(store, cfg):
    _held(store, close=50.0, split=2.0)                         # a 2-for-1 on the bar's day
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(100.0, DAY)})) == []        # Yahoo still shows the pre-split price
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(50.1, DAY)})) == []         # or the post-split one
    [h] = _prices2(store, cfg, FakeOutside({"AAA": Q(120.0, DAY)}))               # neither
    assert h.severity == "hold"


def test_split_adjustment_covers_a_reverse_split_and_the_other_side(store, cfg):
    _held(store, close=100.0, split=0.1)                        # a 1-for-10 reverse split
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(10.0, DAY)})) == []
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(100.0, DAY)})) == []


def test_without_a_split_a_factor_of_two_is_a_hold(store, cfg):
    _held(store, close=50.0)
    [h] = _prices2(store, cfg, FakeOutside({"AAA": Q(100.0, DAY)}))
    assert h.severity == "hold"


def test_a_stock_dividend_factor_with_equal_closes_is_not_a_difference(store, cfg):
    _held(store, close=100.0, split=1.05)
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(100.0, DAY)})) == []
    [w] = _prices2(store, cfg, FakeOutside({"AAA": Q(101.0, DAY)}))        # a real gap still shows, unadjusted
    assert (w.severity, w.evidence["split_adjusted"]) == ("warn", False)


def test_a_two_for_one_with_one_side_pre_split_compares_equal(store, cfg):
    _held(store, close=100.0, split=2.0)
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(200.0, DAY)})) == []         # theirs still pre-split
    assert _prices2(store, cfg, FakeOutside({"AAA": Q(50.0, DAY)})) == []          # ours still pre-split


def test_a_zero_close_is_not_compared_and_says_so(store, cfg):
    _held(store, close=100.0)
    w = _unchecked_warning(_prices2(store, cfg, FakeOutside({"AAA": Q(0.0, DAY)})))
    assert w.evidence["unchecked"] == ["AAA"] and w.evidence["why"]["AAA"].startswith("not compared")


def test_money_market_and_crypto_are_not_asked(store, cfg):
    _held(store, "SPAXX", asset_type="money_market")
    _held(store, "BTC", asset_type="crypto")
    out = FakeOutside()
    assert _prices2(store, cfg, out) == [] and out.asked == []


def test_a_held_symbol_without_a_final_bar_is_skipped(store, cfg):
    store.upsert_security("AAA", "AAA", "stock")
    acct = AccountRef(label="Test account", institution="fidelity", account_type="brokerage")
    store.write_snapshot(Snapshot(DAY, "test", [PositionRow(acct, "AAA", "AAA", 1.0, 1.0, 1.0)], []))
    out = FakeOutside()
    assert _prices2(store, cfg, out) == [] and out.asked == []


@pytest.mark.parametrize("answer", [None, RuntimeError("yahoo is down"), Q(100.0, "2026-10-27")])
def test_outside_failure_is_the_warning_never_a_hold(store, cfg, answer):
    _held(store, close=100.0)
    found = _prices2(store, cfg, FakeOutside({"AAA": answer}))
    assert _unchecked_warning(found).evidence["unchecked"] == ["AAA"] and len(found) == 1


def test_an_outage_keeps_the_holds_it_could_not_recheck(store, cfg):
    _held(store, close=100.0)
    [hold] = _prices2(store, cfg, FakeOutside({"AAA": Q(110.0, DAY)}))
    store.check_record("prices2", [hold], "2026-10-28T20:00:00Z")
    found = _prices2(store, cfg, FakeOutside({"AAA": RuntimeError("down")}))
    assert hold in found and _unchecked_warning(found).evidence["unchecked"] == ["AAA"]
    store.check_record("prices2", found, "2026-10-29T12:00:00Z")
    assert [r["severity"] for r in store.check_open_findings("prices2") if r["severity"] == "hold"] == ["hold"]
    # and a good answer afterwards clears it
    store.check_record("prices2", _prices2(store, cfg, FakeOutside({"AAA": Q(100.0, DAY)})), "2026-10-29T13:00:00Z")
    assert store.check_open_findings("prices2") == []


def test_an_info_never_replaces_a_finding_with_the_same_key(store, cfg):
    _held(store, close=100.0)
    [warn] = _prices2(store, cfg, FakeOutside({"AAA": Q(101.0, DAY)}))
    store.check_record("prices2", [warn], "2026-10-28T20:00:00Z")
    found = _prices2(store, cfg, FakeOutside({"AAA": None}))
    keys = [(f.symbol, f.field, f.date_from) for f in found]
    assert len(keys) == len(set(keys)) and warn in found


def test_the_tiingo_token_never_reaches_a_finding(store, cfg):
    _held(store, close=100.0, source="yfinance")

    def fetch(url, headers=None):
        raise HttpError(0, url, f"boom with Token {TOKEN}")

    w = _unchecked_warning(_prices2(store, cfg, fetch=fetch))
    assert TOKEN not in w.message and TOKEN not in json.dumps(w.evidence)


def test_one_symbol_failing_does_not_stop_the_next(store, cfg):
    _held(store, "AAA", close=100.0)
    _held(store, "BBB", close=100.0)
    found = _prices2(store, cfg, FakeOutside({"AAA": RuntimeError("x"), "BBB": Q(110.0, DAY)}))
    assert {(f.symbol, f.severity) for f in found} == {("*", "warn"), ("BBB", "hold")}
    assert _unchecked_warning(found).evidence["unchecked"] == ["AAA"]


def test_pauses_between_outside_calls(store, cfg):
    _held(store, "AAA")
    _held(store, "BBB")
    slept = []
    check.CHECKS["prices2"](_ctx(store, cfg, FakeOutside({"AAA": Q(100.0, DAY), "BBB": Q(100.0, DAY)}), sleep=slept.append))
    assert len(slept) == 1


ALPACA_ID, ALPACA_SECRET = "pk-alpaca-id-777", "sk-alpaca-secret-999"


def _alpaca_bars(closes, day=DAY):
    """Alpaca's bars page for `closes` (symbol -> close), each a daily bar stamped at New York midnight in UTC."""
    return json.dumps({"bars": {s: [{"t": f"{day}T04:00:00Z", "o": c, "h": c, "l": c, "c": c, "v": 1000}]
                                for s, c in closes.items()}, "next_page_token": None}).encode()


def _refusing_tiingo(alpaca_closes=None, seen=None):
    """Tiingo answers 429 to everything; Alpaca answers with `alpaca_closes` (or 503 when None)."""
    def fetch(url, headers=None):
        if seen is not None:
            seen.append((url, headers))
        if "api.tiingo.com" in url:
            raise HttpError(429, url)
        if "data.alpaca.markets" in url:
            if alpaca_closes is None:
                raise HttpError(503, url)
            asked = url.split("symbols=")[1].split("&")[0].replace("%2C", ",").split(",")
            return _alpaca_bars({s: c for s, c in alpaca_closes.items() if s in asked})
        raise AssertionError(f"unexpected url {url}")
    return fetch


def test_rate_limit_stops_asking_and_warns_once(store, cfg):
    for s in ("AAA", "BBB", "CCC"):
        _held(store, s, close=100.0, source="yfinance")
    seen = []
    found = _prices2(store, cfg, fetch=_refusing_tiingo(seen=seen))
    assert [u for u, _ in seen if "api.tiingo.com" in u] == [
        f"https://api.tiingo.com/tiingo/daily/AAA/prices?startDate={DAY}&endDate={DAY}"]   # the first 429 ends it
    [w] = found                                                                           # one finding, not three
    assert (w.check_name, w.symbol, w.field, w.date_from, w.severity) == ("prices2", "*", "close", DAY, "warn")
    assert w.evidence["unchecked"] == ["AAA", "BBB", "CCC"]
    assert w.evidence["reason"] == "tiingo 429, no alpaca keys: 3" and w.evidence["causes"] == {"tiingo 429, no alpaca keys": 3}
    assert "3 closes" in w.message and TOKEN not in w.message + json.dumps(w.evidence)


def test_rate_limit_keeps_the_open_findings_it_could_not_recheck(store, cfg):
    _held(store, "AAA", close=100.0, source="yfinance")
    [hold] = _prices2(store, cfg, fetch=_tiingo(110.0))
    store.check_record("prices2", [hold], "2026-10-28T20:00:00Z")
    found = _prices2(store, cfg, fetch=_refusing_tiingo())
    assert hold in found and [f.symbol for f in found if f.severity == "warn"] == ["*"]
    assert not [f for f in found if f.severity == "info"]


def test_alpaca_answers_when_tiingo_refuses(store, cfg):
    cfg.apca_key_id, cfg.apca_secret = ALPACA_ID, ALPACA_SECRET
    _held(store, "AAA", close=100.0, source="yfinance")
    _held(store, "BBB", close=100.0, source="yfinance")
    _held(store, "FUND", close=50.0, source="yfinance", asset_type="mutual_fund")
    seen = []
    found = _prices2(store, cfg, fetch=_refusing_tiingo({"AAA": 100.0, "BBB": 110.0}, seen))
    alpaca = [(u, h) for u, h in seen if "data.alpaca.markets" in u]
    assert len(alpaca) == 1                                                  # one request for the day's symbols
    url, headers = alpaca[0]
    assert url.startswith("https://data.alpaca.markets/v2/stocks/bars?") and "adjustment=raw" in url
    assert "end=" not in url and f"start={DAY}" in url and "feed=sip" in url   # the collector's own request shape
    assert "FUND" not in url                                                 # Alpaca has no bars for a mutual fund
    assert headers == {"APCA-API-KEY-ID": ALPACA_ID, "APCA-API-SECRET-KEY": ALPACA_SECRET}
    by = {(f.symbol, f.severity): f for f in found}
    assert set(by) == {("BBB", "hold"), ("*", "warn")}                     # AAA matched; BBB 10% off; FUND unchecked
    assert by[("BBB", "hold")].evidence["other"] == "alpaca"
    assert by[("*", "warn")].evidence["unchecked"] == ["FUND"]
    text = json.dumps([f.message for f in found] + [f.evidence for f in found])
    assert ALPACA_ID not in text and ALPACA_SECRET not in text


def test_alpaca_is_the_second_source_without_a_tiingo_token(store, cfg):
    cfg.tiingo_token = None
    cfg.apca_key_id, cfg.apca_secret = ALPACA_ID, ALPACA_SECRET
    _held(store, "AAA", close=100.0, source="yfinance")
    seen = []
    assert _prices2(store, cfg, fetch=_refusing_tiingo({"AAA": 100.0}, seen)) == []
    assert all("api.tiingo.com" not in u for u, _ in seen)


def test_alpaca_answers_when_tiingo_has_no_close_yet(store, cfg):
    cfg.apca_key_id, cfg.apca_secret = ALPACA_ID, ALPACA_SECRET
    _held(store, "AAA", close=100.0, source="yfinance")

    def fetch(url, headers=None):
        return b"[]" if "api.tiingo.com" in url else _alpaca_bars({"AAA": 108.0})

    [h] = _prices2(store, cfg, fetch=fetch)
    assert (h.severity, h.evidence["other"]) == ("hold", "alpaca")


def test_tiingo_without_the_close_and_no_alpaca_is_in_the_warning(store, cfg):
    _held(store, "AAA", close=100.0, source="yfinance")
    _held(store, "BBB", close=100.0, source="yfinance")
    seen = []

    def fetch(url, headers=None):
        seen.append(url)
        return b"[]"

    w = _unchecked_warning(_prices2(store, cfg, fetch=fetch))
    assert len(seen) == 2                                                    # an empty answer: the next is still asked
    assert w.evidence["unchecked"] == ["AAA", "BBB"] and f"no close for {DAY}" in w.evidence["why"]["AAA"]


def test_tiingo_500_everywhere_and_alpaca_failing_is_one_warning(store, cfg):
    cfg.apca_key_id, cfg.apca_secret = ALPACA_ID, ALPACA_SECRET
    for s in ("AAA", "BBB", "CCC"):
        _held(store, s, close=100.0, source="yfinance")
    seen = []

    def fetch(url, headers=None):
        seen.append(url)
        raise HttpError(500 if "api.tiingo.com" in url else 503, url)

    w = _unchecked_warning(_prices2(store, cfg, fetch=fetch))
    assert len([u for u in seen if "api.tiingo.com" in u]) == 3              # a 500 is per symbol: the next is asked
    assert w.evidence["unchecked"] == ["AAA", "BBB", "CCC"]
    assert w.evidence["reason"] == "tiingo 500, alpaca 503: 3"


@pytest.mark.parametrize("status", [401, 403])
def test_tiingo_refusing_the_key_stops_asking_and_warns_once(store, cfg, status):
    for s in ("AAA", "BBB"):
        _held(store, s, close=100.0, source="yfinance")
    seen = []

    def fetch(url, headers=None):
        seen.append(url)
        raise HttpError(status, url)

    [w] = _prices2(store, cfg, fetch=fetch)
    assert len(seen) == 1 and w.symbol == "*" and w.evidence["unchecked"] == ["AAA", "BBB"]
    assert w.evidence["causes"] == {f"tiingo {status}, no alpaca keys": 2}


def test_the_warning_lists_only_the_closes_not_answered(store, cfg):
    cfg.apca_key_id, cfg.apca_secret = ALPACA_ID, ALPACA_SECRET
    _held(store, "TII", close=100.0, source="tiingo")                       # Yahoo matches
    _held(store, "YHO", close=100.0, source="tiingo")                       # Yahoo is down for it
    _held(store, "AAA", close=100.0, source="yfinance")                     # Alpaca matches after Tiingo's 429
    _held(store, "BBB", close=100.0, source="yfinance")                     # Alpaca has no close for it
    yahoo = FakeOutside({"TII": Q(100.0, DAY), "YHO": RuntimeError("down")})
    w = _unchecked_warning(_prices2(store, cfg, yahoo, _refusing_tiingo({"AAA": 100.0})))
    assert w.evidence["unchecked"] == ["BBB", "YHO"]
    assert w.evidence["causes"] == {"tiingo 429, alpaca no close": 1, "yahoo error": 1}


def test_every_close_compared_is_no_warning_and_clears_the_last(store, cfg):
    _held(store, "AAA", close=100.0, source="yfinance")
    found = _prices2(store, cfg, fetch=_refusing_tiingo())
    store.check_record("prices2", found, "2026-10-28T20:00:00Z")
    assert [r["symbol"] for r in store.check_open_findings("prices2")] == ["*"]
    assert _prices2(store, cfg, fetch=_tiingo(100.0)) == []
    store.check_record("prices2", [], "2026-10-29T12:00:00Z")
    assert store.check_open_findings("prices2") == []


def test_second_source_is_never_the_closes_own(store, cfg):
    cfg.apca_key_id, cfg.apca_secret = ALPACA_ID, ALPACA_SECRET
    _held(store, "TII", close=100.0, source="tiingo")
    _held(store, "YFI", close=100.0, source="yfinance")
    _held(store, "ALP", close=100.0, source="alpaca")
    yahoo = FakeOutside({"TII": Q(101.0, DAY), "ALP": Q(101.0, DAY), "YFI": Q(100.0, DAY)})
    seen = []
    found = _prices2(store, cfg, yahoo, _refusing_tiingo({"YFI": 101.0, "ALP": 100.0, "TII": 100.0}, seen))
    assert {a[1] for a in yahoo.asked} == {"TII", "ALP"}                    # never Yahoo for Yahoo's own close
    asked_alpaca = [u.split("symbols=")[1].split("&")[0] for u, _ in seen if "data.alpaca.markets" in u]
    assert asked_alpaca == ["YFI"]                                           # never Alpaca for Alpaca's own close
    assert all("TII" not in u for u, _ in seen)                              # never Tiingo for Tiingo's own close
    assert {f.symbol for f in found} == {"TII", "YFI", "ALP"}
    for f in found:
        assert f.evidence["other"] != f.evidence["source"]


# ---- figures -----------------------------------------------------------------------------------------

def test_figure_null_here_but_present_outside_warns(store, cfg):
    _held(store)
    _valuation(store, eps_ttm=None, market_cap=1000.0)
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(trailing_eps=2.0, market_cap=1000.0, revenue=None, free_cash_flow=None)}))
    [w] = found
    assert (w.check_name, w.symbol, w.field, w.date_from, w.severity) == ("figures", "AAA", "eps_ttm", DAY, "warn")


def test_figure_15pct_apart_warns_40pct_holds_on_that_field(store, cfg):
    _held(store)
    _valuation(store, market_cap=1000.0, revenue_ttm=1000.0, eps_ttm=1.0, fcf_ttm=1000.0)
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(trailing_eps=1.0, market_cap=1000 / 0.8, revenue=1000 / 0.5,
                                                          free_cash_flow=1000.0)}))
    by = {f.field: f for f in found}
    assert set(by) == {"market_cap", "revenue_ttm", "ps"}      # ps is held with the revenue it is built on
    assert by["market_cap"].severity == "warn"           # ours is 20% below Yahoo's
    assert by["revenue_ttm"].severity == "hold"          # 50% below
    assert by["revenue_ttm"].evidence["ours"] == 1000.0 and by["revenue_ttm"].evidence["theirs"] == 2000.0


def test_yahoos_levered_free_cash_flow_is_not_compared(store, cfg):
    # info's freeCashflow is a levered figure (after interest), not operating cash flow less capital spending: comparing
    # it with ours put every large company 70-1900% apart.
    _held(store)
    _valuation(store, fcf_ttm=1.0, p_fcf=50.0)
    assert _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, 1000.0)})) == []


CQ = outside.CashFlowQuarter
FOUR = ("2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30")


def _quarters(ocf=(40.0, 30.0, 20.0, 10.0), ppe=(-5.0, -5.0, -5.0, -5.0), capex=None, ends=FOUR):
    capex = capex or (None,) * 4
    return tuple(CQ(e, o, p, c) for e, o, p, c in zip(ends, ocf, ppe, capex))


def test_free_cash_flow_is_yahoos_four_quarters_ending_on_our_period(store, cfg):
    _held(store)
    _valuation(store, fcf_ttm=80.0, p_fcf=20.0, ttm_period_end="2026-06-30")        # 100 of cash flow less 20 of PPE
    assert _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, -3.0, _quarters())})) == []
    _valuation(store, fcf_ttm=200.0, p_fcf=8.0, ttm_period_end="2026-06-30")
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, -3.0, _quarters())}))
    by = {f.field: f for f in found}
    assert set(by) == {"fcf_ttm", "p_fcf"} and {f.severity for f in found} == {"hold"}   # the same definition: may hold
    ev = by["fcf_ttm"].evidence
    assert (ev["ours"], ev["theirs"], ev["capex_line"], ev["quarters"]) == (200.0, 80.0, "Purchase Of PPE", list(FOUR))
    assert "built on fcf_ttm" in by["p_fcf"].message
    assert "four quarters to 2026-06-30" in by["fcf_ttm"].message


def test_a_quarter_label_a_few_days_off_our_period_end_still_matches(store, cfg):
    _held(store)
    _valuation(store, fcf_ttm=80.0, ttm_period_end="2026-06-26")         # a 52-53 week year: SEC's end is a Sunday
    assert _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, None, _quarters())})) == []


def test_capital_expenditure_without_ppe_purchases_only_warns(store, cfg):
    # Yahoo's Capital Expenditure can hold more than purchases of property and equipment (equipment leased to others,
    # intangibles): a definition difference, never a hold.
    _held(store)
    _valuation(store, fcf_ttm=80.0, p_fcf=20.0)
    q = _quarters(ppe=(None,) * 4, capex=(-15.0,) * 4)                  # Yahoo: 100 - 60 = 40
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, None, q)}))
    assert (f.field, f.severity, f.evidence["capex_line"]) == ("fcf_ttm", "warn", "Capital Expenditure")
    assert "capital expenditure" in f.message


def test_quarters_that_do_not_reach_our_period_end_are_not_compared(store, cfg):
    _held(store)
    _valuation(store, fcf_ttm=80.0, ttm_period_end="2026-09-30")
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, None, _quarters())}))
    assert (f.field, f.severity) == ("fcf_ttm", "info")
    assert f.message == "not compared: Yahoo's newest quarter ends 2026-06-30, ours 2026-09-30"


def test_fcf_not_compared_clears_an_old_warning_but_keeps_a_hold(store, cfg):
    _held(store)
    _valuation(store, fcf_ttm=80.0, p_fcf=20.0, ttm_period_end="2026-09-30")
    old = [check.Finding("figures", "AAA", "fcf_ttm", DAY, None, "warn", "306% from Yahoo's levered figure", {})]
    store.check_record("figures", old, "2026-10-28T20:00:00Z")
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, None, _quarters())}))
    assert f.severity == "info"                          # the warning came from quarters that are not ours: it goes
    held = [check.Finding("figures", "AAA", "fcf_ttm", DAY, None, "hold", "far apart", {}),
            check.Finding("figures", "AAA", "p_fcf", DAY, None, "hold", "built on fcf_ttm", {})]
    store.check_record("figures", held, "2026-10-28T21:00:00Z")
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, None, _quarters())}))
    assert {(f.field, f.severity) for f in found} == {("fcf_ttm", "hold"), ("p_fcf", "hold")}


@pytest.mark.parametrize("q", [
    _quarters(ocf=(40.0, None, 20.0, 10.0)),                                    # a quarter Yahoo leaves blank
    _quarters(ends=("2026-06-30", "2026-03-31", "2025-12-31")[:3] + ("2025-03-31",)),   # a quarter missing between
    _quarters()[:3],                                                            # only three quarters
])
def test_four_quarters_not_all_there_are_not_compared(store, cfg, q):
    _held(store)
    _valuation(store, fcf_ttm=80.0)
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, None, None, None, q)}))
    assert (f.field, f.severity) == ("fcf_ttm", "info") and f.message.startswith("not compared: ")


def test_tiny_eps_only_warns(store, cfg):
    _held(store)
    _valuation(store, eps_ttm=0.05, pe=2000.0)
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": F(0.20, None, None, None)}))      # 75% apart, but cents
    assert (f.field, f.severity) == ("eps_ttm", "warn")
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(2.0, None, None, None)}))     # a real EPS: holds
    assert {(f.field, f.severity) for f in found} == {("eps_ttm", "hold"), ("pe", "hold")}


def test_a_figures_hold_holds_the_ratios_built_on_it(store, cfg):
    _held(store)
    _valuation(store, eps_ttm=2.0, pe=50.0, market_cap=1000.0, ps=5.0, p_fcf=20.0, revenue_ttm=200.0)
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(5.0, 1000.0, None, None)}))
    by = {f.field: f for f in found}
    assert set(by) == {"eps_ttm", "pe"} and by["pe"].severity == "hold" and "built on eps_ttm" in by["pe"].message
    assert (by["pe"].date_from, by["pe"].evidence) == (by["eps_ttm"].date_from, by["eps_ttm"].evidence)
    store.check_record("figures", found, "2026-10-29T12:00:00Z")
    r = store.query("SELECT eps_ttm, pe, market_cap, ps FROM valuation_latest WHERE symbol = 'AAA'")[0]
    assert (r["eps_ttm"], r["pe"]) == (None, None) and (r["market_cap"], r["ps"]) == (1000.0, 5.0)
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(2.0, 100.0, None, None)}))     # market_cap 10x off
    assert {f.field for f in found} == {"market_cap", "shares", "ps", "p_fcf"}


def test_a_market_cap_hold_blanks_the_shares_it_is_built_on(store, cfg):
    _held(store)
    _valuation(store, eps_ttm=2.0, market_cap=1000.0, shares=10.0, ps=5.0, revenue_ttm=200.0)
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(2.0, 100.0, None, None)}))     # market_cap 10x off
    store.check_record("figures", found, "2026-10-29T12:00:00Z")
    r = store.query("SELECT shares, market_cap, ps, eps_ttm FROM valuation_latest WHERE symbol = 'AAA'")[0]
    assert (r["shares"], r["market_cap"], r["ps"]) == (None, None, None) and r["eps_ttm"] == 2.0
    [held_shares] = [f for f in found if f.field == "shares"]
    assert held_shares.message.startswith("behind market_cap: ")


def test_a_zero_figure_outside_is_not_compared_and_says_so(store, cfg):
    _held(store)
    _valuation(store, market_cap=1000.0)
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, 0.0, None, None)}))
    assert (f.field, f.severity) == ("market_cap", "info") and f.message.startswith("not compared")


def test_figures_inside_the_warn_band_are_fine(store, cfg):
    _held(store)
    _valuation(store, market_cap=1000.0, eps_ttm=2.0, revenue_ttm=500.0, fcf_ttm=50.0)
    assert _figures(store, cfg, FakeOutside(figs={"AAA": F(2.1, 1040.0, 505.0, 52.0)})) == []


def test_figures_map_to_their_columns(store, cfg):
    _held(store)
    _valuation(store, market_cap=100.0, eps_ttm=100.0, revenue_ttm=100.0, fcf_ttm=100.0)
    q = _quarters(ocf=(1.0, 0.0, 0.0, 0.0), ppe=(0.0,) * 4)
    found = _figures(store, cfg, FakeOutside(figs={"AAA": F(1.0, 1.0, 1.0, 1.0, q)}))
    by = {f.field: f for f in found}
    assert {"eps_ttm", "market_cap", "revenue_ttm", "fcf_ttm"} <= set(by)


def test_figures_only_for_stocks_whose_values_are_ok(store, cfg):
    _held(store, "AAA")
    _valuation(store, "AAA", status="stale", status_reason="old", market_cap=1.0)
    _held(store, "FND", asset_type="etf")
    _valuation(store, "FND", market_cap=1.0)
    out = FakeOutside(figs={"AAA": F(None, 500.0, None, None), "FND": F(None, 500.0, None, None)})
    assert _figures(store, cfg, out) == [] and out.asked == []


def test_figures_for_a_symbol_not_held_are_not_asked(store, cfg):
    store.upsert_security("ZZZ", "ZZZ", "stock")
    _valuation(store, "ZZZ", market_cap=1.0)
    out = FakeOutside()
    assert _figures(store, cfg, out) == [] and out.asked == []


@pytest.mark.parametrize("answer", [None, RuntimeError("yahoo is down")])
def test_figures_outside_failure_is_info_and_keeps_open_holds(store, cfg, answer):
    _held(store)
    _valuation(store, market_cap=100.0)
    holds = _figures(store, cfg, FakeOutside(figs={"AAA": F(None, 1000.0, None, None)}))
    assert {f.field for f in holds} == {"market_cap", "shares", "ps", "p_fcf"} and {f.severity for f in holds} == {"hold"}
    store.check_record("figures", holds, "2026-10-28T20:00:00Z")
    found = _figures(store, cfg, FakeOutside(figs={"AAA": answer}))
    assert all(h in found for h in holds) and any(f.severity == "info" for f in found)
    assert not [f for f in found if f.severity == "hold" and f not in holds]


def test_figure_error_texts_are_redacted(store, cfg):
    _held(store)
    _valuation(store, market_cap=100.0)
    [f] = _figures(store, cfg, FakeOutside(figs={"AAA": RuntimeError(f"bad Token {TOKEN} at https://user:pw@h/x")}))
    assert TOKEN not in f.message and "pw@" not in f.message


# ---- the source -----------------------------------------------------------------------------------------

def test_the_yahoo_source_has_the_two_calls():
    src = outside.YahooSource()
    assert callable(src.quote) and callable(src.figures)


def _fake_yfinance(monkeypatch, frame=None, info=None, cashflow=None):
    import logging
    import sys
    import types
    calls = []

    class Ticker:
        def __init__(self, symbol):
            calls.append(("Ticker", symbol))
            self.info = info
            self.quarterly_cashflow = cashflow

        def history(self, **kw):
            calls.append(("history", kw))
            return frame

    mod = types.ModuleType("yfinance")
    mod.Ticker = Ticker
    monkeypatch.setitem(sys.modules, "yfinance", mod)
    monkeypatch.setattr(logging.getLogger("yfinance"), "level", logging.NOTSET)
    return calls


def test_yahoo_quote_asks_for_one_day_and_reads_the_date_from_a_tz_aware_index(monkeypatch):
    import pandas as pd
    idx = pd.DatetimeIndex(["2026-10-28 00:00:00"], tz="America/New_York")
    frame = pd.DataFrame({"Close": [123.45]}, index=idx)
    calls = _fake_yfinance(monkeypatch, frame=frame)
    assert outside.YahooSource().quote("BRK.B", "2026-10-28") == Q(123.45, "2026-10-28")
    assert ("Ticker", "BRK-B") in calls
    [kw] = [c[1] for c in calls if c[0] == "history"]
    assert kw == {"start": "2026-10-28", "end": "2026-10-29", "auto_adjust": False}        # end is exclusive


def test_yahoo_quote_with_an_empty_frame_is_none(monkeypatch):
    import pandas as pd
    _fake_yfinance(monkeypatch, frame=pd.DataFrame({"Close": []}, index=pd.DatetimeIndex([], tz="America/New_York")))
    assert outside.YahooSource().quote("AAA", "2026-10-28") is None


def test_yahoo_figures_map_the_info_keys_and_drop_junk(monkeypatch):
    _fake_yfinance(monkeypatch, info={"trailingEps": 2.5, "marketCap": 1e9, "totalRevenue": "n/a", "freeCashflow": float("nan")})
    assert outside.YahooSource().figures("AAA") == F(2.5, 1e9, None, None)
    _fake_yfinance(monkeypatch, info={})
    assert outside.YahooSource().figures("AAA") is None


def test_yahoo_figures_read_the_quarterly_cash_flow_newest_first(monkeypatch):
    import pandas as pd
    cols = pd.DatetimeIndex(["2026-03-31", "2026-06-30"])
    frame = pd.DataFrame([[10.0, 12.0], [-2.0, float("nan")], [-3.0, -4.0], [8.0, 8.0]], columns=cols,
                         index=["Operating Cash Flow", "Purchase Of PPE", "Capital Expenditure", "Free Cash Flow"])
    _fake_yfinance(monkeypatch, info={"marketCap": 1e9}, cashflow=frame)
    figs = outside.YahooSource().figures("AAA")
    assert figs.quarters == (CQ("2026-06-30", 12.0, None, -4.0), CQ("2026-03-31", 10.0, -2.0, -3.0))
    _fake_yfinance(monkeypatch, info={}, cashflow=frame)                       # quarters alone are an answer
    assert outside.YahooSource().figures("AAA").quarters[0].period_end == "2026-06-30"
    _fake_yfinance(monkeypatch, info={"marketCap": 1e9}, cashflow=pd.DataFrame())
    assert outside.YahooSource().figures("AAA").quarters == ()


def test_yahoo_calls_silence_the_yfinance_logger(monkeypatch):
    import logging
    import pandas as pd
    _fake_yfinance(monkeypatch, frame=pd.DataFrame({"Close": []}, index=pd.DatetimeIndex([], tz="UTC")), info={})
    outside.YahooSource().quote("AAA", "2026-10-28")
    assert logging.getLogger("yfinance").level == logging.CRITICAL
    logging.getLogger("yfinance").setLevel(logging.NOTSET)
    outside.YahooSource().figures("AAA")
    assert logging.getLogger("yfinance").level == logging.CRITICAL


def test_run_check_builds_the_default_source_only_when_a_check_asks(store, cfg, monkeypatch):
    built = []

    class Stub:
        def quote(self, symbol, on):
            return None

        def figures(self, symbol):
            return None

    monkeypatch.setattr(outside, "default_source", lambda: built.append(1) or Stub())
    check.run_check(cfg, fetch=None, now=NOW, store=store, only=["fresh", "impossible"])
    assert built == []
    _held(store)
    check.run_check(cfg, fetch=None, now=NOW, store=store, only=["prices2"])
    assert built == [1]


def test_the_suite_never_reaches_yahoo():
    # the autouse fixture in conftest swaps default_source for a stub that knows nothing
    src = outside.default_source()
    assert src.quote("AAA", DAY) is None and src.figures("AAA") is None


# ---- benchmarks are compared too ---------------------------------------------------------------------

def test_prices2_also_compares_benchmarks(store, cfg):
    store.upsert_security("SPY", "SPY", "etf")
    store.write_prices("SPY", [PriceBar(DAY, 500.0, 500.0, 0.0, 1.0)], "tiingo")
    store.mark_benchmarks(["SPY"])
    found = _prices2(store, cfg, FakeOutside({"SPY": Q(530.0, DAY)}))
    assert [(f.symbol, f.severity) for f in found] == [("SPY", "hold")]


def test_a_benchmark_that_is_also_held_is_compared_once(store, cfg):
    _held(store, "SPY", close=500.0, asset_type="etf")
    store.mark_benchmarks(["SPY"])
    out = FakeOutside({"SPY": Q(500.0, DAY)})
    assert _prices2(store, cfg, out) == [] and out.asked == [("quote", "SPY", DAY)]


def test_a_benchmark_of_a_kind_not_covered_is_not_asked(store, cfg):
    store.upsert_security("BTC", "BTC", "crypto")
    store.write_prices("BTC", [PriceBar(DAY, 5.0, 5.0, 0.0, 1.0)], "tiingo")
    store.mark_benchmarks(["BTC"])
    out = FakeOutside()
    assert _prices2(store, cfg, out) == [] and out.asked == []


# ---- annual: the newest annual revenue, net income and operating cash flow against Yahoo's (spec f) ----------

A = outside.AnnualFigures
CIK, END = "0001045810", "2026-01-25"


def _annual_company(store, cik=CIK, symbols=("AAA",), end=END, revenue=100e9, net_income=20e9, ocf=30e9,
                    held=True, accn=None):
    for s in symbols:
        store.upsert_security(s, s, "stock")
        store.set_security_cik(s, cik, s)
    if held:
        _held(store, symbols[0])
    accn = accn or f"{cik}-26-000001"
    store.replace_line_items(cik, [
        LineItem(item, "annual", "", e, int(e[:4]), None, v, "us-gaap:X", e, a)
        for e, a, vals in ((end, accn, (revenue, net_income, ocf)), ("2025-01-26", f"{cik}-25-000001", (1, 1, 1)))
        for item, v in zip(("revenue", "net_income", "ocf"), vals) if v is not None])


def _annual(store, cfg, out, sleep=None):
    return check.CHECKS["annual"](_ctx(store, cfg, out, sleep=sleep))


def test_annual_warns_over_two_percent(store, cfg):
    _annual_company(store)
    out = FakeOutside(years={"AAA": [A(END, "USD", 103e9, 20.2e9, 28.5e9), A("2025-01-26", "USD", 1, 1, 1)]})
    found = _annual(store, cfg, out)
    assert [(f.check_name, f.symbol, f.field, f.date_from, f.date_to, f.severity) for f in found] == [
        ("annual", "AAA", "revenue", END, END, "warn"),                          # 2.9% apart
        ("annual", "AAA", "ocf", END, END, "warn")]                              # 5.3%; net income 1.0%: quiet
    rev = found[0]
    assert (rev.evidence["ours"], rev.evidence["theirs"]) == (100e9, 103e9)
    assert rev.evidence["accn"] == f"{CIK}-26-000001" and rev.evidence["yahoo_period_end"] == END
    assert rev.evidence["difference"] == pytest.approx(0.029126, abs=1e-6)
    assert "100,000,000,000" in rev.message and "103,000,000,000" in rev.message and f"{CIK}-26-000001" in rev.message
    json.dumps(rev.evidence)
    assert out.asked == [("annual", "AAA")]


def test_annual_never_holds(store, cfg):
    _annual_company(store)
    found = _annual(store, cfg, FakeOutside(years={"AAA": [A(END, "USD", 300e9, 1e9, 90e9)]}))
    assert [f.severity for f in found] == ["warn", "warn", "warn"]
    rep = check.run_check(cfg, now=NOW, store=store, only=["annual"], fetch=None,
                          outside=FakeOutside(years={"AAA": [A(END, "USD", 300e9, 1e9, 90e9)]}))
    assert (rep.holds, rep.warns, rep.errors) == (0, 3, [])


def test_annual_matches_within_ten_days(store, cfg):
    _annual_company(store)
    near = _annual(store, cfg, FakeOutside(years={"AAA": [A("2026-01-31", "USD", 110e9, 20e9, 30e9)]}))   # 6 days
    assert [(f.field, f.severity) for f in near] == [("revenue", "warn")]
    assert near[0].evidence["yahoo_period_end"] == "2026-01-31"
    far = _annual(store, cfg, FakeOutside(years={"AAA": [A("2026-02-05", "USD", 110e9, 20e9, 30e9),       # 11 days
                                                         A("2025-01-31", "USD", 1, 1, 1)]}))
    assert {f.severity for f in far} == {"info"} and [f.field for f in far] == ["revenue", "net_income", "ocf"]
    assert all((f.date_from, f.date_to) == (END, END) for f in far)
    assert "2026-02-05" in far[0].message


def test_annual_other_currency_is_a_note(store, cfg):
    """Review Focus 4: a foreign filer. Yahoo states a company's statements in the currency it reports in, ours are
    stored in dollars; only a dollar filing against dollar statements is compared, anything else is a note."""
    _annual_company(store)
    eur = _annual(store, cfg, FakeOutside(years={"AAA": [A(END, "EUR", 300e9, 1e9, 90e9)]}))
    assert [(f.field, f.severity) for f in eur] == [("revenue", "info"), ("net_income", "info"), ("ocf", "info")]
    assert "EUR" in eur[0].message and eur[0].evidence["yahoo_currency"] == "EUR"
    # the filing itself was in euros (converted to dollars here): a dollar figure on Yahoo is not compared either
    store.conn.execute("INSERT INTO report_facts VALUES (?, 'ifrs-full:Revenue', 'EUR', '2025-01-27', ?, 90e9, 2025, "
                       "'FY', '20-F', '2026-02-10', ?)", (CIK, END, f"{CIK}-26-000001"))
    conv = _annual(store, cfg, FakeOutside(years={"AAA": [A(END, "USD", 300e9, 1e9, 90e9)]}))
    assert {f.severity for f in conv} == {"info"} and conv[0].evidence["filing_currency"] == "EUR"
    rep = check.run_check(cfg, now=NOW, store=store, only=["annual"], fetch=None,
                          outside=FakeOutside(years={"AAA": [A(END, "EUR", 300e9, 1e9, 90e9)]}))
    assert (rep.holds, rep.warns, rep.errors) == (0, 0, [])


def test_annual_source_failure_keeps_open_findings(store, cfg):
    _annual_company(store)
    first = check.run_check(cfg, now=NOW, store=store, only=["annual"], fetch=None,
                            outside=FakeOutside(years={"AAA": [A(END, "USD", 110e9, 20e9, 30e9)]}))
    assert (first.warns, first.errors) == (1, [])
    later = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
    for answer in (RuntimeError(f"down, Token {TOKEN}"), None, []):
        rep = check.run_check(cfg, now=later, store=store, only=["annual"], fetch=None,
                              outside=FakeOutside(years={"AAA": answer}))
        assert rep.errors == []
        open_ = [tuple(r) for r in store.query("SELECT field, severity FROM check_findings WHERE check_name = "
                                               "'annual' AND cleared_at IS NULL ORDER BY severity, field")]
        assert ("revenue", "warn") in open_                                      # not asked is not cleared
        assert all(TOKEN not in r[0] for r in store.query("SELECT message FROM check_findings"))
    found = _annual(store, cfg, FakeOutside(years={"AAA": RuntimeError("down")}))
    assert [(f.field, f.severity) for f in found] == [("revenue", "warn")]       # the kept warning takes the info's key


def test_annual_only_own_names_once_per_company_with_a_pause(store, cfg):
    _annual_company(store, symbols=("CCC", "CCD"), cik="0000000004")   # two share classes, one CIK
    _annual_company(store, symbols=("BBB",), cik="0000000002")
    _annual_company(store, symbols=("ZZZ",), cik="0000000003", held=False)      # not own: never asked
    pauses = []
    years = [A(END, "USD", 110e9, 20e9, 30e9)]
    out = FakeOutside(years={"CCC": years, "BBB": years})
    found = _annual(store, cfg, out, sleep=pauses.append)
    assert sorted(out.asked) == [("annual", "BBB"), ("annual", "CCC")] and len(pauses) == 1
    assert sorted(f.symbol for f in found) == ["BBB", "CCC", "CCD"]


def test_annual_with_no_statements_is_not_asked(store, cfg):
    _held(store, "AAA")
    out = FakeOutside()
    assert _annual(store, cfg, out) == [] and out.asked == []


def test_yahoo_annual_reads_the_statements_and_currency(monkeypatch):
    import pandas as pd
    cols = pd.DatetimeIndex(["2025-01-31", "2026-01-31"])
    income = pd.DataFrame([[90.0, 100.0], [9.0, float("nan")]], columns=cols, index=["Total Revenue", "Net Income"])
    cash = pd.DataFrame([[12.0, 13.0]], columns=cols, index=["Operating Cash Flow"])
    calls = _fake_yfinance(monkeypatch, info={"financialCurrency": "TWD"})
    import sys
    sys.modules["yfinance"].Ticker.income_stmt = income
    sys.modules["yfinance"].Ticker.cashflow = cash
    assert outside.YahooSource().annual("BRK.B") == [A("2026-01-31", "TWD", 100.0, None, 13.0),
                                                     A("2025-01-31", "TWD", 90.0, 9.0, 12.0)]
    assert ("Ticker", "BRK-B") in calls
    _fake_yfinance(monkeypatch, info=None)                                    # no statements: an empty answer
    sys.modules["yfinance"].Ticker.income_stmt = pd.DataFrame()
    sys.modules["yfinance"].Ticker.cashflow = None
    assert outside.YahooSource().annual("AAA") == []


def test_the_lazy_source_passes_annual_through(monkeypatch):
    class Stub:
        def annual(self, symbol):
            return [symbol]

    monkeypatch.setattr(outside, "default_source", lambda: Stub())
    assert check._LazyOutside().annual("AAA") == ["AAA"]

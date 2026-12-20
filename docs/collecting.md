# Collecting: connections, prices, economic data, funds, earnings, news

Read this before changing a collector, a connection or which symbols are collected, and before reading `prices` or
any table a collector fills. SEC filings and a company's own reports are in [filings.md](filings.md), the S&P 500's
long history in [market-history.md](market-history.md), setting a connection up in [connections.md](connections.md).
Paths are under `src/financial_data_collector/`.

## Connections (`connections/`)

names.py (labels, kinds, external keys), keys.py (key store / .env), snaptrade.py + simplefin.py (read-only
fetchers -> models), service.py (connect / disconnect / run), redact.py

## Which symbols: `universe.py` and `sectors.py`

- `universe.py`: which symbols the collectors work on: what was ever held plus the watchlist plus the investing
  folder's names (`read_investing_tickers`: `theses/` and `watchlist/` frontmatter, `basket.txt`, scan names seen
  twice in `data/scan-history.json`, every ticker of `journal/picks.jsonl`, and every file of `research/notebook/`:
  `_notebook_tickers`, the file's stem is the ticker (`BRK.B.json`), a file that is not valid JSON still names its
  ticker, a stem that is no ticker (`symbols.ticker_stem`: upper case only) is left out), `build_universe` /
  `universe_symbols`
- `sectors.py`: SECTORS (the eleven sector names), DEFAULT_SECTOR_ETFS (the fund that stands for each; config
  `[benchmarks]` builds on them), and `assign_sectors` (a company's sector: the sibling classifications feed, else
  its SEC SIC code through `seeds/sic_sector.csv`; an unreadable feed keeps the sectors it gave)

## `collectors/`

- prices.py (Tiingo, then yfinance, then, for a fund Tiingo left behind the last session, Yahoo for its missing NAV
  days (Tiingo publishes a fund's NAV hours after Yahoo; `nav_filled`), and Alpaca's as-traded bars for any
  exchange-traded symbol still without the last completed session's final close (`last_session`, `_fill_and_mark`:
  only the missing days, a Tiingo / yfinance row never replaced, source `alpaca`, no dividend or split on such a row
  until Tiingo's trailing refresh rewrites it); Tiingo is not asked again after its first 429 in a run; `summarize`
  words the step: every switch named (yfinance after Tiingo's limit, the symbols Alpaca filled), `warning` when a
  symbol still lacks the last session's close (a fund before 21:00 New York on its own day is
  `waiting on a fund's NAV`, not a warning) or a provider failed for one, `error` only when every symbol failed;
  `seeds/dividend_fixes.csv`, dividends a provider's row is known to lack, put back each run on a row that has none
  (`apply_dividend_fixes`))
- macro.py (FRED: CPI, core CPI, the Fed range, 10-year, unemployment; needs FRED_API_KEY)
- sec_cik.py (SEC's company ticker map, and its fund ticker list `company_tickers_mf.json`)
- sec_facts.py (EDGAR company facts; a symbol of unknown type with no CIK that is on SEC's fund list is typed `etf`,
  or `mutual_fund` when five letters ending in X; a filer of SEC's company map that gives no company facts (404) or
  no operating facts is typed `etf`, unless its description names a depositary receipt
  (`names_a_depositary_receipt`: ADR, ADS, American Depositary, Depositary Shares/Receipts, New York (Registry)
  Shares), which is a `foreign_filer`: a foreign company's share, never a fund. A type in `FUND_TYPES` is never
  fetched again, so migration 0059 put back to `unknown` every `etf` with a CIK of its own and no benchmark mark,
  for the next SEC step to classify again)
- yahoo.py (the `YahooClient` seam over yfinance, `default_client()`)
- funds.py (daily fund snapshots: P/E, yield, expense ratio; a `[fund_proxies]` ETF stands in when a fund has none)
- earnings.py (report dates from SEC 8-K item 2.02, EPS and surprise from Yahoo, merged by plain rules; daily EPS
  estimate snapshots)

## Tables and views

- `prices` (symbol, date, close, adj_close, dividend, split_factor, source, final, fetched_at): a Tiingo `close` and
  `dividend` are as traded that day; a yfinance one is split-adjusted as of its `fetched_at`
  (`history(auto_adjust=False)`), so a row fetched after a split already carries it.
  - No stored row is rewritten: every reader in `derive/` and `export/` passes a symbol's bars through
    `derive/adjust.traded_closes` once, first (`traded_closes(store.final_bars(s), store.splits_of(s))`,
    `store.prices_series` likewise, `store.bars_by_symbol`, all with `source` and `fetched_at`), which puts a
    yfinance bar back on its traded basis (close and dividend times every later split dated on or before its fetch
    day, the New York calendar day of `fetched_at`; no fetch time = before every split).
  - `Store.splits_of` reads the splits from every stored bar, final or not: on a daytime sync on an ex-date the days
    before it come back split-adjusted and final while the split's own bar is not, so a final-only reader must not
    take its splits from its own bars.
  - So `adjusted_closes`, the 52-week range, the reactions, the averages, the relative moves, valuation, the replay,
    the scoreboard, the outcomes, the checkpoints, the workbook and the cockpit's files take a split out once
    (`tests/test_split_once.py` holds the rule in the source).
  - The checker's `impossible` check reads them on the traded basis too, through its own copy of the rule
    (`check/basis.py`); its other checks never compare closes across days (`prices2` compares the newest stored
    close with another provider's as it is).
  - Raw SQL over `prices` (the MCP server's `query`) sees the stored closes as they are: a yfinance close there is
    on its fetch-time basis, while every derived table and view is on the traded basis.
- `macro_observations` (series_id, obs_date, value, fetched_at; FRED's own units; series `CPIAUCSL`, `CPILFESL`,
  `DFEDTARL`, `DFEDTARU`, `DGS10`, `UNRATE` from the `macro` step, three years back at first, and the exchange rates
  of `derive/currency.FX` (`DEXDNUS`, `DEXUSEU`, `DEXUSUK`, `DEXJPUS`, `DEXSZUS`, for `peer_comparison`) from the
  same step, each from 1 January eight years back at first, then a month before its newest, and `GS10`, `TB3MS`,
  `T10Y3M`, `USREC` from the `market` step, each from its own first month; a revision overwrites the row, "." values
  are not stored; Claude OS reads it, so keep the names)
- `fund_snapshots` (symbol, date, trailing_pe, forward_pe, dividend_yield, expense_ratio, source, fetched_at; one
  row per fund per New York day from Yahoo, history starting the day the `funds` step first ran; `source` is
  `yfinance` or `proxy: X via yfinance` when an ETF named in `[fund_proxies]` supplied the P/E and yield; yields and
  expense ratios are fractions, 0.0121 = 1.21%; a re-run the same day changes nothing)
- `earnings_events` (symbol, report_date, time_of_day `before_open|during|after_close` in New York time or NULL when
  only the day is known, accession, eps_expected, eps_reported, surprise_pct in percent as Yahoo gives it (6.74 =
  +6.74%), date_source `sec|yahoo`, time_source, eps_source; one row per report: the day is the filing date of the
  8-K with item 2.02 when SEC lists one (its accession kept), else Yahoo's; EPS from Yahoo; an 8-K up to
  `MATCH_DAYS` (6) calendar days after Yahoo's day is the same report; old events are kept when SEC's and Yahoo's
  lists have moved past them, except a Yahoo-dated one with no reported EPS that Yahoo's non-empty list no longer
  shows, older than MATCH_DAYS: Yahoo moved it)
- `estimate_snapshots` (symbol, date, period `0q|+1q|0y|+1y`, eps_avg, eps_low, eps_high, analysts, source,
  fetched_at; Yahoo's EPS estimates once per company per New York day, history starting the day the `earnings` step
  first ran)
- `current_reports` (accession, cik, form `8-K|8-K/A`, filed, items as SEC writes them, "2.02,9.01"; every 8-K SEC's
  submissions list shows for a company, stored by the `earnings` step from the answer it already gets; kept as first
  stored, never rewritten)
- `news_headlines` (symbol, date, title, outlet, url, published, feed_as_of, first_seen; the sibling
  `data/news.json` feed's headlines, kept by the `ingest` step; the url only when a plain https link; never article
  text or tags; inputs for drop causes)
- `daily_bars` (table, the `bars` step, migration 0035): symbol, date, open, high, low, close, volume, vwap, trades,
  source, final, fetched_at: Alpaca's daily OHLCV, split-adjusted (a split restates the whole history), dated in New
  York, `final` = 0 for a bar fetched before its session's close; chart data for readers. `prices` stays the closes
  every derivation reads: only `derive/levels.py` reads `daily_bars`, for the chart levels (final bars only,
  `Store.daily_bars_final`)
- `news_wire` (id, created_at, updated_at, headline, summary, source, url (https only, else ""), symbols (JSON
  list), author; Alpaca's news API (Benzinga) by `fdc news`: the whole feed since the cursor (newest created_at
  minus 5 min; two days back on the first run), capped at 20 pages of 50, then the held symbols' stories alone;
  upserted by id (a revision replaces the row); kept 14 days; never interpreted here: Claude OS sorts stories into
  topics)
- `intraday_quotes` (symbol, at = the latest trade (UTC), day = the daily bar's date, last, prev_close, change_pct a
  fraction; the held symbols plus SPY and QQQ, one row per trade time; kept 3 days). Claude OS reads both, so keep
  the names. Task "FinancialDataCollector News" (`scripts/schedule_news.ps1`): every 15 minutes, 06:00 to 20:30;
  step `news` in `sync_runs`; keys `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY` in `.env`, else the poll is skipped

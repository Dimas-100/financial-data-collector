# financial-data-collector

A free, local SQLite warehouse for your brokerage positions. One command collects what you hold
each day, what it is worth, every transaction, daily prices, and the full as-reported financial
statements of every company you own, so you can analyze it with SQL, pandas, or Claude.

- **Free.** SQLite (in Python), SEC EDGAR (no key), yfinance (no key) or Tiingo (free key).
- **Local.** One file, `data/warehouse.db`. Your positions never leave your machine; the only
  outbound calls are price and filing lookups for your symbols (and SEC sees the contact line you set).
- **Yours.** Drop a Fidelity "Portfolio Positions" export in `inbox/` and run `fdc sync`.
- **History that accumulates.** Positions are stored per day; SEC facts keep every filing's value, so
  you can see what a company reported at the time and how it was restated.
- **Claude-ready.** A read-only MCP server lets Claude Desktop query the database directly.

## Quick start

```bash
git clone https://github.com/Dimas-100/financial-data-collector.git
cd financial-data-collector
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
fdc init
```

Then:

1. Open `.env` and set `SEC_USER_AGENT=Your Name you@example.com` (SEC requires it). Optionally
   add a free Tiingo token; without one, prices come from yfinance.
   Economic numbers: get a free key at fred.stlouisfed.org (My Account, API Keys), put
   `FRED_API_KEY=` in `.env`. Without it the `macro` step is skipped, and so are the rates of the `market` step.
2. Connect a brokerage (`fdc connect snaptrade`) or a bank (`fdc connect simplefin`) with your own key:
   see [docs/connections.md](docs/connections.md). Or, on fidelity.com: Accounts, Positions, Download, and
   save the CSV into `inbox/`. Optional: Accounts, Activity and Orders, Download, for transaction history;
   if that file has no `Account` column, import it explicitly:
   `fdc import path\to\History.csv --account "My Brokerage"`.
3. Run `fdc sync`. The first run pulls five years of prices and every SEC filing for your companies, and the
   S&P 500's closes since 1927 (see "Market history"). Later runs are incremental. Run it whenever you like, or schedule it.

```bash
fdc status                                            # last run per step, staleness, row counts
fdc query "select * from portfolio_daily order by 1 desc limit 10"
fdc query --csv "select * from financials_annual where symbol='AAPL'" > aapl.csv
```

## Watch it run

```bash
fdc console            # a live screen: what runs, where its data comes from, when it ran
fdc console --once     # the same, printed once (what a pipe or a log gets)
```

`scripts\open_console.ps1` opens the live screen in a window of its own and returns at once, so a shortcut,
another program or an assistant can launch it for you.

Three tabs: **Overview** (each step's last result, how stale it is, what is running right now, and the
scheduled task's triggers, last and next run on Windows), **Sources** (the inbox, the broker export folder, each
connection, the price provider, SEC EDGAR, the watchlist, the research tickers folder and the cockpit feed
files, each with its state and last activity) and **Runs** (the last seven days of runs with who started
each, how long it took and each step's message). Every tab is a table with a detail strip under it: `up` and
`down` move the highlight and the strip shows the whole row, so long messages and full paths live there. The
band at the top is green when idle, cyan while a sync runs, yellow when your own run is queued and red when a
run did not finish, and it names the next scheduled run. Keys: `1` `2` `3` or `left` `right` switch tabs,
`tab` moves between a table and its strip, `r` runs the whole sync, `s` runs the step under the cursor,
`?` shows every key, `ctrl+p` opens the command palette, `q` quits. A run started from the console carries
on after you quit and is logged like any other. While a sync is alive, the keys wait; a sync started elsewhere
waits its turn too. Older history: `fdc query "select * from sync_runs order by id desc"`.

## What gets stored

| Table / view | What it holds |
|---|---|
| `position_snapshots`, `cash_balances` | one row per day, account and symbol; cash separately |
| `transactions` | buys, sells, dividends, reinvestments, contributions, withdrawals, fees; de-duplicated across re-imports |
| `prices` | daily close, adjusted close, dividends and splits per symbol, for what you hold, your watchlist and the benchmarks (see "Benchmarks") |
| `macro_observations` | FRED economic numbers in FRED's own units: `CPIAUCSL`, `CPILFESL` (inflation indexes), `DFEDTARL`, `DFEDTARU` (the Fed's target range), `DGS10` (10-year yield), `UNRATE`, the exchange rates a rival's figures are turned with (`DEXDNUS`, `DEXJPUS`, `DEXSZUS`: units per dollar; `DEXUSEU`, `DEXUSUK`: dollars per unit), and the `market` step's long series `GS10`, `TB3MS`, `T10Y3M`, `USREC` from each one's first month; one row per series and date, a revision overwrites its row |
| `fund_snapshots` | for each fund (ETF, mutual fund) one row per day: trailing and forward P/E, dividend yield, expense ratio (yields and expense ratios as fractions: 0.0121 is 1.21%) and where they came from (`yfinance`, or `proxy: SPY via yfinance` when a fund Yahoo has no P/E or yield for borrows an ETF's; set `[fund_proxies]` in `config.toml`). A yield or expense ratio out of range, or whose two Yahoo readings are 10 times or more apart (a unit Yahoo changed), is left empty and the step says so. History starts the day the `funds` step first runs; Yahoo keeps none |
| `earnings_events` | each company's earnings reports: the day (from SEC's 8-K with item 2.02, "Results of Operations", when SEC lists one; else Yahoo's), when in the day (`before_open`, `during`, `after_close`, New York time, when Yahoo knows it), EPS expected and reported and the surprise in percent (from Yahoo), and which source gave each part. An 8-K filed on Yahoo's day or up to six calendar days later (`MATCH_DAYS` in `collectors/earnings.py`: four business days is legal) is the same report. Reports that SEC's and Yahoo's lists no longer show stay as stored, except a Yahoo date with no reported EPS that Yahoo no longer lists (it moved the report) once no 8-K can still come for it. Without `SEC_USER_AGENT` the days are Yahoo's |
| `estimate_snapshots` | Yahoo's EPS estimates for this quarter, next quarter, this year and next year (`0q`, `+1q`, `0y`, `+1y`: average, low, high, number of analysts), one row per company, day and period. History starts the day the `earnings` step first runs |
| `current_reports` | every 8-K and 8-K/A SEC's submissions list shows for a company: accession, form, filing date and item numbers as SEC writes them (`2.02,9.01`). Kept as first stored. A sync also keeps each company's 8-Ks (from the answer the `earnings` step already gets) and the news feed's headlines, for drop causes |
| `news_headlines` | the sibling news feed's (`<investing content_dir>/data/news.json`) headlines by symbol: date, headline, outlet, publish time and a link when it is a plain https one; never the article text or tags. Kept by the `ingest` step as first seen; no feed is nothing |
| `sec_facts` | every XBRL fact each held company ever filed (all forms, all periods) |
| `report_facts`, `report_documents` | figures read from a company's own reports where SEC's tagged facts fall short (Berkshire, AstraZeneca, ASML, and NVIDIA's annual capex), in the currency they were reported in, and which reports were read |
| `financial_line_items` | those facts shaped into income statement, balance sheet and cash-flow line items, annual and quarterly |
| `financials_annual`, `financials_quarterly` | one wide row per company per period, with margins and free cash flow |
| `statement_lines` (view) | the headline statement lines by symbol, one row per line and period, annual and quarterly: revenue, operating income, operating expenses, operating cash flow, capital spending, cash and long-term debt as stored (`computed` 0, each with the filing in force for it), plus free cash flow (`fcf` = `ocf` - `capex`) and `revenue_less_opex` (revenue minus operating expenses) wherever both inputs exist for the period (`computed` 1). Each row names the XBRL `concept` it was read from (a computed row: the one subtracted; read it before treating `revenue_less_opex` as one series, since operating expenses are `OperatingExpenses` or `CostsAndExpenses` by period) and is `derived` 1 when the quarter was differenced from year-to-date or full-year facts. Where the checker holds a figure back (since 0057, as in `company_lines`), `value` is NULL with `hold_id` and `hold_message`; a computed row is held when either part is. For a reader that draws them |
| `company_lines`, `open_holds`, `warehouse_freshness` (views) | every SEC line item by symbol with the filing it came from (`accn`, `filed`, `first_filed`), its XBRL `concept`, its `currency` (the currency the filing reported in: `USD`, or e.g. ASML's `EUR`, in which case `value` is still dollars, converted by the collector at FRED's rate) and, where the checker holds the figure back, a NULL `value` with the hold's id and message; every open hold; and the finish time of the last good sync step (`last_ok_sync`) and of the last good `sec` step, the one that shapes the statements (`last_ok_statements`). Since migration 0058 both statement views end with `split_factor` and `value_split_adjusted`: `value` stays as filed, so a share count or EPS last filed before a split is on the old basis; `value_split_adjusted` puts it on today's (a share count times the splits since its filing, a figure a share divided by them; anything else unchanged; NULL when held) |
| `share_splits` (view) | the share splits each company's own filings show: the same period's weighted average share count, filed before and after a split, differs by its ratio. One row per split: its ratio, the newest filing still on the old basis and the earliest on the new, how many periods show it, and one example as filed |
| `positions_latest`, `holdings_history`, `account_values_daily`, `portfolio_daily` | the shapes most questions start from |
| `financials_ttm`, `valuation_daily`, `valuation_latest` | trailing-twelve-month statements and daily P/E, P/S, P/FCF, market cap and yield, using only filings available on each date |
| `holdings_daily`, `cash_daily`, `portfolio_daily_full` | the portfolio replayed from your first transaction, re-anchored on every real snapshot (`basis` tells you which) |
| `lots`, `realized_gains`, `reconciliation` | FIFO cost-basis lots, gains per sale, and dates where the replay disagrees with a snapshot (splits, missing rows) |
| `unexplained_daily` | each day's change in an account that no transaction explains, such as a deposit the balance shows before the activity feed posts it: money moved, not growth |
| `check_runs`, `check_findings`, `open_findings` (view) | the checker's runs and what it found; open `hold` findings blank the matching fields of `valuation_latest`, and a statement hold blanks one figure of `company_lines` and `statement_lines` (see "Checker"); `open_findings` is every finding not cleared, holds, warnings and notes |
| `valuation_scores`, `valuation_scores_raw` | the valuation engine's scores: one row per symbol and metric at the symbol's newest final close, with its status, what it was built from (`inputs`, `sources`) and when the checker covered the data (`checked_at`); read the view, which also applies holds opened since (see "Valuation engine") |
| `price_moves` | drops of a final close in the last year (a day down 4%, a week down 8%, or a day 2.5 of its own standard deviations below the market) with their causes, each from a sourced fact (earnings, an 8-K, the market, the sector, headlines) or "no cause found" (see "Drops and their causes") |
| `allocation_proposals`, `allocation_lines` (views over `allocation_proposals_raw`, `allocation_lines_raw`) | the weekly split's proposals, a record kept as written: how the cash waiting in one account was split across its holdings, in whole dollars, with each line's band, reasons and sources, and the week's score, verdict and the parts that moved it (see "The weekly split"); the views apply the checker's holds. Never an order |
| `holding_bands`, `allocation_targets` (views over `holding_bands_raw`, `allocation_targets_raw`) | rebuilt by each split run: one overall band per holding of the configured accounts (its reasons and the score rows that decided it; blank while a hold covers one of those), and each targets-file entry's gap and band top in dollars, worked out as the split works them out, with its `maximum` as the file states it, the `gate` that bars an entry (`exiting` for a name you have decided to sell out of; for a gated entry `not_audited`, `low_conviction`, `review_overdue`) and the `reported_after_review` date |
| `candidate_bands` (view over `candidate_bands_raw`) | rebuilt by each split run: the same overall band for every scored company that no configured account holds, with how many measures agreed (`agreed` of `counted`), both margin changes and the sector; `holding_bands` gains `agreed` and `counted` |
| `band_history` (view over `band_history_raw`) | a record, never recomputed: one row per scored symbol per score date with the band `holding_bands` (`held` 1) or `candidate_bands` (`held` 0) showed the first time that day was recorded (blank, with `hold_ids`, while a hold covered it), its reasons, how many measures agreed, and each measure's value, percentile, band and status (`measures`). Each row also keeps what its band was made under: `rules_version` (the split's rules version when the row was recorded) and the `[engine]` settings in force then (`cheap_percentile`, `premium_percentile`, `history_years`), so a band recorded before you changed a threshold can be told from one after. Added by each engine run right after a split that returned, skipped or not (the step says `; band record: A new of S`, plus `, L left out` when L bands had no scores on their date; a split that failed records nothing and the step says `; band record: not recorded (split failed)`); a row is never changed or deleted, and the history starts the day the record shipped: no earlier day is filled in |
| `sell_facts` (view over `sell_facts_raw`) | rebuilt by each split run: for each stock held in a configured account, its weight in the account, its target and maximum from the targets file and whether it is past the maximum, its band, and the share of its open lots held over a year (blank when the account has no open lot for it: unknown, not zero). Facts only: no proposal |
| `pick_outcomes`, `pick_problems` (views over `pick_outcomes_raw`, `pick_problems_raw`) | rebuilt by each engine run once `[scoreboard] benchmark` is set: every call of your picks journal (`journal/picks.jsonl` in the investing folder), add or pass, at 6 and 12 months against the benchmark on adjusted closes (dividends included), with `status` `scored`, `not_yet` or `no_prices`; and each journal line that was skipped, by number and field, never its text (see "Pick outcomes") |
| `scoreboard_daily`, `scoreboard_lines` (views over `scoreboard_daily_raw`, `scoreboard_lines_raw`) | rebuilt by each engine run once `[scoreboard]` `go_live` and `benchmark` are set: per day, the value of the brokerage's stock purchases since go-live against the same dollars in the benchmark on the same days (`picks`), the whole account against its own deposits in the benchmark (`account`), and each stock held before go-live apart, from its own dates (`legacy`), with each line's newest figures and data codes (see "The scoreboard") |
| `company_figures`, `falsifier_watch`, `reason_watch`, `watch_points`, `ledger_problems` (views over `company_figures_raw`, `falsifier_watch_raw`, `reason_watch_raw`, `watch_points_raw`, `ledger_problems_raw`) | rebuilt by each engine run from the `tracking/` folder of the investing folder: each tracked company's own reported figures (revenue lines, release metrics, guidance), one row per current row of its fact-checked ledger; each watch entry of its metric list (one metric, or a sum, remainder or share of several) with the newest value, its growth on a year or a quarter earlier or its change on a year earlier, its distance from the threshold and how many of the newest periods are past it; the same for your own "working if" bars (`reason_watch`, with your words); every measured period of each of those watches and bars, with its value on the entry's basis and whether it meets the bar, for charting (`watch_points`); and each company whose ledger could not be read, by file, line and field, never a value; a company's ledger is published only once you have made your own call on it (see "Company figures") |
| `news_log` (view over `news_log_raw`) | a record, added to by each engine run and never rewritten: the filings and headlines of the names you track (held in the brokerage, an active figures ledger, or a research status file; a name you sold out of for 90 days after you decided the exit), one row per item and name: a company's 8-Ks with their items and its own releases on a press-release wire (`primary`), and the other stories of the news wire and the headline feed (`tier1` for the outlets on `[news] tier1`, else `tier2`), each with its date, outlet, headline and address; kept after the wire's 14 days (see "The news log") |
| `checkpoints`, `checkpoint_start` (views over `checkpoints_raw`, `checkpoint_start_raw`) | a record, added to by each engine run and never rewritten or recomputed: one row per decision event of a name (`research`, `primer`, `audited`, `call`, `enrolled`, `first_fill`, `review`, `rescore`, `trim`, `exit`) with what the warehouse showed on the event's day: the close and its day, the 52-week high and low, the band and its measures from `band_history` (blank when that record has no row for the day), P/E, TTM revenue and free cash flow, your weight, target, maximum and tier, and the newest value of each figure you track. `checkpoint_start` holds the day checkpoints began; events dated before it get no row |
| `price_range_52w` (view over `price_range_52w_raw`) | rebuilt by each engine run: the 52-week high and low of every day a scored symbol has a final close, on that day's share basis, held closes left out (see "The 52-week range and earnings-day moves") |
| `earnings_reactions` (view over `earnings_events` and `earnings_reactions_raw`) | rebuilt by each engine run: every earnings report with the session that first traded on it, that close's move from the close before and the market fund's between the same two days; a move is blank only when a close is missing or held |
| `scoreboard_start` (view over `scoreboard_start_raw`) | a record, written once: the `go_live` date the scoreboard was first built with, and when; a later build with another date codes every line `go_live_moved` |
| `exposure_figures` (view over `exposure_figures_raw`) | rebuilt by every `derive`: five exposure figures for the two Fidelity accounts - the three largest holdings, the sector gap to plan, the largest stacked company, the AI-capex share and what a published crash would cost - each with the `base` it is measured on (`brokerage` or `fidelity_rolled_up`), the plan's own `line_pct` (NULL where the rulebook draws none), whether its fund look-through was complete and a `note` in words (see "Exposure figures") |
| `exposure_breakdown` (view over `exposure_breakdown_raw`) | rebuilt with `exposure_figures` from the same books: the two Fidelity accounts cut six ways for a book page - `asset` (stocks / bonds / cash), `sector` (rolled up, and the brokerage with the plan's weight as `line_pct`; its uninvested cash is a `cash` bucket with no plan line, `unclassified` only names with no sector), `country` (US / international, stock dollars only), `company` (the twelve largest, `direct` apart from through-fund dollars, a floor with its `coverage_pct`), `crash` (each published S&P 500 fall applied to the stock dollars) and `fee` (the dollar-weighted expense ratio and its yearly dollars), keyed `(dimension, base, bucket)`; no Webull dollars in any row |
| `trading_days` (view over `trading_days_raw`) | NYSE trading days by rule that also have a final price bar, with how many: the day axis a consumer should read instead of guessing one from a price file, and the answer to "is this bar the day's close?" (see "Exposure figures") |
| `market_index_closes`, `shiller_monthly` | the long market record: the S&P 500's daily close since 1927-12-30 (the price index, no dividends) and Robert Shiller's monthly file since 1871 (price, dividend, earnings, CPI, CAPE), kept by the `market` step (see "Market history") |
| `history_stats`, `history_midterm_path`, `history_drawdowns`, `history_drawdown_paths`, `history_drawdown_odds`, `history_cape_fifths`, `history_cape_returns`, `history_events`, `market_today` (views over tables of the same name with `_raw`) | rebuilt by every `derive` from that record and FRED's series: what the S&P 500 did by election-cycle year and by month, its falls of 10% or more from a record and how they ended, what followed a record close, the odds by holding period, later returns by CAPE, Fed turns, yield curve inversions and recessions, and where the index stands today; each statistic with how many cases it rests on. Data only (see "Market history") |
| `sync_runs`, `sync_status` | what ran, when, and whether it worked |

Quarterly cash-flow items are computed from year-to-date filings where companies only report
year-to-date; fourth quarters are derived from the full year. A quarterly row whose line items include
any computed value carries `has_derived_items = 1`; `financial_line_items.is_derived` says which ones.
Gross profit is computed as revenue less cost of revenue when a company files no `GrossProfit` for the period
(Lilly, Waste Management, Amazon): `is_derived` 1, its `concept` the cost line's; a filed one always stands, and
nothing is computed from a negative cost, no revenue, or two lines that cover different days. Operating income
is never computed: pretax income less `NonoperatingIncomeExpense` is not operating income at about a third of the
filers where it can be checked (their nonoperating line leaves interest out), so a company that files no operating
line (Lilly) has none. Foreign filers (20-F / 6-K, IFRS; AstraZeneca) are not shaped at all (see the valuation
foundation spec: IFRS and currency are a later spec).
Funds (ETFs, mutual funds) get positions, prices and a daily `fund_snapshots` row; they file no statements.
A broker file does not say what a symbol is, so the `sec` step types it: a symbol of unknown type that SEC's company
ticker map does not list but its fund ticker list (`company_tickers_mf.json`, cached a week) does is an `etf`, or a
`mutual_fund` when it is five letters ending in X. Most ETFs are a series of a trust and are only on the fund list.
`[classify]` in `config.toml` overrides any of this.
Stocks (and foreign filers) are asked about once a New York day for their earnings history and estimates; the
`earnings` step also records SEC's industry code in `securities.sic`. yfinance reports a failed request by logging it
and answering empty, so an error it logs while asking counts as a failed ask, asked again at the next sync; a fund that
comes back with no figures, or a company with no estimates, after a day it had some is asked again too, not given up
for the day. A `funds` or `earnings` run with nothing left to ask (all asked today) is `skipped`; `fdc sync` exits 1
only when every network step that ran failed, and a skipped one is left out.

**Sectors.** Each stock and foreign filer gets a `sector` (one of the eleven) and a `sector_source` saying where it came from: the sibling feed's, else the SEC SIC code's (`seeds/sic_sector.csv`). The sector's benchmark is `[benchmarks] sectors`. Funds have no sector. A feed that cannot be read at all (missing, not JSON, no `by_ticker`) leaves every sector that came from it as it is and the step says "classifications feed unreadable; feed sectors kept"; one odd entry is skipped alone; a company the feed no longer names falls back to SIC. The pass reads only stored data and the sibling file, so it runs at the end of the `earnings` step on every sync.

**Benchmarks.** A sync also collects prices for the market fund (`SPY`) and the eleven Select Sector SPDRs (`XLC`, `XLY`,
`XLP`, `XLE`, `XLF`, `XLV`, `XLI`, `XLB`, `XLRE`, `XLK`, `XLU`), so a later measure has something to compare a move against.
They are marked in `securities.benchmark`, collected like any symbol, and never counted as holdings. `fdc export` leaves
them out unless you also hold them or list them, and the checker compares their newest close with a second provider's
(`prices2`). Set `[benchmarks]` in `config.toml` to change the market fund or to replace the sector list; remove a
benchmark there and its mark goes at the next sync. A benchmark is never parked; a symbol parked before it became one
is unparked.

Replayed history before your first snapshot assumes the transaction history starts at account opening; for an
account with a partial history (a broker feed that only goes back a year) treat `reconstructed` cash as approximate.
Stock splits are not applied during replay; `reconciliation` shows where units drift, and every real snapshot
re-anchors the series. A snapshot fetched before the market open (before 13:30 UTC) is the state at the start of
its day, so that day's trades land on top of it; one fetched later (or a CSV, whose time is unknown) already
contains them and anchors after.

See `docs/QUERIES.md` for a cookbook.

## Checker

`fdc check` is an independent second opinion on the numbers `derive` writes into `valuation_daily`. It is code of its
own (`check/`) and imports nothing from the code it checks. The sync runs it after `export`, just before the
`engine` step; a daily task is the backstop (below). Run on its own, `fdc check` first waits for a sync that is running, as a second sync does. The
thresholds are in `[check]` of `config.toml`. What it looks at:

- **fresh**: statements only. Each symbol's newest valuation row (status `ok` or `stale`): the end of its TTM
  statements against the row's price date. More than `fresh_warn_months` (5) apart is a warning, more than
  `fresh_hold_months` (15) a hold on every value (`*`), both from the day the threshold was crossed;
- **impossible**: negative shares, or a company ratio (P/E, P/S, P/FCF, market cap) set on something that is not a
  company (an ETF, fund, mutual fund, money market, crypto or foreign filer), on the newest valuation row; and a
  one-day move in the close of more than `max_daily_move` (40%) with no split that day, within the last 30 final bars;
- **gaps**: prices only. A held symbol with no final close on an NYSE trading day of the last 60 (today left out),
  counted from its first price and up to its newest final bar, so a day no sync has fetched yet is not a gap. A warning;
- **closes**: a stopped price feed. For each held symbol and each benchmark (money markets and crypto left out), the NYSE
  trading days after its newest final close and before today. `close_warn_days` (2) of them is a warning on the close,
  `close_hold_days` (5) a hold on every value. Both are dated from the newest final close itself, open-ended, so the hold
  covers the stale row in `valuation_latest`, `valuation_scores` and the engine's build. A symbol with only a bar fetched
  before the close, or with no price from any provider at all, is a warning too;
- **recompute**: P/E, P/S, P/FCF, yield and market cap worked out again from the row's own inputs (rows with status
  `ok`). A stored value more than `recompute_tolerance` (1%) away is held, and so is one stored when its own inputs
  cannot give one (a P/E with no EPS);
- **filings**: a filing SEC lists for a company that the warehouse does not have (without `SEC_USER_AGENT`, SEC is
  not asked: one note, and the open holds stay);
- **prices2** and **figures**: a second price source and outside statement figures (Yahoo, Tiingo, Alpaca), compared with ours
  (free cash flow against the four quarters of Yahoo's cash flow statement that end on our TTM's period end, operating
  cash flow less purchases of property and equipment as ours is; on Yahoo's wider "Capital Expenditure" line only a
  warning; Yahoo's own `freeCashflow` figure is levered and never compared). Tiingo's free tier (about 50 requests an
  hour) is spent by the sync's prices step just before this check runs, so a Yahoo close Tiingo cannot answer is
  compared with Alpaca's close as traded instead (never for a mutual fund, never against a close's own source); a 429,
  401 or 403 ends the asking of that provider for the run. Every close no second source answered is named in ONE
  warning (symbol `*`, field `close`; evidence `unchecked`, `reason`, `causes`, `why`, `dates`), not a line per symbol,
  and holds already open stay open; when every close was compared there is no warning;
- **repeats**, **scale** and **years**: statement lines, from the annual SEC line items. They hold a figure that cannot
  be right, and only that period's figure (see "What a statement hold means" below). `repeats`: an income or cash-flow
  line that is the same to the dollar, `repeat_min` (1,000,000) or more, in `repeat_years` (3) or more consecutive
  years (a repeated flow was carried over, not reported; never `dividends_paid`, never balances or share counts), one
  hold per period of the run. `scale`: a nonzero annual value more than `scale_factor` (500) times smaller or larger
  than both neighbouring years, when those are within `scale_neighbors` (3) times of each other. A zero is never held,
  and neither are the lumpy flows (`debt_issued`, `debt_repaid`, `buybacks`, `dividends_paid`) or the net items that
  rightly cross zero (tax, pretax, operating and net income, investing and financing cash flow). `years`: two annual
  periods of one company with the same `fiscal_year`, or a label more than one from its period end's calendar year;
  every line of such a period is held (field `lines:*`), both periods of a collision, since the labels cannot say which
  is wrong. A 52/53-week year is one label off at most and is not held;
- **arithmetic**, **coverage** and **annual**: warnings only, on the names the collector has an opinion of (held
  names and the candidates it bands). `arithmetic`: over the newest 10 annual periods, gross profit against revenue
  less cost of revenue (either way), and total assets against liabilities plus equity (only when liabilities plus
  equity are the larger, since noncontrolling interest sits outside equity), more than `arithmetic_tolerance` (1%)
  apart. `coverage`: a core line item (revenue, gross profit, operating and net income, pretax income, tax, operating
  cash flow, capex, cash, long-term debt, equity, diluted shares) missing from the newest annual period; banks,
  insurers and real estate (SIC 6000-6799) are spared gross profit and operating income, and a company that never
  reports another core line goes in `[check.coverage_skip]` (`XYZ = ["capex"]`). `annual`: the newest annual
  revenue, net income and operating cash flow against Yahoo's annual statements, a warning over `annual_warn` (2%);
  a company that reports in another currency gets a note, since Yahoo states it in that currency;
- **scores**: the valuation engine's scores (`valuation_scores_raw`). One hold per score that is `ok` with no `sources` (or
  unreadable ones), has a source link that was not built (every link `https://`; a filing's exactly
  `https://www.sec.gov/Archives/edgar/data/<CIK>/<accession without dashes>/<accession>-index.htm`), a `percentile_5y`
  outside 0..100, or a band its percentile does not give by the checker's own rule and the `[engine]` thresholds (P/E, P/FCF,
  P/S, EV/EBIT: high is premium; yield: high is cheap; every other metric, and any row that is not `ok`, has no band). Its
  findings name the field `score:<metric>`, which the `valuation_scores` view blanks. A row it cannot read is a finding,
  never an error, and a row whose metric the engine does not know is one warning on `*` (it would otherwise be an error that keeps the engine from building). The `engine` step runs this check again alone right after it writes (its message ends "; checks: N holds,
  N warnings, N errors"); that partial run never stamps `checked_at`, and `fdc status` and the console show the last full run, not that one.
- **split**: an open weekly-split proposal (`allocation_proposals_raw`) that breaks a rule is held: its lines add up to more
  than the cash, a line is not a whole number of dollars of at least 1, a line goes to a name your targets file marks
  `hold` in that account (or whose `rebalance` is not `trades`, `contributions` or `hold`), to a name you have decided
  to sell out of (its research status file in the investing folder holds an `exit` that is neither cancelled nor
  closed; in whichever account the line is) or that the account has no
  entry for, the cash is not a number or is not the account's own USD cash row on the proposal's `cash_date` (half a cent
  apart; the account found through `[allocation.accounts]`), or it has no sources. One finding per open proposal with
  every fault in its message, field `proposal:<id>`, symbol the account's targets-file name; a closed proposal gets none.
  A missing or unreadable targets file is a warning ("cannot check hold names") while a proposal is open, and so is a
  proposal whose account has no cash row that day or is no longer in `[allocation.accounts]`, and one with a line to a
  name whose status file cannot be read (its exit cannot be checked). It reads the targets file and the status files
  with its own code; a number too large for a float or JSON nested too deeply never makes it fail. The `engine` step runs it alone right after the split writes ("; split checks: N holds, N
  warnings, N errors").

It records into two tables. `check_runs` has one row per run (when, how many checks, how many holds and warnings it
found, and any check that raised). `check_findings` has one row per problem: `check_name`, `symbol`, `field` (a
`valuation_daily` column, `*` for every value column, `score:<metric>` for one valuation score, `proposal:<id>` for one weekly-split proposal, or, for the statement-line checks, an SEC line item such as `capex` or `lines:*` for every line of a period), the days it covers (`date_from`, `date_to`), `severity`
(`hold`, `warn` or `info`), a plain-words `message`, `evidence` as JSON, and `first_seen` / `last_seen` / `cleared_at`.
A finding the checks stop finding is cleared (never deleted); one that returns is reopened.

The open hold count (`fdc status`, the console, the sync's check line) counts every hold not yet cleared, including
holds on past days: an `impossible` one-day move holds only that day (`date_to` is the day), so it blanks nothing
once a newer row is the latest, but it stays open, and counted, while that bar is among the last 30 final bars.

`fdc check --summary` prints every open finding, holds first (`HOLD  KO  pe  from 2026-10-01  recompute: stored 25.0,
recomputed 20.0`) without running any check; `fdc status` shows the last run's age and the open hold and warning counts. The daily task logs to `%LOCALAPPDATA%\financial-data-collector\check.log`
(beside `sync.log`), so a run that crashed before it could record itself still leaves a line.

**What a hold means for a consumer.** Read `valuation_latest`, not `valuation_daily`. A hold is the checker saying a
number is probably wrong and should not be used until someone looks. In `valuation_latest` a hold blanks only what it
names: the held fields (and the ratios built on them) are `NULL`; the other values on the row are still the stored
ones, so a `NULL` is "not known", never zero. Its `status` is `held` when an open hold covers the row (the row was
otherwise `ok`); a row that was already `stale` or `unsupported` keeps that status. `hold_ids` lists the covering
`check_findings` ids, `status_reason` gives the messages, and `checked_at` is when the checker last covered the newest
derive: a run of every check with none failing (a run of `--only` some checks, or one where a check raised, is recorded
with no `derive_run_id` and leaves `checked_at` where it was). `valuation_daily` itself is never changed by a hold: it
stays the raw record, so a cleared hold brings the values straight back. Warnings and notes change nothing; they are
for a person to look at.

A hold and the row's own status can both apply, and the hold is the stricter of the two. A `fresh` hold (statements
more than 15 months older than the price) names `*`, so it blanks every value column but the close, the dividend
yield and trailing dividends included. A row that `derive` itself marked `stale` keeps its close, dividends and dividend yield (only the
statement figures are `NULL`) and keeps the status `stale`; with the `fresh` hold over it, `valuation_latest` shows
those as `NULL` too.

**What a statement hold means.** A statement-line hold (`repeats`, `scale`, `years`) always names a line item (or
`lines:*`) and one period end (`date_to` is set), and the same finding is written for every symbol of the company. It
blanks that figure, and only that one, in `company_lines` and `statement_lines` (annual and quarter rows alike: the
dates decide, so a `lines:*` hold also blanks the quarter rows ending that day): `value` is `NULL` and `hold_id` and
`hold_message` say why. A computed row (`fcf`, `revenue_less_opex`) is blank when either of its parts is, and
`business_periods` reads it as missing. `financial_line_items` is never changed. A statement hold names no
`valuation_daily` column, so it never reaches `valuation_latest`, the scores, the bands or the engine: valuation is
unchanged by it. `open_findings` (a view, migration 0057) lists every open finding, holds, warnings and notes alike
(`open_holds` keeps the holds alone), and `warehouse_freshness.last_full_check` is the finish time of the last run that
ran the whole check, not just the engine step's own re-check, or had an error (so a full run whose checks nearly all
raised still shows), so `fdc sync --only engine` cannot make an old check look fresh.

## Valuation engine

The sync's `engine` step (the last but one: only the workbooks come after it) turns the warehouse into scores and then proposes the weekly split (below): no network, no AI, only stored data. It runs after
the checker on purpose: it builds only from a derive that a full, error-free check run has covered (the newest ok
`derive` and a `check_runs` row with that `derive_run_id` and no error). Until one has, it writes nothing, leaves the
scores it had, and the step is `skipped` with "waiting for a check run to cover derive <id>".

It reads the checker's open holds as missing values. A held close (a `close` hold, or a `*` hold from `prices2`,
`impossible` or `closes`) is left out of every window, after the closes are adjusted over every final bar, so a
held split day still adjusts the closes before it; when one covers the newest day, every price-shape row is `held`
(no value; the hold messages are the reason). A `*` hold from `fresh`, `filings` or `figures` is about statements and
leaves prices alone.

What it scores: every security that is not parked, not a money market or crypto, has a final close, and is not only a
benchmark (a benchmark you also hold is scored). Each gets one row per metric in `valuation_scores_raw` at its newest
final close, starting with the price shape, on split- and dividend-adjusted closes:

- `off_high_52w`: the close against the highest close of the 365 days ending that day (needs a close 300 days back);
- `vs_200d`: the close against the mean of the last 200 closes (needs 200);
- `week_vs_market`: its return over the last 5 trading bars minus the market fund's (`[benchmarks] market`, SPY)
  between the same two dates; `unsupported` ("no SPY close on <date>") when the fund lacks either date;
- `week_vs_sector`: the same against its sector's fund (`[benchmarks] sectors`); `unsupported` ("no sector") when it
  has no sector or the config names no fund for it;
- `volatility_2y`: the sample standard deviation of the daily log returns between consecutive adjusted closes dated
  within the 730 days ending that day, times the square root of 252, as a fraction (0.28 = 28%), rounded to 6 places;
  no percentile and no band; `not_enough_history` ("needs a close 700 days back; the first is <date>") when the symbol's
  first close is later than that. The view `own_volatility` (`symbol`, `date`, `value`, `factor`, `status`,
  `status_reason`, `hold_ids`) adds `factor`: 3 when the value is 25% or less, 2 over 25% up to 35%, 1 over 35%, NULL
  with no value (a new threshold is a new migration).

Each stock with an SEC CIK and `valuation_daily` rows also gets five scores against its own history:

- `pe`, `p_fcf`, `ps`: the day's P/E, price / free cash flow and price / sales from `valuation_daily`;
- `ev_ebit`: (market cap + long-term debt - cash - short-term investments) / operating income, each day from the
  TTM statements in force that day (`unsupported` "no debt or cash figure in its filings" when the filings give no
  long-term debt or cash, "operating income not positive" on an operating loss; missing short-term investments
  count 0);
- `dividend_yield`: trailing 12-month dividends / close.

Each carries `percentile_5y`: where today's value sits among the company's own daily values of the last
`history_years` (5) calendar years, as a mid-rank percentile (values below it plus half of those equal to it, over
all of them, today's included). Only `ok` days count; a day a hold covered is left out. A percentile needs history
reaching `min_history_days` (365) back; until then the row is `not_enough_history` ("<N> days of its own history; a
band needs 365") and still shows its value. The `band` reads the percentile: for P/E, P/FCF, P/S and EV/EBIT, where
high means expensive, under `cheap_percentile` (25) is `cheap`, over `premium_percentile` (75) is `premium`, between
them (both included) `usual`; for the dividend yield, where high means cheap, it is mirrored (over the 75th `cheap`,
under the 25th `premium`). A band says how the company is priced against its own past, not against other companies
or the market. All four numbers are `[engine]` settings in `config.toml`, and each row's `sources` lists them with the
newest close, the 10-Q or 10-K the statements came from (with its SEC link) and the span of history it was ranked
in. The newest `valuation_daily` row decides the rest: a `stale` or `unsupported` row makes every score
`unsupported` with its reason; a value a hold blanks (a hold on the metric's own column, a `*` hold from any check,
or a `close` hold, since every one of these is built on the close) makes it `held`; a value that cannot be computed is
`unsupported` with why ("earnings not positive", "free cash flow not positive", "no free cash flow figure" (no trailing free cash flow in the statements at all), "no revenue"). A dividend yield of
zero is not ranked: today's is `unsupported` "no dividend in 12 months", and only the days with a positive yield make
up the history it is ranked in. `share count not in its filings` also covers companies that report share counts and EPS only per share class (Visa, Berkshire Hathaway): SEC's company-facts API carries no dimensioned fact, so neither `[share_classes]` (which restates a figure that exists) nor a `concept_map.csv` row (which maps a concept that exists) can supply one. Such a name reads not scored, unless the `reports` step reads its share count from its own filings (Berkshire; not Visa).

Each stock with an SEC CIK also gets ten fundamentals, with no percentile or band:

- `implied_growth`: the yearly free-cash-flow growth over 10 years, then `terminal_growth` (2.5%) forever, discounted
  at `discount_rate` (9%), that makes the cash flows worth today's market cap (newest `valuation_daily` row; bisection
  between -50% and +100%, 4 places); `unsupported` "free cash flow not positive" or "needs more than 100% or less
  than -50% a year".
- `fcf_growth_5y`, `revenue_growth_5y`: compound yearly growth from the `financials_annual` row whose fiscal year is
  5 lower to the newest (`not_enough_history` without that row; `unsupported` when either is missing or not positive).
- `fcf_margin_change`, `op_margin_change`: free cash flow / revenue and operating income / revenue of the TTM row in
  force, minus the same of the TTM row ending 350-380 days earlier (`not_enough_history` without one).
- `net_debt_ebitda`: (long-term debt - cash - short-term investments) / (operating income + depreciation and
  amortization) of the TTM row in force; `unsupported` when EBITDA is not positive or debt or cash is missing.
- `buyback_yield`: TTM buybacks / the newest market cap; no buybacks line counts 0 (companies report the concept only
  when they bought back).
- `last_surprise`: the surprise (percent) of the newest earnings report on or before the day that has one; its
  sources are the 8-K (when SEC dated the report) and Yahoo's date.
- `estimate_change_30d`: (now - then) / |then| of this year's (`0y`) EPS estimate, now the newest snapshot, then the
  newest 30-45 days before it; `unsupported` "newest estimate snapshot is from <date>" when now is more than 7 days
  before the day; `not_enough_history` ("estimate snapshots start <date>") until a snapshot is 30 days old, or "no
  estimate snapshot 30-45 days before <date>" when the one before is older than 45 days; `unsupported` when an
  earnings report fell between the two (the fiscal year may have rolled) or then is 0.
- `insider_net_90d`: buys minus sells among the sibling `<investing content_dir>/data/insider.json` feed's Form 4
  entries filed in the 90 days ending the day (`mixed` and `other` count 0); each counted filing's SEC link is built
  from the CIK and accession, never taken from the feed; `unsupported` "insider feed not found" (no file), "insider feed
  unreadable" (there, but not JSON of the feed's shape), "insider feed has no date", "insider feed is from <date>"
  (its `as_of` more than 7 days before the day) or "not in the insider feed". The feed is read once per run.

The newest valuation row decides the four built on it (`implied_growth`, the margins, `net_debt_ebitda`,
`buyback_yield`): not on the day, `stale` or `unsupported` makes them `unsupported` with its reason. Inputs:
`implied_growth` names `market_cap`, `fcf_ttm` and `close`, `buyback_yield` `market_cap` and `close`,
`fcf_margin_change` `revenue_ttm` and `fcf_ttm`, `op_margin_change` `revenue_ttm`, so a hold on one of those (the
`figures` check holds `revenue_ttm` and `fcf_ttm` field by field) holds them; the rest name none, so only a `*` hold
holds them. Either way at build time as in the view.

Each fund (ETF, mutual fund) also gets three scores from its own daily `fund_snapshots` rows, since it files no statements:

- `pe` (Yahoo's trailing P/E) and `dividend_yield`: where the newest snapshot (dated on or before the day) sits among
  the fund's own snapshots of the last `history_years`, as a mid-rank percentile, with the same bands as a company's.
  Only snapshots with the same `source` as the newest count, so a fund that borrows an ETF's P/E through
  `[fund_proxies]` ranks the proxy's days apart from its own. History starts the day the `funds` step first ran, so a
  fund has **no band** until its own snapshots span `min_history_days` (365): the row is `not_enough_history`, shows
  its value, and says "<N> days of its own snapshots; a band needs 365". It also needs at least 200 of its own
  snapshots (`not_enough_history`, "<N> snapshots of its own; a band needs 200"; short on both, the days reason is
  the one said). Until then a fund is read by its price
  measures only (off the 52-week high, against the 200-day average, the week against the market).
- `expense_ratio`: the newest snapshot's figure as a fraction (0.0004 = 0.04%); a value only.

A fund with no snapshot is `unsupported` "no fund snapshot yet"; one whose newest snapshot is more than 7 days before
the day, "newest snapshot is from <date>"; a figure the snapshot lacks says so; a yield of zero is `unsupported` "no
dividend in 12 months", and only positive yields are ranked. No fund row names a `valuation_daily`
column, so only a `*` hold (or one on `score:<metric>`, through the view) holds it. Sources: the snapshot
(`fund_snapshots: <source>`), the history span and the settings.

A row's `status` is `ok`, `held`, `unsupported` or `not_enough_history`; `inputs` names the `valuation_daily` columns
it was built from (`,close,` for the price shape; a company history score names its own column and the close it is
built on, `,pe,close,` for P/E, `,market_cap,close,` for EV/EBIT, so a `close` hold opened after the build holds it in
the view as it would have at build time); `sources` is a JSON list of where each number came from (`price`, `filing`,
`feed`, `config`, `derived`); `checked_at` is the finish time of the check run that covered the data. Read the view
`valuation_scores`: it applies, in the way `valuation_latest` does, a hold opened after the build. An open hold on the
symbol covering the row's date whose field is `score:<metric>`, one of the row's inputs, or `*` (on a price row only
from a price check) blanks `value`, `percentile_5y` and `band`, makes an `ok` row `held` with the hold messages as its
reason, and lists the hold in `hold_ids`. The raw table is never changed by a hold.

### Drops and their causes

The same step writes `price_moves`: every drop of each scored symbol (stocks and funds alike) dated in the last
`moves_days` (365) calendar days before its newest final close, on the same adjusted closes with held closes left out
(so a split or an ex-dividend day is never a drop). A row is one of:

- `1d`, trigger `drop_day`: the close fell `drop_day` (4%) or more from the previous held close;
- `1d`, trigger `excess`: the close fell (a stock that rose while the market rose more is not a drop) and the day's
  move minus the market fund's (`[benchmarks] market`, SPY) was `excess_sd` (2.5) or more of the symbol's own standard
  deviations of such daily excess moves below zero, over the 252 bars before (needs 120 of them with the market fund's
  closes on both dates). `excess_sd` is stored on every `1d` row it can compute;
- `5d`, trigger `drop_week`: the close fell `drop_week` (8%) or more from 5 held bars back, recorded only on the first
  day it crosses.

Each row carries the market fund's and the sector fund's move between the same two dates (`market_move`,
`sector_move`; NULL when the fund lacks either close) and its `causes`, a JSON list of `{kind, text, sources}`. A cause
is stated only from a sourced fact, in this order:

1. `earnings`: a report dated after the start close and up to the day, or on the start day after the close or at an
   unknown time ("reported earnings on 2026-10-28 after the close: EPS 2.02 vs 1.89 expected (+6.9%)"); a report on
   the day itself after the close came out after the close the move ends on, so it explains the next move, not this one;
2. `filing`: an 8-K filed from the start day to the day with an item other than 2.02 (results) and 9.01 (exhibits),
   its items named ("filed an 8-K on 2026-10-28: a director or officer change"), with its SEC link;
3. `market`: the market fund fell at least two thirds as much ("the market fell 5.0% (SPY)");
4. `sector`: the sector fund did ("its sector fell 4.1% (XLK, Technology)"); a symbol with no sector has none;
5. `news`: up to three stored headlines dated from the start day to the day, newest first ("<title> (<outlet>,
   <date>)"); a headline stays stored after the feed drops it, so an old drop keeps its news;
6. none of these: `{"kind": "none", "text": "no cause found", "sources": []}`, never a guess.

`sources` lists the closes used (the symbol's and the funds') and the thresholds that fired. Rows are rebuilt each
engine run; one already as it should be is not rewritten. `price_moves` has no view that applies holds: the build
leaves held closes out, but a hold the checker finds after the build reaches the moves only at the next sync's engine
run, so until then a move may rest on a close that is now held.

### The weekly split (proposals, never an order)

After the scores and their re-check, the same step proposes how to split cash waiting in an account (its money market,
which the adapters turn into cash) across that account's holdings, from your own targets file. It is a proposal written
to the database, never an order: nothing here can trade, sell, or move money between accounts, and it never proposes
more than the waiting cash. It runs only under the engine's gate, so a sync whose check failed (or whose score re-check
had errors) opens, replaces and closes nothing; the step's message says why (`; split: score re-check failed`,
`; split: no targets file`; if the split itself fails, the step is an `error` and its re-check still runs). The checker
looks at what it writes at once (the `split` check, see "Checker"): a proposal whose lines add up to more than the cash,
are not whole dollars, go to a name your targets file marks `hold`, bars from new money (a gated entry whose `conviction`
is not `medium` or `high`, or whose `audited` is not a `YYYY-MM-DD` date) or has no entry for in that account, or to a name you have decided to sell out of, whose cash is
not the account's own cash row of that day, or that carry no sources is held, and `allocation_proposals` then shows it `held` with its dollars
blank until the finding clears. Set it up in `config.toml`:

```toml
[allocation]
targets = "../investing/config/sizing-targets.json"   # no file, no proposals (the step says "split: no targets file")
fund_holdings = "../investing/fund_holdings"          # optional <FUND>.csv look-through weights
min_new = 25                       # dollars of new cash that make a proposal
min_line = 10                      # a line under this is folded into the largest line
household_days = 7                 # caps count investment accounts whose newest positions are this close to the newest
tilt = { cheap = 1.5, usual = 1.0, premium = 0.5 }

[allocation.accounts]              # targets-file account name = fdc account label (`fdc accounts` lists them)
brokerage = "Sample Brokerage"
roth = "Sample Roth"
```

Neither path is set in code: without a `targets` line there is no split, so a database never reads a file it was not
pointed at (a `config.toml` made before the split needs the `[allocation]` `targets` / `fund_holdings` lines and the
`[allocation.accounts]` table added by hand before any proposal is made). A proposal's `account_key` is the
targets-file name (`brokerage`), never the label.

**The targets file** is one JSON object. Each key that holds a list (other than `sleeves`, `caps`, `planned` and keys
starting with `_`) is an account, named as in `[allocation.accounts]`, and each entry is `{ticker, target, type, min,
max, rebalance}`; `type` is `pct_of_account` (the default), `pct_of_brokerage` (measured on, and paid to, the account
mapped as `brokerage`, wherever it is filed) or `direct_passive_ratio` (below). For the two percent kinds `target`,
`min` and `max` are percent as written (15 is 15%); for `direct_passive_ratio` they are plain ratios (1.5 is one and a
half times). With no `min`/`max` the band is 0.75x to 1.25x of the target; `rebalance` is `trades` (the default),
`contributions` or `hold`, and a name with any `hold` entry in an account is held there, even when another of its
entries says otherwise. `sleeves` (`{account, label, members, min, max, rebalance}`) and
`caps` (`{ticker, max}`, a ceiling in percent of the household) limit; `last_revised` is quoted in the sources. What the
reader cannot use (an entry with no ticker or target, or a number too large to be one) is skipped and said in the
proposal's notes. The optional `fund_holdings` folder holds one `<FUND>.csv` per fund (columns `ticker`, `name`,
`weight_pct`), which lets a fund count toward the names it holds. A symbol with a file there is a fund even when the
warehouse does not know its type.

For each account named in `[allocation.accounts]`, the waiting cash is the account's newest USD cash row, and:

- the first proposal is made once the cash is at least `min_new`;
- with a proposal open, cash `min_new` or more above its cash makes a new proposal for all of the cash, which
  replaces it (`replaced`); cash at least $1 below it means you placed it, in full or in part (`spent`); anything
  between changes nothing;
- a `buy` of a holding (not the money market) in that account dated after the proposal's cash date, and on or before
  the date of the newest cash row (so that row shows it), also means you placed it (`spent`), even when a deposit since
  then hides it from the cash; a new proposal for all of the cash then opens at once if it is at least `min_new`. A buy
  on the proposal's own cash date is not counted (it may already be in the cash the proposal was made from; a same-day
  placement after the sync is caught by the $1 rule). When the transactions feed lags behind the balances, the cash
  rules above still apply, and a late buy is caught a sync late;
- after a spent proposal, the next one needs the cash `min_new` above the baseline, the lower of the cash it closed with
  and the lowest balance since its closing day (that day included), and covers all of the cash, so money you left
  waiting joins the next deposit;
- an account with no entries in the targets file ("no targets for <name>"), with no cash row, with a cash row older
  than its newest positions (it may not show what you just placed; an account with no positions counts any row), or
  named twice on one account gets no proposal; one it already has stays open, as does one whose name left
  `[allocation.accounts]`, and the step's notes say so by the targets-file name (the notes are part of the step's
  message in `sync_runs`: `split: 1 new, 0 replaced, 0 spent (notes: ...)`).

**How a holding's band is decided.** Each holding gets one band, `cheap`, `usual` or `premium`, from its own primary
valuation scores (the `valuation_scores` view, so a hold opened since still counts): for a company `pe`, `p_fcf`,
`ev_ebit` and `ps`, for a fund `pe` and `dividend_yield`, each counted only when it is `ok` with a band. The lean is
careful: with fewer than two counted it is `usual` (a line says `one_metric` or `no_metrics`); more than half `premium`
makes it `premium`; `cheap` needs no `premium` at all and more than half `cheap`, and a company whose free-cash-flow and
operating margin changes are both known and both falling is held at `usual` (`quality_falling`; when either is not
known `cheap` stands and says `quality_unknown`); anything else is `usual` (`disagree`). The tilt then weights the
share: `cheap` 1.5, `usual` 1.0, `premium` 0.5. A line's `reasons` lists the primary metrics that did not count
(`held:`, `unsupported:`, `no_history:`, `missing:`) and the verdict (`cheap_by:pe+p_fcf`), comma-joined.

**How the cash is shared.** A percent target is measured on the account's value with the waiting cash in it (positions
plus cash): a holding's gap is its target% of that, less what it holds. Money is shared by gap times tilt, and a line can
grow past its target up to its band's top once the others are full, never past it. It never passes a sleeve's `max` (its
members in that account) or a cap, which is measured on the household: every investment account (one with positions)
whose newest positions are within `household_days` of the newest of any account, with its cash when its cash row is that
fresh too; a bank or card account with only cash is not part of it. With a look-through file a fund counts toward the
names it holds, both in a cap and in the `direct_passive_ratio` target (the gap is the target times the household's
dollars held through funds, less its direct dollars; a name no fund on file holds gets nothing, "no look-through"); a
fund with no file is counted at the largest weight of the name in any file, so missing look-through never makes room
(`look_through_assumed`); a symbol whose type the warehouse does not know and that has no file is counted the same
way, as a fund without a file (`type_unknown`). Caps hold across accounts: when a proposal is made, the lines of every
other account's open proposal count as holdings already (a proposal being replaced does not count its own old lines),
so two deposits in one week cannot together pass a cap. A sleeve's `min` is never pushed toward: the split does not sell and does not force money in.
A `hold` name or one with a misspelled rule gets nothing, and neither does a holding at or over its target. `trades` and
`contributions` are treated alike, since the split only ever adds (a line says `trades_as_contributions`).
An entry the targets file gives any of `tier`, `conviction`, `audited` or `reviewed` is *gated* (the opportunity
system's D3); an entry with none of them splits exactly as described here. A gated name gets nothing without an
`audited` date, with a conviction other than `medium` or `high`, when an earnings report dated after `reviewed` is more
than 14 days old, at or past its maximum, or premium. It gets at most 1% of the account (positions plus waiting cash)
in a rolling week, less what the account already put into it in that week. Below target it fills to target; only a
cheap one goes on toward its maximum, and only after every name below target has had its share.

A name you hold, or trim, after a broken review gets nothing new either, until a later review reads intact or strike:
investing's `pipeline_status decide` writes `after_review` (`choice` hold or trim, `cleared` empty until a later review
clears it) in the same status file, and the name gets no line, the note `held`, and `held` as its `gate`, right after
`exiting` (migration 0065).

A name you have decided to sell out of gets nothing new. The decision is the `exit` record the investing repo writes in
the name's research status file (`research/pipeline/<TICKER>.json` in the investing folder: `reason`, `decided`,
`cancelled`, `closed`), and it stands while `cancelled` and `closed` are both empty. While it stands, any entry of the
name, gated or not and in whichever account, gets no line and the note `exiting`; its share of the cash goes to the
other names as far as their room allows and the rest waits; and its row in `allocation_targets` says `exiting` as its
`gate`. What you still hold of it is counted as before (the account's base, a sleeve, a cap). It no longer counts
toward your limit of held names: the collector reads no limit and enforces none, but a reader that counts names
leaves out a row whose `gate` is `exiting`. A cancelled exit is no exit: the name is ordinary again. A closed one is
archived, and by then the name is out of the targets file. An open proposal follows the decision at the next run,
without new cash: one with a line to a name whose exit now stands is made again, and so is one that left a name out
as `exiting` once its status file shows none standing. A status file that cannot be read never fails the sync: it is
read as no exit, it changes no open proposal, the step's message counts it (`exits: 1 status file not read`), and a
proposal made meanwhile says which name (`exits: <symbol>: status file cannot be read`). When `config.toml` names an
investing folder (`[sources.investing] content_dir`) that is not there, no exit can be read at all, and the step's
message says `exits: the investing folder is not there, none read`; with no such line the folder is only the
default place to look and nothing is said, and `content_dir = ""` says there is none. Only a file named by a ticker
in upper case is a status file (`BRK-B.json`, `BRKB.json` and `BRK.B.json` are one name); `<TICKER>-close.json` and
the other files of that folder are not read.

Shares are floored to whole dollars, lines under `min_line` are folded into the largest line as far as its room allows; when no
line reaches `min_line`, all of it is folded into the largest share as far as its room allows, and waits if that is
still under `min_line`. What fits nowhere waits for next week (`placed` is the dollars of the lines, `waits` the rest:
`cash` = `placed` + `waits` to the cent).

**What a proposal says.** Each line lists its sources: the targets entry (the file's name only, never its path, its
`last_revised`, and the account the entry is filed under), the scores that decided its band, and the tilt; the proposal
lists the cash row and the targets file. A line's `reasons`, in order: the band's (`held:<metric>`,
`unsupported:<metric>`, `no_history:<metric>`, `missing:<metric>`, then `one_metric`, `no_metrics`, `premium_by:`,
`cheap_by:`, `quality_falling`, `quality_unknown` or `disagree`), then the split's: `trades_as_contributions`,
`no_scores` (no score row at all: `usual`), `type_unknown`, `look_through_assumed`, `build` (a gated name past its
target), what stopped it (`sleeve_cut:<label>`, `cap_cut:<symbol>`, `band_top`, and for a gated name `weekly_cap` or
`at_target`) and `folded`. Its notes say why an entry got no line (`duplicate`, `hold`, `unknown_rule`, `no_look_through`,
`at_or_over_target`, `no_cash`, `under_min`, `sleeve_cut:`, `cap_cut:`, `band_top`, `exiting` for a name you have
decided to sell out of, `held` for one you hold after a broken review, and for a gated name `not_audited`,
`low_conviction`, `review_overdue`, `over_max`, `premium`, `weekly_cap`), what the targets file could not be
used for, what could not be read of the exit of one of the account's names, and how many accounts were left out of the household for being older than `household_days`, or had a cash row
too old to count (counts, never a name). The proposals are a record, like the checker's findings: a run only adds one or
closes one, an open proposal's lines are never rewritten (new scores alone do not change it; only new cash makes a new
one), and a re-run with the same cash writes nothing. One exception: each proposal is stamped with the version of the
split's rules that made it, and an open one made under older rules is made again for the same cash on the next run
(the old one is marked `replaced` and keeps its lines). Another: an open one is made again when you decide an exit
of a name it has a line to, or take back an exit it left a name out for. Read them in `allocation_proposals` and `allocation_lines`
(`docs/QUERIES.md` has the queries).

**The week score.** Each proposal says whether this is the week the cash goes in: a `score` from 0 to 10 (never a
probability), from where the money would go (the entries short of target the split could give money to, each weighted
by its share of the gap). A usual week starts at 7; cheap destinations add up to 3 and premium ones take up to 6, by
their share; a destination of 10% or more of the gap that dropped in the 14 days to the cash date with "no cause found"
takes 1 (at most 2); "not known" counts as usual and is said. `verdict` is `go` from `go_from` (7), `half` from
`half_from` (4), else `hold`, and the split is made for that `fraction` of the cash (1, 0.5, 0); the rest waits and
joins the next proposal. Two guards make it `go` whatever the score (`forced`): money held back for `max_wait_weeks`
(4) weeks (`waited`), and the largest-gap destinations that make up half the gap all cheap (`under_and_cheap`). `parts`
lists what moved the score in plain words; `weeks_waited` counts whole weeks since the held-back money started
waiting. A proposal that held money back is scored again once a week even when the cash has not changed. The `split`
check also holds lines over cash x fraction, or a fraction its verdict does not give.

```toml
[allocation]
go_from = 7                        # a week score this high or higher: all the waiting cash
half_from = 4                      # ... this high: half, the rest waits; under it, it all waits
max_wait_weeks = 4                 # held-back money that has waited this long goes in whatever the score
```

The same run rebuilds `holding_bands` (each held symbol's overall band, as the split reads it) and `allocation_targets`
(each entry's `gap` in dollars either way with `side` `short` / `over` / `on`, and `top`, the dollars to its band top;
and `maximum`, the band top as the file states it; `gate`, `exiting` for any entry of a name you have decided to sell
out of, `held` for one you hold after a broken review, else which of `not_audited`, `low_conviction` or `review_overdue`
bars a gated entry from new money, blank when none does or the entry is not gated; and `reported_after_review`, the
newest earnings report date after the entry's `reviewed` date), even when no proposal opens; no targets file, no
target rows. The split reads each name's report dates from the earnings calendar and what the account bought of it in
the 7 days to the cash date (a purchase exactly 7 days back is outside the week).

### Pick outcomes

Once you set a benchmark, the same step scores every call in your picks journal, the passes as well as the adds:

```toml
[scoreboard]                       # yours alone; nothing is scored against a benchmark until it is set
go_live = "YYYY-MM-DD"             # the day the picks start counting (the scoreboard)
benchmark = "SPY"                  # collected like a [benchmarks] symbol from the next sync
```

The journal is `journal/picks.jsonl` in the `[sources.investing] content_dir` folder, one JSON object per line. A call
needs `date` (YYYY-MM-DD), `ticker`, `call` (`add` or `pass`) and `seen_summary` (`true` or `false`); `band` is kept when
it is `cheap`, `usual`, `premium` or `not_scored`; nothing else on the line is read (your reason stays yours). Each
journal ticker is collected like a watchlist name, so a name you passed on keeps its prices. A line typed wrong is
skipped and listed in `pick_problems` as `line N: <field> ...`, never with its text, and never stops the run.

`pick_outcomes` has one row per call and horizon (6 and 12 months), on adjusted final closes (dividends and splits
inside; a close the checker holds is left out). The start is the name's newest close on or before the call's date;
the horizon is the call's date plus 6 or 12 months (a month's end clamps: 31 August plus 6 months is 28 February); the
end is the newest close on or before it, so a horizon on a weekend reads the Friday. The benchmark's return runs over
the same two dates. `status` is `scored`, `not_yet` (the name or the benchmark has no close on or after the horizon
yet: no return, said plainly) or `no_prices` (no close of the name, or of the benchmark, on or before the call's date).
Without a benchmark or a journal file nothing is rebuilt and the step says why (`; picks: no [scoreboard] benchmark`,
`; picks: no journal file`); otherwise `; picks: S of N scored, P problems` (S = calls with a horizon scored).

### The scoreboard

With both `[scoreboard]` settings and a `brokerage` account in `[allocation.accounts]`, the same step measures the
brokerage against the benchmark, from the collector's reconciled transactions (never the raw feed) and its replayed
daily values. Three kinds of line, a value and its shadow for every benchmark day:

- `picks`: every stock purchase dated on or after `go_live` is matched by a purchase of the benchmark for the same
  dollars on the same day, and every sale by a sale of the same share of that shadow. Sold names stay in the record,
  their proceeds as cash. Dividends count on both sides: the benchmark's are in its adjusted closes, a stock's cash
  dividends come from the transactions (a reinvested dividend is counted once). Funds such as SCHD are in no picks
  line; the whole-account line carries them.
- `account`: the brokerage's holdings plus cash, against its value on go-live put into the benchmark that day and every
  dollar moved in or out since (deposits, withdrawals, cash transfers, and `unexplained_daily` amounts) put in or taken
  out on its day. The cost of waiting cash and of the funds shows here.
- `legacy` (one per stock): a stock still held on go-live from lots bought before it, against its own shadow from its
  first purchase date. A sale takes the oldest lots first, legacy before picks, as the lots table does.

A stock is valued at its raw final close with its splits applied to the shares; a split the records also carry as a
row (Fidelity files a distribution) is counted once, and shares arriving that way are never a free pick: with no lot
to join they open a legacy lot of unknown cost, and after go-live the picks line says `corporate_unmatched:` (a
spin-off's shares are in no line, so the line is incomplete). Shares leaving by such a row (a transfer out, the
departing leg of a stock-for-stock merger) leave as a sale at that day's close, the shadow selling the same share of
itself, and the line says `left_at_close:` (the close, not what was received). `flows` is the dollars put in so far
(the lots' cost, or the account's go-live value plus the money moved since). Each line's `codes` say what the book
could not settle: `units_differ:` (its shares against the positions' by more than 0.5%), `cost_unknown:`,
`no_benchmark_close:`, `proceeds_unknown:`, `units_short:`, `units_unknown:`, `type_unknown:` (a purchase of a symbol
whose type is not known yet is in no line), `left_at_close:`, `corporate_unmatched:`.
Without the settings, the account or the benchmark's closes nothing is rebuilt and the step says why
(`; scoreboard: no [scoreboard] go_live`); otherwise `; scoreboard: D days, L lines`. Data only: nothing here judges a
pick.

The scoreboard cannot pick its own start date: the first build remembers the `go_live` it was made with (the
`scoreboard_start` view). If `go_live` is changed afterwards, the scoreboard is still built from the new date, but every
line carries the code `go_live_moved` and the step adds `, go_live moved since its first build`; setting the date back
removes both.

### Company figures

The same step publishes the figures a company reports about itself that SEC's statement data does not carry: revenue
by line, the metrics of its earnings release, its guidance. They are not collected here. They are read from a ledger
kept in the `[sources.investing] content_dir` folder, one folder per company:

```
tracking/AAPL/figures.csv     id,period_end,period,metric,kind,value,low,high,unit,source,checked,supersedes
tracking/AAPL/metrics.json    the metrics tracked for the company, and the watch entries
```

`figures.csv` is append-only. `period` is one of five label forms, whole: `Q3 FY2026`, `H1 FY2026`, `9M FY2026` (the
first nine months of the year), `FY2026` or `2026-10`. `kind` is `line`, `metric` or `guidance`; a guidance row has `low` and `high` and no
`value`, the others the reverse. A correction is a later row whose `supersedes` names the row it replaces, and only
current rows are published: `company_figures` has one row per row nothing supersedes, with its metric's label from
`metrics.json`, its `source` (the filing it was read from), `checked` (the day it was verified), and the list's
`confirmed` and `status`.

`metrics.json` is version 1 or 2. Version 2 adds a required `role` (`tracked` or `peer`), an optional `retired` flag on a
metric (its rows still publish, but a watch entry may not name it) and the caps of at most 12 metrics that are neither
guidance nor retired, 6 guidance and 30 in all (version 1: 12 in all); keys the reader does not know are left alone.

`metrics.json` may also list watch entries, each tying a numbered falsifier of a thesis to a metric:
`{"falsifier": 1, "metric": "units", "basis": "yoy", "comparison": "<", "threshold": 0, "quarters": 2, "stated": "0%"}`.
A `threshold` is in the metric's own unit, except on a `yoy` entry, where it is in percent (25 means 25%); `stated` is
the falsifier's own words for that bar and is carried to the view as text.
`falsifier_watch` has one row per entry:

- `latest_period`, `latest_value`: the metric's newest reported period and, for `basis` `level`, its value; for `yoy`,
  its growth on the same period a year earlier, in percent like its threshold (-5.0 is 5% down), rounded to six
  decimal places. That rounded number is the one compared with the threshold, so 115 on 100 is exactly 15 and is
  past a bar of "at least 15" but not one of "above 15". The year-earlier
  period is the row with the same label a year earlier (`Q3 FY2025` for `Q3 FY2026`, `2025-10` for `2026-10`), and
  it must end within 10 days of the same date a year before (a 52-week fiscal calendar still pairs). Growth is given
  only when the year-earlier value is above zero.
- `distance`: `latest_value` minus `threshold`, rounded to six decimal places (percentage points on a `yoy` entry).
- `counted`, `beyond`: the periods looked at are the unbroken run of the newest `quarters` periods. A missing period
  breaks the run: with Q3 and Q1 and no Q2, only Q3 is looked at. `counted` is how many of the run could be measured
  (a period with no row a year earlier cannot, on a `yoy` entry), `beyond` how many of those meet the comparison.
- `status`: `ok`; `no_data` when the metric has no reported value in its unit yet; `no_prior_year` when a `yoy`
  entry's newest period has no row a year earlier; `prior_not_positive` when it has one whose value is not above
  zero.
- `stated`, `label`, `unit`, `confirmed`, `list_status`, `position`: the entry's own words for its bar, the metric's
  label and unit, whether the list is confirmed and `active` or `archived`, and the entry's place in the list.

A version 2 list's entries may do more (migration 0062):

- **Combined measures.** In place of `metric`, `metrics` (1 to 6 ids, summed), with `less` (ids taken away) and
  `over` (ids summed as a divisor: the value is then 100 x numerator / divisor, a percent):
  `{"falsifier": 6, "metrics": ["brand_a", "brand_b"], "over": ["revenue"], "basis": "level", "comparison": ">",
  "threshold": 72, "quarters": 1, "stated": "72% of revenue"}`. Every id is a live line or metric of the list (not
  guidance, not retired), none twice, all in one unit. A period is measured only when every id has a current row for
  it (the same period end and label) in its metric's unit; a share whose divisor is not above zero is not measured.
  The view's `metric` is then an expression of the ids: `a+b`, `revenue-core`, `(a+b)/revenue`, `a/(c+d)` (`+` and
  `-` join the numerator, `/` divides, a side of more than one id is in parentheses), `label` the same in the
  metrics' labels (`(Brand A + Brand B) / Revenue`), and `unit` theirs, or `percent` for a share.
- **Two more bases.** `qoq`: growth on the quarter just before, in percent like `yoy`, on quarters only: the row
  labelled one quarter earlier (`Q4 FY2025` before `Q1 FY2026`) that ends 76 to 106 days before; without one (a gap)
  the status is `no_prior_quarter`, and with one not above zero `prior_not_positive`. `yoy_change`: the value less
  the same period's a year earlier (paired as `yoy` pairs them), in the measure's own unit, rounded to six places: on
  a percent measure, points (a 150bps fall is -1.5); without a year-earlier row, `no_prior_year`.
- **Your own bars.** `reason_watch` entries (`{"reason": 3, "metric": "brand_a", "basis": "qoq", "comparison": ">=",
  "threshold": 4, "quarters": 2, "his_bar": "4% a quarter"}`) are published in the view `reason_watch`, computed the
  same way, with `reason` and `his_bar` (your words, as written) in place of `falsifier` and `stated`. Like the
  falsifier watch, it states a distance and a count, never whether a reason works.

**Every period, for a chart (migration 0063).** The view `watch_points` has one row per period of each watch entry
(`kind` `falsifier`) and each of your bars (`kind` `reason`) that can be measured on its basis, over all of the
measure's periods, oldest to newest, not only the newest run: `symbol`, `kind`, `position` (the entry's place in its
list, the same as its `falsifier_watch` / `reason_watch` row's), `period_end`, `period`, `value` (the period on the
entry's basis: exactly the number its watch row compares, rounded the same way, in the threshold's unit) and `meets`
(1 when that value meets the entry's comparison against its threshold), with the list's `confirmed` and `list_status`,
`follows` (1 when the period just before ends one period's length earlier and has a point: a chart joins two points
only then) and `in_run` (1 when the point is one of the periods its watch row counted). A period that cannot be
measured has no row: no row a year earlier, no quarter just before (or a gap before it), an earlier value not above
zero on `yoy` or `qoq`, a part of a combined measure missing, a share whose divisor is not above zero. The points come
from the same code as the watch rows, so when a row is `ok` its `latest_value` is its newest point's value, its
`counted` is the number of its `in_run` points and its `beyond` how many of those meet the bar. For a row that is not
`ok`, read the status from the watch row: its newest period could not be measured, no point is `in_run`, and the older
points are not its reading. Like the watches, a point says a value and whether it is past the bar, never that a
falsifier fired.

A metric with quarterly rows (`Q3 FY2026`) is watched on its quarters, whatever yearly or cumulative rows sit beside
them (a quarter and the nine months that end on the same day are two figures, and both are published). One with
monthly rows (`2026-10`) and no quarters is watched on its months. Any other on the periods of its newest row's
length: years (`FY2026`), or a foreign filer's halves (`H1 FY2026`) and cumulative months (`9M FY2026`). The view
states a distance and a count. It never says a falsifier fired: that is a judgment for a review, not for a query.

A folder that breaks a rule (a row whose metric is not in the list, a value that is not a plain number, a
`metrics.json` that is not JSON) publishes nothing for that company, and `ledger_problems` says why, as
`figures.csv line 4: value must be a number` or `metrics.json: watch[0].threshold must be a number`: the file, the
line or path and the field, never the value. Every other company still publishes.

One problem is milder. A row whose `unit` is not its metric's (thousands in a metric kept in millions) does not stop
the company from publishing: the row is in `company_figures` in its own unit, no watch entry reads it, and
`ledger_problems` names its line. A later row in the right unit that supersedes it ends the problem. The step says
`; figures: R rows, W watch, P problems` (adding `, B reason watch` when any of your own bars were published), or
`; figures: no tracking folder` when there is none (the five views are then empty, and that is not an error). When
some folders were not read because your call on their names is owed
(below), the step adds how many: `, N before his call`. The reader takes what a spreadsheet may do to a file: a UTF-8
byte-order mark,
CRLF line ends, blank lines, and columns in another order, since cells are read by the header's names.

**Your own call comes first.** A ledger is a thesis's falsifiers measured, which is the system's argument about a
name. So a name's folder is read, and its rows published, only once the name is past your own call: the picks journal
has a line for it (dated today or earlier), or it is in your plan (a gated entry of the targets file now, when
checkpoints began, or at an `enrolled` or `rescore` checkpoint). Until then nothing of its folder is in
`company_figures`, `falsifier_watch`, `reason_watch`, `watch_points`, `ledger_problems` or the key metrics views,
whatever else is on file for it; a name you merely hold, bought outside the system, stays shut until you call it or enroll it. This is the rule the workbook uses for what it
holds back, from one piece of code (`derive/his_call.py`), so the two cannot disagree.

A folder is a ledger only when a ticker names it, in upper case (`tracking/AAPL`, `tracking/BRK-B`); any other folder
or file under `tracking/` is passed over.

**Key metrics: the plan, the rivals, the outside reports (migration 0064).** A version 2 list's plan is published as
written: `ledger_metrics` (every metric of a list with its `why`, its `ties` and whether it is retired),
`ledger_peers` (each rival it names: the rival's ticker, `kind` share, growth or margin, our ids and theirs, and its
`note` on how far the two compare, verbatim) and `ledger_outside_topics`. A plan entry that breaks a rule is left out
and named in `ledger_problems`; the ledger still publishes. A rival's folder (`role: peer` in its `metrics.json`:
figures only) is published, in `company_figures` like any other, only while an active list that is itself published
names it; a rival folder nobody names publishes nothing. A rival folder published only because a list names it (its
name not past your call) publishes its figures and the metric definitions that label them, nothing else: no watch, no
`why`, no topics, none of its outside.csv. A rival you hold or enrolled is read from its own folder. A rival whose lines
come by another length of period than ours (its halves against our quarters) compares no period: its rows read
`span_mismatch`, and `ledger_problems` says so, as it does for a rival line that is guidance or, on a margin entry, a
measure not in percent.

`peer_comparison` has one row per period of each rival named: our named lines summed and the rival's (a period with a
line missing has no sum, never a part of one), the rival's period paired with ours by the day it ends (within 10
days), never by its fiscal label, each side's own growth on a year earlier in its own currency (on a margin entry the
change in points), and on a share entry `share`, 100 x ours / (ours + theirs): the share among the NAMED companies
only, never a market share. A rival reporting in another currency is turned into ours at the period's average rate:
the mean of FRED's daily rates over our period's months (three for a quarter: whole calendar months when it ends on a
month's last day, so a quarter ending 2026-06-30 reads from 2026-04-01; otherwise from the day after the same day three
months before its end, so a 13-week quarter ending 2026-08-01 reads from 2026-05-02), which the `macro` step
fetches; with fewer than 14 days a month on record the period has no rate and no share (`no_rate`), and a currency
the collector has no series for is `unknown_currency`. `status` says why a row has no share or growth. The migration's
header names every column.

`outside_reports` holds each published company's `tracking/<T>/outside.csv` rows as written: outside sources' reports
on its outside topics, labelled outside and never checked; `shown` says whether investing's page rule shows it today
(published within 400 days, the newest three of its topic).

### The news log

The same step keeps a permanent log of what was filed and reported about the names you track. Nothing new is
collected for it: it is built from the 8-Ks the earnings step already stores (`current_reports`), the news wire
(`news_wire`, which itself keeps only 14 days) and the headline feed (`news_headlines`). `news_log` has one row per
item and name:

- `symbol`, `date`: the name, and the filing date of an 8-K or the UTC day a story was published.
- `tier`: `primary` for the company's own 8-K and for its own release (a story published on Business Wire, PR
  Newswire, GlobeNewswire or SEC's site); for any other story, `tier1` when its outlet is on your list, else
  `tier2`.
- `kind` (`filing` or `news`), `outlet` (`SEC` for a filing, else as the source names it), `headline`, `url`.
- `outlet_name`: the outlet's name where the source wrote its web address: `Reuters` for `reuters.com`,
  `Business Wire` for `www.businesswire.com`, for the ten outlets below and the four release sources; any other
  outlet as it is stored. It is worked out when the view is read; nothing is stored for it.
- `accession`, `items`, `amended`: a filing's accession number, its item numbers (`2.02,9.01`) and 1 for an 8-K/A.
  An amendment is its own row; the filing it amends is never changed.
- `first_seen`: when the row was written (UTC).

A filing's headline is written by code from its item numbers and a fixed table of SEC's item titles, shortened:
`8-K: 2.02 Results of operations; 9.01 Financial statements and exhibits`. An item the table does not name is its
number alone. A story's headline and outlet are kept as the source wrote them; no summary or article text is kept.

A name is tracked when it is held in the `brokerage` account of `[allocation.accounts]` (its money market fund left
out; no other account is read), when its figures ledger (`tracking/<TICKER>/metrics.json` in the investing folder)
says `active`, or when it has a research status file there (`research/pipeline/<TICKER>.json`), unless its ledger
says `archived` while that status file's exit is closed (or the file cannot be read). A name you archived and
later flag again has no closed `exit` in its status file any more, so it is logged again although its old ledger
still says `archived`. Nothing is logged for any other name, and a story naming several tracked names gives each its
own row.

A name you have sold out of is logged for 90 days after you decided the exit, and then no longer. That is a name the
brokerage has no shares of (a position the feed still lists with a quantity of zero is not shares) whose `exit` record in its status file is closed, or still stands (decided, the shares gone,
`close` not yet run). Inside the 90 days it is logged even though its ledger says `archived`; from the 90th day it is
not, whatever its ledger or status file says. The days are counted in UTC from the record's `decided` time: not
from the day it was closed, nor from the last sale, so an exit closed weeks after it was decided has that much
less than 90 days of logging left. A name
the brokerage still has shares of is logged whatever its exit says, a cancelled exit changes nothing, and neither does an
exit whose `decided` time or whose file cannot be read. With no `brokerage` named in `[allocation.accounts]` the
collector cannot see that the shares are gone, so only a closed exit ends the logging. The rows a name already has
stay.

The Tier 1 list is yours:

```toml
[news]
tier1 = ["Reuters", "Bloomberg", "The Wall Street Journal", "Financial Times", "Associated Press", "CNBC", "Barron's", "MarketWatch", "The New York Times", "Axios"]
```

An outlet is matched by name, in any case. The headline feed names an outlet by its web address, so for these ten
an address is read as its outlet (`reuters.com` and `markets.ft.com` are Tier 1 while `Reuters` and `Financial Times`
are listed), and an entry may itself be an address (`"example.org"`). The news wire names its supplier
(`benzinga`), which is Tier 2 unless you list it. A company's own release is Primary whether or not you list
anything: a story whose outlet is `businesswire.com`, `prnewswire.com`, `globenewswire.com` or `sec.gov`, or a
part of one of them (`www.prnewswire.com`). The tier is decided when the row is written: changing the list
changes no row already logged.

The log is a record. A row is written once and never updated or deleted: a wire story revised or pruned later, a
filing listed with other items, a name you stop tracking, none of these changes a row. One item is one row per name:
a filing by its accession, a story by its address, or by its day and its headline in any case, so a story that
arrives from the wire and from the feed is logged once (the Tier 1 source's row when both arrive in one run, else
the first seen). The log starts the day this shipped, with what the three tables held then. The step says `; news
log: N new`; a failure there is named, makes the step `error` and stops nothing else. Data only: a headline changes
no band, score or status, and nothing here says what an item means.

### Checkpoints

The same step keeps, for each decision about a name, what the warehouse showed that day, so that a decision can
later be read beside what was known when it was made. Nothing new is collected for it. `checkpoints` has one row per
event, name and day, and ten kinds of event, each learned from a file the collector already reads:

| `event` | Learned from | Its day |
|---|---|---|
| `research` | the research status file (`research/pipeline/<TICKER>.json` in the investing folder): a `researching` or `reporting` entry of its history that starts a run | that entry's time |
| `audited`, `review` | the same history's `audited` and `review_done` entries | the entry's time |
| `primer` | the primer status file (`research/primers/<TICKER>.json`) once its stage is `primed` | its `updated` time |
| `call` | a line of your picks journal (`journal/picks.jsonl`) | the line's own `date` |
| `enrolled` | the targets file: a name gains an entry with a gate (`tier`, `conviction`, `audited` or `reviewed`); again for a name you sold out of that is back in your plan after a new research run | the day the sync saw it |
| `rescore` | the targets file: a gated entry's `tier` or `target` is not what the name's last checkpoint holds | the day the sync saw it |
| `first_fill` | `transactions`: the first buy of the name from three days before its `enrolled` checkpoint | the trade's date |
| `trim`, `exit` | `transactions`: a sale that left shares, or left none | the trade's date |

A status file's time is turned into its New York day, the day whose close the event saw; the day a sync "saw"
something is the sync's New York day. A second `researching` entry that only re-runs the checks on a draft is not a
second `research`, and neither are the steps of the thesis built with him after Claude's research (`reported`,
`creating`, `drafted_together`; investing decisions.md 2026-12-13). Only the account named `brokerage` in `[allocation.accounts]` is read for trades, weight and
plan; no other account ever is. Whether a sale left shares is read from the replayed holdings (`holdings_daily`) at
the end of its day, so a sale waits one run when that day has not been replayed yet, and a second sale of the same
day that arrives a run late still writes the `exit`.

`enrolled` is dated the day a sync saw the gate, which can be a day or a weekend after you set it and bought. So a
buy up to three days before that date is the first fill, and the next add is not. A name the brokerage already held
at the end of the day before those three days gets no `first_fill`: it was not first bought after its gate. A
`rescore` is measured from the newest checkpoint of the name that carries a tier or a target. What the brokerage
held before those days is read from the replayed holdings; while the replay ends before that day (the positions
feed is behind) the first fill waits for a sync whose replay reaches it.

A name can come back. One you sold out of (its newest `exit` checkpoint is later than its newest `enrolled` one,
or it was in your plan from the start) is `enrolled` again, with its own `first_fill`, when it has a gated entry
and its research status file shows a research run started after that exit: flagged again, researched, called,
enrolled. The entry of a name on its way out is still in the targets file until `close` archives it, and one sold
with nothing recorded keeps its entry; neither is a second enrollment, so without research after the exit there
is none.

Each row holds, as of the event's day:

- `close`, `close_date`: the newest final close on or before the day, and which day it is (a Sunday's event has
  Friday's close). Both are blank while the checker holds that close; an older close is not put in its place.
- `high_52w`, `low_52w`: the highest and lowest final close of the 365 days ending the day, on the same share
  basis as `close` (a split inside the year is taken out; dividends are not). A close the checker holds is left
  out, so a wrong bar cannot become a permanent high.
- `band`, `measures`: the band record's row (`band_history`) for the name on `close_date`: its band, and each
  measure's value, percentile, band and status as JSON. Both are blank when the record has no row for that day,
  or the day's close is held.
  Nothing is worked out again from today's scores.
- `pe`, `revenue_ttm`, `fcf_ttm`: from the newest `valuation_daily` row on or before the day. A value the checker
  was holding when the row was written is blank.
- `metrics`: the newest reported value of each figure you track for the name whose period had ended by the day, as
  JSON (`{"units": {"value": 12.0, "period": "Q3 FY2026"}}`); `{}` when the name has no ledger, or none
  published yet (before your call). A row keeps these for good, so while a name's ledger cannot be read
  (`ledger_problems` names it and nothing of it is published) its events wait for a sync that reads it. The newest value
  is taken among the figure's rows of one period length: its quarters when it has any, else its months, else the
  length of its newest row, so a full year ending the same day as a quarter is never kept as the quarter's figure.

and, as the sync that wrote the row saw them (the warehouse keeps no history of these):

- `weight`: the name's percent of the brokerage (its positions plus its waiting cash); 0 when it is not held, blank
  when the brokerage is not configured or has no positions.
- `target`, `maximum`, `tier`: the name's entry in the targets file, in percent; blank without one.

`seen_at` is when the row was written (UTC).

Checkpoints are a record. A row is written the first time the engine step sees its event and is never updated,
deleted or recomputed: a restated close, a rule that now gives another band, a changed target, none of these changes
a row. `checkpoint_start` holds one row: `first_day`, the day of the first run. An event dated before that day never
gets a row, because what the warehouse showed then was not kept, and a row rebuilt later would be a guess with a
date on it. The names already in your plan the first time the targets file is read are remembered with it, so they
never read as `enrolled`; a later change to one of them is still a `rescore`.

The step writes them last, after the band record, so that an event on a day the step has just scored keeps that
day's band, and says `; checkpoints: N new` (with `, W waiting on a ledger` when events were left for a later sync). A
failure there is named, makes the step `error` and undoes nothing
before it. Data only: a checkpoint says what was shown, never what it meant.

### The 52-week range and earnings-day moves

Two views give a chart of one name its marks. Neither collects anything new; both are rebuilt by the engine step
from `prices` and the checker's open holds.

`price_range_52w` (`symbol`, `date`, `high_52w`, `low_52w`) has one row per final close of every symbol the engine
scores. The two numbers are the highest and lowest final close of the 365 calendar days ending that day, the day
itself included, on that day's share basis: a close before a split inside the year is divided by the split's
factor, so a 4-for-1 split never draws a cliff (dividends are not taken out). A close the checker holds is in no
range, and its split still counts; the held day keeps its row, with the range of the other closes of its year. It
is the same range a checkpoint keeps (`high_52w`, `low_52w`), computed by the same function, so the two agree on
the same prices and holds. A checkpoint is a record of what was shown; this view is rebuilt, so it follows a close
that is restated or a hold that opens or clears later, at the next engine run. The engine step rebuilds it from
`prices` each run and rewrites only the days that changed.

`earnings_reactions` (`symbol`, `report_date`, `time_of_day`, `move`, `market_move`, `reaction_date`) has one row
per earnings report, every report listed. `reaction_date` is the session that first traded on the report:

| `time_of_day` | `reaction_date` |
|---|---|
| `before_open`, `during` | the report day itself, when the name has a final close that day |
| `after_close` | the name's first final close after the report day |
| blank (only the day is known) | read as after the close: the next final close |

`move` is that close over the name's final close before it, less one, as a fraction (0.012 is up 1.2%; kept to six
places), on the reaction day's share basis: a split on that day is taken out, a dividend is not. `market_move` is
the market fund's (`[benchmarks] market`, SPY) between the same two days, computed the same way. Both come from
final closes, not from `price_moves`, which keeps drops only, so a report whose day rose a little has its move.

**`move` is blank only when a close is missing or held**: no session has traded on the report yet (`reaction_date`
is blank too), the name has no close before the reaction day, or the checker holds either close (a held close is
never moved from or to, and an older close is not put in its place). `market_move` is blank when the fund lacks
either close or one is held; a hold on the name's own close does not blank it. The move is measured from the
name's close before the reaction day, which is the session before unless the name has no bar for that session.

The engine step builds the three computed columns for every symbol it scores and rewrites only the rows that
changed; the view lists `earnings_events` itself, so a report is there before its row is built, and a name the
engine does not score is listed with blanks. A built row is shown only while the report's time of day is the one
it was built for: if the earnings step learns the time later, the row is blank until the next engine run, never
the move of the other day.

## Market history

What the S&P 500 has done before, measured: one long record and the statistics a page about it would show, each
with how many cases it rests on. Nothing here is about your accounts, and nothing is a forecast: the views carry
data only, no wording and no verdict.

The `market` step of `fdc sync` keeps three sources. Each is on its own, so one that fails is said in the step's
message and the others, and everything already stored, stay:

| Source | What | How often |
|---|---|---|
| S&P 500 closes (`^GSPC`, Yahoo through yfinance) | the price index as traded, no dividends, every session since 1927-12-30, in `market_index_closes` | the whole record once, then the last 30 days at each sync (from the newest stored close, when that is older) |
| FRED | the 10-year yield and the 3-month bill by month (`GS10`, `TB3MS`), their daily spread (`T10Y3M`) and NBER's recession months (`USREC`), each from its first month, in `macro_observations` | each whole record once, then the last 400 days (from its newest stored observation, when that is older); needs `FRED_API_KEY`, and without it only this part is skipped |
| Robert Shiller's monthly file | price, dividend, earnings, CPI and CAPE by month since 1871, in `shiller_monthly` | found on shillerdata.com and read again once the last read is 25 days old |

If his file cannot be fetched, the step says so and keeps the months it has. Download `ie_data.xls` from his page
and drop it into `inbox/`: the market step reads it at the next sync and moves it to `inbox/processed` (the other
inbox readers leave a file of that name alone, and `fdc import` of one kept anywhere else tells you to drop it
there). A copy that ends before the months already stored is an older one: it is moved without being written,
since its own last months had no dividend yet and would empty the figures filled in since.

A sync that has not run for a while leaves no hole: each source is read again from where its stored record stops.
A close of zero or less is never stored, and the step's message names its day.

The `derive` step then rebuilds nine views from those sources, and from nothing else:

| View | One row per | Columns |
|---|---|---|
| `history_stats` | statistic | `tab`, `slice`, `horizon`, `basis`, `n_windows`, `n_independent`, `n_up`, `median`, `mean`, `best`, `best_from`, `worst`, `worst_from`, `share_down`, `span_start`, `span_end` |
| `history_midterm_path` | session of a midterm year | `day_index`, `median`, `p25`, `p75`, `n`, `this_year` |
| `history_drawdowns` | fall of 10% or more from a record close | `peak_date`, `peak_close`, `low_date`, `low_close`, `depth`, `days_to_low`, `recovery_date`, `days_to_recover`, `name`, `source` |
| `history_drawdown_paths` | session of a fall | `peak_date`, `day_index`, `ret` |
| `history_drawdown_odds` | pair of depths | `from_depth`, `to_depth`, `reached`, `went_on`: of the finished falls that reached the first depth, how many went on to the second |
| `history_cape_fifths` | fifth of the CAPE readings | `fifth`, `cape_low`, `cape_high`, `basis`, `n_windows`, `n_independent`, `n_up`, `median`, `mean`, `best`, `worst`, `span_start`, `span_end`: the real total return a year, over the ten years after; the span is the fifth's first and last starting month |
| `history_cape_returns` | month that has a CAPE and ten years after it | `month`, `cape`, `ret_10y_real`: the same real total return a year, month by month: the points of a scatter of starting CAPE against the next ten years, which the fifths sum up |
| `history_events` | Fed turn, yield curve inversion or recession | `kind`, `event_date`, `end_date`, `ret_3m`, `ret_6m`, `ret_12m`, `months_to_recession`, `ret_to_recession`, `peak_date`, `low_date`, `depth`, `low_before_end`, `source` |
| `market_today` | index | where it stands at its newest close: the day's and the year's return, the record close and the distance from it, the 52-week high and low, sessions since the last record, the election cycle's year and vote day, the newest CAPE and its fifth, the yield curve, the Fed's last move and its target range |

Three plain views sit beside them: `history_index` (every close), `history_index_monthly` (each month's last
close) and `history_cape` (the months that have a CAPE).

How to read a row of `history_stats`:

- Every return is a fraction (0.0123 is 1.23%), kept to six places. `basis` says what it is measured on: `price`
  (the index's daily closes, no dividends), `total_return` (Shiller's monthly price with dividends put back, before
  inflation) or `real_total_return` (the same after CPI). The holding periods of a year and longer are a yearly rate.
- `n_windows` is how many windows were measured and `n_up` how many rose. Where a window starts on every day or
  every month (the returns after a record, the holding periods), neighbours share most of their days, so
  `n_independent` counts the windows that do not overlap; where each case is one event the two are the same. Read
  a small `n_independent` as a small sample.
- `best_from` and `worst_from` say where the best and the worst window began, `span_start` and `span_end` what
  data the row covers. `share_down` is the share of the windows that ended lower.
- `tab` is one of `cycle`, `season`, `highs`, `holding`, `rates`. Falls and valuation have no row here: they are
  the `history_drawdown*` and `history_cape_*` views.
- A window that is not over is no case, and a statistic with no case has no row: nothing is measured to "the
  newest close so far".

The daily statistics begin with 1950 and the Shiller ones with 1871. The closes from 1927 are there so that a
record is a true one: the high of September 1929 was not passed until 1954-09-22, so the falls listed are the 25
(as of November 2026) that began at a record close from 1955 on. A fall still going is listed with no recovery
date and is left out of `history_drawdown_odds`.

Two small seed files carry the only words in this feed, each row with the address it was checked against:
`seeds/drawdown_names.csv` names a fall by the month of its peak ("1987 crash", "2008 financial crisis"; a fall
nobody names has none), and `seeds/fed_turns.csv` lists the Fed's turns: a first cut after at least two hikes, or
a first hike after at least two cuts, each dated by the FOMC's statement, from 1994, when the Committee began to
announce its changes. An inversion is a month whose 10-year yield is under the 3-month bill's, and two inverted
stretches less than a year apart are one episode; a recession is NBER's, as FRED's `USREC` dates it, with the
index's highest close in the twelve months up to the end of the recession's first month and its lowest close
from that high to twelve months after the recession ended. Every definition is spelled out in
`docs/market-history.md` and in the header of `derive/market_history.py`.

```bash
fdc sync --only market,derive
fdc query "select peak_date, low_date, round(depth * 100, 1) as pct, recovery_date, name from history_drawdowns order by peak_date"
fdc query "select slice, n_windows, n_up, round(median * 100, 1) as median_pct from history_stats where tab = 'cycle' and horizon = 'cal_year'"
fdc query "select * from market_today"
```

## Exposure figures

Every `derive` run also publishes what a portfolio page can show without doing its own arithmetic. Two views,
both read-only to everyone else, both rebuilt from scratch each run:

`exposure_figures` holds five figures for the two Fidelity accounts, from `[allocation.accounts]`, the targets
file and the funds' published weights:

| `figure` | `base` | what it is | `line_pct` |
|---|---|---|---|
| `top_three` | `brokerage` | percent of the brokerage in its three largest holdings | the plan's three largest targets |
| `sector_spread` | `brokerage` | the plan's sector shortfall: the sum over sectors of the plan's stated share less the share held, never below 0 per sector (the share of the brokerage that would have to move into the sectors the plan wants more of; a plan under 100% leaves its unassigned room against no sector, and the note says how much) | 0: the gap is the line |
| `stacked` | `fidelity_rolled_up` | the largest single company across both accounts, held directly and through the funds | none |
| `ai_capex` | `brokerage` | MSFT + NVDA + AMZN + GOOGL, direct and through funds, as a share of the brokerage | their combined plan target |
| `crash_cost` | `fidelity_rolled_up` | dollars a published market fall would take off this allocation, in `usd` | none |

Five things about them are deliberate:

- **One base, never mixed.** The same holdings answer differently on each: a name that is a large share of the
  brokerage is a much smaller share of the two accounts rolled up, and the rolled-up book's own largest names
  can be different names. A figure read against the wrong base is a wrong number, so each row carries its own.
  `base` says which book a figure is, and a consumer must compare it only against that base's line.
- **Only the accounts at this institution.** Every figure is built from the configured accounts the warehouse
  records as Fidelity, so another broker's account added to `[allocation.accounts]` cannot reach a figure. The
  owner's rule: a household total may include a trading account, concentration math may not.
- **A floor says it is one.** `stacked` and `ai_capex` read fund constituent weights, so they publish the measured
  `coverage_pct` and set `look_through_complete = 0` while the holdings on file cover only part of the funds - the
  value is then a floor. The other three read no constituent weight, so they are complete and carry no coverage.
  A holdings file that sums OVER 100% is the opposite case - it counts something twice, so the figure it makes is
  too big, not too small - and those two then publish NO value, only the measured coverage and a `note` saying
  why. A consumer that draws an incomplete figure as "at least x" would otherwise assert the wrong direction.
- **Every note says where the figure came from.** `positions_latest` is per-account newest, so one account's feed
  can stop while another stays current; the `note` ends with the positions date the figure rests on and names any
  account behind it. A run that cannot rebuild a figure keeps the one already published - a read that found
  nothing is not a book that holds nothing - and writes that into the note too, so a figure from an earlier day
  is never read as today's.
- **No invented line.** `line_pct` comes from the targets file, so it moves when the plan is revised. It is NULL
  where the plan draws no line, and a consumer should say so rather than show a threshold nobody set.

`trading_days` answers the price question a consumer in another repo cannot answer for itself: `day` is an NYSE
trading day by rule (`check/calendar.py` writes the raw table, so no day the calendar rejects can get in) that
also has at least one `final = 1` bar, with `final_bars` counting them. `prices.final = 0` marks a bar fetched
before its close, and the newest date is exactly where one lives - so **read closes from `trading_days`, or filter
`prices` on `final = 1`**, and a partial bar can never be read as a close.

## Claude Desktop

```bash
fdc mcp --print-config
```

Paste the printed block into `claude_desktop_config.json` (Claude Desktop: Settings, Developer,
Edit Config), restart Claude Desktop, and ask it anything about your portfolio. The server is
read-only: it opens the database in read-only mode and refuses anything but SELECT.

Claude Code needs no setup: the database is a file, and `fdc query` works from the terminal.
`AGENTS.md` gives coding agents the rules and says which doc in `docs/` covers what.

## Scheduling (Windows)

```powershell
.\scripts\schedule_sync.ps1          # at logon (+20 min) and daily at 08:30, 17:00 and 20:30
.\scripts\schedule_sync.ps1 -Remove
```

The task runs on battery too. A start that arrives while a sync is running waits for it to finish, so a
job that writes files the collector reads can end with `Start-ScheduledTask "FinancialDataCollector Sync"`
and know a sync will read them.

The checker has a backstop task of its own, for a day the sync did not run:

```powershell
.\scripts\schedule_check.ps1          # daily at 07:00: fdc check
.\scripts\schedule_check.ps1 -Remove
```

Logs go to `%LOCALAPPDATA%\financial-data-collector\sync.log`. On macOS/Linux use cron or launchd
to run `fdc --root /path/to/repo sync`.

## A workbook per name

The last step of every sync, `workbook`, writes one Excel workbook per name, `<SYMBOL>.xlsx`, to the folder
`[workbook] dir` names. With none named that is `%LOCALAPPDATA%\financial-data-collector\workbooks` on Windows
(`$XDG_DATA_HOME` or `~/.local/share` elsewhere): outside every repo, because a workbook holds your own trades. Set
`enabled = false` under `[workbook]` to turn it off. It needs no Excel and no extra package: the file is written
with Python's standard library.

A name gets a workbook from the primer stage on: when it has a primer that landed, a figures ledger, a call of
yours in the picks journal, a place in your plan (a gated entry of the targets file, now or at an earlier
checkpoint), or a position in the account named `brokerage` in `[allocation.accounts]`. A ticker spelled like
one of Windows' device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`-`COM9`, `LPT1`-`LPT9`) gets none, because no
file can carry that name; the step's message says so. No other account is read, for a name, a trade or a weight, and no
account's name or number is written anywhere.

| Sheet | Holds |
|---|---|
| Summary | the day it was built, the newest close, the 52-week high and low, the band, the tracked figures' newest values; each row says the day its value is of |
| Statements Q, Statements FY | the newest 12 quarters and 5 years of `statement_lines`, one row a period, oldest first |
| Figures | the company's own figures, one column a period |
| Guidance | each range the company gave, by date |
| Market | a row a month: the month's last close, the 52-week range, the P/E of that close, and the band and the P/E's percentile from the band record |
| Events | checkpoints, earnings reports with the day's move and the market's, the company's filings and releases, your fills |
| News | the news log, newest first |
| My record | your journal call (date, add or pass, the band and close you saw), your buys and sells, each review's verdict word |

Every sheet is one table: a frozen header with a filter on it, numbers as numbers and dates as dates. On the two
statement sheets the operating margin, the free cash flow margin and the year-over-year growth of revenue and of
operating income are **Excel formulas over the value cells**, so they follow an edit you make in a copy; growth is
there only where the same period a year earlier is on the sheet. **Sorting a statement sheet breaks its growth
columns**: a growth formula points at the cell of the row a year earlier, and a sort moves the rows without
rewriting the formula. Filter those sheets, or sort a copy pasted as values. The margins point only at their own
row and survive a sort.

The closes on Market are as traded, not adjusted. Its two P/E columns have two sources and say so. `P/E (close
day)` is the P/E of that row's own close, from `valuation_daily`, so every month has it. `Band` and `P/E percentile
(as recorded)` come from the band record (its newest day of that month, named in `Band as of`), so a month before
the record began has neither: nothing is worked out for a day that was not recorded. The percentile is of the P/E
the record saw on its own day, which is the close day's only when the two days are the same. No sheet says what
stage a name is at; that is the app's to say.

On Figures, the `List` column says `proposed` on every row of a ledger whose list of tracked figures you have not
confirmed yet, and `archived` on the rows of one you archived. It is blank for a confirmed list in use.

**Before your own call on a name** (a line of the picks journal), its workbook holds nothing of a thesis, a brief,
a red-team report or a suggested score. Figures is only the primer's fact-checked data block, My record is one
line saying why it is empty, a checkpoint shows no tracked figures and no review shows its verdict. After your call
the ledger takes the block's place on Figures, and a checkpoint or review dated before the call still shows
neither. A name already in your plan (a gated entry of the targets file) with no journal line counts as past its
call; a name you merely hold does not. Your reason and your two scores are never read, so they are never there.

A workbook is a view: it is rebuilt whole on every sync and never read back, so an edit you make in one is lost at
the next sync (edit a copy). The step's message is `workbooks: N written, M left`. A name is left when its file
could not be replaced, most often because it is open in Excel: the old file stays as it was, the message names the
symbol, and the next sync writes it. A name left never fails the sync, whatever went wrong with it. Nothing
deletes a workbook, so a name that stops qualifying keeps its last file.

The step runs after the engine, so a workbook holds the band day, the checkpoints, the 52-week ranges, the
earnings-day moves, the ledger and the news log that same sync wrote. It has no gate of its own: when the engine is
skipped (its check did not pass), the workbooks are still written, from those tables as they last stood. A close
the engine has not reached then shows the newest 52-week range before it: on Summary under that range's own day,
on Market in the month's row, which is dated by its close.

## Feeding another app

`fdc export --dir <folder>` writes `prices.json`, `dividends.json` and `fundamentals.json` (the shapes the
investing cockpit in this warehouse reads). Set `[export.cockpit]` in `config.toml` to do it on every sync.

## Other brokers and sources

`fdc connect snaptrade` covers 35+ brokerages and `fdc connect simplefin` covers banks, cards and loans, each
with a key you hold yourself ([docs/connections.md](docs/connections.md)). Fidelity's positions CSV is the
file route. A second adapter ingests the JSON produced by a SnapTrade-based export (see `config.example.toml`,
section `sources.snaptrade`); it is skipped when the folder does not exist. Adding another file format means
writing one adapter that returns `models.Snapshot`; see `src/financial_data_collector/adapters/`.

## Privacy

`data/`, `inbox/`, `config.toml`, `.env` and `watchlist.txt` are gitignored. The test suite fails if
git ever tracks a database, a CSV outside the synthetic fixtures, or an env file. Account numbers in
Fidelity exports are discarded on import and never stored. Connection keys live in your computer's key
store, never in the repo; account numbers and service ids from a connection are never stored, and bank
transactions are never requested.

Output is colored and tabular in a terminal and plain text in logs and pipes; set `NO_COLOR=1` to force plain.

## Development

```bash
.venv\Scripts\python -m pytest       # fast, offline
```

MIT licensed. Built for one person's Fidelity book first; issues and adapters for other brokers are welcome.

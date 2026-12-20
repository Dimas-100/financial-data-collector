# Changelog

## Unreleased

- `AGENTS.md` is an index again (2026-12-20): the rules with their reasons, the hazards, the commands and which doc to
  open. The per-module layout, the tables and views, the market history's definitions and the return line moved, word
  for word, to one doc per subject under `docs/`. Dropped: the list of migrations (each file's header says what it
  does) and the notes tying the chart levels to the retired swing desk's copy.

- A name held after a broken review gets no new money (2026-12-13; investing's reviews together design,
  `docs/superpowers/specs/2026-12-13-reviews-together-design.md` §4.7): `derive/exits.py` also reads each research
  status file's `after_review` (`Exits.held`: `choice` hold or trim, `cleared` empty), and the split gives such a
  name no line, the note `held` and `held` as its `gate` in `allocation_targets`, right after `exiting`
  (`GATE_CODES`, keyword `held_after`; migration 0065 lets the column say it). An open proposal with a line to a held
  name, or a `held` note for one a later review cleared, is made again. Checkpoints skip a history entry that records
  his answer on a finished review (`disputed`, `decided`, `reclassed`): it is no second review (`NOTE_KEYS`).

- Checkpoints read investing's new research stages (2026-12-13; investing decisions.md 2026-12-13, "Thesis
  together"): a `reporting` entry (Claude's own research) starts a run as `researching` does, and `reported`,
  `creating` and `drafted_together` (the thesis built with him) are steps of that run, not new starts
  (`RESEARCH_RUN`, `RESEARCH_STARTS` in `derive/checkpoints.py`). `audited` and `review` are unchanged.
- Key metrics, the collector's side (2026-12-13, migration 0064; investing design 2026-12-12, "key metrics", 6.2 and
  6.3). A version 2 metric list's plan is now published as written: `ledger_metrics` (each metric's `why`, `ties`,
  `retired`), `ledger_peers` (each rival named, with its `note` verbatim) and `ledger_outside_topics`; a plan entry that
  breaks a rule is a problem line, never a blank ledger. A rival's folder (`role: peer`) is published only while an
  active tracked list that is itself published names it, whether or not his call has reached the rival (its filed
  figures are public facts), and then publishes only its figures and the metric definitions that label them; a rival
  folder nobody names publishes nothing. The new view `peer_comparison` sets each rival's lines against ours period by
  period (paired by the day the period ends, within 10 days), with each side's own growth in its own currency and, for a
  share entry, the share among the named companies only. A rival reporting in another currency is turned at the period's
  average rate from FRED (`DEXDNUS`, `DEXUSEU`, `DEXUSUK`, `DEXJPUS`, `DEXSZUS`, now fetched by the `macro` step;
  `derive/currency.FX` says which way FRED quotes each): the mean of the daily rates over the period's N months (whole
  calendar months for a period ending on a month's last day; otherwise from the day after the same day N months before
  its end, so a 13-week quarter ending early in a month keeps its first month), at least
  14 days a month, else no share (`no_rate`), never an estimate. A rival reporting by another length of period than ours
  is `span_mismatch`; a rival line that is guidance, or a margin entry's measure not in percent, is a problem line. A
  list that reads, with only plan, rival or outside problems, never holds a name's checkpoints. `outside_reports`
  publishes each published company's `outside.csv` rows as written, labelled outside and never checked. All five are
  written in the same transaction as `company_figures`.

- Small bets: the speculation cap reads the base the targets file names (2026-12-12, migration 0061; investing
  decisions.md 2026-12-12, "small bets"). The targets file's `speculation` section may now say `of` ("household", the
  default for an older file, or "brokerage"; anything else drops the section with a problem line) and list
  `also_counted` brokerage entries (a small name with its own target that also counts toward the cap; a counted
  name that is not a brokerage entry is a problem line and left out). `speculation_members_raw` gains `base` and holds
  the counted names beside the section's own; `speculation_share` keeps its columns, adds `base` and `base_total`, and
  its `share` is now market_value / base_total. With base "brokerage" the base is the Fidelity brokerage account's
  value that day (holdings at the close plus cash, the figure `position_share_daily` calls account_total) and only
  that account's holdings of the members count; `household_total` stays the household.

- An ADR is a company, never an ETF (2026-12-12, migration 0059). TSM (Taiwan Semiconductor's ADR) was typed `etf` on
  its first sync by the SEC step's old rule, which looked for us-gaap facts only and read an IFRS filer as having none;
  an `etf` is never fetched again, so the type stood: no filings, earnings, sector or statements, and Claude OS showed
  it as a fund. Migration 0059 puts every `etf` with a CIK of its own and no benchmark mark back to `unknown` with no
  SEC fetch on record, so the next sync's SEC step types it by today's rules (an IFRS filer is a `foreign_filer`; a
  trust SEC has no facts for is an `etf` again, one request). And the SEC step no longer guesses `etf` for a security
  whose description names a depositary receipt (ADR, ADS, American Depositary, New York Shares) when SEC gives no
  company or operating facts: it is a `foreign_filer`.

- Share splits and the missing years of a capex line (2026-12-12, migration 0058). (1) After a split a company's
  filings restate the share counts of the periods they repeat, but a period last carried by a filing before the split
  stays on the old basis, so share counts and EPS were not comparable across years (a 10-for-1 split left one year at
  a tenth of the next). `value` still reads as filed; `company_lines` and `statement_lines` gain `split_factor` and
  `value_split_adjusted` at the end, from splits found in the filings themselves: the same period's weighted average
  share count filed before and after a split differs by its ratio (`share_splits`, a new view). (2) NVIDIA's 10-Ks of
  fiscal 2013 to 2021 tagged their capex line with a concept of their own, which SEC's company facts leave out; its
  annual capex is now read from the 10-Ks' statements of cash flows (`collectors/reports.py`), back as far as the
  reports step's seven-year window reaches, and the reports step reads the older pages of SEC's filings list.

- Statement checks (2026-12-12, migration 0057; nothing stored). The checker now holds statement lines that cannot be
  right and warns on ones that look wrong, for `company_lines` and `statement_lines`: `repeats` (a flow repeated to the
  dollar for three or more years: carried over, not reported), `scale` (a figure 500 times off both steady neighbors,
  never a zero) and `years` (wrong or shared fiscal-year labels), each holding one period's figure and never a
  valuation; and, on held names and the candidates the collector bands, the warnings `arithmetic` (gross profit; total
  assets against liabilities plus equity, one way only), `coverage` (missing core lines; banks, insurers and real
  estate spared gross profit and operating income; `[check.coverage_skip]`, whose items must be line items: an unknown
  one is a config error) and `annual` (revenue, net income and operating cash flow against Yahoo's, at 2%). New
  `[check]` keys `repeat_min`, `repeat_years`, `scale_factor`, `scale_neighbors`, `arithmetic_tolerance`,
  `annual_warn`. New view `open_findings`; `warehouse_freshness.last_full_check`. `prices2` survives Tiingo's
  free-tier limit (50 requests an hour, spent by the prices step just before the check, which can leave Tiingo
  refusing every close): it falls back to Alpaca (raw, never for mutual funds), stops asking a provider after a 429,
  401 or 403, and reports every close no second source answered in one warning.

- New views `company_lines`, `open_holds` and `warehouse_freshness` (2026-12-11, migration 0056; nothing stored): every SEC
  line item by symbol with its filing, first-filed date, XBRL concept and currency (`value` is always dollars; `currency` is the filing's own
  currency, `EUR` for ASML, whose euro figures are converted at FRED's rate), blanked by the checker's open holds the way `valuation_latest` is; every open hold; and
  the last good sync of any step (`last_ok_sync`) and of the `sec` step that shapes the statements (`last_ok_statements`), so a
  fresh prices step cannot hide a failing statements step. For the investing repo's partner skills.

- A business beside its price, and two errors in past valuations (2026-12-11, migration 0054). (1) `financials_ttm`
  dated a period by the LAST of its lines to be published, so one unused line first tagged in a later year's filing
  held the whole period back: 396 of 1,605 company-periods since mid-2021 sat unused for over 45 days, and
  `valuation_daily` put old earnings under newer prices (Microsoft's March 2025 figures for a year). A period is now
  dated by revenue, net income and operating cash flow (`migrate.TTM_HEADLINES`), and a period restated late never
  replaces a newer one. (2) A share count restated by a filing after a split was scaled for that split twice, so a
  name's multiples were 10 or 20 times too high for a quarter or more around it (Amazon and Alphabet 2022, Nvidia
  2023-24, Netflix 2025 among them). The count's basis is now the day of the filing it was read from
  (`shares_filed`). Both fed the five-year percentiles; `band_history` is a record and keeps what it recorded.
  (3) New views `business_price`, `valuation_ranges`, `forward_earnings` and `earnings_mix`.

- The Portfolio page's data, after the audit of 2026-12-02 (branch `fix/portfolio-data`). (1) Prices: Tiingo answered
  the 17:00 run with the day before and stopped after ~50 symbols, so the rest sat a session behind
  while Alpaca's bars had the day's final close; the prices step now fills any exchange-traded symbol still without
  the last completed session's close from Alpaca (as traded), stops asking Tiingo after its first 429, names every
  source switch and is `warning` when a close is still missing. FXAIX's 2026-07-10 dividend ($0.695, Yahoo), absent
  from Tiingo's row, is put back from `seeds/dividend_fixes.csv`. (2) The `ingest` step says how old Fidelity's
  export is and warns at two closes behind. Plaid's export: a `TRANSFER` type and an IRA contribution's `taxYear`
  are read (description `CONTRIBUTION PRIOR YEAR`). (3) The return line (migration 0049, `derive/returns.py`): the
  `portfolio_returns`, `portfolio_return_summary` and `portfolio_flows_yearly` views (per session, since inception
  and per calendar year, each beside the benchmark with the same deposits). New step status `warning`. (4) After a
  review: only a Plaid row's `TRANSFER` is stored `transfer` (SnapTrade's own stay `other`), a transfer already
  stored as `other` is retyped rather than stored twice, and a stored contribution gains its tax-year tag. (5) A
  fund Tiingo leaves behind the last session gets its missing NAV from Yahoo (live 2026-12-02: three evening
  runs had asked only Tiingo, which had the day before). The 17:00 run stays: the hour was not the cause.

- Gross profit where none is filed, and Lilly's R&D (2026-11-27). Claude OS's Moat tab read no gross margin for
  Lilly, Waste Management and most of Amazon, which tag revenue and cost of revenue but no `GrossProfit`.
  `statements.rebuild` now computes `gross_profit` = revenue - cost of revenue for such a period (annual and
  quarter), `is_derived` 1, `concept` the cost line's, `filed` / `accn` the later input's, `first_filed` the later
  of the two; a filed GrossProfit always stands, and nothing is computed from a negative cost, no revenue or lines
  with different starts. Checked against the warehouse first: where a filer tags all three, revenue - cost matched
  its GrossProfit within half a percent of revenue in 2,115 of 2,183 periods (33 filers); the misses are concept-mix periods (MELI, eBay's old
  years, WDC's differenced quarters) that keep their filed figure. `ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost`
  maps to `research_and_development` at priority 2 (Lilly's R&D line since its 2023 Q3 10-Q; the same values as
  its older `ResearchAndDevelopmentExpense` on every overlapping period). Operating income stays uncomputed: pretax
  less `NonoperatingIncomeExpense` equalled the filed `OperatingIncomeLoss` at only 24 of 34 filers that tag all
  three (NFLX, ORCL, GILD never: their nonoperating line leaves interest out), so Lilly, which files no operating
  line, keeps none. Seed edit and shaper only; no migration, no view column changed.

- The long history of the S&P 500, measured (migration 0048): the feed behind a market history page of seven tabs
  (the election cycle, the seasons, falls and recoveries, after a record, holding periods, valuation, rates and
  recessions). A new `market` sync step, after `macro`, keeps three sources, each on its own, so one that fails is
  a part of the step's message and the stored rows stay: the S&P 500's daily closes (`^GSPC` through yfinance, the
  price index as traded, from 1927-12-30, in `market_index_closes`; the last 30 days again on later runs), FRED's
  `GS10`, `TB3MS`, `T10Y3M` and `USREC` from each series' first month (in `macro_observations`, a tuple
  of their own: `macro.SERIES` keeps its six ids and its three-year first fetch, and both steps share one loop,
  `macro.collect_series`, that scrubs the key), and Robert Shiller's monthly file (price, dividend, earnings, CPI
  and CAPE from 1871, in `shiller_monthly`, read with xlrd, a new dependency). His file is found on shillerdata.com
  and asked for again once the last read is 25 days old; `ie_data.xls` dropped into `inbox/` is read by the market
  step and moved to `inbox/processed`, and `ingest`, `fdc import` and the console's inbox count leave it alone.
  A refresh starts at the newest stored row when that is older than its window (30 days of closes, 400 of FRED),
  so a long stretch without a sync leaves no hole; a close of zero or less is never stored, and an older copy of
  Shiller's file (one that ends before the stored months) is never written.
  `derive` ends with `derive/market_history.py`'s `rebuild`: nine derived tables, each served by a view of its name
  without `_raw` (`history_stats`, `history_midterm_path`, `history_drawdowns`, `history_drawdown_paths`,
  `history_drawdown_odds`, `history_cape_fifths`, `history_cape_returns`, `history_events`, `market_today`), beside
  the plain views `history_index`, `history_index_monthly` and `history_cape`. `history_cape_returns` is one row
  per month that has a CAPE and ten years after it (the points of a scatter of starting CAPE against the next ten
  years), and `history_cape_fifths` the same months in fifths, each with its mean, basis and span.
  Data only: no wording and no verdict; every return a
  fraction to six places; every statistic with how many windows it rests on (`n_windows`), how many of them do not
  overlap (`n_independent`, the greedy count where a window starts on every day or month), how many rose, the
  median, the mean, the best and the worst with where each began, its basis (`price`, `total_return`,
  `real_total_return`) and its span. The daily statistics begin with 1950; the closes from 1927 are there so that a
  record is one against every close (the high of 1929 was not passed until 1954-09-22, so the first fall listed
  peaks in 1955) and 1950 has a prior year-end. A window that is not over is no case, and a statistic with no case
  is no row. Each definition (a Fed turn, an inversion episode, the window around a recession, a fall from a
  record) is in the module's header and in AGENTS.md, "Market history". Two seed files, each row checked against
  its source: `seeds/drawdown_names.csv` (a plain name for 17 of the 25 falls, by the month of the peak) and
  `seeds/fed_turns.csv` (the twelve turns in the FOMC's target since its first announced change, 1994-02-04, each
  dated by the Committee's statement on federalreserve.gov); a slip in either (a row of the wrong width, a date
  written wrong or there twice, an unknown kind) stops the rebuild with a `ValueError` that names the file, and
  `tests/test_market_history_seeds.py` holds their shape. A second sync with nothing new rewrites no row of the two
  source tables or the nine derived ones; the one thing that moves is the `ingested_files` note of each read of
  Shiller's file (kind `shiller`), the clock of its 25 days. Checked on a live run against a copy of a warehouse
  (2026-11-23): the falls of 2007 to 2009 (-56.8%), 2020 (-33.9%), 2022 (-25.4%) and 1987 (-33.5%) match the
  published closing figures to the tenth of a point.
- The checker judges a one-day move on the closes as traded. Its `impossible` check compared stored closes day to
  day, and a yfinance close is split-adjusted as of its fetch, so beside a close fetched before a split, a row
  re-fetched after it steps by the split factor on a day with no split: SNDK (8-for-1 on 2026-11-20) was held for a
  -89% day between a close fetched before the split and the next, re-fetched after it. `check/basis.py` `traded` is
  the checker's own copy of `derive/adjust.traded_closes` (the checker still imports nothing it checks), fed by
  `Store.check_final_bars`, which now also returns `source` and `fetched_at`, and the new `Store.check_splits` (every
  stored bar's splits, final or not: the checker's own query). A real move on a day with no split still holds, now
  stated in traded closes with the stored ones beside them in the evidence (`from_stored_close` /
  `to_stored_close`) when they differ; a split day is still skipped; Tiingo rows and rows with no fetch time are read
  as they are. `tests/test_check_basis.py` holds the copy to derive's closes on the same bars. The open hold clears
  on the next check run that no longer finds it (the checker clears a finding it no longer produces). `gaps` and
  `closes` compare no closes across days and are unchanged.
- A split counted once. yfinance (`history(auto_adjust=False)`) states its closes and dividends split-adjusted as of
  the fetch, so a row fetched after a split already carried it. Every reader that takes a split out (the local
  adjustment, the 52-week range, the reactions, valuation's per-share rescaling) took it out again, and the replay
  and the scoreboard valued pre-split shares at a post-split close: XLK, XLY, XLU, XLE and XLB (2-for-1 on
  2025-12-05) measured every move across the split from half the pre-split close (XLK +113% over a year), SNDK
  (8-for-1 on 2026-11-20) read a +572% day and a 52-week low of 11.80, and a pre-split P/E was divided by the
  split. No stored row is rewritten: `derive/adjust.traded_closes` (pure) puts a yfinance bar back on its traded basis (its close and
  dividend times every later split dated on or before its fetch day, the New York calendar day of `fetched_at`, as
  an evening sync after 20:00 there is already the next day in UTC; a row fetched before the split, a Tiingo row
  and a row with no fetch time are left as they are), and every reader of `prices` in `derive/` and `export/` passes
  a symbol's bars through it once, first, with the symbol's splits from every stored bar (`Store.splits_of`): a
  daytime sync on an ex-date re-fetches the days before it split-adjusted and final while the split's own bar is not
  final yet, so a final-only reader would otherwise miss the split and read a -50% day. The readers: the engine
  (each symbol, the benchmarks, the market fund's reactions), valuation, checkpoints, outcomes, the scoreboard, the
  replay, the workbook and the cockpit's prices.json and dividends.json (a yfinance dividend before a split was also
  divided by it twice there). `Store.prices_series` now returns `source` and `fetched_at` too; `Store.bars_by_symbol`
  replaces `closes_by_symbol` and `price_events` is gone. `tests/test_split_once.py` holds the rule in the source.
  Raw SQL over `prices` (the MCP server's hint says so) still sees stored closes as they are; the checker's
  `impossible` check reads them as traded with its own copy of the rule (the entry above).
- Each stock against its sector fund and the market (migration 0046, view `relative_moves`; stage 2 of Claude OS's
  stock page: the list's day %, the details panel's "today against its sector fund and the market", the performance
  tiles and the market panel). Per symbol the engine scores, one row per window: `1D`, `1W`, `1M`, `3M`, `6M`, `1Y`
  (1 to 252 of its own closes back), `YTD` (from the last close of the year before) and `SINCE_REVIEW` (from the
  last close on or before its thesis's `last_reviewed`, which `derive/thesis_dates.py` reads off investing's
  `theses/<T>.md` frontmatter, read-only). The symbol's return, its sector fund's and the market fund's (the
  `[benchmarks]` funds, each between the same two dates) and three parts that add up to the return: the market's,
  the sector fund's over the market, the company's over its sector fund (over the market when it has none: then the
  sector columns are NULL). Every return is on the held-adjusted final closes `shape.py` reads, so a held close is
  in no window; a window missing a close of any symbol present is left out, and nothing is measured from a held
  newest close. `SINCE_REVIEW` is published only for a name past his own call (`derive/his_call.py`, decision D8, the
  rule the workbook asks): `engine.run` takes `now` for its day, and the sync step passes the one clock it reads
  before the engine (the same its records, split, band record and checkpoints use). The window is optional: when
  reading the theses or his call raises, it is left out of every symbol, `EngineReport.note` says why and the step
  adds that to its message, and the rest of the run is built as usual. A rerun with nothing new writes nothing;
  `EngineReport.relative` counts the rows.
- A position's size in its Fidelity account by day (migration 0045, view `position_share_daily`; stage 2 of Claude
  OS's stock page, its size chart). One row per symbol, Fidelity account and replayed day, from the per-account replay
  (`holdings_daily`, `cash_daily`, back to the first trade): its value at the close, the account's total that day
  (holdings at the close plus cash) and the share, which with the cash make the whole account. Accounts are chosen
  by `accounts.institution` 'fidelity' and named by `account_type`, never by label; an account at another broker is
  in no row and no total, and two Fidelity accounts of one type are taken as one. `basis` says whether the account's
  holdings and cash that day were a statement's, and `unexplained` is 1 on a day `unexplained_daily` has a row for
  the account, so the chart can break its line there. A view only: nothing is stored.
- Each name's share of the household (migration 0045, view `household_shares`; for the stock page's rule 9 panel,
  the speculations' combined share). On the newest day a broker statement exists, each symbol's value in the
  accounts at Fidelity over the replay's household total that day (`portfolio_daily_full`: every account of every
  institution, cash included, the Webull book's too). Both are the replay's, at the same closes, so a statement's
  export-time prices never meet the replay's, and a day only one account sent a statement still divides by the
  whole household. A position at another broker raises the total and never a symbol's value (the investing repo
  keeps the Webull book's strategy trades out of percentage holdings). That day only, and nothing while the replay
  has not reached it. A view only.
- A company's operating margin and revenue growth by period (migration 0045, view `business_periods`, over
  `statement_lines`; for the stock page's business and moat panels). One row per symbol, annual or quarter period
  with revenue, operating income or free cash flow, the three as published, plus `op_margin` (operating income over
  revenue, NULL when revenue is missing or not above zero) and `revenue_yoy` (revenue over the same fiscal quarter of
  the fiscal year before, or the fiscal year before, less one; NULL without a positive prior). The prior must also
  end within 10 days of the same date a year earlier (`figures.YEAR_AGO_DAYS`, the ledger's rule, a test holding the
  two together): SEC's fiscal labels are sometimes a year off, and a label a year apart whose period is not gives no
  growth rather than one measured against the wrong quarter. A view only.
- The averages for the stock page's chart and the distances for its levels table (migration 0044, views
  `moving_averages` and `price_distances`; stage 2 of Claude OS's stock page). `moving_averages` has, per symbol the
  engine scores, the 50- and 200-day on every kept final close (frame `D`) and the 10- and 40-week on every ISO week,
  dated by its last session (frame `W`), simple means of the closes `derive/shape.py` reads: the engine's
  held-adjusted final closes, so a held close is in no average. There is one 200-day: `derive/averages.py` takes
  `shape.AVERAGE_BARS` and shape's arithmetic, and a test holds `close / ma_200 - 1` to `vs_200d` within 1e-9 on the
  same day, a split, two dividends and a held close included. `price_distances` has how far the newest final close
  sits from the 50- and 200-day, the 52-week high and low (`price_range_52w`'s newest row, on its own basis: closes,
  split-adjusted, dividends in, which each row's `basis` says) and the owner's average cost per share in the
  Fidelity brokerage and the Roth (`positions_latest.avg_cost`, accounts chosen by institution and type, never by
  label; a position at another broker adds no row), `distance` = value / close - 1 to six places. Nothing is
  measured from a close an open price hold covers, as the engine holds the price-shape rows then. Built by the
  engine step under its gate; a row already right is not rewritten, a symbol with too short a history simply has no
  average, and `EngineReport.averages` / `distances` count the rows.
- Support and resistance zones and trend lines for the stock page's chart, daily and weekly (migration 0043, views
  `price_levels` and `trend_lines`; stage 2 of Claude OS's stock page). The rule is the swing desk's, carried as a
  copy in `derive/levels.py` (webull commit 216f44eb `webull_api/swingdesk/levels.py`): a pivot is a high or low that
  is the extreme of 5 bars each side; pivots of the last 260 bars within half the 14-bar ATR of each other merge into
  a zone with a touch count; the nearest 2 zones above the last close (resistance) and 2 below (support) are kept,
  `rank` 1 the nearest, with `distance` = the nearest edge over the close, less one (0 when the close lies inside the
  zone, which straddles it). A trend line runs through the last
  two pivot lows when the later is higher (`up`) or the last two pivot highs when the later is lower (`down`), its
  first pivot within 120 bars of the last; unlike the swing desk, a line a close has gone through is kept, with
  `broke_on` (the first such close), so the chart can draw it faded from the break. The same rule runs on the daily
  bars and on ISO weeks folded from them (260 weeks). `tests/test_levels.py` replays the swing desk's seven tests on
  the same bars. Built by the engine step, under its gate, for every symbol it scores that has final `daily_bars`;
  they are split-adjusted, so a level is on today's share basis, and not dividend-adjusted as the swing desk's
  Tiingo bars are, so an older level can differ from its by the dividends since. No price hold applies (the holds
  are about `prices` closes). A row already right is not rewritten, a symbol with too few bars for the rule simply
  has none, and `EngineReport.levels` counts the rows. `daily_bars` now has its one reader in derive/:
  `derive/levels.py`, through `Store.daily_bars_final` (final bars only).
- Figures wait for his call, a name can come back, and one rule says which file is a name's (the last fixes over
  stock lifecycle plans 2 to 5; no migration). **His call first, in the collector too.** `company_figures` and
  `falsifier_watch` are a thesis's falsifiers measured, so a name's `tracking/<TICKER>/` folder is now read only
  once the name is past his own call (decision D8): the picks journal has a line for it dated that day or earlier,
  or it is in his plan (a gated brokerage entry of the targets file now, when checkpoints began, or at an
  `enrolled` / `rescore` checkpoint). Before that nothing of the folder is published, not even a problem row, so a
  name merely held (bought outside the system) shows no figures until it is called or enrolled. The rule is the one
  the workbook already used, moved to `derive/his_call.py`, which both now ask. `figures.run` takes the step's
  clock (`now`), `FiguresReport` gains `waiting`, and the step's fragment adds `, N before his call` when N folders
  were not read. **A name can come back.** A name of his plan that he sold out of (its newest `exit` checkpoint is
  later than its newest `enrolled` one, or it was in the plan from the start) is `enrolled` again, with its own
  `first_fill`, once it has a gated entry and its research status file shows a research run started after that
  exit; an entry that is merely still in the targets file (a name on its way out, before `close`) is not a second
  enrollment. The news log keeps an archived name out only while its status file's exit is closed (or cannot be
  read): flagged again, its closed exit is no longer the file's `exit`, and it is logged again. **One rule for a
  name on disk** (`symbols.ticker_stem`; `exits.status_symbol` is built on it): a research or primer status file
  and a `tracking/` folder are a name's only when a ticker names them, in upper case. The checkpoints and the
  workbook no longer take a close run's `<TICKER>-close.json` or a primer's `<TICKER>.data.json` for a name; the
  figures, the news log and the workbook no longer take a lower-case or stray folder under `tracking/` for a
  ledger (`tracking/brk-b` was read as BRK.B and is not any more); and a metric list that is not JSON, or not a
  JSON object, is no ledger for the workbook (the figures say it in `ledger_problems`, as before). **Nothing
  recorded on a guess.** A checkpoint keeps the name's tracked figures for good, so an event of a name whose ledger
  could not be read that run now waits for a run that reads it instead of being written with `{}`
  (`CheckpointReport.waiting`; the step says `, W waiting on a ledger`). A first fill waits while the replay ends
  before the day it must look at (`Store.checkpoint_replayed_through`), instead of reading an older day as if it
  were that one. A status file's time whose New York day is off the calendar is passed over and no longer stops
  every name's checkpoints, and an exit decided too late to add 90 days to no longer stops the news log.
  **Workbooks.** A name gets one from the primer stage on: his journal calls and the names of his plan are added to
  the primers, ledgers and brokerage positions. A ticker spelled like a Windows device name (CON, PRN, AUX, NUL,
  COM1-9, LPT1-9) gets no file and one note, and `xlsx.write` refuses such a file name on every system. **The
  split.** `split.roster_names` is removed: nothing called it, and the collector counts no names; a reader counts
  from `allocation_targets.gate`. When `config.toml` itself names an investing folder that is not there, the
  step's notes say `exits: the investing folder is not there, none read` (new `Config.investing_named`; a folder
  that is only the default place to look is passed over in silence, as before). A status file whose kind cannot
  even be asked (a refused `is_file`) is one unreadable file, in `derive/exits.py` and in the `split` check, never
  an error. The news log's 90 days were always counted from the exit's `decided` time; the docs now say so, and
  that an exit closed long after it was decided has that much less of a tail.

- A name he has decided to sell out of gets nothing new (stock lifecycle plan 5; migration 0042). The investing repo
  records the decision as `exit` in the name's research status file (`research/pipeline/<TICKER>.json`: `reason`,
  `decided`, `cancelled`, `closed`), and the collector now reads it (`derive/exits.py`). An exit stands while
  `cancelled` and `closed` are both empty; a cancelled one is taken back and a closed one is archived, and neither
  bars anything. While it stands, the weekly split gives any entry of the name no line, gated or not and in whichever
  account, with the new note `exiting` (said after `duplicate`, `hold` and `unknown_rule`, before every other reason);
  its share of the cash goes to the other names within their room. `allocation_targets.gate` says `exiting` for it
  (the column's CHECK is widened by making the derived table again with the same columns and rows; the view is
  unchanged), and a reader counting names against the limit of held names leaves such a row out
  (the collector itself reads no limit and counts no names). An open proposal follows the
  decision at the next run without new cash: one with a line to a name whose exit now stands is made again, and so is
  one that left a name out as `exiting` once its status file shows none standing. `RULES_VERSION` is not raised: with
  no exit on file the split is exactly what it was. The `split` check holds a proposal with a line to an exiting name
  (evidence `exiting_names`), reading the status files with its own code. The news log stops logging a name 90 days
  after its exit was decided, once the brokerage holds none of it or the exit is closed, and until then logs it even
  when its ledger says `archived`; `news_log.tracked` now takes the day. A status file that cannot be read never
  fails the sync: it is read as no exit, changes no open proposal, is counted in the step's message
  (`exits: 1 status file not read`) and named on a proposal made meanwhile; the check warns when it is a line's name.
  Only a file named by a ticker in upper case is a status file, so a close run's `<TICKER>-close.json` is no longer
  taken for a name by the news log (a lower-case file name no longer is one either).

- A workbook per name. A sync has a new last step, `workbook`, after `engine`: it writes one Excel file per name,
  `<SYMBOL>.xlsx`, to `[workbook] dir` (new config table; `enabled = true` by default; with no `dir`, the folder is
  `%LOCALAPPDATA%\financial-data-collector\workbooks`, or its XDG equivalent off Windows: outside every repo). A
  name has one when it has a primer that landed, a figures ledger, or a position in the account named `brokerage`.
  Nine sheets: Summary, Statements Q, Statements FY, Figures, Guidance, Market, Events, News, My record, each one
  table with a frozen, filtered header, numbers as numbers and dates as dates. The statement sheets carry margins
  and year-over-year growth as Excel formulas over the value cells (sorting one breaks its growth columns, which
  point at another row). The writer is new and uses the standard library only (`export/xlsx.py`: a zip of XML
  parts); no dependency was added. A file is written whole under a temporary name and put in place with one
  replace; when the replace is refused (the file is open in Excel) the old file stays, and the step's message,
  `workbooks: N written, M left`, names the symbol. A name that cannot be built or written, whatever the fault,
  never fails the sync or stops the other names. The step runs after the engine, so a workbook holds the tables that
  same sync wrote, and it has no gate of its own: with the engine skipped it is written from those tables as they
  last stood, a close the engine has not reached showing the newest 52-week range before it under that range's own
  day. Market names its two P/E columns by their source: `P/E (close day)` from `valuation_daily` (every month) and `P/E percentile (as recorded)` from the band record (blank before it began). No sheet names a stage.
  Figures marks the rows of a ledger whose list is not confirmed (`proposed`) or is archived. Before the owner's
  journal call on a name its workbook holds nothing of a thesis, a brief, a red-team report or a suggested score:
  Figures is the primer's checked data block only, My record is one line saying why it is empty, and no checkpoint
  shows its tracked figures; a name in his plan with no journal line counts as past its call, a name merely held
  does not. His reason and scores are never read. No account's name or number is written, only the brokerage is
  read, and his share count and cost are on Events and My record only. `read_journal` now also keeps a line's
  `close` (shown on My record beside his call); a `close` too large to be a number is a problem of its line, which
  is skipped, not a failed step. `checkpoints.status_files`, `status_events`, `primer_day` and `brokerage_entries`
  lost their leading underscore: the workbook reads the same files with them. The `export` step is unchanged.

- Two views for a holding's chart (migration 0041). `price_range_52w` (`symbol`, `date`, `high_52w`, `low_52w`)
  has one row per final close of every scored symbol: the highest and lowest final close of the 365 days ending
  that day, on that day's share basis (a split inside the year is taken out), a close under an open price hold left
  out. It is the range a checkpoint of that day keeps, by the same function, now in `derive/range52.py`. It is
  served from `price_range_52w_raw`, a derived table the engine step rebuilds, because SQLite cannot put a year's
  closes on one share basis across a split and the rule for which holds touch a close lives in the engine; a day
  already right is not rewritten, so a sync with no new close writes nothing. The step's message does not change.
  `earnings_reactions` (`symbol`, `report_date`, `time_of_day`, `move`, `market_move`, `reaction_date`) lists every
  earnings report with the session that first traded on it (the report day for a report before the open or during
  the session, the name's next final close for one after the close or with no time on record), how that close moved
  from the close before it, and how the market fund's did between the same two days. The moves are computed from
  final closes, split-adjusted, by the engine step (`derive/reactions.py` -> `earnings_reactions_raw`), not read
  from `price_moves`, which keeps drops only: a report whose day rose a little has its move. A move is blank only
  when a close is missing or held: no session has traded on the report yet, the name has no close before it, or an
  open price hold covers either close. A report is listed before its row is built, and a built row is shown only
  while the report's time of day is the one it was built for. A row already right is not rewritten.

- Checkpoints: a new record (migration 0040), `checkpoints_raw` and `checkpoint_start_raw` with the views
  `checkpoints` and `checkpoint_start`, keeps what the warehouse showed on the day of each decision about a name.
  Ten events, each learned from a file already read: `research`, `audited` and `review` (the research status file's
  history: a `researching` entry that starts a run, `audited`, `review_done`), `primer` (the primer status file once
  `primed`), `call` (a line of the picks journal), `enrolled` and `rescore` (the targets file: a name gains a gated
  entry; a gated entry's tier or target is not what the name's last checkpoint holds), `first_fill` (the first buy
  from three days before `enrolled`), `trim` and `exit` (a sale that left shares, or none, by the replayed holdings). A row
  holds, as of the event's day: the newest final close and its day, the 52-week high and low on the same share
  basis, the band and its measures from the band record for the close's day (blank when the record has no row:
  nothing is recomputed), P/E, TTM revenue and free cash flow (a held value blank), and the newest value of each
  tracked figure; and, as that sync saw them, the weight in the brokerage and the targets entry's target, maximum
  and tier. A status file's time is dated by its New York day. Only the account named `brokerage` in
  `[allocation.accounts]` is read. The first run records the day checkpoints began (`checkpoint_start`), and an
  event dated before it never gets a row; the plan as the targets file first showed it is remembered with it, so
  the names already in it never read as `enrolled`. A row is never updated, deleted or recomputed. The engine step
  writes them last, after the band record, on every path where the engine ran, and its message now ends
  `; checkpoints: N new`; a failure there is named, makes the step `error` and undoes nothing before it.
  A buy up to three days before `enrolled` is the first fill (that date is the day a sync saw the gate), and a name
  the brokerage already held before those days gets none. A close under an open price hold is blank, with its day
  and band, and is in no 52-week range. A figure's newest value is taken among its rows of one period length
  (quarters, else months, else its newest row's), so a year's total is never kept as a quarterly figure. A second
  sale of a day, delivered a run late, still writes its `exit`.

- News log: a new record table and view (migration 0039), `news_log_raw` and `news_log`, keep the filings and
  headlines of the tracked names: a company's 8-Ks with their item numbers (`primary`), and the stories of the news
  wire and the headline feed (`tier1` when the outlet is on the new `[news] tier1` list, else `tier2`). Nothing new is
  collected: the rows come from `current_reports`, `news_wire` and `news_headlines`, so a story stays in the log
  after the wire's 14 days. Tracked names are those held in the `brokerage` account of `[allocation.accounts]` (no
  other account is read), those whose figures ledger says `active`, and those with a research status file
  (`research/pipeline/<TICKER>.json` in the investing folder) whose ledger does not say `archived`. One item is one
  row per name: a filing by its accession (an 8-K/A is its own row, `amended` 1), a story by its address, or by its
  day and headline in any case, so the same story from two sources is logged once; a wire story naming several
  tracked names gives each a row. A filing's headline is written by code from a fixed table of item names (`8-K:
  2.02 Results of operations; 9.01 Financial statements and exhibits`). The default Tier 1 list is Reuters,
  Bloomberg, The Wall Street Journal, Financial Times, Associated Press, CNBC, Barron's, MarketWatch, The New York
  Times and Axios, matched by name in any case; because the headline feed names an outlet by its web address, each
  of the ten is also matched by its address (`reuters.com`). A story published on a press-release wire or on SEC's
  site (`businesswire.com`, `prnewswire.com`, `globenewswire.com`, `sec.gov`, or a part of one) is the company's
  own release and is `primary` too, whatever the list says. The view adds `outlet_name`, the outlet's name where
  the source wrote its address (`Reuters` for `reuters.com`), worked out when read and not stored. A row is never
  updated or deleted. The engine step adds
  the new rows after the figures and says `; news log: N new`; a failure there is named, makes the step `error` and
  stops neither the other records nor the split.

- Company figures: three new derived tables and views (migration 0038) publish the ledger of a company's own reported
  figures kept in the investing folder (`tracking/<TICKER>/figures.csv` and `metrics.json`), read with the collector's
  own code. `company_figures` has one row per current row of a ledger (a row a later row supersedes is left out):
  the metric and its label, kind (`line`, `metric`, `guidance`), unit, period, value or guidance range, the filing it
  was read from, the day it was verified, and whether the metric list is confirmed. `falsifier_watch` has one row per
  watch entry of a metric list: the metric's newest value, or its growth on the same period a year earlier in percent,
  the unit a year-over-year threshold is written in (against the row with the same label a year earlier, `Q3 FY2025`
  for `Q3 FY2026`, ending within 10 days of the same date, and only from a value above zero), its distance from the
  entry's threshold, how many periods of the unbroken run of the newest one or two could be measured (`counted`) and
  how many of those are past the threshold (`beyond`), the falsifier's own words for its bar (`stated`), and `status`
  `ok`, `no_data`, `no_prior_year` or `prior_not_positive`. Growth is worked once, as (value - base) x 100 / base,
  rounded to six decimal places, and that number is the one compared, so a value exactly at its bar is past only a
  bar that includes it. A row in another unit than its metric's is published, left out of the watch and named in
  `ledger_problems`. A metric's quarters are what is watched when it has
  any, else its months, else the periods of its newest row's length (a foreign filer's half years and nine-month
  periods included). It is computed here so that a reader computes no financial figure, and it never says a
  falsifier fired. A folder that breaks a rule publishes nothing for its company and one `ledger_problems` row
  naming the file, the line or path and the field, never a value; the other companies publish. The reader is never
  stricter than the writer of the files: a byte-order mark, CRLF line ends, blank lines and columns in another order
  all read. The engine step rebuilds all three after the scoreboard, rewriting no row that is already right, and says
  `; figures: R rows, W watch, P problems` or `; figures: no tracking folder` (the views are then empty; not an
  error). A failure there is named, makes the step `error` and stops neither the picks, the scoreboard nor the split.

- Statement lines by symbol: a new read-only view `statement_lines` (migration 0037; nothing stored) serves the
  headline statement lines a reader draws, annual and quarterly: the stored `revenue`, `operating_income`,
  `operating_expenses`, `ocf`, `capex`, `cash` and `long_term_debt` rows of `financial_line_items` (`computed` 0),
  each with its fiscal period and the filing in force for it, plus two computed lines (`computed` 1) wherever both
  inputs are stored for the same period: `fcf` = `ocf` - `capex`, the arithmetic the wide views and `fcf_ttm`
  already use, and `revenue_less_opex` = `revenue` - `operating_expenses`, a stand-in for a company that files no
  operating income. A computed line names the later of its two inputs' filings. A company with two symbols gives
  each symbol the same lines. Free cash flow is computed here so that a reader computes no financial figure.
  Every row also carries `concept`, the XBRL concept the figure was read from (a computed row: the subtracted
  input's), and `derived`, 1 when the quarter was differenced from year-to-date or full-year facts (a computed row:
  when either input was). `concept` matters for `revenue_less_opex`: `operating_expenses` is `OperatingExpenses`
  (cost of revenue left out) or `CostsAndExpenses` (every cost), chosen per period, so the line can mean two things
  within one company's history.

- The band record: a new record `band_history_raw` and view `band_history` (migration 0036) keep one row per scored
  symbol per score date, with the band, reasons and measures the `holding_bands` / `candidate_bands` views showed the
  first time that day was recorded (a band a hold blanked stays blank, with its hold ids). The engine step adds the
  day right after a split that returned, a skipped one included, and says `; band record: A new of S` between the
  split and its check; a failure there is named, makes the step `error` and never stops the split check. A split that
  raised records nothing (its band tables may be an earlier run's) and the step says `; band record: not recorded
  (split failed)`; a band whose scores are not on its date is left out and counted (`, L left out`): a day is
  recorded only with the measures it was made from. Each row keeps what its band was made under: `rules_version`,
  the split's `RULES_VERSION` when the row was recorded (now also raised when `holding_band` or the scores' band /
  percentile rule changes), and the `[engine]` `cheap_percentile`, `premium_percentile` and `history_years` in force
  then, which no version covers. A column the band views stop serving raises instead of being recorded blank. A row
  is never updated or deleted and no past day is recomputed: the history starts the day this shipped.

- Daily bars from Alpaca: a new sync step `bars` (after `export`, skipped without `APCA_API_KEY_ID` /
  `APCA_API_SECRET_KEY`) fills the new table `daily_bars` (migration 0035: open, high, low, close, volume, vwap,
  trades, `final`, split-adjusted, dated in New York) for every followed stock and ETF, from 2016 on the first run and
  the last 7 days after that; a stored close that moved more than 0.5% means a split restated the history, and that
  symbol is read again whole. Mutual funds, money markets and crypto are left out. It is chart data for readers
  (Claude OS's Warren Buffett draws candles from it); nothing in derive/ reads it, and `prices` is unchanged. Checked on
  a copy of the live warehouse: 91 symbols, 233,846 bars in 18 s; the next run 1.4 s.

- Opportunity system, review fix: `allocation_targets_raw` is rebuilt without churn. Its rows were compared on
  (account, account type) instead of (account, symbol), so every run deleted and rewrote every row, and a row whose
  account type was NULL was never deleted. Now a row already right is not written and a symbol gone from the targets
  file leaves the table on the next run.
- Opportunity system, review fix: the scoreboard's go-live date is guarded (decision D10). The first build records the
  `[scoreboard] go_live` it used (new record `scoreboard_start_raw` and view `scoreboard_start`, migration 0034: one
  row, `first_go_live`, `recorded_at`, never changed). A later build with another configured date still builds with it,
  but every `scoreboard_lines` row carries `go_live_moved` and the engine step's fragment reads `; scoreboard: D days,
  L lines, go_live moved since its first build`; setting the date back removes both.
- Opportunity system, review fix: the scoreboard no longer reads shares leaving by a row as a loss. An `other` /
  `transfer` row taking shares from a stock's open lots (a transfer out, a merger's departing leg) is a sale at that
  day's close, the shadow selling the same share of itself, coded `left_at_close:<SYMBOL>`; within a week of a reverse
  split such a row still only scales the shares. Shares arriving after go-live with no lot to join (a spin-off) are no
  pick and are said on the picks line, `corporate_unmatched:<SYMBOL>`.
- Opportunity system, review fix: a proposal made under older rules no longer stays open. Each proposal is stamped
  with `split.RULES_VERSION` (new column `allocation_proposals_raw.rules_version`, migration 0033; NULL on proposals
  written before it). An open proposal stamped older, or not at all, is made again on the next run for the same cash:
  the old one becomes `replaced` and keeps its lines. A second run with nothing new still writes nothing.
- Opportunity system, plan 2, task 11: the scoreboard (decision D10). New views `scoreboard_daily` and
  `scoreboard_lines` (migration 0032), rebuilt by the engine step under its gate once `[scoreboard]` go_live and
  benchmark are set and `[allocation.accounts]` names a `brokerage`: per benchmark day, the brokerage's stock purchases
  since go-live against a shadow that buys the benchmark for the same dollars on the same days and mirrors each sale
  (`picks`), the whole account against its own deposits in the benchmark (`account`), and each stock held before
  go-live apart, from its own purchase dates (`legacy`). Dividends count on both sides; funds are in the account line
  only; a split recorded as a row is counted once and is never a free pick; a split only in the prices scales the lots.
  Each line carries data codes (`units_differ:`, `cost_unknown:`, ...). `history.split_recorded` is public (the old
  name kept). The engine step's message gains `; scoreboard: D days, L lines` (or why it was skipped) after `; picks:`.
- Opportunity system, plan 2, task 10: `[scoreboard]` settings and pick outcomes. `config.toml` gains `[scoreboard]`
  with `go_live` (YYYY-MM-DD) and `benchmark` (a symbol), both unset by default and commented out in the example;
  anything else there is refused by name. The benchmark is marked and collected like a `[benchmarks]` symbol, and every
  ticker of the investing repo's `journal/picks.jsonl` joins the universe. New views `pick_outcomes` and `pick_problems`
  (migration 0031), rebuilt by the engine step under its gate: each journal call, add or pass alike, at 6 and 12 months
  against the benchmark on adjusted final closes (start the newest close on or before the call's date, end the newest
  on or before the call's date plus the horizon, clamped to a short month's end; the benchmark over the same two dates;
  `scored`, `not_yet` or `no_prices`), and each skipped journal line by number and field, never its text. The engine
  step's message gains `; picks: S of N scored, P problems` (or why it was skipped) before `; checks:`; a failure there
  is named and makes the step `error` after the split has run.
- Opportunity system, plan 2, task 12: documented why a company that reports shares only per class stays unscored. Visa
  and Berkshire Hathaway file no undimensioned share count, weighted shares or diluted EPS (re-checked read-only against
  the warehouse's `sec_facts`: none since 2010 and 2015), and SEC's company-facts API leaves out per-class facts, so
  `[share_classes]` and `concept_map.csv` cannot help; they read "share count not in its filings". Scoring them needs a
  new feed from the filings' XBRL instance documents. No code change.
- Opportunity system, plan 2, task 9: a plan that sums under 100. The exposure figures no longer say a plan "does not
  add up to 100" when it is short of it (room not yet given a name is allowed); only a sum over 100 is flagged ("over
  100%"). `sector_spread` is now the plan's sector shortfall on the targets as stated (the sum over sectors of planned
  share less held share, never below zero per sector), identical to the old half-gap when the plan sums to exactly 100,
  and with a plan under 99.5 its note says how much is not yet assigned and that it counts against no sector. The
  breakdown's brokerage sector `line_pct` is the stated target share, not rescaled.
- Opportunity system, plan 2, task 8: own volatility. `valuation_scores` gains a fifth price-shape metric,
  `volatility_2y` (two years of daily log returns on adjusted closes, annualised by the square root of 252, a fraction;
  `not_enough_history` without a close 700 days back), and the view `own_volatility` (migration 0030) scores it 3 up to
  25%, 2 up to 35%, 1 above, NULL with no value.
- Opportunity system, plan 2, task 7: facts for the sell side. New view `sell_facts` (migration 0029; rebuilt by every
  split run): for each stock held in a configured account, its weight in the account, the targets file's target and
  maximum with `over_max`, its band and reasons from `holding_bands` (holds applied there), and from the account's open
  lots the share held over a year and the dollars at the rest's share (blank with no open lots: unknown, not zero).
  Data only: no proposal and no wording. `Store.split_positions` also returns `quantity`; `Store.split_lots` reads the
  open lots.
- Opportunity system, plan 2, task 6: candidate bands. New view `candidate_bands` (migration 0028; rebuilt by every
  split run from what the warehouse holds): the overall band, its reasons, `agreed` of `counted` measures, the free-cash-flow
  and operating margin changes and the sector, for every company with scores that no configured account holds. A held
  symbol is never listed; one that stops being held is, on the next run. `holding_bands` gains `agreed` and `counted`
  (`split.band_counts`).
- Opportunity system, plan 2, task 5: the `split` check holds a proposal with a line to a name the targets file bars from
  new money: a gated entry (any of `tier`, `conviction`, `audited`, `reviewed`) whose `conviction` is not exactly `medium`
  or `high`, or whose `audited` is not a `YYYY-MM-DD` date. The message names the symbols, the evidence is
  `barred_names`. The checker reads the file with its own code; review-overdue, premium and the weekly cap are not
  re-checked there.
- Opportunity system, plan 2, task 4: the split reads what D3 needs from the warehouse. `run` hands `plan_split` and
  `destinations` the cash date, each name's earnings report dates (`Store.split_report_dates`) and what the account put
  into each name in the 7 days to the cash date (`Store.split_bought_between`; the 7th day back is outside the week, a
  purchase never counts below zero), so a gated name's review check and weekly cap are live. `allocation_targets`
  (migration 0027) gains `maximum`, `gate` and `reported_after_review`.
- Opportunity system, plan 2, task 3: `plan_split` (pure) applies D3 to gated entries, and only to them. A gated name
  gets no line when its gates bar it (`not_audited`, `low_conviction`, `review_overdue`: an earnings report after
  `reviewed` and more than 14 days old), at or past its maximum (`over_max`), premium (`premium`, nothing rather than a
  half line), at or over target and not cheap, or with no room left inside 1% of the account's base a rolling week, net
  of that week's purchases (`weekly_cap`). Every name below target fills first; a cheap gated name then builds toward its
  maximum with what is left (`build`); a line says `weekly_cap`, `at_target` or `band_top` for what stopped it. New keywords
  `day`, `reports`, `bought` on `plan_split` and `destinations`, and `entry_gate`, `review_overdue`,
  `reported_after_review`. An entry without gate fields splits exactly as before. Until task 4, `run` passes no earnings
  dates or purchases, so a gated entry's review is not checked and its weekly cap nets nothing.
- Opportunity system, plan 2, task 2: negative trailing free cash flow can never read cheap. A `p_fcf` score with no value
  now says exactly why (`no free cash flow figure`, `no market cap`, else `free cash flow not positive`), and
  `holding_band` turns a cheap vote into `usual` with the code `fcf_not_positive` when the reason is the last one.
- Opportunity system, plan 2, task 1: `read_targets` reads the gate fields `tier`, `conviction`, `audited` and `reviewed` into
  `TargetEntry` (`gated` when any is present). A value not exactly spelled is dropped and named by field in `problems`; a
  gated entry without `max` has its target as its maximum.
- The book breakdown for Mr. Buffett's book page (claude-os spec 2026-11-08). New view `exposure_breakdown`
  (migration 0025), rebuilt with `exposure_figures` from the same two Fidelity books: `asset`, `sector` (rolled up
  and on the brokerage with the plan's weight), `country`, `company` (direct apart from through funds, a floor with
  its coverage), `crash` (2007-09, 2000-02, 2020 and now 2022, -25.43%) and `fee`. New readers
  `targets.read_fund_countries` and `read_fund_expense_ratios` (`fund_category_weights.json`) and
  `sectors.read_feed_countries` (`classifications.json`); `sync` counts `exposure breakdown`.
- Exposure figures for a portfolio page (investing spec 2026-11-06, its section 5). New view `exposure_figures`,
  rebuilt by every `derive`: `top_three` and `sector_spread` and `ai_capex` on the brokerage, `stacked` and
  `crash_cost` on both Fidelity accounts rolled up, each with the `base` it is measured on, the plan's own
  `line_pct` (computed from the targets file, so it moves when the plan is revised; NULL for the two the rulebook
  draws no line for), `look_through_complete` with the measured `coverage_pct` for the two that read fund
  constituent weights, and a `note` in words. Built only from the configured accounts the warehouse records as
  Fidelity, so another broker's account in `[allocation.accounts]` cannot reach a figure. The plan's lines use all
  thirteen of the owner's names: `read_targets` now also returns the `planned` entries that carry a structured
  percentage, in their own `Targets.planned` - never in `entries`, which is what funds an account. Migration 0024.
- New view `trading_days`: NYSE trading days by rule (`check/calendar.py` fills `trading_days_raw`, so no day the
  calendar rejects can enter) that also have a `final = 1` price bar, with `final_bars`. It makes two things this
  repo already knew reachable from another repo over the read-only connection - the calendar, which was Python
  only, and the complete-close rule - so a consumer stops guessing a calendar from a price file and can never read
  a bar fetched before its close as a close. Also an index on `prices (date, final)`, which that join needs.
- Review fixes to those figures, all three in the same place - a number on a money page that claims more than it
  is. A fund holdings file that sums over 100% counts something twice, so `stacked` and `ai_capex` now publish no
  value there (only the measured coverage and the reason): a consumer draws an incomplete figure as "at least x",
  which would assert the opposite of what is wrong. A brokerage holding only cash published a true 0.0 against a
  real line - perfect diversification, measured on nothing - and now publishes nothing. Every note ends with the
  positions date its figure rests on, names any account whose snapshot is behind it, and says so when a run could
  not rebuild it and left the figure already published. `read_targets` reports a `planned` entry that carries a
  ticker and a target and then fails to read, instead of dropping it in silence, and a planned entry filed as
  `pct_of_account` reaches the plan it is planned for. The `trading_days` view seeks per day instead of
  aggregating the whole price table, which the consumer's own `ORDER BY day DESC LIMIT 30` could not use; both
  new raw tables are counted like every other derived table. The plan for this work lives in the owner's own
  investing repo, not here: it names holdings, and this repo is public.
- Fund look-through now joins share classes and foreign listings: `symbols.exposure_alias` (Alphabet's two classes
  as one GOOGL, eight foreign listings as the US lines they stand for, ROP.SW to RHHBY and never to Roper),
  applied in `read_look_through`, which sums weights that collide. `canonical()` is unchanged on purpose - it
  governs identity, and mapping GOOG onto GOOGL there would rewrite a real GOOG holding. A name's measured passive
  exposure can therefore be larger than before, which can move the weekly split's recommendation.
  `read_look_through_with_coverage` returns each fund's measured coverage (the sum of the weights as read, in
  percent, over 100 reported as measured rather than clamped), and `read_fund_sectors` reads the funds' published
  sector maps from the look-through folder's `fund_category_weights.json`.

- The week score (for the window's "This week" page; spec addendum 2026-10-31, the owner's picks). Each proposal now
  says whether this is the week its cash goes in: `score` 0-10 (a usual week starts at 7; cheap destinations add up to
  3 and premium ones take up to 6 by their share of the gap; an unexplained drop of a destination takes 1, at most 2),
  `verdict` go / half / hold from `[allocation] go_from` (7) and `half_from` (4), `fraction` 1 / 0.5 / 0 of the cash the
  split is made for (the rest waits), `parts` (what moved it, in plain words), `weeks_waited`, `forced` (`waited` after
  `max_wait_weeks`, 4; `under_and_cheap` when the largest-gap destinations making up half the gap are all cheap),
  `waiting_since` and `account_type`. A proposal that held money back is scored again once a week for the same cash.
  The `split` check also holds lines over cash x fraction and a fraction its verdict does not give. Migration 0023:
  the columns on `allocation_proposals_raw` and its view (the view only gains columns; older proposals read NULL).
- New views `holding_bands` (one overall band per holding of a configured account, as the split reads it, with its
  reasons and deciding score rows; a hold opened since on one of those blanks the band) and `allocation_targets` (each
  targets-file entry's `gap` either way with `side`, and `top`, by the split's own `split.entry_gap`), rebuilt by every
  split run, even when no proposal opens.
- Checker `figures`: free cash flow is now compared with the four quarters of Yahoo's cash flow statement ending on our
  TTM's period end, not with Yahoo's levered `freeCashflow` (that put every large company 70-1900% apart while the
  statements agree to the dollar). Like for like ("Purchase Of PPE") it may hold, and `p_fcf` with it; on Yahoo's wider
  "Capital Expenditure" line it only warns; quarters that do not reach our period end are not compared (info).
- Looked into, no change: a drop on the day a company reports after the close is not put down to that report (the
  8-K came after the close the drop ends on; the report is the next move's cause). Found on a live 4% drop the day of an
  after-close report.

- Opening the warehouse from two processes at once (a sync at logon and the 07:00 check it missed) no longer fails: each migration now takes the write lock first, runs only if it is still unapplied once the lock is held (waiting up to two minutes for the other opener), and commits its statements and its version row together, so a failure leaves nothing half applied. The sync also puts up its heartbeat before it opens the store, so `fdc check` waits for a sync that is still migrating. Found live: a check 8 s after the logon sync failed on 'duplicate column name'.
- Fund typing: an ETF that is a series of a trust (most ETFs) is not on SEC's company ticker map, so the `sec` step found no CIK and left it `unknown`: the `funds` step took no snapshots of it and it got no fund scores, and the weekly split charged it to caps as `type_unknown`. The step now also reads SEC's fund ticker list (`company_tickers_mf.json`, cached a week, asked only when a symbol of unknown type has no CIK): a symbol on it is typed `etf` (`mutual_fund` when five letters ending in X), its message "no CIK in SEC ticker map; on SEC's fund list: etf". A `[classify]` symbol is never retyped; when the list cannot be had the step goes on and says so. Already-stored ETFs are typed at the next sync.
- The weekly split: the `engine` step now also proposes how to share the cash waiting in each account across its holdings, from your own targets file. A proposal is written to the database, never an order: the split never sells, never moves money between accounts, never proposes more than the waiting cash, gives a `hold` name nothing, and works in whole dollars.
  - Settings: `[allocation]` in `config.toml` (`targets`, `fund_holdings`, `min_new` $25, `min_line` $10, `tilt` cheap 1.5 / usual 1.0 / premium 0.5, `household_days` 7) and `[allocation.accounts]` (targets-file account name = fdc account label); validated; the two paths are None until the file names them, so no owner file is read without a line (`fdc init`'s example names them). `derive/targets.py` reads the targets file (`read_targets`: percent as the file writes them, a 0.75x..1.25x band when an entry gives none, sleeves, caps, what it skips said in `problems`, only the file name kept) and the look-through folder (`read_look_through`: each `<FUND>.csv` as fractions).
  - Bands: `derive/split.py` `holding_band` (pure) gives a holding one band from its primary scores (a company's `pe`, `p_fcf`, `ev_ebit`, `ps`; a fund's `pe`, `dividend_yield`; each counted only when `ok` with a band): fewer than two is `usual`, more than half `premium` is `premium`, no `premium` and more than half `cheap` is `cheap` (`usual` when a company's free-cash-flow and operating margin changes are both known and both below zero; `quality_unknown` said when either is not known), anything else `usual` ("disagree"). It names every primary metric that did not count. Reason codes never hold a comma (a line's reasons are stored comma-joined): `cheap_by:pe+p_fcf`, and a comma in a sleeve's label becomes `+` in `sleeve_cut:`.
  - Plan: `plan_split` (pure) shares one account's cash across its entries: a percent entry's gap is its target of the account (positions plus the waiting cash) less what it holds, a direct/via-funds ratio entry's gap is the target times the household's dollars held through funds less its direct dollars; money goes by gap x the band's tilt and can grow past a target up to the band's top once others are full, never past a top, a sleeve's max or a cap (household-wide; a fund line counts at its look-through weight of the name, a fund with no file at the largest weight any file gives, said as `look_through_assumed`; missing look-through never makes room). Shares are floored to whole dollars, a line under `min_line` is folded into the largest line as far as its room allows, the rest waits for next week. A `hold` or misspelled rule, a duplicate, a ratio with no fund on file and a holding at or over its target get no line, each said in the notes. `household_of` builds the household (investment accounts only, kept when their newest positions are within `household_days` of the newest, each with its cash only when its cash row is that fresh; the notes count the accounts left out, never naming one). `models.SplitLine`.
  - Lifecycle: `split.run` reads the account's newest USD cash row: the first proposal needs `min_new`; with one open, `min_new` more cash makes a new proposal for all of it that replaces it, cash at least $1 lower closes it `spent` (placed in full or in part), anything between changes nothing; after a spent one, the next needs `min_new` above the lower of its closing cash and the lowest balance since. The same cash writes nothing. An account with no entries in the targets file, no cash row, a cash row older than its newest positions, or named twice on one fdc account gets no proposal; an open proposal it has, or one whose name left the config, stays open and the notes say so by name. No targets file, an unreadable one or no accounts: `skipped` with why, nothing touched. Lines carry their sources (the targets entry by file name and the account it is filed under, the score rows that decided the band, the tilt), the proposal its cash row and the targets file.
  - Storage: migration 0022 adds `allocation_proposals_raw` and `allocation_lines_raw` (a record kept like `check_findings`: a run only adds a proposal or closes one, an open proposal's lines are never rewritten; at most one open proposal per account) and the views `allocation_proposals` / `allocation_lines`, which show an open proposal `held` and blank its lines' dollars while a `split` hold on `proposal:<id>` is open. `models.AllocationProposal`; `Store.split_positions`, `split_cash`, `split_cash_low_since`, `split_scores`, `split_asset_types`, `open_proposal`, `open_proposal_keys`, `last_spent_proposal`, `write_proposal`, `close_proposal`, `check_split_rows`; `fdc status` counts both tables.
  - Step order: the `engine` step runs the engine, the re-check of the `scores` check alone, then `split.run` (only when the engine was not skipped and that re-check had no errors, else `; split: score re-check failed` and nothing is opened, replaced or closed), then the `split` check alone; its message ends `; split: N new, N replaced, N spent (notes: ...); split checks: H holds, W warnings, E errors` or `; split: <why skipped>` (the notes hold keys and counts only). `EngineReport.checked_at` is handed to the split.
  - Checker: a new check `split` (`check/split.py`, its own code and its own reading of the targets file, nothing from `derive/`) holds back an open proposal whose lines add up to more than the cash, a line that is not a whole number of dollars (at least 1), a line to a name the targets file marks `hold` in that account (or whose `rebalance` is not trades / contributions / hold) or that the account has no entry for (for `brokerage`, no `pct_of_brokerage` entry anywhere), a cash that is not a number, or no sources (not a list of records with a kind and a label). One finding per proposal (field `proposal:<id>`, every fault in its message); a closed proposal gets none; a missing or unreadable targets file is a warning ("cannot check hold names") while a proposal is open. `run_check` accepts a finding field matching `proposal:<id>`; `ENGINE_CHECK_NAMES` is now `scores`, `split`. The `scores` check also holds a fund's `ok` snapshot score no fund can have: P/E at or below 0 or above 200, yield above 0.25, expense ratio above 0.03 (`Store.check_score_rows` carries the asset type).
  - Caps across accounts: accounts are planned in sorted key order, and a new proposal counts every other account's open proposal lines (from earlier runs and earlier in the same run) as pending holdings (`with_pending`: a name directly, a fund through its look-through file, a fund without one at the assumed weight; the household total grows only by lines of an account whose cash is not already counted), so two accounts cannot together pass a household cap. A proposal being replaced does not count its own old lines.
  - Unknown types: a symbol with a look-through file is a fund (its band from the fund metrics, its caps through its file) even when `securities.asset_type` is unknown or missing; any other symbol of unknown or missing type is, for caps, a fund without a file (the assumed weight), and its line says `type_unknown`.
  - A name with any `hold` entry in the account is `hold`, even after a duplicate entry that says `contributions`. When no line reaches `min_line`, everything the fill placed is folded into the largest share (ties alphabetical) within its room (its top, every sleeve and cap over it), and waits only if that is still under `min_line`.
  - `placed` is the whole dollars the lines place (cash = `placed` + `waits` to the cent), not the number of lines.
  - A placement a deposit hid: an open proposal is also `spent` when the account has a `buy` of a holding (not a money market fund) dated after its `cash_date` and on or before the newest cash row's date (`Store.split_buys_between`); a new proposal for all of the cash then opens in the same run when it is at least `min_new`. A buy on the proposal's own cash date is not counted (it may already be in the cash the proposal was made from; a same-day placement after the sync is caught by the $1 rule), and a buy dated after the newest cash row waits for a row that shows it, so one buy never closes two proposals. When the transactions feed lags, the net-cash rules still apply.
  - `Store.write_proposal(replaces=id)` refuses (ValueError, nothing written) an id that is not an open proposal of the same account; `close_proposal` refuses one that is not open. The stale-cash note ends "; its open proposal stays open" when one is open, like the other cases.
  - The `split` check also holds a proposal whose cash is not the account's own USD cash row on its `cash_date` (more than half a cent apart; `Store.check_split_cash`, the key mapped to its label through `[allocation.accounts]`); no row that day or an unmapped key is a warning, in the proposal's one finding.
  - Bad numbers: an integer too large for a float is no number in both targets readers (an entry skipped with a problem, never an OverflowError), and JSON nested too deeply is "the targets file is nested too deeply to read" (the split skips; the checker warns). If `split.run` raises, the engine step still runs the `split` re-check on what it wrote, then reports the error (status `error`, the engine and check counts kept).
  - Upgrade note: an existing `config.toml` makes no proposals until you add the `[allocation]` `targets` (and optionally `fund_holdings`) lines and an `[allocation.accounts]` table naming your accounts (see `config.example.toml`); `fdc init` writes that example only where there is no `config.toml` yet.
- Valuation engine: a fund's `pe` and `dividend_yield` get a band only with at least 200 (`MIN_FUND_SNAPSHOTS`) of its own snapshots as well as a year's span; short on count: `not_enough_history`, "<N> snapshots of its own; a band needs 200". Tests now pin the 90-day insider window (a filing 89 days back counts, 90 does not), the 350-380 day year-earlier TTM row, the 30-45 day estimate pair and the 7-day age limit.
- Valuation engine: an insider feed that is there but cannot be read (invalid JSON, the wrong shape) makes `insider_net_90d` `unsupported` "insider feed unreadable", apart from "insider feed not found" (no file).
- Docs: `price_moves` has no hold-applying view; a hold found after the engine's build reaches the moves at the next sync.
- `[engine]` settings are checked more closely: `cheap_percentile` and `premium_percentile` must be 1 or more ("a percentile such as 25, not 0.25"), `drop_day`, `drop_week`, `discount_rate` and `terminal_growth` below 1 (fractions, 0.04 = 4%), and every number finite (TOML's `inf` and `nan` are refused).
- Valuation engine: a dividend yield of zero (below 1e-12, to absorb float leftovers) is not ranked, for companies and funds: today's is `unsupported` "no dividend in 12 months", and only positive yields make up the history (a company that started paying no longer ranks its new yield against its years of zeros). A company's yield left out of `valuation_daily` (only without a close) now says "no close".
- Migration 0021: a partial index of the open holds (`check_findings` by symbol, severity `hold`, not cleared), which the `valuation_latest` and `valuation_scores` views look up for every row.
- Valuation engine: the `excess` trigger of `price_moves` fires only on a day the close fell; a stock that rose on a day the market rose more is not a drop. `excess_sd` is still stored on every `1d` row that is recorded.
- Checker: the `closes` warning and hold (a stopped price feed) are dated from the newest final close itself, open-ended, not from the first missed trading day. Dated after the close, the hold covered no row: `valuation_latest`, the engine's build and the `valuation_scores` view all sit on that stale close, so its values kept their `ok` bands. The first check run after this change clears the old findings and opens them again under the new date.
- Checker: a new check `scores` (`check/engine.py`, its own copy of the band rule, nothing from `derive/`) holds back an `ok` score with no sources or unreadable ones, a source link that was not built (a filing's must be SEC's index page built from its CIK and its own accession), a percentile outside 0..100, and a band that its percentile, metric and the `[engine]` thresholds do not give (P/E, P/FCF, P/S, EV/EBIT premium-high; yield cheap-high; no band on any other metric or on a row that is not `ok`). It reads the raw table through `Store.check_score_rows`, never raises on a bad row (that is a finding), and names the field `score:<metric>`, which the checker's frame now accepts and the `valuation_scores` view blanks. The `engine` step runs it again alone right after a build and adds "; checks: N holds, N warnings, N errors" to its message; a partial run never stamps `checked_at`, and `Store.check_last_run` (status, console) returns the newest run of more checks than that re-check, or with an error (a full run whose checks nearly all raised still shows). A score row with a metric the engine does not know is one warning on `*`, never a refused field.
- Valuation engine: drops and their causes in `price_moves` (migration 0020), rebuilt by the `engine` step for every scored symbol over the last `moves_days` (365): a day down `drop_day` (4%), 5 trading bars down `drop_week` (8%, recorded on the first day it crosses), or a day `excess_sd` (2.5) of the symbol's own 1-year standard deviations of daily excess moves below SPY, on closes adjusted over every final bar with held closes then left out (a split or an ex-dividend day is never a drop). Each row has the market and sector funds' moves over the same span and its causes, each from a sourced fact, in this order: earnings (a report in the span, or the evening before; one after the close on the end day is the next move's), an 8-K with an item other than 2.02 and 9.01 (items named, SEC link built), the market or the sector fund when it fell at least two thirds as much, up to three stored headlines; else "no cause found". The step's message counts the moves; `fdc status` counts `price_moves`.
- Valuation engine: each fund (`etf`, `mutual_fund`, `fund`) gets `pe` (trailing P/E), `dividend_yield` and `expense_ratio` from its own `fund_snapshots`: the newest snapshot dated on or before the day (`unsupported` "no fund snapshot yet", or "newest snapshot is from <date>" past 7 days). `pe` and `dividend_yield` get a percentile and band only against snapshots with the newest one's `source` (a proxy's days do not count as the fund's own) and only once those span `min_history_days` (365); until then `not_enough_history` with the value, no band and "<N> days of its own snapshots; a band needs 365", so a young fund is read by its price measures only. `expense_ratio` is a value only. No row names a `valuation_daily` column (only a `*` hold holds them). New `Store.fund_snapshot_rows`, `scores.fund_scores`.
- Valuation engine: ten company fundamentals for each stock with a CIK, without percentile or band: `implied_growth` (the 10-year free-cash-flow growth, then `terminal_growth`, discounted at `discount_rate`, that equals the market cap; bisection on -50%..+100%), `fcf_growth_5y` and `revenue_growth_5y` (compound growth against the fiscal year 5 lower), `fcf_margin_change` and `op_margin_change` (the TTM row in force against the one ending 350-380 days earlier), `net_debt_ebitda`, `buyback_yield` (a missing buybacks line is 0), `last_surprise` (with the 8-K's SEC link), `estimate_change_30d` (this year's EPS estimate against a snapshot 30-45 days older; blank when a report fell between or the newest snapshot is more than 7 days old) and `insider_net_90d` (buys minus sells in the sibling `data/insider.json` feed, read once per run; Form 4 links built from CIK and accession, never the feed's; blank when the feed has no `as_of` or it is more than 7 days old). A value that cannot be known is `unsupported` or `not_enough_history` with why. `implied_growth` names `market_cap`, `fcf_ttm`, `close` as inputs, `buyback_yield` `market_cap`, `close`, `fcf_margin_change` `revenue_ttm`, `fcf_ttm` and `op_margin_change` `revenue_ttm` (so the `figures` check's field holds reach them); the others none, so only a `*` hold holds them; at build time as in the view. New reads `Store.estimate_rows`, `scores.read_insider`.
- Valuation engine: each stock with a CIK is scored against its own history: `pe`, `p_fcf`, `ps`, `ev_ebit` ((market cap + long-term debt - cash - short-term investments) / operating income, from the TTM statements in force each day) and `dividend_yield`, each with `percentile_5y` (mid-rank among its own `ok` daily values of the last 5 years, days a hold covered left out) and a band: under the 25th percentile `cheap`, over the 75th `premium` (mirrored for the yield, where high is cheap), else `usual`; `[engine]` sets the years, the 365 days of history a band needs (`not_enough_history` until then) and both thresholds. The newest valuation row decides the rest: stale or unsupported makes every score `unsupported` with its reason, a value a hold blanked (its own column, any `*`, or the close) is `held` with the hold messages, a value that can't be computed says why. Sources: the newest close, the earliest 10-Q/10-K reporting the TTM's period end (SEC link built from CIK and accession), the history span, the settings. Each row's `inputs` is its own column plus `close` (`,pe,close,`), so the `valuation_scores` view holds it under a `close` hold opened after the build too. New reads `Store.valuation_rows`, `ttm_rows`, `statement_filing`.
- `engine` step (after `check`, the sync's last; migration 0019): builds `valuation_scores_raw`, one row per symbol and metric at the symbol's newest final close, served through the `valuation_scores` view. It runs only once a full, error-free check run has covered the newest derive (else `skipped`, "waiting for a check run to cover derive <id>", and the scores it had stay), stamps every row with that check run's finish time (`checked_at`), and reads the checker's open holds as missing: closes are adjusted over every final bar, then a held close is left out of every window (a held split day still adjusts the closes before it), and one on the newest day holds the price rows. The view applies holds opened after the build in `valuation_latest`'s style (field `score:<metric>`, one of the row's `inputs`, or `*`, which on a price row counts only from a price check). First metrics, the price shape on adjusted closes: `off_high_52w`, `vs_200d`, `week_vs_market` (against `[benchmarks] market`), `week_vs_sector` (against the sector's fund). Scored: securities not parked, not money markets or crypto, with a final close, and not only a benchmark. A repeat run with nothing new rewrites no row; `fdc status` counts `valuation_scores_raw`.
- Inputs for drop causes (migration 0018): `current_reports` keeps every 8-K and 8-K/A SEC's submissions list shows for a company (accession, form, filing date, item numbers as SEC writes them), stored by the `earnings` step from the answer it already asks for (its message gains ", N 8-Ks new", its rows count them); `news_headlines` keeps the sibling `data/news.json` feed's headlines (date, headline, outlet, publish time, and a link only when it is a plain https one; never the article text or tags), stored by the `ingest` step (its message gains "N headlines new", and a note when the feed can't be read; no feed, no message). Both are kept as first stored, so a repeat run changes nothing; `fdc status` and the MCP status count them.
- Engine groundwork: `[engine]` in `config.toml` (history years, band percentiles, discount rate, terminal growth, drop and excess-move thresholds; validated, defaults in `config.example.toml`), `derive/sources.py` (builders of the `sources` lists every score and price move carries; a filing's link is built from its CIK and accession, a feed's link kept only when it is a plain https link) and the shared shapes in `models.py` (`SCORE_METRICS`, `ScoreRow`, `PriceMove`, `CurrentReport`, `Headline`). Nothing runs yet.
- Checker: a new offline check `closes` sees a stopped price feed. For each held symbol and benchmark (money markets and crypto left out), the NYSE trading days after its newest final close and before today: `close_warn_days` (2) of them warn, `close_hold_days` (5) hold every value of the symbol (`[check]` in `config.toml`). A symbol with only a pre-close bar, or no price from any provider ("held, never priced"), warns.
- Sectors: each company's `securities.sector` and `securities.sector_source` (migration 0017). The sibling classifications feed (`<investing content_dir>/data/classifications.json`, Yahoo's sector names mapped to the eleven) names it when it can, else SEC's industry code is mapped through the package's `seeds/sic_sector.csv` (the narrowest range wins); the source column says which, with the feed's date or the code. Funds get none. A feed that cannot be read at all keeps the sectors it gave (the step says "classifications feed unreadable; feed sectors kept"), an entry that cannot be read is skipped alone, and a company the feed no longer names falls back to SIC. The pass runs at the end of the `earnings` step on every run, even when no company was asked, and the step's message and row count include the sectors changed (a sector that changed, not a source rewritten for a new feed date).
- `earnings` step (after `funds`): each stock's earnings reports into `earnings_events` (migration 0016): the day from SEC's 8-K filings with item 2.02 (accession kept) when SEC_USER_AGENT is set, else Yahoo's; EPS expected and reported, the surprise and the time of day from Yahoo; a plain merge keeps old events both lists have dropped and folds a Yahoo-dated event into its 8-K when the filing appears (an 8-K up to six calendar days after Yahoo's day, since four business days is legal); a Yahoo date with no reported EPS that Yahoo has since moved is dropped once no 8-K can still come for it. Yahoo's EPS estimates (`0q`, `+1q`, `0y`, `+1y`) are stored once a day in `estimate_snapshots`, and SEC's industry code in `securities.sic`. One SEC and one Yahoo ask per company per New York day; a failed part is asked again next run (an error yfinance logs asking for estimates counts as failed), and so is a company that gets no estimates after a day it had some (the step names it). Without SEC_USER_AGENT the SEC part is skipped and the step says so. A run with no company to ask is `skipped`, which the exit code leaves out like an unconfigured connections or macro step. `fdc status` and the MCP status count `fund_snapshots`, `earnings_events` and `estimate_snapshots` rows.
- `funds` step (after `sec`): a daily valuation snapshot per fund (ETF, mutual fund) from Yahoo into `fund_snapshots` (trailing and forward P/E, dividend yield, expense ratio as fractions; migration 0015), one Yahoo call per fund per New York day. A fund with no P/E or yield of its own can borrow an ETF's with `[fund_proxies]` in `config.toml`; the row's `source` says so. History starts the day it first runs. Yahoo is reached through a `YahooClient` seam (`collectors/yahoo.py`) that tests replace. yfinance logs a failed request instead of raising (its `hide_exceptions`): an error it logs while asking fails the ask, so the fund is asked again next run, and a fund that comes back with no figures after a day it had a snapshot is not marked either. A yield or expense ratio out of range, or whose two Yahoo readings (`yield` against `dividendYield`, `netExpenseRatio` against `annualReportExpenseRatio`) are 10 times or more apart, is refused with a note. A run with no fund to ask is `skipped`, which the exit code leaves out as it does the earnings step's.
- Benchmarks: a sync collects prices for `SPY` and the eleven sector SPDRs (`[benchmarks]` in `config.toml` changes them), marks them in `securities.benchmark` (migration 0014), keeps them out of `fdc export` unless held or listed, never parks them (one parked before it became a benchmark is unparked), and the checker's `prices2` compares their newest close with a second provider's.
- `fdc check --summary` lists every open finding of the checker, holds first, without running a check; `fdc status` and the console's steps table show when the checker last ran and how many holds and warnings are open; `scripts/schedule_check.ps1` registers a daily 07:00 `fdc check` task as a backstop for a day the sync did not run.
- Known: SEC's companyfacts answer can lag a filing by months. A large-cap's 10-Q filed in July was absent from
  SEC's companyfacts answer three months later (no fact carried its accession number and no period ended after
  March), although SEC's submissions list showed the filing with XBRL. fdc stores every fact companyfacts returns
  (the stored rows matched the answer one for one), so its TTM stopped at the March quarter. Nothing in fdc dropped
  it and no code changed; the checker's filings check (SEC's submissions list against `sec_facts`) holds such a
  company's TTM-based values from the filing date until the facts appear.
- `macro` step (after `prices`): FRED economic numbers into `macro_observations` (CPI, core CPI, the Fed's target range, the 10-year yield, unemployment) with a free `FRED_API_KEY` in `.env`; skipped without it. Migration 0010.
- `fdc console`: a live terminal screen (Textual) with three tabs: each step's last result and staleness plus
  the scheduled task's registration (Windows), every source and output with its last activity, and the history
  of runs with who started them and each step's message. `r` runs the sync, `s` one step, `ctrl+p` the
  palette; `fdc console --once` prints the same content once. The console only reads, over a read-only
  connection (`readonly.open_store`; the universe it counts comes from `universe.universe_symbols`, which writes
  nothing); a run it starts is an `fdc sync` subprocess that carries on after quitting. Migration 0009 indexes
  `sec_facts(filed)` so the Sources tab's newest-filing lookup is instant.
- The console is easier to read and move around in: every tab is a table with a detail strip under it that
  shows the whole highlighted row (full messages, full paths), tables show short text and numbers with
  separators, the status band is colored by state and names the next scheduled run, Sources leads with the
  state and shows short paths, Runs covers the last seven days with the date once per day and dims `unknown`
  origins, the schedule sits in its own panel, `left`/`right` switch tabs, `tab` moves between a table and
  its strip, and `?` opens a help screen.
- `scripts\open_console.ps1` opens the live screen in a PowerShell window of its own and returns, so a shortcut or
  another program can launch the console; the window stays open with the exit code if the console fails.
- A running sync keeps a heartbeat (`data/sync.heartbeat.json`: run, step, progress line, pid, origin) and
  removes it when it ends; a sync that finds another alive waits its turn (up to 30 minutes). Every run records
  its `origin` (migration 0008: `scheduled`, `manual`, `console`; older rows read `unknown`), and
  `scripts/run_sync.ps1` passes `--origin scheduled`.
- `derive` writes `unexplained_daily` (migration 0007): for each account and day, the change in the replay that
  no transaction or split explains, as its cash part, its shares part at the day's close, and their sum. Most often
  this is a deposit the broker's balance shows before its activity feed posts it. A consumer that took money moved
  only from `transactions` read such a deposit as growth. An ordinary day has no row, nor does a change under a
  dollar. Changes that cancel within a week (a value wrong for a day or two, such as a money-market sweep counted
  twice) moved no money and have no row either. When the feed dates a deposit
  after the balance showed it, the replay now pairs it with that earlier cash instead of adding it again as money in
  transit. A split the records carry as a transaction (Fidelity's share distribution) isn't counted twice.
  `Store.splits_by_symbol()` feeds the replay its splits.
- The scheduled sync (`scripts/schedule_sync.ps1`) runs on battery, and a start that arrives while a sync
  is running waits its turn instead of being dropped. A laptop left unplugged never synced, and a sync that
  began just before a feed finished writing left the warehouse a day behind.
- Connections: `fdc connect snaptrade` (brokerages, a personal key) and `fdc connect simplefin` (banks, cards
  and loans, balances only), `fdc connections`, `fdc disconnect`, `fdc accounts` and `fdc accounts set`. Keys
  live in the operating system's key store, or in `.env` on a computer without one. `fdc sync` gains a first
  step, `connections`. Migration 0006 adds the `connections` table, an account's `external_key`, `origin`,
  `kind_confirmed`, `credit_limit`, `rate_pct` and `flows`, and `cash_balances.available`. A connected account
  is known by a hashed key, so a rename keeps its history. Spec: `docs/superpowers/specs/2026-09-29-connections-design.md`.
- Identical transactions in one import are kept as separate rows (three $100 deposits on the same day
  were stored as one). The first keeps its old dedupe key, so re-importing a file still changes nothing.
- The replay no longer decides by the clock alone whether a snapshot already holds its day's rows. A
  statement's own units say which same-day trades it holds, and its cash says which deposits and other cash
  rows have landed; the fetch time only breaks ties. Fixes a buy counted twice when a feed stamped
  start-of-day was live, a deposit dropped until the balance showed it (a cash-only statement has no fetch
  time), and an instant deposit added on top of a morning statement that already held it. A deposit on its
  way counts in the account from its date; one the statements never show stops counting after seven days.
- Fidelity history: IRA deposits ("CASH CONTRIBUTION CURRENT YEAR" / "PRIOR YEAR") are contributions, not
  'other', so they count as money put in; "DIRECT DEBIT" is a withdrawal; a share distribution (a split) moves
  shares and no cash. Migration 0005 repairs rows already stored: retypes them, drops the IRA deposits the
  SnapTrade feed already holds, stores 0 units as NULL, and re-keys each row the way an import keys it now.
  A history file imported before the identical-rows fix can be imported again to recover a collapsed repeat.

## 0.3.0 - 2026-09-25

- Polished terminal output (rich): a live progress line during `fdc sync`, aligned and
  formatted tables for `status` and `query`, colored per-file results for `import`, a
  "Next steps" panel after `init`, and one-line errors with a hint instead of tracebacks.
  Output is plain text when not attached to a terminal (logs, pipes) and honours NO_COLOR.
- Collectors and sync steps accept an optional progress callback.

## 0.2.0 - 2026-09-25

- `derive` sync step: trailing-twelve-month statements (`financials_ttm`), point-in-time valuation
  ratios per price date (`valuation_daily`, `valuation_latest`), replayed daily history from the first
  transaction (`holdings_daily`, `cash_daily`, `portfolio_daily_full`), FIFO `lots`, `realized_gains`
  and a `reconciliation` table for replay drift.
- `export` sync step and `fdc export`: writes `prices.json`, `dividends.json` and `fundamentals.json`
  for the investing cockpit in its own shapes; investing stops fetching those itself.
- Universe: `[sources.investing]` adds theses, watchlist and basket tickers.

## 0.1.0 - 2026-09-25

First release: SQLite warehouse, Fidelity positions/history CSV adapters, SnapTrade JSON adapter,
Tiingo/yfinance prices, SEC EDGAR company facts with derived statements, `fdc` CLI, read-only MCP
server for Claude Desktop, Windows scheduler scripts.

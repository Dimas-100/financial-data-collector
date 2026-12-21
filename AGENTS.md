# AGENTS.md — financial-data-collector

Guidance for any coding agent working in this repo. `CLAUDE.md` points here, so this file loads into every session:
it holds only the rules, the hazards and which doc to open. How a module, step, table or view works goes in its doc
under `docs/`, in the same commit as the code; do not add it here.

## What this is

A local SQLite warehouse (`data/warehouse.db`) for brokerage positions, cash, transactions,
daily prices and full as-reported SEC financial statements, filled by `fdc sync`. Other
projects consume the database; this one owns collection and storage. Design spec:
`docs/superpowers/specs/2026-09-25-financial-data-collector-design.md`. Implementation plans:
`docs/superpowers/plans/`, one per piece of work, dated in the file name (newest last).

From those it builds valuations and scores, proposals for waiting cash (the weekly split), the Fidelity accounts'
return line, his picks against a benchmark, a checker of its own figures, and one Excel workbook per name.

## Which doc to open

Open the one for the job before you change code there or query its tables. `grep -l name docs/*.md` finds a table, view
or module that is not listed.

| Working on | Open | Tables and views described there |
|---|---|---|
| A sync step, its order, message or status; the inbox; the console | [sync.md](docs/sync.md) | `sync_runs`, `sync_status`, `ingested_files`, `securities`, `accounts`, `connections` |
| A collector, a connection, which symbols are collected, prices | [collecting.md](docs/collecting.md) | `prices`, `daily_bars`, `macro_observations`, `fund_snapshots`, `earnings_events`, `estimate_snapshots`, `current_reports`, `news_headlines`, `news_wire`, `intraday_quotes` |
| SEC filing documents; figures read from a company's own reports | [filings.md](docs/filings.md) | `filing_documents`, `report_facts`, `report_documents` |
| Statement lines, share counts, share splits, valuation, company size | [statements.md](docs/statements.md) | `sec_facts`, `financial_line_items`, `financials_*`, `statement_lines`, `company_lines`, `share_splits`, `open_holds`, `open_findings`, `warehouse_freshness`, `valuation_daily`, `valuation_latest`, `business_periods`, `company_size` |
| The engine: scores, bands, drops and their causes | [engine.md](docs/engine.md) | `valuation_scores`, `own_volatility`, `price_moves`, `band_history`, `business_price`, `valuation_ranges`, `forward_earnings`, `earnings_mix` |
| What a stock page's chart draws | [charts.md](docs/charts.md) | `price_range_52w`, `earnings_reactions`, `price_levels`, `trend_lines`, `moving_averages`, `price_distances`, `relative_moves` |
| The weekly split, gates, the week score, the targets file, exits | [split.md](docs/split.md) | `allocation_proposals`, `allocation_lines`, `allocation_targets`, `holding_bands`, `candidate_bands`, `sell_facts` |
| Holdings, returns, exposure, small bets | [portfolio.md](docs/portfolio.md) | `positions_latest`, `transactions`, `holdings_daily`, `cash_daily`, `portfolio_daily*`, `unexplained_daily`, `portfolio_returns`, `portfolio_return_summary`, `portfolio_flows_yearly`, `exposure_figures`, `exposure_breakdown`, `position_share_daily`, `household_shares`, `speculation_share` |
| A company's tracked figures, falsifier watches, rivals; decision D8 | [figures.md](docs/figures.md) | `company_figures`, `falsifier_watch`, `ledger_problems`, `reason_watch`, `watch_points`, `peer_comparison` |
| Checkpoints of his decisions | [checkpoints.md](docs/checkpoints.md) | `checkpoints`, `checkpoint_start` |
| The news log | [news-log.md](docs/news-log.md) | `news_log` |
| His picks and purchases against the benchmark | [scoreboard.md](docs/scoreboard.md) | `pick_outcomes`, `pick_problems`, `scoreboard_daily`, `scoreboard_lines`, `scoreboard_start` |
| The checker, its holds and thresholds | [checker.md](docs/checker.md) | `check_runs`, `check_findings` |
| investing's feed files, the Excel workbooks | [export.md](docs/export.md) | |
| The S&P 500's long history | [market-history.md](docs/market-history.md) | `history_*`, `market_today`, `market_index_closes`, `shiller_monthly` |

Ready-made queries are in [QUERIES.md](docs/QUERIES.md), setting up a connection in [connections.md](docs/connections.md).
What a migration did is in its own header (`src/financial_data_collector/migrations/`).

## Rules

- **Privacy.** `data/`, `inbox/`, `config.toml`, `.env`, `watchlist.txt` are gitignored and must stay so: this repo
  is public. Fixtures are synthetic: invented account names, invented quantities, widely held symbols only. Never
  paste a real balance, label or credential into code, tests, docs or commit messages. `tests/test_privacy.py` is
  the gate. The history before 2026-12-20 (branch `archive/history-2026-12-20`, and older local branches cut from it)
  holds real amounts and is never pushed; the pre-push hook and the ship guard refuse it. Start every branch from `main`.
- **A key is never in the repo, the database, a log or a message.** Connections keep keys in the key store (or
  `.env`); every message from a fetcher passes through `connections/redact.py`. Tests use `MemoryKeyStore`;
  `conftest.py` keeps them off the real one.
- **Store owns SQL.** Only `store.py` (and `migrate.py`, `readonly.py`) execute SQL. Adapters and collectors produce
  dataclasses from `models.py`.
- **Schema changes are migrations.** Add `migrations/NNNN_name.sql`; never edit an applied file: a warehouse records
  only the version number, so it would never see the edit. New statement line items are seed edits in
  `seeds/concept_map.csv`, not code.
- **A view's columns are a contract.** Claude OS and investing read the views by column name and cannot import this
  repo. Only add columns, at the end; before renaming, dropping or redefining one, change its readers.
- **No network in tests.** Collectors take `fetch` (and `yf`, `sleep`) as parameters.
- **New feeds live here**, not in consumer projects.
- **Idempotent steps.** Re-running `fdc sync` with nothing new must not change data rows. The four exceptions, by
  design, are in [sync.md](docs/sync.md). Derived tables are rebuilt from scratch and are never a source of truth.
- **Records are never rewritten.** `check_findings`, `allocation_proposals_raw`, `allocation_lines_raw`,
  `scoreboard_start_raw`, `band_history_raw`, `news_log_raw`, `checkpoints_raw` and `checkpoint_start_raw` cannot be
  rebuilt, because what they were built from is not kept. A run adds a row or closes one, never recomputes a past
  one.
- **Raise `split.RULES_VERSION`** with any change that would split the same cash differently, or to `holding_band`
  or the scores' band or percentile rule: it is stamped on every proposal and band record, and is how an old one is
  told apart.
- **The checker imports nothing it checks**, so it cannot share its bugs: nothing from `derive/`, `statements.py` or
  the collectors. A hold only blanks what a view serves; it never changes a raw table.
- **The split proposes, never orders.** It never places or sizes an order, proposes a sale, moves money between
  accounts, passes the account's cash, or words a reason as a verdict on a name. A `hold` name, a name its gates bar
  and a name whose exit stands get no line.
- **His call comes first (decision D8).** Until a name is past his own call (a line of his picks journal, or a place
  in his plan), nothing of its thesis, falsifiers or suggested scores is published, in `company_figures` and
  `falsifier_watch` or in a workbook, so the system's argument never reaches him before his own. Merely holding the
  name is not a call. `derive/his_call.py` is the one place that decides; add no second copy and no way round it.
- **One rule says which file is a name's**: an upper-case ticker stem (`symbols.ticker_stem`,
  `exits.status_symbol`). `<T>-close.json`, `<T>.data.json` and a lower-case folder are no name.
- **Exposure and returns count only accounts at Fidelity.** A household total may include a
  trading account, concentration math may not (the owner's rule). Every exposure figure names its `base`, and
  `line_pct` stays NULL where his rulebook draws no line: a threshold invented there would put philosophy into a
  meter.
- **An exposure alias is not an identity.** `symbols.exposure_alias` is for the fund look-through only.
  `canonical()` must never reach it: mapping `GOOG` onto `GOOGL` there would rewrite a real holding.
- **Investing reads the export.** Its skills read `data/prices.json`, `dividends.json` and `fundamentals.json`:
  never change a shape without changing its readers there first.
- **A workbook is a view.** It is written whole or not at all, outside every repo, and nothing reads one back. It
  never holds his reason or scores, an account's name or number, or a transaction's description. `export/xlsx.py` is
  the writer: add no spreadsheet dependency.
- **The console only reads.** Its one writer is the `fdc sync` it starts. Text from outside reaches the screen as
  `Text`: Textual reads a bare string's brackets as markup.
- **Data only.** Views carry figures, codes and counts, never a verdict; the reader words them.

## Hazards

- **A stored close has two bases.** Tiingo's is as traded; yfinance's is split-adjusted as of its fetch. Code in
  `derive/` and `export/` passes a symbol's bars through `derive/adjust.traded_closes` once, first, with splits from
  `Store.splits_of`; raw SQL over `prices` sees them mixed. Never read `prices.adj_close`: it is spliced across
  fetches. For returns read `adjusted_closes` (split- and dividend-adjusted).
- **Read the view, not its `_raw` table.** An open hold of the checker blanks a value in the view; the raw table still
  shows it. A NULL is never zero: it is held, missing or unsupported, and `status` or `hold_ids` says which where the
  view has them.
- **`value` in `company_lines` is as filed.** Compare share counts and per-share figures across years with
  `value_split_adjusted`. `currency` marks a figure already converted to dollars.
- **`financials_*` has one row per company, under one symbol**: Alphabet is `GOOG` there and `GOOGL` has none. Go
  through `securities.cik`, or read `statement_lines`.
- **A skipped engine step leaves old rows in place.** The engine runs only once a full, error-free check covers the
  newest `derive`. Until then scores, bands, the split, figures and the news log stay as last built; the step's
  message in `sync_runs` says what it waits for.
- **`main` in the main checkout is live.** Three scheduled tasks (sync, check, news) run that checkout against the real
  warehouse, and opening the warehouse applies any pending migration, after a backup. A merge takes effect at the
  next run.
- **Units differ by table**, so check the column in its doc. Returns, yields, moves and `share` are fractions
  (0.0121 = 1.21%); the targets file, `weight_pct`, `surprise_pct` and a growth watch's threshold are percent
  (15.0 = 15%).
- **`unexplained_daily.amount` is money moved, not growth**, most often a deposit the feed has not posted yet.
- **The test environment imports the main checkout.** In a worktree, run the tests as shown under Commands, or they
  test `main`'s source.
- **Two copies that must change together**:
  - `check/basis.py` and `derive/adjust.traded_closes` (`tests/test_check_basis.py` holds them together);
  - `check/split.py`'s own reading of the targets and status files, and `derive/targets.py` / `derive/exits.py`;
  - the `outlet_name` CASE of migration 0039, and `OUTLET_DOMAINS` / `RELEASE_WIRES` in `derive/news_log.py` (a
    change is a new migration);
  - `figures.YEAR_AGO_DAYS` and the 10 days written into the `business_periods` view (a test holds them together);
  - the header of `derive/market_history.py` and [market-history.md](docs/market-history.md);
  - `seeds/drawdown_names.csv` and `PEAKS` in `tests/test_market_history_seeds.py`.

## Market history

Every definition behind `history_stats`, `market_today` and the rest is in [docs/market-history.md](docs/market-history.md).
Migration 0048 and Claude OS's reader cite this heading by name, so keep it.

## Commands

```
.venv\Scripts\python -m pytest            # all tests, no network
fdc --help                                # every command
fdc sync --dry-run                        # list steps
fdc sync --only prices                    # one step
fdc query "select * from sync_status"
fdc console --once                        # the screen's content, printed once
scripts\open_console.ps1                  # the live screen in its own window
fdc check --summary                       # every open finding of the checker, holds first (runs nothing)
fdc filing AMZN                           # list a company's SEC filings and download its newest missing ones (docs/filings.md)
scripts\schedule_check.ps1                # registers the daily 07:00 `fdc check` task (backstop; owner's OK first)
```

In a worktree under `.worktrees/` (Git Bash): `PYTHONPATH=src ../../.venv/Scripts/python.exe -m pytest -q`.

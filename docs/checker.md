# The independent checker

Read this before changing a check, a threshold or a hold, and before reading `check_findings`. Paths are under
`src/financial_data_collector/`.

**The checker imports nothing it checks.** `check/` reads the warehouse only through `Store.check_*` methods and
imports nothing from `derive/`, `statements.py` or the collectors (except `http`), so it cannot share their bugs.
Its outside questions (SEC, Yahoo, Tiingo) are read-only GETs through an injected `fetch`/`outside`; tests never
touch the network. Where a check compares stored closes across days (`impossible`), it reads them on their traded
basis with `check/basis.py`, its own copy of `derive/adjust.traded_closes` (never an import of it);
`tests/test_check_basis.py` holds the two to the same closes on the same bars, so change one, change both. A hold
only ever blanks what a view serves (`valuation_latest`, `valuation_scores`, `allocation_proposals` /
`allocation_lines`, and for the statement-line checks `company_lines` / `statement_lines`); raw tables are not
changed by it.

## `check/`

the independent checker: __init__.py (CHECKS, CheckContext, run_check)

- findings.py (Finding)
- basis.py (pure `traded`: the checker's own copy of `derive/adjust.traded_closes`, a yfinance close fetched after a
  later split put back on its traded basis, fed by `Store.check_final_bars` (with `source` and `fetched_at`) and
  `Store.check_splits` (every stored bar's splits, final or not, the checker's own query))
- offline.py (fresh, impossible (its one-day moves judged on the closes as traded; a restated close's stored value
  in the evidence as `from_stored_close` / `to_stored_close`), gaps, closes, recompute; thresholds in config
  `[check]`)
- filings.py (SEC lists a filing the warehouse lacks; a company read from its own reports is caught up with a filing
  whose period, SEC's `reportDate`, its `report_facts` give flows for, `Store.check_report_periods`)
- lines.py (the statement-line checks on annual `financial_line_items`: `repeats` (a flow repeating one round value
  `repeat_years` running), `scale` (a figure `scale_factor` times off both steady neighbors, never a zero; lumpy
  flows and net items that cross zero are left out) and `years` (wrong or shared `fiscal_year` labels, field
  `lines:*`) hold one period end per finding, for every symbol of the CIK
  - `arithmetic` (gross profit, and total assets against liabilities plus equity one way only) and `coverage`
    (missing `CORE_ITEMS`; SIC 6000-6799 spared gross profit and operating income; `[check.coverage_skip]`) warn on
    `own_companies` (held names and the candidates the collector bands) and never hold
  - it keeps its own list of flow items (it may not import `statements.py`) and a test ties it to the concept map;
    `STATEMENT_CHECKS` in `__init__.py` are the only checks that may name a line item or `ALL_LINES` (`lines:*`) as
    a field, and only with a `date_to`, so a statement hold can never reach `valuation_daily`, the engine or the
    bands)
- outside.py (prices2, figures, annual: a second price source and outside statement figures
  - free cash flow against Yahoo's four statement quarters ending on our TTM's period end (`_yahoo_fcf`; "Purchase
    Of PPE" may hold, "Capital Expenditure" only warns), never Yahoo's levered `freeCashflow`
  - `prices2` falls back from Tiingo (free tier, 50 requests an hour, spent by the prices step just before) to
    Alpaca (raw adjustment, never for mutual funds, never a close's own source), stops asking a provider after a
    429/401/403, and puts every close no second source answered into ONE warning (symbol `*`, field `close`,
    evidence `unchecked`, `reason`, `causes`, `why`, `dates`)
  - `annual` warns when the newest annual revenue, net income or operating cash flow of an own company is
    `annual_warn` from Yahoo's, never holds, a non-USD filer is an `info` note)
- calendar.py (NYSE trading days)
- engine.py (`scores`: holds a score with no sources, a link not built the way SEC's are, a percentile outside
  0..100 or a band its percentile does not give, by the checker's own band rule; field `score:<metric>`
  - a fund's `ok` snapshot score no fund can have (P/E at or below 0 or above 200, yield above 0.25, expense ratio
    above 0.03) is held there too, the value in the evidence
  - `ENGINE_CHECKS` = `models.ENGINE_CHECK_NAMES`, `scores` and `split`: the `engine` step re-runs `scores` right
    after the engine writes and `split` right after the split writes, and a test ties each name to one of those
    runs)
- split.py (`split`: each OPEN raw proposal (`Store.check_split_rows`) is held when its lines add up to more than
  the cash (half a cent over) or than cash x its `fraction`, its fraction is not its verdict's (go 1, half 0.5, hold
  0; the checker's own table), a line is not a whole number of dollars of at least 1
  - a line goes to a name the targets file marks `rebalance` exactly `hold` in that account (or whose `rebalance` is
    present but not trades / contributions / hold)
  - to a name the targets file bars from new money (a gated entry, i.e. one with any of `tier` / `conviction` /
    `audited` / `reviewed`, whose `conviction` is not exactly `medium` or `high` or whose `audited` is not a
    `YYYY-MM-DD` date: evidence `barred_names`, placed like a hold name; review-overdue, premium and the weekly cap
    are not re-checked, they need the warehouse's dates and bands)
  - to a name whose exit is decided (an `exit` in the investing folder's `research/pipeline/<T>.json` that is
    neither cancelled nor closed, in whichever account the line is: evidence `exiting_names`; read by the check's
    own `_read_exits`, not `derive/exits.py`; a status file of a line's name that cannot be read is a warn, one of
    any other name says nothing)
  - to a name that account has no entry for (a `pct_of_brokerage` entry is known only under `brokerage`, wherever it
    is filed; a hold name counts under both)
  - or the cash is not a number, or is not the account's USD cash row on its cash_date (half a cent;
    `Store.check_split_cash`, the key mapped through `[allocation.accounts]`; no row or no mapping: a warn)
  - or has no sources (not a non-empty JSON list of records with a kind and a label)
  - a missing or unreadable targets file (nested too deeply too; a number too large for a float is no number) is a
    warn ("cannot check hold names") while a proposal is open
  - reads the targets file and the status files with its own code, not `derive/targets.py` or `derive/exits.py`
  - one finding per proposal with every fault in its message, field `proposal:<id>`, symbol the account key,
    `date_from` the cash date; a closed proposal gets none)
- imports nothing from derive/, statements.py or the collectors

## Tables

`open_holds`, `open_findings` and `warehouse_freshness` are in [statements.md](statements.md), under
`company_lines`.

- `check_runs` (one row per `fdc check` run: `run_id` (start to the millisecond plus six random hex digits,
  sortable), `started_at`, `finished_at`, `derive_run_id`, `checks_run`, `holds`, `warns` found by that run,
  `error`)
- `check_findings` (what the checks found: `check_name`, `symbol`, `field` = a `valuation_daily` column, `*`,
  `score:<metric>` (a `SCORE_METRICS` name, from the `scores` check) or `proposal:<id>` (from the `split` check),
  `date_from`/`date_to`, `severity` `hold|warn|info`, `message`, `evidence` JSON, `first_seen`, `last_seen`,
  `cleared_at`; unique on check, symbol, field, date_from).
  - An open hold (not cleared) covering a row NULLs its fields in `valuation_latest` and sets `status = 'held'`
    (only on a row that was `ok`); `valuation_daily` is never changed by a hold. `fdc check --summary` lists the
    open ones

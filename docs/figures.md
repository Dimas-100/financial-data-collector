# The company figures ledger, and his call first

Read this before changing how investing's `tracking/<T>/` folders are read or published, or the rule (decision D8)
that keeps a thesis's figures back until his own call on the name. What follows describes a version 1 metric list. A
version 2 list (combined watches, "working if" bars, watch points, rivals, outside reports: `reason_watch`,
`watch_points`, `peer_comparison`, `ledger_metrics`, `ledger_peers`, `ledger_outside_topics`, `outside_reports`) is
defined in the header of `derive/figures.py` and of migrations 0062, 0063 and 0064. Paths are under
`src/financial_data_collector/`.

## His call comes first

**His call comes first, here too.** `company_figures` and `falsifier_watch` are a thesis's falsifiers measured, so
`derive/figures.py` reads a name's `tracking/<T>/` folder only once the name is past his own call (decision D8): a
line of the picks journal, or a place in his plan. `derive/his_call.py` holds that rule and is the only place that
does; the workbook asks the same one, and so does the engine for `relative_moves`' `SINCE_REVIEW` window
(`engine._reviewed`): a thesis's `last_reviewed` reaches the view only for a name past his call. A name merely held,
or with only a primer or a research run, publishes nothing. Do not add a second copy of the rule or a way round it.

### `derive/his_call.py`

decision D8 in one place (his own call comes before the system's argument):

- `shown_from(calls, plan, symbol, today)` (the date of his first journal call on the name, one dated after `today`
  not counting yet; "" for a name of his plan with no journal line; None while his call is owed)
- `planned(store, cfg)` (a gated brokerage entry of the targets file now, of the plan as checkpoints first read it,
  or of an `enrolled` / `rescore` checkpoint)
- `read_calls(cfg)` (the journal through `outcomes.read_journal`)
- `read_gate(store, cfg)` -> `Gate(calls, planned)` with `.shown_from` and `.past`
- `brokerage_entries(cfg)` and `new_york_day(now)` (both also read by name from `checkpoints`).
- The workbook (`workbook.shown_from`) and the published ledger (`figures.run`) both ask it and nothing else decides
  it; a name merely held is not past its call

## One rule for a name's files

**One rule says which file is a name's.** A file or folder of the investing repo is read as a name's only when a
ticker names it, in upper case (`symbols.ticker_stem`; `exits.status_symbol` for a `<T>.json`): status files, primer
files, `tracking/<T>/` folders and thesis files (`theses/<T>.md`) alike, in checkpoints, the workbook, the news log,
the figures and the relative moves (`derive/thesis_dates.py`). `<T>-close.json`, `<T>.data.json` and a stray or
lower-case folder are no name. (`check/split.py` writes the rule again on purpose: the checker imports nothing it
checks.)

## `derive/figures.py`

the company figures ledger, published (the investing repo's `tracking/<TICKER>/figures.csv` + `metrics.json`,
contract in its `scripts/ledger.py`; read through `[sources.investing] content_dir` with this module's own code,
nothing imported from investing):

- `read_metrics` (`version` 1, `ticker` the folder's symbol, `status` active|archived, `confirmed` a bool, at most
  12 metrics with a unique id of `[a-z0-9_]{1,40}`, a label, a kind and a unit, at most 8 watch entries (`falsifier`
  a whole number from 1, `metric` an id of the list, `basis` level|yoy, `comparison` < <= > >=, `threshold` a number
  in the metric's own unit, or in PERCENT on a yoy entry (25 means 25%), `quarters` 1|2, `stated` the falsifier's
  own words for its bar, carried as text and "" when absent (investing holds it against the thesis); no `watch` key
  reads as none); a metric's `definition` is never read and an unknown key is left alone)
- `read_rows` (never stricter than investing's writer: a UTF-8 BOM, CRLF line ends and blank lines read, and cells
  are read by the header's column names, which must name the twelve COLUMNS once each, in any order, a column beside
  them not read; a row needs a whole-number `id` no earlier row has, `period_end` and `checked` as YYYY-MM-DD, a
  `period` that is one of the five label forms, whole (`Q<n> FY<yyyy>`, `H<n> FY<yyyy>`, `<n>M FY<yyyy>`,
  `FY<yyyy>`, `YYYY-MM`; anything else is that row's fault), a `metric` of the list, a `kind` line|metric|guidance,
  a `source`, a plain number in `value` with `low` / `high` empty (a guidance row the reverse) and `supersedes`
  empty or an earlier row's id; a blank line skipped)
- `current` (the rows no later row supersedes)
- `read_ledger` (one folder -> `Ledger`, or its problems: `metrics.json: <path> ...` /
  `figures.csv line N: <field> ...`, never a value; a metric list at fault is said alone; a folder with neither file
  is no ledger yet and no problem, `metrics.json` alone is a ledger with no rows, `figures.csv` alone is a problem)
- `unit_problems` (a current row whose own unit is not its metric's:
  `figures.csv line N: unit is not its metric's unit (the row is left out of the watch)`; the ledger still
  publishes, that row with it; a row with no unit is in its metric's)
- `figure_rows` and `watch_rows`, pure: `watch_series` = the metric's current rows with a value in the metric's
  unit, of one length: its quarters (`Q<n> ...`) when it has any (a year's total, a half or a cumulative period
  beside them is then not watched), else its months (`YYYY-MM`) when it has any, else the periods of its newest
  row's length (`FY...` years, a foreign filer's `H<n> ...` halves or `<n>M ...` cumulative months, each `<n>` its
  own length); a row is a figure by its period end AND its label (a quarter and the nine months ending the same day
  are two rows), the later row when two share both
  - `growth` = the period over the row carrying the same label one year earlier (`_label_year_before`: `Q3 FY2025`
    for `Q3 FY2026`, `2025-10` for `2026-10`; a label ending in no year has none) that also ends within
    `YEAR_AGO_DAYS` (10) of the same date a year earlier, as (value - base) x 100 / base worked once and rounded to
    `PLACES` (6): PERCENT, the unit a yoy threshold is written in (5.9 = 5.9%; 115 on 100 is exactly 15),
    `no_prior_year` without such a row, `prior_not_positive` when its value is not above zero
  - `latest_value` the level or that growth, the one number that is published, compared and subtracted from;
    `distance` = latest_value - threshold rounded to `PLACES`
  - `newest_run` = the unbroken run of the newest `quarters` periods, a period joining only when it ends one
    period's length (`STEP_DAYS`: a quarter 76-106 days, a month 20-40, a half 162-202, a year or a cumulative
    period 345-385) before the one after it
  - `counted` = how many of the run could be measured, `beyond` = how many of those meet the comparison
  - `status` `ok` | `no_data` | `no_prior_year` | `prior_not_positive`
- `folders` (the ledger folders by symbol: each folder of `tracking/` a ticker names, `symbols.ticker_stem`, upper
  case and canonicalised, so `BRK-B` is BRK.B and a lower-case or stray folder is no name)
- `build(tracking, past_call=None)` (every folder of `folders`; a symbol `past_call` says is not past his call is
  not read at all: nothing published and no problem; a folder that cannot be read publishes nothing for its symbol
  and one problem row naming at most `MAX_PROBLEMS_SAID` (5) faults, a metric list that is not a JSON object
  included; two folders for one symbol are that symbol's problem; a ledger that reads publishes, and its problem
  row, when it has one, is its `unit_problems`)
- `run(store, cfg, *, now=None)` (from the engine step's `_records`; decision D8: only a name past his call on the
  New York day of `now` is read, by `his_call.read_gate`, the rule the workbook uses, so a name merely held, or with
  only a primer or a research run, publishes nothing until its journal line or its place in his plan; the tables
  hold what the gate lets through that run; no tracking folder: the three tables are made empty and the step says
  so, never an error) -> `FiguresReport(rows, watch, problems, skipped, waiting)` (`waiting`: symbols with a folder
  that was not read).
- It never says a falsifier fired: only a review records that

## Views

- `company_figures` (view over `company_figures_raw`, derived, rebuilt by the engine step's `figures.run` under its
  gate, migration 0038): one row per CURRENT row of a tracked company's figures ledger (a row a later row
  `supersedes` is left out): symbol, metric (the id), label, kind (`line|metric|guidance`, the row's own), unit (the
  row's, the metric's when the row gives none), period_end, period (the file's label: `Q3 FY2026`, `FY2026`,
  `2026-10`), value (NULL on a guidance row, which has low / high; NULL on the others), source (the filing's
  accession plus exhibit or section, or an IR address), checked (the day the fact-check verified it), confirmed (1
  once the owner confirmed the metric list, 0 while proposed), status (the list's `active|archived`). The raw table
  is keyed (symbol, row_id), the row's id in its file.
- `falsifier_watch` (view over `falsifier_watch_raw`): one row per watch entry of a `metrics.json`: symbol,
  falsifier, metric, basis (`level|yoy`), comparison, threshold, quarters, latest_period, latest_value (the newest
  reported value in the metric's unit, or on a `yoy` entry its growth on the same period a year earlier in PERCENT,
  5.9 = 5.9%: the unit `threshold` is in, so a yoy threshold of 25 means 25%), distance (latest_value - threshold,
  percentage points on a yoy entry; growth and distance are each rounded once to 6 decimal places, and the published
  growth is the number compared, so a value exactly at its bar is past only a bar that includes it), beyond (how
  many of the measured periods meet the comparison)
  - status (`ok`; `no_data`: no reported value in the metric's unit; `no_prior_year`: a yoy entry whose newest
    period has no row a year earlier; `prior_not_positive`: it has one, whose value is not above zero; outside `ok`
    latest_value, distance and beyond are NULL, counted 0, latest_period given when there is one)
  - then stated (the falsifier's own words for its bar, "$3.5B"; '' when the entry gives none), counted (how many
    periods of the unbroken run of the newest `quarters` were measured: a missing period breaks the run, so Q3 and
    Q1 with no Q2 count 1), position (the entry's place in the list, from 1; the raw key with symbol), label, unit,
    confirmed and list_status (the metric's label and unit, the list's confirmed and `active|archived`, so a row can
    be worded when its metric has no figure yet).
- `ledger_problems` (view over `ledger_problems_raw`): symbol, problem, one row per symbol with a problem, of two
  kinds: a folder that could not be read (that symbol has no row in the other two until it is fixed), or a current
  row whose unit is not its metric's (the symbol publishes, the row with it in its own unit, and no watch reads that
  row).
- All three are empty with no tracking folder, and none of the three has a row of a symbol that is not past the
  owner's own call yet (decision D8; `derive/his_call.py`: a journal line dated that day or earlier, or a place in
  his plan): its folder is not read, so a name merely held shows no figures until it is called or enrolled, and a
  line taken out of the journal shuts its name again at the next run. That is a second lock beside the reader's own,
  not a reason to drop the reader's.
- Claude OS reads the first two, so keep the names; the columns are only ever added to. Data only: a distance and a
  count, never that a falsifier fired

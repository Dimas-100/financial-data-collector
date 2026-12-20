-- 0038: the company figures ledger - each tracked company's own reported figures, and its falsifier watch.
--
-- All three tables are DERIVED, rebuilt from scratch by the engine step from the investing repo's
-- tracking/<TICKER>/figures.csv and metrics.json (read through [sources.investing] content_dir; the files' contract
-- is investing's scripts/ledger.py, read here with the collector's own code). A row already right is not rewritten;
-- with no tracking folder all three are empty. Readers use the views.
--
-- company_figures_raw: one row per CURRENT row of a figures.csv. The file is append-only and a correction is a later
-- row naming the row it supersedes: a superseded row is not here.
--   row_id      - the row's id in its figures.csv (the key with symbol; not in the view).
--   label       - the metric's label in metrics.json.
--   kind        - the row's own: 'line' (revenue by line, segments), 'metric' (a release metric) or 'guidance'.
--   unit        - the row's, as reported; the metric's when the row gives none. A row in another unit than its
--               metric's is here in its own unit, named in ledger_problems and read by no watch.
--   period_end / period - the sort key and the label, one of five forms: Q3 FY2026, H1 FY2026, 9M FY2026 (the first
--               nine months of the year, cumulative), FY2026, 2026-10.
--   value       - the figure; NULL on a guidance row, which has low / high instead (NULL on the others).
--   source      - the filing's accession plus exhibit or section, or an IR address, as the file gives it.
--   checked     - the day the fact-check verified the row.
--   confirmed   - 1 once the owner has confirmed the metric list, 0 while it is a proposal.
--   status      - the metric list's: 'active' or 'archived'.
--
-- falsifier_watch_raw: one row per watch entry of a metrics.json, in the file's order (position, from 1).
--   falsifier, metric, basis, comparison, threshold, quarters - the entry, as written. basis 'level' reads the
--               metric's value, in the metric's own unit; 'yoy' its growth on the same period a year earlier, in
--               PERCENT (5.9 = 5.9%). threshold is in the same unit: a yoy threshold of 25 means 25%.
--   stated      - the falsifier's own words for its bar ("$3.5B"), carried from the entry; '' when it gives none.
--   The periods watched are the metric's current rows with a value (guidance is none) in the metric's unit, of one
--   length: its quarters
--   when it has any (a year's total, a half or a cumulative period beside them is then not watched), else its months
--   when it has any, else the periods of its newest row's length (years, a foreign filer's halves 'H1 FY2026' or
--   cumulative months '9M FY2026'). A row is a figure by its period end AND its label: a quarter and the nine months
--   that end on the same day are two rows.
--   latest_period / latest_value - the newest of them, and its value on the entry's basis. A yoy value is the period
--               against the row with the same label one year earlier ('Q3 FY2025' for 'Q3 FY2026', '2025-10' for
--               '2026-10') that ends within 10 days of the same date a year earlier: (value - base) x 100 / base,
--               worked once and rounded to 6 decimal places, and only when that earlier value is above zero. That one
--               number is the one compared and the one distance is taken from: 115 on 100 is 15, at a bar of 15.
--   distance    - latest_value - threshold, rounded to 6 decimal places, in the unit of both (percentage points on a
--               yoy entry).
--   counted / beyond - the periods looked at are the unbroken run of the newest `quarters` periods: a period joins
--               the run only when it ends one period's length before the one after it (Q3 and Q1 with no Q2 are a run
--               of one). counted is how many of the run could be measured on the entry's basis (a period with no row
--               a year earlier cannot), beyond how many of those meet `comparison` against `threshold`.
--   status      - 'ok'; 'no_data' (the metric has no reported value in its unit); 'no_prior_year' (a yoy entry whose
--               newest period has no row a year earlier); 'prior_not_positive' (it has one, whose value is not above
--               zero). Outside 'ok', latest_value, distance and beyond are NULL and counted is 0; latest_period is
--               given when there is one.
--   label, unit, confirmed, list_status - the metric's label and unit and the list's confirmed and status ('active'
--               or 'archived'), so a watch row can be worded even when its metric has no figure yet.
-- Data only: a row says a distance and a count. It never says a falsifier fired; only a review records that.
--
-- ledger_problems_raw: one row per symbol whose ledger has a problem; every other symbol is untouched by it. Two
-- kinds. A folder that could not be read by the rules: that symbol publishes no figure and no watch row until it is
-- fixed. Or, in a ledger that reads, a current row whose unit is not its metric's ("... unit is not its metric's unit
-- (the row is left out of the watch)"): the symbol publishes, that row with it, and no watch reads the row. The
-- problem names the file, the line or path and the field at fault, never a value.

CREATE TABLE company_figures_raw (
  symbol TEXT NOT NULL,
  row_id INTEGER NOT NULL,
  metric TEXT NOT NULL,
  label TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('line', 'metric', 'guidance')),
  unit TEXT NOT NULL DEFAULT '',
  period_end TEXT NOT NULL,
  period TEXT NOT NULL,
  value REAL,
  low REAL,
  high REAL,
  source TEXT NOT NULL,
  checked TEXT NOT NULL,
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  status TEXT NOT NULL CHECK (status IN ('active', 'archived')),
  PRIMARY KEY (symbol, row_id)
);

CREATE INDEX idx_company_figures_metric ON company_figures_raw (symbol, metric, period_end);

CREATE VIEW company_figures AS
SELECT symbol, metric, label, kind, unit, period_end, period, value, low, high, source, checked, confirmed, status
FROM company_figures_raw;

CREATE TABLE falsifier_watch_raw (
  symbol TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  falsifier INTEGER NOT NULL,
  metric TEXT NOT NULL,
  label TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT '',
  basis TEXT NOT NULL CHECK (basis IN ('level', 'yoy')),
  comparison TEXT NOT NULL CHECK (comparison IN ('<', '<=', '>', '>=')),
  threshold REAL NOT NULL,
  quarters INTEGER NOT NULL CHECK (quarters IN (1, 2)),
  latest_period TEXT,
  latest_value REAL,
  distance REAL,
  beyond INTEGER,
  status TEXT NOT NULL CHECK (status IN ('ok', 'no_data', 'no_prior_year', 'prior_not_positive')),
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  stated TEXT NOT NULL DEFAULT '',
  counted INTEGER NOT NULL DEFAULT 0 CHECK (counted >= 0),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  PRIMARY KEY (symbol, position)
);

CREATE VIEW falsifier_watch AS
SELECT symbol, falsifier, metric, basis, comparison, threshold, quarters, latest_period, latest_value, distance,
       beyond, status, stated, counted, position, label, unit, confirmed, list_status
FROM falsifier_watch_raw;

CREATE TABLE ledger_problems_raw (
  symbol TEXT PRIMARY KEY,
  problem TEXT NOT NULL
);

CREATE VIEW ledger_problems AS
SELECT symbol, problem FROM ledger_problems_raw;

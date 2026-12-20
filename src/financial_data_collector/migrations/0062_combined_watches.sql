-- 0062: combined watches, two more bases, and his own "working if" bars published (investing design 2026-12-13,
-- "combined watches and quarter-to-quarter bars"; the file contract is investing's scripts/ledger.py).
--
-- A version 2 metric list's watch entry may now read a COMBINED measure instead of one metric: `metrics` (1 to 6 ids,
-- summed per period), with `less` (ids whose sum is taken away) and `over` (ids summed as a divisor: the value is
-- then 100 x numerator / divisor, a percent). A period has a combined value only when every id named has a current
-- row for it (the same period_end AND the same period label) with a value in its metric's unit; a ratio's period
-- whose divisor is not above zero has none. The sum is worked exactly from the figures as written, then rounded
-- once to 6 decimal places like every other published number. The basis is then applied to that series exactly as
-- to one metric's. A version 1 list is read and published exactly as before.
--
-- falsifier_watch_raw: the same columns, in the same order, with the same meanings, but:
--   metric   - one metric's id, as before, or for a combined entry an EXPRESSION of the ids, in this grammar:
--                 numerator   = the `metrics` ids joined by '+', then each `less` id prefixed by '-'
--                 with `over` = numerator '/' divisor, the divisor being the `over` ids joined by '+'; a side of more
--                               than one id is put in parentheses
--              e.g. 'brand_a+brand_b', 'revenue-core_area', '(brand_a+brand_b+brand_c)/revenue',
--              'brand_a/(revenue+other)'. Ids are [a-z0-9_]{1,40}, so '+', '-', '/', '(' and ')' never occur in one.
--              A ratio's value is 100 x that quotient (the '100 x' is implied by its unit, 'percent'). A combined
--              entry of one `metrics` id and no `less` or `over` is written as that id alone: it reads the same.
--   label    - the readable form, the metrics' labels in the same shape: 'Brand A + Brand B', 'Revenue - Core area',
--              '(Brand A + Brand B + Brand C) / Revenue'.
--   unit     - the metrics' unit ('percent' for a ratio).
--   basis    - widened: 'level' and 'yoy' as before, and
--                'qoq'        growth on the quarter just before, in PERCENT like 'yoy' (Q4 FY2026 is the quarter before
--                             Q1 FY2027), worked the same way and only on quarters: the quarter before must carry that
--                             label and end 76 to 106 days earlier; a gap breaks it, and its value must be above zero.
--                'yoy_change' the value less the value of the same-label period a year earlier (paired as 'yoy' pairs
--                             them), in the measure's OWN unit, rounded to 6 places: on a percent measure, percentage
--                             points (a 150bps fall is -1.5). No positive base is needed.
--   status   - widened: 'no_prior_quarter' (a 'qoq' entry whose newest quarter has no value for the quarter just
--              before it). A 'qoq' entry on a measure with no quarterly value is 'no_data'; a 'yoy_change' entry
--              with no year-earlier value is 'no_prior_year'.
-- SQLite cannot change a CHECK in place, so the table is made again with the same columns in the same order and its
-- rows are copied over; the view is made again over it with the columns it had, in the order it had them (Claude
-- OS reads it by name).
--
-- reason_watch_raw: one row per `reason_watch` entry of a version 2 list (his own "working if" bars, set on a
-- numbered reason of the thesis's "Why I own it" section), in the file's order (position, from 1). Every column means
-- what falsifier_watch_raw's does (metric, label, unit, basis, comparison, threshold, quarters, latest_period,
-- latest_value, distance, counted, beyond, status, confirmed, list_status), computed by the same code, but:
--   reason   - the reason's number (in place of falsifier).
--   his_bar  - his own words for the bar, carried verbatim from the entry (in place of stated); '' when it gives none.
--              Nothing checks them against the reason or the figures.
-- It is DERIVED, rebuilt by the engine step with the other ledger tables, behind the same gate (his own call on the
-- name, decision D8) and with the same active / archived handling. Data only: a row says a distance and a count; it
-- never says a reason works or fails.

CREATE TABLE falsifier_watch_new (
  symbol TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  falsifier INTEGER NOT NULL,
  metric TEXT NOT NULL,
  label TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT '',
  basis TEXT NOT NULL CHECK (basis IN ('level', 'yoy', 'qoq', 'yoy_change')),
  comparison TEXT NOT NULL CHECK (comparison IN ('<', '<=', '>', '>=')),
  threshold REAL NOT NULL,
  quarters INTEGER NOT NULL CHECK (quarters IN (1, 2)),
  latest_period TEXT,
  latest_value REAL,
  distance REAL,
  beyond INTEGER,
  status TEXT NOT NULL CHECK (status IN ('ok', 'no_data', 'no_prior_year', 'prior_not_positive',
                                         'no_prior_quarter')),
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  stated TEXT NOT NULL DEFAULT '',
  counted INTEGER NOT NULL DEFAULT 0 CHECK (counted >= 0),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  PRIMARY KEY (symbol, position)
);

INSERT INTO falsifier_watch_new (symbol, position, falsifier, metric, label, unit, basis, comparison, threshold,
                                 quarters, latest_period, latest_value, distance, beyond, status, confirmed, stated,
                                 counted, list_status)
SELECT symbol, position, falsifier, metric, label, unit, basis, comparison, threshold, quarters, latest_period,
       latest_value, distance, beyond, status, confirmed, stated, counted, list_status
FROM falsifier_watch_raw;

DROP VIEW falsifier_watch;
DROP TABLE falsifier_watch_raw;
ALTER TABLE falsifier_watch_new RENAME TO falsifier_watch_raw;

CREATE VIEW falsifier_watch AS
SELECT symbol, falsifier, metric, basis, comparison, threshold, quarters, latest_period, latest_value, distance,
       beyond, status, stated, counted, position, label, unit, confirmed, list_status
FROM falsifier_watch_raw;

CREATE TABLE reason_watch_raw (
  symbol TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  reason INTEGER NOT NULL,
  metric TEXT NOT NULL,
  label TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT '',
  basis TEXT NOT NULL CHECK (basis IN ('level', 'yoy', 'qoq', 'yoy_change')),
  comparison TEXT NOT NULL CHECK (comparison IN ('<', '<=', '>', '>=')),
  threshold REAL NOT NULL,
  quarters INTEGER NOT NULL CHECK (quarters IN (1, 2)),
  latest_period TEXT,
  latest_value REAL,
  distance REAL,
  beyond INTEGER,
  status TEXT NOT NULL CHECK (status IN ('ok', 'no_data', 'no_prior_year', 'prior_not_positive',
                                         'no_prior_quarter')),
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  his_bar TEXT NOT NULL DEFAULT '',
  counted INTEGER NOT NULL DEFAULT 0 CHECK (counted >= 0),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  PRIMARY KEY (symbol, position)
);

CREATE VIEW reason_watch AS
SELECT symbol, reason, metric, basis, comparison, threshold, quarters, latest_period, latest_value, distance,
       beyond, status, his_bar, counted, position, label, unit, confirmed, list_status
FROM reason_watch_raw;

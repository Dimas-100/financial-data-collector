-- 0040: checkpoints. One row per decision event of a name, holding what the collector showed on the event's day, so
-- a decision can later be read beside what was known when it was made.
--
-- checkpoints_raw is a RECORD, kept like check_findings, the proposals, scoreboard_start_raw, band_history_raw and
-- news_log_raw, not derived: a row is written once, the first time the engine step sees the event, and is never
-- updated, deleted or recomputed. The rules that make a band change; a row rebuilt later would be a guess with a
-- date on it.
--
-- event is one of ten, each learned from a file the collector already reads:
--   research    a research run began (the research status file's history: a `researching` entry that starts a run)
--   primer      a primer landed (the primer status file: stage `primed`, its `updated` time)
--   audited     the gate passed (the status history's `audited`)
--   call        the owner's journal line (its own `date`)
--   enrolled    a gated targets entry of the brokerage first seen after the plan was remembered (the run's day)
--   first_fill  the first brokerage buy of the name dated from 3 days before its `enrolled` checkpoint (that date
--               is the day a run saw the gate, which can be days after he set it and bought); none when the
--               brokerage already held the name at the end of the day before those 3 days
--   review      a review finished (the status history's `review_done`)
--   rescore     a gated entry whose tier or target differs from what the name was last recorded with: the newest
--               checkpoint of the name that carries a tier or a target, else the plan as first read (the run's day)
--   trim        a brokerage sale that left shares
--   exit        a brokerage sale that left none
-- A status file's time is dated by its New York day, as the run's day is: the day whose close it saw.
--
-- What a row holds, as of event_date wherever the warehouse keeps history:
--   close, close_date    the newest final close on or before event_date, and its day; both NULL while an open
--                        price hold covers that close (an older close is not put in its place)
--   high_52w, low_52w    the highest and lowest final close of the 365 days ending event_date, on the share basis of
--                        close (a split inside the year is taken out); a close under an open price hold is left out
--   band, measures       the band record's row (band_history) for the name on close_date: its band and its measures
--                        JSON (metric -> {value, percentile_5y, band, status}). Both NULL when the record has no row
--                        for that day, or there is no close_date: nothing is recomputed. band can be NULL beside
--                        measures: a hold blanked it.
--   pe, revenue_ttm, fcf_ttm   the newest valuation_daily row on or before event_date; a value an open hold covers
--                        is NULL, as valuation_latest shows it
--   metrics              JSON, metric -> {value, period}: the newest reported value of each metric of the name's
--                        figures ledger whose period ended on or before event_date ('{}' with no ledger), among
--                        its rows of one period length: its quarters when it has any, else its months, else the
--                        length of its newest row (a year's total is never a quarterly metric's newest value)
-- and as the run that wrote it saw them (no history is kept of these):
--   weight               percent of the brokerage (its positions plus waiting cash) the name is, 0 when it is not
--                        held; NULL when the brokerage is not configured or has no positions
--   target, maximum, tier   the name's entry in the targets file for the brokerage, in percent (NULL without one;
--                        tier NULL on an entry with no gate)
-- seen_at (UTC) is when the row was written.
--
-- checkpoint_start_raw holds one row, written by the first run: first_day, the day checkpoints began (events dated
-- before it never get a row: what the collector showed then was not kept), recorded_at (UTC), and entries, the gated
-- brokerage entries of the targets file as they stood the first time it was read ({symbol: {tier, target}}; NULL
-- until then). Those names were in the plan before checkpoints began, so they are never read as `enrolled`, and a
-- change to one of them is measured from here until it has a checkpoint of its own. Never changed once set.
--
-- The views serve the rows; columns are only ever added to them. Data only: no wording, no verdict.

CREATE TABLE checkpoints_raw (
  symbol TEXT NOT NULL,
  event TEXT NOT NULL CHECK (event IN ('research', 'primer', 'audited', 'call', 'enrolled', 'first_fill', 'review',
                                       'rescore', 'trim', 'exit')),
  event_date TEXT NOT NULL,
  seen_at TEXT NOT NULL,
  close REAL,
  high_52w REAL,
  low_52w REAL,
  band TEXT CHECK (band IN ('cheap', 'usual', 'premium')),
  measures TEXT,                     -- JSON; NULL when the band record has no row for close_date
  pe REAL,
  revenue_ttm REAL,
  fcf_ttm REAL,
  weight REAL,                       -- percent of the brokerage, as seen
  maximum REAL,                      -- percent, as seen
  tier TEXT,
  target REAL,                       -- percent, as seen
  metrics TEXT NOT NULL DEFAULT '{}',
  close_date TEXT,                   -- the day `close`, `band` and `measures` are of
  PRIMARY KEY (symbol, event, event_date)
);

CREATE INDEX idx_checkpoints_symbol_date ON checkpoints_raw (symbol, event_date);

CREATE VIEW checkpoints AS
SELECT symbol, event, event_date, seen_at, close, high_52w, low_52w, band, measures, pe, revenue_ttm, fcf_ttm,
       weight, maximum, tier, target, metrics, close_date
FROM checkpoints_raw;

CREATE TABLE checkpoint_start_raw (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  first_day TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  entries TEXT                       -- JSON {symbol: {tier, target}}; NULL until a targets file is first read
);

CREATE VIEW checkpoint_start AS
SELECT first_day, recorded_at FROM checkpoint_start_raw;

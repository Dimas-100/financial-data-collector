-- 0036: the band record. One row per scored symbol per score date, holding the band and the measures the band views
-- showed that day, so a band can later be shown for a past day without recomputing it.
--
-- band_history_raw is a RECORD, kept like check_findings, the proposals and scoreboard_start_raw, not derived: a row
-- is written once per symbol and score date and is never updated or deleted. The first row written for a day stands,
-- whatever the views show later that day. Its history starts the day this migration shipped: no earlier day is, or
-- can be, filled in.
--
-- A row is what the holding_bands view (held = 1) or the candidate_bands view (held = 0) showed, open holds applied:
-- band is NULL, with hold_ids, while a hold covered a deciding score row. reasons are holding_band's codes and
-- deciding the metrics of the deciding score rows, both comma-joined; agreed / counted as the views give them.
-- measures is a JSON object, metric -> {value, percentile_5y, band, status}, of the symbol's valuation_scores view
-- rows on that date.
--
-- What the band was made under is kept beside it, because a row is never rewritten: rules_version is the split's
-- RULES_VERSION (derive/split.py) at the time the row was recorded, which is raised whenever holding_band or the
-- scores' band / percentile rule changes; cheap_percentile, premium_percentile and history_years are the owner's
-- [engine] thresholds in force at that time, which change a band with no version at all. recorded_at (UTC) is when
-- the row was written. The view serves the rows; columns are only ever added to it. Data only: no wording, no
-- verdict.

CREATE TABLE band_history_raw (
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,                -- the symbol's score date that day
  held INTEGER NOT NULL CHECK (held IN (0, 1)),   -- 1 from holding_bands, 0 from candidate_bands
  band TEXT CHECK (band IN ('cheap', 'usual', 'premium')),   -- NULL while a hold blanked it
  reasons TEXT NOT NULL DEFAULT '',  -- holding_band's codes, comma-joined
  deciding TEXT NOT NULL DEFAULT '', -- the metrics of the deciding score rows, comma-joined
  agreed INTEGER,
  counted INTEGER,
  hold_ids TEXT,                     -- the open holds that blanked the band, as the view listed them
  measures TEXT NOT NULL DEFAULT '{}',
  rules_version INTEGER NOT NULL,    -- the split's RULES_VERSION when the row was recorded
  cheap_percentile REAL NOT NULL,    -- [engine] cheap_percentile in force when the row was recorded
  premium_percentile REAL NOT NULL,  -- [engine] premium_percentile, likewise
  history_years INTEGER NOT NULL,    -- [engine] history_years, likewise
  recorded_at TEXT NOT NULL,
  PRIMARY KEY (symbol, date)
);

CREATE VIEW band_history AS
SELECT symbol, date, held, band, reasons, deciding, agreed, counted, hold_ids, measures, rules_version,
       cheap_percentile, premium_percentile, history_years, recorded_at
FROM band_history_raw;

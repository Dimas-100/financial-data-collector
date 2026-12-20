-- 0031: pick outcomes - every call of the owner's picks journal, add or pass, against the scoreboard's benchmark.
--
-- pick_outcomes_raw is DERIVED, rebuilt from scratch by the engine step (under its gate) from the investing repo's
-- journal/picks.jsonl and the warehouse's adjusted final closes (dividends and splits inside; open price holds read
-- as missing); a row already right is not rewritten. One row per journal line and horizon (6 and 12 months).
--   start_date / end_date - the NAME's closes the return runs between: the newest close on or before the call's
--            date, and the newest on or before the call's date plus the horizon (a month's end clamps: 31 August
--            plus 6 months is 28 February). The benchmark's return is measured over the same two dates.
--   ret / benchmark_ret   - total returns as fractions (0.08 = 8%).
--   status - 'scored'; 'not_yet' (the name or the benchmark has no close on or after the horizon yet: no end date,
--            no returns); 'no_prices' (no close of the name, or of the benchmark, on or before the call's date).
-- The journal's own reason text, moat and predictability are never read.
--
-- pick_problems_raw: one row per journal line that was skipped, "line N: <field> ...", never quoting the line or its
-- values; line 0 is the file itself. Rebuilt with pick_outcomes_raw, so a fixed line leaves it.
-- Neither table is touched while the [scoreboard] benchmark or the journal file is missing.

CREATE TABLE pick_outcomes_raw (
  line_no INTEGER NOT NULL,
  horizon_months INTEGER NOT NULL CHECK (horizon_months > 0),
  call_date TEXT NOT NULL,
  symbol TEXT NOT NULL,
  call TEXT NOT NULL CHECK (call IN ('add', 'pass')),
  band TEXT CHECK (band IS NULL OR band IN ('cheap', 'usual', 'premium', 'not_scored')),
  start_date TEXT,
  end_date TEXT,
  ret REAL,
  benchmark TEXT NOT NULL,
  benchmark_ret REAL,
  status TEXT NOT NULL CHECK (status IN ('scored', 'not_yet', 'no_prices')),
  sources TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY (line_no, horizon_months)
);

CREATE VIEW pick_outcomes AS
SELECT line_no, call_date, symbol, call, band, horizon_months, start_date, end_date, ret, benchmark, benchmark_ret,
       status, sources
FROM pick_outcomes_raw;

CREATE TABLE pick_problems_raw (
  line_no INTEGER PRIMARY KEY,
  problem TEXT NOT NULL
);

CREATE VIEW pick_problems AS
SELECT line_no, problem FROM pick_problems_raw;

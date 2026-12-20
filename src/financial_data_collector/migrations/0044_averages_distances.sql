-- 0044: the averages a stock page's chart draws and how far the close sits from each line its levels table lists,
-- each served as a read-only view.
--
-- moving_averages (symbol, frame, date, ma_short, ma_long): per symbol, frame and date the simple means of the
-- closes derive/shape.py reads (the engine's held-adjusted final closes: adjusted for splits and dividends over every
-- final close, then the closes an open price hold covers left out). Frame `D`, one row per kept final close:
-- `ma_short` the 50-day (the mean of the last 50 such closes), `ma_long` the 200-day (the last 200; the same mean
-- shape.py's `vs_200d` divides by, by the same code, so a page shows one 200-day). Frame `W`, one row per ISO week:
-- `ma_short` the 10-week and `ma_long` the 40-week mean of the weekly closes, a week's close being its last such
-- close and `date` that session (the newest week is the one in progress). A mean is NULL until its window is full; a
-- day or week without even the short one has no row, so a symbol with too short a history has none. A held close
-- has no row and is in no window.
--
-- price_distances (symbol, item, value, close, distance, as_of, basis): per symbol, one row per line found of
--   ma_50, ma_200          the newest D row's averages; basis "closes, split- and dividend-adjusted"
--   high_52w, low_52w      price_range_52w's newest row (migration 0041); basis "closes, split-adjusted, dividends
--                          in": another basis than the averages, which a reader shows
--   cost_brokerage,        the owner's average cost per share (positions_latest.avg_cost) in the accounts the
--   cost_roth              warehouse records at Fidelity (accounts.institution 'fidelity') of type 'brokerage' /
--                          'roth_ira', chosen by institution and type, never by label (more than one account of a
--                          type: weighted by quantity); an account at another institution adds none
-- `close` is the newest final close (as shape.py takes it) and `as_of` its date; `distance` = value / close - 1, a
-- fraction kept to six places, NULL only for a close that is not above zero. A line not found (too short a history,
-- no position, no cost) has no row. When an open price hold covers the newest final close the symbol has no row at
-- all: nothing is measured from a held close, as the engine holds every price-shape row then.
--
-- Both are served from _raw tables, DERIVED, that the engine step rebuilds under its gate for every symbol it scores
-- (derive/averages.py; a row already right is not rewritten; a day, a line or a symbol no longer built is deleted).
-- A dividend or split rescales every earlier adjusted close, so it rewrites the symbol's averages once. Never a
-- source of truth. Columns are only ever added to these views. Data only: no wording, no verdict.

CREATE TABLE moving_averages_raw (
  symbol TEXT NOT NULL,
  frame TEXT NOT NULL,               -- 'D' kept final closes, 'W' ISO weeks folded from them
  date TEXT NOT NULL,                -- the close's date (W: the week's last session)
  ma_short REAL NOT NULL,            -- D: the 50-day; W: the 10-week
  ma_long REAL,                      -- D: the 200-day; W: the 40-week; NULL until its window is full
  PRIMARY KEY (symbol, frame, date)
) WITHOUT ROWID;

CREATE VIEW moving_averages AS
SELECT symbol, frame, date, ma_short, ma_long
FROM moving_averages_raw;

CREATE TABLE price_distances_raw (
  symbol TEXT NOT NULL,
  item TEXT NOT NULL,                -- ma_50, ma_200, high_52w, low_52w, cost_brokerage, cost_roth
  value REAL NOT NULL,               -- the line's price
  close REAL NOT NULL,               -- the newest final close
  distance REAL,                     -- value / close - 1; NULL for a close not above zero
  as_of TEXT NOT NULL,               -- the newest final close's date
  basis TEXT NOT NULL,               -- what `value` is on
  PRIMARY KEY (symbol, item)
) WITHOUT ROWID;

CREATE VIEW price_distances AS
SELECT symbol, item, value, close, distance, as_of, basis
FROM price_distances_raw;

-- 0046: each stock against its sector fund and the market fund, by window, served as a read-only view.
--
-- relative_moves (symbol, window, start_date, end_date, ret, sector_fund, sector_ret, market_fund, market_ret,
-- market_part, sector_part, company_part, as_of): per symbol the engine scores, one row per window measured, every
-- return on the closes derive/shape.py reads (the engine's held-adjusted final closes: adjusted for splits and
-- dividends over every final close, then the closes an open price hold covers left out), the symbol's and each fund's
-- own. A window ends at the symbol's newest final close (`end_date`, and `as_of` the same day) and starts
--   1D, 1W, 1M, 3M, 6M, 1Y   1, 5, 21, 63, 126 and 252 of the symbol's kept closes back
--   YTD                      at the last close of the calendar year before (31 December's, or the last session's)
--   SINCE_REVIEW             at the last close on or before the thesis's `last_reviewed` (investing's thesis
--                            frontmatter, read-only), only for a name past his own call (derive/his_call.py, the one
--                            rule, decision D8); a review on the newest close or after it: a window of no length
-- The funds are the collector's [benchmarks]: `market_fund` the market fund, `sector_fund` the one for the symbol's
-- sector (NULL with no sector or no fund for it: then `sector_ret` and `sector_part` are NULL too), each measured
-- between the same two dates. Returns are fractions kept to six places. The parts: `market_part` = market_ret,
-- `sector_part` = sector_ret - market_ret, `company_part` = ret - sector_ret (ret - market_ret with no sector fund),
-- so the parts add up to `ret`. A window whose start or end close is missing for the symbol or a fund present, too
-- short a history, or no close on or before its day has no row; when an open price hold covers the newest final
-- close the symbol has no row at all: nothing is measured from a held close, as the engine holds every price-shape
-- row then.
--
-- Served from a _raw table, DERIVED, that the engine step rebuilds under its gate for every symbol it scores
-- (derive/relative.py; a row already right is not rewritten; a window or a symbol no longer built is deleted). Never
-- a source of truth. Columns are only ever added to this view. Data only: no wording, no verdict.

CREATE TABLE relative_moves_raw (
  symbol TEXT NOT NULL,
  window TEXT NOT NULL,              -- 1D, 1W, 1M, 3M, 6M, 1Y, YTD, SINCE_REVIEW
  start_date TEXT NOT NULL,          -- the symbol's close the window starts at
  end_date TEXT NOT NULL,            -- the symbol's newest final close
  ret REAL NOT NULL,                 -- the symbol's return, end over start less one
  sector_fund TEXT,                  -- NULL with no sector fund
  sector_ret REAL,
  market_fund TEXT,
  market_ret REAL,
  market_part REAL,                  -- = market_ret
  sector_part REAL,                  -- sector_ret - market_ret; NULL with no sector fund
  company_part REAL,                 -- ret - sector_ret, or ret - market_ret with no sector fund
  as_of TEXT NOT NULL,               -- the newest final close's date
  PRIMARY KEY (symbol, window)
) WITHOUT ROWID;

CREATE VIEW relative_moves AS
SELECT symbol, window, start_date, end_date, ret, sector_fund, sector_ret, market_fund, market_ret, market_part,
       sector_part, company_part, as_of
FROM relative_moves_raw;

-- 0049: the return line of the Fidelity accounts (derive/returns.py, built in the `derive` step; derived tables,
-- rebuilt whole each run). Every definition is in derive/returns.py's header; in short:
--
-- portfolio_returns: one row per scope per replayed day, oldest first.
--   scope                 'brokerage' | 'roth_ira' (a Fidelity account by its type) | 'fidelity' (the two together)
--   date                  the day (YYYY-MM-DD), a day the history replay values
--   value                 holdings at that day's own closes plus cash (the replay: holdings_daily + cash_daily), $
--   deposits              the day's NET flow when it is money in, $ >= 0 (contributions, cash transfers in). A
--                         session's flows are added up first: cash moved in and out the same day, or between
--                         the two accounts in `fidelity`, is neither a deposit nor a withdrawal. A flow dated on
--                         a day with no value counts on the next valued day
--   withdrawals           the day's net flow when it is money out, $ <= 0
--   flow                  deposits + withdrawals (one of the two is always 0)
--   invested              every flow up to and including the day: net money put in, $
--   twr_index             time-weighted growth of $1 from the scope's first day (1.0), deposits taken out; the
--                         return between two days is twr_index(b) / twr_index(a) - 1. Money in is in a day's
--                         base from its start, money out leaves at its end
--   benchmark             the symbol the deposits were put into ([scoreboard] benchmark), NULL when none
--   benchmark_value       the same flows bought into / sold out of the benchmark on their days, valued at
--                         benchmark_close_date's adjusted close, $
--   benchmark_index       the benchmark's own adjusted growth of $1 from the scope's first close, counted only
--                         over days the scope held money at the close before: it stands still while the scope
--                         is empty and starts again at the close of the day money comes back
--   benchmark_close_date  the benchmark close the day was valued at (its newest on or before `date`)
--   complete              1 when every holding had a final close of its own that day; 0 when one used an
--                         earlier close (a fund whose NAV was not out yet)
--
-- portfolio_return_summary: one row per scope, since its first day, at its last day.
--   first_date, last_date, days (calendar days between them), value, deposits, withdrawals, invested,
--   gain = value - invested, twr = twr_index - 1 (cumulative), twr_annual (NULL under 365 days), mwr_annual (the
--   money-weighted annual rate, XIRR on the dated flows and the last value; NULL under 365 days or with no rate),
--   benchmark, benchmark_value, benchmark_gain, benchmark_twr, benchmark_twr_annual, benchmark_mwr_annual,
--   benchmark_close_date, complete (the last day's).
--
-- portfolio_flows_yearly: one row per scope per calendar year (derive/returns.py `yearly`), oldest first.
--   year                  'YYYY'
--   deposits, withdrawals money in ($ >= 0) and out ($ <= 0) that year; net = their sum
--   deposited_to_date     the running net through that year's last day
--   year_end_value        the scope's value on the year's last day on record (the current year: its newest day)
--   twr_year              the year's own time-weighted return: twr_index at its last day over the year before's
--                         last day, less one (the first year from the first deposit day)
--   benchmark_twr_year    the benchmark's adjusted growth over the same days; NULL without a benchmark close
--   partial               1 when the rows do not run from the year's first NYSE session to its last (the first
--                         year, from the first deposit; the current year, to date), else 0
--   first_date, last_date the first and last day of the year on record
--   benchmark_close_date  the benchmark close the year's last day was valued at
--   complete              the year's last day's `complete`

CREATE TABLE IF NOT EXISTS portfolio_returns_raw (
  scope                 TEXT NOT NULL CHECK (scope IN ('fidelity', 'brokerage', 'roth_ira')),
  benchmark             TEXT,
  date                  TEXT NOT NULL,
  value                 REAL NOT NULL,
  deposits              REAL NOT NULL,
  withdrawals           REAL NOT NULL,
  flow                  REAL NOT NULL,
  invested              REAL NOT NULL,
  twr_index             REAL NOT NULL,
  benchmark_value       REAL,
  benchmark_index       REAL,
  benchmark_close_date  TEXT,
  complete              INTEGER NOT NULL CHECK (complete IN (0, 1)),
  PRIMARY KEY (scope, date)
);

CREATE TABLE IF NOT EXISTS portfolio_return_summary_raw (
  benchmark             TEXT,
  scope                 TEXT NOT NULL PRIMARY KEY CHECK (scope IN ('fidelity', 'brokerage', 'roth_ira')),
  first_date            TEXT NOT NULL,
  last_date             TEXT NOT NULL,
  days                  INTEGER NOT NULL,
  value                 REAL NOT NULL,
  deposits              REAL NOT NULL,
  withdrawals           REAL NOT NULL,
  invested              REAL NOT NULL,
  gain                  REAL NOT NULL,
  twr                   REAL NOT NULL,
  twr_annual            REAL,
  mwr_annual            REAL,
  benchmark_value       REAL,
  benchmark_gain        REAL,
  benchmark_twr         REAL,
  benchmark_twr_annual  REAL,
  benchmark_mwr_annual  REAL,
  benchmark_close_date  TEXT,
  complete              INTEGER NOT NULL
);

CREATE VIEW IF NOT EXISTS portfolio_returns AS
SELECT scope, date, value, deposits, withdrawals, flow, invested, twr_index, benchmark, benchmark_value,
       benchmark_index, benchmark_close_date, complete
FROM portfolio_returns_raw;

CREATE VIEW IF NOT EXISTS portfolio_return_summary AS
SELECT scope, first_date, last_date, days, value, deposits, withdrawals, invested, gain, twr, twr_annual,
       mwr_annual, benchmark, benchmark_value, benchmark_gain, benchmark_twr, benchmark_twr_annual,
       benchmark_mwr_annual, benchmark_close_date, complete
FROM portfolio_return_summary_raw;

CREATE TABLE IF NOT EXISTS portfolio_returns_yearly_raw (
  scope                 TEXT NOT NULL CHECK (scope IN ('fidelity', 'brokerage', 'roth_ira')),
  year                  TEXT NOT NULL,
  first_date            TEXT NOT NULL,
  last_date             TEXT NOT NULL,
  deposits              REAL NOT NULL,
  withdrawals           REAL NOT NULL,
  net                   REAL NOT NULL,
  deposited_to_date     REAL NOT NULL,
  year_end_value        REAL NOT NULL,
  twr_year              REAL NOT NULL,
  benchmark_twr_year    REAL,
  benchmark_close_date  TEXT,
  partial               INTEGER NOT NULL CHECK (partial IN (0, 1)),
  complete              INTEGER NOT NULL CHECK (complete IN (0, 1)),
  PRIMARY KEY (scope, year)
);

CREATE VIEW IF NOT EXISTS portfolio_flows_yearly AS
SELECT scope, year, deposits, withdrawals, net, deposited_to_date, year_end_value, twr_year, benchmark_twr_year,
       partial, first_date, last_date, benchmark_close_date, complete
FROM portfolio_returns_yearly_raw;

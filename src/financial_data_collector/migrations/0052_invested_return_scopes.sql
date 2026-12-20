-- 0052: two more scopes on the return line (migration 0049), for Claude OS's Portfolio page (derive/returns.py):
--   picks              the Fidelity `brokerage` account(s), their holdings only (cash left out): what the owner's
--                      own picks did, with every buy a deposit into the holdings and every sale a withdrawal
--   fidelity_invested  every Fidelity `brokerage` + `roth_ira` account, holdings only: the whole portfolio without
--                      the cash it sits beside
-- The scope column's CHECK (migration 0049) named the first three only, and SQLite cannot change a CHECK in place,
-- so the three raw tables are made again with the same columns in the same order, the rows they held are copied
-- over, and the three views are made again over them with the columns they had. They stay DERIVED, rebuilt whole by
-- the derive step. No other column or view changes.

CREATE TABLE portfolio_returns_raw_new (
  scope                 TEXT NOT NULL CHECK (scope IN ('fidelity', 'brokerage', 'roth_ira', 'picks', 'fidelity_invested')),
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
INSERT INTO portfolio_returns_raw_new (scope, benchmark, date, value, deposits, withdrawals, flow, invested,
                                       twr_index, benchmark_value, benchmark_index, benchmark_close_date, complete)
SELECT scope, benchmark, date, value, deposits, withdrawals, flow, invested, twr_index, benchmark_value,
       benchmark_index, benchmark_close_date, complete
FROM portfolio_returns_raw;

CREATE TABLE portfolio_return_summary_raw_new (
  benchmark             TEXT,
  scope                 TEXT NOT NULL PRIMARY KEY CHECK (scope IN ('fidelity', 'brokerage', 'roth_ira', 'picks', 'fidelity_invested')),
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
INSERT INTO portfolio_return_summary_raw_new (benchmark, scope, first_date, last_date, days, value, deposits,
       withdrawals, invested, gain, twr, twr_annual, mwr_annual, benchmark_value, benchmark_gain, benchmark_twr,
       benchmark_twr_annual, benchmark_mwr_annual, benchmark_close_date, complete)
SELECT benchmark, scope, first_date, last_date, days, value, deposits, withdrawals, invested, gain, twr, twr_annual,
       mwr_annual, benchmark_value, benchmark_gain, benchmark_twr, benchmark_twr_annual, benchmark_mwr_annual,
       benchmark_close_date, complete
FROM portfolio_return_summary_raw;

CREATE TABLE portfolio_returns_yearly_raw_new (
  scope                 TEXT NOT NULL CHECK (scope IN ('fidelity', 'brokerage', 'roth_ira', 'picks', 'fidelity_invested')),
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
INSERT INTO portfolio_returns_yearly_raw_new (scope, year, first_date, last_date, deposits, withdrawals, net,
       deposited_to_date, year_end_value, twr_year, benchmark_twr_year, benchmark_close_date, partial, complete)
SELECT scope, year, first_date, last_date, deposits, withdrawals, net, deposited_to_date, year_end_value, twr_year,
       benchmark_twr_year, benchmark_close_date, partial, complete
FROM portfolio_returns_yearly_raw;

DROP VIEW portfolio_returns;
DROP VIEW portfolio_return_summary;
DROP VIEW portfolio_flows_yearly;
DROP TABLE portfolio_returns_raw;
DROP TABLE portfolio_return_summary_raw;
DROP TABLE portfolio_returns_yearly_raw;
ALTER TABLE portfolio_returns_raw_new RENAME TO portfolio_returns_raw;
ALTER TABLE portfolio_return_summary_raw_new RENAME TO portfolio_return_summary_raw;
ALTER TABLE portfolio_returns_yearly_raw_new RENAME TO portfolio_returns_yearly_raw;

CREATE VIEW portfolio_returns AS
SELECT scope, date, value, deposits, withdrawals, flow, invested, twr_index, benchmark, benchmark_value,
       benchmark_index, benchmark_close_date, complete
FROM portfolio_returns_raw;

CREATE VIEW portfolio_return_summary AS
SELECT scope, first_date, last_date, days, value, deposits, withdrawals, invested, gain, twr, twr_annual,
       mwr_annual, benchmark, benchmark_value, benchmark_gain, benchmark_twr, benchmark_twr_annual,
       benchmark_mwr_annual, benchmark_close_date, complete
FROM portfolio_return_summary_raw;

CREATE VIEW portfolio_flows_yearly AS
SELECT scope, year, deposits, withdrawals, net, deposited_to_date, year_end_value, twr_year, benchmark_twr_year,
       partial, first_date, last_date, benchmark_close_date, complete
FROM portfolio_returns_yearly_raw;

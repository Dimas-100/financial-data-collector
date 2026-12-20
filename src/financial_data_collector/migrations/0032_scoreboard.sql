-- 0032: the scoreboard (the opportunity system's D10) - the picks against the same dollars in the benchmark.
--
-- Both tables are DERIVED, rebuilt from scratch by the engine step (under its gate) from the `brokerage` account of
-- [allocation.accounts]: its reconciled transactions (never the raw feed), its replayed holdings_daily + cash_daily,
-- its unexplained_daily, the stocks' raw final closes and the [scoreboard] benchmark's adjusted final closes (its
-- dividends inside); open price holds read as missing. A row already right is not rewritten. Nothing is built, and
-- what is here is kept, until [scoreboard] go_live and benchmark are both set.
--
-- line (with symbol):
--   'picks' (symbol '')    every stock purchase dated on or after go-live, each matched by a purchase of the
--                          benchmark for the same dollars on the same day, each sale by a sale of the same fraction of
--                          its shadow; sold names stay (their proceeds kept as cash). From go-live. Funds are in no
--                          picks or legacy line.
--   'account' (symbol '')  the whole account against its value on go-live and every dollar moved in or out since,
--                          put into or taken out of the benchmark on its day (deposits, withdrawals, transfers of cash,
--                          and unexplained_daily amounts). Waiting cash and the funds show here.
--   'legacy' (a symbol)    a stock still held on go-live from lots opened before it, from its first lot's date.
-- value         units x the day's close plus the line's cash (sale proceeds, dividends); dollars
-- shadow_value  the benchmark units x the day's adjusted close plus the shadow's cash; dollars
-- flows         the dollars put in so far: the cost of the lots opened (picks, legacy), or the opening value plus
--               the money moved since (account)
-- codes         facts about the book, comma-joined: units_differ:<SYMBOL> (the book's units against the positions'),
--               cost_unknown:, no_benchmark_close:, proceeds_unknown:, units_short:, units_unknown:, type_unknown:.
-- Data only: nothing here judges a pick.

CREATE TABLE scoreboard_daily_raw (
  line TEXT NOT NULL CHECK (line IN ('picks', 'account', 'legacy')),
  symbol TEXT NOT NULL DEFAULT '' CHECK ((line = 'legacy') = (symbol != '')),
  date TEXT NOT NULL,
  value REAL NOT NULL,
  shadow_value REAL NOT NULL,
  flows REAL NOT NULL,
  PRIMARY KEY (line, symbol, date)
);

CREATE VIEW scoreboard_daily AS
SELECT line, symbol, date, value, shadow_value, flows FROM scoreboard_daily_raw;

CREATE TABLE scoreboard_lines_raw (
  line TEXT NOT NULL CHECK (line IN ('picks', 'account', 'legacy')),
  symbol TEXT NOT NULL DEFAULT '' CHECK ((line = 'legacy') = (symbol != '')),
  since TEXT NOT NULL,                 -- picks and account: go-live (or the account's first value after it); legacy: its first lot's date
  go_live TEXT NOT NULL,
  benchmark TEXT NOT NULL,
  last_date TEXT NOT NULL,             -- the newest day of the line (picks with no day yet: go-live)
  value REAL NOT NULL,
  shadow_value REAL NOT NULL,
  flows REAL NOT NULL,
  codes TEXT NOT NULL DEFAULT '',
  sources TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY (line, symbol)
);

CREATE VIEW scoreboard_lines AS
SELECT line, symbol, since, go_live, benchmark, last_date, value, shadow_value, flows, codes, sources
FROM scoreboard_lines_raw;

-- 0041: two things a holding's chart marks, each served as a read-only view: the 52-week high and low of every day,
-- and how the price moved on each earnings report.
--
-- price_range_52w (symbol, date, high_52w, low_52w): one row per final close of every symbol the engine scores (not
-- parked, not cash or crypto, not only a benchmark). high_52w / low_52w are the highest and lowest final close of the
-- 365 calendar days ending `date`, that day included, on the share basis of `date`: a close before a split inside
-- the year is divided by the split's factor (dividends are not taken out). A close under an open price hold is in no
-- range, and its split still counts; the held day keeps its row, with the range of the other closes of its year; a
-- day with no close left in its year has NULLs. It is the range a checkpoint keeps for an event of that day
-- (checkpoints.high_52w / low_52w, migration 0040), by the same code (derive/range52.py).
--
-- It is served from price_range_52w_raw, a DERIVED table the engine step rebuilds (a row already right is not
-- rewritten, a day or a symbol no longer built is deleted), and not computed by the view, for two reasons: SQLite has
-- no product aggregate to put a year's closes on one share basis across a split (EXP(SUM(LN())) needs its optional
-- math functions, which a reader's SQLite may lack, and is not exact), and which holds touch a close is the engine's
-- rule (engine.price_holds), which a view would have to restate and could then drift from. Never a source of truth:
-- it is what `prices` and the open holds gave at the last engine run, so a hold opened or cleared since reaches it at
-- the next one (as with price_moves).
--
-- earnings_reactions (symbol, report_date, time_of_day, move, market_move, reaction_date): one row per
-- earnings_events row, every report listed, with how the name's close moved on the session that first traded on it:
--   time_of_day before_open or during   reaction_date is the report day itself, when the name has a final close then
--   time_of_day after_close or NULL     reaction_date is the name's first final close dated after the report day (a
--                                       report with only its day known is read as after the close)
-- move is that close over the name's final close before it, less one (a fraction, 0.012 = up 1.2%, kept to six
-- places), on the reaction day's share basis: a split on the reaction day is taken out (dividends are not).
-- market_move is the market fund's ([benchmarks] market, the fund price_moves measures against) between the SAME two
-- days, the same way. They come from final closes, not from price_moves, which keeps drops only: a day that rose a
-- little has its move here.
-- move is NULL only when a close is missing or held: no session has traded on the report yet (reaction_date is NULL
-- too), the name has no close before the reaction day, or an open price hold covers either close (a held close is
-- never moved from or to, and an older close is not put in its place). market_move is NULL when the fund lacks either
-- close or a hold covers one; a hold on the name's close does not blank it. The move is measured from the close
-- before it, which is the session before unless the name has no bar for that session.
--
-- move, market_move and reaction_date are served from earnings_reactions_raw, a DERIVED table the engine step
-- rebuilds for every symbol it scores (derive/reactions.py; a row already right is not rewritten, a report or a
-- symbol no longer built is deleted), for the same two reasons as the range: the split and the hold rule. The view
-- lists earnings_events itself, so a report is there before the engine has built its row (NULLs), and a name the
-- engine does not score is listed with NULLs. A built row is shown only while its time_of_day is still the
-- report's: if the earnings step has since learned another time, the three are NULL until the next engine run, never
-- the move of the other day. Never a source of truth; a hold found after the build reaches it at the next engine run.
--
-- Columns are only ever added to these views. Data only: no wording, no verdict.

CREATE TABLE price_range_52w_raw (
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,                -- a day the symbol has a final close
  high_52w REAL,                     -- NULL when no close of the year ending `date` is left (every one is held)
  low_52w REAL,
  PRIMARY KEY (symbol, date)
) WITHOUT ROWID;

CREATE VIEW price_range_52w AS
SELECT symbol, date, high_52w, low_52w
FROM price_range_52w_raw;

CREATE TABLE earnings_reactions_raw (
  symbol TEXT NOT NULL,
  report_date TEXT NOT NULL,
  time_of_day TEXT,                  -- the report's time when the row was built; shown only while it stands
  reaction_date TEXT,                -- NULL: no session has traded on the report yet
  move REAL,
  market_move REAL,
  PRIMARY KEY (symbol, report_date)
) WITHOUT ROWID;

-- One seek on earnings_reactions_raw's primary key per report; a reader's "WHERE symbol = ?" reaches earnings_events
-- through its own (symbol, report_date). IS, not =: a NULL time_of_day matches a NULL.
CREATE VIEW earnings_reactions AS
SELECT e.symbol, e.report_date, e.time_of_day, r.move, r.market_move, r.reaction_date
FROM earnings_events e
LEFT JOIN earnings_reactions_raw r
  ON r.symbol = e.symbol AND r.report_date = e.report_date AND r.time_of_day IS e.time_of_day;

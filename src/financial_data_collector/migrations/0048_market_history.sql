-- 0048: the long history of the S&P 500 (daily closes, Shiller's monthly file) and every statistic built from it,
-- served as read-only views.
--
-- What each figure measures is defined in AGENTS.md, "Market history", which repeats the header of
-- derive/market_history.py: they are the authority, and where this comment says less they say the rest.
--
-- Two SOURCE tables, filled by the `market` sync step (collectors/market_history.py) and kept as fetched: a close or
-- a month whose figures did not change is not rewritten, a revision overwrites its row.
--   market_index_closes (symbol, date, close, fetched_at): an index's daily close, the price index as traded
--     (no dividends). The S&P 500 is `^GSPC`, from 1927-12-30, its first close.
--   shiller_monthly (month, price, dividend, earnings, cpi, cape, fetched_at): Robert Shiller's monthly file, one row
--     per month "YYYY-MM" from 1871-01, in his units (price, dividend and earnings in index points, the dividend and
--     earnings at an annual rate). A cell his file leaves empty is NULL: his newest months have a price and no
--     dividend, earnings or CAPE yet, and CAPE begins ten years in.
-- Three plain views over them (nothing stored):
--   history_index (symbol, date, close)                 every close
--   history_index_monthly (symbol, month, date, close)  each month's last close: `date` is the newest close of the
--                                                       month `month` ("YYYY-MM")
--   history_cape (month, cape)                          the months that have a CAPE
--
-- Nine _raw tables, DERIVED, rebuilt by derive/market_history.py; data only. Each is served by the view of its own
-- name without `_raw`, the same columns in the same order. The derive step rebuilds them from the two tables above
-- and from macro_observations (0010); a row already right is not rewritten, a row no longer built is deleted. Never
-- a source of truth. Columns are only ever added to these views. Data only: no wording, no verdict. Every return is
-- a fraction kept to six places.
--
--   history_stats (tab, slice, horizon, basis, n_windows, n_independent, n_up, median, mean, best, best_from, worst,
--     worst_from, share_down, span_start, span_end): one row per statistic; a statistic with no case has no row.
--     `tab` is one of five: cycle, season, highs, holding, rates. The page's other two tabs have no row here:
--     `drawdown` reads history_drawdowns, history_drawdown_paths and history_drawdown_odds, `valuation` reads
--     history_cape_fifths and history_cape_returns. `basis` says what the returns are measured on: `price` (the
--     S&P 500 price index, daily), `total_return` (Shiller, dividends in, before inflation) or `real_total_return`
--     (Shiller, dividends in, after CPI). `n_windows` is how many windows were measured, `n_up` how many of them
--     rose, and `n_independent` how many do not overlap: the same as n_windows where each case is one event, and
--     where a window starts on every day or month the greedy count (the starts walked oldest first, one counted
--     when it is at least the window's length after the last one counted). `median`, `mean`, `best` and `worst` are
--     the window's own return, with one exception: on tab `holding` the rows of a year and longer (horizons 1Y, 5Y,
--     10Y, 20Y) are ANNUALISED, the yearly rate that compounds to the window's return; its 1D row is the day's
--     return as it is. `best_from` / `worst_from` label the window the best and the worst return began at: a year
--     ("1954"), a date ("2008-10-09") or a month ("1929-09"). `share_down` is the share of the windows that ended
--     lower (one that ended where it began is neither up nor down). `span_start` / `span_end` are the first and
--     last day or month of the data the row was measured over.
--   history_midterm_path (day_index, median, p25, p75, n, this_year): the midterm years' path through the year.
--     `day_index` 0 is the year's first session, each value the return against the prior year's last close, across
--     the `n` midterm years that have that session. `this_year` is the current year's own return at that session
--     when it is a midterm year and the session has happened, else NULL.
--   history_drawdowns (peak_date, peak_close, low_date, low_close, depth, days_to_low, recovery_date,
--     days_to_recover, name, source): every fall of 10% or more from a closing record high. `depth` = low_close /
--     peak_close - 1. `days_to_low` and `days_to_recover` (the low to the recovery) are sessions. `recovery_date` is
--     the first close at or above the peak, and it and `days_to_recover` are NULL while the fall is still going.
--     `name` and its `source` come from a seed file by the peak's month and are NULL where it names none.
--   history_drawdown_paths (peak_date, day_index, ret): each fall's path, `ret` against the peak close by session
--     (`day_index` 0 is the peak), to its recovery close or, while it is still going, the newest close. A path
--     stops at `day_index` 1000: a fall that took longer to recover (those of 1973, 2000 and 2007) is cut there, so
--     its last row is not its recovery.
--   history_drawdown_odds (from_depth, to_depth, reached, went_on): of the finished falls that `reached`
--     `from_depth`, how many `went_on` to `to_depth`. A fall still going is in neither count.
--   history_cape_fifths (fifth, cape_low, cape_high, basis, n_windows, n_independent, n_up, median, mean, best,
--     worst, span_start, span_end): the months that have a CAPE and ten years after them (the cases), in fifths by
--     CAPE (1 the lowest, `cape_low` to `cape_high`), with the annualised real total return of the ten years that
--     followed: `basis` is `real_total_return` on every row. `span_start` / `span_end` are the first and the last of
--     the fifth's own case months ("YYYY-MM": the months the CAPE is read on; the last one's ten years end 120
--     months after it). A fifth no month falls in has zero counts and NULL figures and span.
--   history_cape_returns (month, cape, ret_10y_real): the same cases one by one, a row per month that has a CAPE and
--     120 months of real total return after it: its CAPE as the file gives it and the annualised real total return
--     of the ten years that followed. What a scatter of starting CAPE against the next ten years is drawn from;
--     history_cape_fifths is these rows in fifths.
--   history_events (kind, event_date, end_date, ret_3m, ret_6m, ret_12m, months_to_recession, ret_to_recession,
--     peak_date, low_date, depth, low_before_end, source): one row per dated event. `kind` is first_cut, first_hike,
--     inversion or recession, and a column that does not belong to a kind is NULL. A Fed turn is dated the day of
--     the Committee's statement and has the S&P 500's return 3, 6 and 12 months on (NULL until that day has come)
--     and the `source` its seed row names. An inversion is a month, dated its first day, with
--     `months_to_recession` (NULL with none within 36 months) and the return to it. A recession is a run of months:
--     `event_date` is the first day of its first month and `end_date` the LAST day of its last month (NULL while it
--     is still going). `peak_date` is the S&P 500's highest close from 12 months before the first month to the end
--     of that first month, `low_date` its lowest close from that peak to 12 months after `end_date`, and `depth`
--     the low close against the peak close less one (a negative fraction, as history_drawdowns.depth).
--     `low_before_end` is 1 when the low came on or before `end_date` and 0 when it came after; it is NULL while
--     the recession is still going and until the 12 months after its end have passed.
--   market_today (symbol, as_of, close, prev_close, day_ret, ytd_ret, high_close, high_date, off_high, high_52w,
--     low_52w, last_record_date, days_since_record, cycle_year, vote_date, days_from_vote, cape, cape_month,
--     cape_fifth, curve, curve_date, fed_last_move, fed_last_move_date, fed_low, fed_high): one row per index, where
--     it stands at its newest close `as_of`. `high_close` / `high_date` are the record close and `off_high` the
--     close against it. `high_52w` / `low_52w` are over the last 252 sessions. `days_since_record` is sessions.
--     `cycle_year` is election, post_election, midterm or pre_election. `vote_date` is the November vote of
--     `as_of`'s year when that year is even, and of the year BEFORE when it is odd (an odd year has no vote of its
--     own); `days_from_vote` is the calendar days from it to `as_of` (negative before it). `cape` is the newest
--     month's that has one (`cape_month`) and `cape_fifth` the fifth of history_cape_fifths it falls in.
--     `curve` is the newest 10-year less 3-month Treasury spread, in percentage points, on `curve_date`.
--     `fed_last_move` is cut or hike and `fed_last_move_date` the day the new target range took EFFECT, which is
--     the day after the Committee's statement (a history_events turn is dated the statement's day, one day
--     earlier); `fed_low` / `fed_high` are the Fed's target range now, in percent.

CREATE TABLE market_index_closes (
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,
  close REAL NOT NULL,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (symbol, date)
) WITHOUT ROWID;

CREATE TABLE shiller_monthly (
  month TEXT NOT NULL,               -- "YYYY-MM"
  price REAL,
  dividend REAL,                     -- at an annual rate
  earnings REAL,                     -- at an annual rate
  cpi REAL,
  cape REAL,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (month)
) WITHOUT ROWID;

CREATE VIEW history_index AS
SELECT symbol, date, close
FROM market_index_closes;

CREATE VIEW history_index_monthly AS
SELECT c.symbol AS symbol, substr(c.date, 1, 7) AS month, c.date AS date, c.close AS close
FROM market_index_closes c
JOIN (
  SELECT symbol, MAX(date) AS date
  FROM market_index_closes
  GROUP BY symbol, substr(date, 1, 7)
) last ON last.symbol = c.symbol AND last.date = c.date;

CREATE VIEW history_cape AS
SELECT month, cape
FROM shiller_monthly
WHERE cape IS NOT NULL;

CREATE TABLE history_stats_raw (
  tab TEXT NOT NULL,                 -- cycle, season, highs, holding, rates
  slice TEXT NOT NULL,
  horizon TEXT NOT NULL,
  basis TEXT NOT NULL,               -- price, total_return, real_total_return
  n_windows INTEGER NOT NULL,
  n_independent INTEGER NOT NULL,    -- the windows that do not overlap (the greedy count)
  n_up INTEGER NOT NULL,
  median REAL,                       -- tab holding, 1Y and longer: annualised, as mean, best and worst
  mean REAL,
  best REAL,
  best_from TEXT,                    -- the window the best return began at: a year, a date or a month
  worst REAL,
  worst_from TEXT,
  share_down REAL,                   -- the windows that ended lower / n_windows
  span_start TEXT,
  span_end TEXT,
  PRIMARY KEY (tab, slice, horizon, basis)
) WITHOUT ROWID;

CREATE VIEW history_stats AS
SELECT tab, slice, horizon, basis, n_windows, n_independent, n_up, median, mean, best, best_from, worst, worst_from,
       share_down, span_start, span_end
FROM history_stats_raw;

CREATE TABLE history_midterm_path_raw (
  day_index INTEGER NOT NULL,        -- 0 = the year's first session
  median REAL,
  p25 REAL,
  p75 REAL,
  n INTEGER NOT NULL,                -- the midterm years that have this session
  this_year REAL,                    -- NULL outside a midterm year, and for a session not yet traded
  PRIMARY KEY (day_index)
) WITHOUT ROWID;

CREATE VIEW history_midterm_path AS
SELECT day_index, median, p25, p75, n, this_year
FROM history_midterm_path_raw;

CREATE TABLE history_drawdowns_raw (
  peak_date TEXT NOT NULL,
  peak_close REAL NOT NULL,
  low_date TEXT NOT NULL,
  low_close REAL NOT NULL,
  depth REAL NOT NULL,               -- low_close / peak_close - 1
  days_to_low INTEGER NOT NULL,      -- sessions
  recovery_date TEXT,                -- NULL while the fall is still going
  days_to_recover INTEGER,           -- sessions from the low; NULL while the fall is still going
  name TEXT,                         -- from the seed file, by the peak's month; NULL where it names none
  source TEXT,
  PRIMARY KEY (peak_date)
) WITHOUT ROWID;

CREATE VIEW history_drawdowns AS
SELECT peak_date, peak_close, low_date, low_close, depth, days_to_low, recovery_date, days_to_recover, name, source
FROM history_drawdowns_raw;

CREATE TABLE history_drawdown_paths_raw (
  peak_date TEXT NOT NULL,
  day_index INTEGER NOT NULL,        -- 0 = the peak; 1000 at most
  ret REAL NOT NULL,                 -- the close against the peak close
  PRIMARY KEY (peak_date, day_index)
) WITHOUT ROWID;

CREATE VIEW history_drawdown_paths AS
SELECT peak_date, day_index, ret
FROM history_drawdown_paths_raw;

CREATE TABLE history_drawdown_odds_raw (
  from_depth REAL NOT NULL,
  to_depth REAL NOT NULL,
  reached INTEGER NOT NULL,          -- the finished falls that reached from_depth
  went_on INTEGER NOT NULL,          -- those of them that reached to_depth
  PRIMARY KEY (from_depth, to_depth)
) WITHOUT ROWID;

CREATE VIEW history_drawdown_odds AS
SELECT from_depth, to_depth, reached, went_on
FROM history_drawdown_odds_raw;

CREATE TABLE history_cape_fifths_raw (
  fifth INTEGER NOT NULL,            -- 1 = the lowest CAPE
  cape_low REAL,
  cape_high REAL,
  basis TEXT NOT NULL,               -- real_total_return
  n_windows INTEGER NOT NULL,
  n_independent INTEGER NOT NULL,
  n_up INTEGER NOT NULL,
  median REAL,                       -- the ten years after, real total return, annualised; NULL with no month
  mean REAL,
  best REAL,
  worst REAL,
  span_start TEXT,                   -- the fifth's first case month
  span_end TEXT,                     -- its last (the ten years after it end 120 months later)
  PRIMARY KEY (fifth)
) WITHOUT ROWID;

CREATE VIEW history_cape_fifths AS
SELECT fifth, cape_low, cape_high, basis, n_windows, n_independent, n_up, median, mean, best, worst, span_start,
       span_end
FROM history_cape_fifths_raw;

CREATE TABLE history_cape_returns_raw (
  month TEXT PRIMARY KEY,            -- "YYYY-MM": a month with a CAPE and 120 months of real total return after it
  cape REAL NOT NULL,
  ret_10y_real REAL NOT NULL         -- the ten years after, real total return, annualised
) WITHOUT ROWID;

CREATE VIEW history_cape_returns AS
SELECT month, cape, ret_10y_real
FROM history_cape_returns_raw;

CREATE TABLE history_events_raw (
  kind TEXT NOT NULL,                -- first_cut, first_hike, inversion, recession
  event_date TEXT NOT NULL,
  end_date TEXT,                     -- the last day of a recession's last month; NULL while it is going
  ret_3m REAL,
  ret_6m REAL,
  ret_12m REAL,
  months_to_recession INTEGER,       -- an inversion's; NULL with none within 36 months
  ret_to_recession REAL,
  peak_date TEXT,                    -- a recession's
  low_date TEXT,
  depth REAL,                        -- a recession's: the low close / the peak close - 1
  low_before_end INTEGER,            -- 1 the low on or before end_date, 0 after; NULL until end_date + 12 months
  source TEXT,
  PRIMARY KEY (kind, event_date)
) WITHOUT ROWID;

CREATE VIEW history_events AS
SELECT kind, event_date, end_date, ret_3m, ret_6m, ret_12m, months_to_recession, ret_to_recession, peak_date,
       low_date, depth, low_before_end, source
FROM history_events_raw;

CREATE TABLE market_today_raw (
  symbol TEXT NOT NULL,
  as_of TEXT NOT NULL,               -- the newest close's date
  close REAL NOT NULL,
  prev_close REAL,
  day_ret REAL,
  ytd_ret REAL,
  high_close REAL,                   -- the record close
  high_date TEXT,
  off_high REAL,                     -- the close against the record close
  high_52w REAL,                     -- over the last 252 sessions
  low_52w REAL,
  last_record_date TEXT,
  days_since_record INTEGER,         -- sessions
  cycle_year TEXT,                   -- election, post_election, midterm, pre_election
  vote_date TEXT,                    -- an odd year's is the vote of the year before
  days_from_vote INTEGER,            -- calendar days, negative before the vote
  cape REAL,
  cape_month TEXT,
  cape_fifth INTEGER,
  curve REAL,                        -- 10-year less 3-month Treasury, percentage points
  curve_date TEXT,
  fed_last_move TEXT,                -- cut, hike
  fed_last_move_date TEXT,           -- the day the range took effect: the statement's day + 1
  fed_low REAL,
  fed_high REAL,
  PRIMARY KEY (symbol)
) WITHOUT ROWID;

CREATE VIEW market_today AS
SELECT symbol, as_of, close, prev_close, day_ret, ytd_ret, high_close, high_date, off_high, high_52w, low_52w,
       last_record_date, days_since_record, cycle_year, vote_date, days_from_vote, cape, cape_month, cape_fifth,
       curve, curve_date, fed_last_move, fed_last_move_date, fed_low, fed_high
FROM market_today_raw;

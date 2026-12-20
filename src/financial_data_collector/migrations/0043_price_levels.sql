-- 0043: the lines a stock page's chart draws by rule: support and resistance zones and trend lines, on daily bars and
-- on ISO weeks folded from them, each served as a read-only view.
--
-- price_levels (symbol, frame, kind, rank, low, high, touches, close, distance, as_of): per symbol and frame (`D`
-- daily, `W` weekly) the nearest 2 zones above the last close (`resistance`) and the nearest 2 below it (`support`),
-- `rank` 1 the nearest. A zone is pivot prices (a high or low that is the extreme of 5 bars each side, from the last
-- 260 bars of its frame) chained while each is within half the frame's 14-bar ATR of the one before: `low` and
-- `high` its lowest and highest pivot (two places), `touches` how many pivots it holds. `close` is the last final
-- close and `as_of` its date (the same on both frames: the last week is dated by its last session); `distance` is the
-- zone's nearest edge over that close, less one (resistance: `low`; support: `high`), a fraction kept to six places,
-- 0 when the close lies inside the zone (`low` <= close <= `high`: its side is decided by its middle, so a zone that
-- straddles the close would otherwise read a resistance below it or a support above it), NULL only for a close that
-- is not above zero.
--
-- trend_lines (symbol, frame, direction, from_date, from_price, to_date, to_price, now_value, broke_on, as_of): per
-- symbol and frame at most one `up` line (through the last two pivot lows, the later higher) and one `down` line
-- (through the last two pivot highs, the later lower), only when the first pivot is within 120 bars of the last bar.
-- `now_value` is the line's value at the last bar, not rounded. A line is kept after a close goes through it:
-- `broke_on` is the date of the first close after the first pivot under an up line or over a down line, NULL while
-- none has. A frame on which the rule finds no line has no row.
--
-- The rule is the swing desk's (webull_api/swingdesk/levels.py at webull 216f44eb), carried as a copy in
-- derive/levels.py; keeping a broken line is the one difference. Built from final daily_bars (split-adjusted, so
-- every level is on today's share basis; webull's bars are dividend-adjusted too, so an older level can differ from
-- its by the dividends since). No price hold applies: the checker's holds are about `prices` closes.
--
-- Both are served from _raw tables, DERIVED, that the engine step rebuilds under its gate for every symbol it scores
-- that has final daily bars (a row already right is not rewritten; a level, a line or a symbol no longer built is
-- deleted). Never a source of truth. Columns are only ever added to these views. Data only: no wording, no verdict.

CREATE TABLE price_levels_raw (
  symbol TEXT NOT NULL,
  frame TEXT NOT NULL,               -- 'D' daily bars, 'W' ISO weeks folded from them
  kind TEXT NOT NULL,                -- 'resistance' (its middle at or over the close) or 'support'
  rank INTEGER NOT NULL,             -- 1 = the nearest the close on its side, 2 = the next
  low REAL NOT NULL,
  high REAL NOT NULL,
  touches INTEGER NOT NULL,
  close REAL NOT NULL,               -- the last final close
  distance REAL,                     -- nearest edge / close - 1 (resistance: low; support: high); 0 inside it
  as_of TEXT NOT NULL,               -- the date of the last final bar
  PRIMARY KEY (symbol, frame, kind, rank)
) WITHOUT ROWID;

CREATE VIEW price_levels AS
SELECT symbol, frame, kind, rank, low, high, touches, close, distance, as_of
FROM price_levels_raw;

CREATE TABLE trend_lines_raw (
  symbol TEXT NOT NULL,
  frame TEXT NOT NULL,               -- 'D' or 'W'
  direction TEXT NOT NULL,           -- 'up' or 'down'
  from_date TEXT NOT NULL,           -- the first pivot's bar
  from_price REAL NOT NULL,
  to_date TEXT NOT NULL,             -- the second pivot's bar
  to_price REAL NOT NULL,
  now_value REAL NOT NULL,           -- the line at the last bar, not rounded
  broke_on TEXT,                     -- the first close through it; NULL while none has gone through
  as_of TEXT NOT NULL,               -- the date of the last final bar
  PRIMARY KEY (symbol, frame, direction)
) WITHOUT ROWID;

CREATE VIEW trend_lines AS
SELECT symbol, frame, direction, from_date, from_price, to_date, to_price, now_value, broke_on, as_of
FROM trend_lines_raw;

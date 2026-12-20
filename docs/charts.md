# What a stock page's chart draws: ranges, reactions, levels, averages, relative moves

Read this before changing a line, zone, average or comparison a chart shows, and before reading its view. All of
them are pure modules whose rows `engine.py` publishes ([engine.md](engine.md)). Paths are under
`src/financial_data_collector/`.

## `derive/range52.py`

the 52-week range (pure; imports nothing from the engine or the store): `range_52w(bars, day, held)` (one day's
range, what a checkpoint keeps) and `series(bars, held)` ((date, high, low) for every final bar of a symbol, each
exactly `range_52w` of that date: one pass, two sliding windows over the kept closes for a day whose year holds no
split that rebases an older close, and `range_52w` itself over that year's bars for a day whose year does, so there
is one way of taking a split out; a held day keeps its row, a day with no close left has None, None). The engine
step publishes `series` as `price_range_52w_raw` (migration 0041). It is a derived table and not a view because
SQLite has no product aggregate to rebase a year's closes across a split and because which holds touch a close is
`engine.price_holds`' rule

## `derive/reactions.py`

earnings-day reactions (pure): `reaction_date(dates, report_date, time_of_day)` (`SAME_DAY` = before_open, during:
the report day when it is one of the name's final-close dates; else the first date after it; None when there is
none), `move_between(bars, dates, start, end, held)` (the close on `end` over the close on `start`, less one, the
start close divided by every split dated after it up to `end`, rounded to `PLACES` 6; None when either day has no
bar, either is held, or the start close is zero), `build(reports, bars, held, market_bars, market_held)`
((report_date, time_of_day, reaction_date, move, market_move) per report: the name's move from its final close
before the reaction day, the market fund's between the same two days). The engine step publishes it as
`earnings_reactions_raw` (migration 0041)

## `derive/levels.py`

The swing desk this rule came from was retired with webull on 2026-12-19, so this is the only copy in use.

the chart's support and resistance zones and trend lines (pure; imports nothing from the engine or the store): a
copy of the swing desk's rule (webull 216f44eb `webull_api/swingdesk/levels.py`; `K` 5, `WITHIN` 120, `WINDOW` 260,
`MERGE_ATRS` 0.5, `KEEP` 2, `ATR_BARS` 14), on bars `(date, open, high, low, close)` with an ISO date text:

- `pivots` (a high or low that is the extreme of K bars each side and beyond the K before it)
- `atr` (the simple mean of the last 14 true ranges, the first bar's its high - low; None with fewer bars)
- `zones` (the pivots of the last WINDOW bars, sorted and chained while within MERGE_ATRS x ATR, the nearest KEEP
  above the close and below it)
- `trend` (`up` through the last two pivot lows when the later is higher, `down` through the last two highs when the
  later is lower, its first pivot within WITHIN bars; KEPT after a close goes through it, with `broke_on`: the one
  difference from webull, which drops it)
- `weeks` (ISO weeks folded: first open, highest high, lowest low, last close, dated by the last session)
- `build` (the rule on days and on weeks)
- `table_rows` (the rows the engine publishes, with `rank` and `distance`).
- `tests/test_levels.py` replays webull's tests on the same bars. Its bars are final `daily_bars` (split-adjusted);
  no price hold applies to them (the holds are about `prices` closes)

## `derive/averages.py`

the chart's averages and the levels table's distances from the close (pure; imports only `shape.AVERAGE_BARS` and
`levels.weeks`):

- `daily` (per held-adjusted final close the 50-day (`SHORT_BARS`) and the 200-day (`AVERAGE_BARS`, shape.py's,
  imported: one 200-day), each the sum of its window over its length as shape.py takes it, None until full)
- `week_closes` (each ISO week's last close, dated by that session: `levels.weeks`)
- `weekly` (the 10- and 40-week means of those, `WEEK_SHORT` / `WEEK_LONG`)
- `average_cost` (one cost per kind of account: the one position's own, or weighted by quantity)
- `table_rows` (the rows the engine publishes: averages with at least the short mean; distances `ITEMS` against the
  newest final close, none when a hold covers it; `BASIS_AVERAGE`, `BASIS_RANGE`, `BASIS_COST` are each row's
  `basis`; `FIDELITY` and `COST_ITEMS` say which accounts' cost is drawn)

## `derive/relative.py`

the stock against its sector fund and the market (pure; imports nothing from the engine or the store):

- `WINDOWS` (1D 1, 1W 5, 1M 21, 3M 63, 6M 126, 1Y 252: the symbol's own kept closes back)
- `YTD` and `SINCE_REVIEW` (from its last close on or before a day: 31 December of the year before, the thesis's
  `last_reviewed`)
- `window_starts(end, last_reviewed)` (the windows of one symbol)
- `moves(adj, market_adj, sector_adj, windows)` (per window measured (window, start_date, end_date, ret,
  sector_fund, sector_ret, market_fund, market_ret, market_part, sector_part, company_part): each fund between the
  symbol's two dates, returns to `PLACES` 6, parts from those so they add up to `ret`; with no sector fund its
  columns NULL and the company part against the market; a window missing a close, or one not above zero, of any
  symbol present is left out)

## `derive/thesis_dates.py`

the day each thesis was last reviewed (read-only, never raises on a file): `read(content_dir)` ({ticker:
last_reviewed} from `theses/*.md` of the investing folder, iterated as `universe.read_investing_tickers` does, `_*`
and README left out; the ticker `symbols.ticker_stem` of the file stem; the field from the frontmatter only, a
comment and quotes allowed, kept only as a real `YYYY-MM-DD` day; nothing else of a thesis is read)

## Views

- `price_range_52w` (view over `price_range_52w_raw`, derived, rebuilt by the engine step under its gate, migration
  0041): symbol, date, high_52w, low_52w: one row per final close of every symbol the engine scores
  (`Store.engine_symbols`: not parked, not cash or crypto, not only a benchmark), the highest and lowest final close
  of the 365 calendar days ending `date` (that day included) on `date`'s share basis (a close before a split inside
  the year divided by the split's factor; dividends not taken out). A close under an open price hold is in no range
  and its split still counts; the held day keeps its row; NULLs when no close of the year is left. It is
  `range52.range_52w` of that day, the function `checkpoints.high_52w` / `low_52w` are written with, so the two
  agree on the same bars and holds; a checkpoint is a record and keeps what was shown, this is rebuilt, so they part
  when a close is restated or a hold opens or clears later. A row already right is not rewritten (a sync with no new
  close writes none); a hold found after the build reaches it at the next engine run, as with `price_moves`
- `earnings_reactions` (view over `earnings_events` LEFT JOIN `earnings_reactions_raw`, derived, rebuilt by the
  engine step under its gate, migration 0041): symbol, report_date, time_of_day, move, market_move, reaction_date:
  one row per `earnings_events` row, every report listed.
  - `reaction_date` is the session that first traded on the report: the report day itself for `before_open` /
    `during` when the name has a final close that day, the name's first final close dated after the report day for
    `after_close` and for NULL (a report with only its day known is read as after the close); NULL when no such
    session exists yet.
  - `move` is that close over the name's final close before it, less one (a fraction kept to six places, 0.012 = up
    1.2%), on the reaction day's share basis (a split on that bar taken out, dividends not); `market_move` the
    market fund's (`[benchmarks] market`) between the SAME two days, the same way. They are computed from final
    closes (`derive/reactions.py`), not read from `price_moves`, which keeps drops only: a day that rose a little
    has its move.
  - `move` is NULL only when a close is missing or held (no session yet, no close before the reaction day, or an
    open price hold on either close: a held close is never moved from or to and an older one is not put in its
    place); `market_move` NULL when the fund lacks either close or a hold covers one, and a hold on the name's close
    does not blank it.
  - A built row is shown only while its `time_of_day` IS the report's (the earnings step may learn the time later):
    until the next engine run the three are NULL, never the other day's move. A name the engine does not score is
    listed with NULLs. A row already right is not rewritten; columns are only ever added
- `price_levels` (view over `price_levels_raw`, derived, rebuilt by the engine step under its gate, migration 0043):
  symbol, frame, kind, rank, low, high, touches, close, distance, as_of: per symbol the engine scores that has final
  `daily_bars`, and per frame (`D` the daily bars, `W` ISO weeks folded from them), the nearest 2 zones above the
  last final close (`resistance`: a zone whose middle is at or over it) and the nearest 2 below (`support`), `rank`
  1 the nearest, by the swing desk's rule (`derive/levels.py`): pivots of the last 260 bars of the frame (the
  extreme of 5 bars each side) chained while within half the frame's 14-bar ATR, `low` / `high` the zone's lowest
  and highest pivot (two places), `touches` how many it holds. `close` is the last final close and `as_of` its date
  on both frames; `distance` = the nearest edge over the close, less one (resistance: `low`; support: `high`), a
  fraction kept to six places, and 0 when the close lies inside the zone (`low` <= close <= `high`: the side is
  decided by the middle, so a straddling zone would otherwise read a resistance below the close or a support above
  it). The newest weekly bar is the week in progress, so a `W` zone can change mid-week and settles with the week's
  last session. A frame with no ATR yet (fewer than 14 bars) or no pivot has no row; fewer than 2 a side are kept as
  found. Split-adjusted bars, so every level is on today's share basis (dividends not taken out); no price hold
  applies. A row already right is not rewritten; columns are only ever added. Data only
- `trend_lines` (view over `trend_lines_raw`, derived, the same step and gate, migration 0043): symbol, frame,
  direction, from_date, from_price, to_date, to_price, now_value, broke_on, as_of: per symbol and frame at most an
  `up` line (through the last two pivot lows, the later higher) and a `down` line (through the last two pivot highs,
  the later lower), only when the first pivot is within 120 bars of the last; prices two places, `now_value` the
  line at the last bar, not rounded. A line is kept after a close goes through it: `broke_on` is the first close
  after its first pivot under an up line or over a down line, NULL while none has (the stock page draws it faded
  from its break). No row when the rule finds no line. A row already right is not rewritten; columns are only ever
  added. Data only
- `moving_averages` (view over `moving_averages_raw`, derived, rebuilt by the engine step under its gate, migration
  0044): symbol, frame, date, ma_short, ma_long: per symbol the engine scores, the simple means of the closes
  `derive/shape.py` reads (the engine's held-adjusted final closes: split- and dividend-adjusted over every final
  close, then the closes an open price hold covers left out). Frame `D`, one row per kept close: `ma_short` the
  50-day, `ma_long` the 200-day (the mean `vs_200d` divides by, by the same code: one 200-day). Frame `W`, one row
  per ISO week dated by its last session (the newest week the one in progress): the 10-week and the 40-week of the
  weekly closes (each week's last close). A mean is NULL until its window is full; a day or week without the short
  one has no row, so too short a history has none; a held close has no row and is in no window. A dividend or split
  rescales every earlier adjusted close, so it rewrites the symbol's rows once; otherwise a row already right is not
  rewritten. Columns are only ever added. Data only
- `price_distances` (view over `price_distances_raw`, derived, the same step and gate, migration 0044): symbol,
  item, value, close, distance, as_of, basis: how far the newest final close sits from each line the stock page's
  levels table lists, one row per line found: `ma_50`, `ma_200` (the newest `D` row's; basis "closes, split- and
  dividend-adjusted"), `high_52w`, `low_52w` (`price_range_52w`'s newest row; basis "closes, split-adjusted,
  dividends in"), `cost_brokerage`, `cost_roth` (`positions_latest.avg_cost` of the accounts at Fidelity,
  `accounts.institution` 'fidelity', of type `brokerage` / `roth_ira`, chosen by institution and type, never by
  label; two accounts of one type weighted by quantity; an account at another institution adds none). `close` is the
  newest final close as shape.py takes it, `as_of` its date; `distance` = value / close - 1, a fraction kept to six
  places, NULL only for a close not above zero. No row for a line not found; none at all while an open price hold
  covers the newest close. A row already right is not rewritten; columns are only ever added. Data only
- `relative_moves` (view over `relative_moves_raw`, derived, rebuilt by the engine step under its gate, migration
  0046): symbol, window, start_date, end_date, ret, sector_fund, sector_ret, market_fund, market_ret, market_part,
  sector_part, company_part, as_of: per symbol the engine scores, one row per window measured, the stock against its
  sector fund and the market fund (`[benchmarks]`: `market`, and `sectors` of the symbol's sector), each the fund's
  own return between the symbol's two dates. Every return is on the closes `derive/shape.py` reads (held-adjusted
  final closes: split- and dividend-adjusted over every final close, then the closes an open price hold covers left
  out), a fraction kept to six places.
  - `window`: `1D`, `1W`, `1M`, `3M`, `6M`, `1Y` (1, 5, 21, 63, 126, 252 of the symbol's kept closes back), `YTD`
    (from the last close of the calendar year before) and `SINCE_REVIEW` (from the last close on or before the
    thesis's `last_reviewed`, investing's `theses/<T>.md` frontmatter, read-only; only for a name past his call,
    `derive/his_call.py`, decision D8; a review on the newest close or after it is a window of no length).
    `end_date` = `as_of` = the newest final close.
  - The parts: `market_part` = market_ret, `sector_part` = sector_ret - market_ret, `company_part` = ret -
    sector_ret, so they add up to `ret`; with no sector fund (a fund, an unclassified company) `sector_fund`,
    `sector_ret` and `sector_part` are NULL and `company_part` = ret - market_ret.
  - No row for a window missing a start or end close of the symbol or a fund present, too short a history or no
    close on or before its day; none at all while an open price hold covers the newest close. The source of a stock
    page's day %, its "today against its sector fund and the market" and its performance tiles. A row already right
    is not rewritten; columns are only ever added. Data only

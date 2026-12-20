# Market history

The long history of the S&P 500, measured (migration 0048): the feed behind a market history page. The `market` step
stores the sources, `derive` builds every statistic from them, and a reader gets views. Data only: no wording, no
verdict; every return is a fraction kept to six places. `derive/market_history.py`'s header states each definition
and is the authority; the list below repeats it, so change the two together.

**The `market` step** (`sync._step_market`, after `macro`; `collectors/market_history.py`). Three parts, each on its
own: one that fails is a part of the step's message and never stops the others, and what is stored stays. The step
is `error` only when no source answered and at least one failed; a part that was not asked (no FRED key, his file
not due) counts neither way. Its message reads `S&P 500: N closes new or revised; rates: N observations new or
revised; Shiller: N months new or revised` (or `Shiller: not due (read YYYY-MM-DD)`).

Each feed reaches back to where its own record stops. A refresh window that started "N days before today" whatever
is stored would leave a hole for good after any stretch longer than N days without a fetch (the whole record is
asked again only when its first close is missing), and the session-counted statistics would then be wrong with no
sign of it. So each start is the earlier of two days: the window's first day, and the newest row stored.

- **S&P 500 closes**: `^GSPC` through yfinance, the price index as traded (no dividends), in `market_index_closes`.
  The first fetch is the whole record from **1927-12-30**, the index's first close; later runs read the last 30 days
  again, or from the newest stored close when that is older (`index_start`), and a store whose oldest close is after
  1927-12-30 is read whole again. The statistics begin with 1950. The
  closes before it are there for two things and nothing else: a record is one only against every close since 1927
  (the high of September 1929 was not passed until 1954-09-22, so no close of 1950 to 1954 under it is a record or
  the peak of a fall), and 1950 needs a prior year-end. A close that is not final (`models.is_final`) is never
  written, and neither is a close of zero or less: no index closes there, and every return measured against one
  would divide by it and stop the whole rebuild. The message names the days left out (`; N closes of zero or less
  left out (YYYY-MM-DD, ...)`, the first five). An answer with no close to keep is a failure once the newest stored
  close is more than 4 days old (`INDEX_QUIET_DAYS`): yfinance hands back an empty frame when its request fails.
- **FRED's history series**: `GS10`, `TB3MS`, `T10Y3M`, `USREC` (`HISTORY_SERIES`: each is read by a statistic, and
  a series nothing reads is not fetched), each from its own first month into `macro_observations`, then the last 400
  days again, or from its newest stored observation when that is older (`series_start`). A tuple of their own with
  their own start: `macro.SERIES` keeps its six ids and its three-year first fetch, and `_step_macro` decides its
  depth by its own six. Needs `FRED_API_KEY`; without it this part is not asked (`FRED_API_KEY not set; rates
  skipped`) and the other two run.
- **Shiller's monthly file**: price, dividend, earnings, CPI and CAPE by month from 1871-01, in `shiller_monthly`,
  read with xlrd. **Shiller's `ie_data.xls` dropped into `inbox/` is read by the market step and moved to
  `inbox/processed`; the step otherwise finds the current file on shillerdata.com every 25 days**
  (`SHILLER_EVERY_DAYS`; his page links each month's upload under a new address, and the old Yale address stopped in
  October 2023; `shiller_link` follows an https link only and takes the file named exactly `ie_data.xls` before
  any other match). A dropped file is matched by name (`ie_data*.xls`, `is_shiller_file`); `ingest`, `fdc import`
  and the console's inbox count leave it for this step, and `fdc import` of one that is not in the inbox says to
  drop it there, since no sync looks anywhere else. One that cannot be read stays in the inbox, is said on every
  sync and never stands in for a read: his page is asked as if the inbox held none. Content read before is moved
  without being read again; a second copy under the same name is kept in `inbox/processed` beside the first with
  eight hex digits of its content in its name. A fetch that fails keeps the stored months and says `Shiller file not
  fetched; drop ie_data.xls into the inbox (...)`. **An older copy is never written**: a file whose newest month is
  before the newest stored month had no dividend, earnings or CAPE yet for its own last months, and writing it
  would empty the figures he has filled in or revised since (`sync._older_copy`). Dropped, it is moved to
  `inbox/processed`, is not noted as a read (the 25 days do not start again and his page is still asked) and the
  message says `Shiller: <name> not written: it ends YYYY-MM, before the stored YYYY-MM (an older copy); moved to
  processed`. Fetched from his page (a newer file was dropped by hand), it is noted as a read and not written.

**What a re-run changes.** With nothing new, a second `fdc sync` rewrites no row of `market_index_closes`,
`shiller_monthly` or the nine derived tables, `fetched_at` included. The one thing that moves is the exception the
"Idempotent steps" rule names: every read of his file is noted in `ingested_files` (kind `shiller`, keyed by the
file's content), and that note is the clock of the 25 days, since a file with nothing new moves no month's
`fetched_at`. So once every 25 days an identical file moves that one row's `ingested_at`, and nothing else.

**The statistics** (`derive/market_history.py`; `rebuild(store)` runs last in the `derive` step, builds all nine
tables before writing any, and writes them through `Store.replace_market_history`: a row already right is not
written, a row no longer built is deleted; a builder that fails is `; market history failed: <Error>: <message>` at
the end of the step's message (the failure's own text cut at 300 characters), never a failed step, and the stored
rows stay. The store replaces the tables one at a time, each in its own transaction: should the store itself fail
partway, the tables before it hold the new rows and the rest the old, until the next `derive` makes all nine
again). `closes` are the index's daily closes, basis `price`; `shiller` is the monthly file, the only source with
dividends and CPI.

- **A close "on day X"** is the last close on or before X (`close_on_or_before`): the exchange was closed on
  election days until 1984, and a month's last day can be a weekend.
- **A window that is not over is no case.** A calendar year counts through `last_full_year`, a month through
  `last_full_month`, and a window that ends on a day (3 months after a vote, a year after a low) only once a close
  on or after that day exists. Nothing is measured to "the newest close so far".
- **A statistic with no case is no row.**
- **`span_start` / `span_end`** are the first and last close a row used: the oldest window's start and the newest
  window's end. A calendar year's start is the prior year's last close, so 1950's is in December 1949. A row
  measured on Shiller's months has months there ("1871-01").
- **Labels** (`best_from` / `worst_from`) are the year a window began in: a calendar year or a month by its own
  year, November to April and the year-end stretch by the year they start in. A window measured from every day or
  month is labelled by the day ("2020-03-23") or the month ("1929-09") it starts on, and one day's return by that
  day ("1987-10-19").
- **`n_independent`** is `n_windows` where each case is one event. Where a window starts on every day or month the
  windows share most of their days, and it is the greedy count (`independent`): the starts walked oldest first, one
  counted when it is at least the window's length after the last one counted.
- **`share_down`** is the share of the windows that ended lower; one that ended where it began is neither up nor
  down, so `n_up / n_windows` and `share_down` need not sum to 1.
- **A record** is a close strictly above every close before it (`record_days`); the high a fall is measured from is
  the highest close so far. Both are measured over every close stored, those before 1950 included. Only what is
  dated 1950-01-03 or later is reported: a record day, a fall by its peak, a window by its start.
- **The election cycle** (tab `cycle`): the four years of the cycle by `year % 4`, each year's last close over the
  prior year's (horizon `cal_year`); `after_vote`, the close on each midterm vote day to the close 3, 6 and 12
  months later to the day; `midterm_low`, the midterm year's lowest close to the close one year after it. The vote
  day is computed (`vote_day`: the first Tuesday after the first Monday of November), never fetched.
- **The midterm year's path** (`history_midterm_path`): each midterm year's return by session against the prior
  year's last close, then per session the median and the middle half across those years. The year in progress is
  never one of the cases: it is the line drawn over them (`this_year`).
- **The seasons** (tab `season`): each calendar month (its last close over the prior month's, horizon `1M`); the two
  halves, `nov_apr` and `may_oct`, between the last closes of October and April (horizon `6M`); and `year_end`, the
  close before December's last five sessions to January's second close (horizon `7D`: seven sessions).
- **Falls from a record** (`history_drawdowns`, `history_drawdown_paths`, `history_drawdown_odds`): an episode
  starts at a close at the highest close so far that the next close is below, and ends at the first close at or
  above it; it is kept when its lowest close is 10% or more under the peak (on the six-place depth) and the peak is
  in 1950 or later. Days are sessions. A fall still going has no recovery: it is listed, its path runs to the newest
  close (1,000 sessions at most), and it is in neither count of the odds. The first peak listed is 1955-09-23: the
  dips of 1950 and 1953 are inside the fall from 1929's high and are no episode of their own. There is no `drawdown`
  row in `history_stats`.
- **After a record** (tab `highs`): the close 21, 63 and 252 sessions on (horizons `1M`, `3M`, `12M`) over the close
  of each session from 1950, for the sessions that closed at a record (slice `record`) and for every session (slice
  `all`).
- **Holding periods** (tab `holding`, slice `all`): horizon `1D`, each session of 1950 and later over the close
  before it (basis `price`); horizons `1Y`, `5Y`, `10Y` and `20Y` from every month of `total_return_index`,
  Shiller's price with each month's dividend put back (`TR[t] = TR[t-1] x (P[t] + D[t] / 12) / P[t-1]`), before
  inflation (basis `total_return`) and after (`real_total_return`). The figures of a year and longer are a year's
  rate (annualised), a day's is the day's return. The index stops at the first month missing a price or a dividend
  (his newest months have no dividend yet); when it stops before the file's last month that has both, the derive
  step's message counts the months left out.
- **Valuation** (`history_cape_returns`, `history_cape_fifths`): a case is a month that has a CAPE (Shiller's price
  over ten years of real earnings) and ten years of `total_return_index` after it (`cape_cases`), with the
  annualised real total return of those ten years (basis `real_total_return`). `history_cape_returns` lists the
  cases one by one (month, cape, ret_10y_real): the points of a scatter of starting CAPE against the next ten
  years. `history_cape_fifths` is the same cases in fifths by CAPE: the four boundaries between the fifths are the
  20th, 40th, 60th and 80th percentile of the cases' CAPE, and a CAPE on a boundary is in the lower fifth
  (`cape_fifth_of`). A fifth's `span_start` / `span_end` are the first and the last of its own case months, the
  months the CAPE is read on (the last one's ten years end 120 months after it), where a `history_stats` row's span
  runs to its newest window's end. There is no `valuation` row in `history_stats`.
- **A Fed turn** (`history_events` kinds `first_cut`, `first_hike`; tab `rates`) is a row of `seeds/fed_turns.csv`
  and nothing else: the first cut after at least two hikes with no cut between, or the first hike after at least
  two cuts, each with its source. The event has the close on or before its date to the close 3, 6 and 12 months
  later to the day, once that day has come; the statistics are slices `first_cut` and `first_hike`, horizons `3M`,
  `6M`, `12M`, labels the turn's date. A turn before 1950-01-03 is not listed.
- **An inversion** is a month whose 10-year yield (`GS10`) is under the 3-month bill's (`TB3MS`). An episode starts
  on the first inverted month after at least twelve months that were not (`inversion_starts`), so two inverted
  stretches less than twelve months apart are one episode. Its event is dated the first of that month, with the
  months to the first recession that began in it or within the 36 months after (NULL with none), and the index from
  the inversion month's last close to the last close of the month that recession began in.
- **A recession** is a run of months FRED's `USREC` marks 1 (`recession_runs`), listed when it began in 1950 or
  later, from the first day of its first month (`event_date`) to the last day of its last (`end_date`). `USREC`
  dates a recession from the month after NBER's peak. `peak_date` is the highest close from twelve months before its
  first month to the end of that first month: the index is often above its old high again before a recession ends
  (1980, 1991), and a rebound inside it is no peak. `low_date` is the lowest close from that peak to twelve months
  after its end; `depth` the low over the peak less one; `low_before_end` 1 when the low came on or before
  `end_date`, else 0, and NULL until those twelve months are over. One still going has no `end_date`: its low is the
  lowest so far. The twelve-month reach can leave a true record outside it (1970, 2001), so a recession's `depth`
  can be a little shallower than the same fall's in `history_drawdowns`.
- **Today** (`market_today`, one row per index): where the index stands at its newest close. `fed_last_move` and
  `fed_last_move_date` are the newest change in FRED's `DFEDTARU` among the stored rows, NULL when they hold none:
  the day the new range took effect, which is the day after the Committee's statement, so a turn the seed dates
  2026-09-16 is `hike`, 2026-09-17 here. `curve` is the newest `T10Y3M` (daily), where the inversion episodes are
  read off the monthly `GS10` and `TB3MS`.

**The two seed files** (`seeds/`, read by `load_drawdown_names` and `load_fed_turns`; a row of the wrong width, a
date or month written wrong or there twice, or an unknown kind stops the rebuild with a `ValueError` naming the file
and, for a wrong width, the line; `tests/test_market_history_seeds.py` holds their shape). Each row was checked by
hand against its source, and a row that cannot be is left out.

- `drawdown_names.csv` (`peak_month,name,source`): a plain name for a fall, by the month its peak is in, with the
  https address of a page that names that decline (the Federal Reserve, Federal Reserve History, NBER or a major
  outlet). Only a fall the code lists can be named; one nobody names has no row and shows by its dates. The test's
  `PEAKS` is the list of peaks the derive step computed: add a new fall's peak there with its name.
- `fed_turns.csv` (`date,kind,source`): a turn in the FOMC's target for the federal funds rate, dated the day of the
  Committee's statement, with that statement's address on federalreserve.gov. The list begins with 1994-02-04, the
  first change the Committee announced: the Board's own table of target changes begins in July 1990 and has no turn
  before it. The St. Louis Fed's reconstructed target series for 1982 to 1993 (FRED `DFEDTAR`) is not used: by this
  definition it would add fifteen turns between 1983 and 1989, several of them moves of a sixteenth or an eighth of
  a point in a target that was never announced. By the definition 1998-09-29 is no first cut (one hike came before
  it) and 1997-03-25 is a first hike (three cuts did). A new turn is a new row, with the statement it is read from.

## Modules

- `derive/market_history.py`: the long history of the S&P 500, measured (migration 0048; every definition is in its
  header and in "Market history"): pure builders over the index's closes, Shiller's months and FRED's series, each
  returning one `_raw` table's rows as tuples in `store.HISTORY_TABLES`' column order, fractions to six places
  (`cycle_stats`, `midterm_path`, `season_stats`, `drawdowns` / `drawdown_paths` / `drawdown_odds`, `forward_stats`,
  `holding_stats` over `total_return_index`, `cape_returns` and `cape_fifths` over `cape_cases`, `rate_events`,
  `today_row`; `stat_row` makes a `history_stats_raw` row and `independent` the greedy count), the two seed loaders
  (`load_drawdown_names`, `load_fed_turns`, over `_seed_rows`: a slip in a seed is a ValueError naming the file) and
  `rebuild(store)`, the one that reads the store and writes: all nine tables built before any is written, through
  `Store.replace_market_history`, so a second run over the same data writes nothing and a builder that fails leaves
  the stored rows; it returns the row counts the `derive` step's message shows
- `collectors/market_history.py` (the long market record's three feeds, nothing stored here: `index_closes`, the S&P
  500's daily closes `^GSPC` through yfinance from `INDEX_START` 1927-12-30, `index_start` saying where the next
  fetch begins; `history_series`, FRED's `HISTORY_SERIES` `GS10`, `TB3MS`, `T10Y3M`, `USREC` each from its own start
  (`series_start`) through `macro.collect_series`, the one loop that scrubs the key; `shiller_file` /
  `shiller_link`, Robert Shiller's monthly `ie_data.xls` found on his page shillerdata.com (an https link only, the
  file of that exact name before any other), `xls_rows` and `shiller_rows` reading it with xlrd into
  `models.ShillerMonth`, `is_shiller_file` the name the inbox leaves for the `market` step; see "Market history")

## Tables and views

- `market_index_closes` (table, the `market` step, migration 0048): symbol, date, close, fetched_at: an index's
  daily close, the price index as traded (no dividends); the S&P 500 is `^GSPC`, from 1927-12-30. A close that did
  not change is not rewritten. Views over it, nothing stored: `history_index` (symbol, date, close) and
  `history_index_monthly` (symbol, month, date, close: each month's last close)
- `shiller_monthly` (table, the `market` step, migration 0048): month ("YYYY-MM", from 1871-01), price, dividend,
  earnings (the last two at an annual rate), cpi, cape, fetched_at: Robert Shiller's monthly file in his units; a
  cell his file leaves empty is NULL (his newest months have a price and no dividend, earnings or CAPE yet). View
  `history_cape` (month, cape): the months that have a CAPE
- `history_stats` (view over `history_stats_raw`, derived, rebuilt by the `derive` step, migration 0048): tab
  (`cycle|season|highs|holding|rates`; `drawdown` and `valuation` have their own tables), slice, horizon, basis
  (`price|total_return|real_total_return`), n_windows, n_independent, n_up, median, mean, best, best_from, worst,
  worst_from, share_down, span_start, span_end: one row per statistic, every return a fraction to six places, a
  statistic with no case no row. Data only: no wording, no verdict. A reader words it and never computes; columns
  are only ever added (see "Market history" for what each row measures)
- `history_midterm_path` (day_index, median, p25, p75, n, this_year)
- `history_drawdowns` (peak_date, peak_close, low_date, low_close, depth, days_to_low, recovery_date,
  days_to_recover, name, source: every fall of 10% or more from a record close, `name` / `source` from
  `seeds/drawdown_names.csv` by the peak's month, NULL where it names none)
- `history_drawdown_paths` (peak_date, day_index, ret)
- `history_drawdown_odds` (from_depth, to_depth, reached, went_on)
- `history_cape_fifths` (fifth, cape_low, cape_high, basis, n_windows, n_independent, n_up, median, mean, best,
  worst, span_start, span_end: `basis` is `real_total_return`, the span the fifth's first and last case month)
- `history_cape_returns` (month, cape, ret_10y_real: the same cases one by one, the points of a scatter)
- `history_events` (kind `first_cut|first_hike|inversion|recession`, event_date, end_date, ret_3m, ret_6m, ret_12m,
  months_to_recession, ret_to_recession, peak_date, low_date, depth, low_before_end, source; a column that is not
  the kind's is NULL): views over the `_raw` table of the same name, derived, the same step and migration
- `market_today` (view over `market_today_raw`, derived, the same step and migration): one row per index at its
  newest close: symbol, as_of, close, prev_close, day_ret, ytd_ret, high_close, high_date, off_high, high_52w,
  low_52w (the last 252 sessions), last_record_date, days_since_record, cycle_year, vote_date, days_from_vote, cape,
  cape_month, cape_fifth, curve, curve_date, fed_last_move (`cut|hike`), fed_last_move_date, fed_low, fed_high

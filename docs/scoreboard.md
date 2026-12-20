# Pick outcomes and the scoreboard

Read this before changing how his calls or his purchases are measured against the benchmark, and before reading
`pick_outcomes` or the scoreboard's views. Paths are under `src/financial_data_collector/`.

## `derive/outcomes.py`

the picks journal's outcomes (the investing repo's `journal/picks.jsonl`, contract in its
`scripts/picks_journal.py`; read through `[sources.investing] content_dir`):

- `read_journal` (pure: needs only `date` YYYY-MM-DD, `ticker` (canonicalised), `call` add|pass and `seen_summary`
  true or false; `band` kept when cheap|usual|premium|not_scored; a blank line skipped; every other line a
  `(line number, "line N: <field> ...")` problem, skipped, never quoting the line or a value; an undecodable file
  one problem at line 0)
- `add_months` (clamped to the month's end)
- `pick_outcomes` (pure: at `HORIZONS` 6 and 12 months; start = the name's newest adjusted final close on or before
  the call's date, the benchmark from its newest close on or before that same date; `not_yet` until both have a
  close on or after the horizon; end = the name's newest on or before the horizon, the benchmark's on or before that
  same end date; `ret = end / start - 1`; `no_prices` without a start for either; adds and passes alike)
- `run` (from the engine step's `_records`; skipped, rows kept, with no `[scoreboard] benchmark` or no journal file;
  closes `engine.held_adjusted_bars(traded_closes(final_bars), open_holds)`) ->
  `OutcomesReport(calls, scored = calls with a horizon scored, problems, skipped)`

## `derive/scoreboard.py` (decision D10)

the index comparison (decision D10):

- `build_lines`, pure; the `brokerage` account's reconciled `transactions`, never the raw feed; day axis = the
  benchmark's adjusted final closes, held dates dropped; a stock at its final close as traded (`engine.held_bars`
  over `adjust.traded_closes`), its splits on the lots' units; within a day: price split, corporate-action rows,
  cash, reinvest, buy, sell.
  - A `buy` of a `STOCK_TYPES` symbol opens a lot (cost -amount, else units x price, else `cost_unknown:`), `pick`
    on or after go_live, else `legacy`, its shadow buying the benchmark for the cost at the newest benchmark close
    on or before the trade date (none: `no_benchmark_close:`)
  - a `sell` takes FIFO across legacy and pick lots, its proceeds to them by units, each lot's shadow selling the
    same fraction into shadow cash (units the book lacks: `units_short:`)
  - a cash `dividend` (and a `fee` / `other` with cash and no units) to the open lots by units, a `reinvest` adds
    its units and takes its dollars from their cash the same way
  - `other` / `transfer` rows with units, netted per symbol and day, add to the open lots by units (shadow
    untouched: never a free pick), with no open lot opening a `legacy` lot of unknown cost (on or after go_live also
    `corporate_unmatched:<SYMBOL>` on the picks line: a spin-off's shares are in no line)
  - units taken away leave the open lots by units as a sale at that day's close, each lot's shadow selling the same
    share of itself (`left_at_close:<SYMBOL>` on each line they left), except within `SPLIT_DAYS` of a reverse split
    (factor under 1), where they only scale the lots (the split's own row)
  - a price split (`Store.splits_by_symbol`) multiplies the open lots' units unless `history.split_recorded` finds
    it among those rows (units before = open units less the rows of the `SPLIT_DAYS` before the ex-date; only
    corporate-action rows are searched, so a buy of the same units never reads as the split).
  - Lines: `picks` (every benchmark day from go_live, 0 against 0 before the first; always returned),
    `legacy`/<SYMBOL> (a symbol still holding legacy units on go_live, from its first legacy lot's date), `account`
    (holdings_daily + cash_daily from go_live to its newest value; the shadow opens with the newest value on or
    before go_live at the go-live benchmark close, each flow dated after it buys or sells the benchmark on its day;
    flows = opening value + net flows).
  - Value = units x close + the lots' cash; shadow = shadow units x benchmark + shadow cash; flows = cost of the
    lots opened so far; `units_differ:<SYMBOL>` on a line holding it when the book's units on the last day differ
    from the positions' by more than `UNITS_TOLERANCE` (0.5%) of them.
  - SCHD and other funds are left out of the picks and legacy lines; the whole-account line carries them
- `run` (from `_records`; skipped, rows kept, with no `[scoreboard] go_live`, no benchmark, no `brokerage` in
  `[allocation.accounts]` or no benchmark closes; a purchase on or after go_live of a symbol of unknown type adds
  `type_unknown:<SYMBOL>` to the picks line; D10's guard: the first build records its go_live through
  `Store.scoreboard_first_go_live` (`scoreboard_start_raw`, never changed), and a build whose configured go_live
  differs still builds with it but codes every line `go_live_moved`, gone again once the date is set back) ->
  `ScoreboardReport(days, lines, skipped, go_live_moved)`.
- Reads `Store.scoreboard_transactions`, `scoreboard_account_values`, `scoreboard_flows` (contribution, withdrawal,
  symbol-less (or money-market) transfer amounts, plus `unexplained_daily.amount`), `split_asset_types`,
  `split_positions`, `splits_by_symbol`; writes `replace_scoreboard`

## Views and config

- `pick_outcomes` (view over `pick_outcomes_raw`, derived, rebuilt by the engine step's `outcomes.run` under its
  gate, migration 0031): one row per picks-journal line and horizon (6, 12 months): line_no, call_date, symbol, call
  (`add|pass`), band (as he saw it, or NULL), horizon_months, start_date / end_date (the name's closes: the newest
  on or before the call's date, and on or before the call's date plus the horizon, a month's end clamped), ret and
  benchmark_ret (total returns on adjusted final closes, fractions; the benchmark over the same two dates),
  benchmark, status (`scored`, `not_yet`: the name or the benchmark has no close on or after the horizon yet,
  `no_prices`: no close of either on or before the call's date), sources.
- `pick_problems` (view over `pick_problems_raw`): line_no, problem (`line N: <field> ...`, never a value; line 0 =
  the file). Both kept as they are while `[scoreboard] benchmark` or the journal file is missing. Data only
- `scoreboard_daily` / `scoreboard_lines` (views over `scoreboard_daily_raw` / `scoreboard_lines_raw`, derived,
  rebuilt by the engine step's `scoreboard.run` under its gate, migration 0032; decision D10): `scoreboard_daily`
  line (`picks|account|legacy`), symbol (`''` except on a `legacy` row), date, value, shadow_value, flows, keyed
  (line, symbol, date)
  - `scoreboard_lines` line, symbol, since, go_live, benchmark, last_date, value, shadow_value, flows (the newest
    day's), codes (comma-joined `units_differ:` `cost_unknown:` `no_benchmark_close:` `proceeds_unknown:`
    `units_short:` `units_unknown:` `type_unknown:` `left_at_close:` `corporate_unmatched:`, each `:<SYMBOL>`, and
    `go_live_moved` on every line when the configured go_live is not the first build's), sources, keyed (line,
    symbol).
  - The picks are stock purchases from go-live against the same dollars in the benchmark on the same days (sales
    mirrored, exited names kept, dividends on both sides); SCHD and other funds are left out of the picks; the
    whole-account line carries them; positions bought before go-live are the `legacy` pairs, from their own dates.
    Both kept as they are while `[scoreboard]` go_live or benchmark, the `brokerage` account or the benchmark's
    closes are missing. Data only
- `[scoreboard]` in config.toml (`config.ScoreboardSettings`): `go_live` (YYYY-MM-DD, a quoted string or a bare TOML
  date) and `benchmark` (a symbol, canonicalised), both None by default and the owner's alone; anything else in the
  table is a ConfigError naming it. Nothing is scored against a benchmark without them
- `scoreboard_start` (view over `scoreboard_start_raw`, a RECORD, migration 0034): one row, `first_go_live` (the
  `[scoreboard] go_live` of the first scoreboard build that ran) and `recorded_at` (UTC); written once by
  `Store.scoreboard_first_go_live`, never changed or deleted. A build whose configured go_live differs codes every
  `scoreboard_lines` row `go_live_moved` (decision D10: the scoreboard cannot pick its own start)

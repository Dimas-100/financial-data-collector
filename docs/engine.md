# The valuation engine: scores, drops, bands

Read this before changing the `engine` step, a score, a band, a drop's causes or the band record, and before reading
their views. The weekly split is in [split.md](split.md), what a chart draws in [charts.md](charts.md), what the
step says and when it stops in [sync.md](sync.md). Paths are under `src/financial_data_collector/derive/`.

## The building blocks

- adjust.py (pure: `traded_closes`, a bar back on its traded basis, and `adjusted_closes`, the split- and
  dividend-adjusted closes of traded bars; see `prices` in [collecting.md](collecting.md))
- sources.py (pure builders of the `sources` lists engine rows carry: filing links built from CIK + accession, safe
  feed links)
- shape.py (pure price shape: off the 52-week high, vs the 200-day average, the week against the market and sector
  funds, own volatility `volatility_2y`: sample sd of the daily log returns of the adjusted closes in the 730 days
  to the day x sqrt(252), a fraction, needs a close 700 days back, no band)

## `engine.py`

the `engine` step's orchestrator: waits for a check run covering the newest derive, reads open holds as missing
values (`apply_holds`, `price_holds`, `held_bars`; `held_adjusted_bars`: closes adjusted over every final bar, then
held dates dropped)

- one row per symbol and metric -> valuation_scores_raw
- each symbol's drops -> price_moves
- every final close of each scored symbol with its adjusted value -> adjusted_closes_raw (the SAME
  `held_adjusted_bars` series every price window reads, paired with the traded close of the day;
  `Store.replace_adjusted_closes` / `keep_adjusted_closes`, the same no-churn pair as the range; migration 0060,
  read by investing's track-record command, because `prices.adj_close` is spliced)
- the 52-week range of every final day of each scored symbol -> price_range_52w_raw (`held_dates`: the dates
  `held_bars` drops; `Store.replace_range_52w` one symbol at a time, a day already right not rewritten, then
  `Store.keep_range_52w` deletes a symbol no longer scored; `EngineReport.ranges` counts the days, and the step's
  message and row count do not)
- each scored symbol's earnings-day reactions -> earnings_reactions_raw (`reactions.build` over
  `Store.earnings_reports`, the same bars and held dates, and the market fund's raw final bars and its own held
  dates, read once per run; `Store.replace_earnings_reactions` / `keep_earnings_reactions`, the same no-churn pair;
  `EngineReport.reactions`)
- for each of those symbols with final `daily_bars` its chart levels -> price_levels_raw and trend_lines_raw
  (`levels.table_rows` over `Store.daily_bars_final`; `Store.replace_price_levels` / `keep_price_levels` and
  `replace_trend_lines` / `keep_trend_lines`, the same no-churn pair keyed by (frame, kind, rank) and (frame,
  direction), so `_replace_of_symbol` takes a `key` of more than one column; kept only for the symbols that have
  final bars; `EngineReport.levels` counts the zone and line rows, and the step's message and row count do not)
- each scored symbol's averages and its distances from the close -> moving_averages_raw and price_distances_raw
  (`averages.table_rows` over the SAME `held_adjusted_bars` series `shape.py` reads, so the 200-day is `vs_200d`'s,
  the range's newest day just built, and `Store.average_costs` read once per run; `Store.replace_moving_averages` /
  `keep_moving_averages` keyed by (frame, date) and `replace_price_distances` / `keep_price_distances` keyed by
  item, the same no-churn pair; `EngineReport.averages` / `distances` count the rows, and the step's message and row
  count do not)
- each scored symbol's move against its sector fund and the market by window -> relative_moves_raw (`relative.moves`
  over the SAME series and the funds' own held-adjusted closes (`benchmark`), windows from `relative.window_starts`
  of the newest final close, none when a price hold covers it; the `SINCE_REVIEW` day from `thesis_dates.read` of
  the investing folder, kept only for a name past his call by `his_call.read_gate` (`_reviewed`, read once per run,
  its day from `run(..., now=)`, which the sync step passes as the one clock it reads before the engine; his_call is
  imported inside it: his_call -> outcomes -> engine; the window is optional, so anything raising there leaves it
  out of every symbol and is said in `EngineReport.note`, which the step adds to its message, never a failed step);
  `Store.replace_relative_moves` / `keep_relative_moves` keyed by window, the same no-churn pair;
  `EngineReport.relative` counts the rows, and the step's message and row count do not)
- `EngineReport.checked_at` = the covering check run's finish, which the step hands to `split.run`

## `scores.py`

pure:

- `percentile` (mid-rank), `band` (`HIGH_IS_PREMIUM` / `HIGH_IS_CHEAP`)
- `ev_ebit`
- `history_scores`: P/E, P/FCF, P/S, EV/EBIT and yield against the company's own 5-year history
- `implied_growth`, `cagr`, `fundamental_scores`: ten fundamentals with no band
- `read_insider`: the sibling `data/insider.json` feed, read once per run
- `fund_scores`: a fund's P/E and yield against its own snapshots, expense ratio

## `moves.py`

pure:

- `find_moves`: a day down `drop_day`, a week down `drop_week`, or a day down and `excess_sd` of its own sd below
  the market
- `add_causes`: earnings, 8-K (`ITEM_LABELS`), market, sector, news, else "no cause found"

## `band_history.py`

the band record (`band_history_raw`, migration 0036; a RECORD, not derived):

- `band_days` (pure: one `models.BandDay` per band row with a score date, from the `holding_bands` view's rows
  (`held`) and the `candidate_bands` view's, each with the symbol's `valuation_scores` view rows of that date as
  `measures` {metric: value, percentile_5y, band, status}; a row with no date is left out, and so is one whose
  symbol has no score rows on its date: a day's band is recorded only with the measures it was made from; a symbol
  in both lists is taken from the held one, once; every column the views guarantee is indexed, so a renamed or
  dropped one raises KeyError instead of being recorded as NULL, and only the `scores` lookup by (symbol, date) is
  optional)
- `run(store, engine, *, now)` (from the engine step with `cfg.engine`, right after `split.run` returned, never
  after it raised: `Store.band_days_now` -> `band_days` -> `Store.add_band_days`, stamped `now` (UTC),
  `split.RULES_VERSION` as it is at that time and the three [engine] thresholds in force (`cheap_percentile`,
  `premium_percentile`, `history_years`), which no version covers; only a (symbol, date) not recorded yet gains a
  row, so the first row of a day stands, hold-blanked band and hold ids included; nothing updates or deletes a row,
  and no past day is recomputed) -> `BandRecordReport(seen, added, left_out)` (`left_out`: band rows with a date but
  no score rows on it, not in `seen`; a band row with no date is counted in none)

## Tables and views

- `valuation_scores` (view; read this) / `valuation_scores_raw` (what the `engine` step built): one row per symbol
  and metric (`SCORE_METRICS`) at the symbol's newest final close: `value`, `percentile_5y`, `band`
  `cheap|usual|premium` or NULL, `status` `ok|held|unsupported|not_enough_history`, `status_reason`, `inputs` (the
  valuation_daily columns it was built from as `,pe,`; `,close,` for a price row), `sources` (JSON list of
  `{kind, label, date, ref[, period][, url]}`), `checked_at` (finish time of the check run that covered the derive
  it was built from).
  - The engine runs only once a full, error-free check run covers the newest derive (else skipped, rows kept) and
    reads holds open at build time as missing (closes are adjusted over every final bar, then a held close is left
    out of every window, so a held ex-date's split still applies; one on the newest day holds the price rows).
  - The view applies holds opened since, in `valuation_latest`'s style: an open hold covering the row's date whose
    field is `'score:' || metric`, one of `inputs`, or `*` (on a price row only from `prices2`, `impossible`,
    `closes`) blanks value, percentile and band, makes an `ok` row `held` with the messages as reason, and lists
    `hold_ids`; the raw table is never changed by a hold.
  - Engine reads are `Store.engine_*`, `final_bars`, `open_holds`, `valuation_rows`, `ttm_rows`, `statement_filing`
    (the earliest 10-Q/10-K in `sec_facts` reporting a period end).
  - Company history scores (`pe`, `p_fcf`, `ps`, `ev_ebit`, `dividend_yield`) have `inputs` = their own column plus
    `close` (`,pe,close,`, `,market_cap,close,` for ev_ebit; a `close` hold counts as `*` at build time) and carry
    `percentile_5y` over the symbol's own `ok`, unheld daily values of `history_years` and a band (`cheap` under
    `cheap_percentile`, `premium` over `premium_percentile`, mirrored for the yield).
  - The ten fundamentals (`implied_growth`, `fcf_growth_5y`, `revenue_growth_5y`, `fcf_margin_change`,
    `op_margin_change`, `net_debt_ebitda`, `buyback_yield`, `last_surprise`, `estimate_change_30d`,
    `insider_net_90d`) have no percentile or band; `implied_growth` names `,market_cap,fcf_ttm,close,`,
    `buyback_yield` `,market_cap,close,`, `fcf_margin_change` `,revenue_ttm,fcf_ttm,`, `op_margin_change`
    `,revenue_ttm,`, the rest no inputs (only a `*` hold holds them); holds apply at build time as in the view.
  - A fund (`etf`, `mutual_fund`, `fund`) also gets `pe` (trailing P/E), `dividend_yield` and `expense_ratio` from
    the newest `fund_snapshots` row dated on or before the day (`unsupported` "no fund snapshot yet" or "newest
    snapshot is from <date>" when more than `SNAPSHOT_MAX_AGE_DAYS` old), no inputs; `pe` and `dividend_yield` are
    ranked only among snapshots with the newest one's `source` and get a band only once those span
    `min_history_days` (else `not_enough_history`, "<N> days of its own snapshots; a band needs 365", value kept)
    and number at least `MIN_FUND_SNAPSHOTS` (200; else `not_enough_history`, "<N> snapshots of its own; a band
    needs 200"; short on both, the days reason).
  - `insider_net_90d` and `estimate_change_30d` are `unsupported` when the insider feed's `as_of` or the newest
    estimate snapshot is more than `SNAPSHOT_MAX_AGE_DAYS` (7) before the day; the estimate's older snapshot must be
    30-45 days before the newer. Their reads: `annual_statement_rows`, `earnings_events_of`, `estimate_rows` (one
    period's snapshots, ascending), `fund_snapshot_rows`
- `own_volatility` (view over `valuation_scores` where `metric = 'volatility_2y'`, migration 0030): symbol, date,
  value (a fraction, 0.28 = 28%), factor (D2's scoring: 3 when value <= 0.25, 2 when <= 0.35, 1 above, NULL without
  a value; changing a threshold is a new migration), status, status_reason ("needs a close 700 days back; the first
  is <date>" when the history is too short), hold_ids
- `price_moves` (symbol, date, span `1d|5d`, start_date, move (a fraction, -0.052), market_symbol / market_move and
  sector_symbol / sector_move (the funds' moves between the same two dates, NULL without both closes), excess_sd
  (1d: (move - market_move) / the sd of the 252 bars before, needs 120), triggers `drop_day,excess,drop_week`
  comma-joined, causes (JSON list of {kind, text, sources}: `earnings`, `filing`, `market`, `sector`, `news` in that
  order, or one `none` "no cause found"), sources, checked_at): the engine's drops of the last `moves_days`, on
  closes adjusted over every final bar then held dates dropped; a cause is only stated from a sourced fact.
  - Reads: `earnings_events_of`, `current_reports_of`, `headlines_of`; written by `Store.replace_moves` (rows
    already right are not rewritten). No hold-applying view: a hold found after the build reaches the moves at the
    next sync's engine run
- `band_history` (view over `band_history_raw`, a RECORD, migration 0036): one row per scored symbol per score date,
  as the band views showed it the first time the engine step recorded that day: symbol, date, held (1 from
  `holding_bands`, 0 from `candidate_bands`), band (NULL while a hold blanked it, with `hold_ids`), reasons and
  deciding (comma-joined codes and metrics), agreed, counted, hold_ids, measures (JSON, metric -> {value,
  percentile_5y, band, status} from the `valuation_scores` view that day), rules_version (the split's
  `RULES_VERSION` at the time the row was recorded: the one version of the rules that make a band, so it is raised
  when `holding_band` or the scores' band / percentile rule changes), cheap_percentile, premium_percentile and
  history_years (the [engine] thresholds in force when the row was recorded, stored beside it because they change a
  band with no version; all three NOT NULL), recorded_at (UTC).
  - Written only by the engine step's `band_history.run`, right after a split that returned (skipped or not; a split
    that raised records nothing); a row is never updated or deleted, a later run the same day changes nothing, a
    symbol with no score date, or with no score rows on its band's date, gets no row (the second is counted in the
    step's `, L left out`), and history starts the day it shipped: earlier days are never recomputed. The view's
    columns are only ever added to. Data only: no wording, no verdict
- `business_price` (view over `business_price_raw`, derived, rebuilt by the engine step under its gate, migration
  0054, `derive/price_check.py`): symbol, date, basis, period_end, close, per_share, price_index, business_index: a
  company's twelve months' operating profit a share, as the market knew it that day, beside its split-adjusted
  close, one row per week of the last `history_years`, both 100 on the first row. `basis` is `operating_income`, or
  `revenue` for a company whose operating profit was missing or not above zero somewhere in the window (one basis
  per symbol). No row for a fund, a foreign filer (one read from its own reports is a `stock`: `report_facts`), a
  share count not in its filings, under `min_history_days`, or while a hold covers the newest day.
- `valuation_ranges` (view over `valuation_ranges_raw`, the same step): symbol, metric (`pe`, `p_fcf`, `ev_ebit`,
  `ps`), date, low, p25, median, p75, high, days: where a measure has been over the days its `valuation_scores`
  percentile is ranked on (`scores.measured`, the one rule); served only while that score row is `ok` on the same
  date.
- `forward_earnings` (view; nothing stored): symbol, period (`0y`, `+1y`), estimate_date, eps_avg, eps_low,
  eps_high, analysts, price_date, close, forward_pe: the newest estimate under the newest close; NULL forward_pe on
  a loss; no row for an estimate over 7 days from the close, a foreign filer, or a company whose own reports are in
  another currency (its estimates mix currencies; migration 0055). Context only: no percentile, no band, no rule
  reads it.
- `earnings_mix` (view over `earnings_mix_raw`, the same step; served only while the day's earnings stand): symbol,
  date, period_end, net_income_ttm, operating_income_ttm under the newest P/E.
- Claude OS reads all four (the business and price card), so keep the names; columns are only ever added. Data only

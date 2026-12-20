# Checkpoints: what the collector showed on the day of a decision

Read this before changing which events become a checkpoint or what one keeps, and before reading `checkpoints`.
Paths are under `src/financial_data_collector/`.

## `derive/checkpoints.py`

checkpoints (`checkpoints_raw` + `checkpoint_start_raw`, migration 0040; a RECORD, not derived):

- `events(...)`, pure: every event the sources show dated from `first_day` through `today`, by day, symbol and kind,
  each once, an event already recorded included: the table's key keeps it written once. `EVENTS` =
  `models.CHECKPOINT_EVENTS`, ten:
  - `research` (a research status file's history, `research/pipeline/<T>.json` in the investing folder: a
    `researching` or `reporting` entry that starts a run, i.e. the first entry or one following a stage outside
    `RESEARCH_RUN` (researching / drafted / audit_failed, and since 2026-12-13 reporting / reported / creating /
    drafted_together), so the gate run again on a draft, or the thesis built with him after Claude's research, is
    not a second one)
  - `audited` and `review` (the history's `audited` and `review_done` entries, each)
  - `primer` (`research/primers/<T>.json`: stage `primed`, its `updated`)
  - `call` (each line of `journal/picks.jsonl`, by `outcomes.read_journal`, its own `date`)
  - `enrolled` (a gated targets entry of the brokerage, i.e. one with any of tier / conviction / audited / reviewed,
    for a name not in the plan as first read and with no `enrolled` checkpoint; dated `today`; `enrollable`: a name
    of the plan he sold out of is enrolled AGAIN when its newest `exit` checkpoint is dated after its newest
    `enrolled` one (a name of the plan as first read has none: the exit takes it out of what is known) and its
    status file shows a research run started after that exit (`research_starts`), which is how a name comes back;
    without that research the entry is the old one, still in the targets file until `close` archives the name, and
    is not a second enrollment)
  - `rescore` (a gated entry whose (tier, target) differs from the rescore baseline: the latest recorded checkpoint
    of the name that carries a tier or a target, whatever its event (a row written while the name had no entry
    carries neither and is passed over), or the plan as first read while it has none; dated `today`)
  - `first_fill` (the first brokerage `buy` of the name dated inside or after the window of an `enrolled` checkpoint
    of it, recorded or found this run: `fill_window` = from `FILL_DAYS` (3) days before the enrolled date, because
    that date is the day a run saw the gate and a buy made the day he set it must not leave the next add to be
    written as the first; none once a first fill inside or after that window is recorded, so a buy the feed delivers
    late is not a second one; none when `held_before` shows the brokerage held the name at the end of the day before
    the window (a position he had before it gained a gate; None or absent, the replay not reaching back, is not
    held); none that run when that day is in `behind`, i.e. the replay's newest day
    (`Store.checkpoint_replayed_through`) is before it, so what was held then is not known yet; each enrollment of a
    name has its own; a name never enrolled here has none)
  - `trim` / `exit` (a brokerage `sell`: the units the replay says the account held at the end of that day, above
    `UNITS_LEFT` 1e-6 a trim, else an exit; a sale the replay has not reached gives none that run).
  - A status file's time (`YYYY-MM-DDTHH:MM:SSZ`, anything else passed over, and so is one whose New York day is off
    the calendar: one hand-edited time never stops the names beside it) is dated by its New York day, `new_york_day`
    (`his_call`'s, read from here by name), as the run's day is; an event dated after `today` waits
- `close_on` (the newest final bar on or before a day; None when that bar's date is one an open price hold covers,
  never an older close in its place)
- `range_52w` (imported from `derive/range52.py`, where it lives with `RANGE_DAYS`, so a checkpoint's range and the
  `price_range_52w` view are one function: highest and lowest close of the `RANGE_DAYS` 365 calendar days ending the
  day, a close before a split inside the window divided by its factor so the range is on the close's share basis;
  dividends not taken out; a close on a held date left out, its split still applied: the engine's rule for a price
  window, adjust over every bar and then drop the held dates)
- `valuation_on` (`pe`, `revenue_ttm`, `fcf_ttm` of the newest `valuation_daily` row on or before the day, a value
  an open hold covers None, by `engine.apply_holds` over `statement_holds`)
- `latest_metrics` (metric -> {value, period}: each metric's newest value among its rows of one period length,
  `figures.watch_series`' rule by `figures.period_span` (public for this; `_span` kept as an alias): its quarters
  when it has any, else its months, else the length of its newest row, so a year's total or a cumulative period
  ending the same day is never a quarterly metric's newest value; a label of no known form is a length of its own;
  unlike a watch, a row in another unit is not left out)
- `run(store, cfg, *, now)`, from the engine step's `done`, last: the first run records its New York day as
  `first_day`, `Store.checkpoint_first_day`; the first run that reads a targets file keeps its gated brokerage
  entries, `checkpoint_remember_entries`, and finds no `enrolled` or `rescore` that run
  - reads the two status folders and the journal through `[sources.investing] content_dir` with its own code (a
    missing folder or an unreadable file gives no events; `status_files` takes a file as a name's only by
    `exits.status_symbol`, so a close run's `<T>-close.json` and a primer's `<T>.data.json` are no name)
  - the brokerage's entries by `his_call.brokerage_entries` over `targets.read_targets` (its own and every
    `pct_of_brokerage` entry, the first of a name; an unreadable file is no file that run)
  - `Store.checkpoint_trades` from `FILL_DAYS` before `first_day` (a first fill dated before checkpoints began gets
    no row and must still be seen, or a later buy would be written as the first), `checkpoint_units_after` for each
    sale from `first_day` whose day has no `exit` yet (a day with only a `trim` is read again: a second sale of it
    delivered a run late still gives the `exit`), and `checkpoint_units_before` for the day before each enrollment's
    window when the replay has reached that day
  - then for each event with no row whose name's ledger was read this run (`Store.checkpoint_ledgers_unread`: a
    symbol `ledger_problems` names with nothing of its own published; its events wait for a run that reads it,
    because a row keeps the name's tracked figures for good): `final_bars` with the dates `engine.held_bars` drops
    (open price holds), `checkpoint_band_day` for the close's day (never the band views: NULL when the record has no
    row, or the close is held), `valuation_rows` + `open_holds`, `checkpoint_figures`, the weight (percent of the
    brokerage's newest positions plus waiting cash, `sell_facts`' base; 0 for a name not held, None with no account
    named or no positions) and the entry's `tier`, `target`, `high` as `maximum` (None for a ratio entry) ->
    `Store.add_checkpoints`, each stamped `now` (UTC) as `seen_at`. Only the account named `brokerage` in
    `[allocation.accounts]` is ever read -> `CheckpointReport(new, waiting)` (`waiting`: events left for a later run
    on an unread ledger). Nothing updates or deletes a row

## Views

- `checkpoints` (view over `checkpoints_raw`, a RECORD, migration 0040): one row per decision event of a name, with
  what the collector showed on its day: symbol, event
  (`research|primer|audited|call|enrolled|first_fill|review|rescore|trim|exit`), event_date (a status file's time by
  its New York day; a journal line's own date; a trade's date; the run's New York day for `enrolled` and `rescore`),
  seen_at (UTC, when the row was written)
  - then as of event_date: close and close_date (the newest final close on or before it), high_52w and low_52w (the
    final closes of the 365 calendar days ending it, on the close's share basis: a split inside the year is taken
    out, dividends are not, and a close under an open price hold is left out; close and close_date are themselves
    NULL while such a hold covers that close), band and measures (the `band_history` row of the name on close_date:
    its band, and its measures JSON, metric -> {value, percentile_5y, band, status}; both NULL when the record has
    no row for that day or there is no close_date, nothing is recomputed; band alone NULL when a hold had blanked
    it), pe, revenue_ttm and fcf_ttm (the newest `valuation_daily` row on or before it; a value an open hold covered
    when the row was written is NULL)
  - metrics (JSON, metric -> {value, period}: the newest reported value of each metric of the name's figures ledger
    whose period ended on or before it, among its rows of one period length (quarters when it has any, else months,
    else its newest row's length); `{}` with no ledger, or none published yet: a ledger is published only once the
    name is past his call, but a checkpoint dated before his call that was first seen after it still carries them,
    so a consumer that shows a checkpoint dated before his call must leave `metrics` out, as it leaves out
    everything else of a thesis or a brief before the call (decision D8): the collector records, the reader gates);
  - as the run that wrote it saw them, no history being kept of these: weight (percent of the brokerage, its
    positions plus waiting cash; 0 for a name not held; NULL when the brokerage is not configured or has no
    positions), target, maximum and tier (the name's targets entry for the brokerage, percent; NULL without one,
    tier NULL on an entry with no gate).
  - Keyed (symbol, event, event_date). Written only by the engine step's `checkpoints.run`, last in the step and
    under the engine's gate (a sync whose engine step is skipped writes none; the events are found by the next one
    that runs); an event of a name whose ledger could not be read that run waits for a run that reads it, so no row
    is written with `{}` for want of a readable file; a name he sold out of and researched again can be `enrolled` a
    second time, with its own `first_fill`; a row is never updated, deleted or recomputed, a later run changes
    nothing, and only the account named `brokerage` in `[allocation.accounts]` is read: never another account's
    trades, weight or entries.
- `checkpoint_start` (view over `checkpoint_start_raw`): one row, `first_day` (the New York day of the first run: an
  event dated before it never gets a row, because what the collector showed then was not kept) and `recorded_at`
  (UTC); the raw row also holds `entries`, the gated brokerage entries of the targets file as first read ({symbol:
  {tier, target}}, NULL until a file is read): those names were in the plan before checkpoints began, so they are
  never `enrolled`, and a change to one is measured from there until it has a checkpoint of its own. Written once,
  never changed.
- Claude OS reads both views, so keep the names; the views' columns are only ever added to. Data only: no wording,
  no verdict

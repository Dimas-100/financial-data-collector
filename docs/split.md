# The weekly split, its targets and exits

Read this before changing how waiting cash is proposed, a gate, the week score, or how the targets file or an exit
is read, and before reading the allocation views. Paths are under `src/financial_data_collector/`.

**The split proposes, never orders.** `derive/split.py` writes proposals of how waiting cash is shared in an
account; it never places or sizes an order, proposes a sale, moves money between accounts, passes the account's
cash, gives a `hold` name a line, gives a line to a gated entry its gates bar, gives a line to a name whose exit
stands (his recorded decision to sell out), or words a reason or note as a verdict on a name. It reads two optional
owner files by configured path (the targets file, the fund look-through folder), each ignored when missing; their
names, never paths, reach a source. It also reads the `exit` record of the investing folder's research status files
(`derive/exits.py`, through `[sources.investing] content_dir`): a file that cannot be read never fails it, is read
as no exit, and is said in a note; so is an investing folder that config.toml names and that is not there
(`Config.investing_named`, `exits.folder_missing`). Fixtures are invented.

## `derive/split.py`

The weekly split:

- `holding_band` (pure: a holding's one band from its primary scores, `PRIMARY_COMPANY` pe, p_fcf, ev_ebit, ps /
  `PRIMARY_FUND` pe, dividend_yield, each counted only when `ok` with a band; fewer than 2 -> usual, more than half
  premium -> premium, none premium and more than half cheap -> cheap unless a company's two margin changes are both
  known and falling; reason codes `held:` `unsupported:` `no_history:` `missing:` `one_metric` `no_metrics`
  `premium_by:` `cheap_by:` (metrics joined with `+`, `cheap_by:pe+p_fcf`: no code holds a comma, as a line's
  reasons are stored comma-joined; a `sleeve_cut:` label's commas become `+` too) `quality_falling`
  `quality_unknown` `disagree` `fcf_not_positive` (a company whose `p_fcf` is `unsupported` "free cash flow not
  positive" can never read cheap: a cheap vote becomes `usual` with this code in place of `cheap_by:`, any other
  result gains it last; a missing free cash flow figure blocks nothing))
- `household_of` (pure: the counted accounts' positions and cash -> `Household`: total, each name's `direct` dollars
  and its `indirect` dollars through funds with a look-through file; a fund without one is a direct holding of
  itself; `fund_values`: every held fund's dollars; `untyped`: symbols of unknown or missing type with no file, in
  `funds` for the caps, their lines `type_unknown`)
- `with_pending` (pure: another account's open lines added as pending holdings the way household_of counts a
  holding; the total grows only by lines of an account whose cash is not counted)
- `cap_used` (a cap's name already held: direct, via files, a fund's own value when the cap is on a fund with a
  file, and every held fund without a file at the largest weight of the name in any file)
- `plan_split`, pure: one account's waiting cash -> `SplitPlan(lines, waits, notes)` of `models.SplitLine`; percent
  gap target% x base - held, top max% x base - held; ratio gap target x via-funds - direct, household-wide
  - money by gap x tilt, progressive filling inside every band top, sleeve max (its members in the account) and cap
    (household-wide; a fund line counts its file's weight of the name, a fund with no file the largest weight in any
    file, `look_through_assumed`); floored to whole dollars, lines under `min_line` folded into the largest line
    within its room, and when no line reaches `min_line` everything placed folded into the largest share (ties
    alphabetical) within its room, waiting if still under it; the rest waits; never more than the cash, never a
    `hold` (any hold entry of the name in the account) or unknown rule
  - notes `duplicate` `hold` `unknown_rule` `no_look_through` `at_or_over_target` `no_cash` `under_min`
    `sleeve_cut:` `cap_cut:` `band_top`
  - D3 for a GATED entry only (`TargetEntry.gated`; an entry with no gate field splits exactly as before, pinned by
    `test_entries_without_gate_fields_split_exactly_as_before`), keywords `day` (the cash date), `reports` ({symbol:
    earnings report dates}) and `bought` ({symbol: dollars the account put into it in the 7 days ending `day`}),
    also taken by `destinations`: no line, and a note, when `entry_gate` bars it, by `GATE_CODES`:
  - `exiting` first, which is not D3's and bars ANY entry of the name, gated or not, in whichever account: the
    name's exit stands, keyword `exiting` (a frozenset of symbols, `exits.Exits.exiting`) of `plan_split`,
    `destinations` and `target_rows`, said after `duplicate` / `hold` / `unknown_rule` and before every other code;
    its share of the cash goes to the other lines within their room, what it holds still counts in the base, a
    sleeve and a cap, and with no name exiting the split is exactly what it was
  - then `held` (reviews together, 2026-12-13: his hold or trim after a broken review not yet cleared by a later
    review, keyword `held_after`, `exits.Exits.held` from the status file's `after_review`), which bars any entry of
    the name the same way and moves an open proposal as `exiting` does (`_exits_moved`)
  - then, for a gated entry only, `not_audited` no `audited`, `low_conviction` conviction not medium/high,
    `review_overdue` = `review_overdue()`: a report after `reviewed` and more than `REVIEW_DAYS` (14) days before
    `day`, only when `day` is given; `reported_after_review()` the newest such report on or before `day`
  - at or past its maximum (`over_max`), `premium` (nothing, not a half line), at or over target and not cheap
    (`at_or_over_target`), or out of weekly room (`weekly_cap`: `NAME_WEEK_CAP` (1%) x base less `bought`, a
    purchase never below 0)
  - add room = gap inside the cap, build room (cheap only) = target to maximum inside what the cap leaves;
    `_two_fills`: every add first (gap x tilt; an ungated line to its own top), then the builds share the rest
    (build room x tilt, groups less what the adds used), proportional; folding and `_within_cash` against a line's
    whole room
  - a gated line's reasons: band codes, `build` (the second fill gave it money), then `weekly_cap` (the cap set its
    room) / `at_target` (no build room, at target) / `band_top` (at its maximum) or a group code, then `folded`
  - (the limit of held names is not counted here: the collector reads no limit and enforces none; the investing
    repo's enroll step and Claude OS count, leaving out a row whose `allocation_targets.gate` is `exiting`)
- `run`: the lifecycle, the only part that reads: targets file, look-through folder, the exits
  (`exits.read_exits(cfg.investing_dir)`, once per run in `_state`), Store `split_*` reads (`split_buys_between`
  too) and `open_proposal_keys`
  - its `_new_proposal` hands `destinations` and `plan_split` the cash date as `day`, `Store.split_report_dates` as
    `reports` and `Store.split_bought_between` (the 7 days to the cash date, `CAP_WINDOW_DAYS`) as `bought`
  - called by the engine step after the scores' re-check; skipped touching nothing with no targets file, an
    unreadable one or no `[allocation.accounts]`
  - per account (sorted keys) by its newest USD cash row: first proposal at `min_new`, an open one replaced by
    `min_new` more cash or closed `spent` by $1 less, or by a `buy` of a holding (not a money market fund) dated
    after its cash_date and on or before the newest cash row's date (then a new proposal for all the cash if it is
    at least `min_new`, in the same run), after a spent one the next needs `min_new` above min(closing cash, lowest
    since the closing day)
  - a new proposal counts every other account's open lines as pending holdings (caps hold across accounts; its own
    replaced lines do not count); funds: typed `FUND_TYPES`, or a look-through file with an unknown or missing type;
    any other unknown or missing type is `untyped`
  - `household_rows`: investment accounts only (a positions snapshot; cash-only accounts neither counted nor noted),
    kept when their newest positions date is within `household_days` of the newest of any account, a kept account's
    cash counted only when its own row is that fresh, both counted in notes, then `household_of`
  - line sources: targets entry by file name and the account it is filed under, deciding score rows, tilt
  - same cash writes nothing, except that an open proposal whose `rules_version` is older than `RULES_VERSION` (NULL
    counts as older) is made again for it, the old one `replaced` with its lines kept, and so is one his exit
    decisions have moved under (`_exits_moved`: a line to a name whose exit now stands, or a note `exiting` for a
    name in `Exits.known` whose exit no longer stands; a name whose state is not known this run, with no folder, no
    status file or an unreadable one, moves nothing)
  - every proposal written is stamped `RULES_VERSION` (the exit rule raised no version: `_exits_moved` re-makes what
    it touches)
  - what could not be read of the exits is counted in the report's notes (`exits: N status file(s) not read`,
    `exits: N exit record(s) not as written`: counts, never a name; and
    `exits: the investing folder is not there, none read` when config.toml names one, `Config.investing_named`, that
    is not a directory: a folder that is only the default place to look is passed over in silence, and
    `content_dir = ""` says there is none) and, for a name the account has an entry for, said on the proposal
    (`exits: <symbol>: <what>`)
  - an account with no entries ("no targets for <key>"), no cash row, a cash row older than its newest positions
    ("<key>: cash row older than its positions"; no positions: any row counts), or named on one label with another
    gets none, and an open proposal it, or a key no longer configured, has stays open with a note naming the key (";
    its open proposal stays open") -> `SplitReport`

## `derive/week.py`: the week score

the week score (pure; spec addendum 2026-10-31):

- `week_score` (destinations -> score 0-10 from BASE 7, cheap up to +3 and premium up to -6 by gap share, an
  unexplained drop of a destination of 10%+ of the gap -1 each (at most -2); verdict go / half / hold from `go_from`
  / `half_from`; guards `waited` (`max_wait_weeks`) and `under_and_cheap` (the largest gaps making up half the gap
  all cheap); `parts` {sign, code, symbol, text} worded here, never "buy")
- `unexplained_drop` (the newest move with first cause `none` in the 14 days to the cash date).
- split.py's `_new_proposal` scores the account's `destinations` (plan_split's own candidates) and splits cash x
  fraction
- `run` re-scores a held-back open proposal once its cash date is RESCORE_DAYS (7) old and carries `waiting_since`
  while each proposal replaces, or follows a spent one leaving `min_new`, of one that held money back
- `publish` (first in `run`, whatever is skipped) rebuilds `holding_bands_raw` (`band_rows`) and
  `allocation_targets_raw` (`target_rows`, through `entry_gap`, the gap and top plan_split uses, plus `maximum`, the
  `entry_gate` and `reported_after_review` as of the row's date: migration 0027)

## `derive/targets.py`

the weekly split's two optional owner files, config `[allocation]`:

- `read_targets` (the targets file -> `models.Targets`: entries with a 0.75x..1.25x band when none is given,
  sleeves, caps, all in percent (15.0 = 15%) as the file writes them, the gate fields `tier` (core|starter),
  `conviction` (high|medium|low), `audited` and `reviewed` (exact `YYYY-MM-DD`; an entry with any of the four is
  `gated`, the rest behave as before; a value not exactly spelled is kept as None and named by field in `problems`,
  never echoed; a missing `reviewed` on a gated entry is a problem, a missing `audited` is the gate itself; a gated
  entry without `max` has its target as maximum, an ungated one the 1.25x default; `roster` is not an account), a
  `direct_passive_ratio` target a plain ratio; what it skips goes in `problems`; keeps the file name only, never the
  path; None when the file is missing, ValueError when unreadable or nested too deeply; an integer too large for a
  float is no number)
- `read_look_through` (`<FUND>.csv` -> {fund: {held symbol: fraction}})

## `derive/exits.py`

his decision to sell out of a name, read from the investing folder's research status files
(`research/pipeline/<T>.json`, field `exit` = `{reason, decided, cancelled, closed}` or null; contract in
investing's `scripts/pipeline_status.py`; read through `[sources.investing] content_dir` with this module's own
code):

- `read_exits(content_dir)` -> `Exits(records, known, problems)`, never raises
- `Exit(decided, cancelled, closed)` (`decided` the UTC day, None when the time did not read) and `.standing` = not
  cancelled and not closed, the ONE test of an exit everywhere (an `exit` that is merely present says nothing:
  cancelled = taken back, the name is ordinary again; closed = archived)
- `Exits.exiting` (the names whose exit stands)
- `Exits.known` (the names whose status file was read: no exit, or a record; a name with a file that is not in it
  could not be read, which is not the same as no exit)
- `Exits.problems` ((symbol, what) by symbol, one per name, never what the file holds: `status file cannot be read`,
  `exit is not a record`, a decided / cancelled / closed time that is no UTC time, both ends set; a record with such
  a time is still read by the rule)
- `status_symbol(file_name)` (which file of the folder is a name's: `<TICKER>.json` with an upper-case stem,
  canonicalised, so `BRK-B`, `BRKB` and `BRK.B` are one name and `<T>-close.json`, a close run's own status, is
  none; it is `symbols.ticker_stem` on the stem, the ONE rule for a name read off the investing repo's disk; two
  files of one name read as the record that bars more)
- `folder_missing(content_dir)` (an investing folder is given and is not a directory; the split says so,
  `NO_FOLDER`, when config.toml names it)
- `exit_earlier` is never read. The split and the news log read the records and nothing else does (the checkpoints
  and the workbook use only `status_symbol`); `check/split.py` reads the same files with its own code

## Views

- `allocation_proposals` / `allocation_lines` (views; read these) over `allocation_proposals_raw` /
  `allocation_lines_raw` (the weekly split's proposals: one row per proposal with `account_key` (the targets file's
  name for the account, never an fdc label), `cash_date`, `cash`, `placed` (the whole dollars the lines place:
  cash = placed + waits), `waits`, `status` `open|replaced|spent` (`closed_at`, `closed_cash` say when and with how
  much cash left), `notes` and `sources` JSON lists, `checked_at`; its lines `symbol`, whole `dollars` (> 0),
  `target_gap`, `band`, `tilt`, comma-joined `reasons`, JSON `sources`).
  - The raw tables are a RECORD kept like `check_findings`, not derived: a run only adds a proposal or closes one
    (`replaced` by bigger cash, `spent` when placed), an open proposal's lines are never rewritten, and one account
    has at most one open proposal (partial unique index).
  - The views apply holds: an open hold of check `split` on field `proposal:<id>` makes an `open` proposal `held`
    (with `hold_ids`) and blanks its lines' `dollars` (`held` = 1); the raw tables are never changed by a hold.
  - Written only by the `engine` step's `split.run` (after the scores and their re-check, under its gate; proposals,
    never an order): the first proposal needs `min_new` of cash; an open one is replaced by a new one for all the
    cash once the cash is `min_new` above its cash, and closed `spent` once it is $1 below (placed in full or in
    part) or a `buy` of a holding is dated after its cash_date and on or before the newest cash row's date (a new
    proposal for all the cash then opens at `min_new`); after a spent one the next needs `min_new` above the lower
    of its `closed_cash` and the lowest balance since its closing day, so a leftover joins the next deposit; the
    same cash writes nothing (but an open proposal made under older rules is made again, see `rules_version`, and so
    is one with a line to a name whose exit now stands, or with an `exiting` note for a name whose exit no longer
    does).
  - `allocation_proposals_raw.rules_version` (migration 0033, not in the view) is `split.RULES_VERSION` when the
    proposal was written, NULL before 0033.
  - Lines' `sources`: the targets entry (`feed`, the file's name only, `last_revised`,
    `<account it is filed under>/<symbol>`), each score row that decided the band (`derived`,
    `valuation_scores <metric>`), the tilt (`config`, `[allocation] tilt.<band>`); the proposal's: the cash row
    (`derived`, `cash_balances`) and the targets file.
  - `notes`: the plan's (`exiting` for a name whose exit stands: no line ever carries that code),
    `targets: <problem>` per targets-file problem, `exits: <symbol>: <what>` for an exit record of one of the
    account's names that could not be read, and the household's ("1 account older than 7 days left out", "1
    account's cash row older than 7 days not counted": counts, never a label).
  - Writes `Store.write_proposal` / `close_proposal` check nothing beyond the schema, except that each raises
    ValueError (nothing written) when the proposal it closes is not open, and `write_proposal(replaces=id)` also
    when that proposal is another account's; reads `split_positions`, `split_cash`, `split_cash_low_since`,
    `split_buys_between`, `split_bought_between` (dollars by symbol the account bought in the 7 days to the cash
    date, the 7th day back outside: `-amount`, else `units x price`; a money market fund and a row with no symbol
    left out; a row that is not money out adds zero), `split_report_dates` (a symbol's
    `earnings_events.report_date`s, ascending; the split decides which count), `split_scores`, `split_asset_types`,
    `open_proposal`, `open_proposal_keys`, `last_spent_proposal`, `check_split_rows`, `check_split_cash`
- `allocation_proposals` week columns (migration 0023; NULL on older proposals): `account_type` (the configured
  account's `accounts.account_type`), `score` 0-10, `verdict` `go|half|hold`, `fraction` 1 / 0.5 / 0 (the lines
  place at most cash x fraction; the rest waits), `parts` JSON [{sign `up|down|neutral`, code
  `base|cheap|premium|drop_no_cause|not_known|nothing_short|forced_waited|forced_cheap`, symbol, text}],
  `weeks_waited`, `forced` `waited|under_and_cheap|NULL`, `waiting_since`.
  - Notes gain `waits_this_week` (a `hold` week's entries). Proposal sources gain the three settings and each
    counted drop (`derived`, `price_moves`, symbol, date)
- `holding_bands` (view over `holding_bands_raw`, derived, rebuilt by `split.publish`): symbol (every symbol held in
  a configured `[allocation.accounts]` account, money market left out), date (newest score date; NULL with no score
  row: `usual`, `no_scores`), band (NULL while an open hold covers a deciding score row, i.e. one the
  `valuation_scores` view shows `held` among `deciding`), reasons (comma-joined `holding_band` codes), sources (the
  deciding score rows), checked_at, hold_ids; since migration 0028 also `agreed` (primary metrics whose own band is
  the overall band) and `counted` (primary metrics that counted: `ok` with a band; 0 and 0 with no score row)
- `candidate_bands` (view over `candidate_bands_raw`, derived, rebuilt by `split.publish` every run, accounts
  configured or not, migration 0028): one row per company (`securities.asset_type` `stock`, not parked) with at
  least one score row that no configured account holds (a held symbol is never here; one that stops being held is on
  the next run): symbol, date (newest score date), band (as `holding_bands`: NULL while an open hold covers a
  deciding score row), reasons, agreed, counted (as `holding_bands`), fcf_margin_change and op_margin_change (the
  quality rows' values when `ok`, else NULL), sector (`securities.sector`), sources, checked_at, hold_ids. Data
  only: no proposal, no wording
- `sell_facts` (view over `sell_facts_raw`, derived, rebuilt by `split.publish` every run, migration 0029): one row
  per stock (`asset_type` `stock` or `foreign_filer`) held in a configured account that has positions, a targets
  file or not: account_key, symbol, date (the account's newest positions date), held_value, weight_pct (100 x held /
  the account's base: positions plus waiting cash), target_pct and max_pct (the targets file's percent entry; NULL
  without one or for a ratio entry), over_max (1 when held is past the maximum by more than half a cent, 0 when not,
  NULL without a maximum), band and band_reasons (from `holding_bands`, holds applied there), long_term_pct (share
  of open-lot units opened before the same calendar date a year earlier; 29 February counts as 28 February),
  short_term_value (held x the rest's share), lot_units, position_units, sources. A position with no open lots has
  NULL long_term_pct / short_term_value / lot_units: unknown, not zero held over a year. Data only: no proposal, no
  wording
- `allocation_targets` (view over `allocation_targets_raw`, derived, rebuilt by `split.publish`): one row per symbol
  per configured account with positions or a cash row: account_key, account_type, symbol, rule (`hold` when any
  entry of the name in the account is; else as read, `unknown` possible), kind, target (percent, or a ratio),
  held_value, gap (dollars to target either way, >= 0; 0 when `on`), side `short|over|on` (half a cent), top
  (dollars to the band top, negative past it), date (newest positions date), sources (targets entry,
  `positions_latest`, `cash_balances`, a ratio entry's look-through files), note (`no_look_through`: gap, side and
  top NULL)
  - since migration 0027 also `maximum` (the entry's band top as the file states it, in the unit of `target`: every
    entry has one, a gated entry without `max` shows its target)
  - `gate` (`exiting` when the name's exit stands, for any entry, gated or not, and before the others, then `held`
    for a name he holds after a broken review (migration 0042, 0065; nothing else in the row changes: the shares are
    still held and measured); else `not_audited|low_conviction|review_overdue` when a gated entry's gates bar it as
    of `date`, else NULL; an ungated entry is NULL unless exiting. A reader counting names against the limit of held
    names leaves out a row whose gate is `exiting`)
  - `reported_after_review` (a gated entry's newest earnings report date after its `reviewed` date and on or before
    `date`, else NULL)

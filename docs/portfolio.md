# Holdings, returns and exposure

Read this before changing the replay, the return line or the exposure figures, and before reading any view about
what the accounts hold. Paths are under `src/financial_data_collector/`.

## The replay: `derive/history.py`

history.py (replay -> holdings_daily, cash_daily, lots, realized_gains, reconciliation, unexplained_daily;
`split_recorded`, public since the scoreboard reads it, `_split_recorded` kept as an alias)

## The return line (migration 0049)

`derive/returns.py`, run in the `derive` step right after the history replay (a failure is `; returns failed: ...`
in the step's message and leaves the last line): the Fidelity accounts' value, deposits and time-weighted return per
NYSE session, from the first deposit, with the same deposits put into the `[scoreboard] benchmark`. Scopes:
`brokerage`, `roth_ira` (the Fidelity accounts by type) and `fidelity` (both); the Webull book is never in it.

- Two more scopes (migration 0052) are measured on the holdings alone, cash left out: `picks` (the `brokerage`
  account) and `fidelity_invested` (`brokerage` + `roth_ira`), with the same columns, benchmark, `MIN_BASE` and
  `through` rules. Their flow is the money moved into the holdings pocket, F_H = F_acct + I + (C_prev - C)
  (`pocket_flows`; I = `Store.returns_cash_income`, a money market's dividends and interest and symbol-less
  interest): a buy is a deposit into the holdings, a sale a withdrawal, a stock's dividend a withdrawal that counts
  as their return, and interest on cash is never theirs. A fee or other cash-only debit reads as money into the
  holdings that they then lost: it raises `invested` and is a negative holdings return that day (the fee over the
  day's base). Each scope starts on its first day with holdings.
- Value is the replay (`holdings_daily` + `cash_daily`, the scoreboard's `scoreboard_account_values`), so each day's
  units are valued at that day's own close, never at a statement's stored price; flows are `scoreboard_flows`, a
  session's added up first (the net is that day's deposit or withdrawal: +X and -X the same day, or a move between
  the two accounts in `fidelity`, is neither).
- A day's return is (V - V_prev - F) / base, chained into `twr_index`: money in is in the base from the start of the
  day (base = V_prev + F), money out leaves at its end (base = V_prev); a base under $1 has no return.
  `benchmark_index` is chained only over days the scope held money at the close before, so it stands still while an
  account is empty (say an account is emptied on a Monday and funded again two weeks later: its benchmark is flat
  for those two weeks).
- Known limits: shares moved in kind are not flows, and a record that opens with a value and no deposit has it
  outside `invested`.
- Views (columns documented in the migration): `portfolio_returns` (one row per scope per session),
  `portfolio_return_summary` (since inception: value, invested, gain, cumulative and annual time-weighted return,
  money-weighted annual rate by XIRR, the benchmark's same figures; annual figures only after 365 days),
  `portfolio_flows_yearly` (per scope and calendar year: deposits, withdrawals, net and running total, the value at
  the year's end, the year's own time-weighted return `twr_year` and the benchmark's `benchmark_twr_year`,
  `partial` = 1 for a year that does not run from its first session to its last: the first year and the current
  one). `complete` = 0 marks a day a held symbol had no close of its own (a fund's NAV not out).
- Only sessions whose close is final are published (`rebuild(..., through=)`, the derive step's
  `prices.last_session`): an evening statement is stamped with the next UTC day, so the replay holds a row for a day
  that has not traded yet. Claude OS reads these views and computes nothing.

## Exposure figures

**The exposure figures compute here and are read elsewhere.** `derive/exposure.py` publishes the five figures a
portfolio page shows (`exposure_figures`), the book page's six-way breakdown (`exposure_breakdown`,
`derive/breakdown.py`, pure, from the same books; its `sector` rows of the `brokerage` base carry the account's
uninvested cash as its own `cash` bucket, with no plan line (`line_pct` NULL), and `unclassified` is only ever names
with no sector on record, never cash) plus the `trading_days` calendar, in the `derive` step, because none of them
reads a valuation score and the page must light up on a sync whose scores were held. Three rules hold: every figure
is built only from the configured accounts the warehouse records as being at **Fidelity** (a household total may
include a trading account, concentration math may not - the owner's rule); every figure names its `base` and never
mixes two; and `line_pct` comes from the owner's targets file and is NULL where his rulebook draws none - inventing
a threshold there would write philosophy into a meter.

**An exposure alias is not an identity.** `symbols.exposure_alias` joins a fund constituent to the US line it is
exposure to (Alphabet's two classes, eight foreign listings). It is for the look-through path only. `canonical()`
must never reach it: mapping `GOOG` onto `GOOGL` there would rewrite a real GOOG holding in the warehouse. `planned`
entries of the targets file are read the same way - only for the plan's lines, never into `Targets.entries`, which
is what funds an account.

## Tables and views

- `positions_latest`, `holdings_history`, `account_values_daily`, `portfolio_daily` (household total plus
  `fidelity_total`)
- `transactions` (typed: buy, sell, dividend, reinvest, contribution, withdrawal, interest, fee, transfer, other)
- `holdings_daily`, `cash_daily`, `portfolio_daily_full` (replayed from transactions back to the first trade,
  re-anchored on snapshots; `basis` says which), `lots`, `realized_gains`, `reconciliation`
- `unexplained_daily` (per account and day, the change no transaction or split explains, at least a dollar and not
  cancelled within a week: `cash`, `holdings` at the day's close, `amount`; most often a deposit the balance shows
  before the activity feed posts it. A consumer counts `amount` as money moved, not growth)
- `position_share_daily` (view, migration 0045; nothing stored): as_of_date, account_type, symbol, market_value,
  account_total, share, basis, unexplained: one row per symbol, Fidelity account and replayed day, from the
  per-account replay (`holdings_daily`, `cash_daily`, back to the first trade). Only accounts at Fidelity
  (`accounts.institution` 'fidelity'), named by `account_type` (`brokerage`, `roth_ira`), never by label; an account
  at another institution is in no row and no total; two Fidelity accounts of one type are taken as one (summed), so
  (as_of_date, account_type, symbol) is unique. `market_value` the holding at the day's close (NULL with no close),
  `account_total` the account's holdings at the close plus its cash that day (a holding with no close adds nothing),
  `share` = market_value / account_total (NULL when the total is not above zero; a day's shares and its cash over
  the total make 1), `basis` `snapshot` when every holding and the cash of the account that day are a statement's,
  else `reconstructed` (`portfolio_daily_full`'s rule), `unexplained` 1 when `unexplained_daily` has a row for the
  account that day (the size chart breaks its line there), else 0. Claude OS reads it (the stock page's size chart),
  so keep the names; columns are only ever added. Data only
- `household_shares` (view, migration 0045; nothing stored): as_of_date, symbol, market_value, household_total,
  share: each symbol's Fidelity holding as a share of the whole household, on the newest day a broker statement
  exists (`portfolio_daily`'s newest as_of_date). Top and bottom are both the replay's, at that day's closes, so a
  statement's export-time prices are never mixed with the replay's closes, and every account counts that day whether
  or not it sent a statement then: `household_total` is `portfolio_daily_full.total` that day (every account of
  every institution, holdings at the close plus cash; the small-bets cap reads its own base, see
  `speculation_share`), `market_value` the symbol's `holdings_daily` value summed over the accounts at Fidelity only
  (`accounts.institution` 'fidelity': a position at another broker, the Webull book's strategy trades, raises the
  household total and never a symbol's value, the investing repo's separation rule; a symbol held only there has no
  row), `share` = market_value / household_total (NULL when the total is not above zero). That day only; no row when
  the replay has not reached it yet. Claude OS sums the speculation names' rows for its rules panel; keep the names;
  columns are only ever added. Data only
- `speculation_share` (view over `speculation_members_raw`, migrations 0047 and 0061): as_of_date, household_total,
  market_value, share, cap, over_cap, members, base, base_total: one row, the owner's small bets (the targets file's
  `speculation` section, investing decisions.md 2026-11-22 and 2026-12-12) against their combined cap, on
  `household_shares`' day at the replay's closes.
  - `speculation_members_raw` holds one row per name the cap covers, the section's `names` and its `also_counted`
    brokerage entries (a counted name keeps its own target and is never capped twice), each with the cap (percent)
    and the base, the section's `of` (`household` for a file without one).
  - `base` 'household': `base_total` = `household_total` and `market_value` is the members' holdings at Fidelity.
    `base` 'brokerage': `base_total` is the Fidelity brokerage account's value that day (institution 'fidelity',
    account_type 'brokerage', the account `position_share_daily` names 'brokerage': holdings at the close plus
    `cash_daily`; NULL with no row that day) and `market_value` the members' holdings in that account only (the Roth
    and another broker count in neither).
  - `share` = market_value / base_total (NULL when it is not above zero), `over_cap` 1/0 against `cap` (NULL with no
    share), `members` how many names the cap covers, held or not; `household_total` stays the household whatever the
    base.
  - Written in `derive` (and by the split's publish) from the targets file. A ceiling, never room to add: nothing
    that funds an account reads it. Claude OS reads it by column name; columns are only ever added. Data only

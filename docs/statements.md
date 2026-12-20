# Company statements, valuation and splits

Read this before changing how SEC facts become line items, or reading a company's statement lines, share counts,
valuation or size. Paths are under `src/financial_data_collector/`.

## Modules

- `statements.py`: facts + concept_map -> financial_line_items (annual, quarter, YTD differencing, derived Q4; gross
  profit = revenue - cost of revenue where no GrossProfit is filed, `is_derived` 1, concept the cost line's, never
  from a negative cost, no revenue or mismatched starts; operating income never computed)
- `derive/valuation.py` (valuation_daily)

### `derive/share_splits.py`

share splits found in the filings themselves (pure, plus `rebuild(store)`, run by the derive step after the
statements; migration 0058): `split_ratio(measured)` (the nearest of 2..100, 1.5 and 2.5 within 1.5%, at 1.4 or
above, or the reverse of one; else None), `evidence(figures)` (two figures in a row of one period, filed on
different days, that differ by a split's ratio), `events(figures)` (evidence of one ratio grouped by the boundary
most of it spans: `last_old_filed`, the newest filing on the old basis, and `first_new_filed`, the earliest on the
new; kept with 2 periods or more, or 1 when no other period crossed that boundary), `detect(by_concept)` (us-gaap
`WeightedAverageNumberOfDilutedSharesOutstanding`, or the basic count when the diluted give nothing to compare),
`steps(events)` (per company, the product of the ratios a figure filed on a given day is on the old basis of, as
`(filed_after, filed_through, factor)`, so the views need one join and no product). It reads `sec_facts` only and
never touches `financial_line_items` or a valuation.

## Tables and views

- `sec_facts` (raw XBRL, every filing's value for every period), `financial_line_items` (shaped), `concept_map`
- `financials_annual`, `financials_quarterly`, `financials_ttm` (one wide row per company per period;
  `has_derived_items` marks rows with computed values, `financial_line_items.is_derived` says which: a quarter
  differenced from year-to-date or full-year facts, or a `gross_profit` computed as revenue - cost of revenue, whose
  `concept` is then the cost line's, not `GrossProfit`)
- `statement_lines` (view, migration 0037; nothing stored): the headline statement lines by symbol, for a reader
  that draws them: symbol, line_item, period_kind (`annual|quarter`), period_end, fiscal_year, fiscal_quarter (NULL
  on an annual row, and on a quarter row of `cash` / `long_term_debt` whose period end no duration fact numbers),
  value, filed and accn (the latest filing that reported the period), computed, concept (the XBRL concept the figure
  was read from), derived (`financial_line_items.is_derived`: 1 when the quarter was differenced from year-to-date
  or full-year facts, not filed as such).
  - `computed` 0: every `financial_line_items` row of `revenue`, `operating_income`, `operating_expenses`, `ocf`,
    `capex`, `cash`, `long_term_debt`, as stored.
  - `computed` 1, one per company, period_kind and period_end where both inputs are stored: `fcf` = `ocf` - `capex`
    (capex is stored as the money paid, a positive number, and subtracted as stored: the wide views' `fcf`
    arithmetic, so it agrees with `fcf_ttm`) and `revenue_less_opex` = `revenue` - `operating_expenses` (a stand-in
    a reader labels as computed when no operating income is filed; `operating_income` is never computed from other
    lines; its fourth quarter can be differenced from the year, as any line's, and its `derived` says so); a
    computed row's fiscal period is its first input's, its filed / accn the later of the two inputs' (same day: the
    greater accession), its `concept` the subtracted input's (capex's, operating_expenses') and its `derived` 1 when
    either input is.
  - `revenue_less_opex` does not mean one thing: `operating_expenses` is `OperatingExpenses` when the filer tags it
    (cost of revenue left out), else `CostsAndExpenses` (every cost), chosen per period, so a reader must read
    `concept` before drawing the rows as one series.
  - A company with two symbols in `securities` gives each symbol the same lines (the wide views name only
    `MIN(symbol)`); a symbol with no CIK has no rows; unique on (symbol, line_item, period_kind, period_end).
  - Since 0057 the checker's statement holds apply here too, as in `company_lines`: a held row has `value` NULL and
    `hold_id` / `hold_message` added at the end, and a computed row is held when EITHER part is (so
    `business_periods` reads it as missing). Claude OS reads it, so keep the names. Data only: no growth rate, no
    margin, no wording.
  - Since 0058 also `split_factor` and `value_split_adjusted` at the end, as in `company_lines`: its lines are all
    dollars, so they are 1 and `value` on every row today.
- `share_splits` (view over `share_splits_raw`, derived, rebuilt whole by the derive step, migration 0058,
  `derive/share_splits.py`): symbol (each symbol of the CIK), cik, ratio (new shares for one old: 10 for 10-for-1,
  0.1 for a 1-for-10 reverse split), last_old_filed (the newest filing day still on the old basis), first_new_filed
  (the earliest on the new), evidence (how many periods show it), and one of them as filed on either side:
  period_end, old_value, old_accn, new_value, new_accn. Found where the same period's weighted average share count,
  filed before a split and again after it, differs by a split ratio.
- Beside it `share_split_factors_raw` (cik, filed_through, filed_after, factor): the steps `company_lines` and
  `statement_lines` join for `split_factor`.
- `company_lines` (view, migration 0056; nothing stored): every `financial_line_items` row by symbol, for a reader
  that wants each SEC line item with its filing: symbol, sic (`securities.sic`), line_item, period_kind, period_end,
  fiscal_year, fiscal_quarter, value, filed and accn (the filing in force), first_filed (when the period was first
  public), concept, derived (`is_derived`), currency, hold_id, hold_message.
  - `value` is always dollars; `currency` is the currency the filing reported in (matched on `cik`, `accn`: the
    filing's unit, not the line's), so it marks a converted figure: `USD` unless the filing has `report_facts` in a
    unit other than `USD` / `shares`, then that unit. `EUR` (or `TWD`) means the filing was in euros (NT dollars)
    and `value` is already converted to dollars by the collector (FRED DEXUSEU, or DEXTAUS turned over: a flow at
    the period's average rate, a balance at its last day's rate; `sync.py`, `currency.to_dollars`); cite it as the
    filing plus that rate.
  - A row is held when an open hold (`severity = 'hold'`, not cleared) on the same symbol has
    `field IN (line_item, '*')` (since 0057 also `'lines:*'`) and the row's `period_end` falls in its dates: `value`
    is then NULL and `hold_id` / `hold_message` are the lowest-id such hold's (the way `valuation_latest` blanks,
    0013).
  - Two symbols of one CIK each get the same lines; a symbol with no CIK has none.
- Beside it: `open_holds` (`symbol, field, date_from, date_to, message`: every open hold)
- `warehouse_freshness` (`last_ok_sync`: the newest `finished_at` of a `sync_runs` row with status `ok`, any step;
  `last_ok_statements`: the same for the `sec` step alone, the step that shapes `financial_line_items`, so a reader
  dates its line items by it and a fresh prices step cannot hide a failing statements step; each NULL before any;
  since 0057 `last_full_check`, the newest `finished_at` of a `check_runs` row that ran more checks than the engine
  step's re-check (`ENGINE_CHECK_NAMES`) or had an error, `Store.check_last_run`'s rule)
- `open_findings` (every uncleared finding:
  `symbol, field, date_from, date_to, severity, check_name, message, evidence`).
- The investing repo's partner skills read them, so keep the names; columns are only ever added.
- Since 0058 two columns at the end: `split_factor` and `value_split_adjusted`. `value` stays AS FILED (an audit
  compares it with its filing): after a split, a period last carried by a filing before the split reads on the old
  basis (fiscal 2021 of a company that split 10-for-1 in 2024 reads a tenth of fiscal 2023's share count).
  `split_factor` is, for a share count (concept_map kind `shares`) or a figure a share (`per_share`), the product of
  the ratios of every split of the row's CIK whose `last_old_filed` is on or after the row's `filed`
  (`share_split_factors_raw`), 1 when none, and 1 for every other line item; `value_split_adjusted` is `value` times
  it for a share count, `value` divided by it for a figure a share, `value` for anything else, NULL when `value` is
  (a held row included). Read share counts and EPS across years from `value_split_adjusted`. Splits come from the
  filings themselves (`share_splits`, below), not from SEC's split-ratio fact (its dates are unreliable) or the
  prices table (it starts in 2021).
- `valuation_daily` / `valuation_latest` (market cap, P/E, P/S, P/FCF, dividend yield per price date, using only
  filings available that day).
  - `share count not in its filings` also covers companies that report share counts and EPS only per share class
    (Visa, Berkshire Hathaway): SEC's company-facts API carries no dimensioned fact, so neither `[share_classes]`
    (which restates a figure that exists) nor a `concept_map.csv` row (which maps a concept that exists) can supply
    one. Such a name reads not scored, unless it has a reader in `collectors/reports.py` (Berkshire does; Visa does
    not).
- `business_periods` (view over `statement_lines`, migration 0045; nothing stored): symbol, period_kind
  (`annual|quarter`), period_end, fiscal_year, fiscal_quarter, revenue, operating_income, fcf (the three as
  `statement_lines` has them, NULL where a line is not), op_margin, revenue_yoy: one row per symbol, period kind and
  period end with any of the three lines. The fiscal label is revenue's line's, else operating income's, else fcf's
  (a computed fcf row carries its ocf's label, which can disagree).
  - `op_margin` = operating_income / revenue, NULL when revenue is missing or not above zero.
  - `revenue_yoy` = revenue over the prior year's, less one: the row of the same symbol and kind with the same
    fiscal_quarter (annual: none) of fiscal_year - 1 that has revenue and ends within 10 days of the same date a
    year earlier (`figures.YEAR_AGO_DAYS`, written into the view; a test holds the two together; 29 February looks
    back to 28 February), the nearest, then the later; NULL without one or when its revenue is not above zero. SEC's
    fiscal labels are sometimes a year off, so a label a year apart whose period is not gives no growth rather than
    a wrong one.
  - Its growth needs the prior period's label AND its date (the ledger's `figures.growth` rule), stricter than the
    workbook's Statements sheet (`workbook._year_before`: the same fiscal quarter of the year before by label alone,
    else a period ending a year earlier), so the two can differ for a filing whose fiscal label is a year off.
    Fractions, unrounded. Claude OS reads it (the business and moat panels), so keep the names; columns are only
    ever added. Data only: no wording
- `company_size` (view over `valuation_latest`, migration 0053): one row per symbol, its newest valuation row, only
  when that row has a market cap (a NULL or held cap gives no row, never an older day's): `symbol`, `date`,
  `market_cap`, `size_group` = `mega` (>= $200B), `large` ($10B to under $200B), `mid` ($2B to under $10B), `small`
  ($300M to under $2B), `micro` (under $300M). Claude OS groups his holdings by it.
  - Known limit: share classes share a CIK and the wide views are keyed by CIK, so `financials_annual` /
    `financials_quarterly` / `financials_ttm` carry Alphabet once, under `symbol = 'GOOG'` (`MIN(symbol)` of the
    CIK): GOOGL has no rows there but all of them in `statement_lines`, which joins through `securities` and so
    holds both classes, and a company figure such as `fcf_ttm` is the same under either symbol. Look a symbol up
    through `securities.cik`, not by the view's `symbol`. Left as built (one row per company; a row per class would
    double-count by CIK).

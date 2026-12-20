# Levels, averages, moves and shares for Claude OS's stock page — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish the figures Claude OS's redesigned stock page draws and states, so Claude OS works none of them out:
support and resistance zones and trend lines (daily and weekly), the averages, distances from the close, the
per-account size history, each name's share of the household, the stock against its sector fund and the market, and
operating margin and growth by quarter.

**Architecture:** Each figure follows the warehouse's own pattern: a pure `derive/` module, a `_raw` table plus a view in
one new migration, store methods built on `_replace_of_symbol` / `_keep_symbols`, built per symbol inside
`derive/engine.py::run`. Pure-SQL figures (shares, business ratios) are views only. Nothing reads or writes outside the
warehouse except the read-only investing thesis frontmatter (task 4).

**Tech Stack:** Python 3.13, SQLite, pytest.

**Spec:** the claude-os repo's `docs/superpowers/specs/2026-11-20-stocks-research-chart-design.md` (its
`stocks-research-chart` worktree) §6.5 (the lines) and §6.6 (what the collector adds). Read both first.

## Global Constraints

- This worktree (`.worktrees/stocks-levels`), branch `feat/stocks-levels`.
  Tests: the main checkout's `.venv/Scripts/python.exe -m pytest -q`, run from this worktree with `PYTHONPATH=src`
  (no network).
- **PUBLIC repo** (AGENTS.md): fixtures synthetic only — invented account labels, quantities, widely held symbols; never a
  real balance, label or credential in code, tests, docs or commit messages. `tests/test_privacy.py` must pass. Account
  selection by `accounts.institution` and `accounts.account_type`, never by label.
- Only `store.py`, `migrate.py`, `readonly.py` execute SQL. New migrations `0043`… in order, one per task, never editing
  an applied one. Every new table goes in `COUNT_TABLES`. Idempotent: a re-sync with nothing new changes no rows.
- D8: only `derive/his_call.py` decides whether a name is past his call; any per-name investing fact published goes
  through `his_call.shown_from` (as the workbook does).
- AGENTS.md "Tables and views" list and CHANGELOG `## Unreleased` get a line per new view, in the task that adds it.
- Commit style `area: summary`, lowercase; trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A symbol with too few bars** (a new listing, a fund): zones/trends/averages simply absent for that frame, no
   exception, the engine's other figures unaffected. Tests in tasks 1 and 2.
2. **A split inside the window**: `daily_bars` is restated split-adjusted, so levels come out on today's share basis.
   Test in task 1 (a 2:1 split fixture: zones on the post-split scale).
3. **A held (bad-price) date**: the engine drops price-held dates for its figures; moves and averages must use the same
   held-adjusted closes as `derive/shape.py`. Test in tasks 2 and 4.
4. **No sector** (a fund, an unclassified stock): the sector part is NULL and the company part is the name against the
   market. Test in task 4.
5. **Investing folder missing or a thesis with no `last_reviewed`**: the since-review window is simply absent. Test in task 4.

---

### Task 1: Support and resistance zones and trend lines

**Files:** Create `src/financial_data_collector/derive/levels.py`, `src/financial_data_collector/migrations/0043_price_levels.sql`,
`tests/test_levels.py`; Modify `store.py` (`replace_price_levels`, `keep_price_levels`, `replace_trend_lines`,
`keep_trend_lines`, a `daily_bars_final(symbol)` reader if none fits, `COUNT_TABLES`), `derive/engine.py` (per-symbol
build + `EngineReport.levels`), AGENTS.md (the note "nothing in derive/ reads daily_bars" becomes "only derive/levels.py
reads it, for the chart levels"), CHANGELOG.

**Interfaces:**
- `levels.py` — a faithful port of webull's swing-desk rule (webull commit 216f44eb `webull_api/swingdesk/levels.py`):
  constants `K = 5`, `WITHIN = 120`, `WINDOW = 260`, `MERGE_ATRS = 0.5`, `KEEP = 2`, `ATR_BARS = 14`.
  Bars are `(date, open, high, low, close)` tuples (or the dict shape webull uses: keep one, state it).
  `pivots(bars, k=K) -> (highs, lows)`: high pivot when `highs[i] == max(highs[i-k:i+k+1]) and highs[i] > max(highs[i-k:i])`,
  low pivot mirrored; `atr(bars, n=ATR_BARS) -> float | None` = simple mean of the last n true ranges (bar 0: high − low;
  later: max(high − low, |high − prev close|, |low − prev close|)), None until n exist;
  `zones(bars, *, close, atr, k=K, window=WINDOW) -> list[dict]` exactly webull's (pivots of `bars[-window:]`, all
  pivot prices sorted, chained while `p − group[-1] <= MERGE_ATRS × atr`, zone `{low, high, touches}` rounded to 2,
  above when mid ≥ close, KEEP each side, resistance ascending by low then support descending by high);
  `trend(bars, direction, *, k=K, within=WITHIN) -> dict | None` = webull's rule **without** the unbroken filter:
  direction `"up"` through the last two pivot lows when the later is higher, `"down"` through the last two pivot highs
  when the later is lower; None when fewer than 2 pivots, wrong slope, or `last − i1 > within`; returns
  `{from_date, from_price, to_date, to_price, now, broke_on}` where `broke_on` = the date of the first close in
  `i1+1 .. last` under (up) or over (down) the line, else None; prices rounded to 2, `now` = the line at the last bar.
  `weeks(bars) -> bars`: ISO weeks folded (open first, high max, low min, close last, date = last session).
  `build(bars) -> {"D": (zones, [up, down]), "W": (...)}` over daily (window 260) and weekly (window 260 weeks).
- Migration 0043: `price_levels_raw(symbol, frame, kind, rank, low, high, touches, close, distance, as_of, PRIMARY KEY
  (symbol, frame, kind, rank)) WITHOUT ROWID` and view `price_levels`; `trend_lines_raw(symbol, frame, direction,
  from_date, from_price, to_date, to_price, now_value, broke_on, as_of, PRIMARY KEY (symbol, frame, direction))` and view
  `trend_lines`. `distance` = the zone's nearest edge over the last close − 1 (resistance: `low`; support: `high`), a
  fraction; `rank` 1 = nearest. `frame` ∈ `D`, `W`.
- Engine: for each `store.engine_symbols()` symbol with final `daily_bars`, build and replace; after the loop keep only
  those symbols. Source: final `daily_bars` (split-adjusted OHLC, the only highs and lows the warehouse has; webull
  uses Tiingo's fully adjusted OHLC, so older levels can differ by dividends: state this in the module docstring).

- [ ] **Step 1: Failing tests** — `tests/test_levels.py` replays webull's seven tests with the same synthetic `WAVE`
  (`[10,11,12,13,14,15,14,13,12,11,10,11,12,13,14,15.2,14.6,14,13.4,12.8,12.2,13,14,15,16,17,18,19,20,21,22]`, bars
  one per day, open = close, high = close + 0.5, low = close − 0.5):
  `zones(bars(WAVE), close=22.0, atr=1.0) == [{"low":15.5,"high":15.7,"touches":2,"kind":"support"}, {"low":11.7,"high":11.7,"touches":1,"kind":"support"}]`;
  with `close=13.0` the list contains `{"low":15.5,"high":15.7,"touches":2,"kind":"resistance"}`;
  `trend(bars(WAVE), "up")` from 9.5 to 11.7, `now ≈ 9.5 + 0.22*20`, `broke_on is None`;
  `trend(bars(WAVE + [21,18,15,12]), "up")` is **not None** and `broke_on` = the date of the first close under the line
  (webull returns None here; the kept-after-break rule is the one deliberate difference);
  `trend(bars([40 - c for c in WAVE]), "down")` from 30.5 to 28.3; `trend(bars(WAVE), "up", within=15)` is None.
  Plus: `atr` on four hand-computed bars; `weeks` folds two ISO weeks correctly across a Monday; a 2:1 split fixture
  written through `write_daily_bars` yields zones on the post-split scale; an engine run fills both views and a rerun
  changes no rows; a symbol with 20 bars gets no rows and no error; `PRAGMA table_info` columns of both views.
- [ ] **Step 2: Run** `…python.exe -m pytest -q tests/test_levels.py` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite → pass.
- [ ] **Step 5: Commit** `levels: support and resistance zones and trend lines, daily and weekly, by the swing desk's rule`

### Task 2: Averages and distances from the close

**Files:** Create `derive/averages.py`, `migrations/0044_averages_distances.sql`, `tests/test_averages.py`; Modify
`store.py`, `derive/engine.py`, AGENTS.md, CHANGELOG.

**Interfaces:**
- `averages.py`: `daily(adj: list[tuple[str, float]]) -> list[tuple[str, float | None, float | None]]` = per day the 50-
  and 200-bar simple means of the **held-adjusted final closes the engine already passes `shape.py`**
  (`held_adjusted_bars`; `AVERAGE_BARS = 200` as `shape.py` defines it, imported, not repeated), None until enough bars;
  `weekly(adj)` = the 10- and 40-week means of the weekly closes (last adjusted close of each ISO week).
- Migration 0044: `moving_averages_raw(symbol, frame, date, ma_short, ma_long, PRIMARY KEY (symbol, frame, date))` +
  view `moving_averages` (frame `D`: 50/200; `W`: 10/40); `price_distances_raw(symbol, item, value, close, distance,
  as_of, PRIMARY KEY (symbol, item))` + view `price_distances`; items `ma_50`, `ma_200`, `high_52w`, `low_52w`
  (from `price_range_52w`'s newest row, with a `basis` column saying "closes, split-adjusted, dividends in"),
  `cost_brokerage`, `cost_roth` (Fidelity `positions_latest.avg_cost` by `institution='fidelity'` and `account_type`
  `brokerage` / `roth_ira`); `distance = value / close − 1` against the newest final traded close.
- **One 200-day:** a test asserts that for a fixture symbol `close / ma_200 − 1` equals `shape.py`'s published `vs_200d`
  to 1e-9 on the same day.

- [ ] **Step 1: Failing tests** — means on a hand-made 260-bar series (first non-None at bar 50 and 200); weekly on two
  weeks; the one-200-day test; a held date dropped as in shape; cost rows only for Fidelity accounts (a synthetic
  Webull-type account with a different `institution` contributes none); rerun idempotent; view columns.
- [ ] **Step 2–4:** run → FAIL, implement, full suite → pass.
- [ ] **Step 5: Commit** `averages: the 50- and 200-day, 10- and 40-week, and distances from the close`

### Task 3: Size history, household shares, business ratios (views only)

**Files:** Create `migrations/0045_share_and_business_views.sql`, `tests/test_share_business_views.py`; Modify AGENTS.md,
CHANGELOG (and `store.py` only if a reader is wanted by tests).

**Interfaces:**
- View `position_share_daily(as_of_date, account_type, symbol, market_value, account_total, share, basis, unexplained)`:
  `holdings_daily` joined to `accounts` where `institution = 'fidelity'`; `account_total` = that account's holdings
  `market_value` summed for the day plus its `cash_daily.amount`; `share = market_value / account_total`;
  `unexplained` = 1 when `unexplained_daily` has a row for that account and day (`as_of_date`), else 0.
- View `household_shares(as_of_date, symbol, market_value, household_total, share)`: the newest day of `portfolio_daily`'s
  household total (all accounts, cash included, as rule 9 reads), each symbol's summed `market_value` from
  `holdings_daily` that day, `share = market_value / household_total`.
- View `business_periods(symbol, period_kind, period_end, fiscal_year, fiscal_quarter, revenue, operating_income, fcf,
  op_margin, revenue_yoy)` over `statement_lines`: `op_margin = operating_income / revenue` (NULL when revenue ≤ 0 or
  missing); `revenue_yoy` = revenue over the same `fiscal_quarter` of `fiscal_year − 1` (annual: the prior fiscal year)
  minus 1, NULL without a positive prior value.

- [ ] **Step 1: Failing tests** — synthetic accounts (`fidelity`/`brokerage`, `fidelity`/`roth_ira`, a third institution):
  shares sum to 1 per Fidelity account and day with cash; the third institution never appears in
  `position_share_daily` but counts in `household_shares`' total; an `unexplained_daily` row sets the flag;
  `business_periods` margin and YoY on two fiscal years of quarters; NULLs on a zero revenue; view columns.
- [ ] **Step 2–4:** run → FAIL, implement, full suite → pass.
- [ ] **Step 5: Commit** `views: size by account, share of the household, margin and growth by period`

### Task 4: The stock against its sector fund and the market

**Files:** Create `derive/relative.py`, `derive/thesis_dates.py`, `migrations/0046_relative_moves.sql`,
`tests/test_relative.py`; Modify `store.py`, `derive/engine.py`, AGENTS.md, CHANGELOG.

**Interfaces:**
- `thesis_dates.read(content_dir: Path | None) -> dict[str, str]`: ticker → `last_reviewed` (ISO date) from
  `theses/*.md` frontmatter, iterating as `universe.read_investing_tickers` does (skip `_*` and README), ticker from
  `symbols.ticker_stem` of the file stem; a missing folder, unreadable file or bad date yields no entry, never an error.
- `relative.py`: `WINDOWS = {"1D": 1, "1W": 5, "1M": 21, "3M": 63, "6M": 126, "1Y": 252}` bars back, plus `"YTD"` (from
  the last close of the prior calendar year) and `"SINCE_REVIEW"` (from the last close on or before `last_reviewed`);
  `moves(adj, market_adj, sector_adj, windows) -> list[row]` with row `(window, start_date, end_date, ret, sector_fund,
  sector_ret, market_fund, market_ret, market_part, sector_part, company_part)`: `market_part = market_ret`;
  `sector_part = sector_ret − market_ret`; `company_part = ret − sector_ret`, or `ret − market_ret` with no sector fund
  (then `sector_fund`, `sector_ret`, `sector_part` NULL). Returns on held-adjusted final closes (as `shape.py`); a
  window whose start or end close is missing for any present symbol is left out. Sector fund =
  `cfg.benchmarks.sectors.get(sector)`, market fund = `cfg.benchmarks.market` (the engine's own idiom, `engine.py:206`).
- `SINCE_REVIEW` is published only when `his_call.shown_from(...)` says the name is past his call (D8, as the workbook).
- Migration 0046: `relative_moves_raw(symbol, window, start_date, end_date, ret, sector_fund, sector_ret, market_fund,
  market_ret, market_part, sector_part, company_part, as_of, PRIMARY KEY (symbol, window))` + view `relative_moves`.

- [ ] **Step 1: Failing tests** — hand-computed returns for 1D/1W on a synthetic stock, SPY and XLK; the three parts sum
  to `ret`; a fund (no sector) gets NULL sector columns; YTD start at Dec 31's close (a holiday-shifted last session);
  SINCE_REVIEW from a temp `theses/ABC.md` with `last_reviewed: 2026-09-18`, absent for a name not past his call, absent
  with no investing folder; a held date dropped; rerun idempotent; view columns.
- [ ] **Step 2–4:** run → FAIL, implement, full suite → pass.
- [ ] **Step 5: Commit** `moves: each stock against its sector fund and the market, by window and since its last review`

### Task 5: Land it (the controller)

- [ ] Full suite; `tests/test_privacy.py` green; merge `feat/stocks-levels` into main locally (`--no-ff`); **no push**.
- [ ] Fill the views: `Start-ScheduledTask "FinancialDataCollector Sync"` (his own scheduled job) or, if the check
  coverage is current, `fdc sync --only engine`; then `fdc query` each new view for NVDA, MSFT, SCHD and check the
  numbers against the mockup's hand arithmetic (two NVDA daily resistance zones; weekly support about 87–97; uptrends
  on both frames broken in October; NVDA since Sep 18 ≈ −43.5% with SPY ≈ −9%).

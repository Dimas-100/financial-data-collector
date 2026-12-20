# Market History Feed Implementation Plan (plan 1 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The collector keeps the long S&P 500 history (daily since 1950, Shiller monthly since 1871, FRED rates and
recessions) and publishes, as read-only views, every statistic Claude OS's History page shows, so Claude OS words and
never computes.

**Architecture:** A new network step `market` fills three source tables (`market_index_closes`, `shiller_monthly`, and
new series in the existing `macro_observations`). A pure module `derive/market_history.py` turns them into derived
`history_*_raw` tables, rebuilt from scratch in the `derive` step through `Store._replace_exact`, each served by a view.
Two seed CSVs (drawdown names, Fed turns) carry the only hand-made facts, each row with its source.

**Tech Stack:** Python 3.11, SQLite, yfinance (already a dependency), FRED JSON (already wired), `xlrd>=2.0` (new:
Shiller's file is `.xls`), pytest.

**Spec:** `claude-os` repo, `docs/superpowers/specs/2026-11-23-market-history-design.md` (branch
`claude/market-history`). Read §2, §5 and §7 before starting.

**Branch / worktree:** `feat/market-history` at `financial-data-collector/.worktrees/market-history`. Tests:
`.venv\Scripts\python -m pytest` from the worktree with `PYTHONPATH=src` (the editable install points at main).

## Global Constraints

- AGENTS.md rules hold: only `store.py` (and `migrate.py`, `readonly.py`) runs SQL; collectors return dataclasses from
  `models.py`; schema changes are a new migration `0048_market_history.sql`, never an edit to an applied one; no network
  in tests (collectors take `fetch` / `yf`); derived tables are rebuilt from scratch and are never a source of truth;
  re-running `fdc sync` with nothing new changes no row.
- Views carry **data only: no wording, no verdict** (the 0046 header's rule). Returns are fractions to six places.
- Every statistic row carries `n_windows`, `n_independent`, `n_up`, `median`, `mean`, `best`, `best_from`, `worst`,
  `worst_from`, `basis`, `span_start`, `span_end`. For event statistics (one case per event) `n_independent =
  n_windows`. For windows measured from every day or month, `n_independent` is the **greedy count**: walk the starts
  oldest first, count a start when it is at least the window's length after the last counted start.
- `basis` is one of `price` (S&P 500 price index, daily), `total_return` (Shiller, dividends in, before inflation),
  `real_total_return` (Shiller, dividends in, after CPI).
- Spans: daily statistics 1950-01-03 to the newest close (the fetch starts 1927-12-30, R22: the running high behind records and drawdown peaks is over all closes, so a record is a true all-time high; only what is dated 1950-01-03 or later is reported);
  Shiller statistics from 1871-01; CAPE from its first non-empty month.
- Tab ids used in `history_stats.tab`: `cycle`, `season`, `drawdown`, `highs`, `holding`, `valuation`, `rates`.
- This repo is PUBLIC: nothing personal in code, seeds, fixtures or commits (`tests/test_privacy.py`).
- `macro.SERIES` keeps its six ids and its 3-year first fetch: the new series are a separate tuple with their own start.

## Review Focus

1. **A holiday or a closed market on a target day** (election days before 1984 when the NYSE closed; a month-end on a
   weekend): every "close on day X" means the last close on or before X. Test: `test_close_on_or_before_holiday`.
2. **The drawdown still going today** has no recovery and must not count in the "went on to" odds (its outcome is not
   known), yet must appear in the drawdowns table and in `market_today`. Test: `test_ongoing_drawdown_excluded_from_odds`.
3. **Shiller's newest rows** have a price but no dividend or earnings (and blank CAPE): a row without the figure a
   statistic needs is left out of that statistic only, never zero. Test: `test_shiller_tail_rows_without_dividend`.
4. **A failed or missing Shiller file / FRED key / yfinance outage** keeps the stored rows; the step says so and is
   `ok` when anything arrived, `error` only when every source failed. Test: `test_market_step_partial_failure`.
5. **A second sync with nothing new** writes no row in any source or derived table (`_replace_exact` leaves a row that
   is already right). Test: `test_market_rebuild_idempotent`.

---

### Task 1: Schema, models and store methods

**Files:**
- Create: `src/financial_data_collector/migrations/0048_market_history.sql`
- Modify: `src/financial_data_collector/models.py` (three dataclasses)
- Modify: `src/financial_data_collector/store.py` (new section `# ---- market history ----`)
- Test: `tests/test_market_history_store.py`

**Interfaces:**
- Produces (models): `IndexClose(date: str, close: float)`; `ShillerMonth(month: str, price: float | None,
  dividend: float | None, earnings: float | None, cpi: float | None, cape: float | None)` (`month` "YYYY-MM").
- Produces (store):
  - `write_index_closes(symbol: str, closes: Iterable[IndexClose], fetched_at: str) -> int` (upsert, unchanged rows
    untouched, returns rows inserted or revised — the `write_macro` pattern);
  - `index_closes(symbol: str) -> list[tuple[str, float]]` (date ascending);
  - `index_last_date(symbol: str) -> str | None`;
  - `write_shiller(rows: Iterable[ShillerMonth], fetched_at: str) -> int` (same upsert rule; a month whose values did
    not change is untouched);
  - `shiller_rows() -> list[ShillerMonth]` (month ascending); `shiller_fetched_at() -> str | None` (newest);
  - `macro_series(series_id: str) -> list[tuple[str, float]]` (obs_date ascending);
  - `macro_series_has_rows(series_id: str) -> bool`;
  - `replace_market_history(tables: dict[str, dict]) -> int`: for each derived table name in `HISTORY_TABLES`, calls
    `_replace_exact(table, cols, n_key, want)`; an unknown table name raises `ValueError`.
  - `HISTORY_TABLES: dict[str, tuple[tuple[str, ...], int]]` (table → (cols, n_key)), module-level in `store.py`.

Tables in 0048 (all `WITHOUT ROWID`; each `_raw` served by a view of the same name minus `_raw`, columns listed in the
view by name, header comment in the 0046 style stating "DERIVED, rebuilt by derive/market_history.py; data only"):

| Table | Key | Other columns |
|---|---|---|
| `market_index_closes` (source) | `symbol, date` | `close, fetched_at` |
| `shiller_monthly` (source) | `month` | `price, dividend, earnings, cpi, cape, fetched_at` |
| `history_stats_raw` | `tab, slice, horizon, basis` | `n_windows, n_independent, n_up, median, mean, best, best_from, worst, worst_from, share_down, span_start, span_end` |
| `history_midterm_path_raw` | `day_index` | `median, p25, p75, n, this_year` |
| `history_drawdowns_raw` | `peak_date` | `peak_close, low_date, low_close, depth, days_to_low, recovery_date, days_to_recover, name, source` |
| `history_drawdown_paths_raw` | `peak_date, day_index` | `ret` |
| `history_drawdown_odds_raw` | `from_depth, to_depth` | `reached, went_on` |
| `history_cape_fifths_raw` | `fifth` | `cape_low, cape_high, n_windows, n_independent, n_up, median, best, worst` |
| `history_events_raw` | `kind, event_date` | `end_date, ret_3m, ret_6m, ret_12m, months_to_recession, ret_to_recession, peak_date, low_date, depth, low_before_end, source` |
| `market_today_raw` | `symbol` | `as_of, close, prev_close, day_ret, ytd_ret, high_close, high_date, off_high, high_52w, low_52w, last_record_date, days_since_record, cycle_year, vote_date, days_from_vote, cape, cape_month, cape_fifth, curve, curve_date, fed_last_move, fed_last_move_date, fed_low, fed_high` |

Plus two plain views: `history_index` (`symbol, date, close` over `market_index_closes`) and `history_index_monthly`
(`symbol, month, date, close`: each month's last close, by `MAX(date)` per `substr(date,1,7)`), and `history_cape`
(`month, cape` over `shiller_monthly WHERE cape IS NOT NULL`).

- [ ] **Step 1: Write the failing tests** in `tests/test_market_history_store.py`:
  - `test_migration_creates_views`: a fresh store has every view above (`sqlite_master type='view'`).
  - `test_write_index_closes_idempotent`: writing the same three closes twice returns 3 then 0; a revised close returns 1.
  - `test_write_shiller_idempotent`: same rule for `ShillerMonth` rows; a `None` field stores NULL.
  - `test_index_monthly_view_last_close`: closes on 2020-01-30, 2020-01-31, 2020-02-03 → view rows
    `("2020-01", "2020-01-31", ...)` and `("2020-02", "2020-02-03", ...)`.
  - `test_replace_market_history_exact`: replacing `history_stats_raw` with rows A, B then with B only leaves B; an
    unknown table raises `ValueError`.
- [ ] **Step 2: Run** `PYTHONPATH=src .venv\Scripts\python -m pytest tests/test_market_history_store.py -q` — expect FAIL (no table).
- [ ] **Step 3: Write the migration, the dataclasses and the store methods** as listed.
- [ ] **Step 4: Run the same command** — expect PASS. Run `tests/test_views.py tests/test_privacy.py` too — PASS.
- [ ] **Step 5: Commit** `feat: market history schema and store methods (0048)`.

---

### Task 2: The feeds — S&P closes, FRED history series, Shiller's file

**Files:**
- Create: `src/financial_data_collector/collectors/market_history.py`
- Modify: `src/financial_data_collector/ingest.py` (`ingest_inbox` skips a Shiller file)
- Modify: `pyproject.toml` (add `"xlrd>=2.0"` to dependencies)
- Test: `tests/test_market_history_collect.py`

**Interfaces:**
- Consumes: `IndexClose`, `ShillerMonth`, `MacroObservation`; `collectors.macro._parse`, `collectors.macro.FRED_URL`.
- Produces, in `collectors/market_history.py`:
  - `INDEX = "^GSPC"`, `INDEX_START = "1927-12-30"`, `INDEX_REFRESH_DAYS = 30`;
  - `HISTORY_SERIES = ("GS10", "TB3MS", "T10Y3M", "USREC")`, `HISTORY_START = "1919-01-01"`,
    `HISTORY_REFRESH_DAYS = 400` (R39: `FEDFUNDS` was fetched and read by nothing, and is dropped);
  - `SHILLER_URL` (the builder confirms the live address; at the time of writing
    `http://www.econ.yale.edu/~shiller/data/ie_data.xls`), `SHILLER_GLOB = "ie_data*.xls"`, `SHILLER_EVERY_DAYS = 25`;
  - `index_closes(start: str, yf=None) -> list[IndexClose]` (`yf.Ticker(INDEX).history(start=start,
    auto_adjust=False)`; NaN closes skipped; the lazy-import pattern of `prices.yfinance_bars`);
  - `index_start(last_date: str | None, today: date, first_date: str | None = None) -> str` (`INDEX_START` when
    `last_date` is None, or when `first_date`, the oldest stored close, is after `INDEX_START` (R22); else
    `min(last_date, today − 30 days)`: R35, the refresh reaches back to the newest stored close when that is older
    than the window, so a stretch of more than 30 days without a fetch leaves no hole);
  - `history_series(api_key: str, fetch: Callable[[str], dict], starts: dict[str, str]) -> list[MacroObservation]`
    (one call per series, failures collected and raised as `MacroError` with what arrived, key scrubbed — the
    `collect_macro` pattern);
  - `series_start(last_date: str | None, today: date) -> str` (`HISTORY_START` when the series has no stored
    observation; else `min(last_date, today − 400 days)`, R35: `last_date` is the series' newest stored observation,
    `Store.macro_series_last_date(id)`);
  - `shiller_rows(rows: list[list]) -> list[ShillerMonth]`: finds the header row whose first cell is `"Date"`, the
    columns by header text (`P`, `D`, `E`, `CPI`, `CAPE`; match case-insensitively after stripping), reads each later
    row whose Date is a number; Shiller writes `1871.01` for January and `1871.1` for **October**: the month is
    `round((value − year) × 100)`; a blank or non-numeric cell is `None`;
  - `xls_rows(data: bytes) -> list[list]` (xlrd, sheet `"Data"`);
  - `is_shiller_file(path: Path) -> bool` (`fnmatch` on `SHILLER_GLOB`, case-insensitive).

- [ ] **Step 1: Write the failing tests:**
  - `test_index_closes_skips_nan` with a fake `yf` whose `history` returns a frame of three rows, one NaN → 2 closes.
  - `test_index_start_first_and_refresh`: `index_start(None, date(2026,11,23)) == "1927-12-30"`;
    `index_start("2026-11-20", date(2026,11,23)) == "2026-10-24"`; and R35, a last close older than the window:
    `index_start("2026-09-01", date(2026,11,23), "1927-12-30") == "2026-09-01"`, with the same for
    `series_start("2025-06-01", date(2026,11,23)) == "2025-06-01"`.
  - `test_history_series_partial_failure`: a fetch that raises for `USREC` → `MacroError`, its message has no key,
    `.observations` holds the other three series.
  - `test_shiller_month_decoding`: rows `[["Date","P","D","E","CPI","…","CAPE"], [1871.01, 4.44, 0.26, 0.4, 12.46, "", "NA"], [1871.1, 4.5, "", "", 12.5, "", ""]]` → months `"1871-01"` and `"1871-10"`; the second has `dividend None`, `cape None`.
  - `test_shiller_tail_rows_without_dividend` (Review Focus 3): a last row with P only parses with dividend/earnings/cape `None`.
  - `test_shiller_header_found_below_title_rows`: three title rows before `"Date"` are skipped.
  - `test_ingest_inbox_skips_shiller`: an `ie_data.xls` in the inbox is not passed to `ingest_file` (no "unrecognized file" result, file not moved).
- [ ] **Step 2: Run** `pytest tests/test_market_history_collect.py -q` — FAIL.
- [ ] **Step 3: Implement** the module and the `ingest_inbox` skip (`if market_history.is_shiller_file(p): continue`).
  Add `xlrd>=2.0` to `pyproject.toml` and install it in the venv (`pip install "xlrd>=2.0"`).
- [ ] **Step 4: Run** — PASS. Run the whole suite — PASS.
- [ ] **Step 5: Commit** `feat: market history feeds (S&P closes, FRED history, Shiller)`.

---

### Task 3: The `market` sync step

**Files:**
- Modify: `src/financial_data_collector/sync.py` (`STEPS`, `NETWORK_STEPS`, `STALE_HOURS`, `_step_market`, the step map)
- Modify: `src/financial_data_collector/console/` schedule/step lists if they enumerate steps (grep `"macro"` there)
- Test: `tests/test_sync.py` (new cases)

**Interfaces:**
- Consumes: Task 1 store methods, Task 2 collectors.
- Produces: `_step_market(store, cfg, *, fetch, now, yf, progress, **_) -> tuple[int, str, str]`; `"market"` sits in
  `STEPS` right after `"macro"`, is in `NETWORK_STEPS`, `STALE_HOURS["market"] = 48`, and is in `exit_code`'s
  skip-tolerant set beside `"macro"`.

Behaviour of `_step_market`, in order, each part independent (a failure is a message part, never a raise):
1. S&P closes from `index_start(store.index_last_date(INDEX), now.date(), store.index_first_date(INDEX))`: the
   last 30 days, or from the newest stored close when that is older (R35); written with `write_index_closes`.
2. FRED history series when `cfg.fred_api_key` is set (else the part says "FRED_API_KEY not set; rates skipped"), each
   series from `series_start(store.macro_series_last_date(id), today)` (the last 400 days, or from its newest
   stored observation when that is older, R35), written with `store.write_macro`.
3. Shiller: if a file matching `SHILLER_GLOB` is in `cfg.inbox`, parse it, `write_shiller`, `record_file(sha,
   path, "shiller", rows)` and move it to `cfg.processed_dir`; else, if `shiller_fetched_at()` is None or older than
   `SHILLER_EVERY_DAYS`, fetch `SHILLER_URL` with `fetch(url, None)` (bytes) and write; a failure says "Shiller file
   not fetched; drop ie_data.xls into the inbox" and keeps the stored rows.
Status: `"error"` only when all three parts failed; else `"ok"`. Rows = the sum written.

- [ ] **Step 1: Write the failing tests** in `tests/test_sync.py`:
  - `test_market_step_in_order`: `STEPS.index("market") == STEPS.index("macro") + 1`.
  - `test_market_step_reads_inbox_file` (a fake `xls_rows` monkeypatched to return two Shiller rows; the file moves to processed; `shiller_rows()` has 2).
  - `test_market_step_partial_failure` (Review Focus 4): yf raises, FRED works, Shiller fetch raises → status `ok`,
    the message names the S&P and Shiller failures; all three fail → `error`.
  - `test_market_step_no_fred_key`: the rates part is skipped with its line, status `ok` when closes arrived.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `_step_market` and the step lists.
- [ ] **Step 4: Run** `pytest tests/test_sync.py -q` and the whole suite — PASS.
- [ ] **Step 5: Commit** `feat: the market sync step`.

---

### Task 4: Derive — election cycle, midterm path, seasons

**Files:**
- Create: `src/financial_data_collector/derive/market_history.py`
- Test: `tests/test_market_history_derive.py`

**Interfaces:**
- Produces (pure functions; `closes` is `list[tuple[str, float]]` ascending):
  - `stat_row(tab, slice_, horizon, basis, values: list[tuple[str, float]], *, n_independent: int | None = None,
    span: tuple[str, str]) -> tuple` — `values` are `(from_label, return)`; computes `n_windows = len`, `n_up` (ret > 0),
    median, mean, best/worst with their labels, `share_down = 1 − n_up/n` (None when n = 0), `n_independent` defaults
    to `n_windows`; returns the `history_stats_raw` row in column order. Returns fractions rounded to 6 places.
  - `close_on_or_before(closes, day: str) -> tuple[str, float] | None` (bisect).
  - `vote_day(year: int) -> date` (first Tuesday after the first Monday in November).
  - `cycle_year(year: int) -> str`: `year % 4` → 0 `election`, 1 `post_election`, 2 `midterm`, 3 `pre_election`.
  - `cycle_stats(closes, last_full_year: int) -> list[tuple]`, all `tab="cycle"`, `basis="price"`, from 1950:
    slices `post_election`, `midterm`, `pre_election`, `election` with horizon `cal_year` (the year's last close over
    the prior year's); slice `after_vote` with horizons `3M`, `6M`, `12M` (the close on or before each midterm vote
    day → the close on or before the same day 3, 6, 12 months later); slice `midterm_low`, horizon `12M` (the midterm
    year's lowest close → the close on or before one year after it). Labels: the year ("1954").
  - `midterm_path(closes, this_year: int) -> list[tuple]`: for each midterm year from 1950, the return of each trading
    day of the year against the prior year-end close, by `day_index` (0 = first session); per index the median, the
    25th and 75th percentile (linear interpolation), `n`; `this_year` = the current year's return at that index when
    `this_year` is a midterm year and that day has happened, else None.
  - `season_stats(closes, last_full_month: str) -> list[tuple]`: slices `"01"`…`"12"` (month-end over prior month-end,
    horizon `1M`); `nov_apr` (end-Apr over end-Oct before), `may_oct` (end-Oct over end-Apr); `year_end` (the close
    before the last 5 December sessions → the 2nd January session's close). `tab="season"`.

- [ ] **Step 1: Write the failing tests** with a synthetic close series built in the test (helper `series(start, end,
  rule)` producing one close per weekday), asserting exact values:
  - `test_vote_day`: 2022 → 2022-11-08, 2026 → 2026-11-03, 1950 → 1950-11-07.
  - `test_cycle_year`: 2026 midterm, 2028 election, 2025 post_election, 2027 pre_election.
  - `test_close_on_or_before_holiday` (Review Focus 1): no close on 1968-11-05 → the 1968-11-04 close.
  - `test_stat_row_counts`: values `[("1954", .45), ("1958", .38), ("1962", -.12)]` → `n_windows 3, n_up 2,
    median .38, best ("1954", .45), worst ("1962", -.12), share_down 0.333333`.
  - `test_cycle_stats_after_vote`: a series rising 1% a month gives every `after_vote 12M` return ≈ 12.68% (1.01^12 − 1, to 4 places) and `n_up == n_windows`.
  - `test_midterm_path_this_year`: `this_year` is filled only up to the newest close of a midterm year; None for a
    non-midterm `this_year`.
  - `test_season_year_end_window`: on a constructed December/January the start is the 6th-from-last December close and the end the 2nd January close.
- [ ] **Step 2: Run** `pytest tests/test_market_history_derive.py -q` — FAIL.
- [ ] **Step 3: Implement** the functions (statistics with `statistics.median`; percentiles by linear interpolation
  between closest ranks).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: derive the election cycle, midterm path and seasons`.

---

### Task 5: Derive — drawdowns, after records, holding periods

**Files:**
- Modify: `src/financial_data_collector/derive/market_history.py`
- Test: `tests/test_market_history_derive.py`

**Interfaces:**
- Produces:
  - `drawdowns(closes, min_depth: float = -0.10) -> list[dict]`: an episode starts at a closing all-time high (the
    running maximum since the series began) that the next close is below, ends at the first close at or above that
    high; kept when its lowest close is `<= high × (1 + min_depth)`. Each dict: `peak_date, peak_close, low_date,
    low_close, depth (low/peak − 1), days_to_low, recovery_date (None if ongoing), days_to_recover (trading days low →
    recovery, None if ongoing)`. Only episodes whose peak is on or after 1950-01-03.
  - `drawdown_paths(closes, episodes, cap: int = 1000) -> list[tuple]`: `(peak_date, day_index, ret)` from the peak to
    recovery or `cap` sessions, whichever first.
  - `drawdown_odds(episodes) -> list[tuple]`: `(from_depth, to_depth, reached, went_on)` for from −0.10 to −0.20, −0.30,
    −0.40 and from −0.20 to −0.30, −0.40; **ongoing episodes are left out of both counts**.
  - `forward_stats(closes) -> list[tuple]`: `tab="highs"`, slices `record` (a close strictly above every earlier close)
    and `all`, horizons `1M`/`3M`/`12M` = 21/63/252 sessions; `n_independent` by the greedy rule with the horizon's
    session count; labels = the start date.
  - `holding_stats(closes, shiller: list[ShillerMonth]) -> list[tuple]`: `tab="holding"`; horizon `1D` from daily closes
    (`basis="price"`, slice `all`); horizons `1Y`, `5Y`, `10Y`, `20Y` from a monthly total-return index built as
    `TR[t] = TR[t−1] × (P[t] + D[t]/12) / P[t−1]` over months with both P and D, with `basis="total_return"`, and the
    same divided by CPI with `basis="real_total_return"`; `best`/`worst` are **annualised**; `share_down` filled.

- [ ] **Step 1: Write the failing tests:**
  - `test_drawdowns_one_episode`: closes 100, 110, 90, 95, 111 → one episode peak 110, low 90, depth −0.181818,
    recovery on the 111 close, days_to_recover 2.
  - `test_drawdowns_shallow_left_out`: a 5% dip makes no episode.
  - `test_ongoing_drawdown_excluded_from_odds` (Review Focus 2): one finished −25% and one ongoing −22% → odds from −0.10
    to −0.20 `reached 1, went_on 1`; `drawdowns` still lists the ongoing one with `recovery_date None`.
  - `test_forward_greedy_independent`: 600 rising sessions, horizon 252 → `n_windows 348`, `n_independent 2`.
  - `test_record_days_strict`: an equal close is not a record.
  - `test_holding_total_return_index`: P flat at 100 and D = 12 a year → 1-year nominal total return 0.126825 (1.01^12 − 1);
    with CPI rising 2% over that year the real one is 0.104731.
  - `test_holding_skips_months_without_dividend` (Review Focus 3).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: derive drawdowns, after-record returns and holding periods`.

---

### Task 6: Derive — valuation, rates and recessions, today; rebuild in the derive step

**Files:**
- Modify: `src/financial_data_collector/derive/market_history.py`
- Modify: `src/financial_data_collector/sync.py` (`_step_derive` calls `market_history.rebuild`)
- Create: `src/financial_data_collector/seeds/drawdown_names.csv`, `src/financial_data_collector/seeds/fed_turns.csv`
  (headers only in this task; rows in Task 7)
- Test: `tests/test_market_history_derive.py`

**Interfaces:**
- Produces:
  - `cape_fifths(shiller) -> list[tuple]`: months with a CAPE and 120 months of real total return after them; fifth
    boundaries are the 20/40/60/80th percentiles of those months' CAPE; per fifth: `cape_low, cape_high, n_windows,
    n_independent` (greedy, 120 months, within the fifth), `n_up`, median/best/worst of the **annualised 10-year real
    total return**.
  - `cape_fifth_of(value: float, fifths: list[tuple]) -> int` (above the top boundary = 5, below the bottom = 1).
  - `rate_events(closes, macro: dict[str, list[tuple[str, float]]], turns: list[dict]) -> tuple[list[tuple], list[tuple]]`
    → (`history_events_raw` rows, `history_stats_raw` rows). Definitions (stated in the plan, shown on the tab's
    caption, his to overturn):
    - **Fed turns** come only from `seeds/fed_turns.csv` (`date, kind, source`, kind `first_cut` | `first_hike`; a first
      cut is a cut after at least two hikes with no cut between, and the reverse). Events: `ret_3m/6m/12m` from the close
      on or before the date; stats slices `first_cut`, `first_hike`, horizons `3M`/`6M`/`12M`, `tab="rates"`.
    - **Inversions**: monthly `GS10 − TB3MS < 0`; an episode starts on the first inverted month after at least 12
      months not inverted. Event `kind="inversion"`: `months_to_recession` = months to the first `USREC` start within
      36 months (None if none), `ret_to_recession` = S&P from the inversion month's last close to the recession start
      month's last close.
    - **Recessions**: each `USREC` run of 1s starting 1950 or later; `peak_date` = highest close from 12 months before
      its start month to the end of its start month (R29); `low_date` = lowest close from that peak to 12 months after its end; `depth`;
      `low_before_end` = 1 when the low is on or before the end month's last day.
  - `today_row(closes, shiller, macro, fifths, turns_and_moves) -> tuple`: the `market_today_raw` row for `^GSPC` at the
    newest close: `cycle_year` of `as_of`'s year, `vote_date` = this cycle year's November vote when it is an even
    year (else the last one), `days_from_vote` = calendar days `as_of − vote_date` (negative before it), the 52-week
    high/low over the last 252 sessions, `last_record_date` and `days_since_record` (sessions), CAPE of the newest
    Shiller month with one and its fifth, `curve` = newest `T10Y3M` value and date, `fed_last_move` = `"cut"` /
    `"hike"` from the newest change in `DFEDTARU` (the existing series), with its date and the current `DFEDTARL` /
    `DFEDTARU`.
  - `rebuild(store) -> dict[str, int]`: reads the sources, builds every table, `store.replace_market_history(...)`,
    returns counts `{"history stats": n, ...}`; with no S&P closes it replaces nothing and returns `{}`; drawdown names
    are joined from `seeds/drawdown_names.csv` (`peak_month, name, source`) by the episode's peak month.
- Modify `_step_derive`: after the speculation names, `progress("market history")`, `counts.update(market_history.rebuild(store))`
  inside `try/except Exception` that adds `"market history failed: …"` to the message and keeps the old rows.

- [ ] **Step 1: Write the failing tests:**
  - `test_cape_fifths_boundaries`: 600 synthetic months with CAPE 1..600 → five fifths of 96 windows each over the 480
    months that have 120 after them; `cape_fifth_of(10_000, fifths) == 5`.
  - `test_inversion_episode_merge`: inverted months 2006-08..2007-05, then 2007-08 → one episode starting 2006-08.
  - `test_recession_low_before_end`.
  - `test_today_row_vote_days`: as_of 2026-11-23 → `cycle_year "midterm"`, `vote_date "2026-11-03"`, `days_from_vote 20`.
  - `test_market_rebuild_idempotent` (Review Focus 5): run `rebuild` twice on a filled temp store; the second run's
    `conn.total_changes` delta is 0.
  - `test_derive_step_survives_market_failure`: `rebuild` raising leaves `_step_derive` status `ok` with the failure in the message.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the whole suite — PASS.
- [ ] **Step 5: Commit** `feat: derive valuation, rates, recessions and today; rebuilt in derive`.

---

### Task 7: Seeds, a live run, the docs

**Files:**
- Modify: `seeds/drawdown_names.csv`, `seeds/fed_turns.csv`
- Modify: `AGENTS.md` (a "Market history" section: tables, views, definitions, the inbox drop), `CHANGELOG.md`,
  `README.md` (the views list, if it has one)
- Test: `tests/test_market_history_seeds.py`

- [ ] **Step 1: Run the feed live once** from the worktree against a **copy** of the warehouse, never the live file:
  copy `data/warehouse.db` and `config.toml` into `%TEMP%\fdc-mh\`, set that copy's `[paths] db` to the copied
  database, and run `PYTHONPATH=src .venv\Scripts\python -m financial_data_collector --root %TEMP%\fdc-mh sync --only market,derive`.
  Never copy `.env`: if the loader reads the FRED key only from the root's `.env`, set `FRED_API_KEY` in the
  process environment for this one run. Then list the computed drawdowns' peak months with `fdc query` on the copy.
- [ ] **Step 2: Check the computed figures against published ones** before trusting the code: the 2007 peak → 2009 low
  depth is −56.8% (price, closing), 2020 −33.9%, 2022 −25.4%, 1987 −33.5%. A difference beyond 0.1 point is a bug to
  find, not a seed to bend.
- [ ] **Step 3: Write the seeds.** `drawdown_names.csv`: one row per 20%+ episode and each widely named 10–20% one, a
  plain name ("2008 financial crisis", "2020 pandemic") and a source address (a Federal Reserve History page, an NBER
  page, or a major outlet). `fed_turns.csv`: every first cut and first hike back as far as the Fed's own published
  target changes date them, each with its source (FOMC statements from 1994; the Fed's dated target history before),
  by the definition in Task 6. Dispatch the `filings-analyst`-style check from the investing repo or verify each row
  yourself against its source; an unverifiable row is left out.
- [ ] **Step 4: Write `test_market_history_seeds.py`**: both files parse, every row has a non-empty `source` starting
  `https://`, dates are ISO, kinds are known, and no two rows share a key.
- [ ] **Step 5: Run** the whole suite — PASS. Update AGENTS.md (the definitions from Tasks 4–6 verbatim, the inbox drop:
  "Shiller's `ie_data.xls` dropped into `inbox/` is read by the market step and moved to `inbox/processed`") and
  CHANGELOG.md.
- [ ] **Step 6: Commit** `feat: market history seeds and docs`. Do not merge: merging and the first live sync are the
  owner's yes (the warehouse's autonomy rule: say it once up front when asking).

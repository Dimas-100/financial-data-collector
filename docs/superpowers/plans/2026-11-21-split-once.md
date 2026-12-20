# A split applied once — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every figure built from `prices` closes treats a split once. Today a yfinance row fetched after a split already
carries the split in its `close`, and `derive/adjust.py` (and every other close rebaser) divides it by the split factor
again, so XLK, XLY, XLU, XLE and XLB (2.0 on 2025-12-05) and SNDK (8.0 on 2026-11-20) read absurd returns (XLK +113%
over a year; SNDK +572% in a day; SNDK's `low_52w` 11.80).

**Architecture:** Restore the invariant every derive module already assumes — a stored close is the **traded** close of
its day (Tiingo's semantics) — at read time, in one pure function, applied wherever `prices` closes enter `derive/` or
`export/`. No stored row is rewritten; nothing else changes its arithmetic.

**Tech Stack:** Python 3.13, SQLite, pytest.

**Spec:** the whole-branch review of `feat/stocks-levels` (finding 2: "yfinance splits are adjusted twice"); the claude-os
redesign (its stage 3 shows `relative_moves` and the averages) needs it before those figures are shown.

## Global Constraints

- This worktree, branch `fix/split-once`. Tests: `PYTHONPATH=src <repo>/.venv/Scripts/python.exe -m pytest -q`.
- PUBLIC repo: synthetic fixtures only; `tests/test_privacy.py` must pass. Only `store.py`, `migrate.py`, `readonly.py`
  execute SQL. `check/` imports nothing from `derive/`.
- yfinance semantics (the cause): `history(auto_adjust=False)` returns closes split-adjusted **as of the fetch**, not
  dividend-adjusted; Tiingo's `close` is the traded close. Rows keep `source` and `fetched_at` (ISO, UTC).
- AGENTS.md (the `prices` entry and the derive notes) and CHANGELOG `## Unreleased` get a line.

## Review Focus

1. A yfinance row fetched **before** a split (incremental fetch) is a traded close and must not be multiplied.
2. A symbol whose history mixes Tiingo and yfinance rows across a split.
3. Two splits after one row (product of both factors when both postdate the row and its fetch is after both).
4. A split dated today with the row fetched the same day after the split (`fetched_at[:10] >= split date` counts as after).
5. Valuation (`derive/valuation.py`): per-share history must stay consistent once closes are traded closes (check the
   EPS rebasing it does against the restored closes for a split name).

---

### Task 1: Traded closes everywhere closes are read

**Files:** Modify `src/financial_data_collector/derive/adjust.py` (new `traded_closes`), every place `prices` closes
enter derive/export (`derive/engine.py` per-symbol bars and the benchmarks; `derive/checkpoints.py`;
`derive/valuation.py`; `export/cockpit.py`; any other `store.final_bars` / `store.prices_series` consumer —
`git grep -n "final_bars\|prices_series"`), `store.py` only if a reader must also return `source` and `fetched_at`,
AGENTS.md, CHANGELOG. Create `tests/test_split_once.py`.

**Interfaces:**
- `adjust.traded_closes(bars: list[tuple]) -> list[tuple]`: `bars` ascending, each
  `(date, close, dividend, split_factor, source, fetched_at, *rest)`; returns new tuples with the same shape where, for
  a bar whose `source == "yfinance"`, `close` is multiplied by the product of every later split factor (a bar `k` with
  `date_k > date_j`, `split_factor` not 0/1/None) whose date is on or before the bar's fetch day
  (`fetched_at[:10] >= date_k`). Every other bar is returned unchanged. A missing `fetched_at` is treated as fetched
  before every split (unchanged). Pure, no SQL.
- Apply it once per symbol at each entry (engine: right after `store.final_bars(sym)` and for each benchmark's bars;
  the other readers likewise), so `adjusted_closes`, `range52`, `reactions`, `shape`, `averages`, `relative` and
  valuation all see traded closes. Readers that today pass 4-tuples get the two extra columns from the store.

- [ ] **Step 1: Failing tests** — `tests/test_split_once.py`: (a) XLK-like: 10 yfinance bars, continuous closes
  ~145–147, split 2.0 on day 6, every row `fetched_at` after day 6 → `traded_closes` doubles days 1–5 and
  `adjusted_closes(traded)` is continuous (no 50% step) — and equals the input closes; (b) the same rows with
  `fetched_at` before day 6 (incremental) → unchanged; (c) Tiingo raw closes with a real 2:1 jump → unchanged and
  `adjusted_closes` halves days 1–5 as today; (d) two splits after one row; (e) a split dated the fetch day; (f) an
  engine run on a synthetic SNDK-like symbol (yfinance, split 8.0 on its newest day, earlier rows fetched after it)
  gives `relative_moves` 1D `ret` within a few percent (not +572%) and `price_range_52w`'s low on the split-adjusted
  scale; (g) a valuation fixture for a split name gives the same P/E before and after its split as with Tiingo rows.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite → pass.
- [ ] **Step 5: Commit** `prices: a split counted once — yfinance closes fetched after a split are read back on their traded basis`

### Task 2: Land it (the controller)

- [ ] Review, merge into main locally (no push), run `fdc sync --only engine`, and check XLK's 1Y `relative_moves`
  `sector_ret` and SNDK's `price_range_52w` low and 1D `ret` read sane on the live warehouse.

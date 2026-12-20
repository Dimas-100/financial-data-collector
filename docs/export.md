# Exports: investing's feed files and the workbooks

Read this before changing what `export` writes for investing, or a workbook's sheets. Paths are under
`src/financial_data_collector/`.

## Investing's feed files

**Investing reads the export.** `export` writes investing's `data/prices.json`, `dividends.json` and
`fundamentals.json` in investing's shapes (`export/cockpit.py` keeps the name of investing's retired cockpit);
investing's skills read them, so never change a shape without changing its readers there first.

- `export/cockpit.py`: prices.json / dividends.json / fundamentals.json for the investing repo's `data/` (named for
  its retired cockpit)

## A workbook is a view

**A workbook is a view.** `export/workbook.py` writes one `<SYMBOL>.xlsx` per name to `[workbook] dir` (outside
every repo) in the sync's last step, whole or not at all (a temporary file, then one replace), and nothing ever
reads one back.

- Before the owner's journal call on a name it holds nothing of a thesis, a brief, a red-team report or a suggested
  score (decision D8; `workbook.shown_from` is the one gate, by the rule in `derive/his_call.py`, which the
  published ledger asks too, and the module reads none of those files); it never holds his reason or his two scores,
  an account's name or number, or a transaction's description; only the account named `brokerage` in
  `[allocation.accounts]` is read, and his share count and cost are on the Events and My record sheets only.
- It says no stage: where a name stands is Claude OS's to work out, and a second copy of those rules here would part
  from them.
- A name that cannot be built or written, whatever the fault, is one note of the step's message, never a failed
  sync; a ticker spelled like a Windows device name (`xlsx.device_name`: CON, PRN, AUX, NUL, COM1-9, LPT1-9) gets no
  file and one note.
- `export/xlsx.py` is the writer: the standard library only (zipfile + XML text); add no spreadsheet dependency.

### `export/xlsx.py`

a small .xlsx writer on the standard library (zipfile + XML text; no dependency):
`Sheet(name, header, rows, formats, formulas, widths)`, `write(path, sheets)` (built in memory, written as
`<name>.tmp` beside the target, one `os.replace`; a refused replace raises the OSError, leaves the old file whole
and removes the temporary one), `to_bytes` (the same sheets give the same bytes: fixed zip times),
`ref(row, column)` (a data cell's address, for a formula), `column_letter`. Every sheet: one bold frozen header row
with a filter, fitted column widths, numbers as numbers in the column's format (`FORMATS`: general, integer, number,
percent, date), dates as dates, text as shared strings (a text is never a formula, whatever it begins with),
formulas only from `Sheet.formulas` with the value from `rows` kept beside them, `fullCalcOnLoad` so Excel works
them out. No colour and no fill. ValueError for a sheet Excel would refuse, and for a file name Windows keeps for a
device (`device_name(name)`: CON, PRN, AUX, NUL, COM1-9, LPT1-9, whatever the extension), on every system and before
anything is written

### `export/workbook.py`

one Excel workbook per name, written by the sync's last step:

- `names(store, cfg)` (every name at the primer stage or later: a primer at stage `primed`, a ledger
  `tracking/<T>/metrics.json` that is a JSON object in a folder a ticker names, a call of his in the journal, a
  place in his plan (`Context.planned`), or a position in the `brokerage` account, its money market fund left out; a
  symbol that is not a plain ticker is passed over)
- `build(store, cfg, symbol, today, context=None)` (the nine sheets of `SHEETS`, in order: Summary, Statements Q,
  Statements FY, Figures, Guidance, Market, Events, News, My record; pure sheet builders `summary_sheet`,
  `statements_sheet`, `figures_sheet`, `guidance_sheet`, `market_sheet`, `events_sheet`, `news_sheet`,
  `record_sheet`)
- `run(store, cfg, *, now)` -> `WorkbookReport(written, left, notes, skipped)` (the context read once; a name whose
  build or write fails in ANY way is one note, the symbol and the error's kind, and the others go on; a ticker that
  is a Windows device name, `xlsx.device_name`, is one note, `<symbol>: a Windows device name, no file is written`,
  and nothing is built or written for it)
- `message` (the step's words).
- `read_context` reads what every name needs (the journal and the plan through `his_call.read_gate`, the status and
  primer files through `checkpoints.status_files`, the ledgers through `figures.folders`, the brokerage's held
  symbols).
- `shown_from` is decision D8 (`his_call.shown_from`, the one rule, which `figures.run` asks too): his first journal
  call's date; "" (from the start) for a name of his plan with no journal line (a gated brokerage entry now, in
  `checkpoint_start_raw.entries`, or at an `enrolled` / `rescore` checkpoint); None while his call is owed, and then
  Figures is the primer's checked block only (`research/primers/<T>.data.json`: revenue lines, measures, peers; its
  guidance on the Guidance sheet), My record is one line saying why it is empty, no checkpoint shows its tracked
  figures and no review shows its verdict; after it the ledger replaces the block on Figures, and a checkpoint or
  review dated before the call still shows neither. A name merely held (bought outside the system) is not past its
  call.
- NO STAGE is written anywhere: the lifecycle's stages are Claude OS's rules, and Summary holds only the day, the
  newest close, its range, the band and the tracked figures.
- Figures' `List` column (`list_mark`) says `proposed` on every row of a ledger whose metric list the owner has not
  confirmed and `archived` on an archived one's (blank for a confirmed, active list and for the primer's block).
- Statements: the newest 12 quarters and 5 years of `statement_lines` that have a flow line, oldest first, with
  operating margin, free cash flow margin and year-over-year growth of revenue and operating income as Excel
  formulas over the value cells (growth only where the year-earlier period is on the sheet: the same fiscal quarter
  of the year before, else a period ending a year earlier give or take `figures.YEAR_AGO_DAYS`; a growth formula
  names another row's cell, so sorting the sheet breaks it).
- Market: a row a month at the month's last unheld final close as traded, the 52-week range of that day,
  `P/E (close day)` (that close's own `valuation_daily` P/E, a held one blank: the full history) and, from ONE
  `band_history` row (the newest of that month on or before the close, named in `Band as of`), `Band` and
  `P/E percentile (as recorded)` (the row's `measures.pe.percentile_5y`; both blank before the record began, never
  worked out). The two P/E columns are named apart because they are two sources: the percentile is of the P/E the
  record saw on its own day.
- `range_on` gives a day's 52-week range as the newest `price_range_52w` row on or before it, with that row's day:
  the engine builds a day's range, so a close newer than its last run (the engine skipped) shows the range before
  it: on Summary under that range's own day (the row's date), on Market in the month's row, which is dated by its
  close and names no day for the range.
- Events: `checkpoints`, `earnings_reactions`, the `primary` rows of `news_log` (`filing` an 8-K, `release` the
  company's own release), the brokerage's buys and sells.
- My record: each journal call (date, add or pass, band, close), each brokerage buy and sell (shares, price, amount
  as a positive number), each `review_done` of the status file on or after his call with the file's verdict word on
  the newest one only (the file keeps one; a word outside `VERDICTS` is dropped).
- SQL lives in `Store.workbook_*` (reads only).
- Nothing here deletes a workbook: a name no longer listed keeps its last file

### Config

- `[workbook]` in config.toml (`config.WorkbookSettings`): `enabled` (true by default) and `dir`, the folder the
  workbooks are written to (a relative one resolves against the config's folder; `~` and a variable in it are read).
  With no `dir`, `load_config` gives `config.default_workbook_dir()`: `financial-data-collector/workbooks` under
  `%LOCALAPPDATA%`, else `$XDG_DATA_HOME`, else `~/.local/share`. A `Config` built by hand has `dir` None and writes
  nothing. Anything else in the table, an `enabled` that is not a boolean or a `dir` that is not a non-empty string
  is a ConfigError. `tests/conftest.py` moves the default under pytest's temporary directory for every test, so no
  test writes into this computer's own data folder

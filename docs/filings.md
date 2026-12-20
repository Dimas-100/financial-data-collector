# SEC filings and a company's own reports

Read this before changing the `filings` or `reports` step, adding a company whose figures come from its own reports,
or reading `filing_documents`. Paths are under `src/financial_data_collector/`.

## `collectors/filings.py`

the filings feed (the `filings` step, after `sec`: it needs the CIKs):
`collect_filings(store, names, folder, *, fetch, sleep, user_agent, today, now, max_downloads=250)` lists, for each
tracked (symbol, CIK) whose `asset_type` is `stock` or `foreign_filer` (`TRACKED_TYPES`), SEC's
`submissions/CIK<10>.json` (`filings.recent`, and the older pages `filings.files` names, newest first, until one
reaches the window) and keeps the filings of `FORMS` (10-K, 10-Q, 20-F, 40-F and their amendments, and 6-K when its
primary document is HTML) dated within `WINDOW_DAYS` (1,100) days, plus (migration 0051, kind `earnings_release`)
each 8-K / 8-K/A whose `items` include 2.02 within `RELEASE_WINDOW_DAYS` (400), whose row's `url` is the filing's
index page (`INDEX_URL`) and whose saved file is the exhibit the index names (`exhibit_of`: the document of Type
EX-99.1, else the first EX-99.*, HTML only; none = `not_html`; two requests with a pause between), and (kind
`proxy`) each DEF 14A within `PROXY_WINDOW_DAYS` (800); a CIK shared by two symbols is asked once.

- New rows go into `filing_documents_raw` (`Store.upsert_filing_docs`; a later listing changes no listed row), then
  up to `max_downloads` primary documents still missing are downloaded, each name's newest periodic report first
  (`Store.filing_docs_to_fetch`: rank 1 of every name, then rank 2, and so on, every 6-K after every periodic
  report), ONCE per accession ever (a filing never changes): saved as `<CIK10>-<accession>-<primary document>`
  (`file_name`: only `[A-Za-z0-9._-]` survive in the document part) under a `.part` name (with the process id in it)
  and renamed, so a reader never sees half a file; a 404 or 410 is `gone`, a document over `MAX_BYTES` (25 MB) is
  `too_large`, both never asked again by the sync (`fdc filing <SYM> <ACC>` asks again, and fetches a saved file
  again when it is gone from disk); any other failure is a line in `FilingsResult.problems` and is tried again next
  run.
- `OUTAGE_AFTER` (3) requests in a row that SEC never answered (status 0) or answered 5xx end the run (listing or
  downloading), with one line `SEC not answering; stopped after N companies` (or `documents`).
- Disk: about 2-3 GB for the first ~950 10-K / 10-Q documents, growing about 0.8 GB a year; nothing is pruned.
- `PAUSE_SECONDS` (1.0) between requests to SEC; the User-Agent is `cfg.sec_user_agent` and every message passes
  `redact`. One company's or document's failure stops nothing.
- `sync._step_filings`: rows = new filings listed + documents fetched, message
  `N new filings listed, M documents fetched` (+ `; problems: ...`, the first 8 lines and `+N more`: status
  `warning`, or `error` when SEC answered nothing at all, no list read and no document saved); skipped (and so left
  out of `SyncReport.exit_code`, as `earnings`) when `[filings] enabled = false` (`filings off`), when no tracked
  stock or foreign filer has a CIK yet, and with no `SEC_USER_AGENT` (a ConfigError); a second run asks SEC for the
  lists only; `STALE_HOURS["filings"]` is 36

## `fdc filing`

- `fdc filing AMZN`: list AMZN's SEC filings and download up to 6 of its newest missing documents now (waits for a
  running sync; step `filing` in sync_runs; exit 1 on a problem)
- `fdc filing AMZN 0001018724-26-000040`: download that one filing (it must be one of AMZN's; exit 0 when it has a
  stored file, whatever went wrong listing the rest, which is then a note on the line; the symbol may be written
  BRK-B); a symbol with no CIK on record is looked up on SEC's ticker list first

## `collectors/reports.py`

figures from a company's own reports, for the ones SEC's company-facts API leaves short (the `reports` step, after
`market`, before `sec`):

- `REPORTERS` names one reader per CIK, each written to one company's layout:
  - Berkshire (the cover page's tagged share count per class, in Class B shares)
  - AstraZeneca (the condensed statements of its results 6-Ks, dollars)
  - ASML (its US GAAP statements, a 6-K attachment, euros)
  - NVIDIA (the capex line of its 10-Ks' statements of cash flows, which its 10-Ks of fiscal 2013 to 2021 tagged
    with a concept of its own and companyfacts leaves out: each column dated by the 52/53-week year end it states,
    the last Sunday of January, its start the day after the last Sunday of the January before
    (`year_ending_in_january`), fp `FY` given by the reader through `Figure.fp`, fy the year it ends in; a column
    whose date is no such Sunday is left out)
  - TSMC (`_tsmc`: the consolidated statements under Taiwan-IFRSs of its reviewed quarterly and audited annual
    reports, the 6-K attachment its filing index types EX-99.1 (`Reporter.exhibit_99`, through `filings.exhibit_of`:
    the attachments' names change from year to year; a filing with no EX-99 is read as giving nothing), in thousands
    of NT dollars: the quarter and the year to date of the income lines, the year to date of the cash flows, the
    balance sheet's first column, the diluted share count of its earnings note; its 6-Ks are `tsm-fsx<date>x6k.htm`
    since May 2023 and before that every 6-K of February, May, August and November named `tsm-6k_<date>.htm`
    (`_tsmc_wanted`); its 20-F for 2025 uses the 2025 IFRS taxonomy, which companyfacts had not taken in by
    2026-12-12, and companyfacts has no quarter of it after 2021, so its own reports are the one source, and no
    `ifrs-full` concept is mapped).
- `collect_reports` lists SEC's submissions (`recent`, then the older pages `filings.files` names, newest first,
  until one reaches back to the window's first day: a company that files often has its older reports there), reads
  each report of the last seven years ONCE (`report_documents`, by `READER`: raise it when a reader changes and
  every report is read again), keeps the figures (`report_facts`), and says what it could not read (`NotRead`:
  nothing partial is kept; an outage is asked again).
- `sync._step_reports` also keeps the rates of `currency.RATES` (FRED `DEXUSEU` for the euro, `DEXTAUS` for the NT
  dollar) and makes a covered `foreign_filer` a `stock` once it has figures, `[classify]` standing; `sec_facts`
  never types it back.
- `derive/currency.py` turns euros and NT dollars to dollars on the way into the line items: a flow at its days'
  average rate, a balance at its last day's, left out without rates; FRED quotes the NT dollar per US dollar
  (`PER_DOLLAR`), the inverse of the euro, so `to_dollars` turns such a series over day by day (`dollars_per_unit`)
  before it is used.
- A depositary share's price is set against the ordinary shares it stands for by `derive/valuation.py`
  `DEPOSITARY_SHARES` (by CIK, ordinary shares per ADS: TSMC 5, its 20-F), applied as a `[share_classes]` entry
  would be (a configured entry for the symbol wins); `company_lines` keeps the count as filed, in ordinary shares.
- The facts' taxonomy is `report`, `concept_map` priority 9, so a figure SEC tags always wins.
- Adding a company = a reader and a line in `REPORTERS`

## Tables, views and config

- `filing_documents` (view over `filing_documents_raw`, a RECORD, migration 0050; written by the `filings` step):
  one row per (symbol, accession) for each SEC filing of a tracked stock or foreign filer that the step keeps (by
  `kind`, below): symbol, cik (10 digits), accession (`0000320193-26-000010`), form
  (`10-K|10-K/A|10-Q|10-Q/A|20-F|20-F/A|40-F|40-F/A|6-K` on a `report`, `8-K|8-K/A` on an `earnings_release`,
  `DEF 14A` on a `proxy`), period_end (ISO date or NULL), filed (ISO date), primary_doc (the document's file name),
  url (its address on sec.gov), path (the absolute path of the saved file, NULL until fetched), bytes (NULL until
  fetched), fetched_at (UTC, NULL until fetched), problem (NULL, `too_large`, `not_html` or `gone`: a row with a
  problem is not fetched again by the sync; `fdc filing <SYM> <ACC>` asks again), kind (migration 0051: `report` for
  the periodic reports filed within 1,100 days, `earnings_release` for an 8-K / 8-K/A with item 2.02 filed within
  400 days, whose url is the filing index and whose saved file is its exhibit 99, `proxy` for a DEF 14A filed within
  800 days). A filing listed under two symbols (GOOG and GOOGL) is one row each with the same accession and one
  file. Newest `filed` first is the reader's sort, not the view's. Claude OS's research room reads it by column
  name: keep the names; the view's columns are only ever added to. Data only: the documents are saved as filed,
  nothing is summarised
- `report_facts` (migration 0055; the `reports` step): cik, concept (a line item's own name), unit (`USD`, `EUR`,
  `shares`), period_start, period_end, value, fy, fp, form, filed, accn: one row per figure read from a company's
  own report, in that report's currency
- `report_documents`: cik, accession, form, filed, document, facts, problem, reader, read_at: the reports read.
  `Store.facts_for` hands them to `statements.rebuild` beside `sec_facts`
- `[filings]` in config.toml (`config.FilingsSettings`): `enabled` (true by default) and `dir`, the folder the
  filing documents are saved to (a relative one resolves against the config's folder; `~` and a variable in it are
  read). With no `dir`, `load_config` gives `config.default_filings_dir()`: `financial-data-collector/filings` under
  `%LOCALAPPDATA%`, else `$XDG_DATA_HOME`, else `~/.local/share`, outside every repo (the documents are large). A
  `Config` built by hand has `dir` None and the step does nothing. Anything else in the table, an `enabled` that is
  not true or false or a `dir` that is not a folder is a ConfigError. Claude OS reads the files by the absolute
  `path` the `filing_documents` view gives

# The sync run

Read this before changing a step, its message, its status or its order, the inbox, the heartbeat or the console.
Paths are under `src/financial_data_collector/`.

## `sync.py`

Runs steps connections -> ingest -> prices -> macro -> market -> reports -> sec -> filings -> funds -> earnings ->
derive -> export -> bars -> check -> engine -> workbook, logs sync_runs (with origin), keeps the heartbeat

- the `market` step (`_step_market`) stores the long market record in three parts, each on its own
- the `derive` step ends with `derive.market_history.rebuild` (see "Market history",
  [market-history.md](market-history.md))
- the engine step runs `engine.run`, then its records, `_records`, under the same gate: `outcomes.run`, fragment
  `; picks: S of N scored, P problems` or `; picks: <why skipped>`
  - then `scoreboard.run`, fragment `; scoreboard: D days, L lines` (plus `, go_live moved since its first build`
    when the configured go_live is not the recorded first one) or `; scoreboard: <why skipped>`
  - then `figures.run` (handed the step's clock: only a name past his call on its New York day is read), fragment
    `; figures: R rows, W watch, P problems` (P = symbols whose ledger folder could not be read: a problem row,
    never a failure; `, C peer comparison` is added only when C rows of `peer_comparison` were published;
    `, N before his call` is added only when N symbols have a folder that was not read because his call on them is
    owed) or `; figures: no tracking folder`
  - then `news_log.run` (a record: it only adds rows, each stamped with the step's clock), fragment
    `; news log: N new`
  - one that raises is named there as `; picks: <Error>: <message>` / `; scoreboard: <Error>: <message>` /
    `; figures: <Error>: <message>` / `; news log: <Error>: <message>`, never stops the others, and makes the step
    `error`, with its traceback's tail, after the split has run as usual
- the re-check of the `scores` check alone, then `split.run` (only when the engine was not skipped and that re-check
  had no errors; else `; split: score re-check failed`, nothing written)
- then the band record (`band_history.run`, only once `split.run` has RETURNED, a skipped split included, because
  its `publish` rebuilt the band tables first; never after a split that raised, which cannot say the band tables are
  this run's (the step then says `; band record: not recorded (split failed)`), and never on the two returns before
  the split, where no band table was rebuilt (nothing is said of the record there); it is handed `cfg.engine`, whose
  three thresholds each row stores; fragment `; band record: A new of S`, with `, L left out` added only when L band
  rows with a date had no score rows on it, or `; band record: <Error>: <message>` when it raises, which makes the
  step `error` with its traceback's tail and never stops the split check)
- then the `split` check alone on what the split wrote (even when `split.run` raised: the step is then `error`, its
  message `; split: <Error>: <message>; band record: not recorded (split failed); split checks: ...` and the
  traceback's tail)
- then the checkpoints (`checkpoints.run`, in `done`, so last on every path where the engine was not skipped, the
  score re-check's early return and a skipped or failed split included: a checkpoint keeps the band record's row for
  its close's day, and the first engine step to score a day is the one that records it, so a checkpoint written
  earlier in the step would keep no band for good; fragment `; checkpoints: N new`, the last of the message, with
  `, W waiting on a ledger` added only when W events were left for a later run because their name's ledger could not
  be read, or `; checkpoints: <Error>: <message>` when it raises, which makes the step `error` with its traceback's
  tail and undoes nothing before it)
- its message reads `<engine counts>; picks: ...; scoreboard: ...; figures: ...; news log: N new; checks: ...;
  split: N new, N replaced, N spent (notes: <the run's notes>); band record: A new of S[, L left out]; split checks:
  H holds, W warnings, E errors; checkpoints: N new` or ends
  `; split: <why skipped>; band record: A new of S[, L left out]; checkpoints: N new` or
  `; split: score re-check failed; checkpoints: N new`
- `_universe` marks the `[scoreboard] benchmark` with the `[benchmarks]` symbols, so it is collected like one (the
  notes hold keys and counts only, on one line)
- exit codes (1 when every network step that ran failed; a skipped connections, bars, macro, market, reports,
  filings, funds or earnings step is left out)
- the last step, `workbook` (`_step_workbook`), runs `export.workbook.run` after the engine, so a workbook holds
  this sync's band day, checkpoints, 52-week ranges, earnings moves, figures and news log; it has no gate of its
  own, so when the engine was skipped or left out the workbooks are still written, from the engine's tables as they
  last stood; its message is `workbooks: N written, M left` (with the notes of the names left in brackets, at most
  five, each a symbol and a fixed reason or an error's kind, never a path or an error's text); a name left never
  changes the step's status (`ok`), the run itself raising is an `error` like any step's, and the step is `skipped`
  with `workbooks: <why>` (`disabled in config.toml`, `no folder set`, `the folder cannot be made`).
- The export step writes the cockpit's feed files only

## What a second run may change

**Idempotent steps.** Re-running `fdc sync` with nothing new must not change data rows (four exceptions, by design:
a proposal that held money back is scored again once its cash date is a week old, an open proposal stamped with
older rules than `split.RULES_VERSION`, or with none, is made again once, and an open proposal his exit decisions
have moved under is made again once per decision: it has a line to a name whose exit now stands, or it left a name
out as `exiting` whose status file now shows none standing, and the `market` step notes every read of Shiller's file
in `ingested_files` (kind `shiller`): that note is the clock of its next fetch, so once every 25 days a file
identical to the last one moves that one row's `ingested_at` and changes no month; raise `RULES_VERSION` with any
change that would split the same cash differently, and with any change to `holding_band` or the scores' band /
percentile rule: it is stamped on every `band_history_raw` row too).

- Derived tables are rebuilt from scratch by `derive` and are never a source of truth.
- Records are the exception: `check_findings` and the weekly split's `allocation_*_raw` are kept as written (a run
  only adds or closes a row), because what they were built from is not kept; so is `scoreboard_start_raw`, the
  go-live date the scoreboard was first built with (written once, never changed), and `band_history_raw`, the band
  record: one row per scored symbol per score date, written once and never updated or deleted (history starts the
  day it shipped; earlier days are never recomputed), and `news_log_raw`, the news log: one row per filing or story
  per tracked symbol, written once and never updated or deleted (a revised or pruned wire story, or a name no longer
  tracked, changes no row), and `checkpoints_raw` with `checkpoint_start_raw`, the checkpoints: one row per decision
  event of a name with what the collector showed that day, written once and never updated, deleted or recomputed
  (events dated before the day they began get none).

## Ingest: the inbox and the adapters

- `ingest.py`: inbox routing by file signature (a file named like Shiller's, `ie_data*.xls`, is left for the
  `market` step); SnapTrade folder walk; hash-based idempotency; `read_news` / `ingest_news` (the sibling news
  feed's headlines)
- `adapters/`: fidelity_positions.py, fidelity_history.py, snaptrade.py -> models.Snapshot / TransactionRow

The `ingest` step also says how old the newest Fidelity export is (`ingest.export_freshness`) and is `warning` when
it is `STALE_SESSIONS` (2) or more closes behind; a step's status may be `warning` (it ran; something it should have
got is missing).

## Heartbeat and console

- `heartbeat.py`: data/sync.heartbeat.json: the running sync's step, progress line, pid and origin; wait_for_turn()
  for a second sync
- `console/`: model.py (read-only Overview), schedule.py (Windows Task Scheduler reader), actions.py (one fdc sync
  subprocess), report.py (rich, --once), app.py (Textual screen)

**The console only reads.** `fdc console` opens the store once to apply pending migrations, as every command does;
every refresh after that is a read. The only writer it causes is the `fdc sync` subprocess it starts. Strings from
outside (a step's message, a path, a service's error) reach the screen as `Text`, never as bare strings: Textual
reads a bare string's brackets as markup.

## Store, SQL guard and MCP

- `store.py`: Store: every write
- `migrate.py`: migrations, seed, generated wide views
- `readonly.py`: SQL guard + mode=ro connection
- `mcp_server.py`: schema/query/status tools

## Tables and views

- `sync_status` / `sync_runs` (each run's `origin`: `scheduled`, `manual`, `console`; `unknown` before migration
  0008), `ingested_files`, `securities` (`benchmark` = a yardstick the config names, collected like any symbol,
  never counted as a holding, left out of the export unless held or listed; `sic` = SEC's industry code,
  `last_earnings_fetch` = the New York day the earnings step last asked, `sector` / `sector_source` = a stock's or
  foreign filer's sector and where it came from), `accounts` (with `external_key`, `origin`, `kind_confirmed`,
  `credit_limit`, `rate_pct`, `flows` for a connected account), `connections`

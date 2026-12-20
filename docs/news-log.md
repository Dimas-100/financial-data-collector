# The news log

Read this before changing which names, filings or headlines are logged, or an outlet's tier, and before reading
`news_log`. The feeds it is built from are in [collecting.md](collecting.md). Paths are under
`src/financial_data_collector/`.

## `derive/news_log.py`

the news log (`news_log_raw`, migration 0039; a RECORD, not derived):

- `tracked(store, cfg, today)`: the names logged on `today`, an ISO day, UTC; `run` passes its clock's:
  - those held in the `brokerage` account of `[allocation.accounts]`, by `Store.news_log_held`: its newest
    positions, the money market fund left out, and no other account is ever read
  - those whose `tracking/<T>/metrics.json` in the investing folder says `active`;
  - those with a research status file `research/pipeline/<T>.json` there, the file's existence being the fact,
    unless their metric list says `archived` while that status file's exit is closed or the file cannot be read
    (`_still_archived`: once he flags an archived name again its closed exit has moved to `exit_earlier`, and it is
    tracked again)
  - a file is a name's when `exits.status_symbol` says so and a ledger's folder when `symbols.ticker_stem` does (the
    one rule), so a close run's `<T>-close.json`, a lower-case stem and a stray folder are no name, and a metric
    list that is not a JSON object says nothing
  - a name the brokerage has shares of is tracked whatever its list or its exit says
  - a name he has sold out of, i.e. one the brokerage has no shares of (`Store.news_log_shares`: a position row with
    a quantity of zero is not shares) whose `exit` (`exits.read_exits`) is closed, or still stands while a brokerage
    is named, is tracked until `EXIT_DAYS` (90) days after the exit was decided whatever its list says, and not from
    that day on whatever its list or status file says (`exit_aged`: the 90 days run from the record's `decided`
    time, not from its `closed` time or the last sale, so an exit closed long after it was decided has that much
    less of a tail; a cancelled exit is no exit, one whose decided time or file did not read changes nothing, and a
    decided day too late to add 90 days to is not aged)
  - both folders are read through `[sources.investing] content_dir` with this module's own code, only `status` and
    `exit` are read, and a missing folder gives no names
- `ITEMS` (the fixed 8-K item table, 22 item numbers each with a short form of SEC's title that leaves out none of
  the events the item covers: 5.02 names departures, elections, appointments and officer pay arrangements)
- `filing_headline` (`8-K: 2.02 Results of operations; 9.01 Financial statements and exhibits`; an item not in the
  table is its number alone, no items the form alone; no seat and no other code writes a headline)
- `OUTLET_DOMAINS` (the web address of each of the ten default Tier 1 outlets)
- `RELEASE_WIRES` (`businesswire.com`, `prnewswire.com`, `globenewswire.com`, `sec.gov`: where a company's own
  release is published)
- `tier_of` (`primary` when the outlet is a `RELEASE_WIRES` address or a part of one, whatever the list says: the
  company's own words, kind still `news`; else `tier1` when the outlet is an entry of `[news] tier1` in any case, or
  one of those addresses or a part of one (`markets.ft.com`) whose outlet is listed, or a part of an entry that is
  itself an address; else `tier2`; needed because the headline feed names an outlet by its address, `reuters.com`,
  and the news wire by its supplier, `benzinga`)
- `build` (pure: (symbol, 8-K) pairs, the feed's headlines and the wire's rows -> `models.NewsLogRow`s of the
  tracked names only: the filings by symbol, filing date and accession, each `primary`, outlet `SEC`, its url built
  by `sources.filing_url`, `amended` for an 8-K/A; then the stories, a company's own releases (`primary`) before
  Tier 1 before Tier 2 and otherwise in the order given (feed, then wire), `date` the UTC day, the outlet and
  headline as stored, the url only a safe https link, one row per tracked symbol a wire story names; a story is left
  out when a row kept before it has, for the same symbol, its address or its day and ASCII-lower-cased headline,
  which is what the table's indexes compare, and a row left out lends its address to no later one)
- `run(store, cfg, *, now)` (from the engine step's `_records`: `tracked` -> `Store.news_log_sources` -> `build` ->
  `Store.add_news_log`, each new row's `first_seen` stamped `now` (UTC); no tracked name: nothing read or
  written) -> `NewsLogReport(new)`.
- Nothing updates or deletes a row; a headline changes no band, score or status

## View and config

- `news_log` (view over `news_log_raw`, a RECORD, migration 0039): the filings and headlines of the tracked names,
  one row per item and symbol: id, symbol, date (a filing's filing date; a story's UTC day), tier (`primary` an 8-K,
  or a story whose outlet is a press-release wire or SEC's site, `businesswire.com`, `prnewswire.com`,
  `globenewswire.com`, `sec.gov` or a part of one: the company's own release, kind still `news`; `tier1` a story
  whose outlet was on `[news] tier1` when the row was written; `tier2` any other), kind (`filing|news`), outlet
  (`SEC` on a filing; else as the source wrote it: the headline feed gives a web address such as `reuters.com`, the
  wire its supplier), headline (a filing's is written by code from its item numbers,
  `8-K: 2.02 Results of operations; 9.01 Financial statements and exhibits`; a story's is as stored), url (SEC's
  index page of a filing; a story's https address or ''), accession (a filing's; NULL on a story), items (a filing's
  item numbers as SEC lists them, `2.02,9.01`; '' on a story), amended (1 on an 8-K/A, which is its own row and
  never replaces the filing it amends), first_seen (UTC, when the row was written)
  - outlet_name (computed by the view, nothing stored: the outlet's name where the source wrote a web address, for
    the ten default Tier 1 outlets and the four release sources, a part of an address included, `reuters.com` ->
    `Reuters`, `www.businesswire.com` -> `Business Wire`, `sec.gov` -> `SEC`; any other outlet as stored; its CASE
    in migration 0039 repeats `OUTLET_DOMAINS` and `RELEASE_WIRES`, a test holds the two together, and changing it
    is a new migration).
  - Unique per symbol on a filing's accession, on a story's url (when it has one) and on a story's (date,
    lower(headline)): the same story from the wire and from the feed is one row, and a company with two tracked
    symbols has a filing under each.
  - Written only by the engine step's `news_log.run` (under the engine's gate, so a sync whose engine step is
    skipped logs nothing that run; the wire keeps 14 days, so a story is lost only if every engine step in that time
    is skipped); a row is never updated or deleted, whatever a source says later, and rows outlive `news_wire`'s 14
    days and a name's tracking; an untracked name has no rows; history starts the day it shipped, with what
    `current_reports`, `news_wire` and `news_headlines` held then.
  - Investing's review run and Claude OS read it, so keep the names; the view's columns are only ever added to. Data
    only: no summary, no article text, no verdict
- `[news]` in config.toml (`config.NewsSettings`): `tier1`, a list of outlet names (the default is the ten of
  `config.DEFAULT_TIER1`; an empty list is no Tier 1; an entry may be a web address); anything else in the table, or
  a `tier1` that is not a list of non-empty strings, is a ConfigError. Changing it changes no row already logged

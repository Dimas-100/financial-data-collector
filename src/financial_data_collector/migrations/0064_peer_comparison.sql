-- 0064: key metrics, the collector's side (investing design 2026-12-12, "key metrics", 6.2 and 6.3): a metric list's
-- plan (each measure's `why`, its rivals with their notes, its outside topics), a rival's figures, the comparison
-- with each rival, and the outside reports, published. The file contract is investing's scripts/ledger.py and
-- scripts/outside.py; derive/figures.py reads the same files with its own code.
--
-- All five tables are DERIVED, rebuilt by the engine step from the investing repo's tracking/<TICKER>/ folders IN THE
-- SAME TRANSACTION as company_figures_raw, falsifier_watch_raw, reason_watch_raw, watch_points_raw and
-- ledger_problems_raw (a reader never sees one table of a run beside another's of the run before), behind the same
-- gate (his own call on the name, decision D8). A row already right is not rewritten; with no tracking folder all are
-- empty. Readers use the views, by column name.
--
-- RIVAL FOLDERS. A `role: peer` folder (a rival kept only to compare against: its figures, no thesis, no watch) is
-- published -- its figures in company_figures, its metrics in ledger_metrics -- only while an ACTIVE TRACKED list
-- that is itself published names it in `peers`, whether or not the rival's name is past his call (its filed figures
-- are public facts, never his research). Published that way (its name not past his call) it publishes ONLY its
-- figures and the metric definitions that label them: no watch, no `why` or `ties`, no peers, no outside topics and
-- none of its outside.csv. A rival folder nobody names publishes nothing. A rival named by its ticker
-- may also be a name with its own tracked list (one he holds or has enrolled): that list is read as the rival. A name
-- not past his call whose list is not a rival's stays shut, and the naming list's ledger_problems row says the rival
-- could not be compared with.
--
-- ledger_metrics: one row per metric of a published list (version 1 and 2), in the list's order.
--   symbol, position (from 1), metric (its id), label, kind ('line' | 'metric' | 'guidance'), unit,
--   why     TEXT  the plan's one line on why it is tracked, verbatim; '' when it gives none (always '' on version 1)
--   ties    TEXT  the thesis items it is read for, joined by ',' ('r3,f1'); '' when none
--   retired INTEGER 1 when it is no longer collected (its rows still publish)
--   confirmed (0/1), list_status ('active' | 'archived'), role ('tracked' | 'peer'): the list's.
--
-- ledger_peers: one row per `peers` entry of a published version 2 tracked list, as written.
--   symbol, position (the entry's place in the file, from 1), peer (the rival's ticker, canonical),
--   kind TEXT 'share' | 'growth' | 'margin'; own_lines TEXT our ids joined by '+' (the `compare` ids, summed);
--   own_label TEXT their labels joined by ' + '; peer_lines TEXT the rival's ids joined by '+' (`lines`, summed);
--   note TEXT the entry's note on how far the two compare, VERBATIM; confirmed, list_status.
--
-- ledger_outside_topics: one row per `outside` topic of a published version 2 list: symbol, position, topic (its id),
--   question (verbatim), confirmed, list_status.
--
-- peer_comparison: one row per (symbol, peer, period_end, period) for each `peers` entry of an ACTIVE tracked list
-- (an archived list compares nothing). Our side is the entry's `compare` ids summed in our list; the rival's its
-- `lines` summed in the rival's list. Each side's periods are its current rows with a value in their metric's unit, of
-- ONE length (its quarters when any id has one, else months, else the length of its newest row). A period's sum needs
-- EVERY named line that period: a missing part means no value, never a partial sum. The rival's period is paired with
-- ours by the day it ends, never by its fiscal label: the rival's period of the same length ending nearest ours,
-- within 10 days (the same tolerance the ledger uses to pair a 52/53-week year with the year before; of two as near,
-- the later). A period of ours the rival has no figure for is a row with the rival's side empty; a rival's period no
-- period of ours took is a row with ours empty (period_end / period then the rival's). Every number is worked exactly
-- on the figures as written and rounded ONCE, to 6 decimal places (fx_rate to 10).
--   symbol TEXT           the naming company
--   peer TEXT             the rival's ticker
--   position INTEGER      the entry's place in `peers` (from 1), as in ledger_peers
--   kind TEXT             'share' | 'growth' | 'margin'
--   period_end TEXT       our period's end (YYYY-MM-DD), or the rival's on a row with no period of ours
--   period TEXT           our period's label (Q3 FY2026 ...), or the rival's on such a row
--   peer_period_end TEXT  the rival's paired period's end; NULL when it has none
--   peer_period TEXT      the rival's paired period's own label (its fiscal calendar); NULL when none
--   own_lines TEXT        our ids joined by '+' (brand_a+brand_b)
--   own_label TEXT        their labels joined by ' + ' (Brand A + Brand B)
--   own_value REAL        our lines summed, in our unit; NULL when a named line has no figure that period
--   own_unit TEXT         our lines' unit ('USD millions'); '' when they are not of one unit
--   peer_lines TEXT       the rival's ids joined by '+'
--   peer_label TEXT       their labels in the rival's list, joined by ' + ' (an id it does not have: the id)
--   peer_value REAL       the rival's lines summed, in ITS OWN unit; NULL as own_value
--   peer_unit TEXT        the rival's lines' unit ('DKK millions'); '' as own_unit
--   fx_series TEXT        the FRED series read to turn the rival's currency into ours, joined by ',' (DEXDNUS; two
--                         when neither currency is the dollar: theirs, then ours); NULL when none was needed (one
--                         currency) or none was tried
--   fx_rate REAL          units of OUR currency for one unit of THEIRS, the mean of the daily rates over our period
--                         (below); NULL when none was needed or none was found
--   fx_days INTEGER       the daily observations that mean was taken over (0 when none was needed)
--   peer_value_converted REAL the rival's value in our unit (currency and scale): share rows that are 'ok' only
--   share REAL            100 x own_value / (own_value + peer_value_converted), in PERCENT: the share AMONG THE NAMED
--                         COMPANIES ONLY (this one and this rival), never a market share -- word it so ("share of
--                         Brand A + Brand B and Rival's X sales"). Share rows that are 'ok' only; NULL otherwise.
--   growth_basis TEXT     'yoy' (share and growth rows: growth on the same period a year earlier, in PERCENT) or
--                         'yoy_change' (margin rows: the value less the year-earlier value, in percentage points)
--   own_growth REAL       our sum on growth_basis, in our own currency (no conversion is needed for a growth), paired
--                         with the same label a year earlier ending within 10 days of the date a year before
--   own_growth_status TEXT 'ok' | 'no_value' (no sum this period) | 'no_prior_year' (no sum a year earlier: one of
--                         the lines missing then counts) | 'prior_not_positive' (a 'yoy' base not above zero)
--   peer_growth REAL, peer_growth_status TEXT  the same for the rival, in its own currency
--   note TEXT             the entry's note, VERBATIM: how far the two compare; show it with every chart of the entry
--   status TEXT           the first that holds:
--                           'no_rival'         the rival has no published list to read (ledger_problems says why)
--                           'line_unknown'     a named id is not a metric of its list
--                           'unit_mismatch'    a side's named lines are not of one unit
--                           'not_summable'     a side names more than one percent measure
--                           'span_mismatch'    the rival's lines come by another length of period than ours (its
--                                              halves against our quarters): no period is paired, each of ours is
--                                              listed alone, and ledger_problems says so
--                           'part_missing'     either side has no value this period
--                         then, for 'share':
--                           'unit_unknown'     a unit is not money written '<CCC> [units|thousands|millions|billions]'
--                           'unknown_currency' a currency without a series in the collector's table (no conversion)
--                           'no_rate'          too few daily rates in the period: the share is NOT worked, and a
--                                              missing rate is never estimated
--                           'not_positive'     a value below zero, or nothing to share
--                           'ok'               share worked
--                         for 'growth': our growth status, then the rival's, when not 'ok'; else 'ok'
--                         for 'margin': 'ok' (both margins are there; the growth columns say the rest)
--   confirmed INTEGER, list_status TEXT  the naming list's
-- THE RATE. A rival reporting in another currency is turned into ours at the period's AVERAGE rate: the mean of the
-- daily rates over our period's N months (N = 3 for a quarter, 12 for a year), ending with period_end itself: for a
-- period_end on the last day of its month, N whole calendar months (a quarter ending 2026-06-30 reads 2026-04-01 to
-- 2026-06-30, one ending 2026-02-28 reads 2025-12-01 on); for any other (a 52/53-week calendar's), from the day after
-- the same day N months before period_end, the day clamped to that month's length (a 13-week quarter ending
-- 2026-08-01 reads 2026-05-02 to 2026-08-01), each day's rate being that
-- day's US dollars for one unit of theirs over its dollars for one unit of ours (the dollar is one). The rates are
-- FRED's daily series, fetched by the macro step into macro_observations: DEXDNUS (kroner per dollar), DEXJPUS (yen
-- per dollar), DEXSZUS (francs per dollar), DEXUSEU (dollars per euro: the OPPOSITE way), DEXUSUK (dollars per
-- pound). A rate needs at least 14 observations for each of the period's N months (42 for a quarter; FRED's rates
-- come on about 21 business days a month): fewer, and that period has no rate ('no_rate'). Growth and margin are each
-- company's own, in its own currency, and need no rate.
-- Data only: a row says figures, a share and growths; never that a rival is winning or a thesis holds.
--
-- outside_reports: one row per row of a published company's tracking/<T>/outside.csv, AS WRITTEN: outside sources'
-- reports on the list's outside topics, labelled outside, NEVER checked or corrected, never read to set a watch, a
-- band or a status, and never a fact of a thesis. A line that breaks the file's rules is left out and named in
-- ledger_problems.
--   symbol, row_id (its id in the file), topic (an outside topic's id), outlet, published (YYYY-MM-DD), claim (the
--   outlet's words), value REAL (the claim's number; NULL when it has none), unit ('' when none), address (the page),
--   opened (the day code opened the address and it opened),
--   shown INTEGER 1 when investing's page rule shows it today: published within 400 days, among the newest 3 of its
--   topic (by published day, then id).

CREATE TABLE ledger_metrics_raw (
  symbol TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  metric TEXT NOT NULL,
  label TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('line', 'metric', 'guidance')),
  unit TEXT NOT NULL DEFAULT '',
  why TEXT NOT NULL DEFAULT '',
  ties TEXT NOT NULL DEFAULT '',
  retired INTEGER NOT NULL CHECK (retired IN (0, 1)),
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  role TEXT NOT NULL CHECK (role IN ('tracked', 'peer')),
  PRIMARY KEY (symbol, position)
);

CREATE VIEW ledger_metrics AS
SELECT symbol, position, metric, label, kind, unit, why, ties, retired, confirmed, list_status, role
FROM ledger_metrics_raw;

CREATE TABLE ledger_peers_raw (
  symbol TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  peer TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('share', 'growth', 'margin')),
  own_lines TEXT NOT NULL,
  own_label TEXT NOT NULL,
  peer_lines TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  PRIMARY KEY (symbol, position)
);

CREATE VIEW ledger_peers AS
SELECT symbol, position, peer, kind, own_lines, own_label, peer_lines, note, confirmed, list_status
FROM ledger_peers_raw;

CREATE TABLE ledger_outside_topics_raw (
  symbol TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  topic TEXT NOT NULL,
  question TEXT NOT NULL,
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  PRIMARY KEY (symbol, position)
);

CREATE VIEW ledger_outside_topics AS
SELECT symbol, position, topic, question, confirmed, list_status
FROM ledger_outside_topics_raw;

CREATE TABLE peer_comparison_raw (
  symbol TEXT NOT NULL,
  peer TEXT NOT NULL,
  position INTEGER NOT NULL CHECK (position >= 1),
  kind TEXT NOT NULL CHECK (kind IN ('share', 'growth', 'margin')),
  period_end TEXT NOT NULL,
  period TEXT NOT NULL,
  peer_period_end TEXT,
  peer_period TEXT,
  own_lines TEXT NOT NULL,
  own_label TEXT NOT NULL,
  own_value REAL,
  own_unit TEXT NOT NULL DEFAULT '',
  peer_lines TEXT NOT NULL,
  peer_label TEXT NOT NULL,
  peer_value REAL,
  peer_unit TEXT NOT NULL DEFAULT '',
  fx_series TEXT,
  fx_rate REAL,
  fx_days INTEGER NOT NULL DEFAULT 0 CHECK (fx_days >= 0),
  peer_value_converted REAL,
  share REAL,
  growth_basis TEXT NOT NULL CHECK (growth_basis IN ('yoy', 'yoy_change')),
  own_growth REAL,
  own_growth_status TEXT NOT NULL CHECK (own_growth_status IN ('ok', 'no_value', 'no_prior_year',
                                                               'prior_not_positive')),
  peer_growth REAL,
  peer_growth_status TEXT NOT NULL CHECK (peer_growth_status IN ('ok', 'no_value', 'no_prior_year',
                                                                 'prior_not_positive')),
  note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('ok', 'no_rival', 'line_unknown', 'unit_mismatch', 'not_summable',
                                         'span_mismatch', 'part_missing', 'unit_unknown', 'unknown_currency', 'no_rate',
                                         'not_positive', 'no_prior_year', 'prior_not_positive')),
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  PRIMARY KEY (symbol, peer, period_end, period)
);

CREATE VIEW peer_comparison AS
SELECT symbol, peer, position, kind, period_end, period, peer_period_end, peer_period, own_lines, own_label,
       own_value, own_unit, peer_lines, peer_label, peer_value, peer_unit, fx_series, fx_rate, fx_days,
       peer_value_converted, share, growth_basis, own_growth, own_growth_status, peer_growth, peer_growth_status,
       note, status, confirmed, list_status
FROM peer_comparison_raw;

CREATE TABLE outside_reports_raw (
  symbol TEXT NOT NULL,
  row_id INTEGER NOT NULL CHECK (row_id >= 1),
  topic TEXT NOT NULL,
  outlet TEXT NOT NULL,
  published TEXT NOT NULL,
  claim TEXT NOT NULL,
  value REAL,
  unit TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL,
  opened TEXT NOT NULL,
  shown INTEGER NOT NULL CHECK (shown IN (0, 1)),
  PRIMARY KEY (symbol, row_id)
);

CREATE VIEW outside_reports AS
SELECT symbol, row_id, topic, outlet, published, claim, value, unit, address, opened, shown
FROM outside_reports_raw;

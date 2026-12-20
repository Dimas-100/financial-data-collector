-- 0063: watch points - every measured period of each falsifier watch and each "working if" bar, so a reader can chart
-- a watch over the quarters without working out any figure itself.
--
-- watch_points_raw is DERIVED, rebuilt by the engine step from the investing repo's tracking/<TICKER>/ folders in the
-- same transaction as company_figures_raw, falsifier_watch_raw, reason_watch_raw and ledger_problems_raw, behind the
-- same gate (his own call on the name, decision D8: before it, nothing of the name is here) and with the same active
-- / archived handling (an archived list's points are published, labelled by list_status, as its watch rows are; a
-- folder that cannot be read publishes no point). A row already right is not rewritten; with no tracking folder it is
-- empty. Readers use the view.
--
-- One row per period of an entry's series that can be measured on the entry's basis, for every entry of a list's
-- `watch` (kind 'falsifier', version 1 and 2 lists) and `reason_watch` (kind 'reason', version 2 lists only), over
-- ALL the series' measurable periods, not only the newest run:
--   symbol      - the ledger's symbol.
--   kind        - 'falsifier' (the entry's row is in falsifier_watch) or 'reason' (in reason_watch).
--   position    - the entry's place in its list, from 1: the same `position` as its falsifier_watch / reason_watch
--                 row, so (symbol, kind, position) names the watch row a point belongs to.
--   period_end / period - the period, as company_figures gives it (Q3 FY2026, H1 FY2026, 9M FY2026, FY2026,
--                 2026-10). The series is the one the watch row reads: the measure's current rows in its unit, of one
--                 length (quarters when it has any, else months, else its newest row's length), for a combined
--                 measure only the periods every id named has a row for; on 'qoq' quarters only.
--   value       - the period on the entry's basis: exactly the number the watch row compares, worked by the same code
--                 and rounded as it rounds it, in the threshold's unit ('level' the measure's value; 'yoy' / 'qoq'
--                 growth in PERCENT, 5.9 = 5.9%; 'yoy_change' the change on the same period a year earlier in the
--                 measure's own unit; a combined ratio's value is already a percent). Never NULL.
--   meets       - 1 when `value` meets the entry's comparison against its threshold, else 0.
--   confirmed, list_status - the metric list's, as on the watch rows.
--   follows     - 1 when the series period just before this one ends one period's length earlier (the rule the watch
--                 row's run uses: 76 to 106 days for a quarter, 20 to 40 for a month, 162 to 202 for a half, 345 to 385
--                 for a year or a cumulative period) AND has a point; else 0. The first point is 0; a missing period
--                 or one before it that could not be measured makes it 0. A chart joins two points only when the
--                 later one follows.
--   in_run      - 1 when the point is one of the periods its watch row counted: of the unbroken run of the newest
--                 `quarters` periods when the row's status is 'ok'; 0 for every point when it is not. So the in_run
--                 points are exactly the row's `counted`, and those with meets = 1 its `beyond`.
-- A period that cannot be measured has NO row: no row a year earlier ('yoy', 'yoy_change'), no quarter just before
-- or a gap before it ('qoq'), an earlier value not above zero ('yoy', 'qoq'), a combined measure missing one of its
-- ids for the period, or a ratio whose divisor is not above zero.
-- So, for a watch row whose status is 'ok', its latest_period / latest_value are the newest point's, its `counted`
-- is the number of its in_run points and its `beyond` the number of those with meets = 1. When the row is not 'ok'
-- (its newest period cannot be measured) the points stop at the newest period that could be, none is in_run, and
-- the row's status (from falsifier_watch / reason_watch) is what to read: older points are not its reading.
-- Data only: a point says a value and whether it is past the bar; it never says a falsifier fired or a reason works.

CREATE TABLE watch_points_raw (
  symbol TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('falsifier', 'reason')),
  position INTEGER NOT NULL CHECK (position >= 1),
  period_end TEXT NOT NULL,
  period TEXT NOT NULL,
  value REAL NOT NULL,
  meets INTEGER NOT NULL CHECK (meets IN (0, 1)),
  confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1)),
  list_status TEXT NOT NULL CHECK (list_status IN ('active', 'archived')),
  follows INTEGER NOT NULL CHECK (follows IN (0, 1)),
  in_run INTEGER NOT NULL CHECK (in_run IN (0, 1)),
  PRIMARY KEY (symbol, kind, position, period_end, period)
);

CREATE VIEW watch_points AS
SELECT symbol, kind, position, period_end, period, value, meets, confirmed, list_status, follows, in_run
FROM watch_points_raw;

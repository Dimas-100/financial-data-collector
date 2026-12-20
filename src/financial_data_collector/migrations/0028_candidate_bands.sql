-- 0028: candidate bands, and how many measures stood behind a band.
--
-- holding_bands_raw gains agreed (how many primary metrics' own band is the overall band) and counted (how many
-- primary metrics counted at all: `ok`, with a band). A row written before this migration has them NULL until the next
-- run rebuilds it. The view holding_bands is recreated with the two columns after the ones it had.
--
-- candidate_bands_raw is DERIVED, rebuilt from scratch by the engine step under the split's gate, every run: one row
-- per company (securities.asset_type 'stock', not parked) with at least one valuation_scores_raw row that holding_bands
-- does not cover, i.e. that no configured account holds. It carries holding_band's band and reason codes, the metrics of
-- the rows that decided it, agreed / counted, and the two quality measures (the free-cash-flow and operating margin
-- changes) when their rows are `ok`. The view blanks `band` and lists `hold_ids` exactly as holding_bands does (an open
-- hold on a deciding score row the valuation_scores view shows `held`) and adds the company's sector. Data only.

ALTER TABLE holding_bands_raw ADD COLUMN agreed INTEGER;
ALTER TABLE holding_bands_raw ADD COLUMN counted INTEGER;

DROP VIEW holding_bands;
CREATE VIEW holding_bands AS
WITH x AS (
  SELECT b.*,
         (SELECT group_concat(s.hold_ids, ',') FROM valuation_scores s
          WHERE s.symbol = b.symbol AND s.date = b.date AND s.status = 'held' AND s.hold_ids IS NOT NULL
            AND instr(',' || b.deciding || ',', ',' || s.metric || ',') > 0) AS hold_ids
  FROM holding_bands_raw b
)
SELECT x.symbol, x.date,
       CASE WHEN x.hold_ids IS NULL THEN x.band END AS band,
       x.reasons, x.sources, x.checked_at, x.hold_ids, x.agreed, x.counted
FROM x;

CREATE TABLE candidate_bands_raw (
  symbol TEXT PRIMARY KEY,
  date TEXT,                         -- the symbol's newest score date
  band TEXT NOT NULL CHECK (band IN ('cheap', 'usual', 'premium')),
  reasons TEXT NOT NULL DEFAULT '',  -- holding_band's codes, comma-joined
  deciding TEXT NOT NULL DEFAULT '', -- the metrics of the deciding score rows, comma-joined
  agreed INTEGER,
  counted INTEGER,
  fcf_margin_change REAL,            -- the quality rows' values, NULL unless the row is `ok`
  op_margin_change REAL,
  sources TEXT NOT NULL DEFAULT '[]',
  checked_at TEXT
);

CREATE VIEW candidate_bands AS
WITH x AS (
  SELECT b.*,
         (SELECT group_concat(s.hold_ids, ',') FROM valuation_scores s
          WHERE s.symbol = b.symbol AND s.date = b.date AND s.status = 'held' AND s.hold_ids IS NOT NULL
            AND instr(',' || b.deciding || ',', ',' || s.metric || ',') > 0) AS hold_ids
  FROM candidate_bands_raw b
)
SELECT x.symbol, x.date,
       CASE WHEN x.hold_ids IS NULL THEN x.band END AS band,
       x.reasons, x.agreed, x.counted, x.fcf_margin_change, x.op_margin_change,
       sec.sector, x.sources, x.checked_at, x.hold_ids
FROM x
LEFT JOIN securities sec ON sec.symbol = x.symbol;

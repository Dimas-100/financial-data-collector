-- 0055: figures read from a company's own reports (collectors/reports.py) where SEC's company-facts API has none.
--
-- Three kinds of company need it: one whose share counts are tagged per share class (company facts drop every fact
-- with a dimension), one that files its quarters as 6-K attachments with no XBRL, and one that reports under IFRS.
--
-- `report_facts`: one row per figure per filing, as the filing states it (unit is its own currency), in `sec_facts`'
-- columns: taxonomy `report`, `concept` our own line item's name (concept_map.csv maps it like any other). A filing
-- never changes, so a row is written once; only a newer reader (`report_documents.reader`) rewrites a filing's rows.
-- `Store.facts_for` gives them beside the company's SEC facts, so the statements are shaped from both.
--
-- `report_documents`: one row per filing read: which document, how many figures, and why when it gave none.

CREATE TABLE report_facts (
  cik          TEXT NOT NULL,
  concept      TEXT NOT NULL,
  unit         TEXT NOT NULL,
  period_start TEXT NOT NULL,
  period_end   TEXT NOT NULL,
  value        REAL NOT NULL,
  fy           INTEGER NOT NULL,
  fp           TEXT NOT NULL,
  form         TEXT NOT NULL,
  filed        TEXT NOT NULL,
  accn         TEXT NOT NULL,
  PRIMARY KEY (cik, accn, concept, unit, period_start, period_end)
);

CREATE TABLE report_documents (
  cik        TEXT NOT NULL,
  accession  TEXT NOT NULL,
  form       TEXT NOT NULL,
  filed      TEXT NOT NULL,
  document   TEXT NOT NULL,
  facts      INTEGER NOT NULL,
  problem    TEXT,
  reader     INTEGER NOT NULL,
  read_at    TEXT NOT NULL,
  PRIMARY KEY (cik, accession)
);

-- `forward_earnings` (0054) again, and without a company that reports in another currency: an estimates feed mixes
-- its currency with its US listing's dollars from one period to the next, so a forward P/E would divide one by the
-- other.
DROP VIEW forward_earnings;
CREATE VIEW forward_earnings AS
SELECT e.symbol, e.period, e.date AS estimate_date, e.eps_avg, e.eps_low, e.eps_high, e.analysts,
       v.date AS price_date, v.close,
       CASE WHEN e.eps_avg > 0 THEN v.close / e.eps_avg END AS forward_pe
FROM estimate_snapshots e
JOIN valuation_latest v ON v.symbol = e.symbol
WHERE e.period IN ('0y', '+1y')
  AND e.eps_avg IS NOT NULL
  AND e.date = (SELECT MAX(n.date) FROM estimate_snapshots n WHERE n.symbol = e.symbol AND n.period = e.period)
  AND v.close IS NOT NULL
  AND COALESCE(v.status_reason, '') NOT LIKE 'foreign filer%'
  AND ABS(julianday(v.date) - julianday(e.date)) <= 7
  AND NOT EXISTS (SELECT 1 FROM securities s JOIN report_facts f ON f.cik = s.cik
                  WHERE s.symbol = e.symbol AND f.unit NOT IN ('USD', 'shares'));

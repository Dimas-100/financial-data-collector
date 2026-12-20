-- 0056: company_lines, open_holds and warehouse_freshness, read-only views for a reader that wants every SEC line
-- item of a company with the filing it came from. Nothing is stored. Columns are only ever added to.
--
-- company_lines: every financial_line_items row (all line items, annual and quarter, as stored) by symbol. symbol and
-- sic come from securities: a company with two symbols (two share classes of one filer) gives EACH symbol the same
-- lines, and a symbol with no CIK has none (as in statement_lines, 0037). filed / accn are the filing in force for the
-- period (the restatement), first_filed is when the period was first public, concept is the XBRL concept read, derived
-- is is_derived (1: a quarter differenced from year-to-date or full-year facts). value is ALWAYS dollars: a figure
-- read from a company's own report is converted before line items are shaped (sync.py, currency.to_dollars: a flow at
-- its days' average rate, a balance at its last day's; FRED DEXUSEU for euros). currency is the currency the FILING
-- reported in, so it marks a converted figure: 'USD' unless the filing (cik, accn, the filing's unit, not the line's)
-- is in report_facts (0055) with a unit other than USD / shares, then that unit (e.g. 'EUR': the filing was in euros
-- and value is already converted to dollars). Cite such a figure as the filing plus that rate.
--
-- Holds blank values the way valuation_latest does (0013): a row is held when an open hold (severity 'hold', not
-- cleared) on the same symbol has field = the line item (or '*') and the row's period_end falls within the hold's
-- dates (an open-ended hold has no date_to). A held row keeps its place but its value is NULL; hold_id and
-- hold_message are the lowest-id such hold's. financial_line_items itself is never changed by a hold.
--
-- open_holds: every open hold, so a reader can say what is held back and why.
-- warehouse_freshness: one row. last_ok_sync is the finished_at of the latest sync step of any kind that ended 'ok';
-- last_ok_statements is the latest 'ok' of the `sec` step alone, the step that reads SEC's company facts and shapes
-- financial_line_items (sync.py STEPS). Each is NULL before any. A reader of company_lines dates its figures by
-- last_ok_statements: a fresh prices or news step says nothing about the statements.

CREATE VIEW company_lines AS
WITH x AS (
  SELECT s.symbol, s.sic, li.line_item, li.period_kind, li.period_end, li.fiscal_year, li.fiscal_quarter, li.value,
         li.filed, COALESCE(NULLIF(li.first_filed, ''), li.filed) AS first_filed, li.accn, li.concept,
         li.is_derived AS derived,
         COALESCE((SELECT MIN(f.unit) FROM report_facts f
                   WHERE f.cik = li.cik AND f.accn = li.accn AND f.unit NOT IN ('USD', 'shares')), 'USD') AS currency,
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN (li.line_item, '*')
            AND li.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')) AS hold_id
  FROM securities s
  JOIN financial_line_items li ON li.cik = s.cik
)
SELECT x.symbol, x.sic, x.line_item, x.period_kind, x.period_end, x.fiscal_year, x.fiscal_quarter,
       CASE WHEN x.hold_id IS NULL THEN x.value END AS value,
       x.filed, x.first_filed, x.accn, x.concept, x.derived, x.currency, x.hold_id,
       (SELECT h.message FROM check_findings h WHERE h.id = x.hold_id) AS hold_message
FROM x;

CREATE VIEW open_holds AS
SELECT symbol, field, date_from, date_to, message
FROM check_findings
WHERE severity = 'hold' AND cleared_at IS NULL;

CREATE VIEW warehouse_freshness AS
SELECT (SELECT MAX(finished_at) FROM sync_runs WHERE status = 'ok') AS last_ok_sync,
       (SELECT MAX(finished_at) FROM sync_runs WHERE status = 'ok' AND step = 'sec') AS last_ok_statements;

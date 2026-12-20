-- 0057: statement-line holds reach both statement views; open_findings; warehouse_freshness.last_full_check. Nothing
-- is stored. Every view keeps its columns in their order; columns are only ever added to.
--
-- A statement-line hold (the checker's `check/lines.py`) names a line item, or 'lines:*' for every line item of a
-- period (the `years` check: a fiscal label is per period, not per item), and always has a date_to. A row of
-- company_lines or statement_lines is held when an open hold (severity 'hold', not cleared) on the same symbol has
-- field = its line item, '*' or 'lines:*' and the row's period_end falls within the hold's dates (an open-ended hold
-- has no date_to). Annual and quarter rows alike: the dates decide. A held row keeps its place but its value is NULL;
-- hold_id and hold_message are the lowest-id such hold's. financial_line_items itself is never changed by a hold.
-- Neither 'lines:*' nor any line item name is a valuation_daily column, and neither is '*', so valuation_latest
-- (0013), valuation_scores (0019) and the engine (derive/engine.py, apply_holds over statement_holds) blank nothing
-- for them: the bands do not move. A test holds the names apart.
--
-- company_lines: as 0056, with 'lines:*' added to the fields that hold a row.
--
-- statement_lines: as 0037 (the same rows, columns and arithmetic), with the hold applied and hold_id, hold_message
-- added at the end. A computed row (fcf = ocf - capex, revenue_less_opex = revenue - operating_expenses) is held when
-- EITHER part is: a hold on either line item, '*' or 'lines:*' covering the period end (both parts share it). Its
-- hold_id is the lowest of those holds' ids. business_periods (0045) reads statement_lines, so it reads a held line
-- as missing too.
--
-- open_findings: every uncleared finding of the checker, holds, warnings and notes alike (open_holds, 0056, keeps the
-- holds alone).
--
-- warehouse_freshness: as 0056, plus last_full_check, the newest check_runs.finished_at of a run that ran more checks
-- than the engine step's own re-check (models.ENGINE_CHECK_NAMES, 2: `scores` and `split`) or that had an error:
-- Store.check_last_run's rule, so `fdc sync --only engine` cannot make an old checker look fresh, and a full run whose
-- checks nearly all raised still shows. NULL before any. The 2 is written into the SQL; a test ties it to
-- ENGINE_CHECK_NAMES.

DROP VIEW IF EXISTS company_lines;

CREATE VIEW company_lines AS
WITH x AS (
  SELECT s.symbol, s.sic, li.line_item, li.period_kind, li.period_end, li.fiscal_year, li.fiscal_quarter, li.value,
         li.filed, COALESCE(NULLIF(li.first_filed, ''), li.filed) AS first_filed, li.accn, li.concept,
         li.is_derived AS derived,
         COALESCE((SELECT MIN(f.unit) FROM report_facts f
                   WHERE f.cik = li.cik AND f.accn = li.accn AND f.unit NOT IN ('USD', 'shares')), 'USD') AS currency,
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN (li.line_item, '*', 'lines:*')
            AND li.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')) AS hold_id
  FROM securities s
  JOIN financial_line_items li ON li.cik = s.cik
)
SELECT x.symbol, x.sic, x.line_item, x.period_kind, x.period_end, x.fiscal_year, x.fiscal_quarter,
       CASE WHEN x.hold_id IS NULL THEN x.value END AS value,
       x.filed, x.first_filed, x.accn, x.concept, x.derived, x.currency, x.hold_id,
       (SELECT h.message FROM check_findings h WHERE h.id = x.hold_id) AS hold_message
FROM x;

DROP VIEW IF EXISTS statement_lines;

CREATE VIEW statement_lines AS
WITH x AS (
  SELECT s.symbol, li.line_item, li.period_kind, li.period_end, li.fiscal_year, li.fiscal_quarter, li.value,
         li.filed, li.accn, 0 AS computed, li.concept, li.is_derived AS derived,
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN (li.line_item, '*', 'lines:*')
            AND li.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')) AS hold_id
  FROM securities s
  JOIN financial_line_items li ON li.cik = s.cik
  WHERE li.line_item IN ('revenue', 'operating_income', 'operating_expenses', 'ocf', 'capex', 'cash', 'long_term_debt')
  UNION ALL
  SELECT s.symbol, 'fcf', a.period_kind, a.period_end, a.fiscal_year, a.fiscal_quarter, a.value - b.value,
         CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.filed ELSE a.filed END,
         CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.accn ELSE a.accn END,
         1, b.concept, MAX(a.is_derived, b.is_derived),
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN ('ocf', 'capex', '*', 'lines:*')
            AND a.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31'))
  FROM securities s
  JOIN financial_line_items a ON a.cik = s.cik AND a.line_item = 'ocf'
  JOIN financial_line_items b ON b.cik = a.cik AND b.line_item = 'capex'
                             AND b.period_kind = a.period_kind AND b.period_end = a.period_end
  UNION ALL
  SELECT s.symbol, 'revenue_less_opex', a.period_kind, a.period_end, a.fiscal_year, a.fiscal_quarter,
         a.value - b.value,
         CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.filed ELSE a.filed END,
         CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.accn ELSE a.accn END,
         1, b.concept, MAX(a.is_derived, b.is_derived),
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN ('revenue', 'operating_expenses', '*', 'lines:*')
            AND a.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31'))
  FROM securities s
  JOIN financial_line_items a ON a.cik = s.cik AND a.line_item = 'revenue'
  JOIN financial_line_items b ON b.cik = a.cik AND b.line_item = 'operating_expenses'
                             AND b.period_kind = a.period_kind AND b.period_end = a.period_end
)
SELECT x.symbol, x.line_item, x.period_kind, x.period_end, x.fiscal_year, x.fiscal_quarter,
       CASE WHEN x.hold_id IS NULL THEN x.value END AS value,
       x.filed, x.accn, x.computed, x.concept, x.derived, x.hold_id,
       (SELECT h.message FROM check_findings h WHERE h.id = x.hold_id) AS hold_message
FROM x;

CREATE VIEW open_findings AS
SELECT symbol, field, date_from, date_to, severity, check_name, message, evidence
FROM check_findings
WHERE cleared_at IS NULL;

DROP VIEW IF EXISTS warehouse_freshness;

CREATE VIEW warehouse_freshness AS
SELECT (SELECT MAX(finished_at) FROM sync_runs WHERE status = 'ok') AS last_ok_sync,
       (SELECT MAX(finished_at) FROM sync_runs WHERE status = 'ok' AND step = 'sec') AS last_ok_statements,
       (SELECT MAX(finished_at) FROM check_runs WHERE checks_run > 2 OR error IS NOT NULL) AS last_full_check;

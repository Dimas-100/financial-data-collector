-- 0058: share splits found in the filings themselves, and two columns at the end of company_lines and statement_lines
-- that put a share count or a figure a share on today's basis. Every view keeps its columns in their order; columns
-- are only ever added to. `value` stays as filed: an audit compares it with its filing.
--
-- share_splits_raw (derive/share_splits.py, rebuilt whole by the derive step; never a source of truth): one row per
-- split a company's own filings show. The same period's weighted average diluted share count (the basic one when the
-- diluted give nothing to compare), filed before a split and again after it, differs by the split's ratio. ratio is
-- new shares for one old (10 for a 10-for-1 split, 0.1 for a 1-for-10 reverse split); last_old_filed is the newest
-- filing day still on the old basis, first_new_filed the earliest on the new, the boundary most periods agree on;
-- evidence is how many periods show it (two or more, or one when no other period was carried across that boundary);
-- period_end, old_value / old_accn and new_value / new_accn are one of them, as filed on either side.
--
-- share_split_factors_raw (the same step): per company, the product of the ratios of every split a figure filed on a
-- given day is on the old basis of, as steps of the filing day: a figure filed after filed_after ('' is before every
-- day) and on or before filed_through takes `factor`; a figure filed after the company's newest split takes no step.
-- Worked out in Python so the views need one join and no product (SQLite has no product aggregate, and
-- EXP(SUM(LN())) is neither exact nor in every reader's build).
--
-- share_splits: share_splits_raw by symbol (each symbol of the CIK, as company_lines).
--
-- company_lines and statement_lines: as 0057 (the same rows, columns, arithmetic and hold blanking), plus at the end:
--   split_factor          for a share count (a line item whose concept_map kind is `shares`) or a figure a share
--                         (`per_share`): the factor of the step its row's `filed` falls in, 1 when none; 1 for every
--                         other line item and for statement_lines' computed rows.
--   value_split_adjusted  value * split_factor for a share count, value / split_factor for a figure a share, value
--                         for anything else; NULL when value is NULL (a held row included).
-- Neither column is a valuation_daily column, and nothing that values a company reads them: the engine values on the
-- latest share count, which is on today's basis already.

CREATE TABLE share_splits_raw (
  cik             TEXT NOT NULL,
  first_new_filed TEXT NOT NULL,
  ratio           REAL NOT NULL,
  last_old_filed  TEXT NOT NULL,
  evidence        INTEGER NOT NULL,
  period_end      TEXT NOT NULL,
  old_value       REAL NOT NULL,
  old_accn        TEXT NOT NULL,
  new_value       REAL NOT NULL,
  new_accn        TEXT NOT NULL,
  PRIMARY KEY (cik, first_new_filed, ratio)
) WITHOUT ROWID;

CREATE TABLE share_split_factors_raw (
  cik           TEXT NOT NULL,
  filed_through TEXT NOT NULL,
  filed_after   TEXT NOT NULL,
  factor        REAL NOT NULL,
  PRIMARY KEY (cik, filed_through)
) WITHOUT ROWID;

CREATE VIEW share_splits AS
SELECT s.symbol, r.cik, r.ratio, r.last_old_filed, r.first_new_filed, r.evidence, r.period_end, r.old_value,
       r.old_accn, r.new_value, r.new_accn
FROM share_splits_raw r
JOIN securities s ON s.cik = r.cik;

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
            AND li.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')) AS hold_id,
         cm.kind,
         CASE WHEN cm.kind IN ('shares', 'per_share') THEN COALESCE(sf.factor, 1.0) ELSE 1.0 END AS split_factor
  FROM securities s
  JOIN financial_line_items li ON li.cik = s.cik
  LEFT JOIN (SELECT line_item, MIN(kind) AS kind FROM concept_map GROUP BY line_item) cm ON cm.line_item = li.line_item
  LEFT JOIN share_split_factors_raw sf ON sf.cik = li.cik AND li.filed > sf.filed_after AND li.filed <= sf.filed_through
)
SELECT x.symbol, x.sic, x.line_item, x.period_kind, x.period_end, x.fiscal_year, x.fiscal_quarter,
       CASE WHEN x.hold_id IS NULL THEN x.value END AS value,
       x.filed, x.first_filed, x.accn, x.concept, x.derived, x.currency, x.hold_id,
       (SELECT h.message FROM check_findings h WHERE h.id = x.hold_id) AS hold_message,
       x.split_factor,
       CASE WHEN x.hold_id IS NOT NULL THEN NULL
            WHEN x.kind = 'shares' THEN x.value * x.split_factor
            WHEN x.kind = 'per_share' THEN x.value / x.split_factor
            ELSE x.value END AS value_split_adjusted
FROM x;

DROP VIEW IF EXISTS statement_lines;

CREATE VIEW statement_lines AS
WITH x AS (
  SELECT s.symbol, li.line_item, li.period_kind, li.period_end, li.fiscal_year, li.fiscal_quarter, li.value,
         li.filed, li.accn, 0 AS computed, li.concept, li.is_derived AS derived,
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN (li.line_item, '*', 'lines:*')
            AND li.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')) AS hold_id,
         cm.kind,
         CASE WHEN cm.kind IN ('shares', 'per_share') THEN COALESCE(sf.factor, 1.0) ELSE 1.0 END AS split_factor
  FROM securities s
  JOIN financial_line_items li ON li.cik = s.cik
  LEFT JOIN (SELECT line_item, MIN(kind) AS kind FROM concept_map GROUP BY line_item) cm ON cm.line_item = li.line_item
  LEFT JOIN share_split_factors_raw sf ON sf.cik = li.cik AND li.filed > sf.filed_after AND li.filed <= sf.filed_through
  WHERE li.line_item IN ('revenue', 'operating_income', 'operating_expenses', 'ocf', 'capex', 'cash', 'long_term_debt')
  UNION ALL
  SELECT s.symbol, 'fcf', a.period_kind, a.period_end, a.fiscal_year, a.fiscal_quarter, a.value - b.value,
         CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.filed ELSE a.filed END,
         CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.accn ELSE a.accn END,
         1, b.concept, MAX(a.is_derived, b.is_derived),
         (SELECT MIN(h.id) FROM check_findings h
          WHERE h.severity = 'hold' AND h.cleared_at IS NULL AND h.symbol = s.symbol
            AND h.field IN ('ocf', 'capex', '*', 'lines:*')
            AND a.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')),
         NULL, 1.0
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
            AND a.period_end BETWEEN h.date_from AND COALESCE(h.date_to, '9999-12-31')),
         NULL, 1.0
  FROM securities s
  JOIN financial_line_items a ON a.cik = s.cik AND a.line_item = 'revenue'
  JOIN financial_line_items b ON b.cik = a.cik AND b.line_item = 'operating_expenses'
                             AND b.period_kind = a.period_kind AND b.period_end = a.period_end
)
SELECT x.symbol, x.line_item, x.period_kind, x.period_end, x.fiscal_year, x.fiscal_quarter,
       CASE WHEN x.hold_id IS NULL THEN x.value END AS value,
       x.filed, x.accn, x.computed, x.concept, x.derived, x.hold_id,
       (SELECT h.message FROM check_findings h WHERE h.id = x.hold_id) AS hold_message,
       x.split_factor,
       CASE WHEN x.hold_id IS NOT NULL THEN NULL
            WHEN x.kind = 'shares' THEN x.value * x.split_factor
            WHEN x.kind = 'per_share' THEN x.value / x.split_factor
            ELSE x.value END AS value_split_adjusted
FROM x;

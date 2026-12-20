-- 0037: statement_lines, a read-only view of the headline statement lines by symbol, for a reader that draws them.
-- A view only: nothing is stored, so it is always what financial_line_items holds after the last derive.
--
-- Stored rows (computed = 0): every financial_line_items row of seven line items (revenue, operating_income,
-- operating_expenses, ocf, capex, cash, long_term_debt), as stored, annual and quarter alike: its fiscal period, its
-- value, filed / accn, the latest filing that reported the period (the restatement in force), concept, the XBRL
-- concept the figure was read from, and derived, the table's is_derived: 1 when the quarter was not filed as such but
-- differenced from year-to-date or full-year facts. fiscal_quarter is NULL on an annual row, and on a quarter row of
-- a balance-sheet line (cash, long_term_debt) whose period end no duration fact numbers.
--
-- Computed rows (computed = 1), one per company, period_kind and period_end where BOTH inputs are stored (an annual
-- figure never pairs with a quarter's):
--   fcf                = ocf - capex. capex is stored as the money paid, a positive number (concept_map.csv maps it
--                        to the PaymentsToAcquire... concepts), and is subtracted as stored: the same arithmetic as
--                        the fcf column of financials_annual / financials_quarterly / financials_ttm (migrate.py),
--                        which valuation_daily.fcf_ttm is read from, so the two can never disagree.
--   revenue_less_opex  = revenue - operating_expenses. It is what its name says, a stand-in for a reader to label as
--                        computed when a company files no operating income. operating_income itself is never computed
--                        from other lines. It does NOT mean one thing: operating_expenses is OperatingExpenses when
--                        the filer tags it, else CostsAndExpenses (concept_map.csv), chosen per period. The first
--                        leaves out cost of revenue, the second is every cost, and a filer that changed tags gives a
--                        series that moves between the two. concept says which, row by row.
-- A computed row's fiscal_year / fiscal_quarter are its first input's (ocf, revenue). Its filed / accn are the later
-- of its two inputs': the greater filed date, and on the same date the greater accession number. Its concept is the
-- SUBTRACTED input's (capex's for fcf, operating_expenses' for revenue_less_opex), the one whose meaning varies. Its
-- derived is 1 when either input is derived.
--
-- symbol comes from securities.cik. A company with more than one symbol there (two share classes of one filer)
-- gives EACH symbol the same lines, so a reader asking by any of its symbols finds them, and (symbol, line_item,
-- period_kind, period_end) is unique. The figures are the company's, not per share, so they are the same for every
-- class. A symbol with no CIK has no rows. (financials_annual and its siblings name one symbol per company,
-- MIN(symbol), because they are keyed by company. This view is keyed by symbol.)
--
-- Each arm joins securities itself, so a reader's "WHERE symbol = ?" reaches financial_line_items through its
-- primary key (cik, line_item, period_kind, period_end). Data only: no growth rate, no margin, no wording.

CREATE VIEW statement_lines AS
SELECT s.symbol, li.line_item, li.period_kind, li.period_end, li.fiscal_year, li.fiscal_quarter, li.value,
       li.filed, li.accn, 0 AS computed, li.concept, li.is_derived AS derived
FROM securities s
JOIN financial_line_items li ON li.cik = s.cik
WHERE li.line_item IN ('revenue', 'operating_income', 'operating_expenses', 'ocf', 'capex', 'cash', 'long_term_debt')
UNION ALL
SELECT s.symbol, 'fcf', a.period_kind, a.period_end, a.fiscal_year, a.fiscal_quarter, a.value - b.value,
       CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.filed ELSE a.filed END,
       CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.accn ELSE a.accn END,
       1, b.concept, MAX(a.is_derived, b.is_derived)
FROM securities s
JOIN financial_line_items a ON a.cik = s.cik AND a.line_item = 'ocf'
JOIN financial_line_items b ON b.cik = a.cik AND b.line_item = 'capex'
                           AND b.period_kind = a.period_kind AND b.period_end = a.period_end
UNION ALL
SELECT s.symbol, 'revenue_less_opex', a.period_kind, a.period_end, a.fiscal_year, a.fiscal_quarter,
       a.value - b.value,
       CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.filed ELSE a.filed END,
       CASE WHEN (b.filed, b.accn) > (a.filed, a.accn) THEN b.accn ELSE a.accn END,
       1, b.concept, MAX(a.is_derived, b.is_derived)
FROM securities s
JOIN financial_line_items a ON a.cik = s.cik AND a.line_item = 'revenue'
JOIN financial_line_items b ON b.cik = a.cik AND b.line_item = 'operating_expenses'
                           AND b.period_kind = a.period_kind AND b.period_end = a.period_end;

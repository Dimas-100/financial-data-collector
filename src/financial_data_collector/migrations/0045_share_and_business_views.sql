-- 0045: a position's share of its Fidelity account by day, each name's share of the household, and a company's
-- operating margin and revenue growth by period, for a stock page's size chart, rules panel and business table.
-- Three views; nothing is stored, so each is always what the tables under it hold after the last derive.
--
-- position_share_daily (as_of_date, account_type, symbol, market_value, account_total, share, basis, unexplained):
--   one row per symbol, Fidelity account and replayed day, from the per-account daily replay (holdings_daily,
--   cash_daily, back to the first trade). Only the accounts the warehouse records at Fidelity
--   (accounts.institution 'fidelity'), each named by its account_type ('brokerage', 'roth_ira'), never by its label;
--   an account at another institution is in no row and in no total. Two Fidelity accounts of one type are taken as
--   one account (their values and totals summed), so (as_of_date, account_type, symbol) is unique.
--   market_value  the holding's value at the day's close (holdings_daily); NULL for a share with no close yet
--   account_total the account's holdings at the close that day plus its cash (cash_daily.amount); a holding with
--                 no close adds nothing to it
--   share         market_value / account_total, a fraction; NULL when the total is not above zero. The shares of
--                 a day and the account's cash over its total make 1
--   basis         'snapshot' when every holding and the cash of the account that day come from a broker statement,
--                 else 'reconstructed' (portfolio_daily_full's rule, per account)
--   unexplained   1 when unexplained_daily has a row for the account that day (a change no transaction explains,
--                 most often a deposit the balance shows before the feed posts it; a size chart breaks its line
--                 there), else 0
--
-- household_shares (as_of_date, symbol, market_value, household_total, share): each symbol's Fidelity holding as a
--   share of the whole household, on the newest day a broker statement exists (portfolio_daily's newest as_of_date).
--   Top and bottom are both the replay's, valued at that day's close, so they never mix a statement's export-time
--   prices with the replay's closes, and every account counts on that day whether or not it had a statement then:
--   household_total  portfolio_daily_full.total that day: every account of every institution, holdings at the
--                    close plus cash (the household the 3% speculation cap is read against)
--   market_value     the symbol's holdings_daily value summed over the accounts at Fidelity only
--                    (accounts.institution 'fidelity'): a position at another broker (the Webull book's strategy
--                    trades) is in the household total and never in a symbol's value, the investing repo's
--                    separation rule, so a symbol held only there has no row
--   share            market_value / household_total; NULL when the total is not above zero
--   Only that day; no row when the replay has not reached it yet (a statement ingested, derive not run).
--
-- business_periods (symbol, period_kind, period_end, fiscal_year, fiscal_quarter, revenue, operating_income, fcf,
--   op_margin, revenue_yoy): one row per symbol, period_kind ('annual' | 'quarter') and period_end where
--   statement_lines (migration 0037) has revenue, operating income or computed free cash flow, the three as stored
--   there (NULL where the line is not). The fiscal label is revenue's line's, else operating income's, else fcf's
--   (a computed fcf row carries its ocf's label, which can disagree for the same period end).
--   op_margin     operating_income / revenue; NULL when revenue is missing or not above zero
--   revenue_yoy   revenue over the prior year's revenue, minus 1: the prior year is the row of the same symbol and
--                 period_kind with the same fiscal_quarter (an annual row: none) of fiscal_year - 1 that has revenue
--                 and ends within 10 days of the same date a year earlier (figures.YEAR_AGO_DAYS, the ledger's rule
--                 for 52/53-week years; 29 February's year earlier is 28 February), the nearest if two do, then the
--                 later. SEC's fiscal labels are sometimes a year off, and a label a year apart whose period is not
--                 gives no growth rather than a wrong one. NULL without such a row, or when its revenue is not above
--                 zero.
--   Fractions, unrounded. Data only: no wording, no verdict.
--
-- Claude OS reads all three by column name; their columns are only ever added to.

CREATE VIEW position_share_daily AS
WITH fid AS (
  SELECT id, account_type FROM accounts WHERE institution = 'fidelity'
),
pos AS (
  SELECT h.as_of_date, f.account_type, h.symbol, SUM(h.market_value) AS market_value
  FROM holdings_daily h
  JOIN fid f ON f.id = h.account_id
  GROUP BY h.as_of_date, f.account_type, h.symbol
),
acct AS (
  SELECT as_of_date, account_type, SUM(value) AS total, MIN(basis) AS basis    -- 'reconstructed' < 'snapshot'
  FROM (SELECT h.as_of_date, f.account_type, h.market_value AS value, h.basis
        FROM holdings_daily h JOIN fid f ON f.id = h.account_id
        UNION ALL
        SELECT c.as_of_date, f.account_type, c.amount, c.basis
        FROM cash_daily c JOIN fid f ON f.id = c.account_id)
  GROUP BY as_of_date, account_type
),
odd AS (
  SELECT DISTINCT u.as_of_date, f.account_type
  FROM unexplained_daily u
  JOIN fid f ON f.id = u.account_id
)
SELECT p.as_of_date, p.account_type, p.symbol, p.market_value, a.total AS account_total,
       CASE WHEN a.total > 0 THEN p.market_value / a.total END AS share,
       CASE WHEN a.basis = 'snapshot' THEN 'snapshot' ELSE 'reconstructed' END AS basis,
       CASE WHEN o.as_of_date IS NULL THEN 0 ELSE 1 END AS unexplained
FROM pos p
JOIN acct a ON a.as_of_date = p.as_of_date AND a.account_type = p.account_type
LEFT JOIN odd o ON o.as_of_date = p.as_of_date AND o.account_type = p.account_type;

CREATE VIEW household_shares AS
WITH newest AS (
  SELECT MAX(as_of_date) AS as_of_date FROM portfolio_daily
),
household AS (
  SELECT f.as_of_date, f.total
  FROM portfolio_daily_full f
  JOIN newest n ON n.as_of_date = f.as_of_date
)
SELECT hh.as_of_date, h.symbol, SUM(h.market_value) AS market_value, hh.total AS household_total,
       CASE WHEN hh.total > 0 THEN SUM(h.market_value) / hh.total END AS share
FROM household hh
JOIN holdings_daily h ON h.as_of_date = hh.as_of_date
JOIN accounts a ON a.id = h.account_id AND a.institution = 'fidelity'
GROUP BY hh.as_of_date, hh.total, h.symbol;

CREATE VIEW business_periods AS
WITH lines AS (
  SELECT symbol, period_kind, period_end,
         MAX(line_item = 'revenue') AS has_revenue,
         MAX(line_item = 'operating_income') AS has_operating_income,
         MAX(CASE WHEN line_item = 'revenue' THEN value END) AS revenue,
         MAX(CASE WHEN line_item = 'operating_income' THEN value END) AS operating_income,
         MAX(CASE WHEN line_item = 'fcf' THEN value END) AS fcf,
         MAX(CASE WHEN line_item = 'revenue' THEN fiscal_year END) AS revenue_fy,
         MAX(CASE WHEN line_item = 'revenue' THEN fiscal_quarter END) AS revenue_fq,
         MAX(CASE WHEN line_item = 'operating_income' THEN fiscal_year END) AS operating_fy,
         MAX(CASE WHEN line_item = 'operating_income' THEN fiscal_quarter END) AS operating_fq,
         MAX(CASE WHEN line_item = 'fcf' THEN fiscal_year END) AS fcf_fy,
         MAX(CASE WHEN line_item = 'fcf' THEN fiscal_quarter END) AS fcf_fq
  FROM statement_lines
  WHERE line_item IN ('revenue', 'operating_income', 'fcf')
  GROUP BY symbol, period_kind, period_end
),
periods AS (
  SELECT symbol, period_kind, period_end, revenue, operating_income, fcf,
         CASE WHEN has_revenue THEN revenue_fy WHEN has_operating_income THEN operating_fy ELSE fcf_fy END
           AS fiscal_year,
         CASE WHEN has_revenue THEN revenue_fq WHEN has_operating_income THEN operating_fq ELSE fcf_fq END
           AS fiscal_quarter,
         CASE WHEN substr(period_end, 6) = '02-29'
              THEN printf('%04d-02-28', CAST(substr(period_end, 1, 4) AS INTEGER) - 1)
              ELSE date(period_end, '-1 year') END AS year_before
  FROM lines
),
priors AS (
  SELECT c.symbol, c.period_kind, c.period_end, y.revenue AS prior_revenue,
         ROW_NUMBER() OVER (PARTITION BY c.symbol, c.period_kind, c.period_end
                            ORDER BY ABS(julianday(y.period_end) - julianday(c.year_before)), y.period_end DESC)
           AS nearest
  FROM periods c
  JOIN periods y ON y.symbol = c.symbol AND y.period_kind = c.period_kind
                AND y.fiscal_year = c.fiscal_year - 1 AND y.fiscal_quarter IS c.fiscal_quarter
                AND y.revenue IS NOT NULL
                AND ABS(julianday(y.period_end) - julianday(c.year_before)) <= 10
)
SELECT c.symbol, c.period_kind, c.period_end, c.fiscal_year, c.fiscal_quarter, c.revenue, c.operating_income, c.fcf,
       CASE WHEN c.revenue > 0 THEN c.operating_income / c.revenue END AS op_margin,
       CASE WHEN y.prior_revenue > 0 THEN c.revenue / y.prior_revenue - 1 END AS revenue_yoy
FROM periods c
LEFT JOIN priors y ON y.symbol = c.symbol AND y.period_kind = c.period_kind AND y.period_end = c.period_end
                  AND y.nearest = 1;

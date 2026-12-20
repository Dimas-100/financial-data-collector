-- 0054: what a stock page needs to set a business beside its price (Claude OS's "business and price" card).
--
-- business_price (symbol, date, basis, period_end, close, per_share, price_index, business_index): per company the
-- engine scores, one row per week of the last `history_years` (the week's last final close; the newest close is the
-- newest week's). `per_share` is the twelve months' operating profit the market knew that day (the valuation_daily
-- row's ttm_period_end) over that day's shares, on the close's own basis: splits taken out, dividends not, so shares
-- sold or bought back count. `basis` says which figure: `operating_income`, or `revenue` for a company whose
-- operating profit was missing or not above zero somewhere in the window (one basis per symbol, never mixed). Both
-- indexes are 100 on the first row. No row for a fund, a company with under `min_history_days` of it, a foreign
-- filer or a share count not in its filings; a day an open hold covers is left out, and when that is the newest day
-- the symbol has no row at all. DERIVED, rebuilt by the engine step under its gate (derive/price_check.py).
--
-- valuation_ranges (symbol, metric, date, low, p25, median, p75, high, days): where a price measure (`pe`, `p_fcf`,
-- `ev_ebit`, `ps`) has been over the same days its `valuation_scores` percentile is ranked on. Served only while that
-- score row is `ok` on the same date, so a hold opened later takes it down with the score.
--
-- forward_earnings (symbol, period, estimate_date, eps_avg, eps_low, eps_high, analysts, price_date, close,
-- forward_pe): the newest analysts' estimate of this fiscal year (`0y`) and the next (`+1y`) under the newest close.
-- forward_pe = close / eps_avg, NULL when the estimate is not above zero. Left out: an estimate more than 7 days from
-- the close, and a foreign filer (its estimates may be in another currency than its US price). CONTEXT ONLY: it has no
-- percentile and no band, and no rule reads it (estimates have been kept since 2026-10-31 only).
--
-- earnings_mix (symbol, date, period_end, net_income_ttm, operating_income_ttm): the twelve months under the newest
-- P/E. Net income above operating profit means gains from outside the business are in the P/E's earnings.
-- Built by the engine step beside the two above (reading financials_ttm for one company takes over a second, so a page
-- is never made to), and served only while the day's earnings still stand, so a hold opened later takes it down.
--
-- Data only: no wording, no verdict. Columns are only ever added.

CREATE TABLE business_price_raw (
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,
  basis TEXT NOT NULL CHECK (basis IN ('operating_income', 'revenue')),
  period_end TEXT NOT NULL,
  close REAL NOT NULL,
  per_share REAL NOT NULL,
  price_index REAL NOT NULL,
  business_index REAL NOT NULL,
  PRIMARY KEY (symbol, date)
);

CREATE VIEW business_price AS
SELECT symbol, date, basis, period_end, close, per_share, price_index, business_index FROM business_price_raw;

CREATE TABLE valuation_ranges_raw (
  symbol TEXT NOT NULL,
  metric TEXT NOT NULL,
  date TEXT NOT NULL,
  low REAL NOT NULL,
  p25 REAL NOT NULL,
  median REAL NOT NULL,
  p75 REAL NOT NULL,
  high REAL NOT NULL,
  days INTEGER NOT NULL,
  PRIMARY KEY (symbol, metric)
);

CREATE VIEW valuation_ranges AS
SELECT r.symbol, r.metric, r.date, r.low, r.p25, r.median, r.p75, r.high, r.days
FROM valuation_ranges_raw r
JOIN valuation_scores s ON s.symbol = r.symbol AND s.metric = r.metric AND s.date = r.date AND s.status = 'ok';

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
  AND ABS(julianday(v.date) - julianday(e.date)) <= 7;

CREATE TABLE earnings_mix_raw (
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,
  period_end TEXT NOT NULL,
  net_income_ttm REAL NOT NULL,
  operating_income_ttm REAL NOT NULL,
  PRIMARY KEY (symbol, date)
);

CREATE VIEW earnings_mix AS
SELECT m.symbol, m.date, m.period_end, m.net_income_ttm, m.operating_income_ttm
FROM earnings_mix_raw m
JOIN valuation_latest v ON v.symbol = m.symbol AND v.date = m.date AND v.ttm_period_end = m.period_end
WHERE v.net_income_ttm IS NOT NULL;

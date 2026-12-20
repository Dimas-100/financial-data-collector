-- 0053: company_size(symbol, date, market_cap, size_group), for Claude OS's Portfolio page (it groups the owner's
-- holdings by the size of the company). One row per symbol: the symbol's NEWEST valuation row (valuation_latest, which
-- already applies the checker's holds), only when that row has a market cap. A NULL market cap (a held value, or none
-- known) gives no row, never a guess from an older day. The cut-offs are inclusive at the bottom of each group:
--   mega  >= $200B    large  $10B to under $200B    mid  $2B to under $10B    small  $300M to under $2B
--   micro < $300M
-- A VIEW over a view: nothing is stored, nothing to rebuild; columns are only ever added to it.

DROP VIEW IF EXISTS company_size;

CREATE VIEW company_size AS
SELECT symbol, date, market_cap,
       CASE WHEN market_cap >= 200000000000.0 THEN 'mega'
            WHEN market_cap >=  10000000000.0 THEN 'large'
            WHEN market_cap >=   2000000000.0 THEN 'mid'
            WHEN market_cap >=    300000000.0 THEN 'small'
            ELSE 'micro' END AS size_group
FROM valuation_latest
WHERE market_cap IS NOT NULL;

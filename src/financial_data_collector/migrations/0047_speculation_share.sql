-- 0047: the speculation section's combined share of the household against its cap (investing decisions.md
-- 2026-11-22, rule 9: the section's names are capped TOGETHER, as a percent of the household, cash included).
--
-- speculation_members_raw (symbol, cap): the names of the targets file's `speculation` object and its cap in
--   percent (4.0 = 4%), every row the same cap. Rebuilt by the split's publish step from the targets file
--   (derive/targets.py `_speculation`); empty when the file has no section.
--
-- speculation_share (as_of_date, household_total, market_value, share, cap, over_cap, members): one row, on the
--   day household_shares (0045) reads, with its household total (portfolio_daily_full.total: every account of every
--   institution, holdings at the close plus cash). No row when there is no such day or no member.
--   market_value  the members' holdings_daily values at Fidelity only, summed; 0 when none is held (a symbol held
--                 only at another broker counts nothing, the investing repo's separation rule)
--   share         market_value / household_total, a fraction; NULL when the total is not above zero
--   cap           the section's cap, in percent
--   over_cap      1 when share * 100 is above cap, 0 when not, NULL when share is NULL. Under the cap is never
--                 room to add: nothing that funds an account reads this view
--   members       how many names the section lists, held or not
-- 0045's comment calls the household total the base of "the 3% speculation cap": the cap is 4% since 2026-11-21
-- and is read here.

CREATE TABLE speculation_members_raw (
  symbol TEXT PRIMARY KEY,
  cap    REAL NOT NULL
);

CREATE VIEW speculation_share AS
WITH newest AS (
  SELECT MAX(as_of_date) AS as_of_date FROM portfolio_daily
),
household AS (
  SELECT f.as_of_date, f.total
  FROM portfolio_daily_full f
  JOIN newest n ON n.as_of_date = f.as_of_date
),
members AS (
  SELECT symbol, cap FROM speculation_members_raw
),
held AS (
  SELECT hh.as_of_date, COALESCE(SUM(h.market_value), 0.0) AS market_value
  FROM household hh
  LEFT JOIN holdings_daily h
    ON h.as_of_date = hh.as_of_date
   AND h.symbol IN (SELECT symbol FROM members)
   AND h.account_id IN (SELECT id FROM accounts WHERE institution = 'fidelity')
  GROUP BY hh.as_of_date
)
SELECT hh.as_of_date,
       hh.total AS household_total,
       held.market_value,
       CASE WHEN hh.total > 0 THEN held.market_value / hh.total END AS share,
       (SELECT MAX(cap) FROM members) AS cap,
       CASE WHEN hh.total > 0 THEN (held.market_value / hh.total * 100.0 > (SELECT MAX(cap) FROM members)) END
         AS over_cap,
       (SELECT COUNT(*) FROM members) AS members
FROM household hh
JOIN held ON held.as_of_date = hh.as_of_date
WHERE EXISTS (SELECT 1 FROM members);

-- 0061: small bets, the speculation cap read against the base the targets file names (investing decisions.md
-- 2026-12-12, "small bets": the names are capped TOGETHER as a percent of the Fidelity brokerage account, cash
-- included; before, of the household). A brokerage entry with its own target can be counted toward the cap too,
-- through the section's `also_counted`.
--
-- speculation_members_raw (symbol, cap, base): one row per name the cap covers, the section's own `names` AND its
--   `also_counted` brokerage entries (both count toward the sum), each with the section's cap in percent (8.0 = 8%)
--   and its base, 'household' or 'brokerage' (the section's `of`; 'household' for an older file without one and
--   for every row written before this migration). Rebuilt by Store.replace_speculation_members from the targets file
--   (derive/targets.py `_speculation`); empty when the file has no section.
--
-- speculation_share (as_of_date, household_total, market_value, share, cap, over_cap, members, base, base_total):
--   one row, on the day household_shares (0045) reads (portfolio_daily's newest as_of_date), valued at the replay's
--   closes. No row when there is no such day or no member. The first seven columns keep their names; their
--   meaning is 0047's except that `share` is now over `base_total`:
--   household_total portfolio_daily_full.total that day: every account of every institution, holdings at the
--                   close plus cash (unchanged, whatever the base)
--   market_value    the members' holdings_daily values summed; 0 when none is held. Base 'household': over the
--                   accounts at Fidelity (accounts.institution 'fidelity'), as in 0047. Base 'brokerage': over the
--                   Fidelity brokerage account only (institution 'fidelity' and account_type 'brokerage', the
--                   account position_share_daily (0045) names 'brokerage'), because the cap is about that account:
--                   a member held in the Roth, or at another broker (the Webull book, the investing repo's
--                   separation rule), is in neither the base nor the sum
--   share           market_value / base_total, a fraction; NULL when base_total is NULL or not above zero
--   cap             the section's cap, in percent
--   over_cap        1 when share * 100 is above cap, 0 when not, NULL when share is NULL. Under the cap is never room
--                   to add: nothing that funds an account reads this view
--   members         how many names the cap covers (its names and its counted brokerage entries), held or not
--   base            'household' or 'brokerage', from the members' rows
--   base_total      base 'household': household_total. Base 'brokerage': the Fidelity brokerage account's value
--                   that day, its holdings at the close (holdings_daily) plus its cash (cash_daily.amount), the
--                   figure position_share_daily (0045) calls account_total and portfolio_daily_full sums per
--                   account; NULL when the account has no holding and no cash row that day. Two Fidelity accounts
--                   of type 'brokerage' would be taken as one, as 0045 takes them
-- Claude OS reads share, cap, over_cap and as_of_date by name; columns are only ever added.

ALTER TABLE speculation_members_raw ADD COLUMN base TEXT NOT NULL DEFAULT 'household';

DROP VIEW speculation_share;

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
  SELECT symbol, cap, base FROM speculation_members_raw
),
setting AS (
  SELECT MAX(cap) AS cap, MAX(base) AS base, COUNT(*) AS members FROM members
),
scope AS (
  SELECT a.id
  FROM accounts a, setting s
  WHERE a.institution = 'fidelity'
    AND (s.base = 'household' OR a.account_type = 'brokerage')
),
held AS (
  SELECT hh.as_of_date, COALESCE(SUM(h.market_value), 0.0) AS market_value
  FROM household hh
  LEFT JOIN holdings_daily h
    ON h.as_of_date = hh.as_of_date
   AND h.symbol IN (SELECT symbol FROM members)
   AND h.account_id IN (SELECT id FROM scope)
  GROUP BY hh.as_of_date
),
brokerage AS (
  SELECT hh.as_of_date,
         (SELECT SUM(v) FROM (
            SELECT h.market_value AS v FROM holdings_daily h
            JOIN accounts a ON a.id = h.account_id AND a.institution = 'fidelity' AND a.account_type = 'brokerage'
            WHERE h.as_of_date = hh.as_of_date
            UNION ALL
            SELECT c.amount FROM cash_daily c
            JOIN accounts a ON a.id = c.account_id AND a.institution = 'fidelity' AND a.account_type = 'brokerage'
            WHERE c.as_of_date = hh.as_of_date)) AS total
  FROM household hh
),
based AS (
  SELECT hh.as_of_date, hh.total AS household_total, held.market_value, s.cap, s.members, s.base,
         CASE WHEN s.base = 'brokerage' THEN b.total ELSE hh.total END AS base_total
  FROM household hh
  JOIN held ON held.as_of_date = hh.as_of_date
  JOIN brokerage b ON b.as_of_date = hh.as_of_date
  CROSS JOIN setting s
  WHERE s.members > 0
)
SELECT as_of_date,
       household_total,
       market_value,
       CASE WHEN base_total > 0 THEN market_value / base_total END AS share,
       cap,
       CASE WHEN base_total > 0 THEN (market_value / base_total * 100.0 > cap) END AS over_cap,
       members,
       base,
       base_total
FROM based;

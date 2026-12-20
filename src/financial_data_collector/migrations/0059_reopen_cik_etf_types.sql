-- 0059: the SEC step classifies its old etf verdicts again. Nothing else is changed.
--
-- The SEC step types a filer of SEC's company map as an etf when SEC gives it no company facts (a 404) or no
-- operating facts. Until classify_filer learned IFRS (a foreign filer), "operating facts" meant us-gaap facts only,
-- so a foreign company's ADR that reports under IFRS was typed etf on its first sync (TSM, 2026-09-25: a stock held in
-- the brokerage, shown as a fund, its filings and earnings never read). An etf is never fetched again, so that
-- verdict stood. Every etf row with a CIK of its own was typed that way: a benchmark is marked etf by config, a
-- [classify] type is written from config.toml on every sync, and a fund found on SEC's fund list has no CIK. Each
-- such row goes back to 'unknown' with no SEC fetch on record, so the next sync's SEC step fetches its company facts
-- and types it by today's rules: an IFRS filer becomes a foreign_filer, a trust SEC still has no facts for an etf
-- again (one request each). A benchmark (benchmark = 1) is left alone.
UPDATE securities
   SET asset_type = 'unknown', last_sec_fetch = NULL
 WHERE asset_type = 'etf' AND cik IS NOT NULL AND benchmark = 0;

-- 0039: the news log. The filings and headlines of the tracked names, kept: a company's 8-Ks with their item numbers
-- (current_reports), the news wire's stories (news_wire, itself kept only 14 days) and the sibling feed's headlines
-- (news_headlines), one row per item and symbol.
--
-- news_log_raw is a RECORD, kept like check_findings, the proposals, scoreboard_start_raw and band_history_raw, not
-- derived: a row is written once, the first time the engine step sees the item for a name that is tracked that day,
-- and is never updated or deleted. What a source says later (a revised wire story, a pruned one, a name that stops
-- being tracked) changes no row. Its history starts the day this migration shipped, with whatever the three source
-- tables held then.
--
-- kind 'filing': tier 'primary', outlet 'SEC', date the filing date, accession the filing's, items the item numbers
-- as SEC lists them ("2.02,9.01"), amended 1 for an 8-K/A, url SEC's index page of the filing, headline written by
-- code from the item numbers ("8-K: 2.02 Results of operations; 9.01 Financial statements and exhibits").
-- kind 'news': tier 'primary' when the outlet is a press-release wire or SEC's own site (businesswire.com,
-- prnewswire.com, globenewswire.com, sec.gov: the company's own release); else 'tier1' when the outlet is on the
-- config's [news] tier1 list when the row is written, else 'tier2'. outlet and headline as the source wrote them,
-- date the UTC day it was published, url an https address or '', accession NULL, items '', amended 0. Never an
-- article's text or summary.
--
-- One item is one row per symbol: a filing by its accession; a story by its address, and by its day and headline
-- (lower-cased), so the same story from two sources is one row. first_seen (UTC) is when the row was written.
--
-- The view serves the rows and one computed column, outlet_name: the outlet's name where the source wrote its web
-- address (the headline feed does), for the ten default Tier 1 outlets and the four release sources, a part of an
-- address included ('markets.ft.com'); any other outlet as it is stored. Nothing is stored for it. Columns are only
-- ever added to the view. Data only: no wording beyond the item names, no verdict.

CREATE TABLE news_log_raw (
  id INTEGER PRIMARY KEY,
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,                -- a filing's filing date; a story's UTC day
  tier TEXT NOT NULL CHECK (tier IN ('primary', 'tier1', 'tier2')),
  kind TEXT NOT NULL CHECK (kind IN ('filing', 'news')),
  outlet TEXT NOT NULL DEFAULT '',
  headline TEXT NOT NULL,
  url TEXT NOT NULL DEFAULT '',
  accession TEXT,                    -- a filing's; NULL on a story
  items TEXT NOT NULL DEFAULT '',    -- a filing's item numbers, comma-joined
  amended INTEGER NOT NULL DEFAULT 0 CHECK (amended IN (0, 1)),
  first_seen TEXT NOT NULL,
  CHECK ((kind = 'filing') = (accession IS NOT NULL)),
  CHECK (kind <> 'filing' OR tier = 'primary')     -- a filing is always primary; a story may be (a company's release)
);

-- The dedupe rules, each per symbol. An insert that meets one of them is left out (ON CONFLICT DO NOTHING).
CREATE UNIQUE INDEX idx_news_log_filing ON news_log_raw (symbol, accession) WHERE kind = 'filing';
CREATE UNIQUE INDEX idx_news_log_url ON news_log_raw (symbol, url) WHERE kind = 'news' AND url <> '';
CREATE UNIQUE INDEX idx_news_log_headline ON news_log_raw (symbol, date, lower(headline)) WHERE kind = 'news';
CREATE INDEX idx_news_log_symbol_date ON news_log_raw (symbol, date);

CREATE VIEW news_log AS
SELECT id, symbol, date, tier, kind, outlet, headline, url, accession, items, amended, first_seen,
       CASE
         WHEN lower(outlet) = 'reuters.com' OR lower(outlet) LIKE '%.reuters.com' THEN 'Reuters'
         WHEN lower(outlet) = 'bloomberg.com' OR lower(outlet) LIKE '%.bloomberg.com' THEN 'Bloomberg'
         WHEN lower(outlet) = 'wsj.com' OR lower(outlet) LIKE '%.wsj.com' THEN 'The Wall Street Journal'
         WHEN lower(outlet) = 'ft.com' OR lower(outlet) LIKE '%.ft.com' THEN 'Financial Times'
         WHEN lower(outlet) = 'apnews.com' OR lower(outlet) LIKE '%.apnews.com' THEN 'Associated Press'
         WHEN lower(outlet) = 'cnbc.com' OR lower(outlet) LIKE '%.cnbc.com' THEN 'CNBC'
         WHEN lower(outlet) = 'barrons.com' OR lower(outlet) LIKE '%.barrons.com' THEN 'Barron''s'
         WHEN lower(outlet) = 'marketwatch.com' OR lower(outlet) LIKE '%.marketwatch.com' THEN 'MarketWatch'
         WHEN lower(outlet) = 'nytimes.com' OR lower(outlet) LIKE '%.nytimes.com' THEN 'The New York Times'
         WHEN lower(outlet) = 'axios.com' OR lower(outlet) LIKE '%.axios.com' THEN 'Axios'
         WHEN lower(outlet) = 'businesswire.com' OR lower(outlet) LIKE '%.businesswire.com' THEN 'Business Wire'
         WHEN lower(outlet) = 'prnewswire.com' OR lower(outlet) LIKE '%.prnewswire.com' THEN 'PR Newswire'
         WHEN lower(outlet) = 'globenewswire.com' OR lower(outlet) LIKE '%.globenewswire.com' THEN 'GlobeNewswire'
         WHEN lower(outlet) = 'sec.gov' OR lower(outlet) LIKE '%.sec.gov' THEN 'SEC'
         ELSE outlet
       END AS outlet_name
FROM news_log_raw;

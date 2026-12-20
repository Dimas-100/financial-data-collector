-- 0051: two more kinds of document in the filing documents feed (migration 0050), for Claude OS's research room
-- (claude-os/docs/superpowers/specs/2026-12-06-investment-hub-research-design.md):
--   earnings_release: an 8-K (or 8-K/A) whose items include 2.02 (results of operations). Its row's url is the filing's
--     index page on sec.gov and primary_doc the 8-K's own cover; the saved file is the exhibit 99 the index names
--     (EX-99.1 first): the company's press release or shareholder letter. No HTML exhibit = problem 'not_html'.
--   proxy: a DEF 14A, its primary document (who runs the company and how they are paid).
-- Every row listed before this migration is a periodic report ('report'). kind is written once, with the row.
-- The view gains the column (columns are only ever added to it). Data only: no wording, no verdict.

ALTER TABLE filing_documents_raw ADD COLUMN kind TEXT NOT NULL DEFAULT 'report'
  CHECK (kind IN ('report', 'earnings_release', 'proxy'));

DROP VIEW IF EXISTS filing_documents;
CREATE VIEW filing_documents AS
SELECT symbol, cik, accession, form, period_end, filed, primary_doc, url, path, bytes, fetched_at, problem, kind
FROM filing_documents_raw;

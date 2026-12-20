-- 0050: the filing documents feed. For each tracked name, the periodic SEC filings (10-K, 10-Q, 20-F, 40-F, 6-K and
-- their amendments) as filed: one row per (symbol, accession) naming the filing's primary document, its address on
-- sec.gov and, once fetched, the file the collector saved and its size. It exists so another app (Claude OS's
-- research room) can show a company's filings as filed without scraping SEC itself. Spec:
-- claude-os/docs/superpowers/specs/2026-12-05-research-room-design.md.
--
-- filing_documents_raw is a RECORD of what SEC listed, written once per (symbol, accession) and never rewritten by
-- the listing step: a later listing changes no listed row. Only the fetch step updates a row, and only its path,
-- bytes, fetched_at and problem columns. path is the absolute path of the saved file, NULL until fetched. problem
-- is NULL, or why the file was not kept: 'too_large' (over the size cap), 'not_html' (the primary document is not
-- an HTML page), 'gone' (SEC no longer serves it). A row with a problem is not fetched again.
-- A filing that lists several tracked symbols (GOOG and GOOGL share one) is one row per symbol with the same
-- accession; the fetch marks every row of an accession at once.
--
-- The view serves the rows without first_seen (UTC, when the row was written). Columns are only ever added to the
-- view. Data only: no wording, no verdict.

CREATE TABLE IF NOT EXISTS filing_documents_raw (
  id INTEGER PRIMARY KEY,
  symbol TEXT NOT NULL,
  cik TEXT NOT NULL,
  accession TEXT NOT NULL,
  form TEXT NOT NULL,
  period_end TEXT,                   -- ISO date of the period reported, NULL when SEC does not say
  filed TEXT NOT NULL,               -- ISO filing date
  primary_doc TEXT NOT NULL,         -- the file name of the primary document
  url TEXT NOT NULL,                 -- its address on sec.gov
  path TEXT,                         -- absolute; NULL until fetched
  bytes INTEGER,                     -- NULL until fetched
  fetched_at TEXT,                   -- ISO UTC; NULL until fetched
  problem TEXT CHECK (problem IN ('too_large', 'not_html', 'gone')),
  first_seen TEXT NOT NULL,
  UNIQUE (symbol, accession)
);

CREATE INDEX IF NOT EXISTS idx_filing_documents_accession ON filing_documents_raw (accession);

CREATE VIEW IF NOT EXISTS filing_documents AS
SELECT symbol, cik, accession, form, period_end, filed, primary_doc, url, path, bytes, fetched_at, problem
FROM filing_documents_raw;

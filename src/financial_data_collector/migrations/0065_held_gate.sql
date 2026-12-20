-- 0065: allocation_targets_raw.gate may say 'held' (reviews together, investing 2026-12-13).
--
-- A name he holds, or trims, after a broken review (its research status file's `after_review`, written by investing's
-- `pipeline_status decide`, read by derive/exits.py) gets no new money until a later review reads intact or strike, and
-- its row says so in `gate`, right after 'exiting'. SQLite cannot change a CHECK in place, so the table is made again
-- as migration 0042 made it, with the same columns in the same order, and its rows are copied over. It stays DERIVED,
-- rebuilt by the engine step under the split's gate; the view is made again with the columns it had (Claude OS reads
-- it). allocation_proposals.notes carry the new code as text: no schema change there.

CREATE TABLE allocation_targets_new (
  account_key TEXT NOT NULL,
  account_type TEXT,
  symbol TEXT NOT NULL,
  rule TEXT NOT NULL,
  kind TEXT NOT NULL,
  target REAL NOT NULL,
  held_value REAL NOT NULL,
  gap REAL CHECK (gap >= 0),
  side TEXT CHECK (side IN ('short', 'over', 'on')),
  top REAL,
  date TEXT,
  sources TEXT NOT NULL DEFAULT '[]',
  note TEXT,
  maximum REAL,
  gate TEXT CHECK (gate IN ('exiting', 'held', 'not_audited', 'low_conviction', 'review_overdue')),
  reported_after_review TEXT,
  PRIMARY KEY (account_key, symbol)
);

INSERT INTO allocation_targets_new (account_key, account_type, symbol, rule, kind, target, held_value, gap, side, top,
                                    date, sources, note, maximum, gate, reported_after_review)
SELECT account_key, account_type, symbol, rule, kind, target, held_value, gap, side, top, date, sources, note,
       maximum, gate, reported_after_review
FROM allocation_targets_raw;

DROP VIEW allocation_targets;
DROP TABLE allocation_targets_raw;
ALTER TABLE allocation_targets_new RENAME TO allocation_targets_raw;

CREATE VIEW allocation_targets AS
SELECT account_key, account_type, symbol, rule, kind, target, held_value, gap, side, top, date, sources, note,
       maximum, gate, reported_after_review
FROM allocation_targets_raw;

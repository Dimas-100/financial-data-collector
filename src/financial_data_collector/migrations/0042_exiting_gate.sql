-- 0042: allocation_targets_raw.gate may say 'exiting' (stock lifecycle spec 2026-11-18, section 9).
--
-- A name whose exit stands (his recorded decision to sell out, read from the investing folder's research status
-- files by derive/exits.py) gets no new money, and its row says so in `gate`, before any of D3's three codes and for
-- an entry with no gate field too. The column's CHECK (migration 0027) named the three codes only, and SQLite cannot
-- change a CHECK in place, so the table is made again with the same columns in the same order and the rows it held
-- are copied over. It stays DERIVED, rebuilt from scratch by the engine step under the split's gate. The view is made
-- again over the new table with the columns it had, in the order it had them (Claude OS reads it).
--
-- allocation_proposals.notes carry the new code as text, as they carry the others: no schema change there. A line
-- never carries it (an exiting name gets no line).

CREATE TABLE allocation_targets_new (
  account_key TEXT NOT NULL,         -- the targets file's name for the account, never an fdc label
  account_type TEXT,
  symbol TEXT NOT NULL,
  rule TEXT NOT NULL,                -- hold | contributions | trades | unknown
  kind TEXT NOT NULL,                -- pct_of_account | pct_of_brokerage | direct_passive_ratio
  target REAL NOT NULL,              -- percent (15.0 = 15%), or a plain ratio for direct_passive_ratio
  held_value REAL NOT NULL,          -- dollars held (a ratio entry: held directly, household-wide)
  gap REAL CHECK (gap >= 0),         -- dollars to the target, either way, NULL when it cannot be known (note)
  side TEXT CHECK (side IN ('short', 'over', 'on')),
  top REAL,                          -- dollars to the band top, negative when past it
  date TEXT,                         -- the account's newest positions date (its cash date when it has none)
  sources TEXT NOT NULL DEFAULT '[]',
  note TEXT,                         -- why gap is NULL: no_look_through
  maximum REAL,                      -- the entry's band top as the file states it, in the unit of target
  gate TEXT CHECK (gate IN ('exiting', 'not_audited', 'low_conviction', 'review_overdue')),
  reported_after_review TEXT,        -- a gated entry's newest report after its reviewed date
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

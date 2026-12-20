-- 0029: facts about each held stock, for whoever decides on the sell side. Data only: the collector proposes nothing.
--
-- sell_facts_raw is DERIVED, rebuilt from scratch by the engine step under the split's gate, every run: one row per
-- stock (asset_type stock or foreign_filer) held in a configured account that has positions: its weight in the
-- account's base, the targets file's percent target and maximum with whether it is past the maximum, and, from the
-- account's open lots, the share held more than a year and the dollars at the rest's share. A position with no open
-- lots has NULL there: unknown, not zero held over a year.
--
-- The view adds the symbol's band and its reason codes from holding_bands (open holds applied there: one source of
-- truth), so `band` is NULL while a hold covers a deciding score row.

CREATE TABLE sell_facts_raw (
  account_key TEXT NOT NULL,         -- the targets file's name for the account, never an fdc label
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,                -- the account's newest positions date
  held_value REAL NOT NULL,
  weight_pct REAL NOT NULL,          -- 100 x held_value / the account's base (positions plus waiting cash)
  target_pct REAL,                   -- the percent entry's target; NULL without one, or for a ratio entry
  max_pct REAL,                      -- the percent entry's maximum
  over_max INTEGER CHECK (over_max IN (0, 1)),   -- 1 when held is past max_pct of the base by more than half a cent
  long_term_pct REAL,                -- share of open-lot units held more than a year; NULL with no open lots
  short_term_value REAL,             -- held_value x the share of open-lot units held a year or less
  lot_units REAL,                    -- the open lots' units; NULL with none
  position_units REAL,               -- the position's own quantity
  sources TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY (account_key, symbol)
);

CREATE VIEW sell_facts AS
SELECT f.account_key, f.symbol, f.date, f.held_value, f.weight_pct, f.target_pct, f.max_pct, f.over_max,
       b.band AS band, b.reasons AS band_reasons,
       f.long_term_pct, f.short_term_value, f.lot_units, f.position_units, f.sources
FROM sell_facts_raw f
LEFT JOIN holding_bands b ON b.symbol = f.symbol;

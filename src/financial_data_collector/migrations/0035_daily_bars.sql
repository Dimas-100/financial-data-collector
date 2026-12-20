-- 0035: daily OHLCV bars from Alpaca (the `bars` sync step), for charts that want candles and volume.
--
-- `prices` stays the closes every derivation reads (Tiingo / yfinance, adjusted closes for returns); this table is a
-- reader's chart data only, so nothing in derive/ reads it. Bars are split-adjusted (Alpaca `adjustment=split`): a
-- split restates the whole history, and the step re-reads a symbol from the start when it sees one. `date` is the
-- session's New York date. `final` = 0 for a bar fetched before that session's close (a later run overwrites it).
-- IF NOT EXISTS so a renumbered copy of this file is harmless.

CREATE TABLE IF NOT EXISTS daily_bars (
  symbol      TEXT NOT NULL,
  date        TEXT NOT NULL,
  open        REAL NOT NULL,
  high        REAL NOT NULL,
  low         REAL NOT NULL,
  close       REAL NOT NULL,
  volume      REAL NOT NULL,
  vwap        REAL,
  trades      INTEGER,
  source      TEXT NOT NULL,
  final       INTEGER NOT NULL DEFAULT 1,
  fetched_at  TEXT NOT NULL,
  PRIMARY KEY (symbol, date)
);

-- 0060: every final close with its split- and dividend-adjusted value, served as a read-only view.
--
-- adjusted_closes (symbol, date, close, adj_close): one row per final close of every symbol the engine scores (not
-- parked, not cash or crypto, not only a benchmark), a close under an open price hold left out. `close` is the traded
-- close of the day (a yfinance close put back on its traded basis, adjust.traded_closes); `adj_close` is the same
-- series every price window reads (engine.held_adjusted_bars): walking backwards, every close before an ex-dividend
-- date scaled by (prior close - dividend) / prior close and every close before a split divided by its factor, so a
-- return between two adj_close values includes the dividends paid between them. The scoreboard's benchmark and
-- pick_outcomes are measured on the same arithmetic.
--
-- Why not read prices.adj_close: that column is spliced. A provider re-bases its whole adjusted series on every
-- dividend or split, but an incremental fetch only sees new bars, so the stored column stops taking dividends in
-- (FXAIX's 2026 dividends are not in it). investing's track-record command reads this view instead.
--
-- It is served from adjusted_closes_raw, a DERIVED table the engine step rebuilds (a row already right is not
-- rewritten, a day or a symbol no longer built is deleted). Never a source of truth: it is what `prices` and the open
-- holds gave at the last engine run.

CREATE TABLE adjusted_closes_raw (
  symbol TEXT NOT NULL,
  date TEXT NOT NULL,
  close REAL NOT NULL,
  adj_close REAL NOT NULL,
  PRIMARY KEY (symbol, date)
);

CREATE VIEW adjusted_closes AS
SELECT symbol, date, close, adj_close FROM adjusted_closes_raw;

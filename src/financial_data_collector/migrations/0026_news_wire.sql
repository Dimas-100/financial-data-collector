-- The news wire (`fdc news`, collectors/news.py): stories from Alpaca's news API (Benzinga), one row per story id,
-- revised in place when the source updates it. symbols is a JSON list of tickers. Times are UTC ISO strings as Alpaca
-- gives them. Kept 14 days.
CREATE TABLE IF NOT EXISTS news_wire (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    headline TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    symbols TEXT NOT NULL DEFAULT '[]',
    author TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS news_wire_created ON news_wire (created_at);

-- Intraday snapshots (same poll): the latest trade against the previous daily close, for the held symbols and the
-- market's (SPY, QQQ). `at` = the latest trade's time (UTC), `day` = the daily bar's date. Kept 3 days.
CREATE TABLE IF NOT EXISTS intraday_quotes (
    symbol TEXT NOT NULL,
    at TEXT NOT NULL,
    day TEXT NOT NULL,
    last REAL NOT NULL,
    prev_close REAL,
    change_pct REAL,
    PRIMARY KEY (symbol, at)
);

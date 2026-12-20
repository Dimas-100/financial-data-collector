-- 0034: the go-live date the scoreboard was first built with (decision D10: the scoreboard must not be able to pick
-- its own start date).
--
-- scoreboard_start_raw holds one row: first_go_live, the `[scoreboard] go_live` of the first build that ran, and
-- recorded_at (UTC), when it was written. It is a RECORD, kept like check_findings and the proposals, not derived: the
-- engine step writes it once and never changes or deletes it. Every later build compares the configured go_live with
-- it; when they differ the build still uses the configured date, and every scoreboard_lines row carries the code
-- go_live_moved (a fact, no date in it). Setting the configured date back removes the code. The view serves the row.

CREATE TABLE scoreboard_start_raw (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  first_go_live TEXT NOT NULL,
  recorded_at TEXT NOT NULL
);

CREATE VIEW scoreboard_start AS
SELECT first_go_live, recorded_at FROM scoreboard_start_raw;

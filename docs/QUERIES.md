# Query cookbook

Run any of these with `fdc query "<sql>"`, in Datasette, in pandas (`pd.read_sql`), or through the
Claude Desktop `query` tool. Dates are ISO text, so string comparison works.

## Portfolio

```sql
-- household value by day (and Fidelity-only)
SELECT as_of_date, total, fidelity_total FROM portfolio_daily ORDER BY as_of_date;

-- what I hold right now, by account
SELECT account, symbol, quantity, market_value, unrealized_pnl FROM positions_latest ORDER BY account, market_value DESC;

-- one symbol's exposure over time, all accounts combined
SELECT as_of_date, quantity, market_value FROM holdings_history WHERE symbol = 'AAPL' ORDER BY as_of_date;

-- month-end exposure per symbol
SELECT substr(as_of_date, 1, 7) AS month, symbol, market_value
FROM holdings_history h
WHERE as_of_date = (SELECT MAX(as_of_date) FROM holdings_history h2 WHERE substr(h2.as_of_date,1,7) = substr(h.as_of_date,1,7))
ORDER BY month, market_value DESC;
```

## Cash flows

```sql
-- contributions per month
SELECT substr(trade_date, 1, 7) AS month, SUM(amount) AS contributed
FROM transactions WHERE type = 'contribution' GROUP BY 1 ORDER BY 1;

-- dividends received per symbol per year
SELECT substr(trade_date, 1, 4) AS year, symbol, SUM(amount) AS dividends
FROM transactions WHERE type = 'dividend' GROUP BY 1, 2 ORDER BY 1, 3 DESC;
```

## Prices

```sql
-- total return over the stored history (adjusted close)
SELECT symbol, MIN(date) AS first, MAX(date) AS last,
       ROUND((MAX(CASE WHEN date = (SELECT MAX(date) FROM prices p2 WHERE p2.symbol = p.symbol) THEN adj_close END)
             / MAX(CASE WHEN date = (SELECT MIN(date) FROM prices p2 WHERE p2.symbol = p.symbol) THEN adj_close END) - 1) * 100, 1) AS pct
FROM prices p GROUP BY symbol ORDER BY pct DESC;
```

## Financial statements

```sql
-- annual income statement summary
SELECT symbol, fiscal_year, revenue, gross_margin, operating_margin, net_income, eps_diluted, fcf
FROM financials_annual WHERE symbol = 'AAPL' ORDER BY fiscal_year;

-- quarterly revenue and cash flow, marking computed fourth quarters
SELECT symbol, period_end, fiscal_quarter, revenue, ocf, is_derived_q4
FROM financials_quarterly WHERE symbol = 'AAPL' ORDER BY period_end;

-- what a company reported for a period at the time, and how it was restated later
SELECT accn, filed, form, value FROM sec_facts
WHERE cik = (SELECT cik FROM securities WHERE symbol = 'AAPL')
  AND concept = 'Revenues' AND period_start = '2024-01-01' AND period_end = '2024-12-31'
ORDER BY filed;

-- my exposure next to the company's quarterly revenue
SELECT q.period_end, q.revenue, h.market_value
FROM financials_quarterly q
JOIN holdings_history h ON h.symbol = q.symbol
 AND h.as_of_date = (SELECT MAX(as_of_date) FROM holdings_history h2 WHERE h2.symbol = q.symbol AND h2.as_of_date <= q.period_end)
WHERE q.symbol = 'AAPL' ORDER BY q.period_end;
```

## Valuation and history

```sql
-- what each holding trades at right now
SELECT symbol, date, close, pe, ps, p_fcf, dividend_yield, market_cap FROM valuation_latest ORDER BY pe;

-- P/E over time for one name (only filings available on each date are used)
SELECT date, close, eps_ttm, pe, ttm_period_end FROM valuation_daily WHERE symbol = 'AAPL' ORDER BY date;

-- the full curve, including days before snapshots existed (basis tells you which)
SELECT as_of_date, total, fidelity_total, basis FROM portfolio_daily_full ORDER BY as_of_date;

-- last month's drops with their first cause
SELECT symbol, date, span, ROUND(move * 100, 1) AS pct, triggers, json_extract(causes, '$[0].text') AS first_cause
FROM price_moves WHERE date >= date('now', '-1 month') ORDER BY date DESC, move;

-- one name's close beside its 52-week high and low, day by day (the range is on each day's share basis; a held
-- close is in no range)
SELECT p.date, p.close, r.high_52w, r.low_52w
FROM prices p JOIN price_range_52w r ON r.symbol = p.symbol AND r.date = p.date
WHERE p.symbol = 'AAPL' AND p.final = 1 AND p.date >= date('now', '-1 year') ORDER BY p.date;

-- each earnings report of a name with the session that first traded on it, that close's move from the close
-- before and the market fund's between the same two days (blank only when a close is missing or held)
SELECT report_date, time_of_day, reaction_date, ROUND(move * 100, 1) AS move_pct,
       ROUND(market_move * 100, 1) AS market_pct
FROM earnings_reactions WHERE symbol = 'AAPL' ORDER BY report_date DESC;

-- realized gains by year
SELECT substr(sell_date, 1, 4) AS year, SUM(gain) AS gain, SUM(cost_known = 0) AS sales_with_unknown_cost
FROM realized_gains GROUP BY 1 ORDER BY 1;

-- open lots and their unrealized gain at the latest close
SELECT l.symbol, l.open_date, l.units_left, l.cost_per_unit, p.close, (p.close - l.cost_per_unit) * l.units_left AS unrealized
FROM lots l JOIN prices p ON p.symbol = l.symbol AND p.date = (SELECT MAX(date) FROM prices p2 WHERE p2.symbol = l.symbol)
WHERE l.units_left > 0 ORDER BY l.symbol, l.open_date;

-- where the replay disagrees with a real snapshot (splits, missing transactions)
SELECT * FROM reconciliation ORDER BY as_of_date;

-- money moved that the records don't explain yet (a deposit the activity feed hasn't posted), last 30 days
SELECT u.as_of_date, a.label, u.cash, u.holdings, u.amount
FROM unexplained_daily u JOIN accounts a ON a.id = u.account_id
WHERE u.as_of_date >= date('now', '-30 days') AND ABS(u.amount) >= 1 ORDER BY u.as_of_date;
```

Note: `adj_close` is adjusted as of each fetch and is not re-adjusted retroactively; recompute total return from
`dividend` and `split_factor` when a split has happened since the first fetch.

## The weekly split

Proposals only, never an order. `account_key` is the targets file's name for the account (never an fdc label); `dollars`
is NULL on a held proposal. See "The weekly split" in the README.

```sql
-- the open proposal per account, with its lines (a held one shows status 'held' and blank dollars)
SELECT p.account_key, p.status, p.cash_date, p.cash, p.placed, p.waits,
       l.symbol, l.dollars, l.band, l.tilt, ROUND(l.target_gap) AS target_gap
FROM allocation_proposals p LEFT JOIN allocation_lines l ON l.proposal_id = p.id
WHERE p.status IN ('open', 'held') ORDER BY p.account_key, l.dollars DESC;

-- why a line got its band: the reason codes, then what each source says
SELECT l.symbol, l.band, l.reasons, json_extract(s.value, '$.kind') AS kind,
       json_extract(s.value, '$.label') AS label, json_extract(s.value, '$.date') AS date,
       json_extract(s.value, '$.ref') AS ref
FROM allocation_lines l JOIN allocation_proposals p ON p.id = l.proposal_id,
     json_each(l.sources) s
WHERE p.status IN ('open', 'held') AND l.symbol = 'VOO';

-- the proposal's own notes (why an entry got no line, what the targets file could not be used for)
SELECT p.account_key, json_extract(n.value, '$.symbol') AS symbol, json_extract(n.value, '$.reason') AS reason
FROM allocation_proposals p, json_each(p.notes) n WHERE p.status IN ('open', 'held');

-- the week: score, verdict, the share of the cash split, the guards, and what moved the score
SELECT p.account_key, p.account_type, p.score, p.verdict, p.fraction, p.weeks_waited, p.forced,
       json_extract(x.value, '$.sign') AS sign, json_extract(x.value, '$.text') AS part
FROM allocation_proposals p, json_each(p.parts) x WHERE p.status IN ('open', 'held');

-- every holding's overall band (blank while a hold covers a score that decided it)
SELECT symbol, date, band, reasons, hold_ids FROM holding_bands ORDER BY symbol;

-- the band record: one symbol's band day by day, as it was first shown (never recomputed), its P/E that day, and
-- the rules version and [engine] thresholds it was made under
SELECT date, held, band, reasons, agreed, counted, hold_ids,
       json_extract(measures, '$.pe.value') AS pe, json_extract(measures, '$.pe.percentile_5y') AS pe_percentile,
       rules_version, cheap_percentile, premium_percentile, history_years, recorded_at
FROM band_history WHERE symbol = 'AAPL' ORDER BY date;

-- one company's last eight quarters of revenue, free cash flow (computed), cash and long-term debt, from its
-- filings: `derived` 1 marks a quarter differenced from year-to-date or full-year facts, not filed as such, and
-- `concept` is the XBRL concept read (a computed row: the one subtracted)
SELECT period_end, fiscal_year, fiscal_quarter, line_item, value, computed, derived, concept, filed, accn
FROM statement_lines
WHERE symbol = 'AAPL' AND period_kind = 'quarter' AND line_item IN ('revenue', 'fcf', 'cash', 'long_term_debt')
  AND period_end IN (SELECT DISTINCT period_end FROM statement_lines WHERE symbol = 'AAPL'
                     AND period_kind = 'quarter' ORDER BY period_end DESC LIMIT 8)
ORDER BY period_end, line_item;

-- one company's own reported figures, newest first (current rows only; guidance has low / high and no value), and
-- (a company is in these two views only once you have made your own call on it: a journal line, or your plan)
-- its falsifier watch: the newest value, or year-over-year growth in percent, its distance from the threshold (in
-- the same unit) and, of the periods measured (`counted`), those past it (`beyond`)
SELECT period_end, period, label, kind, value, low, high, unit, source, checked
FROM company_figures WHERE symbol = 'AAPL' ORDER BY period_end DESC, metric;
SELECT falsifier, label, basis, comparison, threshold, stated, latest_period, latest_value, distance, beyond, counted,
       quarters, status
FROM falsifier_watch WHERE symbol = 'AAPL' ORDER BY position;
-- and your own "working if" bars, in your words, measured the same way
SELECT reason, label, basis, comparison, threshold, his_bar, latest_period, latest_value, distance, beyond, counted,
       quarters, status
FROM reason_watch WHERE symbol = 'AAPL' ORDER BY position;
-- and every measured period of one watch, oldest first, for a chart: its value on the entry's basis (in the
-- threshold's unit) and whether it meets the bar (kind 'falsifier' for falsifier_watch, 'reason' for reason_watch;
-- position is the watch row's). A period that cannot be measured on the basis has no row.
SELECT p.period_end, p.period, p.value, p.meets, w.threshold, w.comparison, w.unit
FROM watch_points p JOIN falsifier_watch w ON w.symbol = p.symbol AND w.position = p.position
WHERE p.symbol = 'ACME' AND p.kind = 'falsifier' AND p.position = 1 ORDER BY p.period_end, p.period;

-- key metrics: each measure's why, the rivals the plan names with their notes, and the share among the named
-- companies by quarter (never a market share: title it with the names), each company's own growth beside it
SELECT position, label, unit, why FROM ledger_metrics WHERE symbol = 'ACME' ORDER BY position;
SELECT peer, kind, own_label, peer_lines, note FROM ledger_peers WHERE symbol = 'ACME' ORDER BY position;
SELECT period, peer, own_value, own_unit, peer_value, peer_unit, fx_series, fx_rate, share, own_growth, peer_growth,
       status
FROM peer_comparison WHERE symbol = 'ACME' AND kind = 'share' ORDER BY peer, period_end;
-- outside reports, labelled outside and never checked, as investing's page shows them
SELECT topic, outlet, published, claim, value, unit, address FROM outside_reports
WHERE symbol = 'ACME' AND shown = 1 ORDER BY topic, published DESC;

-- the news log: one name's filings and headlines of the last 30 days, the company's own filings and releases
-- first, then the Tier 1 outlets, then the rest, newest first within each (a record: rows are never rewritten,
-- and a wire story stays after the wire's own 14 days; a name you sold out of is logged until 90 days after its
-- exit was DECIDED, not after it was closed or the last share sold, and then no longer)
SELECT date, tier, outlet_name, headline, url, accession, items, amended
FROM news_log WHERE symbol = 'AAPL' AND date >= date('now', '-30 days')
ORDER BY CASE tier WHEN 'primary' THEN 0 WHEN 'tier1' THEN 1 ELSE 2 END, date DESC, id DESC;

-- a quarter's events for one name: its 8-Ks and releases, and what the Tier 1 outlets reported, oldest first
SELECT date, tier, outlet_name, headline, url, accession
FROM news_log WHERE symbol = 'AAPL' AND tier IN ('primary', 'tier1') AND date BETWEEN '2026-07-01' AND '2026-09-30'
ORDER BY date, id;

-- the checkpoints of one name, oldest first: each decision with what was shown that day (a record: never rewritten
-- or recomputed; band is blank when the band record had no row for the close's day)
SELECT event_date, event, close, close_date, high_52w, low_52w, band, pe, weight, target, maximum, tier
FROM checkpoints WHERE symbol = 'AAPL' ORDER BY event_date, seen_at;

-- then and now: each checkpoint of a name beside the newest close and the band shown today
SELECT c.event_date, c.event, c.close AS close_then, v.close AS close_now, c.band AS band_then, b.band AS band_now
FROM checkpoints c
LEFT JOIN valuation_latest v ON v.symbol = c.symbol
LEFT JOIN holding_bands b ON b.symbol = c.symbol
WHERE c.symbol = 'AAPL' ORDER BY c.event_date;

-- one measure's percentile at a checkpoint, and a tracked figure's value there (both are JSON columns)
SELECT event_date, event, json_extract(measures, '$.pe.percentile_5y') AS pe_percentile,
       json_extract(metrics, '$.units.value') AS units, json_extract(metrics, '$.units.period') AS units_period
FROM checkpoints WHERE symbol = 'AAPL' ORDER BY event_date;

-- the day checkpoints began: events dated before it have no row
SELECT first_day, recorded_at FROM checkpoint_start;

-- the targets: furthest under first
SELECT account_key, symbol, rule, target, ROUND(held_value) AS held, ROUND(gap) AS gap, side, ROUND(top) AS top
FROM allocation_targets ORDER BY account_key, side = 'short' DESC, gap DESC;

-- history: each account's proposals, newest first, and how each ended
SELECT account_key, id, created_at, cash, placed, status, closed_at, closed_cash
FROM allocation_proposals ORDER BY account_key, id DESC;

-- the exposure figures a portfolio page shows: value, the plan's line, the base, and whether it is a floor
SELECT figure, base, ROUND(value, 2) AS value, unit, line_pct, look_through_complete AS complete,
       ROUND(coverage_pct, 1) AS covers, date, note
FROM exposure_figures
ORDER BY CASE figure WHEN 'top_three' THEN 1 WHEN 'sector_spread' THEN 2 WHEN 'stacked' THEN 3
                     WHEN 'ai_capex' THEN 4 ELSE 5 END;

-- the book breakdown, one dimension at a time (asset, sector, country, company, crash, fee)
SELECT dimension, base, bucket, ROUND(value, 2) AS value, ROUND(pct, 2) AS pct, line_pct, ROUND(direct, 2) AS direct,
       look_through_complete AS complete, ROUND(coverage_pct, 1) AS covers
FROM exposure_breakdown
ORDER BY dimension, base, value DESC;

-- the newest trading days with a complete close, and how many bars each has
SELECT day, final_bars FROM trading_days ORDER BY day DESC LIMIT 30;

-- one symbol's closes on those days only (never a bar fetched before its close)
SELECT d.day, p.close FROM trading_days d JOIN prices p ON p.date = d.day AND p.final = 1
WHERE p.symbol = 'VOO' ORDER BY d.day DESC LIMIT 30;

-- open split holds (a proposal the checker stopped; clears when the fault does)
SELECT f.id, f.symbol AS account_key, f.field, f.date_from AS cash_date, f.message
FROM check_findings f
WHERE f.check_name = 'split' AND f.severity = 'hold' AND f.cleared_at IS NULL ORDER BY f.id;
```

## Health

```sql
SELECT * FROM sync_status;
SELECT * FROM sync_runs ORDER BY id DESC LIMIT 20;

-- runs per day and who started them
SELECT substr(started_at, 1, 10) AS day, origin, COUNT(DISTINCT run_id) AS runs
FROM sync_runs GROUP BY 1, 2 ORDER BY 1 DESC, 2;
```

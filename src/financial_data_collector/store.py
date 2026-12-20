"""The only module that writes SQL. Everything else hands it dataclasses."""
from __future__ import annotations

import dataclasses
import json
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from . import migrate as _migrate
from .adapters.base import dedupe_key
from .connections.names import slug_for
from .symbols import is_money_market
from .models import (
    AccountRef, AllocationProposal, BandDay, BreakdownRow, Checkpoint, ConceptRule, CurrentReport, EarningsEvent, Estimate, ExposureRow, Fact, FigureRow, FilingDoc, FundSnapshot, Headline, LineItem,
    ENGINE_CHECK_NAMES, HoldingBandRow, IndexClose, MacroObservation, NewsLogRow, PickOutcomeRow, PriceBar, PriceMove, ScoreboardDay, ScoreboardLine, ScoreRow,
    LedgerMetricRow, LedgerPeerRow, OutsideReportRow, OutsideTopicRow, PeerComparisonRow,
    ReasonWatchRow, SellFactRow, ShillerMonth, Snapshot, SpeculationCap, TargetRow, TransactionRow, WatchPoint, WatchRow,
    is_final,
)

if TYPE_CHECKING:
    from .check.findings import Finding

# The positions feed's source labels: SnapTrade's export, then the Plaid export that replaced it. One feed family: a
# same-day snapshot from either replaces the other's rows for that account, and both read as pre-open.
FEED_SOURCES = ("snaptrade", "plaid")

COUNT_TABLES = (
    "accounts", "securities", "position_snapshots", "cash_balances", "transactions",
    "prices", "sec_facts", "financial_line_items", "sync_runs", "ingested_files",
    "holdings_daily", "cash_daily", "lots", "realized_gains", "reconciliation", "valuation_daily", "connections",
    "unexplained_daily", "macro_observations", "check_runs", "check_findings", "fund_snapshots", "earnings_events",
    "estimate_snapshots", "current_reports", "news_headlines", "valuation_scores_raw", "price_moves",
    "allocation_proposals_raw", "allocation_lines_raw", "holding_bands_raw", "allocation_targets_raw",
    "candidate_bands_raw", "sell_facts_raw",
    "exposure_figures_raw", "trading_days_raw", "exposure_breakdown_raw", "pick_outcomes_raw", "pick_problems_raw",
    "scoreboard_daily_raw", "scoreboard_lines_raw", "scoreboard_start_raw", "band_history_raw",
    "company_figures_raw", "falsifier_watch_raw", "reason_watch_raw", "watch_points_raw", "ledger_problems_raw",
    "ledger_metrics_raw", "ledger_peers_raw", "ledger_outside_topics_raw", "peer_comparison_raw",
    "outside_reports_raw",
    "news_log_raw",
    "checkpoints_raw", "checkpoint_start_raw", "price_range_52w_raw", "earnings_reactions_raw",
    "price_levels_raw", "trend_lines_raw", "moving_averages_raw", "price_distances_raw", "relative_moves_raw",
    "business_price_raw", "valuation_ranges_raw", "earnings_mix_raw",
    "speculation_members_raw", "market_index_closes", "shiller_monthly", "filing_documents_raw",
    "share_splits_raw", "share_split_factors_raw", "adjusted_closes_raw",
)

# The derived market history tables (migration 0048): table -> (its columns in the table's own order, how many of the
# first ones are its key). derive/market_history.py builds each row as a tuple in this order, and
# Store.replace_market_history takes, per table, a dict of key -> row: the key is the bare value where the table has
# one key column and a tuple of the key columns where it has more.
HISTORY_TABLES: dict[str, tuple[tuple[str, ...], int]] = {
    "history_stats_raw": (
        ("tab", "slice", "horizon", "basis", "n_windows", "n_independent", "n_up", "median", "mean", "best",
         "best_from", "worst", "worst_from", "share_down", "span_start", "span_end"), 4),
    "history_midterm_path_raw": (("day_index", "median", "p25", "p75", "n", "this_year"), 1),
    "history_drawdowns_raw": (
        ("peak_date", "peak_close", "low_date", "low_close", "depth", "days_to_low", "recovery_date",
         "days_to_recover", "name", "source"), 1),
    "history_drawdown_paths_raw": (("peak_date", "day_index", "ret"), 2),
    "history_drawdown_odds_raw": (("from_depth", "to_depth", "reached", "went_on"), 2),
    "history_cape_fifths_raw": (
        ("fifth", "cape_low", "cape_high", "basis", "n_windows", "n_independent", "n_up", "median", "mean", "best",
         "worst", "span_start", "span_end"), 1),
    "history_cape_returns_raw": (("month", "cape", "ret_10y_real"), 1),
    "history_events_raw": (
        ("kind", "event_date", "end_date", "ret_3m", "ret_6m", "ret_12m", "months_to_recession", "ret_to_recession",
         "peak_date", "low_date", "depth", "low_before_end", "source"), 2),
    "market_today_raw": (
        ("symbol", "as_of", "close", "prev_close", "day_ret", "ytd_ret", "high_close", "high_date", "off_high",
         "high_52w", "low_52w", "last_record_date", "days_since_record", "cycle_year", "vote_date", "days_from_vote",
         "cape", "cape_month", "cape_fifth", "curve", "curve_date", "fed_last_move", "fed_last_move_date", "fed_low",
         "fed_high"), 1),
}


class RouteConflict(ValueError):
    """A file names an account that already comes from a connection. Each account has one route."""


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _json_or_raw(text: object) -> object:
    """A stored JSON text parsed; an empty one is an empty list, one that is not JSON stays the raw text (the checker
    reads it as a fault; a read for the checker never raises on a bad row)."""
    if not text:
        return []
    try:
        return json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return text


class Store:
    def __init__(self, conn: sqlite3.Connection, path: Path):
        self.conn = conn
        self.path = path

    # ---- lifecycle -------------------------------------------------------
    @classmethod
    def open(cls, path: Path | str, *, migrate: bool = True, backup_dir: Path | None = None) -> "Store":
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        store = cls(conn, path)
        if migrate:
            store.migrate(backup_dir)
        return store

    def migrate(self, backup_dir: Path | None = None) -> list[int]:
        backup_to = None
        if backup_dir is not None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_to = backup_dir / f"warehouse-{stamp}.db"
        applied = _migrate.apply_migrations(self.conn, backup_to=backup_to)
        _migrate.seed_concept_map(self.conn)
        _migrate.rebuild_wide_views(self.conn)
        return applied

    def close(self) -> None:
        self.conn.close()

    def query(self, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    # ---- accounts / securities ------------------------------------------
    def _account_id(self, ref: AccountRef, first_seen: str) -> int:
        if ref.external_key:
            return self._connected_account_id(ref, first_seen)
        taken = self.conn.execute("SELECT external_key FROM accounts WHERE label = ?", (ref.label,)).fetchone()
        if taken is not None and taken[0]:
            raise RouteConflict(f"an account called {ref.label!r} comes from a connection; "
                                "use one route per account, a file or a connection")
        # a file account keeps a kind once it has one ('other' is no kind): what the person set, or what the
        # first file said, survives every later import
        self.conn.execute(
            """INSERT INTO accounts (label, slug, institution, account_type, first_seen)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(label) DO UPDATE SET
                 slug = CASE WHEN accounts.account_type = 'other' THEN excluded.slug ELSE accounts.slug END,
                 institution = CASE WHEN excluded.institution != 'unknown' THEN excluded.institution ELSE accounts.institution END,
                 account_type = CASE WHEN accounts.account_type = 'other' THEN excluded.account_type ELSE accounts.account_type END,
                 first_seen = MIN(accounts.first_seen, excluded.first_seen)""",
            (ref.label, ref.slug, ref.institution, ref.account_type, first_seen),
        )
        return self.conn.execute("SELECT id FROM accounts WHERE label = ?", (ref.label,)).fetchone()[0]

    def _connected_account_id(self, ref: AccountRef, first_seen: str) -> int:
        """An account from a connection is known by its external_key, never by its label. The label is fixed when
        the account is first seen; the kind changes only while it is still a guess; a confirmed kind, a limit and
        a rate are what the person set and are never touched."""
        row = self.conn.execute("SELECT id, kind_confirmed FROM accounts WHERE external_key = ?",
                                (ref.external_key,)).fetchone()
        if row is None:
            cur = self.conn.execute(
                """INSERT INTO accounts (label, slug, institution, account_type, first_seen, external_key, origin,
                                         kind_confirmed, flows)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (self._free_label(ref.label), ref.slug, ref.institution, ref.account_type, first_seen,
                 ref.external_key, ref.origin, int(ref.kind_confirmed), ref.flows),
            )
            return cur.lastrowid
        aid = row[0]
        if not row[1]:
            self.conn.execute("UPDATE accounts SET account_type = ?, slug = ?, kind_confirmed = ? WHERE id = ?",
                              (ref.account_type, ref.slug, int(ref.kind_confirmed), aid))
        self.conn.execute(
            "UPDATE accounts SET first_seen = MIN(first_seen, ?), "
            "institution = CASE WHEN ? != 'unknown' THEN ? ELSE institution END WHERE id = ?",
            (first_seen, ref.institution, ref.institution, aid),
        )
        return aid

    def _free_label(self, label: str) -> str:
        taken = {r[0] for r in self.conn.execute("SELECT label FROM accounts WHERE label = ? OR label LIKE ?",
                                                 (label, label + " %"))}
        if label not in taken:
            return label
        n = 2
        while f"{label} {n}" in taken:
            n += 1
        return f"{label} {n}"

    def _label_of(self, aid: int) -> str:
        return self.conn.execute("SELECT label FROM accounts WHERE id = ?", (aid,)).fetchone()[0]

    def upsert_account(self, ref: AccountRef, first_seen: str) -> int:
        with self.conn:
            return self._account_id(ref, first_seen)

    def _ensure_security(
        self, symbol: str, description: str | None, asset_type: str | None, first_seen: str
    ) -> None:
        self.conn.execute(
            """INSERT INTO securities (symbol, description, asset_type, first_seen)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(symbol) DO UPDATE SET
                 description = COALESCE(excluded.description, securities.description),
                 asset_type = CASE WHEN excluded.asset_type != 'unknown' THEN excluded.asset_type ELSE securities.asset_type END,
                 first_seen = MIN(securities.first_seen, excluded.first_seen)""",
            (symbol, description, asset_type or "unknown", first_seen),
        )

    def upsert_security(
        self, symbol: str, description: str | None = None, asset_type: str | None = None,
        first_seen: str | None = None,
    ) -> None:
        with self.conn:
            self._ensure_security(symbol, description, asset_type, first_seen or today())

    def securities(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM securities ORDER BY symbol")

    def set_security_cik(self, symbol: str, cik: str | None, sec_name: str | None) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET cik = ?, sec_name = ? WHERE symbol = ?", (cik, sec_name, symbol))

    def mark_sec_fetch(self, symbol: str, when: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET last_sec_fetch = ? WHERE symbol = ?", (when, symbol))

    def mark_fund_fetch(self, symbol: str, day: str) -> None:
        """The fund was asked about on this New York day: the funds step does not ask again until the next one."""
        with self.conn:
            self.conn.execute("UPDATE securities SET last_fund_fetch = ? WHERE symbol = ?", (day, symbol))

    def mark_earnings_fetch(self, symbol: str, day: str | None) -> None:
        """The company was asked about on this New York day: the earnings step does not ask again until the next one."""
        with self.conn:
            self.conn.execute("UPDATE securities SET last_earnings_fetch = ? WHERE symbol = ?", (day, symbol))

    def set_sic(self, symbol: str, sic: int | None) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET sic = ? WHERE symbol = ?", (sic, symbol))

    def set_sector(self, symbol: str, sector: str | None, source: str | None) -> bool:
        """Set the company's sector and the words saying where it came from; True when either changed."""
        with self.conn:
            cur = self.conn.execute(
                "UPDATE securities SET sector = ?, sector_source = ? WHERE symbol = ? "
                "AND (sector IS NOT ? OR sector_source IS NOT ?)", (sector, source, symbol, sector, source))
        return cur.rowcount > 0

    def set_asset_type(self, symbol: str, asset_type: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET asset_type = ? WHERE symbol = ?", (asset_type, symbol))

    def mark_benchmarks(self, symbols: Iterable[str]) -> None:
        """Make the listed symbols the benchmarks and nothing else: missing ones are recorded as ETFs, listed ones
        of unknown type become ETFs (a known type is kept), the mark is set on them and cleared on every other marked
        row. What config.toml says wins on every sync, so removing a benchmark there unmarks it here. A benchmark is
        never parked, so a listed symbol parked before it became one is unparked. A row already as it should be is not
        written, so a repeat sync changes nothing."""
        listed = list(dict.fromkeys(symbols))
        with self.conn:
            for sym in listed:
                self.conn.execute("INSERT OR IGNORE INTO securities (symbol, asset_type, first_seen) VALUES (?, 'etf', ?)",
                                  (sym, today()))
                self.conn.execute("UPDATE securities SET asset_type = 'etf' WHERE symbol = ? AND asset_type = 'unknown'", (sym,))
            marks = ",".join("?" * len(listed))
            self.conn.execute(f"UPDATE securities SET benchmark = 0 WHERE benchmark = 1 AND symbol NOT IN ({marks})", listed)
            self.conn.executemany(
                "UPDATE securities SET benchmark = 1, parked_reason = NULL, miss_runs = 0 WHERE symbol = ? "
                "AND (benchmark = 0 OR parked_reason IS NOT NULL OR miss_runs != 0)", [(s,) for s in listed])

    # ---- parking: symbols nothing knows ----------------------------------
    def count_miss(self, symbol: str) -> int:
        """One more run in which no provider had a bar for the symbol; returns the new count."""
        with self.conn:
            self.conn.execute("UPDATE securities SET miss_runs = miss_runs + 1 WHERE symbol = ?", (symbol,))
        row = self.conn.execute("SELECT miss_runs FROM securities WHERE symbol = ?", (symbol,)).fetchone()
        return row[0] if row else 0

    def reset_miss(self, symbol: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET miss_runs = 0 WHERE symbol = ?", (symbol,))

    def park(self, symbol: str, reason: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET parked_reason = ? WHERE symbol = ?", (reason, symbol))

    def unpark(self, symbol: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE securities SET parked_reason = NULL, miss_runs = 0 WHERE symbol = ?", (symbol,))

    def is_parkable(self, symbol: str) -> bool:
        """No CIK and no row in positions_latest: nothing in the warehouse says this symbol is real. A benchmark is
        real because the config names it, so it is never parked."""
        row = self.conn.execute(
            "SELECT 1 FROM securities s WHERE s.symbol = ? AND s.cik IS NULL AND s.benchmark = 0 "
            "AND NOT EXISTS (SELECT 1 FROM positions_latest p WHERE p.symbol = s.symbol)", (symbol,)).fetchone()
        return row is not None

    # ---- positions / cash / transactions --------------------------------
    def _stale_accounts(self, snap: Snapshot) -> set[int]:
        """Account ids in this snapshot that already hold a NEWER same-day snapshot of the same source.

        A snapshot is a full statement of an account on that day, so for every
        other account the older same-source rows are deleted first (a position sold
        between two same-day exports must not linger), and rows of a newer export
        are never overwritten by an older one arriving late. The feed's sources
        (FEED_SOURCES) count as one source here: a Plaid snapshot replaces a
        same-day SnapTrade one, so no day holds both.
        """
        family = FEED_SOURCES if snap.source in FEED_SOURCES else (snap.source,)
        marks = ",".join("?" * len(family))
        refs = {p.account for p in snap.positions} | {c.account for c in snap.cash}
        stale: set[int] = set()
        for ref in refs:
            aid = self._account_id(ref, snap.as_of_date)
            newest = self.conn.execute(
                "SELECT MAX(source_fetched_at) FROM position_snapshots "
                f"WHERE as_of_date = ? AND account_id = ? AND source IN ({marks})",
                (snap.as_of_date, aid, *family),
            ).fetchone()[0]
            if newest and snap.fetched_at and snap.fetched_at < newest:
                stale.add(aid)
                continue
            self.conn.execute(
                f"DELETE FROM position_snapshots WHERE as_of_date = ? AND account_id = ? AND source IN ({marks})",
                (snap.as_of_date, aid, *family),
            )
        return stale

    def write_snapshot(self, snap: Snapshot) -> int:
        n = 0
        with self.conn:
            stale = self._stale_accounts(snap)
            for p in snap.positions:
                aid = self._account_id(p.account, snap.as_of_date)
                if aid in stale:
                    continue
                asset_type = "crypto" if p.account.account_type == "crypto" else None
                self._ensure_security(p.symbol, p.description, asset_type, snap.as_of_date)
                self.conn.execute(  # a position is proof the symbol is real
                    "UPDATE securities SET parked_reason = NULL, miss_runs = 0 WHERE symbol = ?", (p.symbol,))
                self.conn.execute(
                    """INSERT INTO position_snapshots
                       (as_of_date, account_id, symbol, quantity, price, market_value, cost_basis_total,
                        avg_cost, unrealized_pnl, source, source_fetched_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(as_of_date, account_id, symbol) DO UPDATE SET
                         quantity = excluded.quantity, price = excluded.price,
                         market_value = excluded.market_value, cost_basis_total = excluded.cost_basis_total,
                         avg_cost = excluded.avg_cost, unrealized_pnl = excluded.unrealized_pnl,
                         source = excluded.source, source_fetched_at = excluded.source_fetched_at""",
                    (snap.as_of_date, aid, p.symbol, p.quantity, p.price, p.market_value, p.cost_basis_total,
                     p.avg_cost, p.unrealized_pnl, snap.source, snap.fetched_at),
                )
                n += 1
            for c in snap.cash:
                aid = self._account_id(c.account, snap.as_of_date)
                if aid in stale:
                    continue
                self.conn.execute(
                    """INSERT INTO cash_balances (as_of_date, account_id, currency, amount, available, source)
                       VALUES (?,?,?,?,?,?)
                       ON CONFLICT(as_of_date, account_id, currency) DO UPDATE SET
                         amount = excluded.amount, available = excluded.available, source = excluded.source""",
                    (snap.as_of_date, aid, c.currency, c.amount, c.available, snap.source),
                )
                n += 1
        return n

    def latest_snapshot_date(self) -> str | None:
        row = self.conn.execute("SELECT MAX(as_of_date) FROM position_snapshots").fetchone()
        return row[0] if row else None

    def _seen_from_other_source(self, aid: int, r: TransactionRow) -> bool:
        """The same trade already stored from a different source (fee rounding may shift the amount a cent)."""
        row = self.conn.execute(
            """SELECT 1 FROM transactions
               WHERE account_id = ? AND trade_date = ? AND type = ? AND source != ?
                 AND COALESCE(symbol, '') = ? AND COALESCE(units, 0) = ?
                 AND ABS(COALESCE(amount, 0) - ?) <= 0.02
               LIMIT 1""",
            (aid, r.trade_date, r.type, r.source, r.symbol or "", r.units or 0, r.amount or 0),
        ).fetchone()
        return row is not None

    def _retype_other_twin(self, legacy_key: str, key: str, r: TransactionRow) -> bool:
        """A `transfer` row whose feed once sent it under a type this code stored as `other` (Plaid's export wrote
        Fidelity's "TRANSFERRED ..." as OTHER before it named it): that stored row becomes the transfer, re-keyed
        the way it is keyed today, so the money is never stored twice. `legacy_key` is the row's key as `other`
        (with its "#n", if any). When both are stored already the `other` copy goes. True when a twin was found
        (nothing is left to insert). Same source only: another feed's `other` row is never touched."""
        twin = self.conn.execute("SELECT id FROM transactions WHERE dedupe_key = ? AND source = ? AND type = 'other'",
                                 (legacy_key, r.source)).fetchone()
        if twin is None:
            return False
        if self.conn.execute("SELECT 1 FROM transactions WHERE dedupe_key = ?", (key,)).fetchone():
            self.conn.execute("DELETE FROM transactions WHERE id = ?", (twin[0],))
        else:
            self.conn.execute("UPDATE transactions SET type = 'transfer', description = ?, dedupe_key = ? WHERE id = ?",
                              (r.description, key, twin[0]))
        return True

    def write_transactions(self, rows: Iterable[TransactionRow]) -> int:
        n = 0
        # identical rows in one batch are separate transactions (three $100 deposits in a day): the second and
        # third get "#2", "#3"; the first keeps the plain key, so rows stored before this rule still match
        repeats: Counter[str] = Counter()
        sources: dict[str, str] = {}
        with self.conn:
            for r in rows:
                aid = self._account_id(r.account, r.trade_date)
                if r.symbol:
                    self._ensure_security(r.symbol, None, None, r.trade_date)
                label = self._label_of(aid) if r.account.external_key else r.account.label
                base = key = dedupe_key(label, r.trade_date, r.type, r.symbol, r.units, r.amount)
                repeats[base] += 1
                sources.setdefault(base, r.source)
                if repeats[base] > 1:
                    key = f"{base}#{repeats[base]}"
                if self._seen_from_other_source(aid, r):
                    continue
                if r.type == "transfer" and self._retype_other_twin(
                        dedupe_key(label, r.trade_date, "other", r.symbol, r.units, r.amount) + key[len(base):],
                        key, r):
                    continue
                cur = self.conn.execute(
                    """INSERT OR IGNORE INTO transactions
                       (account_id, trade_date, settlement_date, type, symbol, units, price, amount, fee,
                        description, source, dedupe_key)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (aid, r.trade_date, r.settlement_date, r.type, r.symbol, r.units, r.price, r.amount,
                     r.fee, r.description, r.source, key),
                )
                n += cur.rowcount
                if not cur.rowcount and r.description:
                    # a stored row gains a tag its feed began sending (an IRA contribution's tax year): only a
                    # description that is the stored one plus more words is taken, never a different one
                    self.conn.execute(
                        "UPDATE transactions SET description = ? WHERE dedupe_key = ? AND source = ? "
                        "AND description != '' AND substr(?, 1, length(description) + 1) = description || ' '",
                        (r.description, key, r.source, r.description))
            # a file holds every transaction of the days it spans, so a repeat it no longer sends (SnapTrade once
            # sent a Webull deposit twice) loses its surplus "#n" rows — this source's only
            for base, count in repeats.items():
                self.conn.execute(
                    """DELETE FROM transactions
                       WHERE source = ? AND dedupe_key LIKE ? AND CAST(substr(dedupe_key, ?) AS INTEGER) > ?""",
                    (sources[base], f"{base}#%", len(base) + 2, count),
                )
        return n

    # ---- connections --------------------------------------------------------
    def connection(self, name: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM connections WHERE name = ?", (name,)).fetchone()

    def connections(self, active_only: bool = False) -> list[sqlite3.Row]:
        where = " WHERE removed_at IS NULL" if active_only else ""
        return self.query(f"SELECT * FROM connections{where} ORDER BY name")

    def save_connection(self, name: str, key_ref: str, when: str) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO connections (name, key_ref, created_at) VALUES (?,?,?)
                   ON CONFLICT(name) DO UPDATE SET key_ref = excluded.key_ref, created_at = excluded.created_at,
                     removed_at = NULL, last_error = '', last_fetch_at = NULL, last_ok_at = NULL""",
                (name, key_ref, when),
            )

    def mark_connection(self, name: str, *, fetched_at: str, ok: bool, error: str = "") -> None:
        with self.conn:
            if ok:
                self.conn.execute("UPDATE connections SET last_fetch_at = ?, last_ok_at = ?, last_error = '' "
                                  "WHERE name = ?", (fetched_at, fetched_at, name))
            else:
                self.conn.execute("UPDATE connections SET last_fetch_at = ?, last_error = ? WHERE name = ?",
                                  (fetched_at, error[:1000], name))

    def remove_connection(self, name: str, when: str) -> bool:
        with self.conn:
            cur = self.conn.execute("UPDATE connections SET removed_at = ? WHERE name = ? AND removed_at IS NULL",
                                    (when, name))
            return cur.rowcount > 0

    def accounts_of(self, origin: str) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM accounts WHERE origin = ?", (origin,)).fetchone()[0]

    def newest_activity_dates(self, origin: str) -> dict[str, str]:
        """The newest stored activity per connected account of an origin, by external_key."""
        return {r[0]: r[1] for r in self.query(
            "SELECT a.external_key, MAX(t.trade_date) FROM transactions t JOIN accounts a ON a.id = t.account_id "
            "WHERE a.origin = ? AND a.external_key IS NOT NULL GROUP BY a.external_key", (origin,))}

    # ---- what the person sets about an account ---------------------------------
    def accounts_overview(self) -> list[sqlite3.Row]:
        return self.query("SELECT id, label, institution, account_type, kind_confirmed, credit_limit, rate_pct, "
                          "origin, flows FROM accounts ORDER BY label")

    def set_account(self, label: str, *, kind: str | None = None, credit_limit: float | None = None,
                    rate_pct: float | None = None) -> bool:
        """What the person says about an account; a sync never changes it afterwards. False when no account has
        that label."""
        sets: list[str] = []
        params: list[object] = []
        if kind is not None:
            sets += ["account_type = ?", "slug = ?", "kind_confirmed = 1"]
            params += [kind, slug_for(kind)]
        if credit_limit is not None:
            sets.append("credit_limit = ?")
            params.append(float(credit_limit))
        if rate_pct is not None:
            sets.append("rate_pct = ?")
            params.append(float(rate_pct))
        if not sets:
            return self.conn.execute("SELECT 1 FROM accounts WHERE label = ?", (label,)).fetchone() is not None
        with self.conn:
            cur = self.conn.execute(f"UPDATE accounts SET {', '.join(sets)} WHERE label = ?", (*params, label))
            return cur.rowcount > 0

    # ---- prices -----------------------------------------------------------
    def last_price_date(self, symbol: str) -> str | None:
        return self.conn.execute("SELECT MAX(date) FROM prices WHERE symbol = ?", (symbol,)).fetchone()[0]

    def newest_fidelity_fetch(self) -> str | None:
        """The newest fetch time of any Fidelity positions snapshot (UTC, as the export wrote it)."""
        return self.conn.execute(
            "SELECT MAX(p.source_fetched_at) FROM position_snapshots p JOIN accounts a ON a.id = p.account_id "
            "WHERE a.institution = 'fidelity'").fetchone()[0]

    def fill_missing_dividend(self, symbol: str, day: str, amount: float) -> bool:
        """Set the stored row's dividend when it has none; True when a row changed."""
        with self.conn:
            cur = self.conn.execute("UPDATE prices SET dividend = ? WHERE symbol = ? AND date = ? "
                                    "AND COALESCE(dividend, 0) = 0", (amount, symbol, day))
        return cur.rowcount > 0

    def last_final_price_date(self, symbol: str) -> str | None:
        """The newest day the symbol has a final close for (a bar fetched before its close does not count)."""
        return self.conn.execute("SELECT MAX(date) FROM prices WHERE symbol = ? AND final = 1",
                                 (symbol,)).fetchone()[0]

    def asset_types(self) -> dict[str, str]:
        """symbol -> its asset type ('' when not known)."""
        return {s: t or "" for s, t in self.conn.execute("SELECT symbol, asset_type FROM securities").fetchall()}

    def write_prices(self, symbol: str, bars: Iterable[PriceBar], source: str, *,
                     fetched_at: datetime | None = None) -> int:
        """Upsert bars. fetched_at says when they were fetched: a bar fetched before its close is not final
        (a later fetch overwrites it). None = the caller doesn't know the time, so the bars are written final."""
        bars = list(bars)
        stamp = fetched_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if fetched_at else None
        with self.conn:
            self.conn.executemany(
                """INSERT INTO prices (symbol, date, close, adj_close, dividend, split_factor, source, final, fetched_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(symbol, date) DO UPDATE SET
                     close = excluded.close, adj_close = excluded.adj_close, dividend = excluded.dividend,
                     split_factor = excluded.split_factor, source = excluded.source,
                     final = excluded.final, fetched_at = excluded.fetched_at""",
                [(symbol, b.date, b.close, b.adj_close, b.dividend, b.split_factor, source,
                  1 if fetched_at is None or is_final(b.date, fetched_at) else 0, stamp) for b in bars],
            )
            if bars:
                self.conn.execute("UPDATE securities SET price_source = ? WHERE symbol = ?", (source, symbol))
        return len(bars)

    # ---- daily bars (Alpaca, for charts) ------------------------------------
    def daily_bars_last(self, symbol: str) -> str | None:
        row = self.conn.execute("SELECT MAX(date) FROM daily_bars WHERE symbol = ?", (symbol,)).fetchone()
        return row[0] if row else None

    def daily_bars_closes(self, symbol: str, since: str) -> dict[str, float]:
        """The symbol's FINAL closes from `since`: a bar stored mid-session is no history a split could restate."""
        return dict(self.conn.execute("SELECT date, close FROM daily_bars WHERE symbol = ? AND date >= ? AND final = 1",
                                      (symbol, since)).fetchall())

    def daily_bars_final(self, symbol: str) -> list[tuple[str, float, float, float, float]]:
        """The symbol's final bars, ascending, as (date, open, high, low, close): what derive/levels.py reads (a bar
        fetched before its session's close is not final and is left out)."""
        return [tuple(r) for r in self.conn.execute(
            "SELECT date, open, high, low, close FROM daily_bars WHERE symbol = ? AND final = 1 ORDER BY date",
            (symbol,)).fetchall()]

    @staticmethod
    def _daily_bar_rows(symbol: str, rows, source: str, fetched_at: datetime) -> list[tuple]:
        stamp = fetched_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return [(symbol, d, o, h, l, c, v, vw, n, source, 1 if is_final(d, fetched_at) else 0, stamp)
                for d, o, h, l, c, v, vw, n in rows]

    _DAILY_BARS_INSERT = """INSERT INTO daily_bars (symbol, date, open, high, low, close, volume, vwap, trades, source,
                              final, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                            ON CONFLICT(symbol, date) DO UPDATE SET open = excluded.open, high = excluded.high,
                              low = excluded.low, close = excluded.close, volume = excluded.volume,
                              vwap = excluded.vwap, trades = excluded.trades, source = excluded.source,
                              final = excluded.final, fetched_at = excluded.fetched_at"""

    def write_daily_bars(self, symbol: str, rows, source: str, fetched_at: datetime) -> int:
        """Upsert (date, open, high, low, close, volume, vwap, trades) rows; a bar fetched before its close is not
        final and a later run overwrites it."""
        rows = self._daily_bar_rows(symbol, rows, source, fetched_at)
        with self.conn:
            self.conn.executemany(self._DAILY_BARS_INSERT, rows)
        return len(rows)

    def replace_daily_bars(self, symbol: str, rows, source: str, fetched_at: datetime) -> int:
        """A symbol's whole history, replaced in one transaction (a split restated it)."""
        rows = self._daily_bar_rows(symbol, rows, source, fetched_at)
        with self.conn:
            self.conn.execute("DELETE FROM daily_bars WHERE symbol = ?", (symbol,))
            self.conn.executemany(self._DAILY_BARS_INSERT, rows)
        return len(rows)

    # ---- macro (FRED) -----------------------------------------------------
    def write_macro(self, obs: Iterable[MacroObservation], fetched_at: str) -> int:
        """Upsert; a revision overwrites its row. A row whose value did not change is left alone (fetched_at
        included), so a run with nothing new changes nothing. Returns the rows inserted or revised."""
        obs = list(obs)
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                """INSERT INTO macro_observations (series_id, obs_date, value, fetched_at) VALUES (?,?,?,?)
                   ON CONFLICT(series_id, obs_date) DO UPDATE SET
                     value = excluded.value, fetched_at = excluded.fetched_at
                   WHERE macro_observations.value IS NOT excluded.value""",
                [(o.series_id, o.obs_date, o.value, fetched_at) for o in obs],
            )
        return self.conn.total_changes - before

    def macro_series(self, series_id: str) -> list[tuple[str, float]]:
        """One series' (obs_date, value) rows, oldest first."""
        return [(r[0], r[1]) for r in self.query(
            "SELECT obs_date, value FROM macro_observations WHERE series_id = ? ORDER BY obs_date", (series_id,))]

    def macro_series_has_rows(self, series_id: str) -> bool:
        return bool(self.query("SELECT 1 FROM macro_observations WHERE series_id = ? LIMIT 1", (series_id,)))

    def macro_series_last_date(self, series_id: str) -> str | None:
        """The date of the series' newest stored observation; None when it has none."""
        return self.query("SELECT MAX(obs_date) FROM macro_observations WHERE series_id = ?", (series_id,))[0][0]

    # ---- market history (migration 0048; collectors/market_history.py, derive/market_history.py) ----------------
    def write_index_closes(self, symbol: str, closes: Iterable[IndexClose], fetched_at: str) -> int:
        """Upsert an index's closes, as write_macro does: a revised close overwrites its row, a close that did not
        change is left alone (fetched_at included). Returns the rows inserted or revised."""
        closes = list(closes)
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                """INSERT INTO market_index_closes (symbol, date, close, fetched_at) VALUES (?,?,?,?)
                   ON CONFLICT(symbol, date) DO UPDATE SET
                     close = excluded.close, fetched_at = excluded.fetched_at
                   WHERE market_index_closes.close IS NOT excluded.close""",
                [(symbol, c.date, c.close, fetched_at) for c in closes],
            )
        return self.conn.total_changes - before

    def index_closes(self, symbol: str) -> list[tuple[str, float]]:
        """The index's (date, close) rows, oldest first."""
        return [(r[0], r[1]) for r in self.query(
            "SELECT date, close FROM market_index_closes WHERE symbol = ? ORDER BY date", (symbol,))]

    def index_last_date(self, symbol: str) -> str | None:
        """The date of the index's newest stored close; None when it has none."""
        return self.query("SELECT MAX(date) FROM market_index_closes WHERE symbol = ?", (symbol,))[0][0]

    def index_first_date(self, symbol: str) -> str | None:
        """The date of the index's oldest stored close; None when it has none."""
        return self.query("SELECT MIN(date) FROM market_index_closes WHERE symbol = ?", (symbol,))[0][0]

    def write_shiller(self, rows: Iterable[ShillerMonth], fetched_at: str) -> int:
        """Upsert Shiller's months by the same rule: a month any of whose five figures changed (one filled in or
        emptied counts) is overwritten, a month whose figures did not change is left alone (fetched_at included).
        Returns the months inserted or revised."""
        rows = list(rows)
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                """INSERT INTO shiller_monthly (month, price, dividend, earnings, cpi, cape, fetched_at)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(month) DO UPDATE SET
                     price = excluded.price, dividend = excluded.dividend, earnings = excluded.earnings,
                     cpi = excluded.cpi, cape = excluded.cape, fetched_at = excluded.fetched_at
                   WHERE shiller_monthly.price IS NOT excluded.price
                      OR shiller_monthly.dividend IS NOT excluded.dividend
                      OR shiller_monthly.earnings IS NOT excluded.earnings
                      OR shiller_monthly.cpi IS NOT excluded.cpi
                      OR shiller_monthly.cape IS NOT excluded.cape""",
                [(m.month, m.price, m.dividend, m.earnings, m.cpi, m.cape, fetched_at) for m in rows],
            )
        return self.conn.total_changes - before

    def shiller_rows(self) -> list[ShillerMonth]:
        """Every stored month of Shiller's file, oldest first."""
        return [ShillerMonth(*r) for r in self.query(
            "SELECT month, price, dividend, earnings, cpi, cape FROM shiller_monthly ORDER BY month")]

    def shiller_last_month(self) -> str | None:
        """The newest stored month of Shiller's file ("YYYY-MM"); None with no row."""
        return self.query("SELECT MAX(month) FROM shiller_monthly")[0][0]

    def replace_market_history(self, tables: dict[str, dict]) -> int:
        """Make each named derived table exactly its rows: `tables` is table -> {key -> row}, the columns and the key
        as HISTORY_TABLES gives them (_replace_exact: a row already right is not written, a key no longer wanted is
        deleted). A table not named keeps its rows. ValueError, nothing replaced, when a name is not in
        HISTORY_TABLES. Returns how many rows the named tables hold."""
        unknown = sorted(set(tables) - set(HISTORY_TABLES))
        if unknown:
            raise ValueError(f"not a market history table: {', '.join(unknown)}")
        return sum(self._replace_exact(table, *HISTORY_TABLES[table], want) for table, want in tables.items())

    # ---- fund snapshots ---------------------------------------------------
    def write_fund_snapshot(self, snap: FundSnapshot, fetched_at: str) -> int:
        """Upsert the fund's row for its day. A row whose figures and source are unchanged is left alone (fetched_at
        included), so a repeat run changes nothing. Returns 1 when a row was inserted or changed, else 0."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.execute(
                """INSERT INTO fund_snapshots
                     (symbol, date, trailing_pe, forward_pe, dividend_yield, expense_ratio, source, fetched_at)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(symbol, date) DO UPDATE SET
                     trailing_pe = excluded.trailing_pe, forward_pe = excluded.forward_pe,
                     dividend_yield = excluded.dividend_yield, expense_ratio = excluded.expense_ratio,
                     source = excluded.source, fetched_at = excluded.fetched_at
                   WHERE fund_snapshots.trailing_pe IS NOT excluded.trailing_pe
                      OR fund_snapshots.forward_pe IS NOT excluded.forward_pe
                      OR fund_snapshots.dividend_yield IS NOT excluded.dividend_yield
                      OR fund_snapshots.expense_ratio IS NOT excluded.expense_ratio
                      OR fund_snapshots.source IS NOT excluded.source""",
                (snap.symbol, snap.date, snap.trailing_pe, snap.forward_pe, snap.dividend_yield, snap.expense_ratio,
                 snap.source, fetched_at))
        return 1 if self.conn.total_changes > before else 0

    def fund_snapshot_before(self, symbol: str, day: str) -> str | None:
        """The fund's newest snapshot day before `day`, or None. A row is written only when Yahoo gave a figure, so a
        day here is a day Yahoo had some."""
        row = self.conn.execute("SELECT MAX(date) FROM fund_snapshots WHERE symbol = ? AND date < ?",
                                (symbol, day)).fetchone()
        return row[0] if row else None

    def fund_snapshot_rows(self, symbol: str) -> list[dict]:
        """The fund's snapshots, ascending by day: date, trailing_pe, dividend_yield, expense_ratio, source, fetched_at."""
        return [dict(r) for r in self.query(
            "SELECT date, trailing_pe, dividend_yield, expense_ratio, source, fetched_at FROM fund_snapshots "
            "WHERE symbol = ? ORDER BY date", (symbol,))]

    # ---- earnings -----------------------------------------------------------
    _EARNINGS_COLUMNS = ("symbol, report_date, time_of_day, accession, eps_expected, eps_reported, surprise_pct, "
                         "date_source, time_source, eps_source")

    def earnings_events_of(self, symbol: str) -> list[EarningsEvent]:
        rows = self.query(f"SELECT {self._EARNINGS_COLUMNS} FROM earnings_events WHERE symbol = ? ORDER BY report_date",
                          (symbol,))
        return [EarningsEvent(*row) for row in rows]

    def replace_earnings(self, symbol: str, events: Iterable[EarningsEvent]) -> int:
        """Make the company's stored events exactly `events`. Nothing is written when they already are, so a repeat
        run changes nothing. Returns the rows added, removed or changed (a changed row counts once)."""
        old = {e.report_date: e for e in self.earnings_events_of(symbol)}
        new = {e.report_date: e for e in events}
        gone = [day for day, e in old.items() if new.get(day) != e]
        put = [e for day, e in new.items() if old.get(day) != e]
        if not gone and not put:
            return 0
        with self.conn:
            self.conn.executemany("DELETE FROM earnings_events WHERE symbol = ? AND report_date = ?",
                                  [(symbol, day) for day in gone])
            self.conn.executemany(
                f"INSERT INTO earnings_events ({self._EARNINGS_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(symbol, e.report_date, e.time_of_day, e.accession, e.eps_expected, e.eps_reported, e.surprise_pct,
                  e.date_source, e.time_source, e.eps_source) for e in put])
        return len(set(gone) | {e.report_date for e in put})

    def write_estimates(self, symbol: str, day: str, estimates: Iterable[Estimate], fetched_at: str,
                        source: str = "yfinance") -> int:
        """Upsert the company's estimate rows for the day, one per period. A row whose figures and source are unchanged
        is left alone (fetched_at included), so a repeat run changes nothing. Returns the rows inserted or changed."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                """INSERT INTO estimate_snapshots
                     (symbol, date, period, eps_avg, eps_low, eps_high, analysts, source, fetched_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(symbol, date, period) DO UPDATE SET
                     eps_avg = excluded.eps_avg, eps_low = excluded.eps_low, eps_high = excluded.eps_high,
                     analysts = excluded.analysts, source = excluded.source, fetched_at = excluded.fetched_at
                   WHERE estimate_snapshots.eps_avg IS NOT excluded.eps_avg
                      OR estimate_snapshots.eps_low IS NOT excluded.eps_low
                      OR estimate_snapshots.eps_high IS NOT excluded.eps_high
                      OR estimate_snapshots.analysts IS NOT excluded.analysts
                      OR estimate_snapshots.source IS NOT excluded.source""",
                [(symbol, day, e.period, e.eps_avg, e.eps_low, e.eps_high, e.analysts, source, fetched_at)
                 for e in estimates])
        return self.conn.total_changes - before

    def write_current_reports(self, reports: Iterable[CurrentReport]) -> int:
        """Keep the 8-Ks as first stored: a filing already stored (by accession) is left alone. Returns the rows new."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO current_reports (accession, cik, form, filed, items) VALUES (?,?,?,?,?)",
                [(r.accession, r.cik, r.form, r.filed, ",".join(r.items)) for r in reports])
        return self.conn.total_changes - before

    def current_reports_of(self, cik: str, start: str, end: str) -> list[CurrentReport]:
        """The company's stored 8-Ks filed in [start, end], oldest first (then accession)."""
        rows = self.query("SELECT cik, accession, form, filed, items FROM current_reports "
                          "WHERE cik = ? AND filed >= ? AND filed <= ? ORDER BY filed, accession", (cik, start, end))
        return [CurrentReport(r["cik"], r["accession"], r["form"], r["filed"],
                              tuple(part for part in r["items"].split(",") if part)) for r in rows]

    def write_headlines(self, rows: Iterable[Headline], first_seen: str) -> int:
        """Keep the headlines as first stored (key: symbol, date, title). Returns the rows new."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                """INSERT OR IGNORE INTO news_headlines
                     (symbol, date, title, outlet, url, published, feed_as_of, first_seen) VALUES (?,?,?,?,?,?,?,?)""",
                [(h.symbol, h.date, h.title, h.outlet, h.url, h.published, h.feed_as_of, first_seen) for h in rows])
        return self.conn.total_changes - before

    def headlines_of(self, symbol: str, start: str, end: str) -> list[Headline]:
        """The symbol's stored headlines dated in [start, end], oldest first, then by title."""
        rows = self.query("SELECT symbol, date, title, outlet, url, published, feed_as_of FROM news_headlines "
                          "WHERE symbol = ? AND date >= ? AND date <= ? ORDER BY date, title", (symbol, start, end))
        return [Headline(*r) for r in rows]

    def estimates_before(self, symbol: str, day: str) -> str | None:
        """The company's last estimate snapshot day before `day` when that day holds at least one figure, else None."""
        row = self.conn.execute(
            "SELECT date FROM estimate_snapshots WHERE symbol = ? AND date = "
            "(SELECT MAX(date) FROM estimate_snapshots WHERE symbol = ? AND date < ?) "
            "AND (eps_avg IS NOT NULL OR eps_low IS NOT NULL OR eps_high IS NOT NULL) LIMIT 1",
            (symbol, symbol, day)).fetchone()
        return row[0] if row else None

    # ---- SEC --------------------------------------------------------------
    def write_sec_facts(self, cik: str, facts: Iterable[Fact]) -> int:
        facts = list(facts)
        with self.conn:
            self.conn.executemany(
                """INSERT INTO sec_facts
                   (cik, taxonomy, concept, unit, period_start, period_end, value, fy, fp, form, filed, accn, frame)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(cik, taxonomy, concept, unit, period_start, period_end, accn) DO UPDATE SET
                     value = excluded.value, fy = excluded.fy, fp = excluded.fp, form = excluded.form,
                     filed = excluded.filed, frame = excluded.frame""",
                [(cik, f.taxonomy, f.concept, f.unit, f.period_start, f.period_end, f.value, f.fy, f.fp,
                  f.form, f.filed, f.accn, f.frame) for f in facts],
            )
        return len(facts)

    def reports_read(self, cik: str, reader: int) -> set[str]:
        """The accession numbers of the company's own reports already read by this version of the reader."""
        return {r[0] for r in self.query("SELECT accession FROM report_documents WHERE cik = ? AND reader >= ?",
                                         (cik, reader))}

    def write_report(self, cik: str, accession: str, form: str, filed: str, document: str, facts: Iterable[Fact],
                     problem: str | None, reader: int, at: datetime) -> None:
        """One read report: its figures in place of any an older reader took from it, and the note that it was read."""
        facts = list(facts)
        with self.conn:
            self.conn.execute("DELETE FROM report_facts WHERE cik = ? AND accn = ?", (cik, accession))
            self.conn.executemany(
                "INSERT INTO report_facts (cik, concept, unit, period_start, period_end, value, fy, fp, form, filed, accn) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(cik, f.concept, f.unit, f.period_start, f.period_end, f.value, f.fy, f.fp, f.form, f.filed, f.accn)
                 for f in facts])
            self.conn.execute(
                "INSERT OR REPLACE INTO report_documents (cik, accession, form, filed, document, facts, problem, reader, "
                "read_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (cik, accession, form, filed, document, len(facts), problem, reader,
                 at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))

    def has_report_facts(self, cik: str) -> bool:
        return bool(self.query("SELECT 1 FROM report_facts WHERE cik = ? LIMIT 1", (cik,)))

    def share_count_facts(self, concepts: Iterable[str]) -> list[tuple]:
        """(cik, concept, period_start, period_end, value, filed, accn) of every us-gaap share-count fact over a
        period (`unit` shares) of the named concepts: what derive/share_splits.py reads splits from."""
        concepts = list(concepts)
        return [tuple(r) for r in self.query(
            "SELECT cik, concept, period_start, period_end, value, filed, accn FROM sec_facts "
            "WHERE taxonomy = 'us-gaap' AND unit = 'shares' AND period_start != '' "
            f"AND concept IN ({', '.join('?' * len(concepts))}) ORDER BY cik, concept, period_start, period_end, filed",
            tuple(concepts))]

    def replace_share_splits(self, events: dict, steps: dict) -> int:
        """Make share_splits_raw exactly `events` (cik -> derive/share_splits.Event list) and share_split_factors_raw
        exactly `steps` (cik -> (filed_after, filed_through, factor) list). Returns how many events it holds."""
        cols = ("cik", "first_new_filed", "ratio", "last_old_filed", "evidence", "period_end", "old_value", "old_accn",
                "new_value", "new_accn")
        want = {(cik, e.first_new_filed, e.ratio): (cik, e.first_new_filed, e.ratio, e.last_old_filed, e.evidence,
                                                     e.example.old.end, e.example.old.value, e.example.old.accn,
                                                     e.example.new.value, e.example.new.accn)
                for cik, found in events.items() for e in found}
        self._replace_exact("share_split_factors_raw", ("cik", "filed_through", "filed_after", "factor"), 2,
                            {(cik, through): (cik, through, after, factor)
                             for cik, rows in steps.items() for after, through, factor in rows})
        return self._replace_exact("share_splits_raw", cols, 3, want)

    def ciks_with_facts(self) -> list[str]:
        return [r[0] for r in self.query("SELECT cik FROM sec_facts UNION SELECT cik FROM report_facts ORDER BY cik")]

    def facts_for(self, cik: str) -> list[Fact]:
        rows = self.query(
            "SELECT taxonomy, concept, unit, period_start, period_end, value, fy, fp, form, filed, accn, frame "
            "FROM sec_facts WHERE cik = ? "
            "UNION ALL SELECT 'report', concept, unit, period_start, period_end, value, fy, fp, form, filed, accn, NULL "
            "FROM report_facts WHERE cik = ?", (cik, cik),
        )
        return [Fact(*tuple(r)) for r in rows]

    def replace_line_items(self, cik: str, items: Iterable[LineItem]) -> int:
        items = list(items)
        with self.conn:
            self.conn.execute("DELETE FROM financial_line_items WHERE cik = ?", (cik,))
            self.conn.executemany(
                """INSERT INTO financial_line_items
                   (cik, line_item, period_kind, period_start, period_end, fiscal_year, fiscal_quarter,
                    value, concept, filed, accn, is_derived, first_filed)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [(cik, i.line_item, i.period_kind, i.period_start, i.period_end, i.fiscal_year,
                  i.fiscal_quarter, i.value, i.concept, i.filed, i.accn, int(i.is_derived),
                  i.first_filed or i.filed) for i in items],
            )
        return len(items)

    def concept_rules(self) -> list[ConceptRule]:
        rows = self.query(
            "SELECT line_item, statement, kind, taxonomy, concept, priority FROM concept_map "
            "ORDER BY line_item, priority"
        )
        return [ConceptRule(*tuple(r)) for r in rows]

    # ---- bookkeeping --------------------------------------------------------
    def file_seen(self, sha256: str) -> bool:
        return self.conn.execute("SELECT 1 FROM ingested_files WHERE sha256 = ?", (sha256,)).fetchone() is not None

    def record_file(self, sha256: str, path: str, kind: str, rows: int, at: str | None = None) -> None:
        """Note a file as read, stamped `at` (now when not given). The same content read again replaces its row, so
        its stamp moves to the newest read."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO ingested_files (sha256, path, kind, ingested_at, rows) VALUES (?,?,?,?,?)",
                (sha256, path, kind, at or utcnow(), rows),
            )

    def last_file_at(self, kind: str) -> str | None:
        """When a file of this kind was last read (the newest ingested_at); None when none was. Unlike a table's
        fetched_at it moves on every read, one that changed no row included."""
        return self.query("SELECT MAX(ingested_at) FROM ingested_files WHERE kind = ?", (kind,))[0][0]

    def log_run(
        self, run_id: str, step: str, status: str, rows_written: int, message: str,
        started_at: str, finished_at: str, origin: str = "manual",
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO sync_runs (run_id, step, started_at, finished_at, status, rows_written, message, origin) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_id, step, started_at, finished_at, status, rows_written, message[:4000], origin),
            )

    def counts(self) -> dict[str, int]:
        return {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES}

    # ---- what the console shows -------------------------------------------
    def sync_status(self) -> list[sqlite3.Row]:
        """The last run of every step (the sync_status view)."""
        return self.query("SELECT * FROM sync_status ORDER BY step")

    def recent_run_rows(self, limit: int = 50) -> list[sqlite3.Row]:
        """Every step row of the newest `limit` runs, oldest row first (the caller groups by run_id)."""
        return self.query(
            """SELECT * FROM sync_runs
               WHERE run_id IN (SELECT run_id FROM (SELECT run_id, MAX(id) AS last_id FROM sync_runs
                                                    GROUP BY run_id ORDER BY last_id DESC LIMIT ?))
               ORDER BY id""", (limit,))

    def run_steps(self, run_id: str) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM sync_runs WHERE run_id = ? ORDER BY id", (run_id,))

    def source_facts(self) -> dict:
        """Where the data came from, in one batch: ingested files per kind, price and SEC coverage, accounts per
        origin, and the active connections."""
        ingested = {r["kind"]: {"count": r["n"], "last": r["last"]} for r in self.query(
            "SELECT kind, COUNT(*) AS n, MAX(ingested_at) AS last FROM ingested_files GROUP BY kind")}
        p = self.query("SELECT COUNT(DISTINCT symbol) AS symbols, MAX(date) AS latest FROM prices")[0]
        # asked every two seconds by the console: companies from the small securities table, the newest filing
        # from the index on sec_facts(filed), never a scan of every fact
        companies = self.query("SELECT COUNT(DISTINCT cik) AS n FROM securities "
                               "WHERE cik IS NOT NULL AND last_sec_fetch IS NOT NULL")[0]["n"]
        latest_filed = self.query("SELECT MAX(filed) AS latest FROM sec_facts")[0]["latest"]
        by_origin = {r["origin"]: r["n"] for r in self.query(
            "SELECT origin, COUNT(*) AS n FROM accounts GROUP BY origin")}
        return {
            "ingested": ingested,
            "prices": {"symbols": p["symbols"], "latest": p["latest"]},
            "sec": {"companies": companies, "latest_filed": latest_filed},
            "accounts_by_origin": by_origin,
            "parked": [(r["symbol"], r["parked_reason"]) for r in self.query(
                "SELECT symbol, parked_reason FROM securities WHERE parked_reason IS NOT NULL ORDER BY symbol")],
            "connections": [dict(r) for r in self.connections(active_only=True)],
        }

    # ---- derived data (rebuilt from scratch by the derive step) --------------
    def replace_rows(self, table: str, columns: tuple[str, ...], rows: Iterable[tuple]) -> int:
        rows = list(rows)
        cols, marks = ", ".join(columns), ", ".join("?" for _ in columns)
        with self.conn:
            self.conn.execute(f"DELETE FROM {table}")
            self.conn.executemany(f"INSERT INTO {table} ({cols}) VALUES ({marks})", rows)
        return len(rows)

    def prices_series(self, symbol: str, *,
                      final_only: bool = False) -> list[tuple[str, float, float, float, str, str | None]]:
        """Daily bars, ascending: (date, close, dividend, split_factor, source, fetched_at), the last two so a reader
        can put a yfinance close back on its traded basis (`derive/adjust.traded_closes`). The default keeps
        everything stored (the cockpit's prices.json); final_only drops a bar still waiting for its close, which is
        what a valuation must not use."""
        where = " AND final = 1" if final_only else ""
        return [tuple(r) for r in self.query(
            f"SELECT date, close, dividend, split_factor, source, fetched_at FROM prices WHERE symbol = ?{where} "
            "ORDER BY date", (symbol,))]

    def ttm_by_cik(self) -> dict[str, list[dict]]:
        """Every company's financials_ttm rows as valuation.build reads them, by cik. `shares_filed` is the day the
        filing that states the row's share count came out (the count's in-force filing, so a restated count's later
        one): `shares_outstanding`'s, else `shares_diluted`'s, as build picks between them."""
        filed: dict[tuple[str, str], dict[str, str]] = {}
        for r in self.query("SELECT cik, period_end, line_item, filed FROM financial_line_items WHERE period_kind = "
                            "'quarter' AND line_item IN ('shares_outstanding', 'shares_diluted') AND value > 0"):
            filed.setdefault((r["cik"], r["period_end"]), {})[r["line_item"]] = r["filed"]
        out: dict[str, list[dict]] = {}
        for r in self.query(
            "SELECT cik, period_end, available_from, revenue, net_income, ocf, fcf, eps_diluted, "
            "shares_outstanding, shares_diluted FROM financials_ttm ORDER BY cik, available_from, period_end"
        ):
            row = dict(r)
            on = filed.get((r["cik"], r["period_end"]), {})
            row["shares_filed"] = on.get("shares_outstanding" if r["shares_outstanding"] else "shares_diluted")
            out.setdefault(r["cik"], []).append(row)
        return out

    def securities_with_cik(self) -> list[tuple[str, str, str]]:
        return [(r[0], r[1], r[2]) for r in self.query(
            "SELECT symbol, cik, asset_type FROM securities WHERE cik IS NOT NULL ORDER BY symbol")]

    # The feed (SnapTrade, then Plaid) usually re-syncs the broker once a day, early, so whatever time the
    # export ran its positions are most likely start-of-day: report it as a pre-open time. A CSV
    # export is live but carries no time, so it stays None (post-open). Either way this is only
    # the replay's guess: a statement's own units and cash decide what it holds (derive/history.py).
    _FEED_PRE_OPEN = "1970-01-01T00:00:00Z"

    def snapshot_fetch_times(self) -> dict[tuple[str, int], str | None]:
        out: dict[tuple[str, int], str | None] = {}
        for r in self.query(
            "SELECT as_of_date, account_id, MAX(source) AS source, MAX(source_fetched_at) AS fetched "
            "FROM position_snapshots GROUP BY 1, 2"
        ):
            out[(r[0], r[1])] = self._FEED_PRE_OPEN if r[2] in FEED_SOURCES else r[3]
        return out

    def transactions_for_replay(self) -> list[dict]:
        return [dict(r) for r in self.query(
            "SELECT id, account_id, trade_date, type, symbol, units, price, amount FROM transactions "
            "ORDER BY trade_date, id")]

    def snapshot_units(self) -> dict[tuple[str, int], dict[str, float]]:
        out: dict[tuple[str, int], dict[str, float]] = {}
        for r in self.query("SELECT as_of_date, account_id, symbol, quantity FROM position_snapshots"):
            out.setdefault((r[0], r[1]), {})[r[2]] = r[3]
        for r in self.query("SELECT DISTINCT as_of_date, account_id FROM cash_balances"):
            out.setdefault((r[0], r[1]), {})  # a cash-only day is still a full statement of the account
        return out

    def snapshot_cash(self) -> dict[tuple[str, int], float]:
        return {(r[0], r[1]): r[2] for r in self.query(
            "SELECT as_of_date, account_id, SUM(amount) FROM cash_balances GROUP BY 1, 2")}

    def trading_calendar(self) -> list[str]:
        dates = {r[0] for r in self.query("SELECT DISTINCT date FROM prices")}
        dates |= {r[0] for r in self.query("SELECT DISTINCT as_of_date FROM position_snapshots")}
        dates |= {r[0] for r in self.query("SELECT DISTINCT as_of_date FROM cash_balances")}
        return sorted(dates)

    # ---- export helpers ---------------------------------------------------------
    def adj_close_series(self, symbol: str, start: str) -> list[tuple[str, float]]:
        return [tuple(r) for r in self.query(
            "SELECT date, adj_close FROM prices WHERE symbol = ? AND date >= ? ORDER BY date", (symbol, start))]

    def annual_statement_rows(self, cik: str, limit: int) -> list[dict]:
        rows = self.query("SELECT * FROM financials_annual WHERE cik = ? ORDER BY fiscal_year DESC, period_end DESC LIMIT ?",
                          (cik, limit))
        return [dict(r) for r in reversed(rows)]

    def quarterly_statement_rows(self, cik: str, limit: int) -> list[dict]:
        rows = self.query("SELECT * FROM financials_quarterly WHERE cik = ? ORDER BY period_end DESC LIMIT ?", (cik, limit))
        return [dict(r) for r in reversed(rows)]

    def splits_by_symbol(self) -> dict[str, list[tuple[str, float]]]:
        """Each symbol's splits, (ex-date, new shares per old share), oldest first."""
        out: dict[str, list[tuple[str, float]]] = {}
        for r in self.query("SELECT symbol, date, split_factor FROM prices "
                            "WHERE split_factor IS NOT NULL AND split_factor NOT IN (0, 1) ORDER BY symbol, date"):
            out.setdefault(r[0], []).append((r[1], r[2]))
        return out

    def splits_of(self, symbol: str) -> list[tuple[str, float]]:
        """The symbol's splits from every stored bar, final or not: (ex-date, new shares per old share), oldest first.
        What `derive/adjust.traded_closes` counts for a reader of final bars only: on a daytime sync on an ex-date the
        split's own bar is not final yet, while the days before it, re-fetched split-adjusted, are."""
        return [(r[0], r[1]) for r in self.query(
            "SELECT date, split_factor FROM prices WHERE symbol = ? AND split_factor IS NOT NULL "
            "AND split_factor NOT IN (0, 1) ORDER BY date", (symbol,))]

    def bars_by_symbol(self) -> dict[str, list[tuple[str, float, float, float, str, str | None]]]:
        """Every stored bar of every symbol, final or not, ascending: (date, close, dividend, split_factor, source,
        fetched_at), the shape `derive/adjust.traded_closes` reads (the replay's closes)."""
        out: dict[str, list[tuple]] = {}
        for r in self.query("SELECT symbol, date, close, dividend, split_factor, source, fetched_at FROM prices "
                            "ORDER BY symbol, date"):
            out.setdefault(r[0], []).append(tuple(r)[1:])
        return out

    # ---- the valuation engine -----------------------------------------------
    def engine_coverage(self) -> dict | None:
        """The newest derive that finished ok and the newest error-free check run that covered it (a full run:
        only those stamp derive_run_id), as {derive_run_id, check_run_id, checked_at}; None when either is missing."""
        derive = self._newest_derive_run_id()
        if derive is None:
            return None
        c = self.query("SELECT run_id, finished_at FROM check_runs WHERE derive_run_id = ? AND error IS NULL "
                       "ORDER BY finished_at DESC, run_id DESC LIMIT 1", (derive,))
        if not c:
            return None
        return {"derive_run_id": derive, "check_run_id": c[0][0], "checked_at": c[0][1]}

    def engine_newest_derive(self) -> str | None:
        """The run_id of the newest derive step that finished ok (the one the engine waits for a check run to cover)."""
        return self._newest_derive_run_id()

    def _newest_derive_run_id(self) -> str | None:
        r = self.query("SELECT run_id FROM sync_runs WHERE step = 'derive' AND status = 'ok' ORDER BY id DESC LIMIT 1")
        return r[0][0] if r else None

    def engine_symbols(self) -> list[sqlite3.Row]:
        """What the engine scores: securities not parked, not cash or crypto, with at least one final bar, that are
        not only a benchmark (a benchmark the owner also holds is scored). Columns: symbol, asset_type, cik, sector,
        benchmark, held (1 when in positions_latest)."""
        return self.query(
            """SELECT s.symbol, s.asset_type, s.cik, s.sector, s.benchmark,
                      CASE WHEN s.symbol IN (SELECT symbol FROM positions_latest) THEN 1 ELSE 0 END AS held
               FROM securities s
               WHERE s.parked_reason IS NULL AND s.asset_type NOT IN ('money_market', 'crypto')
                 AND EXISTS (SELECT 1 FROM prices p WHERE p.symbol = s.symbol AND p.final = 1)
                 AND (s.benchmark = 0 OR s.symbol IN (SELECT symbol FROM positions_latest))
               ORDER BY s.symbol""")

    def final_bars(self, symbol: str) -> list[tuple[str, float, float, float, str, str | None]]:
        """The symbol's final bars, ascending: (date, close, dividend, split_factor, source, fetched_at)."""
        return [tuple(r) for r in self.query(
            "SELECT date, close, dividend, split_factor, source, fetched_at FROM prices "
            "WHERE symbol = ? AND final = 1 ORDER BY date", (symbol,))]

    def open_holds(self, symbol: str) -> list[dict]:
        """The symbol's open holds (severity hold, not cleared) from every check, oldest id first."""
        return [dict(r) for r in self.query(
            "SELECT id, check_name, field, date_from, date_to, message FROM check_findings "
            "WHERE symbol = ? AND severity = 'hold' AND cleared_at IS NULL ORDER BY id", (symbol,))]

    def valuation_rows(self, symbol: str) -> list[dict]:
        """The symbol's valuation_daily rows (every column), ascending by date."""
        return [dict(r) for r in self.query("SELECT * FROM valuation_daily WHERE symbol = ? ORDER BY date", (symbol,))]

    TTM_ROW_COLUMNS = ("period_end", "available_from", "operating_income", "long_term_debt", "cash",
                       "short_term_investments", "depreciation_amortization", "buybacks", "revenue", "fcf")

    def ttm_rows(self, cik: str) -> dict[str, dict]:
        """The company's financials_ttm rows by period_end, each with TTM_ROW_COLUMNS."""
        return {r["period_end"]: dict(r) for r in self.query(
            f"SELECT {', '.join(self.TTM_ROW_COLUMNS)} FROM financials_ttm WHERE cik = ? ORDER BY period_end", (cik,))}

    def estimate_rows(self, symbol: str, period: str) -> list[dict]:
        """The company's estimate snapshots of one period (`0q`, `+1q`, `0y`, `+1y`) as {date, eps_avg}, ascending
        (a day with no average included, eps_avg None)."""
        return [dict(r) for r in self.query(
            "SELECT date, eps_avg FROM estimate_snapshots WHERE symbol = ? AND period = ? ORDER BY date",
            (symbol, period))]

    def statement_filing(self, cik: str, period_end: str) -> dict | None:
        """The earliest-filed 10-Q or 10-K (amendments too), or report of its own a figure was read from, that reports
        a fact for `period_end`, as {form, accn, filed}; None when none does."""
        r = self.query("SELECT form, accn, filed FROM sec_facts WHERE cik = ? AND period_end = ? "
                       "AND form IN ('10-Q', '10-K', '10-Q/A', '10-K/A') "
                       "UNION ALL SELECT form, accn, filed FROM report_facts WHERE cik = ? AND period_end = ? "
                       "ORDER BY filed, accn LIMIT 1", (cik, period_end, cik, period_end))
        return dict(r[0]) if r else None

    def replace_scores(self, rows: Iterable[ScoreRow], checked_at: str) -> int:
        """Make valuation_scores_raw exactly `rows` (each stamped `checked_at`): a row already as it should be is not
        written, a (symbol, metric) no longer built is deleted. One transaction. Returns how many rows it holds."""
        cols = ("symbol", "date", "metric", "value", "percentile_5y", "band", "status", "status_reason", "inputs",
                "sources", "checked_at")
        want: dict[tuple[str, str], tuple] = {}
        for r in rows:
            inputs = "," + ",".join(r.inputs) + "," if r.inputs else ""
            want[(r.symbol, r.metric)] = (r.symbol, r.date, r.metric, r.value, r.percentile_5y, r.band, r.status,
                                          r.status_reason, inputs, json.dumps(list(r.sources)), checked_at)
        have = {(r[0], r[2]): tuple(r) for r in self.query(f"SELECT {', '.join(cols)} FROM valuation_scores_raw")}
        with self.conn:
            self.conn.executemany("DELETE FROM valuation_scores_raw WHERE symbol = ? AND metric = ?",
                                  [k for k in have if k not in want])
            self.conn.executemany(
                f"INSERT OR REPLACE INTO valuation_scores_raw ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [v for k, v in want.items() if have.get(k) != v])
        return len(want)

    def replace_moves(self, moves: Iterable[PriceMove], checked_at: str) -> int:
        """Make price_moves exactly `moves` (each stamped `checked_at`), as replace_scores does: a row already as it
        should be is not written, a (symbol, date, span) no longer found is deleted. One transaction. Returns how
        many rows it holds."""
        cols = ("symbol", "date", "span", "start_date", "move", "market_symbol", "market_move", "sector_symbol",
                "sector_move", "excess_sd", "triggers", "causes", "sources", "checked_at")
        want: dict[tuple[str, str, str], tuple] = {}
        for m in moves:
            want[(m.symbol, m.date, m.span)] = (
                m.symbol, m.date, m.span, m.start_date, m.move, m.market_symbol, m.market_move, m.sector_symbol,
                m.sector_move, m.excess_sd, ",".join(m.triggers), json.dumps(list(m.causes)),
                json.dumps(list(m.sources)), checked_at)
        have = {tuple(r[:3]): tuple(r) for r in self.query(f"SELECT {', '.join(cols)} FROM price_moves")}
        with self.conn:
            self.conn.executemany("DELETE FROM price_moves WHERE symbol = ? AND date = ? AND span = ?",
                                  [k for k in have if k not in want])
            self.conn.executemany(
                f"INSERT OR REPLACE INTO price_moves ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [v for k, v in want.items() if have.get(k) != v])
        return len(want)

    def _replace_of_symbol(self, table: str, cols: tuple[str, ...], symbol: str, rows: Iterable[tuple],
                           key: int = 1) -> int:
        """Make the rows of `table` whose `symbol` is `symbol` exactly `rows` (each `cols`, the first `key` of them
        its key beside the symbol): a row already as it should be is not written, a key no longer built is deleted.
        One transaction, opened only when something differs. Returns how many rows it wrote or deleted."""
        want = {tuple(r[:key]): tuple(r) for r in rows}
        have = {tuple(r[:key]): tuple(r) for r in self.query(
            f"SELECT {', '.join(cols)} FROM {table} WHERE symbol = ?", (symbol,))}
        gone = [(symbol, *k) for k in have if k not in want]
        put = [(symbol, *v) for k, v in want.items() if have.get(k) != v]
        if gone or put:
            where = " AND ".join(f"{c} = ?" for c in cols[:key])
            with self.conn:
                self.conn.executemany(f"DELETE FROM {table} WHERE symbol = ? AND {where}", gone)
                self.conn.executemany(f"INSERT OR REPLACE INTO {table} (symbol, {', '.join(cols)}) "
                                      f"VALUES ({', '.join('?' * (len(cols) + 1))})", put)
        return len(gone) + len(put)

    def _keep_symbols(self, table: str, symbols: Iterable[str]) -> int:
        """Delete the rows of `table` of every symbol not in `symbols`. Returns how many symbols lost their rows;
        nothing is written when none did."""
        keep = set(symbols)
        gone = [(r[0],) for r in self.query(f"SELECT DISTINCT symbol FROM {table}") if r[0] not in keep]
        if gone:
            with self.conn:
                self.conn.executemany(f"DELETE FROM {table} WHERE symbol = ?", gone)
        return len(gone)

    def replace_range_52w(self, symbol: str, rows: Iterable[tuple[str, float | None, float | None]]) -> int:
        """Make the symbol's price_range_52w_raw rows exactly `rows` ((date, high_52w, low_52w)): a day already as
        it should be is not written, a day no longer built is deleted. One symbol at a time (a symbol's rows are a
        function of its own bars and holds, so no other's are read). Returns how many rows it wrote or deleted: 0
        when nothing changed."""
        return self._replace_of_symbol("price_range_52w_raw", ("date", "high_52w", "low_52w"), symbol, rows)

    def keep_range_52w(self, symbols: Iterable[str]) -> int:
        """Delete the price_range_52w_raw rows of every symbol not in `symbols` (one no longer scored). Returns how
        many symbols lost their rows."""
        return self._keep_symbols("price_range_52w_raw", symbols)

    def replace_adjusted_closes(self, symbol: str, rows: Iterable[tuple[str, float, float]]) -> int:
        """Make the symbol's adjusted_closes_raw rows exactly `rows` ((date, close, adj_close)), as replace_range_52w
        does: a day already right is not rewritten, a day no longer built is deleted. Returns how many rows it wrote
        or deleted: 0 when nothing changed."""
        return self._replace_of_symbol("adjusted_closes_raw", ("date", "close", "adj_close"), symbol, rows)

    def keep_adjusted_closes(self, symbols: Iterable[str]) -> int:
        """Delete the adjusted_closes_raw rows of every symbol not in `symbols`. Returns how many symbols lost rows."""
        return self._keep_symbols("adjusted_closes_raw", symbols)

    LEVEL_COLUMNS = ("frame", "kind", "rank", "low", "high", "touches", "close", "distance", "as_of")
    LINE_COLUMNS = ("frame", "direction", "from_date", "from_price", "to_date", "to_price", "now_value", "broke_on",
                    "as_of")

    def replace_price_levels(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's price_levels_raw rows exactly `rows` (LEVEL_COLUMNS, keyed by frame, kind and rank), as
        replace_range_52w does: a zone already right is not rewritten, one no longer built is deleted. Returns how
        many rows it wrote or deleted: 0 when nothing changed."""
        return self._replace_of_symbol("price_levels_raw", self.LEVEL_COLUMNS, symbol, rows, key=3)

    def keep_price_levels(self, symbols: Iterable[str]) -> int:
        """Delete the price_levels_raw rows of every symbol not in `symbols`. Returns how many symbols lost rows."""
        return self._keep_symbols("price_levels_raw", symbols)

    def replace_trend_lines(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's trend_lines_raw rows exactly `rows` (LINE_COLUMNS, keyed by frame and direction), the
        same way. Returns how many rows it wrote or deleted."""
        return self._replace_of_symbol("trend_lines_raw", self.LINE_COLUMNS, symbol, rows, key=2)

    def keep_trend_lines(self, symbols: Iterable[str]) -> int:
        """Delete the trend_lines_raw rows of every symbol not in `symbols`. Returns how many symbols lost rows."""
        return self._keep_symbols("trend_lines_raw", symbols)

    AVERAGE_COLUMNS = ("frame", "date", "ma_short", "ma_long")
    DISTANCE_COLUMNS = ("item", "value", "close", "distance", "as_of", "basis")

    def replace_moving_averages(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's moving_averages_raw rows exactly `rows` (AVERAGE_COLUMNS, keyed by frame and date), as
        replace_range_52w does: a day already right is not rewritten, one no longer built is deleted. Returns how
        many rows it wrote or deleted: 0 when nothing changed."""
        return self._replace_of_symbol("moving_averages_raw", self.AVERAGE_COLUMNS, symbol, rows, key=2)

    def keep_moving_averages(self, symbols: Iterable[str]) -> int:
        """Delete the moving_averages_raw rows of every symbol not in `symbols`. Returns how many symbols lost rows."""
        return self._keep_symbols("moving_averages_raw", symbols)

    def replace_price_distances(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's price_distances_raw rows exactly `rows` (DISTANCE_COLUMNS, keyed by item), the same way.
        Returns how many rows it wrote or deleted."""
        return self._replace_of_symbol("price_distances_raw", self.DISTANCE_COLUMNS, symbol, rows)

    def keep_price_distances(self, symbols: Iterable[str]) -> int:
        """Delete the price_distances_raw rows of every symbol not in `symbols`. Returns how many symbols lost rows."""
        return self._keep_symbols("price_distances_raw", symbols)

    RELATIVE_COLUMNS = ("window", "start_date", "end_date", "ret", "sector_fund", "sector_ret", "market_fund",
                        "market_ret", "market_part", "sector_part", "company_part", "as_of")

    def replace_relative_moves(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's relative_moves_raw rows exactly `rows` (RELATIVE_COLUMNS, keyed by window), as
        replace_range_52w does: a window already right is not rewritten, one no longer built is deleted. Returns how
        many rows it wrote or deleted: 0 when nothing changed."""
        return self._replace_of_symbol("relative_moves_raw", self.RELATIVE_COLUMNS, symbol, rows)

    def keep_relative_moves(self, symbols: Iterable[str]) -> int:
        """Delete the relative_moves_raw rows of every symbol not in `symbols`. Returns how many symbols lost rows."""
        return self._keep_symbols("relative_moves_raw", symbols)

    BUSINESS_PRICE_COLUMNS = ("date", "basis", "period_end", "close", "per_share", "price_index", "business_index")
    RANGE_COLUMNS = ("metric", "date", "low", "p25", "median", "p75", "high", "days")

    def replace_business_price(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's business_price_raw rows exactly `rows` (BUSINESS_PRICE_COLUMNS, keyed by date), as
        replace_range_52w does. Returns how many rows it wrote or deleted."""
        return self._replace_of_symbol("business_price_raw", self.BUSINESS_PRICE_COLUMNS, symbol, rows)

    def replace_valuation_ranges(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's valuation_ranges_raw rows exactly `rows` (RANGE_COLUMNS, keyed by metric), the same
        way."""
        return self._replace_of_symbol("valuation_ranges_raw", self.RANGE_COLUMNS, symbol, rows)

    def replace_earnings_mix(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's earnings_mix_raw rows exactly `rows` ((date, period_end, net_income_ttm,
        operating_income_ttm)), the same way."""
        return self._replace_of_symbol("earnings_mix_raw",
                                       ("date", "period_end", "net_income_ttm", "operating_income_ttm"), symbol, rows)

    def keep_price_check(self, symbols: Iterable[str]) -> int:
        """Delete the business_price_raw, valuation_ranges_raw and earnings_mix_raw rows of every symbol not in
        `symbols`. Returns how many symbols lost rows."""
        keep = set(symbols)
        return sum(self._keep_symbols(t, keep) for t in ("business_price_raw", "valuation_ranges_raw", "earnings_mix_raw"))

    def average_costs(self, institution: str, account_types: Iterable[str]) -> dict[str, dict[str, list[tuple]]]:
        """{symbol: {account_type: [(quantity, avg_cost), ...]}} of the newest positions (positions_latest) in every
        account the warehouse records at `institution` whose `account_type` is one of `account_types`, each with an
        average cost and a quantity above zero: accounts chosen by institution and type, never by label. What
        derive/averages.py measures the cost lines from."""
        types = tuple(account_types)
        out: dict[str, dict[str, list[tuple]]] = {}
        if not types:
            return out
        for r in self.query(
                "SELECT symbol, account_type, quantity, avg_cost FROM positions_latest "
                f"WHERE institution = ? AND account_type IN ({', '.join('?' * len(types))}) "
                "AND avg_cost IS NOT NULL AND quantity > 0 ORDER BY symbol, account_type, quantity, avg_cost",
                (institution, *types)):
            out.setdefault(r[0], {}).setdefault(r[1], []).append((r[2], r[3]))
        return out

    def earnings_reports(self, symbol: str) -> list[tuple[str, str | None]]:
        """The symbol's earnings reports as (report_date, time_of_day), ascending."""
        return [tuple(r) for r in self.query(
            "SELECT report_date, time_of_day FROM earnings_events WHERE symbol = ? ORDER BY report_date", (symbol,))]

    def replace_earnings_reactions(self, symbol: str, rows: Iterable[tuple]) -> int:
        """Make the symbol's earnings_reactions_raw rows exactly `rows` ((report_date, time_of_day, reaction_date,
        move, market_move)), as replace_range_52w does. Returns how many rows it wrote or deleted."""
        return self._replace_of_symbol("earnings_reactions_raw",
                                       ("report_date", "time_of_day", "reaction_date", "move", "market_move"),
                                       symbol, rows)

    def keep_earnings_reactions(self, symbols: Iterable[str]) -> int:
        """Delete the earnings_reactions_raw rows of every symbol not in `symbols`. Returns how many symbols lost
        their rows."""
        return self._keep_symbols("earnings_reactions_raw", symbols)

    # ---- the weekly split (prefix split_; proposals are a record, see migration 0022) ----------------------------
    def split_positions(self) -> list[dict]:
        """Every account's newest positions (positions_latest): `account` is the fdc account label."""
        return [dict(r) for r in self.query(
            "SELECT account, as_of_date, symbol, market_value, asset_type, quantity FROM positions_latest "
            "ORDER BY account, symbol")]

    def split_lots(self, label: str) -> list[dict]:
        """The account's open lots ({symbol, open_date, units_left}, `units_left` above 1e-9), by symbol and date."""
        return [dict(r) for r in self.query(
            "SELECT l.symbol, l.open_date, l.units_left FROM lots l JOIN accounts a ON a.id = l.account_id "
            "WHERE a.label = ? AND l.units_left > 1e-9 ORDER BY l.symbol, l.open_date, l.id", (label,))]

    def split_cash(self) -> dict[str, tuple[str, float]]:
        """Each account label's newest USD cash balance as (as_of_date, amount)."""
        out: dict[str, tuple[str, float]] = {}
        for r in self.query(
                "SELECT a.label, c.as_of_date, c.amount FROM cash_balances c JOIN accounts a ON a.id = c.account_id "
                "WHERE c.currency = 'USD' AND c.as_of_date = (SELECT MAX(c2.as_of_date) FROM cash_balances c2 "
                "WHERE c2.account_id = c.account_id AND c2.currency = 'USD') ORDER BY a.label"):
            out[r[0]] = (r[1], r[2])
        return out

    def split_cash_low_since(self, label: str, after: str) -> float | None:
        """The lowest USD balance of the account dated `after` or later (the day itself counts); None when none."""
        r = self.query("SELECT MIN(c.amount) FROM cash_balances c JOIN accounts a ON a.id = c.account_id "
                       "WHERE a.label = ? AND c.currency = 'USD' AND c.as_of_date >= ?", (label, after))
        return r[0][0] if r else None

    def split_buys_between(self, label: str, after: str, through: str) -> int:
        """How many `buy` transactions of the account are dated after `after` and on or before `through` (the first
        day does not count, the last does), leaving out a money market fund (its sweep is cash, not a placement) and a
        row with no symbol."""
        rows = self.query(
            "SELECT t.symbol, t.description, s.asset_type FROM transactions t JOIN accounts a ON a.id = t.account_id "
            "LEFT JOIN securities s ON s.symbol = t.symbol "
            "WHERE a.label = ? AND t.type = 'buy' AND t.trade_date > ? AND t.trade_date <= ? "
            "AND t.symbol IS NOT NULL", (label, after, through))
        return sum(1 for r in rows if r[2] != "money_market" and not is_money_market(r[0], r[1]))

    def split_bought_between(self, label: str, after: str, through: str) -> dict[str, float]:
        """Dollars the account put into each name: its `buy` rows dated after `after` and on or before `through` (the
        first day does not count, the last does), by symbol, each row `-amount` or, with no amount, `units x price`. A
        row that is not money out (a positive amount) or has nothing to count adds zero; a money market fund (its sweep
        is cash, not a placement) and a row with no symbol are left out, as split_buys_between leaves them."""
        rows = self.query(
            "SELECT t.symbol, t.description, s.asset_type, t.amount, t.units, t.price FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id LEFT JOIN securities s ON s.symbol = t.symbol "
            "WHERE a.label = ? AND t.type = 'buy' AND t.trade_date > ? AND t.trade_date <= ? "
            "AND t.symbol IS NOT NULL", (label, after, through))
        out: dict[str, float] = {}
        for symbol, description, asset_type, amount, units, price in rows:
            if asset_type == "money_market" or is_money_market(symbol, description):
                continue
            if amount is not None:
                spent = -float(amount)
            elif units is not None and price is not None:
                spent = float(units) * float(price)
            else:
                spent = 0.0
            out[symbol] = out.get(symbol, 0.0) + max(spent, 0.0)
        return out

    def split_report_dates(self, symbols: list[str]) -> dict[str, tuple[str, ...]]:
        """Each symbol's earnings report dates (`earnings_events.report_date`), ascending; () for a symbol with none.
        A date still ahead (a scheduled one) is included: the split decides what counts."""
        out: dict[str, tuple[str, ...]] = {}
        for s in sorted(set(symbols)):
            out[s] = tuple(r[0] for r in self.query(
                "SELECT report_date FROM earnings_events WHERE symbol = ? ORDER BY report_date", (s,)))
        return out

    def split_asset_types(self, symbols: list[str]) -> dict[str, str]:
        """Each known symbol's `securities.asset_type`; a symbol not in securities (or with no type) is left out."""
        out: dict[str, str] = {}
        for s in sorted(set(symbols)):
            r = self.query("SELECT asset_type FROM securities WHERE symbol = ? AND asset_type IS NOT NULL", (s,))
            if r:
                out[s] = r[0][0]
        return out

    def split_scores(self, symbols: list[str]) -> dict[str, list[dict]]:
        """Each symbol's rows of the valuation_scores view (open holds applied), `sources` parsed; [] for a symbol
        with none."""
        out: dict[str, list[dict]] = {s: [] for s in symbols}
        for s in out:
            for r in self.query("SELECT * FROM valuation_scores WHERE symbol = ? ORDER BY metric", (s,)):
                d = dict(r)
                d["sources"] = json.loads(d["sources"]) if d["sources"] else []
                out[s].append(d)
        return out

    def split_account_types(self) -> dict[str, str]:
        """Each account label's `accounts.account_type`."""
        return {r[0]: r[1] for r in self.query("SELECT label, account_type FROM accounts")}

    def split_drops(self, symbols: list[str], through: str, days: int) -> dict[str, list[dict]]:
        """Each symbol's price_moves dated in the `days` up to `through` (the first day left out, the last counted), as
        {date, move, first} where `first` is the kind of its first cause; [] for a symbol with none."""
        start = (date.fromisoformat(through) - timedelta(days=days)).isoformat()
        out: dict[str, list[dict]] = {s: [] for s in symbols}
        for s in out:
            for r in self.query("SELECT date, move, causes FROM price_moves WHERE symbol = ? AND date > ? "
                                "AND date <= ? ORDER BY date, span", (s, start, through)):
                causes = _json_or_raw(r[2])
                first = causes[0].get("kind") if isinstance(causes, list) and causes and isinstance(causes[0], dict) \
                    else None
                out[s].append({"date": r[0], "move": r[1], "first": first})
        return out

    def last_proposal(self, account_key: str) -> dict | None:
        """The account's newest proposal of any status (by id), with its lines; None when none."""
        rows = self.query("SELECT * FROM allocation_proposals_raw WHERE account_key = ? ORDER BY id DESC LIMIT 1",
                          (account_key,))
        return self._proposal_dict(rows[0]) if rows else None

    def scored_companies(self) -> list[str]:
        """Symbols of `asset_type` `stock`, not parked, with at least one `valuation_scores_raw` row, ascending."""
        return [r[0] for r in self.query(
            "SELECT s.symbol FROM securities s WHERE s.asset_type = 'stock' AND s.parked_reason IS NULL "
            "AND EXISTS (SELECT 1 FROM valuation_scores_raw v WHERE v.symbol = s.symbol) ORDER BY s.symbol")]

    def replace_holding_bands(self, rows: Iterable[HoldingBandRow], checked_at: str | None) -> int:
        """Make holding_bands_raw exactly `rows` (each stamped `checked_at`), as replace_scores does. Returns how many
        rows it holds."""
        cols = ("symbol", "date", "band", "reasons", "deciding", "sources", "checked_at", "agreed", "counted")
        want = {r.symbol: (r.symbol, r.date, r.band, ",".join(r.reasons), ",".join(r.deciding),
                           json.dumps(list(r.sources), sort_keys=True), checked_at, r.agreed, r.counted)
                for r in rows}
        return self._replace_exact("holding_bands_raw", cols, 1, want)

    def replace_candidate_bands(self, rows: Iterable[HoldingBandRow], checked_at: str | None) -> int:
        """Make candidate_bands_raw exactly `rows` (each stamped `checked_at`), as replace_holding_bands does. Returns
        how many rows it holds."""
        cols = ("symbol", "date", "band", "reasons", "deciding", "agreed", "counted", "fcf_margin_change",
                "op_margin_change", "sources", "checked_at")
        want = {r.symbol: (r.symbol, r.date, r.band, ",".join(r.reasons), ",".join(r.deciding), r.agreed, r.counted,
                           r.fcf_margin_change, r.op_margin_change, json.dumps(list(r.sources), sort_keys=True),
                           checked_at) for r in rows}
        return self._replace_exact("candidate_bands_raw", cols, 1, want)

    def band_days_now(self) -> tuple[list[dict], list[dict], dict[tuple[str, str], list[dict]]]:
        """What the band views show now, for the band record: the `holding_bands` view's rows, the `candidate_bands`
        view's rows (each a dict of the view's columns, open holds applied, plus its raw row's `deciding`: the views
        do not serve it), and the `valuation_scores` view's rows by (symbol, date) for every pair those rows name (a
        row with no date names none)."""
        def view(name: str) -> list[dict]:
            return [dict(r) for r in self.query(
                f"SELECT v.*, r.deciding FROM {name} v JOIN {name}_raw r ON r.symbol = v.symbol ORDER BY v.symbol")]

        held, candidates = view("holding_bands"), view("candidate_bands")
        scores: dict[tuple[str, str], list[dict]] = {}
        for pair in sorted({(r["symbol"], r["date"]) for r in held + candidates if r["date"] is not None}):
            scores[pair] = [dict(r) for r in self.query(
                "SELECT * FROM valuation_scores WHERE symbol = ? AND date = ? ORDER BY metric", pair)]
        return held, candidates, scores

    def add_band_days(self, rows: Iterable[BandDay], recorded_at: str) -> int:
        """Add each day to band_history_raw unless its (symbol, date) is already there: a recorded day is never
        rewritten, whatever `rows` says of it now. Only that is skipped: a row the table refuses (a band it does not
        allow, a missing value) raises sqlite3.IntegrityError and nothing of the call is written. One transaction.
        Returns how many were new."""
        added = 0
        with self.conn:
            for r in rows:
                added += self.conn.execute(
                    "INSERT INTO band_history_raw (symbol, date, held, band, reasons, deciding, agreed, "
                    "counted, hold_ids, measures, rules_version, cheap_percentile, premium_percentile, "
                    "history_years, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT (symbol, date) DO NOTHING",
                    (r.symbol, r.date, int(r.held), r.band, ",".join(r.reasons), ",".join(r.deciding), r.agreed,
                     r.counted, r.hold_ids, json.dumps(r.measures, sort_keys=True), r.rules_version,
                     r.cheap_percentile, r.premium_percentile, r.history_years, recorded_at)).rowcount
        return added

    def replace_sell_facts(self, rows: Iterable[SellFactRow]) -> int:
        """Make sell_facts_raw exactly `rows`, as replace_allocation_targets does. Returns how many rows it holds."""
        cols = ("account_key", "symbol", "date", "held_value", "weight_pct", "target_pct", "max_pct", "over_max",
                "long_term_pct", "short_term_value", "lot_units", "position_units", "sources")
        want = {(r.account_key, r.symbol): (r.account_key, r.symbol, r.date, r.held_value, r.weight_pct,
                                            r.target_pct, r.max_pct, r.over_max, r.long_term_pct,
                                            r.short_term_value, r.lot_units, r.position_units,
                                            json.dumps(list(r.sources), sort_keys=True)) for r in rows}
        return self._replace_exact("sell_facts_raw", cols, 2, want)

    def replace_allocation_targets(self, rows: Iterable[TargetRow]) -> int:
        """Make allocation_targets_raw exactly `rows`, keyed (account_key, symbol), as replace_scores does. Returns how
        many rows it holds."""
        # The key is the first two columns (_replace_exact): the account and the symbol, the table's primary key.
        cols = ("account_key", "symbol", "account_type", "rule", "kind", "target", "held_value", "gap", "side", "top",
                "date", "sources", "note", "maximum", "gate", "reported_after_review")
        want = {(r.account_key, r.symbol): (r.account_key, r.symbol, r.account_type, r.rule, r.kind, r.target,
                                            r.held_value, r.gap, r.side, r.top, r.date,
                                            json.dumps(list(r.sources), sort_keys=True), r.note, r.maximum, r.gate,
                                            r.reported_after_review) for r in rows}
        return self._replace_exact("allocation_targets_raw", cols, 2, want)

    def replace_speculation_members(self, cap: SpeculationCap | None) -> int:
        """Make speculation_members_raw exactly the targets file's speculation section, the small bets (migration
        0061): one row per name the cap covers, its own names and then its counted brokerage entries (both count
        toward the sum), each with the section's cap and base (`of`); empty when it has none. Returns how many rows
        it holds."""
        want: dict = {}
        if cap is not None:
            for symbol in (*cap.symbols, *cap.counted):
                want.setdefault(symbol, (symbol, float(cap.high), cap.of))
        return self._replace_exact("speculation_members_raw", ("symbol", "cap", "base"), 1, want)

    def replace_exposure_figures(self, rows: Iterable[ExposureRow]) -> int:
        """Make exposure_figures_raw exactly `rows`, as replace_allocation_targets does. Returns how many rows it
        holds."""
        cols = ("figure", "base", "value", "line_pct", "unit", "look_through_complete", "coverage_pct", "note",
                "date", "sources")
        want = {r.figure: (r.figure, r.base, r.value, r.line_pct, r.unit, int(r.look_through_complete),
                           r.coverage_pct, r.note, r.date, json.dumps(list(r.sources), sort_keys=True))
                for r in rows}
        return self._replace_exact("exposure_figures_raw", cols, 1, want)

    def exposure_notes(self) -> dict[str, str | None]:
        """Each published figure's note, by figure: what a sync that cannot recompute one has to restate."""
        return {r[0]: r[1] for r in self.query("SELECT figure, note FROM exposure_figures_raw")}

    def restate_exposure_notes(self, notes: dict[str, str]) -> int:
        """Replace the note of each named figure and nothing else, so a figure kept from an earlier day can say so
        without being rebuilt. A note already as it should be is not rewritten. Returns how many rows changed."""
        changed = 0
        with self.conn:
            for figure, note in sorted(notes.items()):
                changed += self.conn.execute(
                    "UPDATE exposure_figures_raw SET note = ? WHERE figure = ? AND note IS NOT ?",
                    (note, figure, note)).rowcount
        return changed

    def replace_exposure_breakdown(self, rows: Iterable[BreakdownRow]) -> int:
        """Make exposure_breakdown_raw exactly `rows`, keyed (dimension, base, bucket). Returns how many rows it
        holds."""
        cols = ("dimension", "base", "bucket", "value", "pct", "line_pct", "direct", "look_through_complete",
                "coverage_pct", "note", "date", "sources")
        want = {(r.dimension, r.base, r.bucket): (r.dimension, r.base, r.bucket, r.value, r.pct, r.line_pct, r.direct,
                                                   int(r.look_through_complete), r.coverage_pct, r.note, r.date,
                                                   json.dumps(list(r.sources), sort_keys=True))
                for r in rows}
        return self._replace_exact("exposure_breakdown_raw", cols, 3, want)

    def replace_pick_outcomes(self, rows: Iterable[PickOutcomeRow]) -> int:
        """Make pick_outcomes_raw exactly `rows`, keyed (line_no, horizon_months): a row already right is not
        rewritten, a key no longer built is deleted. Returns how many rows it holds."""
        cols = ("line_no", "horizon_months", "call_date", "symbol", "call", "band", "start_date", "end_date", "ret",
                "benchmark", "benchmark_ret", "status", "sources")
        want = {(r.line_no, r.horizon_months): (r.line_no, r.horizon_months, r.call_date, r.symbol, r.call, r.band,
                                                r.start_date, r.end_date, r.ret, r.benchmark, r.benchmark_ret,
                                                r.status, json.dumps(list(r.sources), sort_keys=True))
                for r in rows}
        return self._replace_exact("pick_outcomes_raw", cols, 2, want)

    def replace_pick_problems(self, problems: Iterable[tuple[int, str]]) -> int:
        """Make pick_problems_raw exactly `problems` ((line number, problem)), keyed line_no. Returns how many rows it
        holds."""
        want = {int(n): (int(n), str(p)) for n, p in problems}
        return self._replace_exact("pick_problems_raw", ("line_no", "problem"), 1, want)

    def replace_company_figures(self, figures: Iterable[FigureRow], watch: Iterable[WatchRow],
                                problems: Iterable[tuple[str, str]],
                                reasons: Iterable[ReasonWatchRow] = (),
                                points: Iterable[WatchPoint] = (), *,
                                metrics: Iterable[LedgerMetricRow] | None = None,
                                peers: Iterable[LedgerPeerRow] | None = None,
                                topics: Iterable[OutsideTopicRow] | None = None,
                                comparisons: Iterable[PeerComparisonRow] | None = None,
                                outside: Iterable[OutsideReportRow] | None = None) -> tuple[int, ...]:
        """Make company_figures_raw exactly `figures` (keyed symbol, row_id), falsifier_watch_raw exactly `watch`
        (keyed symbol, position), ledger_problems_raw exactly `problems` ((symbol, problem), keyed symbol),
        reason_watch_raw exactly `reasons` (keyed symbol, position), watch_points_raw exactly `points` (keyed
        symbol, kind, position, period_end, period) and, when given (migration 0064), ledger_metrics_raw exactly
        `metrics`, ledger_peers_raw `peers`, ledger_outside_topics_raw `topics` (each keyed symbol, position),
        peer_comparison_raw `comparisons` (keyed symbol, peer, period_end, period) and outside_reports_raw `outside`
        (keyed symbol, row_id), all in one transaction: a reader never sees one table of a run beside another's of
        the run before. A row already right is not rewritten, a key no longer built is deleted; a table not given is
        left as it is. Returns how many rows each written table holds, in that order."""
        fcols = ("symbol", "row_id", "metric", "label", "kind", "unit", "period_end", "period", "value", "low",
                 "high", "source", "checked", "confirmed", "status")
        want_figures = {(r.symbol, r.row_id): (r.symbol, r.row_id, r.metric, r.label, r.kind, r.unit, r.period_end,
                                               r.period, r.value, r.low, r.high, r.source, r.checked,
                                               int(r.confirmed), r.status)
                        for r in figures}
        wcols = ("symbol", "position", "falsifier", "metric", "label", "unit", "basis", "comparison", "threshold",
                 "quarters", "latest_period", "latest_value", "distance", "beyond", "status", "confirmed",
                 "stated", "counted", "list_status")
        want_watch = {(r.symbol, r.position): (r.symbol, r.position, r.falsifier, r.metric, r.label, r.unit, r.basis,
                                               r.comparison, r.threshold, r.quarters, r.latest_period,
                                               r.latest_value, r.distance, r.beyond, r.status, int(r.confirmed),
                                               r.stated, r.counted, r.list_status)
                      for r in watch}
        want_problems = {str(symbol): (str(symbol), str(problem)) for symbol, problem in problems}
        rcols = ("symbol", "position", "reason", "metric", "label", "unit", "basis", "comparison", "threshold",
                 "quarters", "latest_period", "latest_value", "distance", "beyond", "status", "confirmed",
                 "his_bar", "counted", "list_status")
        want_reasons = {(r.symbol, r.position): (r.symbol, r.position, r.reason, r.metric, r.label, r.unit, r.basis,
                                                 r.comparison, r.threshold, r.quarters, r.latest_period,
                                                 r.latest_value, r.distance, r.beyond, r.status, int(r.confirmed),
                                                 r.his_bar, r.counted, r.list_status)
                        for r in reasons}
        pcols = ("symbol", "kind", "position", "period_end", "period", "value", "meets", "confirmed", "list_status",
                 "follows", "in_run")
        want_points = {(p.symbol, p.kind, p.position, p.period_end, p.period):
                       (p.symbol, p.kind, p.position, p.period_end, p.period, p.value, int(p.meets), int(p.confirmed),
                        p.list_status, int(p.follows), int(p.in_run))
                       for p in points}
        plan: list[tuple[str, tuple[str, ...], int, dict]] = []
        if metrics is not None:
            mcols = ("symbol", "position", "metric", "label", "kind", "unit", "why", "ties", "retired", "confirmed",
                     "list_status", "role")
            plan.append(("ledger_metrics_raw", mcols, 2, {
                (r.symbol, r.position): (r.symbol, r.position, r.metric, r.label, r.kind, r.unit, r.why, r.ties,
                                         int(r.retired), int(r.confirmed), r.list_status, r.role) for r in metrics}))
        if peers is not None:
            ecols = ("symbol", "position", "peer", "kind", "own_lines", "own_label", "peer_lines", "note",
                     "confirmed", "list_status")
            plan.append(("ledger_peers_raw", ecols, 2, {
                (r.symbol, r.position): (r.symbol, r.position, r.peer, r.kind, r.own_lines, r.own_label,
                                         r.peer_lines, r.note, int(r.confirmed), r.list_status) for r in peers}))
        if topics is not None:
            tcols = ("symbol", "position", "topic", "question", "confirmed", "list_status")
            plan.append(("ledger_outside_topics_raw", tcols, 2, {
                (r.symbol, r.position): (r.symbol, r.position, r.topic, r.question, int(r.confirmed), r.list_status)
                for r in topics}))
        if comparisons is not None:
            ccols = tuple(f.name for f in dataclasses.fields(PeerComparisonRow))
            flags = {"confirmed"}
            plan.append(("peer_comparison_raw", ccols, 4, {
                (r.symbol, r.peer, r.period_end, r.period):
                    tuple(int(getattr(r, c)) if c in flags else getattr(r, c) for c in ccols)
                for r in comparisons}))
        if outside is not None:
            ocols = ("symbol", "row_id", "topic", "outlet", "published", "claim", "value", "unit", "address",
                     "opened", "shown")
            plan.append(("outside_reports_raw", ocols, 2, {
                (r.symbol, r.row_id): (r.symbol, r.row_id, r.topic, r.outlet, r.published, r.claim, r.value, r.unit,
                                       r.address, r.opened, int(r.shown)) for r in outside}))
        with self.conn:                         # one transaction: a reader never sees the tables out of step
            return (self._replace_exact_within("company_figures_raw", fcols, 2, want_figures),
                    self._replace_exact_within("falsifier_watch_raw", wcols, 2, want_watch),
                    self._replace_exact_within("ledger_problems_raw", ("symbol", "problem"), 1, want_problems),
                    self._replace_exact_within("reason_watch_raw", rcols, 2, want_reasons),
                    self._replace_exact_within("watch_points_raw", pcols, 5, want_points),
                    *(self._replace_exact_within(table, cols, n, want) for table, cols, n, want in plan))

    # ---- the scoreboard (prefix scoreboard_) ----------------------------------------------------------------------
    def scoreboard_transactions(self, label: str) -> list[dict]:
        """The account's reconciled transactions ({id, trade_date, type, symbol, units, price, amount}), by trade_date
        then id: the collector's de-duplicated rows, never the raw feed."""
        return [dict(r) for r in self.query(
            "SELECT t.id, t.trade_date, t.type, t.symbol, t.units, t.price, t.amount FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id WHERE a.label = ? ORDER BY t.trade_date, t.id", (label,))]

    # ---- the return line (derive/returns.py) ---------------------------------
    def returns_accounts(self, types: tuple[str, ...]) -> list[tuple[str, str]]:
        """(label, account_type) of every Fidelity account of these types."""
        marks = ",".join("?" for _ in types)
        return [(r[0], r[1]) for r in self.query(
            f"SELECT label, account_type FROM accounts WHERE institution = 'fidelity' AND account_type IN ({marks}) "
            "ORDER BY label", types)]

    def returns_incomplete_days(self, label: str) -> set[str]:
        """The replayed days of the account on which a held symbol with a value has no final close of its own."""
        return {r[0] for r in self.query(
            "SELECT DISTINCT h.as_of_date FROM holdings_daily h JOIN accounts a ON a.id = h.account_id "
            "LEFT JOIN prices p ON p.symbol = h.symbol AND p.date = h.as_of_date AND p.final = 1 "
            "WHERE a.label = ? AND p.symbol IS NULL AND h.units > 0", (label,))}

    def replace_returns(self, days: list[tuple], summaries: list[tuple], years: list[tuple]) -> None:
        """Make the three return tables exactly these rows (each row in the migration's column order)."""
        day_cols = ("scope", "benchmark", "date", "value", "deposits", "withdrawals", "flow", "invested",
                    "twr_index", "benchmark_value", "benchmark_index", "benchmark_close_date", "complete")
        sum_cols = ("benchmark", "scope", "first_date", "last_date", "days", "value", "deposits", "withdrawals",
                    "invested", "gain", "twr", "twr_annual", "mwr_annual", "benchmark_value", "benchmark_gain",
                    "benchmark_twr", "benchmark_twr_annual", "benchmark_mwr_annual", "benchmark_close_date",
                    "complete")
        year_cols = ("scope", "year", "first_date", "last_date", "deposits", "withdrawals", "net",
                     "deposited_to_date", "year_end_value", "twr_year", "benchmark_twr_year", "benchmark_close_date",
                     "partial", "complete")
        with self.conn:
            self.conn.execute("DELETE FROM portfolio_returns_raw")
            self.conn.executemany(f"INSERT INTO portfolio_returns_raw ({', '.join(day_cols)}) "
                                  f"VALUES ({', '.join('?' * len(day_cols))})", days)
            self.conn.execute("DELETE FROM portfolio_return_summary_raw")
            self.conn.executemany(f"INSERT INTO portfolio_return_summary_raw ({', '.join(sum_cols)}) "
                                  f"VALUES ({', '.join('?' * len(sum_cols))})", summaries)
            self.conn.execute("DELETE FROM portfolio_returns_yearly_raw")
            self.conn.executemany(f"INSERT INTO portfolio_returns_yearly_raw ({', '.join(year_cols)}) "
                                  f"VALUES ({', '.join('?' * len(year_cols))})", years)

    def scoreboard_account_values(self, label: str) -> list[tuple[str, float]]:
        """The account's value per replayed day: its holdings_daily market value plus its cash_daily amount (a day
        with only one of them counts the other as 0, as portfolio_daily_full does), ascending."""
        rows = self.query(
            """WITH acct AS (SELECT id FROM accounts WHERE label = ?),
                    h AS (SELECT as_of_date, SUM(market_value) AS hv FROM holdings_daily
                          WHERE account_id IN (SELECT id FROM acct) GROUP BY as_of_date),
                    c AS (SELECT as_of_date, SUM(amount) AS cash FROM cash_daily
                          WHERE account_id IN (SELECT id FROM acct) GROUP BY as_of_date),
                    d AS (SELECT as_of_date FROM h UNION SELECT as_of_date FROM c)
               SELECT d.as_of_date, COALESCE(h.hv, 0) + COALESCE(c.cash, 0)
               FROM d LEFT JOIN h ON h.as_of_date = d.as_of_date LEFT JOIN c ON c.as_of_date = d.as_of_date
               ORDER BY d.as_of_date""", (label,))
        return [(r[0], float(r[1])) for r in rows]

    def returns_holdings_values(self, label: str) -> list[tuple[str, float]]:
        """The account's holdings alone per replayed day: holdings_daily's market value, cash left out, ascending. A
        day the replay has only cash for counts 0 (the same days as `scoreboard_account_values`)."""
        rows = self.query(
            """WITH acct AS (SELECT id FROM accounts WHERE label = ?),
                    h AS (SELECT as_of_date, SUM(market_value) AS hv FROM holdings_daily
                          WHERE account_id IN (SELECT id FROM acct) GROUP BY as_of_date),
                    c AS (SELECT DISTINCT as_of_date FROM cash_daily WHERE account_id IN (SELECT id FROM acct)),
                    d AS (SELECT as_of_date FROM h UNION SELECT as_of_date FROM c)
               SELECT d.as_of_date, COALESCE(h.hv, 0) FROM d LEFT JOIN h ON h.as_of_date = d.as_of_date
               ORDER BY d.as_of_date""", (label,))
        return [(r[0], float(r[1])) for r in rows]

    def returns_cash_values(self, label: str) -> list[tuple[str, float]]:
        """The account's cash per replayed day (cash_daily), ascending."""
        return [(r[0], float(r[1])) for r in self.query(
            "SELECT c.as_of_date, SUM(c.amount) FROM cash_daily c JOIN accounts a ON a.id = c.account_id "
            "WHERE a.label = ? GROUP BY c.as_of_date ORDER BY c.as_of_date", (label,))]

    def returns_cash_income(self, label: str) -> list[tuple[str, float]]:
        """Income the cash itself earned, (date, +amount), ascending: a money market fund's dividends and interest
        (the symbol is a money market: securities.asset_type, or its name), and interest with no symbol. The replay
        credits them to cash; they are the cash's return, never the holdings' (derive/returns.py, the pocket rule)."""
        out: list[tuple[str, float]] = []
        for day, kind, symbol, description, asset_type, amount in self.query(
                "SELECT t.trade_date, t.type, t.symbol, t.description, s.asset_type, t.amount FROM transactions t "
                "JOIN accounts a ON a.id = t.account_id LEFT JOIN securities s ON s.symbol = t.symbol "
                "WHERE a.label = ? AND t.amount IS NOT NULL AND t.type IN ('dividend', 'interest') "
                "ORDER BY t.trade_date, t.id", (label,)):
            if symbol:
                if asset_type != "money_market" and not is_money_market(symbol, description):
                    continue
            elif kind != "interest":
                continue
            out.append((day, float(amount)))
        return out

    def scoreboard_flows(self, label: str) -> list[tuple[str, float]]:
        """Money moved into (+) or out of (-) the account, (date, amount), ascending: its `contribution` and
        `withdrawal` amounts, its `transfer` amounts with no symbol (or a money market fund's, which is cash), and its
        unexplained_daily amounts (a change no transaction explains: money moved, not growth)."""
        out: list[tuple[str, float]] = []
        for day, kind, symbol, description, asset_type, amount in self.query(
                "SELECT t.trade_date, t.type, t.symbol, t.description, s.asset_type, t.amount FROM transactions t "
                "JOIN accounts a ON a.id = t.account_id LEFT JOIN securities s ON s.symbol = t.symbol "
                "WHERE a.label = ? AND t.amount IS NOT NULL AND t.type IN ('contribution', 'withdrawal', 'transfer') "
                "ORDER BY t.trade_date, t.id", (label,)):
            if kind == "transfer" and symbol and asset_type != "money_market" \
                    and not is_money_market(symbol, description):
                continue
            out.append((day, float(amount)))
        out += [(r[0], float(r[1])) for r in self.query(
            "SELECT u.as_of_date, u.amount FROM unexplained_daily u JOIN accounts a ON a.id = u.account_id "
            "WHERE a.label = ? AND u.amount IS NOT NULL ORDER BY u.as_of_date", (label,))]
        return sorted(out, key=lambda f: f[0])

    def replace_scoreboard(self, days: Iterable[ScoreboardDay], lines: Iterable[ScoreboardLine]) -> tuple[int, int]:
        """Make scoreboard_daily_raw exactly `days` (keyed line, symbol, date) and scoreboard_lines_raw exactly `lines`
        (keyed line, symbol): a row already right is not rewritten, a key no longer built is deleted. Returns how many
        rows each holds."""
        dcols = ("line", "symbol", "date", "value", "shadow_value", "flows")
        want_days = {(d.line, d.symbol, d.date): (d.line, d.symbol, d.date, d.value, d.shadow_value, d.flows)
                     for d in days}
        lcols = ("line", "symbol", "since", "go_live", "benchmark", "last_date", "value", "shadow_value", "flows",
                 "codes", "sources")
        want_lines = {(l.line, l.symbol): (l.line, l.symbol, l.since, l.go_live, l.benchmark, l.last_date, l.value,
                                           l.shadow_value, l.flows, ",".join(l.codes),
                                           json.dumps(list(l.sources), sort_keys=True)) for l in lines}
        return (self._replace_exact("scoreboard_daily_raw", dcols, 3, want_days),
                self._replace_exact("scoreboard_lines_raw", lcols, 2, want_lines))

    def scoreboard_first_go_live(self, go_live: str) -> str:
        """The go-live date the scoreboard was first built with: recorded as `go_live` (stamped now) when none is yet,
        then never changed. Returns the recorded one."""
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO scoreboard_start_raw (id, first_go_live, recorded_at) "
                              "VALUES (1, ?, ?)", (go_live, utcnow()))
        return self.query("SELECT first_go_live FROM scoreboard_start_raw WHERE id = 1")[0][0]

    def replace_trading_days(self, days: Iterable[str]) -> int:
        """Make trading_days_raw exactly `days` (ISO dates). Returns how many it holds."""
        want = {d: (d,) for d in days}
        return self._replace_exact("trading_days_raw", ("day",), 1, want)

    def trading_day_count(self) -> int:
        """How many days the `trading_days` view serves: rule trading days that also have a final bar."""
        r = self.query("SELECT COUNT(*) FROM trading_days")
        return int(r[0][0]) if r else 0

    def account_institutions(self) -> dict[str, str]:
        """Each account label's `accounts.institution`: which broker or bank the account is at."""
        return {r[0]: r[1] for r in self.query("SELECT label, institution FROM accounts")}

    def company_sectors(self, symbols: list[str]) -> dict[str, str]:
        """Each of `symbols` that has a `securities.sector` on record, with it. Only companies have one."""
        out: dict[str, str] = {}
        for s in sorted(set(symbols)):
            r = self.query("SELECT sector FROM securities WHERE symbol = ? AND sector IS NOT NULL", (s,))
            if r:
                out[s] = r[0][0]
        return out

    def price_date_span(self) -> tuple[str, str] | None:
        """(first, last) date any price bar is on; None when there are no bars."""
        r = self.query("SELECT MIN(date), MAX(date) FROM prices")
        return (r[0][0], r[0][1]) if r and r[0][0] else None

    def _replace_exact(self, table: str, cols: tuple[str, ...], n_key: int, want: dict) -> int:
        """Make `table` exactly the rows of `want` (key -> full row, the key being the first `n_key` columns): a row
        already as it should be is not written, a key no longer wanted is deleted. One transaction."""
        with self.conn:
            return self._replace_exact_within(table, cols, n_key, want)

    def _replace_exact_within(self, table: str, cols: tuple[str, ...], n_key: int, want: dict) -> int:
        """`_replace_exact`'s work inside the caller's transaction, which commits it (or rolls it back)."""
        key_of = (lambda r: r[0]) if n_key == 1 else (lambda r: tuple(r[:n_key]))
        have = {key_of(tuple(r)): tuple(r) for r in self.query(f"SELECT {', '.join(cols)} FROM {table}")}
        where = " AND ".join(f"{c} = ?" for c in cols[:n_key])
        self.conn.executemany(f"DELETE FROM {table} WHERE {where}",
                              [(k,) if n_key == 1 else k for k in have if k not in want])
        self.conn.executemany(
            f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [v for k, v in want.items() if have.get(k) != v])
        return len(want)

    def _proposal_dict(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["notes"] = json.loads(d["notes"])
        d["sources"] = json.loads(d["sources"])
        d["parts"] = json.loads(d["parts"]) if d.get("parts") else []
        d["lines"] = []
        for r in self.query("SELECT * FROM allocation_lines_raw WHERE proposal_id = ? ORDER BY rowid", (d["id"],)):
            line = dict(r)
            line["reasons"] = tuple(x for x in line["reasons"].split(",") if x)
            line["sources"] = json.loads(line["sources"])
            d["lines"].append(line)
        return d

    def open_proposal(self, account_key: str) -> dict | None:
        """The account's open proposal (raw row, holds not applied) with its lines under "lines"; None when none."""
        rows = self.query("SELECT * FROM allocation_proposals_raw WHERE account_key = ? AND status = 'open'",
                          (account_key,))
        return self._proposal_dict(rows[0]) if rows else None

    def open_proposal_keys(self) -> list[str]:
        """Every account_key with an open proposal (raw rows), sorted."""
        return [r[0] for r in self.query(
            "SELECT account_key FROM allocation_proposals_raw WHERE status = 'open' ORDER BY account_key")]

    def last_spent_proposal(self, account_key: str) -> dict | None:
        """The account's newest `spent` proposal (by closed_at, then id), with its lines; None when none."""
        rows = self.query("SELECT * FROM allocation_proposals_raw WHERE account_key = ? AND status = 'spent' "
                          "ORDER BY closed_at DESC, id DESC LIMIT 1", (account_key,))
        return self._proposal_dict(rows[0]) if rows else None

    def write_proposal(self, p: AllocationProposal, *, created_at: str, checked_at: str | None,
                       replaces: int | None) -> int:
        """Add a proposal (status open) and its lines; with `replaces`, the old open proposal is closed as
        `replaced` (closed_at = created_at, closed_cash = this cash) in the same transaction. ValueError, nothing
        written, when `replaces` is not an open proposal or is another account's (its account_key differs). A second
        open proposal for an account is refused by the table (sqlite3.IntegrityError), as is a line of zero dollars;
        nothing else is checked here (the amounts are the checker's). Returns the new id."""
        with self.conn:
            if replaces is not None:
                n = self.conn.execute(
                    "UPDATE allocation_proposals_raw SET status = 'replaced', closed_at = ?, closed_cash = ? "
                    "WHERE id = ? AND status = 'open' AND account_key = ?",
                    (created_at, p.cash, replaces, p.account_key)).rowcount
                if n != 1:
                    raise ValueError(f"proposal {replaces} is not an open proposal of {p.account_key}")
            pid = self.conn.execute(
                "INSERT INTO allocation_proposals_raw (account_key, created_at, cash_date, cash, placed, waits, "
                "status, notes, sources, checked_at, account_type, score, verdict, fraction, parts, weeks_waited, "
                "forced, waiting_since, rules_version) VALUES (?,?,?,?,?,?, 'open', ?,?,?, ?,?,?,?,?,?,?,?,?)",
                (p.account_key, created_at, p.cash_date, p.cash, p.placed, p.waits,
                 json.dumps(list(p.notes), sort_keys=True), json.dumps(list(p.sources), sort_keys=True),
                 checked_at, p.account_type, p.score, p.verdict, p.fraction,
                 json.dumps(list(p.parts), sort_keys=True), p.weeks_waited, p.forced, p.waiting_since,
                 p.rules_version)).lastrowid
            for line, src in zip(p.lines, p.line_sources, strict=True):
                self.conn.execute(
                    "INSERT INTO allocation_lines_raw (proposal_id, symbol, dollars, target_gap, band, tilt, "
                    "reasons, sources) VALUES (?,?,?,?,?,?,?,?)",
                    (pid, line.symbol, line.dollars, line.target_gap, line.band, line.tilt,
                     ",".join(line.reasons), json.dumps(list(src), sort_keys=True)))
        return pid

    def close_proposal(self, proposal_id: int, *, closed_at: str, closed_cash: float) -> None:
        """Mark an open proposal `spent` (its cash was placed, in full or in part); ValueError, nothing written, when
        it is not open."""
        with self.conn:
            n = self.conn.execute(
                "UPDATE allocation_proposals_raw SET status = 'spent', closed_at = ?, closed_cash = ? "
                "WHERE id = ? AND status = 'open'", (closed_at, closed_cash, proposal_id)).rowcount
        if n != 1:
            raise ValueError(f"proposal {proposal_id} is not open")

    def check_split_cash(self, label: str, day: str) -> float | None:
        """For the checker: the account's USD cash_balances amount dated `day`; None when there is no such row."""
        r = self.query("SELECT c.amount FROM cash_balances c JOIN accounts a ON a.id = c.account_id "
                       "WHERE a.label = ? AND c.currency = 'USD' AND c.as_of_date = ?", (label, day))
        return r[0][0] if r else None

    def check_split_rows(self) -> list[dict]:
        """For the checker: every open raw proposal (id, account_key, cash_date, cash, verdict, fraction) with its lines (symbol,
        dollars, sources parsed), whether or not a hold covers it."""
        out = []
        for r in self.query("SELECT id, account_key, cash_date, cash, verdict, fraction FROM allocation_proposals_raw "
                            "WHERE status = 'open' ORDER BY id"):
            d = dict(r)
            d["lines"] = [{"symbol": l[0], "dollars": l[1], "sources": _json_or_raw(l[2])}
                          for l in self.query("SELECT symbol, dollars, sources FROM allocation_lines_raw "
                                              "WHERE proposal_id = ? ORDER BY rowid", (d["id"],))]
            out.append(d)
        return out

    # ---- the checker (prefix check_) ----------------------------------------
    def check_open_findings(self, check_name: str | None = None) -> list[sqlite3.Row]:
        """Findings not yet cleared, most recently seen first; just one check's when named."""
        sql = "SELECT * FROM check_findings WHERE cleared_at IS NULL"
        params: tuple = ()
        if check_name is not None:
            sql, params = sql + " AND check_name = ?", (check_name,)
        try:
            return self.query(sql + " ORDER BY last_seen DESC, id DESC", params)
        except sqlite3.OperationalError as e:
            if "no such table" not in str(e):         # a database that predates migration 0012 has no findings
                raise
            return []

    def check_open_findings_of(self, check_name: str, symbol: str) -> list[sqlite3.Row]:
        """One symbol's open hold and warn findings of one check (not info), oldest first."""
        return self.query("SELECT * FROM check_findings WHERE cleared_at IS NULL AND check_name = ? AND symbol = ? "
                          "AND severity IN ('hold', 'warn') ORDER BY date_from, id", (check_name, symbol))

    def check_open_count(self, severity: str) -> int:
        """How many findings of this severity are open now, from every check (0 before migration 0012)."""
        try:
            return self.query("SELECT COUNT(*) FROM check_findings WHERE cleared_at IS NULL AND severity = ?",
                              (severity,))[0][0]
        except sqlite3.OperationalError as e:
            if "no such table" not in str(e):
                raise
            return 0

    def check_record(self, check_name: str, findings: "Iterable[Finding]", now: str) -> None:
        """Record what one check found. A finding seen before gets its last_seen (and message, severity,
        evidence) updated and is reopened if it had been cleared; a new one is added. Then this check's open
        findings that were not in `findings` are cleared. Other checks' findings are not touched. All of it is
        one transaction: if anything raises (a None field, evidence that is not JSON), nothing changes."""
        findings = list(findings)
        with self.conn:
            for f in findings:
                self.conn.execute(
                    "INSERT INTO check_findings (check_name, symbol, field, date_from, date_to, severity, message, "
                    "evidence, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT (check_name, symbol, field, date_from) DO UPDATE SET date_to = excluded.date_to, "
                    "severity = excluded.severity, message = excluded.message, evidence = excluded.evidence, "
                    "last_seen = excluded.last_seen, cleared_at = NULL",
                    (check_name, f.symbol, f.field, f.date_from, f.date_to, f.severity, f.message,
                     json.dumps(f.evidence, sort_keys=True, default=str), now, now),
                )
            keep = {(f.symbol, f.field, f.date_from) for f in findings}
            for r in self.conn.execute("SELECT id, symbol, field, date_from FROM check_findings "
                                       "WHERE check_name = ? AND cleared_at IS NULL", (check_name,)).fetchall():
                if (r["symbol"], r["field"], r["date_from"]) not in keep:
                    self.conn.execute("UPDATE check_findings SET cleared_at = ? WHERE id = ?", (now, r["id"]))

    def check_last_run(self) -> sqlite3.Row | None:
        """The newest FULL check_runs row (more checks than the engine's own re-check runs, so `fdc sync --only engine`
        cannot make an old checker look fresh) or the newest run with an error (a full run whose checks nearly all
        raised ran few of them, and must still show), else the newest row of any kind; None when the checker never ran
        (or the database predates migration 0012: a status read does not migrate)."""
        try:
            rows = self.query("SELECT * FROM check_runs WHERE checks_run > ? OR error IS NOT NULL "
                              "ORDER BY finished_at DESC, run_id DESC LIMIT 1", (len(ENGINE_CHECK_NAMES),))
            if not rows:
                rows = self.query("SELECT * FROM check_runs ORDER BY finished_at DESC, run_id DESC LIMIT 1")
        except sqlite3.OperationalError as e:
            if "no such table" not in str(e):
                raise
            return None
        return rows[0] if rows else None

    def check_log_run(self, run_id: str, *, started_at: str, finished_at: str, derive_run_id: str | None,
                      checks_run: int, holds: int, warns: int, error: str | None) -> None:
        """One row per run. `holds` and `warns` mean FOUND BY THIS RUN (by the checks that ran in it); what is
        open overall is in check_findings (`check_open_count`)."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO check_runs (run_id, started_at, finished_at, derive_run_id, checks_run, "
                "holds, warns, error) VALUES (?,?,?,?,?,?,?,?)",
                (run_id, started_at, finished_at, derive_run_id, checks_run, holds, warns,
                 error[:4000] if error else None),
            )

    def check_derive_run_id(self) -> str | None:
        """The run_id of the newest derive step that finished ok: the derive a check run looked at."""
        return self._newest_derive_run_id()

    def check_score_rows(self) -> list[sqlite3.Row]:
        """Every row of valuation_scores_raw (what the engine wrote, not the view that applies holds), by symbol and metric,
        with the security's asset type (None when it has no securities row)."""
        return self.query("SELECT r.symbol, r.date, r.metric, r.value, r.percentile_5y, r.band, r.status, r.sources, "
                          "s.asset_type FROM valuation_scores_raw r LEFT JOIN securities s ON s.symbol = r.symbol "
                          "ORDER BY r.symbol, r.metric")

    def check_valuation_columns(self) -> list[str]:
        """The column names of valuation_daily: what a finding's `field` may name (besides '*')."""
        return [r["name"] for r in self.conn.execute("PRAGMA table_info(valuation_daily)")]

    # ---- the news wire (collectors/news.py) ----------------------------------
    def news_newest(self) -> str | None:
        """The newest stored story's created_at, or None with none."""
        return self.conn.execute("SELECT MAX(created_at) FROM news_wire").fetchone()[0]

    def news_upsert(self, rows: list[tuple]) -> int:
        """(id, created_at, updated_at, headline, summary, source, url, symbols, author) rows; a revised story
        replaces its row. Returns how many rows were written."""
        with self.conn:
            self.conn.executemany(
                "INSERT INTO news_wire (id, created_at, updated_at, headline, summary, source, url, symbols, author) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET created_at=excluded.created_at, "
                "updated_at=excluded.updated_at, headline=excluded.headline, summary=excluded.summary, "
                "source=excluded.source, url=excluded.url, symbols=excluded.symbols, author=excluded.author", rows)
        return len(rows)

    def quotes_insert(self, rows: list[tuple]) -> int:
        """(symbol, at, day, last, prev_close, change_pct) rows; the same trade twice is one row."""
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO intraday_quotes (symbol, at, day, last, prev_close, change_pct) "
                                  "VALUES (?,?,?,?,?,?)", rows)
        return len(rows)

    def news_prune(self, news_before: str, quotes_before: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM news_wire WHERE created_at < ?", (news_before,))
            self.conn.execute("DELETE FROM intraday_quotes WHERE at < ?", (quotes_before,))

    def held_symbols(self) -> set[str]:
        """Symbols in the latest position snapshots (positions_latest)."""
        return {r[0] for r in self.query("SELECT DISTINCT symbol FROM positions_latest")}

    # ---- the news log (derive/news_log.py; news_log_raw is a record, see migration 0039) -----------------------
    def news_log_held(self, label: str) -> set[str]:
        """The symbols in the newest positions of the account labelled `label` (positions_latest), its money market
        fund left out: that is the account's cash, not a holding. No such account: none."""
        return {r["symbol"] for r in self.query(
            "SELECT symbol, description, asset_type FROM positions_latest WHERE account = ?", (label,))
            if r["asset_type"] != "money_market" and not is_money_market(r["symbol"], r["description"])}

    def news_log_shares(self, label: str) -> set[str]:
        """The symbols of the account labelled `label` whose newest position shows shares: a quantity that is not
        zero. A feed can go on listing a sold name with none. The money market fund is left in: this answers only
        whether a name still has shares there."""
        return {r["symbol"] for r in self.query(
            "SELECT symbol FROM positions_latest WHERE account = ? AND ABS(quantity) > 1e-9", (label,))}

    def news_log_sources(self, symbols: Iterable[str]) -> tuple[list[tuple[str, CurrentReport]], list[Headline],
                                                                 list[dict]]:
        """What the news log is built from, as stored now: every stored 8-K of each of `symbols` as (symbol,
        report), found through the symbol's CIK (by symbol, filing date, accession; a symbol with no CIK has none);
        the symbols' feed headlines (by symbol, date, title); and every news wire story as {id, created_at,
        headline, source, url, symbols} by id, `symbols` being the stored JSON text (which names a story is about
        is for the builder to read). Never a story's summary or author."""
        reports: list[tuple[str, CurrentReport]] = []
        headlines: list[Headline] = []
        for symbol in sorted(set(symbols)):
            reports += [(symbol, CurrentReport(r["cik"], r["accession"], r["form"], r["filed"],
                                               tuple(part for part in r["items"].split(",") if part)))
                        for r in self.query(
                            "SELECT r.cik, r.accession, r.form, r.filed, r.items FROM current_reports r "
                            "JOIN securities s ON s.cik = r.cik WHERE s.symbol = ? ORDER BY r.filed, r.accession",
                            (symbol,))]
            headlines += [Headline(*r) for r in self.query(
                "SELECT symbol, date, title, outlet, url, published, feed_as_of FROM news_headlines "
                "WHERE symbol = ? ORDER BY date, title", (symbol,))]
        stories = [dict(r) for r in self.query(
            "SELECT id, created_at, headline, source, url, symbols FROM news_wire ORDER BY id")]
        return reports, headlines, stories

    def add_news_log(self, rows: Iterable[NewsLogRow], first_seen: str) -> int:
        """Add each row to news_log_raw unless the log already holds the item for its symbol: a filing by its
        accession; a story by its address, or by its day and lower-cased headline (the table's three unique
        indexes). A logged row is never rewritten, whatever `rows` says of it now. Only that is skipped: a row the
        table refuses (a tier or kind it does not allow, a missing value) raises sqlite3.IntegrityError and nothing
        of the call is written. One transaction. Returns how many were new."""
        added = 0
        with self.conn:
            for r in rows:
                added += self.conn.execute(
                    "INSERT INTO news_log_raw (symbol, date, tier, kind, outlet, headline, url, accession, items, "
                    "amended, first_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                    (r.symbol, r.date, r.tier, r.kind, r.outlet, r.headline, r.url, r.accession, r.items,
                     int(r.amended), first_seen)).rowcount
        return added

    # ---- filing documents (migration 0050; filing_documents_raw is a record of what SEC listed) ----------------
    def upsert_filing_docs(self, docs: Iterable[FilingDoc], now: datetime) -> int:
        """Add each filing to filing_documents_raw unless the table already holds that (symbol, accession): a listed
        row is never rewritten, whatever `docs` says of it now. One transaction. Returns how many were new."""
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        added = 0
        with self.conn:
            for d in docs:
                added += self.conn.execute(
                    "INSERT INTO filing_documents_raw (symbol, cik, accession, form, period_end, filed, primary_doc, "
                    "url, first_seen, kind) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (symbol, accession) DO NOTHING",
                    (d.symbol, d.cik, d.accession, d.form, d.period_end, d.filed, d.primary_doc, d.url,
                     stamp, d.kind)).rowcount
        return added

    def filing_docs_to_fetch(self, limit: int, symbols: list[str] | None = None) -> list[sqlite3.Row]:
        """The rows still to fetch (no file saved, no problem noted), at most `limit`, in the order to fetch them: each
        symbol's rows of one kind (periodic: 10-K, 10-Q, 20-F, 40-F; or 6-K) are ranked newest first, and a row's rank
        adds the rows of its kind that symbol already has saved; the queue takes rank 1 of every symbol, then rank 2, and
        so on, every 6-K after every periodic report, and earnings releases and proxies (migration 0051) between them. So a name with nothing saved goes before a newer report of a name
        that has one, and across runs the queue goes round every name (found live 2026-12-06: ranked without what was
        saved, a 20-F filed in February lost to every newer 10-Q on each run, and ASML, AZN, ERIC and VALE had nothing
        after five runs of 40). With `symbols`, only those symbols' rows. A filing listed under several symbols comes
        once per symbol."""
        # the group a row is queued in: 0 periodic reports, 1 earnings releases and proxies (migration 0051), 2 6-Ks
        group = ("(CASE WHEN {t}form IN ('6-K', '6-K/A') THEN 2 WHEN {t}kind <> 'report' THEN 1 ELSE 0 END)")
        have = ("(SELECT COUNT(*) FROM filing_documents_raw s WHERE s.symbol = r.symbol AND s.path IS NOT NULL "
                f"AND {group.format(t='s.')} = {group.format(t='r.')})")
        inner = (f"SELECT r.*, {group.format(t='r.')} AS grp, ROW_NUMBER() OVER (PARTITION BY r.symbol, "
                 f"{group.format(t='r.')} ORDER BY r.filed DESC) + {have} AS rnk "
                 "FROM filing_documents_raw r WHERE r.path IS NULL AND r.problem IS NULL")
        params: list = []
        if symbols is not None:
            if not symbols:
                return []
            inner += f" AND r.symbol IN ({','.join('?' * len(symbols))})"
            params += list(symbols)
        return self.query(f"SELECT * FROM ({inner}) ORDER BY grp, rnk, filed DESC, accession, symbol LIMIT ?",
                          [*params, limit])

    def filing_doc(self, symbol: str, accession: str) -> sqlite3.Row | None:
        """The filing_documents_raw row of `symbol`'s `accession`, or None when the table has none."""
        return next(iter(self.query("SELECT * FROM filing_documents_raw WHERE symbol = ? AND accession = ?",
                                    [symbol, accession])), None)

    def security_cik(self, symbol: str) -> tuple[bool, str | None]:
        """(whether `symbol` is on record, its CIK or None)."""
        row = next(iter(self.query("SELECT cik FROM securities WHERE symbol = ?", [symbol])), None)
        return (row is not None, row["cik"] if row else None)

    def set_filing_fetched(self, accession: str, path: str, size: int, now: datetime) -> None:
        """Record the saved file on every row of `accession` (one filing may be listed under several symbols)."""
        stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.conn:
            self.conn.execute(
                "UPDATE filing_documents_raw SET path = ?, bytes = ?, fetched_at = ?, problem = NULL "
                "WHERE accession = ?", (path, size, stamp, accession))

    def set_filing_problem(self, accession: str, problem: str) -> None:
        """Note why `accession`'s document was not kept (too_large | not_html | gone) on every row of it that has no file
        (a symbol's row already fetched is left alone)."""
        with self.conn:
            self.conn.execute("UPDATE filing_documents_raw SET problem = ? WHERE accession = ? AND path IS NULL",
                              (problem, accession))

    # ---- checkpoints (derive/checkpoints.py; checkpoints_raw is a record, see migration 0040) -------------------
    def checkpoint_first_day(self, day: str, recorded_at: str) -> str:
        """The day checkpoints began: recorded as `day` (stamped `recorded_at`) when none is yet, then never changed.
        Returns the recorded one."""
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO checkpoint_start_raw (id, first_day, recorded_at) "
                              "VALUES (1, ?, ?)", (day, recorded_at))
        return self.query("SELECT first_day FROM checkpoint_start_raw WHERE id = 1")[0][0]

    def checkpoint_entries(self) -> dict[str, dict] | None:
        """The gated brokerage entries of the targets file as they stood the first time it was read, {symbol:
        {tier, target}}; None while no run has read one (or before the first run)."""
        r = self.query("SELECT entries FROM checkpoint_start_raw WHERE id = 1")
        return None if not r or r[0][0] is None else json.loads(r[0][0])

    def checkpoint_remember_entries(self, entries: dict[str, dict]) -> bool:
        """Keep `entries` as the plan that stood before checkpoints began, unless one is kept already: it is written
        once and never changed. True when this call wrote it (False too when no first day is recorded yet)."""
        with self.conn:
            return self.conn.execute("UPDATE checkpoint_start_raw SET entries = ? WHERE id = 1 AND entries IS NULL",
                                     (json.dumps(entries, sort_keys=True),)).rowcount == 1

    def checkpoints_recorded(self) -> list[dict]:
        """Every checkpoint's key and the plan it was written with ({symbol, event, event_date, tier, target}), in
        the order they were recorded."""
        return [dict(r) for r in self.query(
            "SELECT symbol, event, event_date, tier, target FROM checkpoints_raw ORDER BY seen_at, rowid")]

    def checkpoint_trades(self, label: str, since: str) -> list[dict]:
        """The buys and sells of the account labelled `label` dated `since` or later ({trade_date, type, symbol}),
        by trade date then id, from the reconciled `transactions`; a money market fund's are left out (that is the
        account's cash moving). No such account: none."""
        return [{"trade_date": r["trade_date"], "type": r["type"], "symbol": r["symbol"]} for r in self.query(
            "SELECT t.trade_date, t.type, t.symbol, t.description, s.asset_type FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id LEFT JOIN securities s ON s.symbol = t.symbol "
            "WHERE a.label = ? AND t.type IN ('buy', 'sell') AND t.symbol IS NOT NULL AND t.symbol <> '' "
            "AND t.trade_date >= ? ORDER BY t.trade_date, t.id", (label, since))
            if r["asset_type"] != "money_market" and not is_money_market(r["symbol"], r["description"])]

    def checkpoint_units_after(self, label: str, symbol: str, day: str) -> float | None:
        """The units of `symbol` the account labelled `label` held at the end of `day`, by the replay
        (`holdings_daily`, on the first replayed day on or after `day`; 0.0 when it holds none then). None when the
        replay has no day on or after `day` yet: not known."""
        first = self.query("SELECT MIN(c.as_of_date) FROM cash_daily c JOIN accounts a ON a.id = c.account_id "
                           "WHERE a.label = ? AND c.as_of_date >= ?", (label, day))[0][0]
        if first is None:
            return None
        r = self.query("SELECT h.units FROM holdings_daily h JOIN accounts a ON a.id = h.account_id "
                       "WHERE a.label = ? AND h.as_of_date = ? AND h.symbol = ?", (label, first, symbol))
        return float(r[0][0]) if r else 0.0

    def checkpoint_units_before(self, label: str, symbol: str, day: str) -> float | None:
        """The units of `symbol` the account labelled `label` held at the end of the newest replayed day on or
        before `day` (`holdings_daily`; 0.0 when it holds none then). None when the replay has no day that early:
        not known. It answers from the newest day it has, so ask only of a day the replay has reached
        (`checkpoint_replayed_through`): a replay that ends before `day` cannot say what was held at its end."""
        last = self.query("SELECT MAX(c.as_of_date) FROM cash_daily c JOIN accounts a ON a.id = c.account_id "
                          "WHERE a.label = ? AND c.as_of_date <= ?", (label, day))[0][0]
        if last is None:
            return None
        r = self.query("SELECT h.units FROM holdings_daily h JOIN accounts a ON a.id = h.account_id "
                       "WHERE a.label = ? AND h.as_of_date = ? AND h.symbol = ?", (label, last, symbol))
        return float(r[0][0]) if r else 0.0

    def checkpoint_replayed_through(self, label: str) -> str | None:
        """The newest day the replay has for the account labelled `label` (`cash_daily`); None when it has none.
        What the account held on a day after it is not known yet, whatever `checkpoint_units_before` would give."""
        return self.query("SELECT MAX(c.as_of_date) FROM cash_daily c JOIN accounts a ON a.id = c.account_id "
                          "WHERE a.label = ?", (label,))[0][0]

    def checkpoint_ledgers_unread(self) -> set[str]:
        """The symbols whose figures ledger could not be read by the last `figures.run`: named in
        `ledger_problems_raw` with nothing of theirs published (no figure, no watch or reason watch row, and no metric
        of its list). A ledger that reads and only has a row in another unit is published, and is not one of them; nor
        is a list that reads with a fault in its plan, a rival it names that is missing, or a bad line of its
        outside.csv: those are problems of a list that was read, and never hold a name's checkpoints."""
        return {r[0] for r in self.query(
            "SELECT p.symbol FROM ledger_problems_raw p "
            "WHERE NOT EXISTS (SELECT 1 FROM company_figures_raw f WHERE f.symbol = p.symbol) "
            "AND NOT EXISTS (SELECT 1 FROM ledger_metrics_raw m WHERE m.symbol = p.symbol) "
            "AND NOT EXISTS (SELECT 1 FROM falsifier_watch_raw w WHERE w.symbol = p.symbol) "
            "AND NOT EXISTS (SELECT 1 FROM reason_watch_raw r WHERE r.symbol = p.symbol)")}

    def checkpoint_band_day(self, symbol: str, day: str) -> dict | None:
        """The band record's row for the symbol on `day` as {band, measures} (`measures` the stored JSON text), from
        the `band_history` view; None when the record has no row for that day."""
        r = self.query("SELECT band, measures FROM band_history WHERE symbol = ? AND date = ?", (symbol, day))
        return dict(r[0]) if r else None

    def checkpoint_figures(self, symbol: str, through: str) -> list[dict]:
        """The symbol's current ledger rows with a reported value whose period ended on or before `through`
        ({metric, period, period_end, value}), by period end then the row's id, so of two rows of a metric the
        later one is the newer. Every period length is given (a quarter, the year ending the same day): which
        one is the metric's newest value is the reader's rule. A guidance row has no value and is left out."""
        return [dict(r) for r in self.query(
            "SELECT metric, period, period_end, value FROM company_figures_raw WHERE symbol = ? "
            "AND value IS NOT NULL AND period_end <= ? ORDER BY period_end, row_id", (symbol, through))]

    def add_checkpoints(self, rows: Iterable[Checkpoint], seen_at: str) -> int:
        """Add each checkpoint to checkpoints_raw unless its (symbol, event, event_date) is already there: a recorded
        checkpoint is never rewritten, whatever `rows` says of it now. Only that is skipped: a row the table refuses
        (an event or band it does not allow) raises sqlite3.IntegrityError and nothing of the call is written. One
        transaction. Returns how many were new."""
        added = 0
        with self.conn:
            for r in rows:
                added += self.conn.execute(
                    "INSERT INTO checkpoints_raw (symbol, event, event_date, seen_at, close, high_52w, low_52w, "
                    "band, measures, pe, revenue_ttm, fcf_ttm, weight, maximum, tier, target, metrics, close_date) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (symbol, event, event_date) DO NOTHING",
                    (r.symbol, r.event, r.event_date, seen_at, r.close, r.high_52w, r.low_52w, r.band,
                     None if r.measures is None else json.dumps(r.measures, sort_keys=True), r.pe, r.revenue_ttm,
                     r.fcf_ttm, r.weight, r.maximum, r.tier, r.target, json.dumps(r.metrics, sort_keys=True),
                     r.close_date)).rowcount
        return added

    # ---- the workbooks (export/workbook.py; every method here only reads) ---------------------------------------
    def workbook_statements(self, symbol: str, period_kind: str) -> list[dict]:
        """The symbol's `statement_lines` rows of one period kind (`quarter` or `annual`) as {line_item, period_end,
        fiscal_year, fiscal_quarter, value, filed}, by period end then line. A symbol with no CIK has none."""
        return [dict(r) for r in self.query(
            "SELECT line_item, period_end, fiscal_year, fiscal_quarter, value, filed FROM statement_lines "
            "WHERE symbol = ? AND period_kind = ? ORDER BY period_end, line_item", (symbol, period_kind))]

    def workbook_figures(self, symbol: str) -> list[dict]:
        """The symbol's current ledger rows ({metric, label, kind, unit, period_end, period, value, low, high,
        source, checked, confirmed, status}), by period end then the row's id: what `company_figures` shows, in the
        file's order. `confirmed` (0 while the list is only proposed) and `status` are the metric list's."""
        return [dict(r) for r in self.query(
            "SELECT metric, label, kind, unit, period_end, period, value, low, high, source, checked, confirmed, "
            "status FROM company_figures_raw WHERE symbol = ? ORDER BY period_end, row_id", (symbol,))]

    def workbook_ranges(self, symbol: str) -> dict[str, tuple[float | None, float | None]]:
        """The symbol's `price_range_52w` rows as {date: (high_52w, low_52w)}."""
        return {r[0]: (r[1], r[2]) for r in self.query(
            "SELECT date, high_52w, low_52w FROM price_range_52w WHERE symbol = ?", (symbol,))}

    def workbook_bands(self, symbol: str) -> list[dict]:
        """The symbol's rows of the band record ({date, band, measures}, `measures` the stored JSON text), oldest
        first, from the `band_history` view: what was recorded, nothing worked out."""
        return [dict(r) for r in self.query(
            "SELECT date, band, measures FROM band_history WHERE symbol = ? ORDER BY date", (symbol,))]

    def workbook_reactions(self, symbol: str) -> list[dict]:
        """The symbol's `earnings_reactions` rows ({report_date, time_of_day, move, market_move, reaction_date}), by
        report date."""
        return [dict(r) for r in self.query(
            "SELECT report_date, time_of_day, move, market_move, reaction_date FROM earnings_reactions "
            "WHERE symbol = ? ORDER BY report_date", (symbol,))]

    def workbook_news(self, symbol: str) -> list[dict]:
        """The symbol's `news_log` rows ({date, tier, kind, outlet, headline, url, items, amended}, `outlet` the
        view's `outlet_name`), newest first."""
        return [dict(r) for r in self.query(
            "SELECT date, tier, kind, outlet_name AS outlet, headline, url, items, amended FROM news_log "
            "WHERE symbol = ? ORDER BY date DESC, id DESC", (symbol,))]

    def workbook_checkpoints(self, symbol: str) -> list[dict]:
        """The symbol's `checkpoints` rows (every column of the view), by event date then the time each was seen."""
        return [dict(r) for r in self.query(
            "SELECT * FROM checkpoints WHERE symbol = ? ORDER BY event_date, seen_at, event", (symbol,))]

    def workbook_trades(self, label: str, symbol: str) -> list[dict]:
        """The buys and sells of `symbol` in the account labelled `label`, and in no other, as {trade_date, type,
        units, price, amount}, by trade date then id, from the reconciled `transactions`. Never the account, its
        number or a transaction's description. No such account: none."""
        return [dict(r) for r in self.query(
            "SELECT t.trade_date, t.type, t.units, t.price, t.amount FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id WHERE a.label = ? AND t.symbol = ? "
            "AND t.type IN ('buy', 'sell') ORDER BY t.trade_date, t.id", (label, symbol))]

    def check_held_symbols(self) -> list[str]:
        """Symbols in the latest position snapshots (positions_latest)."""
        return sorted(self.held_symbols())

    def check_benchmark_symbols(self) -> list[str]:
        """The symbols marked as benchmarks, in symbol order."""
        return [r[0] for r in self.query("SELECT symbol FROM securities WHERE benchmark = 1 ORDER BY symbol")]

    def check_newest_valuation(self) -> list[sqlite3.Row]:
        """The newest valuation_daily row of every symbol, raw (no holds applied), with the symbol's asset type
        (None when the symbol has no securities row)."""
        return self.query(
            "SELECT v.*, s.asset_type FROM valuation_daily v LEFT JOIN securities s ON s.symbol = v.symbol "
            "WHERE v.date = (SELECT MAX(v2.date) FROM valuation_daily v2 WHERE v2.symbol = v.symbol) "
            "ORDER BY v.symbol")

    def check_asset_types(self) -> dict[str, str]:
        return {r[0]: r[1] for r in self.query("SELECT symbol, asset_type FROM securities")}

    def check_sec_companies(self) -> list[tuple[str, str]]:
        """(symbol, cik) of every stock the SEC collector has fetched at least once, in symbol order."""
        return [(r[0], r[1]) for r in self.query(
            "SELECT symbol, cik FROM securities WHERE asset_type = 'stock' AND cik IS NOT NULL "
            "AND last_sec_fetch IS NOT NULL ORDER BY symbol")]

    def check_sec_accessions(self, cik: str) -> set[str]:
        """Every accession number the warehouse holds SEC facts for, for this CIK, as SEC writes them."""
        return {r[0] for r in self.query("SELECT DISTINCT accn FROM sec_facts WHERE cik = ?", (cik,))}

    def check_report_periods(self, cik: str) -> set[str]:
        """The period ends this CIK's own reports (`report_facts`) give a statement's flows for: a figure over a span
        (a quarter, a year to date, a year), not a balance alone."""
        return {r[0] for r in self.query(
            "SELECT DISTINCT period_end FROM report_facts WHERE cik = ? AND period_start <> ''", (cik,))}

    def check_final_bars(self, symbol: str, limit: int) -> list[tuple[str, float, float, str, str | None]]:
        """The last `limit` final bars as ascending (date, close, split_factor, source, fetched_at): the shape
        `check/basis.traded` reads."""
        rows = self.query("SELECT date, close, split_factor, source, fetched_at FROM prices WHERE symbol = ? "
                          "AND final = 1 ORDER BY date DESC LIMIT ?", (symbol, limit))
        return [(r[0], r[1], r[2], r[3], r[4]) for r in reversed(rows)]

    def check_splits(self, symbol: str) -> list[tuple[str, float]]:
        """The symbol's splits from every stored bar, final or not, as ascending (date, factor): what `check/basis.traded`
        counts. The checker's own query, not `splits_of`, which is what derive reads."""
        return [(r[0], r[1]) for r in self.query(
            "SELECT date, split_factor FROM prices WHERE symbol = ? AND split_factor IS NOT NULL "
            "AND split_factor NOT IN (0, 1) ORDER BY date", (symbol,))]

    def check_newest_final_bar(self, symbol: str) -> tuple[str, float, float, str] | None:
        """The newest final bar as (date, close, split_factor, source), or None when there is none."""
        r = self.query("SELECT date, close, split_factor, source FROM prices WHERE symbol = ? AND final = 1 "
                       "ORDER BY date DESC LIMIT 1", (symbol,))
        return (r[0][0], r[0][1], r[0][2], r[0][3]) if r else None

    def check_first_seen(self) -> dict[str, str]:
        """The day each symbol first appeared in the warehouse (securities.first_seen)."""
        return {r[0]: r[1] for r in self.query("SELECT symbol, first_seen FROM securities")}

    def check_first_price_date(self, symbol: str) -> str | None:
        r = self.query("SELECT MIN(date) FROM prices WHERE symbol = ?", (symbol,))
        return r[0][0] if r else None

    def check_annual_lines(self, cik: str | None = None) -> list[sqlite3.Row]:
        """Every annual financial_line_items row (just one company's when `cik` is given) as (cik, line_item,
        period_end, fiscal_year, value, accn), by cik, line item and period end: the raw table, not company_lines
        (which blanks held rows)."""
        where, params = ("AND cik = ? ", (cik,)) if cik is not None else ("", ())
        return self.query("SELECT cik, line_item, period_end, fiscal_year, value, accn FROM financial_line_items "
                          f"WHERE period_kind = 'annual' {where}ORDER BY cik, line_item, period_end", params)

    def check_own_symbols(self) -> list[str]:
        """The names the checker warns about beyond holds: the held symbols (positions_latest) plus the candidates
        the collector bands (candidate_bands_raw), each once, in symbol order."""
        candidates = {r[0] for r in self.query("SELECT symbol FROM candidate_bands_raw")}
        return sorted(self.held_symbols() | candidates)

    def check_filing_currency(self, cik: str, accn: str) -> str:
        """The currency a filing reported in, as company_lines (0056) gives it: 'USD' unless the filing's own facts
        (report_facts) carry a unit other than USD / shares, then that unit. A line item's value is always dollars;
        a currency other than USD means it was converted."""
        r = self.query("SELECT MIN(unit) FROM report_facts WHERE cik = ? AND accn = ? AND unit NOT IN ('USD', 'shares')",
                       (cik, accn))
        return (r[0][0] if r else None) or "USD"

    def check_annual_periods(self) -> list[sqlite3.Row]:
        """Every annual period of every company as (cik, period_end, fiscal_year, accns), one row per label a period
        carries (its line items may disagree), by cik, period end and label; accns is the period's accessions, joined
        by commas. The raw table, not company_lines."""
        return self.query("SELECT cik, period_end, fiscal_year, GROUP_CONCAT(DISTINCT accn) AS accns "
                          "FROM financial_line_items WHERE period_kind = 'annual' "
                          "GROUP BY cik, period_end, fiscal_year ORDER BY cik, period_end, fiscal_year")

    def check_symbols_by_cik(self) -> dict[str, list[str]]:
        """cik -> every symbol with that CIK, in symbol order: the symbols company_lines serves a company's lines
        under (two share classes of one filer share a CIK)."""
        out: dict[str, list[str]] = {}
        for r in self.query("SELECT cik, symbol FROM securities WHERE cik IS NOT NULL ORDER BY cik, symbol"):
            out.setdefault(r[0], []).append(r[1])
        return out

    def check_sic_by_cik(self) -> dict[str, int]:
        """cik -> SEC's SIC code (securities.sic, as company_lines serves it), for every CIK one of whose symbols has
        one."""
        return {r[0]: r[1] for r in self.query("SELECT cik, MAX(sic) FROM securities WHERE cik IS NOT NULL "
                                               "AND sic IS NOT NULL GROUP BY cik")}

    def check_line_item_names(self) -> set[str]:
        """Every line item name the concept map or financial_line_items knows: a statement-line hold's `field`."""
        return {r[0] for r in self.query("SELECT line_item FROM concept_map UNION SELECT line_item FROM "
                                         "financial_line_items")}

    def check_final_dates(self, symbol: str, start: str, end: str) -> set[str]:
        """Dates with a final bar between `start` and `end`, both included."""
        return {r[0] for r in self.query("SELECT date FROM prices WHERE symbol = ? AND final = 1 "
                                         "AND date BETWEEN ? AND ?", (symbol, start, end))}

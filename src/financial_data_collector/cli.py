"""fdc command line."""
from __future__ import annotations

import argparse
import csv
import getpass
import sys
import time
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

from rich.text import Text

from . import __version__, heartbeat, http, ui
from .collectors import market_history
from .config import ConfigError, init_project, load_config
from .connections import service, simplefin
from .connections.base import ConnectionFailed
from .connections.keys import ENV_REF, KeyHome, SnapTradeKeys
from .connections.names import KINDS
from .connections.redact import redact
from .ingest import ingest_file
from .readonly import UnsafeSql, run_readonly
from .store import Store
from .symbols import canonical
from .sync import ORIGINS, STALE_HOURS, STEPS, run_sync

SNAPTRADE_SITE = "https://dashboard.snaptrade.com/"
SNAPTRADE_STEPS = (
    "1. Sign in at SnapTrade (free for personal use) and connect each brokerage there.\n"
    "2. Create a personal API key: a client id and a consumer key.\n"
    "3. Paste them below. What you type stays hidden and is checked with SnapTrade right away."
)
SIMPLEFIN_STEPS = (
    "1. Sign in at SimpleFIN Bridge ($15 a year) and connect each bank and card there.\n"
    "2. Choose New app and copy the setup token it shows. It works once.\n"
    "3. Paste it below. What you type stays hidden."
)
_ask = getpass.getpass      # hidden input; tests replace it
_open = webbrowser.open     # tests replace it
_sleep = time.sleep         # the pause between SEC requests; tests replace it


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fdc", description="Local SQLite warehouse for your brokerage positions.")
    p.add_argument("--root", default=".", help="project folder holding config.toml (default: current directory)")
    p.add_argument("--version", action="version", version=f"fdc {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create data/, inbox/, config.toml, .env and the database")
    s = sub.add_parser("sync", help="ingest, fetch prices and SEC facts, derive analytics, export feed files")
    s.add_argument("--only", help=f"comma list of steps to run ({', '.join(STEPS)})")
    s.add_argument("--skip", help="comma list of steps to skip")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--origin", choices=ORIGINS, default="manual",
                   help="who started this run: the scheduled task passes scheduled, fdc console passes console")
    i = sub.add_parser("import", help="ingest one export file or a folder of them (files are not moved)")
    i.add_argument("path")
    i.add_argument("--account", help="account label for history files that carry none")
    nw = sub.add_parser("news", help="poll Alpaca's news feed and intraday snapshots once (the news wire)")
    nw.add_argument("--origin", default="manual", choices=["manual", "scheduled"])
    fl = sub.add_parser("filing", help="fetch one company's SEC filings now, or one filing of it by accession number")
    fl.add_argument("symbol")
    fl.add_argument("accession", nargs="?", help="a filing of that company, such as 0001018724-26-000040")
    sub.add_parser("status", help="last run per step, staleness, row counts")
    q = sub.add_parser("query", help="run a read-only SQL statement")
    q.add_argument("sql")
    q.add_argument("--csv", action="store_true")
    q.add_argument("--limit", type=int, default=500)
    m = sub.add_parser("mcp", help="run the read-only MCP server for Claude Desktop (stdio)")
    m.add_argument("--print-config", action="store_true", help="print the claude_desktop_config.json snippet")
    e = sub.add_parser("export", help="write the cockpit feed files (prices, dividends, fundamentals) now")
    e.add_argument("--dir", help="target folder (default: [export.cockpit].dir from config.toml)")
    ck = sub.add_parser("check", help="run the independent checks of the valuation numbers and record what they find")
    ck.add_argument("--only", nargs="+", metavar="NAME", help="run only these checks")
    ck.add_argument("--summary", action="store_true",
                    help="list every open finding (holds first) instead of running the checks")
    c = sub.add_parser("connect", help="connect a brokerage (snaptrade) or a bank (simplefin) with your own key")
    c.add_argument("service", choices=service.NAMES)
    c.add_argument("--with-user", action="store_true", help="a SnapTrade key that has a registered user (four values)")
    c.add_argument("--no-browser", action="store_true", help="don't open the service's site")
    sub.add_parser("connections", help="every connection: when it last worked, its accounts, its last error")
    d = sub.add_parser("disconnect", help="forget a connection's key; stored history stays")
    d.add_argument("name", choices=service.NAMES)
    a = sub.add_parser("accounts", help="every account, its kind, limit and rate; 'accounts set' changes them")
    asub = a.add_subparsers(dest="action")
    s2 = asub.add_parser("set", help="confirm or correct an account's kind, set a card's limit or a yearly rate")
    s2.add_argument("label")
    s2.add_argument("--kind", choices=KINDS)
    s2.add_argument("--limit", type=float, help="a card's or line's credit limit")
    s2.add_argument("--rate", type=float, help="yearly rate in percent: what cash earns or debt costs")
    k = sub.add_parser("console", help="a live screen: what runs, where its data comes from, when it ran; "
                                       "run a step from it")
    k.add_argument("--once", action="store_true",
                   help="print the screen's content once and exit (what a pipe or a log gets)")
    return p


def _csv_list(s: str | None) -> list[str] | None:
    return [x.strip() for x in s.split(",") if x.strip()] if s else None


def cmd_init(root: Path) -> int:
    created = init_project(root)
    for c in created:
        ui.console.print(Text("created ", style="green") + Text(c))
    cfg = load_config(root)
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    store.close()
    ui.console.print(Text("database ready: ") + Text(str(cfg.db_path), style="bold"))
    steps = [
        "1. Open .env and set SEC_USER_AGENT to your name and email (SEC requires a contact line).",
        "2. Connect a brokerage: fdc connect snaptrade   (or a bank: fdc connect simplefin)",
        "   Or download a Fidelity \"Portfolio Positions\" export and drop it in inbox/.",
        "3. Run: fdc sync   (the first run fetches five years of prices and every SEC filing)",
    ]
    if cfg.snaptrade_dir and cfg.snaptrade_dir.is_dir():
        steps.append(f"   A SnapTrade export folder was found at {cfg.snaptrade_dir}; it will be ingested too.")
    if cfg.investing_dir and cfg.investing_dir.is_dir():
        steps.append(f"   Research tickers found at {cfg.investing_dir} join the universe.")
    ui.console.print(ui.panel("\n".join(steps), "Next steps"))
    return 0


def _steps_table(report) -> object:
    rows = [[s.step, ui.badge(s.status), s.rows, s.message] for s in report.steps]
    title = "sync (dry run)" if report.dry_run else f"sync {report.run_id}"
    return ui.table(["step", "status", "rows", "message"], rows, title=title)


def cmd_sync(root: Path, args) -> int:
    cfg = load_config(root)
    only, skip = _csv_list(args.only), _csv_list(args.skip)
    if ui.console.is_terminal and not args.dry_run:
        with ui.console.status("sync starting") as live:
            report = run_sync(cfg, only=only, skip=skip, dry_run=False, origin=args.origin,
                              progress=lambda step, detail: live.update(Text(f"{step} ", style="bold") + Text(detail)))
    else:
        report = run_sync(cfg, only=only, skip=skip, dry_run=args.dry_run, origin=args.origin)
    ui.console.print(_steps_table(report))
    return report.exit_code


def cmd_import(root: Path, args) -> int:
    cfg = load_config(root)
    target = Path(args.path)
    files = sorted(p for p in target.iterdir() if p.is_file()) if target.is_dir() else [target]
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    try:
        for f in files:
            if market_history.is_shiller_file(f):     # not the file router's: the market step reads it from the inbox
                if f.resolve().parent == cfg.inbox.resolve():
                    said = f"{f.name}: left for fdc sync (its market step reads it from the inbox)"
                else:                                  # anywhere else, no sync ever sees it
                    said = (f"{f.name}: drop it into the inbox ({cfg.inbox}): fdc sync's market step reads "
                            "Shiller's file there, and nowhere else")
                ui.console.print(Text(said, style="yellow"))
                continue
            r = ingest_file(store, f, account=args.account)
            if r.skipped:
                ui.console.print(Text(f"{f.name}: skipped - {r.skipped}", style="yellow"))
            else:
                ui.console.print(Text(f"{f.name}: {r.kind}, {r.rows} rows", style="green"))
            for w in r.warnings:
                ui.console.print(Text(f"  warning: {w}", style="dark_orange"))
    finally:
        store.close()
    return 0


def cmd_status(root: Path) -> int:
    cfg = load_config(root)
    if not cfg.db_path.exists():
        ui.error("no database yet")
        ui.hint("run: fdc init")
        return 2
    store = Store.open(cfg.db_path, migrate=False)
    try:
        runs = {r["step"]: r for r in store.sync_status()}
        rows = []
        for step in STEPS:
            r = runs.get(step)
            if r is None:
                rows.append([step, ui.badge("never"), "", None, ""])
                continue
            age = r["age_hours"] or 0
            status = ui.badge(r["status"])
            if age > STALE_HOURS.get(step, 48):
                status = Text(f"{r['status']} STALE", style="dark_orange")
            rows.append([step, status, f"{age} h ago", r["rows_written"], (r["message"] or "")[:110]])
        ui.console.print(ui.table(["step", "status", "age", "rows", "message"], rows, title="last sync"))
        ui.console.print(Text("latest snapshot: ") + Text(store.latest_snapshot_date() or "none", style="bold"))
        ui.console.print(_check_line(store))
        counts = store.counts()
        ui.console.print(ui.table(["table", "rows"], [[k, v] for k, v in counts.items()], title="rows"))
    finally:
        store.close()
    if not cfg.sec_user_agent:
        ui.hint("SEC_USER_AGENT is not set in .env; the sec step will be skipped until it is")
    if not cfg.tiingo_token:
        ui.hint("TIINGO_API_TOKEN is not set; prices come from yfinance (add a free Tiingo token for a faster, cleaner feed)")
    return 0


def _check_line(store: Store) -> Text:
    """`check  <age>  <holds> holds, <warns> warnings`: the checker's last run and what is open now."""
    from .console.model import checker_state, fmt_age

    c = checker_state(store, datetime.now(timezone.utc))
    if c.age_hours is None:
        return Text("check  never run", style="dim")
    line = f"check  {fmt_age(c.age_hours)}  {c.holds} holds, {c.warns} warnings"
    if c.errored:
        line += ", last run had errors"
    if c.stale:
        line += "  STALE"
    return Text(line, style="dark_orange" if c.stale or c.errored else "")


def cmd_news(root: Path, args) -> int:
    """One poll of the news wire, recorded as step "news" in sync_runs. It waits up to 30 s for a sync's write lock;
    a lock it can't get is one line and the next poll catches up from the cursor."""
    import json as _json
    import uuid

    from .collectors import news

    cfg = load_config(root)
    if not (cfg.apca_key_id and cfg.apca_secret):
        ui.console.print(Text("news: no Alpaca key (APCA_API_KEY_ID / APCA_API_SECRET_KEY in .env); skipped"))
        return 0
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    store.conn.execute("PRAGMA busy_timeout=30000")
    started = datetime.now(timezone.utc)
    run_id = f"news-{started.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"

    def fetch(url: str, headers: dict) -> bytes:
        return http.fetch(url, headers=headers, retries=2)

    try:
        stories, quotes = news.poll(store, fetch, cfg.apca_key_id, cfg.apca_secret, started)
        status, msg, code = "ok", f"{stories} stories, {quotes} quotes", 0
    except news.NewsError as e:
        status, msg, code, stories = "error", str(e), 1, 0
    except Exception as e:  # noqa: BLE001 - a locked database or anything else: one line, next poll catches up
        status, msg, code, stories = "error", f"{type(e).__name__}: {e}", 1, 0
    try:
        store.log_run(run_id, "news", status, stories, msg, started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                         datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), origin=args.origin)
    except Exception:  # noqa: BLE001 - the line below still says how it went
        pass
    ui.console.print(Text(f"news: {msg}", style="dark_orange" if code else ""))
    return code


def _now() -> datetime:
    return datetime.now(timezone.utc)       # tests replace it


FILING_DOWNLOADS = 6        # `fdc filing SYMBOL` downloads at most this many of the name's newest documents


def cmd_filing(root: Path, args) -> int:
    """List one company's filings at SEC and download its newest missing documents (or one filing, by accession), now.
    This is what Claude OS's "Fetch now" runs. It waits for a running sync, is recorded as step "filing" in sync_runs
    and prints one line; exit 0 on success, 1 on a problem (an unknown symbol, a failed request), 2 when the SEC
    User-Agent isn't set. With an accession the exit code says whether that filing now has a stored file (0) or not (1,
    e.g. it isn't one of the company's); a problem listing the company's filings is then a note on the success line."""
    import uuid

    from .collectors import filings as filings_mod
    from .collectors import sec_cik

    cfg = load_config(root)
    if not cfg.sec_user_agent:
        raise ConfigError("SEC_USER_AGENT is not set; SEC refuses anonymous clients (see .env.example)")
    folder = cfg.filings.dir
    if folder is None:
        raise ConfigError("no filings folder: set [filings] dir in config.toml")
    agent = cfg.sec_user_agent
    symbol = canonical(args.symbol)
    waited = heartbeat.wait_for_turn(cfg.heartbeat_path, now=_now(), sleep=time.sleep)
    if waited:
        ui.console.print(Text(f"waited {waited:.0f} s for another sync"))
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    store.conn.execute("PRAGMA busy_timeout=30000")
    started = _now()
    run_id = f"filing-{started.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"

    asked = 0           # requests made to SEC this run: a pause comes before every one after the first

    def fetch(url: str, headers: dict) -> bytes:
        nonlocal asked
        asked += 1
        return http.fetch(url, headers=headers, retries=2)

    def pace() -> None:
        if asked:
            _sleep(filings_mod.PAUSE_SECONDS)

    rows, problems, line = 0, [], ""
    listed = fetched = 0
    stored = False          # with an accession: its document is now saved
    try:
        on_record, cik = store.security_cik(symbol)
        if not cik:         # not recorded yet: SEC's own ticker list says whether it files
            found = sec_cik.lookup(sec_cik.load_cik_map(cfg.cache_dir / "company_tickers.json", fetch, agent, started),
                                   symbol)
            if found is None:
                problems.append(f"{symbol}: no SEC filer on record")
            else:
                cik, name = found
                if not on_record:
                    store.upsert_security(symbol, description=name, asset_type="stock")
                store.set_security_cik(symbol, cik, name)
        if cik:
            names = [(symbol, cik)]
            pace()          # after the ticker list, when it was asked for
            res = filings_mod.collect_filings(store, names, folder, fetch=fetch, sleep=_sleep, user_agent=agent,
                                              today=started.date(), now=started,
                                              max_downloads=0 if args.accession else FILING_DOWNLOADS)
            fetched, listed = res.fetched, res.listed
            problems += res.problems
            if args.accession:
                pace()
                problem = filings_mod.fetch_one(store, symbol, args.accession.strip(), folder, fetch=fetch,
                                                user_agent=agent, now=started, pause=pace)
                if problem:
                    problems.append(f"{symbol}: {problem}")
                else:
                    fetched = 1
                    stored = True
            rows = res.new + fetched
            line = f"{symbol}: {res.new} new, {fetched} fetched"
    except Exception as e:  # noqa: BLE001 - a locked database, SEC down, anything: one line, the next run catches up
        problems.append(f"{symbol}: {type(e).__name__}: {e}")
    if stored:          # the filing asked for is saved: a problem listing the company's filings is a note, not a failure
        msg = redact("; ".join([line, *problems]), [agent])
    else:
        msg = redact("; ".join(problems) if problems else line, [agent])
    # as the sync step: SEC answering nothing at all (no list read, no document saved) is an error, other problems a warning
    status = "ok" if not problems else "error" if not (listed or fetched) else "warning"
    try:
        store.log_run(run_id, "filing", status, rows, msg, started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), origin="manual")
    except Exception:  # noqa: BLE001 - the line below still says how it went
        pass
    store.close()
    ui.console.print(Text(msg, style="dark_orange" if problems else ""))
    return 1 if problems and not stored else 0


def cmd_query(root: Path, args) -> int:
    cfg = load_config(root)
    try:
        cols, rows, truncated = run_readonly(cfg.db_path, args.sql, limit=args.limit)
    except UnsafeSql as e:
        ui.error(f"refused: {e}")
        return 1
    if args.csv:
        w = csv.writer(sys.stdout, lineterminator="\n")
        w.writerow(cols)
        w.writerows(rows)
        return 0
    footer = f"truncated at {args.limit} rows; use --limit" if truncated else f"{len(rows)} row{'s' if len(rows) != 1 else ''}"
    ui.console.print(ui.table(cols, rows, footer=footer))
    return 0


def cmd_export(root: Path, args) -> int:
    from .export.cockpit import export_cockpit
    from .universe import build_universe

    cfg = load_config(root)
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    try:
        universe = build_universe(store, cfg.watchlist, classify=cfg.classify, investing_dir=cfg.investing_dir,
                                  include_benchmarks=False)
        results = export_cockpit(store, cfg, universe, datetime.now(timezone.utc),
                                 out_dir=Path(args.dir) if args.dir else None)
    finally:
        store.close()
    styles = {"written": "green", "unchanged": "dim", "skipped": "yellow"}
    for name, status in results:
        ui.console.print(Text(f"{name}: {status}", style=styles.get(status, "")))
    if all(s == "skipped" for _, s in results):
        ui.error("target folder missing")
        ui.hint("pass --dir or set [export.cockpit].dir in config.toml")
        return 2
    return 0


_SEVERITY_ORDER = {"hold": 0, "warn": 1, "info": 2}


def _check_summary(cfg) -> int:
    """One line per open finding, holds first, then warnings, then notes; within a severity by symbol, then field.
    Reads only: it runs no check."""
    from . import readonly

    if not cfg.db_path.exists():
        ui.error("no database yet")
        ui.hint("run: fdc init")
        return 2
    store = readonly.open_store(cfg.db_path)
    try:
        rows = sorted(store.check_open_findings(),
                      key=lambda r: (_SEVERITY_ORDER[r["severity"]], r["symbol"], r["field"], r["date_from"]))
        never_ran = store.check_last_run() is None
    finally:
        store.close()
    if not rows:
        ui.console.print("check: the checker has not run yet" if never_ran else "check: nothing open")
    for r in rows:
        # soft_wrap: a finding is one line however long its message; Text: the message is a check's words, not markup
        ui.console.print(Text(f"{r['severity'].upper()}  {r['symbol']}  {r['field']}  from {r['date_from']}  "
                              f"{r['check_name']}: {r['message']}"), soft_wrap=True)
    return 0


def cmd_check(root: Path, args) -> int:
    from . import check

    cfg = load_config(root)
    if args.summary:
        return _check_summary(cfg)
    # valuation_latest.checked_at is the finish time of the newest check run whose derive_run_id is the newest ok
    # derive; a check that ran while a sync was mid-derive would cover the previous derive, so wait for a running
    # sync first
    waited = heartbeat.wait_for_turn(cfg.heartbeat_path, now=datetime.now(timezone.utc), sleep=time.sleep)
    if waited:
        ui.console.print(Text(f"waited {waited:.0f} s for another sync"))
    rep = check.run_check(cfg, fetch=http.fetch, only=args.only)
    errs = len(rep.errors)
    line = (f"check: {rep.holds} holds found, {rep.open_holds} open, {rep.warns} warnings, "
            f"{errs} errors (run {rep.run_id})")
    ui.console.print(Text(line, style="dark_orange" if errs else ""))
    for e in rep.errors:
        ui.console.print(Text(f"  {e}", style="dark_orange"))
    return 1 if errs else 0


def cmd_mcp(root: Path, args) -> int:
    from . import mcp_server

    cfg = load_config(root)
    if args.print_config:
        print(mcp_server.print_config(root))
        return 0
    mcp_server.serve(cfg.db_path)
    return 0


def _accounts_table(rows) -> object:
    body = [[r.label, r.institution, r.account_type + ("" if r.kind_confirmed else " (guessed)")] for r in rows]
    return ui.table(["account", "institution", "kind"], body, title="accounts found")


def cmd_connect(root: Path, args) -> int:
    cfg = load_config(root)
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    home = KeyHome.for_root(cfg.root)
    now = datetime.now(timezone.utc)
    try:
        if args.service == "snaptrade":
            ui.console.print(ui.panel(SNAPTRADE_STEPS, "Connect your brokerages"))
            if not args.no_browser:
                _open(SNAPTRADE_SITE)
            client_id = _ask("Client id: ").strip()
            consumer_key = _ask("Consumer key: ").strip()
            user_id = user_secret = None
            if args.with_user:
                user_id = _ask("User id: ").strip()
                user_secret = _ask("User secret: ").strip()
            if not client_id or not consumer_key or (args.with_user and not (user_id and user_secret)):
                ui.error("every value is needed")
                return 2
            found, notes = service.connect_snaptrade(
                store, home, SnapTradeKeys(client_id, consumer_key, user_id or None, user_secret or None),
                fetch=http.fetch, now=now)
        else:
            ui.console.print(ui.panel(SIMPLEFIN_STEPS, "Connect your banks and cards"))
            if not args.no_browser:
                _open(simplefin.SITE)
            token = _ask("Setup token: ").strip()
            if not token:
                ui.error("a setup token is needed")
                return 2
            found, notes = service.connect_simplefin(store, home, token, post=http.post, fetch=http.fetch, now=now)
        row = store.connection(args.service)
        if row["key_ref"] == ENV_REF:
            ui.hint("no key store on this computer: the key is in .env instead")
        saved = home.load(args.service, row["key_ref"])
        secrets = saved.secrets() if saved else []
    except ConnectionFailed as e:
        ui.error(str(e))
        return 1
    finally:
        store.close()
    if found:
        ui.console.print(_accounts_table(found))
    else:
        ui.console.print(Text("connected, but no accounts yet: add them on the service's site", style="yellow"))
    for note in notes:   # a service's own words could repeat the address it was asked at
        ui.hint(redact(note, secrets))
    ui.hint("run fdc sync to fetch balances, holdings and activity")
    return 0


def cmd_connections(root: Path) -> int:
    cfg = load_config(root)
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    try:
        rows = service.overview(store)
    finally:
        store.close()
    if not rows:
        ui.console.print("no connections")
        ui.hint("fdc connect snaptrade   or   fdc connect simplefin")
        return 0
    body = [[r.name, r.created_at[:10], r.last_ok_at or "never", r.accounts, r.last_error] for r in rows]
    ui.console.print(ui.table(["connection", "since", "last worked", "accounts", "last error"], body))
    return 0


def cmd_disconnect(root: Path, args) -> int:
    cfg = load_config(root)
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    try:
        gone = service.disconnect(store, KeyHome.for_root(cfg.root), args.name, now=datetime.now(timezone.utc))
    finally:
        store.close()
    if not gone:
        ui.error(f"no {args.name} connection")
        return 1
    ui.console.print(Text(f"{args.name} disconnected; its accounts and history stay", style="green"))
    return 0


def cmd_accounts(root: Path, args) -> int:
    cfg = load_config(root)
    store = Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    try:
        if args.action == "set":
            if args.limit is not None and args.limit < 0:
                ui.error("--limit is an amount, 0 or more")
                return 2
            if args.rate is not None and not 0 <= args.rate <= 100:
                ui.error("--rate is a yearly percentage between 0 and 100")
                return 2
            if args.kind is None and args.limit is None and args.rate is None:
                ui.error("nothing to set: give --kind, --limit or --rate")
                return 2
            if not store.set_account(args.label, kind=args.kind, credit_limit=args.limit, rate_pct=args.rate):
                ui.error(f"no account called {args.label!r}")
                ui.hint("fdc accounts lists them")
                return 1
            ui.console.print(Text(f"{args.label}: saved", style="green"))
            return 0
        rows = store.accounts_overview()
    finally:
        store.close()
    body = [[r["label"], r["institution"], r["account_type"] + ("" if r["kind_confirmed"] else " (guessed)"),
             r["credit_limit"], r["rate_pct"], r["origin"]] for r in rows]
    ui.console.print(ui.table(["account", "institution", "kind", "limit", "rate %", "from"], body))
    if any(not r["kind_confirmed"] for r in rows):
        ui.hint('confirm a guessed kind: fdc accounts set "<account>" --kind checking')
    return 0


def cmd_console(root: Path, args) -> int:
    from .console import schedule as schedule_mod
    from .console.model import load_overview
    from .console.report import render_once

    cfg = load_config(root)
    if not cfg.db_path.exists():
        ui.error("no database yet")
        ui.hint("run: fdc init")
        return 2
    Store.open(cfg.db_path, backup_dir=cfg.backup_dir).close()   # pending migrations, as every command applies them
    if args.once or not ui.console.is_terminal:
        sched = schedule_mod.read_schedule(cfg.root)
        ov = load_overview(cfg, schedule=sched.schedule, schedule_reason=sched.reason)
        for r in render_once(ov):
            ui.console.print(r)
        return 0
    from .console.app import ConsoleApp

    ConsoleApp(cfg).run()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.cmd == "init":
            return cmd_init(root)
        if args.cmd == "sync":
            return cmd_sync(root, args)
        if args.cmd == "import":
            return cmd_import(root, args)
        if args.cmd == "news":
            return cmd_news(root, args)
        if args.cmd == "filing":
            return cmd_filing(root, args)
        if args.cmd == "status":
            return cmd_status(root)
        if args.cmd == "query":
            return cmd_query(root, args)
        if args.cmd == "check":
            return cmd_check(root, args)
        if args.cmd == "mcp":
            return cmd_mcp(root, args)
        if args.cmd == "export":
            return cmd_export(root, args)
        if args.cmd == "connect":
            return cmd_connect(root, args)
        if args.cmd == "connections":
            return cmd_connections(root)
        if args.cmd == "disconnect":
            return cmd_disconnect(root, args)
        if args.cmd == "accounts":
            return cmd_accounts(root, args)
        if args.cmd == "console":
            return cmd_console(root, args)
    except ConfigError as e:
        ui.error(str(e))
        ui.hint("run: fdc init" if "not found" in str(e) else "check config.toml for the line reported above")
        return 2
    return 2

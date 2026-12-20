"""config.toml (paths, cadences) + .env (secrets). Both gitignored; examples committed."""
from __future__ import annotations

import csv
import math
import os
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

from .sectors import DEFAULT_SECTOR_ETFS, SECTORS
from .symbols import canonical

CONFIG_EXAMPLE = """# financial-data-collector configuration. Copy to config.toml (gitignored).
# Relative paths resolve against this file's folder.

[paths]
db = "data/warehouse.db"
inbox = "inbox"                    # drop Fidelity CSV exports here; they move to inbox/processed
watchlist = "watchlist.txt"        # optional: one extra symbol per line to collect prices/SEC for

[prices]
lookback_years = 5                 # first fetch depth per symbol

[sec]
max_age_hours = 24                 # refetch a company's facts at most this often

[connections]
min_hours = 6                      # ask a connected service (fdc connect) at most this often

[benchmarks]                       # what a move is measured against; their prices are collected like any symbol, never counted as holdings
market = "SPY"
# sectors = { "Technology" = "XLK", "Health Care" = "XLV" }   # replaces the default: the 11 Select Sector SPDRs

[fund_proxies]                     # a fund Yahoo has no P/E or yield for: an ETF tracking the same index stands in; fund_snapshots.source says so
# "XYZFX" = "SPY"

[sources.snaptrade]
enabled = true                     # owner-only: investing's SnapTrade export. Ignored if dir is missing.
dir = "../investing/fidelity/dashboard-data"

[sources.investing]
content_dir = "../investing"       # owner-only: theses/ + watchlist/ frontmatter tickers and basket.txt join the universe. Ignored if missing.

[export.cockpit]
enabled = false                    # write prices.json / dividends.json / fundamentals.json for the investing cockpit
dir = "../investing/data"          # must already exist; never created

[check]                            # thresholds of the independent checks (fdc check); these are the defaults
fresh_warn_months = 5              # warn when the newest statements end more than this many months before the price
fresh_hold_months = 15             # hold the valuation beyond this many
recompute_tolerance = 0.01         # a stored ratio may differ from its recomputed value by this fraction
max_daily_move = 0.40              # a one-day close move beyond this fraction (no split that day) is impossible
price_warn = 0.005                 # the newest close differs from a second provider's by more than this fraction: warn
price_hold = 0.03                  # ... by more than this: hold the symbol's values
figure_warn = 0.15                 # a figure (EPS, market cap, revenue, free cash flow) differs from Yahoo's by more than this: warn
figure_hold = 0.40                 # ... by more than this: hold that figure
close_warn_days = 2                # the newest final close is this many trading days old: warn
close_hold_days = 5                # ... this many: hold the symbol's values
repeat_min = 1000000               # repeats: an annual income or cash-flow line the same to the dollar, this big or bigger,
repeat_years = 3                   # ... in this many consecutive years or more is held (never dividends_paid or balances)
scale_factor = 500                 # scale: an annual line this many times smaller or larger than both its neighbors is held,
scale_neighbors = 3                # ... when the neighbors are within this many times of each other (never a zero)
arithmetic_tolerance = 0.01        # arithmetic: held and candidate names, newest 10 years: gross profit against revenue less
                                   # ... cost of revenue, total assets against liabilities plus equity, this far apart warns
annual_warn = 0.02                 # annual: held and candidate names: the newest annual revenue, net income and operating
                                   # ... cash flow this far from Yahoo's warns (never holds; another currency is a note)
# [check.coverage_skip]            # coverage: core line items a company never reports, by symbol, so they do not warn
# XYZ = ["capex"]                  # ... (banks, insurers and real estate, SIC 6000-6799, are spared gross_profit and
                                   # ... operating_income without a line here); an item that is not a line item is an error

[engine]                           # the valuation engine (fdc sync's engine step: no network, no AI); these are the defaults
history_years = 5                  # a score's percentile is against this many years of the symbol's own daily history
min_history_days = 365             # ... and needs at least this many days of it (else "not_enough_history", no band)
cheap_percentile = 25              # under this percentile of its own history: cheap (a yield: over 100 minus this)
premium_percentile = 75            # over this: premium (a yield: under 100 minus this)
discount_rate = 0.09               # implied growth: the yearly return the market cap is discounted at
terminal_growth = 0.025            # ... and the yearly growth after its 10 years
drop_day = 0.04                    # a drop: a final close down this fraction in a day
drop_week = 0.08                   # ... or this much over 5 trading days
excess_sd = 2.5                    # ... or a day's move minus SPY's beyond this many of its own 1-year standard deviations
moves_days = 365                   # price_moves covers this many calendar days back

[allocation]                       # the weekly split (fdc sync's engine step): proposals only, never an order
targets = "../investing/config/sizing-targets.json"   # owner-only targets file; no file, no proposals
fund_holdings = "../investing/fund_holdings"          # owner-only <FUND>.csv look-through weights (top holdings)
min_new = 25                       # a proposal is made when an account's waiting cash rises this many dollars
min_line = 10                      # a line under this many dollars is folded into the largest line
household_days = 7                 # caps count accounts whose newest snapshot is this close to the newest
tilt = { cheap = 1.5, usual = 1.0, premium = 0.5 }    # a holding's share of the money, by its band
go_from = 7                        # the week score (0-10) from which all the waiting cash is proposed
half_from = 4                      # ... from which half is, the rest waits; under it, it all waits
max_wait_weeks = 4                 # held-back money that has waited this many weeks goes in whatever the score

[allocation.accounts]              # targets-file account name = fdc account label (fdc accounts lists them)
# brokerage = "Sample Brokerage"
# roth = "Sample Roth"

[classify]                         # manual asset-type overrides: SYMBOL = "stock|etf|mutual_fund|money_market|crypto|fund|foreign_filer"
# VXUS = "etf"

[share_classes]                    # per-share figures a company states for one class only (SEC facts carry no class split)
# "XYZ.B" = { per = "XYZ.A", ratio = 1500 }   # ratio = how many XYZ.B make one XYZ.A; EPS is divided, shares multiplied

[scoreboard]                       # owner-only, both: nothing is scored against a benchmark until they are set
# go_live = "YYYY-MM-DD"
# benchmark = "SPY"

[news]                             # the news log (fdc sync's engine step): filings and headlines of the tracked names, kept
# Tier 1 outlets, by name, in any case; every other outlet is Tier 2. A company's own 8-Ks are Primary, and so are its
# releases on a press-release wire (Business Wire, PR Newswire, GlobeNewswire) or SEC's site, whatever this list says.
# The headline feed names an outlet by its web address: for these ten it is read as the outlet (reuters.com is
# Reuters), and an address may be listed too ("example.org"). These are the defaults.
tier1 = ["Reuters", "Bloomberg", "The Wall Street Journal", "Financial Times", "Associated Press", "CNBC", "Barron's", "MarketWatch", "The New York Times", "Axios"]

[workbook]                         # one Excel workbook per name (<SYMBOL>.xlsx), rebuilt by fdc sync's last step; never read back
enabled = true
# dir = "D:/somewhere/workbooks"   # where they go; the default is %LOCALAPPDATA%/financial-data-collector/workbooks, outside every repo

[filings]                          # SEC periodic reports (10-K, 10-Q, 20-F, 40-F, HTML 6-K) as filed, saved once each by fdc sync's filings step
enabled = true
# dir = "D:/somewhere/filings"     # where the documents go; the default is %LOCALAPPDATA%/financial-data-collector/filings, outside every repo
"""

ENV_EXAMPLE = """# Copy to .env (gitignored). Values are never logged.
# Required for SEC EDGAR (they block anonymous clients): your name and email.
SEC_USER_AGENT=Your Name you@example.com
# Optional: Tiingo token for prices (free at tiingo.com). Without it, yfinance is used.
TIINGO_API_TOKEN=
# Optional: FRED key for economic numbers (inflation, the Fed's rate, the 10-year, unemployment). Free at
# fred.stlouisfed.org (My Account, API Keys). Without it the macro step is skipped.
FRED_API_KEY=
# Optional: an Alpaca key pair for `fdc news` (the news feed and intraday price snapshots). Without it the
# news poll is skipped. Any Alpaca account works; a paper account's key can't move money.
APCA_API_KEY_ID=
APCA_API_SECRET_KEY=
# A connection (fdc connect) keeps its key in your computer's key store. Only on a computer without one
# does fdc connect write it here instead (never paste a key here yourself unless there is no key store):
# FDC_SNAPTRADE_CLIENT_ID=
# FDC_SNAPTRADE_CONSUMER_KEY=
# FDC_SIMPLEFIN_ACCESS_URL=
"""


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class ShareClass:
    """A symbol whose company states per-share figures in another class's terms.

    ratio = how many shares of this symbol make one share of `per`: EPS is divided by it, shares multiplied.
    """
    per: str
    ratio: float


@dataclass(frozen=True)
class CheckSettings:
    """Thresholds of the offline checks (config [check]); the defaults are the spec's."""
    fresh_warn_months: int = 5
    fresh_hold_months: int = 15
    recompute_tolerance: float = 0.01
    max_daily_move: float = 0.40
    price_warn: float = 0.005
    price_hold: float = 0.03
    figure_warn: float = 0.15
    figure_hold: float = 0.40
    close_warn_days: int = 2
    close_hold_days: int = 5
    repeat_min: float = 1_000_000.0      # the statement-line checks (check/lines.py)
    repeat_years: int = 3
    scale_factor: float = 500.0
    scale_neighbors: float = 3.0
    arithmetic_tolerance: float = 0.01   # the own-name warnings (check/lines.py arithmetic, check/outside.py annual)
    annual_warn: float = 0.02
    coverage_skip: dict[str, tuple[str, ...]] = field(default_factory=dict)   # symbol -> core items it never reports


@dataclass(frozen=True)
class EngineSettings:
    """Settings of the valuation engine (config [engine]); the defaults are the spec's."""
    history_years: int = 5
    min_history_days: int = 365
    cheap_percentile: float = 25.0
    premium_percentile: float = 75.0
    discount_rate: float = 0.09
    terminal_growth: float = 0.025
    drop_day: float = 0.04
    drop_week: float = 0.08
    excess_sd: float = 2.5
    moves_days: int = 365


def _default_tilt() -> dict[str, float]:
    return {"cheap": 1.5, "usual": 1.0, "premium": 0.5}


@dataclass(frozen=True)
class AllocationSettings:
    """Settings of the weekly split (config [allocation]); the defaults are the spec's.

    `targets` and `fund_holdings` are None until config.toml names them (the example config does): no line, no file read.
    `accounts` maps a targets-file account name to an fdc account label."""
    targets: Path | None = None
    fund_holdings: Path | None = None
    accounts: dict[str, str] = field(default_factory=dict)
    min_new: float = 25.0
    min_line: int = 10
    tilt: dict[str, float] = field(default_factory=_default_tilt)
    household_days: int = 7
    go_from: int = 7                   # a week score this high or higher: put it all in
    half_from: int = 4                 # ... this high: put in half, the rest waits; under it: hold on
    max_wait_weeks: int = 4            # held-back money that has waited this many weeks goes in whatever the score


@dataclass(frozen=True)
class ScoreboardSettings:
    """The owner's two scoreboard settings (config [scoreboard]); None until config.toml sets them, and nothing is
    scored against a benchmark without them. `go_live` is the day the picks start counting (YYYY-MM-DD), `benchmark`
    the symbol every pick, every journal call and the whole account are measured against (collected like a
    [benchmarks] symbol)."""
    go_live: str | None = None
    benchmark: str | None = None


DEFAULT_TIER1 = ("Reuters", "Bloomberg", "The Wall Street Journal", "Financial Times", "Associated Press", "CNBC",
                 "Barron's", "MarketWatch", "The New York Times", "Axios")


@dataclass(frozen=True)
class NewsSettings:
    """The news log's one setting (config [news]): `tier1`, the outlets whose stories are logged as Tier 1, by name
    (an entry may also be a web address, `example.org`). Every other outlet is Tier 2; the default is the owner's
    list of ten."""
    tier1: tuple[str, ...] = DEFAULT_TIER1


@dataclass(frozen=True)
class WorkbookSettings:
    """The workbooks' two settings (config [workbook]): `enabled` (true unless config.toml says otherwise) and `dir`,
    the folder one `<SYMBOL>.xlsx` per name is written to. `load_config` fills `dir` with `default_workbook_dir()`
    when config.toml names none; a Config built by hand has None, and then nothing is written."""
    enabled: bool = True
    dir: Path | None = None


@dataclass(frozen=True)
class FilingsSettings:
    """The filings step's two settings (config [filings]): `enabled` (true unless config.toml says otherwise) and `dir`,
    the folder the primary documents are saved to. `load_config` fills `dir` with `default_filings_dir()` when
    config.toml names none; a Config built by hand has None, and then the step does nothing."""
    enabled: bool = True
    dir: Path | None = None


def default_filings_dir(env: Mapping[str, str] | None = None) -> Path:
    """Where the filings go when config.toml names no folder: `financial-data-collector/filings` under %LOCALAPPDATA%
    (Windows), else under $XDG_DATA_HOME, else under ~/.local/share. Outside every repo: the documents are large.
    `env` is the environment read (this process's when None)."""
    env = os.environ if env is None else env
    base = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    home = Path(base) if base else Path.home() / ".local" / "share"
    return home / "financial-data-collector" / "filings"


def default_workbook_dir(env: Mapping[str, str] | None = None) -> Path:
    """Where the workbooks go when config.toml names no folder: `financial-data-collector/workbooks` under
    %LOCALAPPDATA% (Windows), else under $XDG_DATA_HOME, else under ~/.local/share. Outside every repo: a workbook
    holds the owner's own trades. `env` is the environment read (this process's when None)."""
    env = os.environ if env is None else env
    base = env.get("LOCALAPPDATA") or env.get("XDG_DATA_HOME")
    home = Path(base) if base else Path.home() / ".local" / "share"
    return home / "financial-data-collector" / "workbooks"


@dataclass(frozen=True)
class Benchmarks:
    """The yardsticks a move is measured against: one fund for the whole market and one per sector."""
    market: str = "SPY"
    sectors: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SECTOR_ETFS))

    @property
    def symbols(self) -> tuple[str, ...]:
        """The market fund first, then the sector funds in SECTORS order, each once."""
        out: list[str] = [self.market]
        for name in SECTORS:
            if name in self.sectors and self.sectors[name] not in out:
                out.append(self.sectors[name])
        return tuple(out)


@dataclass
class Config:
    root: Path
    db_path: Path
    inbox: Path
    processed_dir: Path
    watchlist: Path
    backup_dir: Path
    cache_dir: Path
    lookback_years: int = 5
    sec_max_age_hours: int = 24
    connections_min_hours: float = 6.0
    snaptrade_enabled: bool = True
    snaptrade_dir: Path | None = None
    classify: dict[str, str] = field(default_factory=dict)
    share_classes: dict[str, ShareClass] = field(default_factory=dict)
    check: CheckSettings = field(default_factory=CheckSettings)
    engine: EngineSettings = field(default_factory=EngineSettings)
    allocation: AllocationSettings = field(default_factory=AllocationSettings)
    benchmarks: Benchmarks = field(default_factory=Benchmarks)
    fund_proxies: dict[str, str] = field(default_factory=dict)
    scoreboard: ScoreboardSettings = field(default_factory=ScoreboardSettings)
    news: NewsSettings = field(default_factory=NewsSettings)
    workbook: WorkbookSettings = field(default_factory=WorkbookSettings)
    filings: FilingsSettings = field(default_factory=FilingsSettings)
    tiingo_token: str | None = None
    fred_api_key: str | None = None
    sec_user_agent: str | None = None
    apca_key_id: str | None = None        # Alpaca (`fdc news`): the news feed and price snapshots
    apca_secret: str | None = None
    investing_dir: Path | None = None
    investing_named: bool = False         # config.toml itself gives `[sources.investing] content_dir` (not the default)
    export_cockpit: bool = False
    export_dir: Path | None = None

    @property
    def heartbeat_path(self) -> Path:
        """Where a running sync keeps its heartbeat (heartbeat.py): beside the database."""
        return self.db_path.parent / "sync.heartbeat.json"


def init_project(root: Path) -> list[str]:
    """Create the gitignored working layout. Never overwrites. Returns what it created."""
    created: list[str] = []
    for rel in ("data", "data/backups", "data/cache", "inbox", "inbox/processed"):
        p = root / rel
        if not p.exists():
            p.mkdir(parents=True)
            created.append(rel + "/")
    for name, text in (("config.toml", CONFIG_EXAMPLE), (".env", ENV_EXAMPLE)):
        p = root / name
        if not p.exists():
            p.write_text(text, encoding="utf-8")
            created.append(name)
    return created


_PLACEHOLDERS = {"Your Name you@example.com"}  # the untouched .env example counts as unset


def _secret(name: str, dotenv: dict[str, str | None]) -> str | None:
    v = os.environ.get(name) or dotenv.get(name) or ""
    v = v.strip()
    return None if (not v or v in _PLACEHOLDERS) else v


def _share_classes(raw: object, cfg_path: Path) -> dict[str, ShareClass]:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [share_classes] must be a table")
    out: dict[str, ShareClass] = {}
    for symbol, entry in raw.items():
        per = entry.get("per") if isinstance(entry, dict) else None
        ratio = entry.get("ratio") if isinstance(entry, dict) else None
        if not isinstance(per, str) or not per.strip():
            raise ConfigError(f'{cfg_path}: [share_classes] "{symbol}" needs per = "SYMBOL" (the class its figures are stated for)')
        if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or not ratio > 0:
            raise ConfigError(f'{cfg_path}: [share_classes] "{symbol}" needs ratio = a number above 0')
        out[str(symbol).upper()] = ShareClass(per.strip().upper(), float(ratio))
    return out


def _check_settings(raw: object, cfg_path: Path) -> CheckSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [check] must be a table")
    defaults = CheckSettings()
    unknown = sorted(set(raw) - set(defaults.__dataclass_fields__))
    if unknown:
        raise ConfigError(f"{cfg_path}: [check] has no setting {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name in ("fresh_warn_months", "fresh_hold_months"):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise ConfigError(f"{cfg_path}: [check] {name} must be a whole number of months, 1 or more")
        values[name] = v
    if values["fresh_warn_months"] > values["fresh_hold_months"]:
        raise ConfigError(f"{cfg_path}: [check] fresh_warn_months must not be more than fresh_hold_months")
    for name in ("close_warn_days", "close_hold_days"):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise ConfigError(f"{cfg_path}: [check] {name} must be a whole number of trading days, 1 or more")
        values[name] = v
    if values["close_warn_days"] > values["close_hold_days"]:
        raise ConfigError(f"{cfg_path}: [check] close_warn_days must not be more than close_hold_days")
    for name in ("recompute_tolerance", "max_daily_move", "price_warn", "price_hold", "figure_warn", "figure_hold"):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not v > 0:
            raise ConfigError(f"{cfg_path}: [check] {name} must be a number above 0")
        values[name] = float(v)
    for warn, hold in (("price_warn", "price_hold"), ("figure_warn", "figure_hold")):
        if values[warn] > values[hold]:
            raise ConfigError(f"{cfg_path}: [check] {warn} must not be more than {hold}")
    v = raw.get("repeat_years", defaults.repeat_years)
    if not isinstance(v, int) or isinstance(v, bool) or v < 2:
        raise ConfigError(f"{cfg_path}: [check] repeat_years must be a whole number of years, 2 or more")
    values["repeat_years"] = v
    for name, ok, words in (("repeat_min", lambda x: x > 0, "above 0"), ("scale_factor", lambda x: x > 1, "above 1"),
                            ("scale_neighbors", lambda x: x >= 1, "1 or more"),
                            ("arithmetic_tolerance", lambda x: x > 0, "above 0"),
                            ("annual_warn", lambda x: x > 0, "above 0")):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not ok(v):
            raise ConfigError(f"{cfg_path}: [check] {name} must be a number {words}")
        values[name] = float(v)
    skip = raw.get("coverage_skip", {})
    if not isinstance(skip, dict):
        raise ConfigError(f'{cfg_path}: [check.coverage_skip] must be a table of SYMBOL = ["line_item", ...]')
    values["coverage_skip"] = {}
    for symbol, items in skip.items():
        if not isinstance(items, list) or not all(isinstance(i, str) and i.strip() for i in items):
            raise ConfigError(f'{cfg_path}: [check.coverage_skip] "{symbol}" must be a list of line item names')
        known = _line_item_names()
        for item in items:
            if item.strip() not in known:
                raise ConfigError(f'{cfg_path}: [check.coverage_skip] "{symbol}": "{item.strip()}" is not a line item '
                                  "(seeds/concept_map.csv names them)")
        values["coverage_skip"][str(symbol).strip().upper()] = tuple(i.strip() for i in items)
    return CheckSettings(**values)


def _line_item_names() -> frozenset[str]:
    """The line items the concept map names: the only items `coverage` reads, so a skip naming anything else is a typo
    that would leave its warning open."""
    path = Path(__file__).parent / "seeds" / "concept_map.csv"
    with path.open(encoding="utf-8", newline="") as fh:
        return frozenset(row["line_item"] for row in csv.DictReader(fh))


ENGINE_PERCENTILES = ("cheap_percentile", "premium_percentile")      # percent, 25 = the 25th percentile
ENGINE_FRACTIONS = ("drop_day", "drop_week", "discount_rate", "terminal_growth")   # fractions, 0.04 = 4%


def _engine_settings(raw: object, cfg_path: Path) -> EngineSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [engine] must be a table")
    defaults = EngineSettings()
    unknown = sorted(set(raw) - set(defaults.__dataclass_fields__))
    if unknown:
        raise ConfigError(f"{cfg_path}: [engine] has no setting {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name in ("history_years", "min_history_days", "moves_days"):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise ConfigError(f"{cfg_path}: [engine] {name} must be a whole number, 1 or more")
        values[name] = v
    for name in ("cheap_percentile", "premium_percentile", "discount_rate", "terminal_growth",
                 "drop_day", "drop_week", "excess_sd"):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not v > 0:
            raise ConfigError(f"{cfg_path}: [engine] {name} must be a finite number above 0")
        if name in ENGINE_PERCENTILES and v < 1:
            raise ConfigError(f"{cfg_path}: [engine] {name} must be a percentile such as 25, not 0.25")
        if name in ENGINE_FRACTIONS and not v < 1:
            raise ConfigError(f"{cfg_path}: [engine] {name} must be below 1: a fraction, 0.04 = 4%")
        values[name] = float(v)
    if not values["cheap_percentile"] < values["premium_percentile"]:
        raise ConfigError(f"{cfg_path}: [engine] cheap_percentile must be less than premium_percentile")
    if not values["premium_percentile"] < 100:
        raise ConfigError(f"{cfg_path}: [engine] premium_percentile must be less than 100")
    if not values["terminal_growth"] < values["discount_rate"]:
        raise ConfigError(f"{cfg_path}: [engine] terminal_growth must be less than discount_rate")
    return EngineSettings(**values)


ALLOCATION_BANDS = ("cheap", "usual", "premium")


def _allocation_settings(raw: object, cfg_path: Path, root: Path) -> AllocationSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [allocation] must be a table")
    defaults = AllocationSettings()
    unknown = sorted(set(raw) - set(defaults.__dataclass_fields__))
    if unknown:
        raise ConfigError(f"{cfg_path}: [allocation] has no setting {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name in ("targets", "fund_holdings"):
        if name not in raw:
            continue
        v = raw[name]
        if not isinstance(v, str) or not v.strip():
            raise ConfigError(f'{cfg_path}: [allocation] {name} must be a path, such as "../investing/fund_holdings"')
        values[name] = (root / v).resolve()
    for name in ("min_line", "household_days"):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise ConfigError(f"{cfg_path}: [allocation] {name} must be a whole number, 1 or more")
        values[name] = v
    for name, low, high, words in (("go_from", 0, 10, "0 to 10"), ("half_from", 0, 10, "0 to 10"),
                                   ("max_wait_weeks", 1, 52, "1 to 52 weeks")):
        v = raw.get(name, getattr(defaults, name))
        if not isinstance(v, int) or isinstance(v, bool) or not low <= v <= high:
            raise ConfigError(f"{cfg_path}: [allocation] {name} must be a whole number, {words}")
        values[name] = v
    if values["half_from"] > values["go_from"]:
        raise ConfigError(f"{cfg_path}: [allocation] half_from ({values['half_from']}) must not be above go_from "
                          f"({values['go_from']})")
    v = raw.get("min_new", defaults.min_new)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not v > 0:
        raise ConfigError(f"{cfg_path}: [allocation] min_new must be a finite number of dollars above 0")
    values["min_new"] = float(v)
    tilt_raw = raw.get("tilt", {})
    if not isinstance(tilt_raw, dict):
        raise ConfigError(f"{cfg_path}: [allocation] tilt must be a table, such as {{ cheap = 1.5, usual = 1.0, premium = 0.5 }}")
    bad = sorted(set(tilt_raw) - set(ALLOCATION_BANDS))
    if bad:
        raise ConfigError(f"{cfg_path}: [allocation] tilt has no band {', '.join(bad)}; the bands are: {', '.join(ALLOCATION_BANDS)}")
    tilt = _default_tilt()
    for band, v in tilt_raw.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not v > 0:
            raise ConfigError(f"{cfg_path}: [allocation] tilt {band} must be a finite number above 0")
        tilt[band] = float(v)
    values["tilt"] = tilt
    accounts_raw = raw.get("accounts", {})
    if not isinstance(accounts_raw, dict):
        raise ConfigError(f"{cfg_path}: [allocation] accounts must be a table")
    accounts: dict[str, str] = {}
    for name, label in accounts_raw.items():
        if not isinstance(label, str) or not label.strip():
            raise ConfigError(f'{cfg_path}: [allocation.accounts] {name} needs an account label, such as "Sample Brokerage"')
        accounts[str(name)] = label.strip()
    values["accounts"] = accounts
    return AllocationSettings(**values)


def _benchmarks(raw: object, cfg_path: Path) -> Benchmarks:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [benchmarks] must be a table")
    unknown = sorted(set(raw) - {"market", "sectors"})
    if unknown:
        raise ConfigError(f"{cfg_path}: [benchmarks] has no setting {', '.join(unknown)}")
    market = raw.get("market", Benchmarks().market)
    if not isinstance(market, str) or not market.strip():
        raise ConfigError(f'{cfg_path}: [benchmarks] market must be a symbol, such as "SPY"')
    sector_funds = raw.get("sectors")
    if sector_funds is None:
        return Benchmarks(market=canonical(market))
    if not isinstance(sector_funds, dict):
        raise ConfigError(f'{cfg_path}: [benchmarks] sectors must be a table, such as {{ "Technology" = "XLK" }}')
    bad = [name for name in sector_funds if name not in SECTORS]
    if bad:
        raise ConfigError(f'{cfg_path}: [benchmarks] sectors has no sector "{bad[0]}"; the sectors are: {", ".join(SECTORS)}')
    for name, symbol in sector_funds.items():
        if not isinstance(symbol, str) or not symbol.strip():
            raise ConfigError(f'{cfg_path}: [benchmarks] sectors "{name}" needs a symbol, such as "XLK"')
    return Benchmarks(market=canonical(market), sectors={name: canonical(symbol) for name, symbol in sector_funds.items()})


def _fund_proxies(raw: object, cfg_path: Path) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [fund_proxies] must be a table")
    out: dict[str, str] = {}
    for fund, proxy in raw.items():
        if not isinstance(proxy, str) or not proxy.strip():
            raise ConfigError(f'{cfg_path}: [fund_proxies] "{fund}" needs a symbol, such as "SPY"')
        out[canonical(str(fund))] = canonical(proxy)
    return out


_CALENDAR_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")      # date.fromisoformat alone also takes week dates


def _scoreboard_settings(raw: object, cfg_path: Path) -> ScoreboardSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [scoreboard] must be a table")
    unknown = sorted(set(raw) - {"go_live", "benchmark"})
    if unknown:
        raise ConfigError(f"{cfg_path}: [scoreboard] has no setting {', '.join(unknown)}")
    go_live = raw.get("go_live")
    if go_live is not None:
        if isinstance(go_live, date) and not isinstance(go_live, datetime):     # a bare TOML date: 2026-12-01
            go_live = go_live.isoformat()
        ok = isinstance(go_live, str) and _CALENDAR_DATE.fullmatch(go_live)
        try:
            ok = bool(ok) and date.fromisoformat(go_live) is not None
        except ValueError:
            ok = False
        if not ok:
            raise ConfigError(f'{cfg_path}: [scoreboard] go_live must be a date written "YYYY-MM-DD"')
    benchmark = raw.get("benchmark")
    if benchmark is not None:
        if not isinstance(benchmark, str) or not canonical(benchmark):
            raise ConfigError(f'{cfg_path}: [scoreboard] benchmark must be a symbol, such as "SPY"')
        benchmark = canonical(benchmark)
    return ScoreboardSettings(go_live=go_live, benchmark=benchmark)


def _news_settings(raw: object, cfg_path: Path) -> NewsSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [news] must be a table")
    unknown = sorted(set(raw) - {"tier1"})
    if unknown:
        raise ConfigError(f"{cfg_path}: [news] has no setting {', '.join(unknown)}")
    if "tier1" not in raw:
        return NewsSettings()
    listed = raw["tier1"]
    if not isinstance(listed, list) or not all(isinstance(name, str) and name.strip() for name in listed):
        raise ConfigError(f'{cfg_path}: [news] tier1 must be a list of outlet names, such as ["Reuters", "Bloomberg"]')
    return NewsSettings(tier1=tuple(" ".join(name.split()) for name in listed))


def _workbook_settings(raw: object, cfg_path: Path, root: Path) -> WorkbookSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [workbook] must be a table")
    unknown = sorted(set(raw) - {"enabled", "dir"})
    if unknown:
        raise ConfigError(f"{cfg_path}: [workbook] has no setting {', '.join(unknown)}")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigError(f"{cfg_path}: [workbook] enabled must be true or false")
    folder = raw.get("dir")
    if folder is None:
        return WorkbookSettings(enabled=enabled, dir=default_workbook_dir())
    if not isinstance(folder, str) or not folder.strip():
        raise ConfigError(f'{cfg_path}: [workbook] dir must be a folder, such as "D:/somewhere/workbooks"')
    # A relative folder resolves against the config's folder, as every path here does; ~ and %NAME% are read.
    return WorkbookSettings(enabled=enabled,
                            dir=(root / Path(os.path.expandvars(folder.strip())).expanduser()).resolve())


def _filings_settings(raw: object, cfg_path: Path, root: Path) -> FilingsSettings:
    if not isinstance(raw, dict):
        raise ConfigError(f"{cfg_path}: [filings] must be a table")
    unknown = sorted(set(raw) - {"enabled", "dir"})
    if unknown:
        raise ConfigError(f"{cfg_path}: [filings] has no setting {', '.join(unknown)}")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigError(f"{cfg_path}: [filings] enabled must be true or false")
    folder = raw.get("dir")
    if folder is None:
        return FilingsSettings(enabled=enabled, dir=default_filings_dir())
    if not isinstance(folder, str) or not folder.strip():
        raise ConfigError(f'{cfg_path}: [filings] dir must be a folder, such as "D:/somewhere/filings"')
    return FilingsSettings(enabled=enabled,
                           dir=(root / Path(os.path.expandvars(folder.strip())).expanduser()).resolve())


def load_config(root: Path) -> Config:
    root = Path(root)
    cfg_path = root / "config.toml"
    if not cfg_path.is_file():
        raise ConfigError(f"{cfg_path} not found. Run: fdc init")
    try:
        raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{cfg_path}: {e}") from e
    paths = raw.get("paths", {})
    prices = raw.get("prices", {})
    sec = raw.get("sec", {})
    connections = raw.get("connections", {})
    sources = raw.get("sources", {})
    snap = sources.get("snaptrade", {})
    investing = sources.get("investing", {})
    export = raw.get("export", {}).get("cockpit", {})
    db_path = (root / paths.get("db", "data/warehouse.db")).resolve()
    inbox = (root / paths.get("inbox", "inbox")).resolve()
    dotenv = dotenv_values(root / ".env") if (root / ".env").is_file() else {}
    snap_dir = snap.get("dir", "../investing/fidelity/dashboard-data")
    investing_dir = investing.get("content_dir", "../investing")
    export_dir = export.get("dir", "../investing/data")
    min_hours = connections.get("min_hours", 6)
    if not isinstance(min_hours, (int, float)) or isinstance(min_hours, bool) or min_hours < 0:
        raise ConfigError(f"{cfg_path}: [connections] min_hours must be a number of hours, 0 or more")
    return Config(
        root=root,
        db_path=db_path,
        inbox=inbox,
        processed_dir=inbox / "processed",
        watchlist=(root / paths.get("watchlist", "watchlist.txt")).resolve(),
        backup_dir=db_path.parent / "backups",
        cache_dir=db_path.parent / "cache",
        lookback_years=int(prices.get("lookback_years", 5)),
        sec_max_age_hours=int(sec.get("max_age_hours", 24)),
        connections_min_hours=float(min_hours),
        snaptrade_enabled=bool(snap.get("enabled", True)),
        snaptrade_dir=(root / snap_dir).resolve() if snap_dir else None,
        classify={str(k).upper(): str(v) for k, v in raw.get("classify", {}).items()},
        share_classes=_share_classes(raw.get("share_classes", {}), cfg_path),
        check=_check_settings(raw.get("check", {}), cfg_path),
        engine=_engine_settings(raw.get("engine", {}), cfg_path),
        allocation=_allocation_settings(raw.get("allocation", {}), cfg_path, root),
        benchmarks=_benchmarks(raw.get("benchmarks", {}), cfg_path),
        fund_proxies=_fund_proxies(raw.get("fund_proxies", {}), cfg_path),
        scoreboard=_scoreboard_settings(raw.get("scoreboard", {}), cfg_path),
        news=_news_settings(raw.get("news", {}), cfg_path),
        workbook=_workbook_settings(raw.get("workbook", {}), cfg_path, root),
        filings=_filings_settings(raw.get("filings", {}), cfg_path, root),
        tiingo_token=_secret("TIINGO_API_TOKEN", dotenv),
        fred_api_key=_secret("FRED_API_KEY", dotenv),
        sec_user_agent=_secret("SEC_USER_AGENT", dotenv),
        apca_key_id=_secret("APCA_API_KEY_ID", dotenv),
        apca_secret=_secret("APCA_API_SECRET_KEY", dotenv),
        investing_dir=(root / investing_dir).resolve() if investing_dir else None,
        investing_named=bool(investing_dir) and "content_dir" in investing,
        export_cockpit=bool(export.get("enabled", False)),
        export_dir=(root / export_dir).resolve() if export_dir else None,
    )

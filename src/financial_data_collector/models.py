"""Plain, frozen dataclasses passed between adapters, collectors and the store.

Nothing here knows about SQL. period_start is '' (never None) for instant facts
so it can take part in a primary key.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class AccountRef:
    label: str
    slug: str = "other"
    institution: str = "unknown"
    account_type: str = "other"
    external_key: str | None = None  # set for an account from a connection: its identity, never its label
    origin: str = "file"             # file | snaptrade | simplefin
    kind_confirmed: bool = True      # False while account_type is a guess the person hasn't confirmed
    flows: str = "transactions"      # balance: no transactions explain its changes, so every change is money moved


@dataclass(frozen=True)
class PositionRow:
    account: AccountRef
    symbol: str
    description: str | None
    quantity: float
    price: float | None
    market_value: float | None
    cost_basis_total: float | None = None
    avg_cost: float | None = None
    unrealized_pnl: float | None = None


@dataclass(frozen=True)
class CashRow:
    account: AccountRef
    amount: float
    currency: str = "USD"
    available: float | None = None   # a card's remaining credit, when the service reports it


@dataclass(frozen=True)
class Snapshot:
    as_of_date: str
    source: str
    positions: list[PositionRow]
    cash: list[CashRow]
    fetched_at: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TransactionRow:
    account: AccountRef
    trade_date: str
    type: str
    symbol: str | None
    units: float | None
    price: float | None
    amount: float | None
    fee: float | None
    description: str
    source: str
    settlement_date: str | None = None


@dataclass(frozen=True)
class PriceBar:
    date: str
    close: float
    adj_close: float
    dividend: float = 0.0
    split_factor: float = 1.0


_NEW_YORK = ZoneInfo("America/New_York")
_FINAL_AFTER = time(16, 15)  # the close at 16:00 plus a quarter hour for the day's last prints to settle


def is_final(bar_date: str, fetched_at: datetime) -> bool:
    """A bar is the day's final close when it was fetched on a later New York day, or after 16:15 on its own day."""
    ny = fetched_at.astimezone(_NEW_YORK)
    day = ny.date().isoformat()
    return day > bar_date or (day == bar_date and ny.time() >= _FINAL_AFTER)


@dataclass(frozen=True)
class MacroObservation:
    series_id: str
    obs_date: str
    value: float


@dataclass(frozen=True)
class IndexClose:
    """An index's close on one day: the price index as traded, no dividends."""
    date: str
    close: float


@dataclass(frozen=True)
class ShillerMonth:
    """One month of Robert Shiller's file, in his units. A cell his file leaves empty is None."""
    month: str                   # "YYYY-MM"
    price: float | None
    dividend: float | None       # at an annual rate
    earnings: float | None       # at an annual rate
    cpi: float | None
    cape: float | None


@dataclass(frozen=True)
class Fact:
    taxonomy: str
    concept: str
    unit: str
    period_start: str  # '' for instants
    period_end: str
    value: float
    fy: int | None
    fp: str | None
    form: str
    filed: str
    accn: str
    frame: str | None = None


@dataclass(frozen=True)
class ConceptRule:
    line_item: str
    statement: str  # income | balance | cashflow
    kind: str  # duration | instant | per_share | shares
    taxonomy: str
    concept: str
    priority: int


@dataclass(frozen=True)
class LineItem:
    line_item: str
    period_kind: str  # annual | quarter
    period_start: str  # '' for instants
    period_end: str
    fiscal_year: int
    fiscal_quarter: int | None
    value: float
    concept: str
    filed: str  # latest filing that reported the period (the restatement in force)
    accn: str
    is_derived: bool = False
    first_filed: str = ""  # when the period was first public; point-in-time analysis uses this


@dataclass(frozen=True)
class FundSnapshot:
    """What Yahoo said about a fund on one New York day. Yield and expense ratio are fractions (0.0121 = 1.21%).
    `source` is 'yfinance', or 'proxy: SPY via yfinance' when an ETF tracking the same index supplied the P/E and yield."""
    symbol: str
    date: str
    trailing_pe: float | None
    forward_pe: float | None
    dividend_yield: float | None
    expense_ratio: float | None
    source: str


@dataclass(frozen=True)
class YahooEarning:
    """One row of Yahoo's earnings dates: when (tz-aware; exactly midnight New York when Yahoo knows only the day),
    EPS expected and reported, and the surprise in percent (6.74 = +6.74%)."""
    when: datetime
    eps_expected: float | None
    eps_reported: float | None
    surprise_pct: float | None


@dataclass(frozen=True)
class Estimate:
    """Yahoo's EPS estimate for one period: `0q` this quarter, `+1q` next quarter, `0y` this year, `+1y` next year."""
    period: str
    eps_avg: float | None
    eps_low: float | None
    eps_high: float | None
    analysts: int | None


@dataclass(frozen=True)
class EarningsEvent:
    """One earnings report of a company. `date_source` is 'sec' when an 8-K with item 2.02 dates it (its accession
    kept), else 'yahoo'; `time_source` and `eps_source` say who gave the time of day and the EPS figures."""
    symbol: str
    report_date: str
    time_of_day: str | None             # before_open | during | after_close (New York), None when only the day is known
    accession: str | None
    eps_expected: float | None
    eps_reported: float | None
    surprise_pct: float | None          # percent, as Yahoo gives it
    date_source: str
    time_source: str | None
    eps_source: str | None


# The metrics a valuation score is kept for. The checker keeps its own copy of the band rule, not of these names.
SCORE_METRICS: tuple[str, ...] = (
    "pe", "p_fcf", "ps", "ev_ebit", "dividend_yield", "implied_growth", "fcf_growth_5y", "revenue_growth_5y",
    "fcf_margin_change", "op_margin_change", "net_debt_ebitda", "buyback_yield", "last_surprise",
    "estimate_change_30d", "insider_net_90d", "expense_ratio", "off_high_52w", "vs_200d", "week_vs_market",
    "week_vs_sector", "volatility_2y",
)
# The checks the engine step runs again: `scores` after the engine writes, `split` after the split writes (check.engine.ENGINE_CHECKS is this;
# a test ties each name to a re-run in the step). A run of no more
# checks than these is a partial run: the store's `check_last_run` skips it for the last full one.
ENGINE_CHECK_NAMES: tuple[str, ...] = ("scores", "split")
# The asset types of a fund (ETF, mutual fund): the funds step snapshots them and the engine scores them from the snapshots.
FUND_TYPES: tuple[str, ...] = ("etf", "mutual_fund", "fund")
SCORE_STATUSES: tuple[str, ...] = ("ok", "held", "unsupported", "not_enough_history")
SCORE_BANDS: tuple[str | None, ...] = (None, "cheap", "usual", "premium")


@dataclass(frozen=True)
class ScoreRow:
    """One metric of one symbol on one day: the value, where it sits in the symbol's own history (percentile and
    band), why it has none (status, status_reason), and what it came from (inputs, sources)."""
    symbol: str
    date: str
    metric: str
    value: float | None
    percentile_5y: float | None
    band: str | None
    status: str
    status_reason: str | None
    inputs: tuple[str, ...]
    sources: tuple[dict, ...]

    def __post_init__(self) -> None:
        if self.metric not in SCORE_METRICS:
            raise ValueError(f"unknown score metric {self.metric!r}")
        if self.status not in SCORE_STATUSES:
            raise ValueError(f"unknown score status {self.status!r}")
        if self.band not in SCORE_BANDS:
            raise ValueError(f"unknown score band {self.band!r}")


@dataclass(frozen=True)
class PriceMove:
    """A drop worth explaining: `span` is '1d' or '5d' (from `start_date` to `date`), `move` a fraction (-0.05),
    the market's and the sector fund's move over the same span, how many of its own standard deviations a day's
    excess over the market was, which triggers fired, and the causes found (each with its sources)."""
    symbol: str
    date: str
    span: str
    start_date: str
    move: float
    market_symbol: str | None
    market_move: float | None
    sector_symbol: str | None
    sector_move: float | None
    excess_sd: float | None
    triggers: tuple[str, ...]
    causes: tuple[dict, ...]
    sources: tuple[dict, ...]


@dataclass(frozen=True)
class CurrentReport:
    """An 8-K (or similar) SEC lists for a company: its accession, form, filing date and item numbers."""
    cik: str
    accession: str
    form: str
    filed: str
    items: tuple[str, ...]


@dataclass(frozen=True)
class Headline:
    """One headline from the sibling news feed; `feed_as_of` is the feed's own date."""
    symbol: str
    date: str
    title: str
    outlet: str | None
    url: str | None
    published: str | None
    feed_as_of: str | None


@dataclass(frozen=True)
class TargetEntry:
    """One line of the owner's targets file: a holding's target share in an account, with its band.
    `target`, `low` and `high` are percent (15.0 = 15%), except for `direct_passive_ratio`, where they are a plain ratio;
    `kind` says what the share is of; `rule` is how the file lets it be rebalanced (`unknown` keeps the spelling
    it was given in `raw_rule`)."""
    account: str
    symbol: str
    kind: str          # pct_of_account | pct_of_brokerage | direct_passive_ratio
    target: float
    low: float
    high: float
    rule: str          # trades | contributions | hold | unknown
    raw_rule: str | None
    tier: str | None = None          # core | starter (gate fields; None when absent or misspelled)
    conviction: str | None = None    # high | medium | low
    audited: str | None = None       # YYYY-MM-DD
    reviewed: str | None = None      # YYYY-MM-DD
    gated: bool = False              # the raw entry carried any gate field: only a gated entry meets the D3 rules


@dataclass(frozen=True)
class Sleeve:
    """A group of holdings the targets file limits together; `low` / `high` are percent, None when it gives none."""
    account: str
    label: str
    members: tuple[str, ...]
    low: float | None
    high: float | None
    rule: str


@dataclass(frozen=True)
class Cap:
    """A household-wide ceiling on one holding, in percent of the household (12.0 = 12%)."""
    symbol: str
    high: float


@dataclass(frozen=True)
class SpeculationCap:
    """The targets file's speculation section, the owner's "small bets" (investing decisions.md 2026-11-22, and
    2026-12-12 "small bets"): rule-9 holdings with no target and no tier, capped TOGETHER at `high` percent of `of`
    (8.0 = 8%). `of` is "household" (every account of every institution, cash included; an older file without `of`)
    or "brokerage" (the Fidelity brokerage account, cash included). `symbols` are the section's own names; `counted`
    are brokerage entries of the same file that also count toward the cap (each keeps its own target and is never
    capped twice as a speculation). Both canonical, in file order. A ceiling, never room to add: nothing that funds
    an account reads it."""
    high: float
    symbols: tuple[str, ...]
    of: str = "household"
    counted: tuple[str, ...] = ()


@dataclass(frozen=True)
class Targets:
    """The targets file as read: its entries, sleeves and caps, when it was last revised, its file name (never its
    path) and a line for everything in it that was skipped or not understood.

    `planned` is the names the owner intends to fund and has not: entries of the account `planned`, kept APART from
    `entries` so that nothing which funds an account can reach them, and read only by work that needs the whole
    plan (the exposure figures' lines)."""
    entries: tuple[TargetEntry, ...]
    sleeves: tuple[Sleeve, ...]
    caps: tuple[Cap, ...]
    last_revised: str | None
    file_name: str
    problems: tuple[str, ...]
    planned: tuple[TargetEntry, ...] = ()
    speculation: SpeculationCap | None = None


@dataclass(frozen=True)
class SplitLine:
    """One line of a weekly split: whole dollars of an account's waiting cash toward one holding. `target_gap` is the
    dollars between the holding and its target before the band's tilt; `tilt` the factor its band gave; `reasons`
    the band's reason codes, then the split's own (`trades_as_contributions`, `no_scores`, `type_unknown`,
    `look_through_assumed`, `build`, `sleeve_cut:<label>`, `cap_cut:<symbol>`, `band_top`, `weekly_cap`, `at_target`,
    `folded`). `build`, `weekly_cap` and `at_target` come only on a gated entry's line (D3, `split.plan_split`)."""
    symbol: str
    dollars: int
    target_gap: float
    band: str
    tilt: float
    reasons: tuple[str, ...]


PROPOSAL_STATUSES = ("open", "replaced", "spent")


@dataclass(frozen=True)
class AllocationProposal:
    """One account's weekly split as it is stored: `account_key` is the targets file's name for the account (never
    its label), `cash_date` / `cash` the waiting cash it was made from, `placed` the whole dollars its lines place (the
    sum of the lines), `waits` the dollars left for next week (cash = placed + waits to the cent), `notes` the plan's
    notes, `sources` the proposal's own sources (the cash row). `line_sources[i]` belongs to `lines[i]`.

    The week score (spec addendum 2026-10-31; None on a proposal made without one): `account_type` (the warehouse's),
    `score` 0-10, `verdict` go | half | hold, `fraction` of the cash the lines place (1, 0.5, 0), `parts` (each
    {sign, code, symbol, text}), `weeks_waited`, `forced` (waited | under_and_cheap | None) and `waiting_since` (the
    cash date held-back money has waited from; None when nothing is held back).

    `rules_version` is the split's RULES_VERSION that made it (migration 0033; None reads as older than every
    version, so an open proposal without it is made again)."""
    account_key: str
    cash_date: str
    cash: float
    placed: int
    waits: float
    lines: tuple[SplitLine, ...]
    line_sources: tuple[tuple[dict, ...], ...]
    notes: tuple[dict, ...]
    sources: tuple[dict, ...]
    account_type: str | None = None
    score: int | None = None
    verdict: str | None = None
    fraction: float | None = None
    parts: tuple[dict, ...] = ()
    weeks_waited: int | None = None
    forced: str | None = None
    waiting_since: str | None = None
    rules_version: int | None = None


VERDICT_FRACTION: dict[str, float] = {"go": 1.0, "half": 0.5, "hold": 0.0}


@dataclass(frozen=True)
class HoldingBandRow:
    """One holding's band as `holding_bands_raw` keeps it: `split.holding_band`'s band and reason codes, the metrics
    of the score rows that decided it and their sources, at the symbol's newest score date (None without scores)."""
    symbol: str
    date: str | None
    band: str
    reasons: tuple[str, ...]
    deciding: tuple[str, ...]
    sources: tuple[dict, ...]
    agreed: int = 0                          # primary metrics whose own band is the overall band
    counted: int = 0                         # primary metrics that counted (ok, with a band)
    fcf_margin_change: float | None = None   # a company's two quality rows, when `ok`; None for a fund or unknown
    op_margin_change: float | None = None


@dataclass(frozen=True)
class BandDay:
    """One symbol's band on one score date as `band_history_raw` keeps it: what the `holding_bands` (`held`) or
    `candidate_bands` view showed, open holds applied, so `band` is None with `hold_ids` while a hold covered a
    deciding score. `measures` is each of the symbol's score rows of that date as the `valuation_scores` view showed
    it: metric -> {"value", "percentile_5y", "band", "status"}. `rules_version` is the split's RULES_VERSION at the
    time the row was recorded, and `cheap_percentile`, `premium_percentile` and `history_years` the [engine]
    thresholds in force then: stored beside it because they change a band and no version covers them. A record:
    written once per symbol and date, never changed."""
    symbol: str
    date: str
    held: bool
    band: str | None
    reasons: tuple[str, ...]
    deciding: tuple[str, ...]
    agreed: int | None
    counted: int | None
    hold_ids: str | None
    measures: dict[str, dict]
    rules_version: int
    cheap_percentile: float
    premium_percentile: float
    history_years: int


@dataclass(frozen=True)
class NewsLogRow:
    """One filing or headline of a tracked name as `news_log_raw` keeps it. `kind` `filing`: an 8-K, `tier`
    `primary`, `outlet` "SEC", `date` its filing date, `accession` its own, `items` its item numbers comma-joined,
    `amended` for an 8-K/A, `headline` written by code from the item numbers, `url` SEC's index page of it. `kind`
    `news`: `tier` `primary` for a company's own release (a press-release wire or SEC's site), else `tier1` or `tier2`
    by the outlet, `outlet` and `headline` as the source wrote them, `date` the UTC day it was published, `url` an
    https address or "", no accession, no items. A record: written once per item and symbol, never changed."""
    symbol: str
    date: str
    tier: str          # primary | tier1 | tier2
    kind: str          # filing | news
    outlet: str
    headline: str
    url: str
    accession: str | None
    items: str
    amended: bool


CHECKPOINT_EVENTS: tuple[str, ...] = ("research", "primer", "audited", "call", "enrolled", "first_fill", "review",
                                      "rescore", "trim", "exit")


@dataclass(frozen=True)
class Checkpoint:
    """One decision event of a name with what the collector showed on its day, as `checkpoints_raw` keeps it.
    `event` is one of CHECKPOINT_EVENTS and `event_date` its day. As of that day: `close` and `close_date` (the
    newest final close on or before it; both None under an open price hold), `high_52w` / `low_52w` (the final
    closes of the 365 days ending it that no price hold covers, on the share basis of `close`), `band` and `measures` (the band record's row for `close_date`: metric -> {"value",
    "percentile_5y", "band", "status"}; `measures` None when the record has no row for that day), `pe`,
    `revenue_ttm` and `fcf_ttm` (the newest valuation row on or before it, a held value None) and `metrics` (metric
    -> {"value", "period"}: the newest reported value of each ledger metric whose period had ended, among its rows
    of one period length). As the run that
    wrote it saw them: `weight` (percent of the brokerage), and `maximum`, `tier`, `target` (the name's targets
    entry, percent). A record: written once per symbol, event and date, never changed."""
    symbol: str
    event: str
    event_date: str
    close: float | None
    close_date: str | None
    high_52w: float | None
    low_52w: float | None
    band: str | None
    measures: dict | None
    pe: float | None
    revenue_ttm: float | None
    fcf_ttm: float | None
    weight: float | None
    maximum: float | None
    tier: str | None
    target: float | None
    metrics: dict


@dataclass(frozen=True)
class SellFactRow:
    """One held stock of one configured account as `sell_facts_raw` keeps it: facts only, no proposal and no wording.
    `weight_pct` is its share of the account's base (positions plus waiting cash); `target_pct` / `max_pct` the targets
    file's percent figures (None without a percent entry); `over_max` 1 when held is past the maximum by more than a
    half cent, 0 when not, None without a maximum. From the open lots: `long_term_pct` the share of lot units held
    more than a year, `short_term_value` the dollars of the position at the rest's share, `lot_units` the open lots'
    units; all None when the account has no open lot for the name (unknown, not zero). `position_units` is the
    position's own quantity."""
    account_key: str
    symbol: str
    date: str
    held_value: float
    weight_pct: float
    target_pct: float | None
    max_pct: float | None
    over_max: int | None
    long_term_pct: float | None
    short_term_value: float | None
    lot_units: float | None
    position_units: float | None
    sources: tuple[dict, ...]


@dataclass(frozen=True)
class ExposureRow:
    """One figure of Mr. Buffett's instrument panel as `exposure_figures_raw` keeps it.

    `value` is a percent when `unit` is `pct` and dollars when it is `usd`, None when the figure could not be
    computed. `base` is the book it is measured on - `brokerage` or `fidelity_rolled_up`, never a mixed one.
    `line_pct` is the owner's own plan line, None where his rulebook draws none. `look_through_complete` is 0 only
    when the figure really read fund constituent weights and they covered part of the funds, which makes `value` a
    floor; `coverage_pct` is then the measured share."""
    figure: str
    base: str
    value: float | None
    line_pct: float | None
    unit: str                      # pct | usd
    look_through_complete: int     # 0 | 1
    coverage_pct: float | None
    note: str | None
    date: str | None
    sources: tuple[dict, ...] = ()


@dataclass(frozen=True)
class BreakdownRow:
    """One row of Mr. Buffett's book breakdown as `exposure_breakdown_raw` keeps it (migration 0025).

    `dimension` is asset | sector | country | company | crash | fee, `base` brokerage | fidelity_rolled_up (never a
    mixed one), `bucket` the row's name inside its dimension. `value` is dollars, `pct` the share of the base in
    percent (a crash row: the published fall; a fee row: the weighted expense ratio), `line_pct` the plan's sector
    weight on the brokerage's sector rows only, `direct` the directly held dollars of a company row.
    `look_through_complete` 0 makes `value` a floor, with `coverage_pct` the measured share of the funds."""
    dimension: str
    base: str
    bucket: str
    value: float | None
    pct: float | None
    line_pct: float | None
    direct: float | None
    look_through_complete: int     # 0 | 1
    coverage_pct: float | None
    note: str | None
    date: str | None
    sources: tuple[dict, ...] = ()


@dataclass(frozen=True)
class JournalCall:
    """One call of the owner's picks journal (investing `journal/picks.jsonl`) as the collector reads it: the line it
    is on, the call's date, the symbol (canonical), `add` or `pass`, the band he saw (None when the line gives
    none of `cheap`, `usual`, `premium`, `not_scored`) and the close he saw (None when the line gives no number
    above zero; only the workbook's record of his call shows it). His reason and scores are never read."""
    line_no: int
    date: str
    symbol: str
    call: str
    band: str | None
    close: float | None = None


PICK_STATUSES: tuple[str, ...] = ("scored", "not_yet", "no_prices")


@dataclass(frozen=True)
class PickOutcomeRow:
    """One journal call at one horizon as `pick_outcomes_raw` keeps it. `start_date` / `end_date` are the name's
    closes the return runs between (the benchmark's is measured over the same two dates), `ret` and `benchmark_ret`
    total returns as fractions (0.08 = 8%). `status`: `scored`, `not_yet` (the horizon has not come for the name or
    the benchmark: no end, no returns) or `no_prices` (no close of the name, or of the benchmark, on or before the
    call's date: no dates, no returns)."""
    line_no: int
    call_date: str
    symbol: str
    call: str
    band: str | None
    horizon_months: int
    start_date: str | None
    end_date: str | None
    ret: float | None
    benchmark: str
    benchmark_ret: float | None
    status: str
    sources: tuple[dict, ...]

    def __post_init__(self) -> None:
        if self.status not in PICK_STATUSES:
            raise ValueError(f"unknown pick status {self.status!r}")


FIGURE_KINDS: tuple[str, ...] = ("line", "metric", "guidance")
WATCH_STATUSES: tuple[str, ...] = ("ok", "no_data", "no_prior_year", "prior_not_positive", "no_prior_quarter")


@dataclass(frozen=True)
class FigureRow:
    """One current row of a company's figures ledger (investing `tracking/<T>/figures.csv`) as `company_figures_raw`
    keeps it: `row_id` is the row's id in its file, `label` its metric's label, `kind` the row's own (`line`, `metric`
    or `guidance`), `unit` the row's (the metric's when the row gives none). A guidance row has `low` / `high` and no
    `value`; the others the reverse. `source` and `checked` are the filing it was read from and the day the fact-check
    verified it; `confirmed` and `status` (`active` | `archived`) are the metric list's."""
    symbol: str
    row_id: int
    metric: str
    label: str
    kind: str
    unit: str
    period_end: str
    period: str
    value: float | None
    low: float | None
    high: float | None
    source: str
    checked: str
    confirmed: bool
    status: str

    def __post_init__(self) -> None:
        if self.kind not in FIGURE_KINDS:
            raise ValueError(f"unknown figure kind {self.kind!r}")


@dataclass(frozen=True)
class WatchRow:
    """One watch entry of a company's metric list as `falsifier_watch_raw` keeps it, `position` its place in the list
    (from 1). `metric` is the metric's id, or for a combined entry the expression of its ids (`brand_a+brand_b`,
    `revenue-core`, `(brand_a+brand_b)/revenue`: migration 0062), `label` and `unit` the matching readable form and
    unit (`percent` for a ratio). `latest_value` is the measure's newest value (`basis` `level`, its unit), its growth
    on the same period a year earlier (`yoy`) or on the quarter before (`qoq`), in percent, rounded to six places (5.9
    is 5.9%), or its change on the same period a year earlier (`yoy_change`, in its own unit, rounded likewise): the
    unit `threshold` is in; `distance` latest_value - threshold, rounded likewise; `counted` how many periods of the
    unbroken run of the newest `quarters` could be measured, `beyond` how many of those meet `comparison` against
    `threshold`; `stated` the falsifier's own words for its bar, carried from the list ("" when it gives none);
    `list_status` the metric list's `active` | `archived`. `status`: `ok`, `no_data` (no value in the measure's unit,
    and on `qoq` no quarterly one: the four are None), `no_prior_year` (no row a year earlier), `no_prior_quarter` (a
    `qoq` entry's newest quarter has no value for the quarter before) or `prior_not_positive` (that earlier value is
    not above zero, on `yoy` or `qoq`); in the last three only `latest_period` is given. Data only: it never says a
    falsifier fired."""
    symbol: str
    position: int
    falsifier: int
    metric: str
    label: str
    unit: str
    basis: str
    comparison: str
    threshold: float
    quarters: int
    latest_period: str | None
    latest_value: float | None
    distance: float | None
    beyond: int | None
    status: str
    confirmed: bool
    stated: str = ""
    counted: int = 0
    list_status: str = "active"

    def __post_init__(self) -> None:
        if self.status not in WATCH_STATUSES:
            raise ValueError(f"unknown watch status {self.status!r}")


@dataclass(frozen=True)
class ReasonWatchRow:
    """One `reason_watch` entry of a version 2 metric list (his own "working if" bar, set on a reason of the thesis) as
    `reason_watch_raw` keeps it: every field means what `WatchRow`'s does and is computed by the same code, with
    `reason` (the reason's number) in place of `falsifier` and `his_bar` (his own words for the bar, carried verbatim;
    "" when the entry gives none) in place of `stated`. Data only: it never says a reason works or fails."""
    symbol: str
    position: int
    reason: int
    metric: str
    label: str
    unit: str
    basis: str
    comparison: str
    threshold: float
    quarters: int
    latest_period: str | None
    latest_value: float | None
    distance: float | None
    beyond: int | None
    status: str
    confirmed: bool
    his_bar: str = ""
    counted: int = 0
    list_status: str = "active"

    def __post_init__(self) -> None:
        if self.status not in WATCH_STATUSES:
            raise ValueError(f"unknown watch status {self.status!r}")


WATCH_KINDS: tuple[str, ...] = ("falsifier", "reason")


@dataclass(frozen=True)
class WatchPoint:
    """One measured period of one watch entry's series as `watch_points_raw` keeps it (migration 0063): `kind`
    `falsifier` (a `watch` entry, `WatchRow`) or `reason` (a `reason_watch` entry, `ReasonWatchRow`), `position` the
    entry's place in its list (the watch row's own), `period_end` / `period` the period, `value` the period on the
    entry's basis (exactly the number the watch row compares, rounded as it rounds it, in the threshold's unit) and
    `meets` whether that value meets the entry's comparison against its threshold; `confirmed` and `list_status` are
    the metric list's. A period that cannot be measured on the basis has no point. `follows`: the series period just
    before ends one period's length earlier and has a point (a gap breaks it; the first point never follows);
    `in_run`: the point is one of the periods its watch row counted (the newest run, when the row is `ok`; none when
    it is not). Data only: it never says a falsifier fired or a reason works."""
    symbol: str
    kind: str
    position: int
    period_end: str
    period: str
    value: float
    meets: bool
    confirmed: bool
    list_status: str = "active"
    follows: bool = False
    in_run: bool = False

    def __post_init__(self) -> None:
        if self.kind not in WATCH_KINDS:
            raise ValueError(f"unknown watch kind {self.kind!r}")



# ---- the ledger's plan, its rivals and its outside reports (migration 0064) ----------------------------------------

COMPARE_KINDS: tuple[str, ...] = ("share", "growth", "margin")
COMPARISON_STATUSES: tuple[str, ...] = (
    "ok", "no_rival", "line_unknown", "unit_mismatch", "not_summable", "span_mismatch", "part_missing",
    "unit_unknown",
    "unknown_currency", "no_rate", "not_positive", "no_prior_year", "prior_not_positive")
SIDE_GROWTH_STATUSES: tuple[str, ...] = ("ok", "no_value", "no_prior_year", "prior_not_positive")


@dataclass(frozen=True)
class LedgerMetricRow:
    """One metric of a published metric list as `ledger_metrics_raw` keeps it (`position` its place in the list, from
    1): its id, label, kind and unit, `why` (the plan's one line on why it is tracked; "" when it gives none), `ties`
    (the thesis items it is read for, `r3,f1`; "" when none) and whether it is `retired`; `confirmed` / `list_status`
    / `role` are the list's."""
    symbol: str
    position: int
    metric: str
    label: str
    kind: str
    unit: str
    why: str
    ties: str
    retired: bool
    confirmed: bool
    list_status: str
    role: str


@dataclass(frozen=True)
class LedgerPeerRow:
    """One `peers` entry of a published version 2 list as `ledger_peers_raw` keeps it: the rival's ticker, how its
    lines are set against ours (`kind`), our ids and theirs as written (joined by `+`, the way they are summed), our
    lines' labels, and the entry's `note` verbatim."""
    symbol: str
    position: int
    peer: str
    kind: str
    own_lines: str
    own_label: str
    peer_lines: str
    note: str
    confirmed: bool
    list_status: str

    def __post_init__(self) -> None:
        if self.kind not in COMPARE_KINDS:
            raise ValueError(f"unknown comparison kind {self.kind!r}")


@dataclass(frozen=True)
class OutsideTopicRow:
    """One `outside` topic of a published version 2 list as `ledger_outside_topics_raw` keeps it: its id and its
    one-line question."""
    symbol: str
    position: int
    topic: str
    question: str
    confirmed: bool
    list_status: str


@dataclass(frozen=True)
class PeerComparisonRow:
    """One period of one `peers` entry as `peer_comparison_raw` keeps it (migration 0064 names every column). Values
    are each company's own, in its own unit; `peer_value_converted` and `share` only on a `share` row whose share was
    worked. `status` is one of COMPARISON_STATUSES, each growth's of SIDE_GROWTH_STATUSES."""
    symbol: str
    peer: str
    position: int
    kind: str
    period_end: str
    period: str
    peer_period_end: str | None
    peer_period: str | None
    own_lines: str
    own_label: str
    own_value: float | None
    own_unit: str
    peer_lines: str
    peer_label: str
    peer_value: float | None
    peer_unit: str
    fx_series: str | None
    fx_rate: float | None
    fx_days: int
    peer_value_converted: float | None
    share: float | None
    growth_basis: str
    own_growth: float | None
    own_growth_status: str
    peer_growth: float | None
    peer_growth_status: str
    note: str
    status: str
    confirmed: bool
    list_status: str

    def __post_init__(self) -> None:
        if self.kind not in COMPARE_KINDS:
            raise ValueError(f"unknown comparison kind {self.kind!r}")
        if self.status not in COMPARISON_STATUSES:
            raise ValueError(f"unknown comparison status {self.status!r}")
        if {self.own_growth_status, self.peer_growth_status} - set(SIDE_GROWTH_STATUSES):
            raise ValueError("unknown growth status")


@dataclass(frozen=True)
class OutsideReportRow:
    """One row of a published company's `tracking/<T>/outside.csv` as `outside_reports_raw` keeps it, as written:
    `row_id` its id, `value` the claim's number (None when it gives none) and `unit` its unit (""), `shown` whether
    investing's page rule shows it today (published within 400 days, among the newest 3 of its topic)."""
    symbol: str
    row_id: int
    topic: str
    outlet: str
    published: str
    claim: str
    value: float | None
    unit: str
    address: str
    opened: str
    shown: bool

SCOREBOARD_LINES: tuple[str, ...] = ("picks", "account", "legacy")


@dataclass(frozen=True)
class ScoreboardDay:
    """One day of one scoreboard line as `scoreboard_daily_raw` keeps it: the line's `value` and its shadow's (the same
    dollars in the benchmark on the same days) at that day's closes, and `flows`, the dollars put in so far (a pick or
    legacy line: the cost of the lots opened; the account: its value at go-live plus the money moved in since). `symbol`
    is "" except on a `legacy` row."""
    line: str
    symbol: str
    date: str
    value: float
    shadow_value: float
    flows: float


@dataclass(frozen=True)
class ScoreboardLine:
    """One scoreboard line as `scoreboard_lines_raw` keeps it: since when it runs, the go-live date and the benchmark,
    its newest day with that day's value, shadow value and flows, and its data codes (`units_differ:<SYMBOL>`,
    `cost_unknown:<SYMBOL>`, ...)."""
    line: str
    symbol: str
    since: str
    go_live: str
    benchmark: str
    last_date: str
    value: float
    shadow_value: float
    flows: float
    codes: tuple[str, ...]
    sources: tuple[dict, ...]


@dataclass(frozen=True)
class TargetRow:
    """One targets-file entry of one configured account as `allocation_targets_raw` keeps it: `gap` dollars to the
    target either way (>= 0; `side` says which, short | over | on), `top` dollars to the band top (negative past it),
    both None with a `note` when they cannot be known."""
    account_key: str
    account_type: str | None
    symbol: str
    rule: str
    kind: str
    target: float
    held_value: float
    gap: float | None
    side: str | None
    top: float | None
    date: str | None
    sources: tuple[dict, ...]
    note: str | None = None
    maximum: float | None = None                # the entry's band top as the file states it (percent, or a ratio)
    gate: str | None = None                     # exiting | held | not_audited | low_conviction | review_overdue; None: none
    reported_after_review: str | None = None    # a gated entry's newest report after its `reviewed` date, ISO


@dataclass(frozen=True)
class FilingDoc:
    """One periodic SEC filing of a tracked name as `filing_documents_raw` lists it (migration 0050): the filing's
    own accession, its form (10-K, 10-Q, ...), the period it reports (ISO, or None), the day it was filed (ISO),
    the file name of its primary document and that document's address on sec.gov. A record: written once per
    (symbol, accession)."""
    symbol: str
    cik: str
    accession: str
    form: str
    period_end: str | None
    filed: str
    primary_doc: str
    url: str
    kind: str = "report"                # report | earnings_release | proxy (migration 0051)


@dataclass
class FilingsResult:
    """What one run of the filings collector did: filings listed from SEC, how many were new to the table, how many
    documents were saved, and the lines worth showing (a document too large, a download that failed)."""
    listed: int
    new: int
    fetched: int
    problems: list[str]

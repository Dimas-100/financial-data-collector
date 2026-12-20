"""The return line of the Fidelity accounts: what the money did, with every deposit taken out (migration 0049).

Why here: a portfolio page has to say how the accounts did since the first deposit and against the S&P 500 with the
same deposits, and a reader in another repo must not work a return out itself. This module measures; the
`portfolio_returns`, `portfolio_return_summary` and `portfolio_flows_yearly` views publish it (the last one a
row per calendar year: deposits, the value at the year's end, the year's own return and the benchmark's, `yearly`).

Scopes: each Fidelity account the warehouse records as `brokerage` or `roth_ira` (`ACCOUNT_SCOPES`), and `fidelity`,
the two together. (The Webull trading book is never in it: the owner's rule for concentration and returns.) Two
more are measured on the HOLDINGS alone, cash left out (migration 0052): `picks` (the `brokerage` account(s)) and
`fidelity_invested` (both account types together). They use the same rules as the others, `scope_days` unchanged;
only the values and the flows differ (see "The pocket").

The pocket: the holdings H are a pocket inside the account, and the cash C is the other. On a day, the money moved
into H is  F_H = F_acct + I + (C_prev - C), where F_acct is the account's own flow (`Store.scoreboard_flows`), C is
cash_daily (C_prev the day before's, 0 before the first day) and I is the income the cash itself earned
(`Store.returns_cash_income`: a money market fund's dividends and interest, and interest with no symbol). It follows
from cash only moving by deposits, by income and by trades (cash = F + I + dividends + sales - buys), so:
  - a buy is a deposit into H, a sale a withdrawal from H;
  - a stock's dividend, paid to cash, is a withdrawal from H, so it counts as H's return (the cash it landed in
    is not H);
  - interest on cash is the cash's own return: it is in C and in I, and cancels, so it is never H's.
The first day's money is what is in H (C_prev = 0: a deposit sitting in cash is F_acct = C, so F_H = 0). Limits: a
fee or any cash-only debit that is no flow reads as money into H that day that H then lost (it raises `invested`
a little and is a negative return of H that day, the fee over the day's base); shares moved in kind are no flow,
as in every scope. A scope starts on its first day with
holdings, so days that were all cash are no part of it. While the pocket is empty (under `MIN_BASE` the day before
and that day) F_H = H - H_prev: cash that moves with no flow, such as a snapshot that bounces, is no money into holdings
that are not there (it would read as a -100% day and zero the line for good).

Values: the history replay (`Store.scoreboard_account_values`: holdings_daily's market value plus cash_daily), on
every replayed NYSE session whose close is final (`sessions_only`; the replay's weekend days are left out, and
so is a day after the derive step's last completed session: an evening statement carries the next UTC day), the same as the scoreboard's whole-account line. From the first statement (2026-05-13) the
replay's units are the statements' own and before it they are rebuilt from the transactions; either way each day's
holdings are valued at that day's own close in `prices`, never at a statement's stored price (a morning statement
carries prices up to two sessions old). `complete` is 0 on a day when a held symbol has no final close of its own
on that day (a fund's NAV not out yet): its value then uses that symbol's newest earlier close.

Flows: the scoreboard's (`Store.scoreboard_flows`): contributions, withdrawals, transfers of cash, and any change the
replay cannot explain. A flow dated on a day with no value counts on the next valued day. A session's flows are added
up first and the NET is the day's deposit (when positive) or withdrawal (when negative): cash moved between an
account's own pockets (+X and -X the same day), or between the two accounts in the `fidelity` scope, is neither.

Time-weighted return: each day r = (V - V_prev - F) / base, F the day's net flow (a deposit is never a return, a
withdrawal never a loss), chained into `twr_index` from 1.0 on the scope's first day. Money in is there from the
start of the day (base = V_prev + F); money out leaves at its end (base = V_prev), so a day that gains 1% and is
then nearly emptied reads 1%, not the gain over the little that is left. A day whose base is under `MIN_BASE`
dollars has no return (a $0.19 account check must not read as a huge gain). The money-weighted return is the
annual rate (XIRR, 365.25-day years) at which the deposits and withdrawals, as dated, grow to the last value; with
no rate that fits (no sign change) it is None.

Known limits: shares moved in or out in kind (a `transfer` with a symbol) are not flows, so their value reads as a
gain or a loss on that day; and a record that opens with a value and no deposit has that value outside `invested`.
Neither is in the owner's history (every account opens with a deposit, and no share transfer is stored).

Benchmark: the `[scoreboard] benchmark` (an S&P 500 index fund), on its split- and dividend-adjusted final closes
(the scoreboard's series), each flow buying or selling it at its newest close on or before the flow's day;
`benchmark_close_date` says which close each day was valued at. `benchmark_index` is the benchmark's own growth of
$1, chained day to day from 1.0 at the scope's first close, and only over days the scope held money at the close
before (`MIN_BASE`): while an account sits empty the benchmark stands still too, and it starts again from the close
of the day money comes back, so both are measured over the same days. With no benchmark configured, or no close
yet, its columns are None. Annualized figures are given only for a span of at least `ANNUAL_AFTER_DAYS` days.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date

from ..check.calendar import is_trading_day, trading_days

ACCOUNT_SCOPES = ("brokerage", "roth_ira")
TOTAL_SCOPE = "fidelity"
PICKS_SCOPE = "picks"                      # the brokerage account(s), holdings only
INVESTED_SCOPE = "fidelity_invested"       # every Fidelity account, holdings only
MIN_BASE = 1.0
ANNUAL_AFTER_DAYS = 365
YEAR_DAYS = 365.25
PLACES = 6           # an index or a rate
CENTS = 2            # a dollar amount


@dataclass(frozen=True)
class ReturnDay:
    date: str
    value: float
    deposits: float
    withdrawals: float
    flow: float
    invested: float
    twr_index: float
    benchmark_value: float | None
    benchmark_index: float | None
    benchmark_close_date: str | None
    complete: int = 1


@dataclass(frozen=True)
class ReturnSummary:
    scope: str
    first_date: str
    last_date: str
    days: int
    value: float
    deposits: float
    withdrawals: float
    invested: float
    gain: float
    twr: float
    twr_annual: float | None
    mwr_annual: float | None
    benchmark_value: float | None
    benchmark_gain: float | None
    benchmark_twr: float | None
    benchmark_twr_annual: float | None
    benchmark_mwr_annual: float | None
    benchmark_close_date: str | None
    complete: int


def sessions_only(values: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """The (date, value) rows of NYSE sessions: the replay also has weekend and holiday days, which carry no close
    and would read as incomplete; a flow dated on one counts on the next session."""
    return [(d, v) for d, v in values if is_trading_day(date.fromisoformat(d))]


def combine(series: list[list[tuple[str, float]]]) -> list[tuple[str, float]]:
    """Several accounts' (date, value) lists added up on the union of their days: an account counts 0 before its
    first day and its last value on a day it has no row."""
    days = sorted({d for s in series for d, _ in s})
    out = []
    for d in days:
        total = 0.0
        for s in series:
            dates = [x for x, _ in s]
            i = bisect_right(dates, d)
            if i:
                total += s[i - 1][1]
        out.append((d, total))
    return out


def _close_on(bench: list[tuple[str, float]], dates: list[str], day: str) -> tuple[str, float] | None:
    i = bisect_right(dates, day)
    return bench[i - 1] if i else None


def scope_days(values: list[tuple[str, float]], flows: list[tuple[str, float]],
               bench: list[tuple[str, float]], incomplete: set[str] | None = None) -> list[ReturnDay]:
    """One scope's line, oldest first. `values` (date, value) ascending; `flows` (date, amount), + in / - out;
    `bench` (date, adjusted close) ascending; `incomplete`: the days a held symbol had no close of its own."""
    values = sorted(values)
    flows = sorted(flows)
    if not values:
        return []
    bench_dates = [d for d, _ in bench]
    out: list[ReturnDay] = []
    k = 0
    prev_value = 0.0
    index = 1.0
    invested = 0.0
    units = 0.0
    pending = 0.0             # flows not bought into the benchmark yet (no close on or before their day)
    bench_index: float | None = None      # the benchmark's growth of $1, chained over the days the scope has a base
    bench_prev = 0.0
    for day, value in values:
        flow = 0.0
        while k < len(flows) and flows[k][0] <= day:
            flow += flows[k][1]
            k += 1
        flow = round(flow, 6)             # +X and -X the same day are exactly nothing, not a float's leftover
        deposits, withdrawals = max(flow, 0.0), min(flow, 0.0)
        base = prev_value + deposits      # money in from the start of the day; money out leaves at its end
        if base >= MIN_BASE:
            index *= 1 + (value - prev_value - flow) / base
        invested += flow
        close = _close_on(bench, bench_dates, day)
        b_value = b_index = None
        if close is not None and close[1] > 0:
            units += (pending + flow) / close[1]
            pending = 0.0
            if bench_index is None:
                bench_index = 1.0
            elif prev_value >= MIN_BASE:  # the scope held money overnight; an empty one starts again at this close
                bench_index *= close[1] / bench_prev
            bench_prev = close[1]
            b_value = round(units * close[1], CENTS)
            b_index = round(bench_index, PLACES)
        else:
            pending += flow
        out.append(ReturnDay(day, round(value, CENTS), round(deposits, CENTS), round(withdrawals, CENTS),
                             round(flow, CENTS), round(invested, CENTS), round(index, PLACES), b_value, b_index,
                             close[0] if close else None, 0 if incomplete and day in incomplete else 1))
        prev_value = value
    return out


def xirr(flows: list[tuple[str, float]]) -> float | None:
    """The annual rate at which the dated amounts (investor's side: money in negative, the end value positive)
    net to zero; None without a sign change or a root in (-99.99%, 1000%)."""
    if len(flows) < 2 or not (any(a < 0 for _, a in flows) and any(a > 0 for _, a in flows)):
        return None
    t0 = date.fromisoformat(min(d for d, _ in flows))
    pts = [((date.fromisoformat(d) - t0).days / YEAR_DAYS, a) for d, a in flows]

    def npv(rate: float) -> float:
        return sum(a / (1 + rate) ** t for t, a in pts)

    lo, hi = -0.9999, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
        if hi - lo < 1e-10:
            break
    return round((lo + hi) / 2, PLACES)


def _annual(growth: float, span: int) -> float | None:
    return round(growth ** (YEAR_DAYS / span) - 1, PLACES) if span >= ANNUAL_AFTER_DAYS and growth > 0 else None


def summary(scope: str, days: list[ReturnDay], flows: list[tuple[str, float]]) -> ReturnSummary | None:
    """The scope's since-inception figures at its last day; None with no day."""
    if not days:
        return None
    first, last = days[0], days[-1]
    span = (date.fromisoformat(last.date) - date.fromisoformat(first.date)).days
    dated = [(d, -a) for d, a in flows if d <= last.date]
    mwr = xirr(dated + [(last.date, last.value)]) if span >= ANNUAL_AFTER_DAYS else None
    b_mwr = (xirr(dated + [(last.date, last.benchmark_value)])
             if span >= ANNUAL_AFTER_DAYS and last.benchmark_value is not None else None)
    deposits = round(sum(d.deposits for d in days), CENTS)
    withdrawals = round(sum(d.withdrawals for d in days), CENTS)
    b_twr = round(last.benchmark_index - 1, PLACES) if last.benchmark_index is not None else None
    return ReturnSummary(
        scope=scope, first_date=first.date, last_date=last.date, days=span, value=last.value,
        deposits=deposits, withdrawals=withdrawals, invested=last.invested,
        gain=round(last.value - last.invested, CENTS), twr=round(last.twr_index - 1, PLACES),
        twr_annual=_annual(last.twr_index, span), mwr_annual=mwr, benchmark_value=last.benchmark_value,
        benchmark_gain=(round(last.benchmark_value - last.invested, CENTS)
                        if last.benchmark_value is not None else None),
        benchmark_twr=b_twr,
        benchmark_twr_annual=_annual(last.benchmark_index, span) if last.benchmark_index is not None else None,
        benchmark_mwr_annual=b_mwr, benchmark_close_date=last.benchmark_close_date, complete=last.complete)


@dataclass(frozen=True)
class ReturnYear:
    year: str
    first_date: str
    last_date: str
    deposits: float
    withdrawals: float
    net: float
    deposited_to_date: float
    year_end_value: float
    twr_year: float
    benchmark_twr_year: float | None
    benchmark_close_date: str | None
    partial: int
    complete: int


def _whole_year(year: str, first: str, last: str) -> bool:
    """The rows run from the calendar year's first NYSE session to its last."""
    sessions = trading_days(date(int(year), 1, 1), date(int(year), 12, 31))
    return bool(sessions) and first == sessions[0].isoformat() and last == sessions[-1].isoformat()


def yearly(days: list[ReturnDay]) -> list[ReturnYear]:
    """One row per calendar year of the line, oldest first: the year's deposits and withdrawals (negative), their
    net and the running net; the value on the year's last day; the year's own time-weighted return (`twr_index` at
    its last day over the year before's last day, the first year from 1.0) and the benchmark's the same way (None
    without a benchmark close at either end); `partial` = 1 when the rows do not run from the year's first NYSE
    session to its last (the first year, from the first deposit; the current year, to date); `complete` and
    `benchmark_close_date` are the year's last day's."""
    out: list[ReturnYear] = []
    by_year: dict[str, list[ReturnDay]] = {}
    for d in days:
        by_year.setdefault(d.date[:4], []).append(d)
    prev_index, prev_bench, running = 1.0, 1.0, 0.0
    for year, rows in sorted(by_year.items()):
        first, last = rows[0], rows[-1]
        deposits = round(sum(d.deposits for d in rows), CENTS)
        withdrawals = round(sum(d.withdrawals for d in rows), CENTS)
        running = round(running + deposits + withdrawals, CENTS)
        b_year = None
        if last.benchmark_index is not None and prev_bench:
            b_year = round(last.benchmark_index / prev_bench - 1, PLACES)
        out.append(ReturnYear(
            year=year, first_date=first.date, last_date=last.date, deposits=deposits, withdrawals=withdrawals,
            net=round(deposits + withdrawals, CENTS), deposited_to_date=running, year_end_value=last.value,
            twr_year=round(last.twr_index / prev_index - 1, PLACES) if prev_index else 0.0,
            benchmark_twr_year=b_year, benchmark_close_date=last.benchmark_close_date,
            partial=0 if _whole_year(year, first.date, last.date) else 1, complete=last.complete))
        prev_index = last.twr_index
        prev_bench = last.benchmark_index           # None: the next year's benchmark return is unknown too
    return out


def pocket_flows(holdings: list[tuple[str, float]], cash: list[tuple[str, float]], flows: list[tuple[str, float]],
                 income: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """The money moved into one account's holdings, (date, F_H), on every day of `holdings`: F_H = F_acct + I +
    (C_prev - C) (the module's "pocket"). A flow or an income dated before a day and after the one before counts on
    that day (the first day takes all earlier ones); a day with no cash row carries the cash of the day before."""
    cash_dates = [d for d, _ in cash]
    flows, income = sorted(flows), sorted(income)
    out: list[tuple[str, float]] = []
    k = j = 0
    c_prev = 0.0
    h_prev = 0.0
    for day, h in sorted(holdings):
        moved = 0.0
        while k < len(flows) and flows[k][0] <= day:
            moved += flows[k][1]
            k += 1
        while j < len(income) and income[j][0] <= day:
            moved += income[j][1]
            j += 1
        i = bisect_right(cash_dates, day)
        c = cash[i - 1][1] if i else 0.0
        if h_prev < MIN_BASE and h < MIN_BASE:
            # an empty pocket earns nothing: cash that moves with no flow (a snapshot that bounces) is not money
            # into holdings that are not there, and would read as a -100% day that zeroes the line for good
            out.append((day, round(h - h_prev, 6)))
        else:
            out.append((day, round(moved + c_prev - c, 6)))
        c_prev = c
        h_prev = h
    return out


def from_first_holding(values: list[tuple[str, float]], flows: list[tuple[str, float]]
                       ) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """A holdings-only scope starts on its first day with holdings: earlier all-cash days are left out (their flows,
    all zero by the pocket rule, go with them)."""
    start = next((d for d, v in sorted(values) if v > 0), None)
    if start is None:
        return [], []
    return [(d, v) for d, v in sorted(values) if d >= start], [(d, f) for d, f in flows if d >= start]


def rebuild(store, benchmark: str | None, through: str | None = None) -> dict[str, int]:
    """Measure every scope and replace the three tables. `through` (an ISO day) is the last session whose close is
    final: later days are not published (an evening statement is stamped with the next UTC day, so the replay has a
    row for a day that has not traded yet, valued at the day before's closes); None publishes every session.
    Returns the counts the derive step's message shows."""
    from .adjust import traded_closes
    from .engine import held_adjusted_bars

    bench: list[tuple[str, float]] = []
    if benchmark:
        bars = traded_closes(store.final_bars(benchmark), store.splits_of(benchmark))
        bench = [(r[0], r[1]) for r in held_adjusted_bars(bars, store.open_holds(benchmark))]
    per_type: dict[str, list[tuple[list, list, set]]] = {}
    per_type_held: dict[str, list[tuple[list, list, set]]] = {}     # the same accounts, holdings only (the pocket)
    for label, account_type in store.returns_accounts(ACCOUNT_SCOPES):
        flows = store.scoreboard_flows(label)
        incomplete = store.returns_incomplete_days(label)
        per_type.setdefault(account_type, []).append((store.scoreboard_account_values(label), flows, incomplete))
        held = store.returns_holdings_values(label)
        per_type_held.setdefault(account_type, []).append(
            (held, pocket_flows(held, store.returns_cash_values(label), flows, store.returns_cash_income(label)),
             incomplete))
    scopes: dict[str, tuple[list, list, set]] = {}
    for account_type in ACCOUNT_SCOPES:
        parts = per_type.get(account_type, [])
        if parts:
            scopes[account_type] = (combine([p[0] for p in parts]), [f for p in parts for f in p[1]],
                                    set().union(*(p[2] for p in parts)))
    if scopes:
        parts = list(scopes.values())
        scopes[TOTAL_SCOPE] = (combine([p[0] for p in parts]), [f for p in parts for f in p[1]],
                               set().union(*(p[2] for p in parts)))
    if per_type_held.get("brokerage"):
        parts = per_type_held["brokerage"]
        scopes[PICKS_SCOPE] = (combine([p[0] for p in parts]), [f for p in parts for f in p[1]],
                               set().union(*(p[2] for p in parts)))
    every = [p for t in ACCOUNT_SCOPES for p in per_type_held.get(t, [])]
    if every:
        scopes[INVESTED_SCOPE] = (combine([p[0] for p in every]), [f for p in every for f in p[1]],
                                  set().union(*(p[2] for p in every)))
    day_rows, summaries, year_rows = [], [], []
    for scope, (values, flows, incomplete) in scopes.items():
        if scope in (PICKS_SCOPE, INVESTED_SCOPE):
            values, flows = from_first_holding(values, flows)
        kept = [(d, v) for d, v in sessions_only(values) if through is None or d <= through]
        days = scope_days(kept, flows, bench, incomplete)
        day_rows += [(scope, benchmark or None, *(getattr(d, f) for f in ReturnDay.__dataclass_fields__))
                     for d in days]
        s = summary(scope, days, flows)
        if s is not None:
            summaries.append((benchmark or None, *(getattr(s, f) for f in ReturnSummary.__dataclass_fields__)))
        year_rows += [(scope, *(getattr(y, f) for f in ReturnYear.__dataclass_fields__)) for y in yearly(days)]
    store.replace_returns(day_rows, summaries, year_rows)
    return {"return days": len(day_rows), "return scopes": len(summaries), "return years": len(year_rows)}

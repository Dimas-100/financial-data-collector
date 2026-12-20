"""The statement-line checks: annual SEC line items (`financial_line_items`) that cannot be right are held, so
`company_lines` and `statement_lines` (0057) serve them blank with the reason instead of the wrong figure.

- `repeats`: an annual income or cash-flow line whose identical value, `repeat_min` or more in absolute value, appears
  in `repeat_years` or more consecutive annual periods. A flow repeated to the dollar was carried over, not reported
  (one company's `debt_issued` read 1,980,000,000 four years running). Balances can rightly sit still, and per-share items,
  share counts and `dividends_paid` (a fixed payout on a steady share count) are left out.
- `scale`: a nonzero annual value more than `scale_factor` times smaller or larger than both its neighbors, which are
  nonzero and within `scale_neighbors` times of each other (a `short_term_investments` of 1,000,000 between
  6.6 and 10.7 billion; a share count of 227). A zero is never held (a year with no issuance is real), nor are the lumpy
  flows `debt_issued`, `debt_repaid`, `buybacks` and `dividends_paid`, nor the net and difference items that rightly
  cross zero (`NET_ITEMS`: taxes, pretax, operating and net income, net investing and financing cash flow).
- `years`: two annual periods of one company labelled the same `fiscal_year`, or a `fiscal_year` more than one from
  the calendar year of its `period_end` (fiscal 2011 on both 2011-01-30 and 2012-01-29). The label is per period,
  so the hold names `ALL_LINES` ("lines:*", every line item of the period), one per period, for both periods of a
  collision: which of the two is mislabelled cannot be told from the labels. A 52/53-week year is a label one off
  its period end's year at most, and two of its period ends can share a calendar year, so neither is held.

The own-name warnings (raised only for held names and the candidates the collector bands, `own_companies`; they
never hold):

- `arithmetic`: over the newest `ARITHMETIC_YEARS` annual periods, `gross_profit` against `revenue` less
  `cost_of_revenue` (either way), and `total_assets` against `total_liabilities` plus `stockholders_equity` (only when
  the sum is the larger: noncontrolling interest and temporary equity sit outside stockholders' equity, so they can
  only make total assets larger), where every term is there; more than `arithmetic_tolerance` apart warns on the
  stated line. Only a warning: filings round.
- `coverage`: a `CORE_ITEMS` line missing from a company's newest annual period. A bank, insurer or real estate company
  (SIC `FINANCE_SIC`, 6000-6799) reports no gross profit or operating income, so those two are not warned for it, in
  code; any other company that never reports a line is listed in config `[check.coverage_skip]`.

"Consecutive" and "neighbor" mean adjacent annual rows of one company and line item, by `period_end`, at most
`NEIGHBOR_DAYS` apart: a 53-week year is still a neighbor, across a missing year there is none.

A company's lines are served under every symbol with its CIK, so a hold is written for each of them. A hold names the
line item (or `ALL_LINES`) and covers one period end, `date_from = date_to` (so a quarter row inside a held run is not
blanked, and a hold never reaches today's valuation). Neither field is a valuation_daily column, so the valuation views
and the engine leave them alone and the bands do not move.
The checker keeps its own list of which items are flows: it may not import `statements.py`, and a test ties the list
to the concept map.
"""
from __future__ import annotations

from datetime import date
from itertools import groupby

from ..store import Store
from . import ALL_LINES, CHECKS, CheckContext, Finding

NEIGHBOR_DAYS = 400                # two annual period ends at most this far apart are adjacent

# Income and cash-flow items (duration facts): what a year reports, not what it ends with.
FLOW_ITEMS: frozenset[str] = frozenset({
    "revenue", "cost_of_revenue", "gross_profit", "research_and_development", "sga", "operating_expenses",
    "operating_income", "interest_expense", "pretax_income", "income_tax", "net_income",                  # income
    "ocf", "capex", "depreciation_amortization", "stock_based_compensation", "investing_cash_flow",
    "financing_cash_flow", "debt_issued", "debt_repaid", "buybacks", "dividends_paid",                    # cash flow
})
REPEAT_SKIP = frozenset({"dividends_paid"})                     # a fixed payout on a steady share count is real
LUMPY = frozenset({"debt_issued", "debt_repaid", "buybacks", "dividends_paid"})  # a near-empty year is real
# Net and difference items cross zero for real reasons (a break-even year, a quiet year of investing): a value near
# zero between steady years is a figure that matches its filing (a retailer's -1M tax in its pandemic year), so `scale`
# leaves them.
NET_ITEMS = frozenset({"income_tax", "pretax_income", "operating_income", "net_income", "investing_cash_flow",
                       "financing_cash_flow"})


def _num(x: float) -> str:
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:.6g}"


def _period(r) -> dict:
    return {"period_end": r["period_end"], "fiscal_year": r["fiscal_year"], "value": r["value"], "accn": r["accn"]}


def _runs(ctx: CheckContext):
    """(cik, line_item, segment) for every company and line item: a segment is a list of annual rows by period end in
    which each row is adjacent to the next (no gap over NEIGHBOR_DAYS)."""
    for (cik, item), rows in groupby(ctx.store.check_annual_lines(), key=lambda r: (r["cik"], r["line_item"])):
        segment: list = []
        for r in rows:
            if segment and (date.fromisoformat(r["period_end"])
                            - date.fromisoformat(segment[-1]["period_end"])).days > NEIGHBOR_DAYS:
                yield cik, item, segment
                segment = []
            segment.append(r)
        if segment:
            yield cik, item, segment


# ---- repeats -----------------------------------------------------------------------------------

def repeats(ctx: CheckContext) -> list[Finding]:
    """Hold a flow repeated to the dollar for `repeat_years` or more consecutive annual periods: one hold per period
    of the run, per symbol of the company, each naming the whole run."""
    least, years = ctx.cfg.check.repeat_min, ctx.cfg.check.repeat_years
    symbols = ctx.store.check_symbols_by_cik()
    out: list[Finding] = []
    for cik, item, segment in _runs(ctx):
        if item not in FLOW_ITEMS or item in REPEAT_SKIP:
            continue
        for value, run in groupby(segment, key=lambda r: r["value"]):
            run = list(run)
            if len(run) < years or abs(value) < least:
                continue
            first, last = run[0]["period_end"], run[-1]["period_end"]
            message = (f"{item} reads {_num(value)} in {len(run)} consecutive annual periods, {first} to {last}: "
                       f"a flow the same to the dollar every year was carried over, not reported")
            evidence = {"cik": cik, "line_item": item, "value": value, "periods": [_period(r) for r in run]}
            out += [Finding("repeats", s, item, r["period_end"], r["period_end"], "hold", message, evidence)
                    for r in run for s in symbols.get(cik, [])]
    return out


# ---- scale -------------------------------------------------------------------------------------

def scale(ctx: CheckContext) -> list[Finding]:
    """Hold a nonzero annual value `scale_factor` times off both steady neighbors: one hold per symbol of the
    company, on that period end alone."""
    factor, steady = ctx.cfg.check.scale_factor, ctx.cfg.check.scale_neighbors
    symbols = ctx.store.check_symbols_by_cik()
    out: list[Finding] = []
    for cik, item, segment in _runs(ctx):
        if item in LUMPY or item in NET_ITEMS:
            continue
        for before, r, after in zip(segment, segment[1:], segment[2:]):
            v, a, b = abs(r["value"]), abs(before["value"]), abs(after["value"])
            if v == 0 or a == 0 or b == 0 or max(a, b) > steady * min(a, b):
                continue
            if v * factor < min(a, b):
                way, times = "smaller", min(a, b) / v
            elif v > factor * max(a, b):
                way, times = "larger", v / max(a, b)
            else:
                continue
            end = r["period_end"]
            message = (f"{item} at {end} reads {_num(r['value'])}, {times:,.0f} times {way} than both years beside "
                       f"it ({_num(before['value'])} at {before['period_end']}, {_num(after['value'])} at "
                       f"{after['period_end']}): a figure off by a scale, not a real swing")
            evidence = {"cik": cik, "line_item": item, "period_end": end, "fiscal_year": r["fiscal_year"],
                        "value": r["value"], "accn": r["accn"], "before": _period(before), "after": _period(after),
                        "times": round(times, 1)}
            out += [Finding("scale", s, item, end, end, "hold", message, evidence) for s in symbols.get(cik, [])]
    return out


# ---- years -------------------------------------------------------------------------------------

def years(ctx: CheckContext) -> list[Finding]:
    """Hold every line of an annual period whose fiscal label is shared with another period of the company, or is more
    than one year from its period end's calendar year: one `ALL_LINES` hold per such period, per symbol."""
    symbols = ctx.store.check_symbols_by_cik()
    out: list[Finding] = []
    for cik, rows in groupby(ctx.store.check_annual_periods(), key=lambda r: r["cik"]):
        labels: dict[str, set[int]] = {}             # period_end -> its fiscal_year labels (one, in practice)
        accns: dict[str, set[str]] = {}
        for r in rows:
            labels.setdefault(r["period_end"], set()).add(r["fiscal_year"])
            accns.setdefault(r["period_end"], set()).update(a for a in (r["accns"] or "").split(",") if a)
        ends_of: dict[int, list[str]] = {}
        for end, fys in labels.items():
            for fy in fys:
                ends_of.setdefault(fy, []).append(end)
        for end in sorted(labels):
            shared = sorted((other, fy) for fy in labels[end] for other in ends_of[fy] if other != end)
            far = sorted(fy for fy in labels[end] if abs(fy - int(end[:4])) > 1)
            if not shared and not far:
                continue
            why = []
            if shared:
                why.append("; ".join(f"fiscal {fy} also labels the period ending {other}" for other, fy in shared))
            if far:
                why.append(", ".join(f"fiscal {fy} is more than a year from {end[:4]}" for fy in far))
            message = (f"the annual period ending {end} is labelled fiscal "
                       f"{', '.join(str(fy) for fy in sorted(labels[end]))}: {'; '.join(why)}. A fiscal year names one "
                       f"period, so every line of this period is held until the labels are right")
            evidence = {"cik": cik, "period_end": end, "fiscal_year": min(labels[end]),
                        "fiscal_years": sorted(labels[end]), "accns": sorted(accns[end]),
                        "shared_with": [{"period_end": other, "fiscal_year": fy} for other, fy in shared],
                        "far_from_period_end": far}
            out += [Finding("years", s, ALL_LINES, end, end, "hold", message, evidence) for s in symbols.get(cik, [])]
    return out


# ---- own names --------------------------------------------------------------------------------

def own_companies(store: Store) -> list[tuple[str, list[str]]]:
    """(cik, every symbol of it) for each company one of whose symbols is an own name (held, or a candidate the
    collector bands), by cik. Every symbol, so a held share class's sister class (one CIK) is warned about too."""
    own = set(store.check_own_symbols())
    return [(cik, symbols) for cik, symbols in sorted(store.check_symbols_by_cik().items()) if own & set(symbols)]


def _by_period(store: Store, cik: str) -> dict[str, dict]:
    """period_end -> {line_item: row} of one company's annual lines."""
    out: dict[str, dict] = {}
    for r in store.check_annual_lines(cik):
        out.setdefault(r["period_end"], {})[r["line_item"]] = r
    return out


# ---- arithmetic --------------------------------------------------------------------------------

ARITHMETIC_YEARS = 10              # the newest this many annual periods are summed
# (the stated line, its terms, how the terms make it, in words, whether only a sum LARGER than the stated line warns).
# Noncontrolling interest and temporary (mezzanine) equity are outside stockholders_equity, so they make total assets
# larger than liabilities plus equity, never smaller: only that side of the balance sheet is a figure to doubt.
SUMS = (("gross_profit", ("revenue", "cost_of_revenue"), lambda t: t[0] - t[1], "revenue less cost of revenue", False),
        ("total_assets", ("total_liabilities", "stockholders_equity"), lambda t: t[0] + t[1],
         "total liabilities plus stockholders' equity", True))


def arithmetic(ctx: CheckContext) -> list[Finding]:
    """Warn where a stated total is more than `arithmetic_tolerance` from the sum of its terms (as a fraction of the
    larger of the two; for total assets only when the sum is the larger), in the newest ARITHMETIC_YEARS annual periods
    of each own company: one warning per symbol, on the stated line and that period end."""
    tolerance = ctx.cfg.check.arithmetic_tolerance
    out: list[Finding] = []
    for cik, symbols in own_companies(ctx.store):
        periods = _by_period(ctx.store, cik)
        for end in sorted(periods, reverse=True)[:ARITHMETIC_YEARS]:
            rows = periods[end]
            for item, terms, combine, words, sum_larger_only in SUMS:
                if item not in rows or not all(t in rows for t in terms):
                    continue
                stated = rows[item]["value"]
                computed = combine([rows[t]["value"] for t in terms])
                scale_ = max(abs(stated), abs(computed))
                if scale_ == 0 or (sum_larger_only and computed <= stated):
                    continue
                diff = abs(stated - computed) / scale_
                if diff <= tolerance:
                    continue
                apart = f"{diff * 100:.1f}% larger" if sum_larger_only else f"{diff * 100:.1f}% apart"
                message = (f"{item} at {end} reads {_num(stated)}, but {words} is {_num(computed)}: "
                           f"{apart} (more than {tolerance * 100:.1f}%)")
                evidence = {"cik": cik, "line_item": item, "period_end": end, "fiscal_year": rows[item]["fiscal_year"],
                            "stated": stated, "computed": computed, "terms": {t: rows[t]["value"] for t in terms},
                            "difference": round(diff, 6),
                            "accns": sorted({rows[x]["accn"] for x in (item, *terms)})}
                out += [Finding("arithmetic", s, item, end, end, "warn", message, evidence) for s in symbols]
    return out


# ---- coverage ----------------------------------------------------------------------------------

# The twelve lines every reader of a company's statements leans on (investing's company_facts.CORE_ITEMS; the checker
# keeps its own copy, as it imports nothing it checks).
CORE_ITEMS = ("revenue", "gross_profit", "operating_income", "net_income", "pretax_income", "income_tax", "ocf",
              "capex", "cash", "long_term_debt", "stockholders_equity", "shares_diluted")
FINANCE_SIC = range(6000, 6800)    # finance, insurance and real estate: no cost of sales, no operating income line
FINANCE_SPARED = frozenset({"gross_profit", "operating_income"})


def coverage(ctx: CheckContext) -> list[Finding]:
    """Warn on each CORE_ITEMS line missing from an own company's newest annual period, unless the company is in
    FINANCE_SIC and the line is one it does not report (FINANCE_SPARED), or config `[check.coverage_skip]` lists it for
    one of the company's symbols: one warning per symbol, on the missing line and that period end."""
    skip_of = ctx.cfg.check.coverage_skip
    sic_of = ctx.store.check_sic_by_cik()
    out: list[Finding] = []
    for cik, symbols in own_companies(ctx.store):
        periods = _by_period(ctx.store, cik)
        if not periods:
            continue
        end = max(periods)
        skip = {i for s in symbols for i in skip_of.get(s, ())}
        if sic_of.get(cik) in FINANCE_SIC:
            skip |= FINANCE_SPARED
        missing = [i for i in CORE_ITEMS if i not in periods[end] and i not in skip]
        accns = sorted({r["accn"] for r in periods[end].values()})
        for item in missing:
            message = (f"{item} is missing from the newest annual period ({end}): a core line the statements are read "
                       f"for. If the company never reports it, list it under [check.coverage_skip]")
            evidence = {"cik": cik, "line_item": item, "period_end": end, "accns": accns,
                        "present": sorted(periods[end])}
            out += [Finding("coverage", s, item, end, end, "warn", message, evidence) for s in symbols]
    return out


CHECKS["repeats"] = repeats
CHECKS["scale"] = scale
CHECKS["years"] = years
CHECKS["arithmetic"] = arithmetic
CHECKS["coverage"] = coverage

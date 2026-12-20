"""Share splits, as a company's own filings show them (pure, plus `rebuild`; migration 0058).

A filing after a split restates the share counts of the periods it repeats on the new basis, so the same period's
weighted average share count, filed before the split and again after it, differs by the split's ratio. That is the
one signal taken here: SEC's split-ratio fact is often dated wrongly, and the prices table does not reach back far
enough to see every split.

For each company, its us-gaap `WeightedAverageNumberOfDilutedSharesOutstanding` facts are read (its basic count
instead, when the diluted give nothing to compare: no period carried by two filings on different days). Each period's
figures are put in the order they were filed; two in a row that differ by a split ratio (`split_ratio`) are evidence
of a split between their filings. Evidence of one ratio is grouped into events by the boundary most of it agrees on:
the newest filing still on the old basis (`last_old_filed`) and the earliest on the new (`first_new_filed`). An event
is kept when two periods or more show it, or one when it is the only period carried across that boundary (a second
period that crossed it unchanged says the first was a mistagged figure, not a split).

`company_lines` and `statement_lines` multiply a share count filed on or before an event's `last_old_filed` by its
ratio (every later event's too), and divide a figure a share by it; `value` stays as filed. The products are worked
out here, per company, as steps of the filing date (`share_split_factors_raw`), so the views take one join and no
product: SQLite has no product aggregate and EXP(SUM(LN())) is neither exact nor in every reader's build. Data only;
nothing here reads or changes `financial_line_items` or a valuation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

DILUTED = "WeightedAverageNumberOfDilutedSharesOutstanding"
BASIC = "WeightedAverageNumberOfSharesOutstandingBasic"
CONCEPTS = (DILUTED, BASIC)
RATIOS = tuple(float(n) for n in range(2, 101)) + (1.5, 2.5)     # the splits there are: n-for-1, 3-for-2, 5-for-2
TOLERANCE = 0.015                    # a measured ratio within 1.5% of one of them is that split
LOWEST = 1.4                         # and none under this is (an issuance or a restatement moves a count less)


@dataclass(frozen=True)
class Figure:
    """One filing's share count for one period."""
    start: str
    end: str
    value: float
    filed: str
    accn: str


@dataclass(frozen=True)
class Evidence:
    """A period whose count moved by a split's ratio between two filings in a row."""
    ratio: float
    old: Figure
    new: Figure


@dataclass(frozen=True)
class Event:
    """A split: its ratio (new shares for one old; under 1 for a reverse split), the newest filing still on the old
    basis and the earliest on the new, how many periods show it, and one of them."""
    ratio: float
    last_old_filed: str
    first_new_filed: str
    evidence: int
    example: Evidence


def split_ratio(measured: float) -> float | None:
    """The split a measured ratio (new count over old) is, or None: the nearest of RATIOS when it is within TOLERANCE
    and the ratio is at LOWEST or above, or the reverse of one (1 / measured meets the same test)."""
    if not measured or measured <= 0:
        return None
    for r, reverse in ((measured, False), (1.0 / measured, True)):
        if r < LOWEST:
            continue
        n = min(RATIOS, key=lambda n: abs(r - n) / n)          # the nearest: past 66, the 1.5% bands meet
        if abs(r - n) <= TOLERANCE * n:
            return 1.0 / n if reverse else n
    return None


def _periods(figures: Iterable[Figure]) -> dict[tuple[str, str], list[Figure]]:
    """Each period's figures in the order they were filed (a filing's own figure for a period is one fact)."""
    out: dict[tuple[str, str], list[Figure]] = {}
    for f in figures:
        if f.value > 0:
            out.setdefault((f.start, f.end), []).append(f)
    return {k: sorted(v, key=lambda f: (f.filed, f.accn)) for k, v in out.items()}


def comparable(figures: Iterable[Figure]) -> bool:
    """True when some period is carried by two filings filed on different days: there is something to compare."""
    return any(len({f.filed for f in v}) > 1 for v in _periods(figures).values())


def evidence(figures: Iterable[Figure]) -> list[Evidence]:
    """Every two figures in a row of one period, filed on different days, that differ by a split's ratio."""
    out = []
    for v in _periods(figures).values():
        for a, b in zip(v, v[1:]):
            if a.filed < b.filed:
                r = split_ratio(b.value / a.value)
                if r is not None:
                    out.append(Evidence(r, a, b))
    return out


def events(figures: list[Figure]) -> list[Event]:
    """The splits the figures show, oldest first (see the module's notes)."""
    periods = _periods(figures)
    found: list[Event] = []
    by_ratio: dict[float, list[Evidence]] = {}
    for e in evidence(figures):
        by_ratio.setdefault(e.ratio, []).append(e)
    for ratio, left in by_ratio.items():
        while left:
            days = sorted({e.old.filed for e in left} | {e.new.filed for e in left})
            best: list[Evidence] = []
            for x, y in zip(days, days[1:]):          # the stretch between two filing days that most evidence spans
                spans = [e for e in left if e.old.filed <= x and y <= e.new.filed]
                if len(spans) > len(best):
                    best = spans
            if not best:
                break
            left = [e for e in left if e not in best]
            last_old = max(e.old.filed for e in best)
            first_new = min(e.new.filed for e in best)
            shown = {(e.old.start, e.old.end) for e in best}
            crossed = sum(1 for v in periods.values()
                          if any(f.filed <= last_old for f in v) and any(f.filed >= first_new for f in v))
            if len(shown) >= 2 or crossed == 1:
                example = max(best, key=lambda e: (e.old.end, e.old.start, e.new.filed))
                found.append(Event(ratio, last_old, first_new, len(shown), example))
    return sorted(found, key=lambda e: (e.last_old_filed, e.first_new_filed, e.ratio))


def detect(by_concept: dict[str, list[Figure]]) -> list[Event]:
    """A company's splits from its diluted counts, or from its basic ones when the diluted give nothing to compare."""
    diluted = by_concept.get(DILUTED, [])
    return events(diluted if comparable(diluted) else by_concept.get(BASIC, []))


def steps(found: list[Event]) -> list[tuple[str, str, float]]:
    """(filed_after, filed_through, factor): a figure filed after `filed_after` and on or before `filed_through` is
    on the basis before every event from there on, so it is multiplied by their ratios' product. '' is before every
    day; a figure filed after the last event's `last_old_filed` has no step (factor 1)."""
    out = []
    bounds = sorted({e.last_old_filed for e in found})
    after = ""
    for through in bounds:
        factor = 1.0
        for e in found:
            if e.last_old_filed >= through:
                factor *= e.ratio
        out.append((after, through, factor))
        after = through
    return out


def rebuild(store) -> dict[str, int]:
    """Find every company's splits in its stored facts and replace share_splits_raw and share_split_factors_raw
    whole. Returns the counts for the derive step's message."""
    by_cik: dict[str, dict[str, list[Figure]]] = {}
    for cik, concept, start, end, value, filed, accn in store.share_count_facts(CONCEPTS):
        by_cik.setdefault(cik, {}).setdefault(concept, []).append(Figure(start, end, float(value), filed, accn))
    found = {cik: detect(by_concept) for cik, by_concept in by_cik.items()}
    found = {cik: e for cik, e in found.items() if e}
    store.replace_share_splits(found, {cik: steps(e) for cik, e in found.items()})
    return {"share splits": sum(len(e) for e in found.values())}

"""The band record: one permanent row per scored symbol per score date, holding the band and the measures the band
views showed that day (`band_history_raw`, migration 0036).

It is a RECORD, kept like `scoreboard_start_raw`, not derived: a run only adds the days it has not recorded yet. The
first row written for a symbol and date stands, whatever the views show later that day (a hold opening or clearing, a
re-score); nothing here updates or deletes a row, and a band is never recomputed for a past day. Rows come from the
`holding_bands` and `candidate_bands` views, open holds applied: a band a hold blanked is recorded blank, with the
hold ids. A day's band is recorded only with the measures it was made from: a band row whose symbol has no
`valuation_scores` rows on its date (the scores have moved to another day) is not recorded, and is counted as left
out. Codes stay codes; no wording, no verdict.

Because a row is never rewritten, it carries what its band was made under: `rules_version`, the split's
`RULES_VERSION` at the time the row was recorded (raised whenever `holding_band` or the scores' band / percentile rule
changes), and beside it the three [engine] thresholds in force then (`cheap_percentile`, `premium_percentile`,
`history_years`), which change a band with no version at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ..config import EngineSettings
from ..models import BandDay
from ..store import Store
from .split import RULES_VERSION

MEASURE_FIELDS = ("value", "percentile_5y", "band", "status")


@dataclass(frozen=True)
class BandRecordReport:
    """What one run did: `seen` band rows with a score date and that date's scores, `added` of them not recorded
    before, and `left_out` band rows with a score date but no scores on it (not recorded, and not in `seen`). A band
    row with no date is counted in none of the three."""
    seen: int
    added: int
    left_out: int


def _codes(joined: str | None) -> tuple[str, ...]:
    return tuple(c for c in (joined or "").split(",") if c)


def _dated(held: list[dict], candidates: list[dict]) -> list[tuple[bool, dict]]:
    """The band rows that name a day, one per symbol, each with whether it is a held one: `held` first, then the
    `candidates` whose symbol `held` does not have. A row with no date names no day."""
    rows: list[tuple[bool, dict]] = []
    taken: set[str] = set()
    in_held = {r["symbol"] for r in held}
    for is_held, group in ((True, held), (False, candidates)):
        for r in group:
            symbol = r["symbol"]
            if r["date"] is None or symbol in taken or (not is_held and symbol in in_held):
                continue
            taken.add(symbol)
            rows.append((is_held, r))
    return rows


def band_days(held: list[dict], candidates: list[dict], scores: dict[tuple[str, str], list[dict]],
              rules_version: int, engine: EngineSettings) -> list[BandDay]:
    """One BandDay per band row with a score date, by symbol: `held` are the `holding_bands` view's rows, `candidates`
    the `candidate_bands` view's (each with the raw row's `deciding`), `scores` the `valuation_scores` view's rows by
    (symbol, date). Each is stamped `rules_version` and `engine`'s `cheap_percentile`, `premium_percentile` and
    `history_years`: what the band was made under. A row with no date is left out: a band with no day is not a day's
    band. So is a row whose (symbol, date) has no score rows (no key in `scores`, or an empty list): its measures
    would be empty, and a day's band is recorded only with the measures it was made from. A symbol in both lists is
    taken from `held`, once. A row lacking a column the views serve raises KeyError: nothing is recorded from a
    broken contract."""
    out: dict[str, BandDay] = {}
    for is_held, r in _dated(held, candidates):
        symbol, day = r["symbol"], r["date"]
        rows_of_day = scores.get((symbol, day))         # the one optional key: a day with no score rows has none
        if not rows_of_day:
            continue
        # every column below is one the views guarantee: indexed, so a renamed or dropped one raises instead of
        # being written as NULL, which in a permanent row would read as a band a hold blanked
        measures = {s["metric"]: {f: s[f] for f in MEASURE_FIELDS} for s in rows_of_day}
        out[symbol] = BandDay(symbol, day, is_held, r["band"], _codes(r["reasons"]), _codes(r["deciding"]),
                              r["agreed"], r["counted"], r["hold_ids"], measures, rules_version,
                              engine.cheap_percentile, engine.premium_percentile, engine.history_years)
    return [out[s] for s in sorted(out)]


def _stamp(now: datetime) -> str:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(store: Store, engine: EngineSettings, *, now: datetime) -> BandRecordReport:
    """Record the bands the views show now: each symbol and score date not recorded yet gains its row, stamped `now`
    (UTC), the split's `RULES_VERSION` as it is now and the three thresholds of `engine` (the [engine] settings of
    the run's config, which made the scores); a day already recorded is left exactly as it is. A band row with no
    date is passed over; one with a date but no scores on it is passed over and counted in `left_out`."""
    held, candidates, scores = store.band_days_now()
    days = band_days(held, candidates, scores, RULES_VERSION, engine)
    return BandRecordReport(len(days), store.add_band_days(days, _stamp(now)),
                            len(_dated(held, candidates)) - len(days))

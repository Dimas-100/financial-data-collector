"""The checker: independent checks of the numbers `derive` wrote.

A check reads the warehouse through `Store.check_*` methods and, where it needs an outside opinion, through
`ctx.outside`. It never imports the code it checks (`derive/`, `statements.py`, the collectors): a checker that
shares code with what it checks shares its bugs. `run_check` runs the registered checks, records what they
found, and clears a check's earlier findings that it no longer finds.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .. import http
from ..config import Config, ConfigError
from ..connections.redact import redact
from ..models import SCORE_METRICS
from ..store import Store
from .findings import Finding

__all__ = ["ALL_LINES", "CHECKS", "Check", "CheckContext", "CheckReport", "Finding", "STATEMENT_CHECKS", "run_check"]

# The statement-line checks (`check/lines.py` and the own-name warnings beside it). Only they may name a line item, or
# ALL_LINES for every line item of a period, as a finding's field, and only with a date_to: company_lines and
# statement_lines (0057) blank by those fields, the valuation views and the engine never do, and a dated finding can
# never cover today's valuation row. They may name nothing else ('*' would reach valuation_daily and move the bands).
STATEMENT_CHECKS = frozenset({"repeats", "scale", "years", "arithmetic", "coverage", "annual"})
ALL_LINES = "lines:*"


@dataclass
class CheckContext:
    """What a check is given. `outside` is an `outside.OutsideSource` (`quote(symbol, on)`, `figures(symbol)` and
    `annual(symbol)`);
    `run_check` builds the real one only when a check first uses it."""
    store: Store
    cfg: Config
    fetch: http.Fetch
    outside: Any
    now: datetime
    sleep: Callable[[float], None] = time.sleep     # the pause between companies that a check asks an outside service about


Check = Callable[[CheckContext], list[Finding]]


class _LazyOutside:
    """The default outside source, built on first use: a run of offline checks never builds it (nor imports yfinance)."""

    def __init__(self) -> None:
        self._source: Any = None

    def _get(self) -> Any:
        if self._source is None:
            self._source = outside_mod.default_source()
        return self._source

    def quote(self, symbol: str, on: str) -> Any:
        return self._get().quote(symbol, on)

    def figures(self, symbol: str) -> Any:
        return self._get().figures(symbol)

    def annual(self, symbol: str) -> Any:
        return self._get().annual(symbol)

CHECKS: dict[str, Check] = {}      # name -> check; the checks register themselves here


@dataclass
class CheckReport:
    run_id: str
    holds: int
    warns: int
    errors: list[str]              # one "name: ExceptionType: message" per check that failed
    checks_run: int = 0
    open_holds: int = 0            # holds open after this run (any check's), not just those found by it


def new_run_id(now: datetime) -> str:
    """A check run's id: its start to the millisecond, then six random hex digits, so two runs in the same
    millisecond (or one beside the sync's own check step) keep a row each. Ids sort by start time."""
    return f"{now.strftime('%Y%m%dT%H%M%S')}.{now.microsecond // 1000:03d}Z-{secrets.token_hex(3)}"


def run_check(cfg: Config, *, fetch: http.Fetch = http.fetch, outside: Any = None, now: datetime | None = None,
              only: list[str] | None = None, store: Store | None = None,
              sleep: Callable[[float], None] = time.sleep) -> CheckReport:
    """Run the registered checks (or just `only`), record the run and its findings. A check that raises is
    reported in `errors` and leaves its own open findings as they were; the others still run. That covers what a
    check returns too: anything but a list of Findings under its own name, each naming a valuation_daily column
    (or "*", "score:<metric>" for a score, "proposal:<id>" for a split proposal), is that check's error; a
    statement-line check (STATEMENT_CHECKS) instead names a line item or ALL_LINES, always with a date_to, and no
    other check may. Pass `store` to use a connection that is already open (the sync does); otherwise
    one is opened and closed here."""
    now = now or datetime.now(timezone.utc)
    names = list(CHECKS)
    if only:
        unknown = [n for n in only if n not in CHECKS]
        if unknown:
            raise ConfigError(f"unknown check(s): {', '.join(unknown)}; valid: {', '.join(CHECKS) or 'none'}")
        names = [n for n in names if n in only]
    run_id = new_run_id(now)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()
    own = store is None
    st = store or Store.open(cfg.db_path, backup_dir=cfg.backup_dir)
    try:
        ctx = CheckContext(store=st, cfg=cfg, fetch=fetch, outside=outside if outside is not None else _LazyOutside(),
                           now=now, sleep=sleep)
        holds = warns = 0
        errors: list[str] = []
        fields = set(st.check_valuation_columns()) | {"*"} | {"score:" + m for m in SCORE_METRICS}
        line_fields = st.check_line_item_names() | {ALL_LINES}   # a statement-line finding's (company_lines and
        #                                                          statement_lines blank by it)
        proposal_field = re.compile(r"proposal:[0-9]+")      # a split proposal, by id (the `split` check)
        for name in names:
            try:
                found = CHECKS[name](ctx)
                if found is None or isinstance(found, (str, bytes)):
                    raise TypeError(f"returned {type(found).__name__}, not a list of Finding")
                found = list(found)
                for f in found:
                    if not isinstance(f, Finding):
                        raise TypeError(f"returned a {type(f).__name__}, not a Finding")
                    if f.check_name != name:
                        raise ValueError(f"returned a finding for check {f.check_name!r}")
                    if name in STATEMENT_CHECKS:
                        if f.field not in line_fields:
                            raise ValueError(f"returned a finding for {f.field!r}, which is not a line item or "
                                             f"{ALL_LINES!r}: a statement-line check names nothing else")
                        if f.date_to is None:
                            raise ValueError(f"returned a finding for {f.field!r} with no date_to: a statement-line "
                                             "finding covers only the period ends it names")
                    elif f.field not in fields and not proposal_field.fullmatch(f.field):
                        # a hold names a column the view can blank; anything else blanks nothing
                        raise ValueError(f"returned a finding for {f.field!r}, which is not a valuation_daily column, '*', "
                                         "'score:<metric>' or 'proposal:<id>' (a line item is a statement-line "
                                         "check's alone)")
                st.check_record(name, found, stamp)     # one transaction: an error leaves its findings as they were
            except Exception as e:      # one broken check must not hide the others; its findings stay as they were
                # the text reaches check_runs.error and the sync's message: no key or agent may ride along
                errors.append(redact(f"{name}: {type(e).__name__}: {e}", [cfg.sec_user_agent, cfg.tiingo_token]))
                continue
            holds += sum(1 for f in found if f.severity == "hold")
            warns += sum(1 for f in found if f.severity == "warn")
        finished = (now + timedelta(seconds=time.monotonic() - t0)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ran = len(names) - len(errors)
        # Only a run of every check, none of which failed, has covered the derive: that is what stamps
        # valuation_latest.checked_at. A partial or failed run is recorded with no derive.
        covered = st.check_derive_run_id() if set(names) == set(CHECKS) and not errors else None
        st.check_log_run(run_id, started_at=stamp, finished_at=finished, derive_run_id=covered,
                         checks_run=ran, holds=holds, warns=warns, error="; ".join(errors) or None)
        return CheckReport(run_id=run_id, holds=holds, warns=warns, errors=errors, checks_run=ran,
                           open_holds=st.check_open_count("hold"))
    finally:
        if own:
            st.close()


from . import offline, filings, outside as outside_mod, lines, engine, split  # noqa: E402,F401  (register the checks in CHECKS; last, because they import from here)

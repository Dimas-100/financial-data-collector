"""Figures read from a company's own reports, where SEC's company-facts API has none.

`companyfacts` leaves four kinds of company unmeasured: one that states its share counts per share class (it drops
every fact with a dimension), one that files its quarters as 6-K attachments with no XBRL, one that reports under
IFRS, and one that tagged a statement line with a concept of its own (it leaves out every company extension). Each company here (`REPORTERS`, by CIK) names the filings that hold what is missing and the function that reads
them; what is read goes to `report_facts` as taxonomy `report`, concept = our own line item, in the filing's own
currency, and `concept_map.csv` maps it like any other fact. A filing never changes, so each is read once, ever,
until `READER` goes up.

A reader takes nothing on trust: a figure it cannot find is left out, never guessed, and a filing whose headline
figures are missing gives a problem line and no rows at all (a half-read quarter would give a wrong twelve months).
The readers are pure: text in, figures out."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

from ..connections.redact import redact
from ..http import Fetch
from ..models import Fact
from ..store import Store
from .filings import (DOCUMENT_URL, INDEX_URL, PAGE_URL, SUBMISSIONS_URL, _html_headers, _IndexRows, _json_headers,
                      _oldest, _page_names, exhibit_of, file_name)

READER = 1                      # raise it when a reader changes: every filing is then read again
PAUSE_SECONDS = 1.0             # between requests to SEC
HISTORY_DAYS = 7 * 366          # filings this far back: five years of history, and the twelve months its first day needs
TAXONOMY = "report"
QUARTER_OF_MONTH = {3: "Q1", 4: "Q1", 6: "Q2", 7: "Q2", 9: "Q3", 10: "Q3", 12: "FY"}


class NotRead(Exception):
    """A filing that should hold figures and did not give them. The message says which."""


@dataclass(frozen=True)
class Filing:
    """One row of SEC's filings list, as much of it as a reader needs."""
    form: str
    accession: str
    filed: str
    report_date: str            # the period end SEC lists, '' when none
    document: str
    description: str


@dataclass(frozen=True)
class Figure:
    """One figure as a filing states it. `start` is '' for a figure at a moment (a balance), and for a share count: the
    average a statement divides by is kept as the count at its period's end, since no quarter's average can be worked
    out of a year to date's. `fp` is the fiscal period when the reader knows it (`FY`: a year of a company whose year
    is not the calendar's); '' leaves it to the month the period ends in (`facts_of`)."""
    item: str
    unit: str
    start: str
    end: str
    value: float
    fp: str = ""


@dataclass(frozen=True)
class Reporter:
    """A company read from its own reports. `wanted` picks its filings; `exhibit` is the name of the attachment to read
    (None: the filing's own document), or with `exhibit_99` the attachment the filing's index page types EX-99.1 (else
    its first EX-99), whatever it is named; a filing with no such attachment is another kind of filing, read as giving
    nothing. `read` takes the document's text and its filing and gives figures, or raises NotRead, or gives none when
    the filing is simply of another kind."""
    read: Callable[[str, Filing], list[Figure]]
    wanted: Callable[[Filing], bool]
    exhibit: re.Pattern | None = None
    exhibit_99: bool = False


# ---- a document's text ---------------------------------------------------------------------------------------

class _Rows(HTMLParser):
    """A document as rows of cell texts: a table row is its non-empty cells, anything else a row of one text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._text: list[str] = []
        self._cells: list[str] | None = None

    def _take(self) -> str:
        text = " ".join("".join(self._text).replace("\u200b", "").split())
        self._text = []
        return text

    def end(self) -> None:
        text = self._take()
        if self._cells is not None:
            if text:
                self._cells.append(text)
            if self._cells:
                self.rows.append(self._cells)
            self._cells = None
        elif text:
            self.rows.append([text])

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.end()
            self._cells = []
        elif tag in ("td", "th"):
            if self._cells is None:
                self._cells = []
            text = self._take()
            if text:
                self._cells.append(text)
        elif tag in ("p", "div", "br") and self._cells is None:
            self.end()

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cells is not None:
            text = self._take()
            if text:
                self._cells.append(text)
        elif tag == "tr" or (tag in ("p", "div") and self._cells is None):
            self.end()

    def handle_data(self, data):
        self._text.append(data)


def rows_of(html: str) -> list[list[str]]:
    parser = _Rows()
    parser.feed(html)
    parser.close()
    parser.end()
    return parser.rows


_NUMBER = re.compile(r"[-−]?\$?\(?[-−]?\$?(\d[\d,]*(?:\.\d+)?)\)?")
_NIL = ("-", "–", "—")


def number(text: str) -> float | None:
    """A figure as a statement prints it: `1,234`, `(56)`, `$(1.10)`, a dash for nothing. None when it is not one."""
    t = text.strip()
    if t in _NIL:
        return 0.0
    m = _NUMBER.fullmatch(t)
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    return -value if "(" in t or t.startswith(("-", "−")) or "$-" in t else value


def _day_after(iso: str) -> str:
    return (date.fromisoformat(iso) + timedelta(days=1)).isoformat()


# ---- share counts stated per class (Berkshire Hathaway) --------------------------------------------------------

_COVER = re.compile(r"<ix:nonFraction\b([^>]*)>(.*?)</ix:nonFraction>", re.S | re.I)
_CONTEXT = re.compile(r"<xbrli:context\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</xbrli:context>", re.S | re.I)
_MEMBER = re.compile(r"<xbrldi:explicitMember\b[^>]*dimension=\"([^\"]+)\"[^>]*>\s*([^<\s]+)\s*<", re.I)
_CLASS_AXIS = "us-gaap:StatementClassOfStockAxis"


def class_shares(html: str, per_class: dict[str, float]) -> float | None:
    """The shares outstanding on a filing's cover page, every class counted in one class's shares (`per_class`: how
    many of that class one share of each is worth). None unless every class is there exactly once."""
    contexts = {}
    for cid, body in _CONTEXT.findall(html):
        members = _MEMBER.findall(body)
        if len(members) == 1 and members[0][0] == _CLASS_AXIS:
            contexts[cid] = members[0][1]
    found: dict[str, float] = {}
    for attrs, body in _COVER.findall(html):
        a = dict(re.findall(r"([\w:-]+)=\"([^\"]*)\"", attrs))
        member = contexts.get(a.get("contextRef", ""))
        if a.get("name") != "dei:EntityCommonStockSharesOutstanding" or member not in per_class:
            continue
        value = number(re.sub(r"<[^>]+>", "", body))
        if value is None or value <= 0 or found.get(member, value) != value:
            return None
        found[member] = value
    if set(found) != set(per_class):
        return None
    return sum(value * per_class[member] for member, value in found.items())


def _berkshire(html: str, filing: Filing) -> list[Figure]:
    """Class B equivalents: a Class A share is worth 1,500 Class B (Berkshire's own "equivalent Class B" basis)."""
    shares = class_shares(html, {"us-gaap:CommonClassAMember": 1500.0, "us-gaap:CommonClassBMember": 1.0})
    if shares is None:
        raise NotRead("no share count for each class on its cover page")
    return [Figure("shares_outstanding", "shares", "", filing.report_date, shares)]


# ---- AstraZeneca: results announcements under IFRS, in 6-Ks -----------------------------------------------------

_AZ_TITLE = re.compile(r"condensed consolidated statement of (comprehensive income|financial position|cash flows)", re.I)
_AZ_TABLE = re.compile(r"^Table \d+", re.I)
_AZ_PERIOD = re.compile(r"^For the (quarter|three months|half[- ]year|six months|nine months|year|twelve months) ended "
                        r"(\d{1,2}) ([A-Z][a-z]+)", re.I)
_AZ_MONTHS = {"quarter": 3, "three months": 3, "half-year": 6, "half year": 6, "six months": 6, "nine months": 9,
              "year": 12, "twelve months": 12}
_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"), 1)}
_AZ_SHORT = re.compile(r"^(Q[1-4]|H1|9M|FY) (20\d\d)\b")
_AZ_SHORT_MONTHS = {"Q1": (3, 3), "Q2": (3, 6), "Q3": (3, 9), "Q4": (3, 12), "H1": (6, 6), "9M": (9, 9), "FY": (12, 12)}
_NOTE = r"(?:\[\d+\]|\d+)?"     # a footnote mark after a label
_AZ_LINES = {
    "comprehensive income": (
        ("revenue", re.compile(rf"Total Revenue{_NOTE}", re.I), 1e6),
        ("operating_income", re.compile(r"Operating (?:profit|\(?loss\)?)(?:/\(?(?:loss|profit)\)?)?", re.I), 1e6),
        ("net_income", re.compile(r"Owners of the Parent", re.I), 1e6),
        ("shares_diluted", re.compile(r"Diluted weighted average number of Ordinary Shares.*", re.I), 1e6),
    ),
    "cash flows": (
        ("ocf", re.compile(r"Net cash (?:inflow|outflow|\(outflow\)|inflow/\(outflow\)) from operating activities", re.I), 1e6),
        ("capex", re.compile(r"Purchase of property, plant and equipment", re.I), -1e6),
        ("depreciation_amortization", re.compile(r"Depreciation, amortisation and impairment", re.I), 1e6),
    ),
    "financial position": (
        ("cash", re.compile(r"Cash and cash equivalents", re.I), 1e6),
        ("stockholders_equity", re.compile(r"(?:Equity )?Capital and reserves attributable to equity holders of the (?:Parent|Company)", re.I), 1e6),
    ),
}
_AZ_DEBT = re.compile(r"Interest-bearing loans and borrowings", re.I)
_AZ_NEEDED = {"revenue", "operating_income", "net_income", "shares_diluted", "ocf", "capex"}


def _az_period(words: str) -> tuple[str, str] | None:
    """(start, end) of the first column of a statement, from the words above its figures (`For the nine months ended
    30 September 2026 $m ...`, with the year sometimes on a row of its own, or `Q1 2025 $m ...`); None while they do
    not say."""
    short = _AZ_SHORT.match(words)
    if short:
        months, last = _AZ_SHORT_MONTHS[short.group(1)]
        year = int(short.group(2))
        end = date(year + last // 12, last % 12 + 1, 1) - timedelta(days=1)
    else:
        m = _AZ_PERIOD.match(words)
        year = re.search(r"\b20\d\d\b", words)
        month = _MONTHS.get(m.group(3).lower()) if m else None
        if not m or not year or not month:
            return None
        months, end = _AZ_MONTHS[m.group(1).lower().replace("half year", "half-year")], date(int(year.group()), month, int(m.group(2)))
    first = end.month - months + 1
    return (date(end.year, first, 1).isoformat(), end.isoformat()) if first >= 1 else None


def _astrazeneca(html: str, filing: Filing) -> list[Figure]:
    """The condensed statements of a results announcement: income (the quarter and the year to date), cash flow (the
    year to date) and the balance sheet. A 6-K with none of them is some other news, and gives nothing."""
    out: dict[tuple[str, str, str], Figure] = {}
    section: str | None = None
    period: tuple[str, str] | None = None
    heading = ""                # the words above a statement's figures, until they say its period
    ends: set[str] = set()
    balance: dict[str, float] = {}
    debts: list[float] = []
    for row in rows_of(html):
        label = row[0]
        title = _AZ_TITLE.search(label) if len(row) == 1 and len(label) < 200 else None
        if title:
            section, period, heading = title.group(1).lower(), None, ""
            continue
        if len(row) == 1 and _AZ_TABLE.match(label):
            section = None
            continue
        if section is None:
            continue
        if section != "financial position" and period is None:
            words = " ".join(row)
            if _AZ_PERIOD.match(words) or _AZ_SHORT.match(words):
                heading = words
            elif heading:
                heading += " " + words
            period = _az_period(heading) if heading else None
            if period:
                ends.add(period[1])
            continue
        value = next((v for v in map(number, row[1:]) if v is not None), None)
        if value is None:
            continue
        if section == "financial position" and _AZ_DEBT.fullmatch(label):
            debts.append(abs(value))        # current, then non-current
            continue
        for item, pattern, scale in _AZ_LINES[section]:
            if not pattern.fullmatch(label):
                continue
            if section == "financial position":
                balance.setdefault(item, value * scale)
            else:
                out.setdefault((item, *period), Figure(item, "USD", *period, value * scale))
            break
    if not out:
        return []
    if len(ends) != 1:
        raise NotRead(f"statements for more than one period end ({', '.join(sorted(ends))})")
    missing = _AZ_NEEDED - {item for item, _, _ in out}
    if missing:
        raise NotRead(f"no {', '.join(sorted(missing))} in its statements")
    end = ends.pop()
    figures = [f for f in out.values() if f.item != "shares_diluted"]
    newest = max((f for f in out.values() if f.item == "shares_diluted"), key=lambda f: f.start)   # the quarter's, if given
    figures.append(Figure("shares_diluted", "shares", "", end, newest.value))
    figures += [Figure(item, "USD", "", end, value) for item, value in balance.items()]
    if len(debts) >= 2:
        figures.append(Figure("long_term_debt", "USD", "", end, debts[1] * 1e6))
    return figures


# ---- ASML: quarterly US GAAP statements in euros, a 6-K attachment -----------------------------------------------

_N = r"(?:\(?[-−]?\d[\d,]*(?:\.\d+)?\)?|—|–|-)"
_ASML_YEARS = re.compile(r"\(unaudited[^)]*\)\s*((?:20\d\d\s+){2,4})(?=\D)", re.I)
_ASML_FLOWS = (
    ("revenue", r"Total net sales", 1e6),
    ("operating_income", r"Income from operations", 1e6),
    ("net_income", r"Net income", 1e6),
    ("ocf", r"Net cash provided by (?:\(used in\) )?operating activities", 1e6),
    ("capex", r"Purchase of property, plant and equipment", -1e6),
    ("depreciation_amortization", r"Depreciation and amortization", 1e6),
)
_ASML_BALANCES = (
    ("cash", r"Cash and cash equivalents", 1e6),
    ("short_term_investments", r"Short-term investments", 1e6),
    ("long_term_debt", r"Long-term debt", 1e6),
    ("stockholders_equity", r"Total shareholders[’'] equity", 1e6),
)
_ASML_NEEDED = {"revenue", "operating_income", "net_income", "ocf", "capex", "shares_diluted", "cash"}


def _numbers(text: str, label: str, n: int) -> list[float] | None:
    """The `n` figures after the first `label` that has exactly `n` of them in a row."""
    m = re.search(rf"{label}\s+({_N}(?:\s+{_N}){{{n - 1}}})(?!\s*[\d%])", text)
    return [number(x) for x in re.findall(_N, m.group(1))] if m else None


def _asml(html: str, filing: Filing) -> list[Figure]:
    """Its summary statements: each flow for the quarter and for the year to date (one pair of columns each, last
    year's first; the first quarter has the one pair), and the balance sheet (last year end's column first)."""
    text = " ".join(" ".join(row) for row in rows_of(html))
    years = _ASML_YEARS.search(text)
    columns = len(years.group(1).split()) if years else 0
    end = filing.report_date
    if columns not in (2, 4) or not end or years.group(1).split()[-1] != end[:4]:
        raise NotRead("no statement columns for its period")
    quarter = date.fromisoformat(end)
    # The quarter began 13 weeks back, on the Monday after the last one's Sunday; the first one on 1 January, and the
    # fourth ends on 31 December whatever the weekday.
    year_start = f"{quarter.year}-01-01"
    starts = {1: year_start} if columns == 2 else {1: _quarter_start(quarter), 3: year_start}
    out: list[Figure] = []
    for item, label, scale in _ASML_FLOWS:
        got = _numbers(text, label, columns)
        if got:
            out += [Figure(item, "EUR", start, end, got[i] * scale) for i, start in starts.items()]
    shares = re.search(rf"Basic\s+{_N}(?:\s+{_N}){{{columns - 1}}}\s+Diluted\s+({_N}(?:\s+{_N}){{{columns - 1}}})",
                       text[text.find("Weighted average number"):] if "Weighted average number" in text else "")
    if shares:
        got = [number(x) for x in re.findall(_N, shares.group(1))]
        out.append(Figure("shares_diluted", "shares", "", end, got[1] * 1e6))
    for item, label, scale in _ASML_BALANCES:
        got = _numbers(text, label, 2)
        if got:
            out.append(Figure(item, "EUR", "", end, got[1] * scale))
    missing = _ASML_NEEDED - {f.item for f in out}
    if missing:
        raise NotRead(f"no {', '.join(sorted(missing))} in its statements")
    return out


def _quarter_start(end: date) -> str:
    """The first day of a quarter ending on `end`: 13 weeks, or from the last Sunday of September (or the first days
    of October) when it runs to the year end."""
    if (end.month, end.day) == (12, 31):
        october = date(end.year, 10, 4)
        sunday = october - timedelta(days=(october.weekday() + 1) % 7)
        return _day_after(sunday.isoformat())
    return (end - timedelta(days=90)).isoformat()


# ---- NVIDIA: the annual capex line of its 10-Ks, tagged with a concept of its own --------------------------------

_NV_TITLE = re.compile(r"consolidated statements of cash flows", re.I)
_NV_HEAD_END = re.compile(r"cash flows from operating activities", re.I)
_NV_CAPEX = re.compile(r"Purchases (?:related to|of) property and equipment and intangible assets", re.I)
_NV_DAY = re.compile(r"\b(Jan(?:uary)?|Feb(?:ruary)?)\.?\s+(\d{1,2})(?!\d),?", re.I)
_NV_YEAR = re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)")
_NV_HEAD_ROWS = 12              # rows a statement's heading may take between its title and its first line


def _last_sunday_of_january(year: int) -> date:
    last = date(year, 1, 31)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def year_ending_in_january(end: date) -> str | None:
    """The first day of a 52/53-week fiscal year that ends on `end`, the last Sunday of January: the day after the
    last Sunday of the January before. None when `end` is no such Sunday (the year is not one of these)."""
    if end != _last_sunday_of_january(end.year):
        return None
    return _day_after(_last_sunday_of_january(end.year - 1).isoformat())


def _nv_columns(heading: str) -> list[date | None]:
    """The year ends of a statement's columns, from the words above its figures, newest first: `Jan 29, 2023 Jan 30,
    2022 ...`, or the days and years apart (`January 30, January 31, ... 2022 2021 ...`). A column whose words make no
    date is None. The days are counted first: a year among them is read by its place, n-th day with n-th year."""
    days = [(m.group(1), int(m.group(2))) for m in _NV_DAY.finditer(heading)]
    years = [int(y) for y in _NV_YEAR.findall(_NV_DAY.sub(" ", heading))]
    if len(days) != len(years):
        return []
    out: list[date | None] = []
    for (month, day), year in zip(days, years):
        try:
            out.append(date(year, 1 if month.lower().startswith("jan") else 2, day))
        except ValueError:
            out.append(None)
    return out


def _nvidia(html: str, filing: Filing) -> list[Figure]:
    """The capex line of a 10-K's statement of cash flows, money paid as a positive figure, for each of its years whose
    column is dated by a last Sunday of January. The statement is the one above the line: a mention in the table of
    contents is passed over. Nothing but capex: SEC's company facts carry its other lines."""
    rows = rows_of(html)
    at = next((i for i, row in enumerate(rows) if _NV_CAPEX.fullmatch(row[0])), None)
    if at is None:
        raise NotRead("no capex line in its statement of cash flows")
    values = [v for v in map(number, rows[at][1:]) if v is not None]
    title = next((i for i in range(at - 1, -1, -1) if len(rows[i]) == 1 and _NV_TITLE.fullmatch(rows[i][0])), None)
    head = next((i for i in range(title + 1, min(at, title + 1 + _NV_HEAD_ROWS))
                 if _NV_HEAD_END.match(rows[i][0])), None) if title is not None else None
    columns = _nv_columns(" ".join(" ".join(row) for row in rows[title + 1:head])) if head is not None else []
    if not values or len(columns) != len(values):
        raise NotRead("its statement of cash flows has no columns that match the capex line's figures")
    out = []
    for end, value in zip(columns, values):
        start = year_ending_in_january(end) if end else None
        if start:
            out.append(Figure("capex", "USD", start, end.isoformat(), -value * 1e6, fp="FY"))
    if not out:
        raise NotRead("no column of its statement of cash flows could be dated")
    return out


# ---- TSMC: reviewed statements under Taiwan-IFRSs, in thousands of NT dollars, a 6-K attachment -------------------

_TW_TITLES = {"CONSOLIDATED BALANCE SHEETS": "balance", "CONSOLIDATED STATEMENTS OF COMPREHENSIVE INCOME": "income",
              "CONSOLIDATED STATEMENTS OF CASH FLOWS": "cash flows"}
_TW_TITLE = re.compile(r"(%s)\s*(\(.*\))?" % "|".join(_TW_TITLES))  # the unit may share the title's cell
_TW_OTHER = re.compile(r"CONSOLIDATED STATEMENTS OF CHANGES IN EQUITY|NOTES TO CONSOLIDATED FINANCIAL STATEMENTS")
_TW_THOUSANDS = re.compile(r"\(In Thousands of New Taiwan Dollars", re.I)
_TW_DATE = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+"
                      r"(\d{1,2})(?:,?\s+((?:19|20)\d\d))?", re.I)
_TW_YEAR = re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)")
_TW_MONTHS = re.compile(r"\b(Three|Six|Nine|Twelve) Months Ended\b", re.I)
_TW_NOTES = r"(?:\s*\(Notes?\b[^)]*\))?"
_TW_INCOME = (
    ("revenue", re.compile(rf"NET REVENUE{_TW_NOTES}")),
    ("cost_of_revenue", re.compile(rf"COST OF REVENUE{_TW_NOTES}")),
    ("gross_profit", re.compile(rf"GROSS PROFIT{_TW_NOTES}")),
    ("operating_income", re.compile(rf"INCOME FROM OPERATIONS{_TW_NOTES}")),
    ("pretax_income", re.compile(rf"INCOME BEFORE INCOME TAX{_TW_NOTES}")),
    ("income_tax", re.compile(rf"INCOME TAX EXPENSE{_TW_NOTES}")),
)
_TW_ATTRIBUTABLE = re.compile(r"NET INCOME (?:\(LOSS\) )?ATTRIBUTABLE TO:?")
_TW_PARENT = re.compile(r"Shareholders of the parent", re.I)
_TW_OCF = re.compile(r"Net cash (?:generated|provided) (?:by|from|in) operating activities", re.I)
_TW_ACQUISITIONS = re.compile(r"Acquisitions of:?", re.I)
_TW_PPE = re.compile(rf"Property, plant and equipment{_TW_NOTES}", re.I)
_TW_DEPRECIATION = re.compile(r"(?:Depreciation|Amortization) expense", re.I)
_TW_BALANCES = (
    ("cash", re.compile(rf"Cash and cash equivalents{_TW_NOTES}", re.I)),
    ("total_assets", re.compile(r"TOTAL")),
    ("total_liabilities", re.compile(r"Total liabilities", re.I)),
    ("stockholders_equity", re.compile(r"Equity attributable to shareholders of the parent", re.I)),
)
_TW_DEBT = re.compile(rf"(?:Bonds payable|Long-term bank loans){_TW_NOTES}", re.I)   # non-current: the current part
                                                                                     # is a line of its own
_TW_EPS_NOTE = re.compile(r"\d+\.\s*EARNINGS PER SHARE")
_TW_DILUTED = re.compile(r"Weighted average number of common shares used in the computation of diluted EPS.*", re.I)
_TW_BASIC_DILUTED = re.compile(r"Basic/Diluted EPS", re.I)
_TW_AVAILABLE = re.compile(r"Net income available to common shareholders of the parent", re.I)
_TW_NEEDED = {"revenue", "operating_income", "net_income", "ocf", "capex", "shares_diluted", "cash"}
_TW_UNIT = 1000.0               # every figure is in thousands, shares too


def _tw_end(heading: str) -> date | None:
    """The day of a balance sheet's first column, from the words above its figures: `September 30, 2026 December 31,
    2025 ...`, or the day and the years on rows of their own (`December 31 2019 2018`)."""
    m = _TW_DATE.search(heading)
    if not m:
        return None
    year = m.group(3) or next(iter(_TW_YEAR.findall(heading[m.end():])), None)
    try:
        return date(int(year), _MONTHS[m.group(1).lower()], int(m.group(2))) if year else None
    except ValueError:
        return None


def _amounts(row: list[str]) -> list[float]:
    """The figures of a row after its label, a `$` or a lone `)` of a figure split across two cells left out."""
    return [v for v in map(number, row[1:]) if v is not None]


def _tsmc(html: str, filing: Filing) -> list[Figure]:
    """The consolidated statements of a quarter's or a year's report: its balance sheet (the period end, first column),
    its statement of comprehensive income (the quarter and the year to date, or the year; every amount followed by its
    percent of revenue), its statement of cash flows (the year to date, or the year) and the diluted share count of its
    earnings-per-share note. An attachment with none of them is some other news, and gives nothing."""
    section: str | None = None
    heading = ""                    # the words above a statement's figures
    started = False                 # the statement's figures have begun
    titled = False
    end: date | None = None
    months: dict[str, list[int]] = {}       # per statement, the months its columns run (3, 9: the quarter, then ytd)
    flows: dict[str, list[float]] = {}      # income lines: the amounts, percents left out
    cash_flows: dict[str, float] = {}
    balance: dict[str, float] = {}
    debt: list[float] = []
    acquisitions = parent_next = False
    shares: float | None = None
    eps_note = basic_diluted = False
    for row in rows_of(html):
        label = row[0]
        title = _TW_TITLE.fullmatch(label) if len(row) == 1 else None
        if title:
            section, heading, started, titled = _TW_TITLES[title.group(1)], title.group(2) or "", False, True
            continue
        if len(row) == 1 and _TW_OTHER.fullmatch(label):
            section = None
            continue
        if _TW_EPS_NOTE.fullmatch(" ".join(row)):
            section, eps_note = None, True
            continue
        if eps_note and shares is None:
            if _TW_DILUTED.fullmatch(label) and _amounts(row):
                shares = _amounts(row)[0] * _TW_UNIT
            elif _TW_BASIC_DILUTED.fullmatch(label):
                basic_diluted = True
            elif basic_diluted and _TW_AVAILABLE.fullmatch(label) and len(_amounts(row)) >= 2:
                shares = _amounts(row)[1] * _TW_UNIT       # net income, shares, earnings a share: one count for both
            continue
        if section is None:
            continue
        values = _amounts(row)
        if not values:              # a heading, or a line that only names the ones below it (on any page)
            if section == "cash flows" and _TW_ACQUISITIONS.fullmatch(label):
                acquisitions = True
            if section == "income" and _TW_ATTRIBUTABLE.fullmatch(label):
                parent_next = True
            if not started:
                heading += " " + " ".join(row)
            continue
        if not started:
            if _TW_YEAR.fullmatch(label):       # the columns' years
                heading += " " + " ".join(row)
                continue
            started = True
            if not _TW_THOUSANDS.search(heading):
                raise NotRead(f"its {section} statement is not in thousands of NT dollars")
            months[section] = [{"three": 3, "six": 6, "nine": 9, "twelve": 12}[m.lower()]
                               for m in _TW_MONTHS.findall(heading)] or [12]
            if section == "balance" and end is None:
                end = _tw_end(heading)
        if section == "income":
            amounts = values[0::2]          # each amount is followed by its percent of revenue
            if parent_next and _TW_PARENT.fullmatch(label):
                flows.setdefault("net_income", amounts)
                parent_next = False
            for item, pattern in _TW_INCOME:
                if pattern.fullmatch(label):
                    flows.setdefault(item, amounts)
        elif section == "cash flows":
            if _TW_OCF.fullmatch(label):
                cash_flows.setdefault("ocf", values[0])
            elif acquisitions and _TW_PPE.fullmatch(label):
                cash_flows.setdefault("capex", -values[0])
                acquisitions = False
            elif _TW_DEPRECIATION.fullmatch(label):
                cash_flows["depreciation_amortization"] = cash_flows.get("depreciation_amortization", 0.0) + values[0]
        else:
            if _TW_DEBT.fullmatch(label):
                debt.append(values[0])
            for item, pattern in _TW_BALANCES:
                if pattern.fullmatch(label):
                    balance.setdefault(item, values[0])
    if not titled:
        return []
    if end is None:
        raise NotRead("no period end on its balance sheet")
    iso = end.isoformat()
    year_start = date(end.year, 1, 1).isoformat()
    for section, runs in months.items():
        ytd = max(runs)
        if section != "balance" and ytd != end.month:
            raise NotRead(f"its {section} statement runs {ytd} months, its balance sheet ends in month {end.month}")
    out: list[Figure] = []
    quarter_start = date(end.year, end.month - 2, 1).isoformat() if end.month >= 3 else None
    income = months.get("income", [])
    for item, amounts in flows.items():
        if income[:1] == [3] and quarter_start and amounts:
            out.append(Figure(item, "TWD", quarter_start, iso, amounts[0] * _TW_UNIT))
            if len(income) > 1 and len(amounts) > 2:
                out.append(Figure(item, "TWD", year_start, iso, amounts[2] * _TW_UNIT))
        elif amounts:
            out.append(Figure(item, "TWD", year_start, iso, amounts[0] * _TW_UNIT))
    out += [Figure(item, "TWD", year_start, iso, value * _TW_UNIT) for item, value in cash_flows.items()]
    out += [Figure(item, "TWD", "", iso, value * _TW_UNIT) for item, value in balance.items()]
    if debt:
        out.append(Figure("long_term_debt", "TWD", "", iso, sum(debt) * _TW_UNIT))
    if shares:
        out.append(Figure("shares_diluted", "shares", "", iso, shares))
    missing = _TW_NEEDED - {f.item for f in out}
    if missing:
        raise NotRead(f"no {', '.join(sorted(missing))} in its statements")
    return out


# ---- who is read ------------------------------------------------------------------------------------------------

_RESULTS = re.compile(r"\b(?:1st|first|3rd|third|9m|ytd|year[- ]to[- ]date|full[- ]year|final|half)\b.*\bresults\b", re.I)
_AZ_HALF = re.compile(r"[a-z]+-\d{8}x6ka?\.htm", re.I)
# TSMC's reviewed statements: `tsm-fsx<date>x6k.htm` since May 2023; before that every 6-K was `tsm-6k_<date>.htm`, and
# the statements came in February (the year), May, August and November (the quarters). Those months' other 6-Ks (the
# monthly revenue, board meetings) have no statements in their EX-99.1, or no EX-99.1 at all, and give nothing.
_TW_STATEMENTS = re.compile(r"tsm-fsx\d{8}x6k\.htm", re.I)
_TW_OLDER = re.compile(r"tsm-6k_\d{8}\.htm", re.I)


def _tsmc_wanted(f: Filing) -> bool:
    return f.form == "6-K" and bool(_TW_STATEMENTS.fullmatch(f.document)
                                    or (_TW_OLDER.fullmatch(f.document) and f.filed[5:7] in ("02", "05", "08", "11")))


REPORTERS: dict[str, Reporter] = {
    "0001067983": Reporter(_berkshire, lambda f: f.form in ("10-K", "10-Q")),
    "0000901832": Reporter(
        _astrazeneca,
        lambda f: f.form in ("6-K", "6-K/A") and bool(_RESULTS.search(f.description) or _AZ_HALF.fullmatch(f.document))),
    "0000937966": Reporter(_asml, lambda f: f.form == "6-K" and f.document in ("form6-kquarterlyfilings.htm", "form6k.htm"),
                           exhibit=re.compile(r"financial_?statements.*\.htm", re.I)),
    "0001045810": Reporter(_nvidia, lambda f: f.form == "10-K"),
    "0001046179": Reporter(_tsmc, _tsmc_wanted, exhibit_99=True),
}


# ---- the run ----------------------------------------------------------------------------------------------------

@dataclass
class ReportsResult:
    listed: int = 0             # companies SEC gave a filings list for
    read: int = 0               # filings read this run
    facts: int = 0              # figures written
    problems: list[str] = None  # type: ignore[assignment]


def _filings(answer: dict | list[dict], since: str) -> list[Filing]:
    """The filings filed on or after `since`, oldest first: of SEC's answer's `recent` block, or of a list of blocks
    (`recent`, then the older pages)."""
    blocks = answer if isinstance(answer, list) else [answer["filings"]["recent"]]
    out: dict[str, Filing] = {}
    for block in blocks:
        n = len(block["accessionNumber"])
        blank = [""] * n
        rows = zip(block["form"], block["accessionNumber"], block["filingDate"], block.get("reportDate") or blank,
                   block["primaryDocument"], block.get("primaryDocDescription") or blank)
        for r in rows:
            if r[2] >= since:
                f = Filing(*(x or "" for x in r))
                out.setdefault(f.accession, f)
    return sorted(out.values(), key=lambda f: (f.filed, f.accession))


def facts_of(figures: list[Figure], filing: Filing) -> list[Fact]:
    """The figures as facts. `fp` is the figure's own when its reader gave one, else the quarter the period ends in
    (those companies' years are the calendar's), which is what the shaper asks of a fact that belongs to a statement;
    `fy` is the year the period ends in."""
    out = []
    for g in figures:
        end = date.fromisoformat(g.end)
        fp = g.fp or QUARTER_OF_MONTH.get(end.month)
        if fp:
            out.append(Fact(TAXONOMY, g.item, g.unit, g.start, g.end, g.value, end.year, fp, filing.form, filing.filed,
                            filing.accession))
    return out


def collect_reports(store: Store, names: list[tuple[str, str]], folder: Path | None, *, fetch: Fetch,
                    sleep: Callable[[float], None], user_agent: str, today: date, now: datetime) -> ReportsResult:
    """Read the filings not yet read of each (symbol, cik) of `names` whose CIK is in REPORTERS. A document the filings
    step has already saved in `folder` is read from there. One filing's or company's failure is a line in `problems`:
    an answer SEC did not give is asked for again next run; a document with nothing in it to read is noted and left."""
    result = ReportsResult(problems=[])
    since = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    asked = 0

    def get(url: str, headers: dict) -> bytes:
        nonlocal asked
        if asked:
            sleep(PAUSE_SECONDS)
        asked += 1
        return fetch(url, headers)

    def document(cik: str, f: Filing, name: str) -> str:
        saved = folder / file_name(cik, f.accession, name) if folder is not None else None
        if saved is not None and saved.is_file():
            body = saved.read_bytes()
        else:
            body = get(DOCUMENT_URL.format(cik=int(cik), accession=f.accession.replace("-", ""), document=name),
                       _html_headers(user_agent))
        return body.decode("utf-8", errors="replace")

    def exhibit(cik: str, f: Filing, reporter: Reporter) -> str | None:
        """The attachment's name; None for a filing with no EX-99 of a reporter that reads it (another kind of filing)."""
        index = get(INDEX_URL.format(cik=int(cik), nodash=f.accession.replace("-", ""), accession=f.accession),
                    _html_headers(user_agent)).decode("utf-8", errors="replace")
        if reporter.exhibit_99:
            return exhibit_of(index)
        page = _IndexRows()
        page.feed(index)
        page.close()
        name = next((link for _, link in page.rows if link and reporter.exhibit.fullmatch(link)), None)
        if name is None:
            raise NotRead("no such attachment")
        return name

    done: set[str] = set()
    for symbol, cik in names:
        reporter = REPORTERS.get(cik)
        if reporter is None or cik in done:
            continue
        done.add(cik)
        try:
            answer = json.loads(get(SUBMISSIONS_URL.format(cik=cik), _json_headers(user_agent)))
            blocks = [answer["filings"]["recent"]]
            older = _page_names(answer["filings"].get("files"))
            listed = _filings(blocks, since)
        except Exception as e:      # one company's list must not stop the others
            result.problems.append(redact(f"{symbol} filings list: {type(e).__name__}: {e}", [user_agent]))
            continue
        # `recent` holds only the newest ~1,000 filings: a company that files often (its officers' Form 4s) has its
        # older reports on pages of their own, read newest first until one reaches back to the window's first day. A
        # page SEC did not give leaves its reports for the next run, which asks again (nothing of them is recorded).
        reach = _oldest(blocks[-1])
        for page in older:
            if reach is None or reach.isoformat() <= since:
                break
            try:
                block = json.loads(get(PAGE_URL.format(name=page), _json_headers(user_agent)))
                reach = _oldest(block)
                listed = _filings(blocks + [block], since)
                blocks.append(block)
            except Exception as e:
                result.problems.append(redact(f"{symbol} older filings list {page}: {type(e).__name__}: {e}", [user_agent]))
                break
        result.listed += 1
        have = store.reports_read(cik, READER)
        for f in listed:
            if f.accession in have or not reporter.wanted(f):
                continue
            name, problem, facts = f.document, None, []
            try:
                if reporter.exhibit is not None or reporter.exhibit_99:
                    name = exhibit(cik, f, reporter)
                if name is not None:
                    facts = facts_of(reporter.read(document(cik, f, name), f), f)
                else:
                    name = f.document
            except NotRead as e:
                problem = str(e)
                result.problems.append(f"{symbol} {f.form} {f.accession}: {problem}")
            except Exception as e:  # SEC did not answer, or the document is nothing like what it was: next run asks again
                result.problems.append(redact(f"{symbol} {f.form} {f.accession}: {type(e).__name__}: {e}", [user_agent]))
                continue
            store.write_report(cik, f.accession, f.form, f.filed, name, facts, problem, READER, now)
            result.read += 1
            result.facts += len(facts)
    return result

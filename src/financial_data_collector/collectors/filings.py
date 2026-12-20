"""SEC filings as filed: for each tracked company, the periodic reports (10-K, 10-Q, 20-F, 40-F and their amendments, and
the 6-Ks that are HTML) its `filings.recent` block lists for the last three years, its earnings releases (the exhibit 99
of each 8-K with item 2.02, the last ~13 months) and its proxies (DEF 14A, the last ~2 years), and each one's document
saved to a folder once. Another app (Claude OS's research room) reads the table and the files; it never talks to SEC itself.

A filing never changes, so a document is downloaded once, ever: a 404 or 410 is noted (`gone`) and not asked again by the
sync, a document over MAX_BYTES is noted (`too_large`) and skipped, and a failure of any other kind is reported and tried
again next run. When SEC stops answering (OUTAGE_AFTER transport failures in a row) the run stops asking. A file is written
under a `.part` name (the process id in it) and renamed, so a reader never sees half of one. SEC refuses anonymous clients and asks for
a pause between requests; the caller supplies the User-Agent (no agent, no run: that is the caller's `ConfigError`)."""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

from ..connections.redact import redact
from ..http import Fetch, HttpError
from ..models import FilingDoc, FilingsResult
from ..store import Store

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
PAGE_URL = "https://data.sec.gov/submissions/{name}"      # an older page `filings.files` names
PAGE_NAME = re.compile(r"CIK\d{10}-submissions-\d{3}\.json")
DOCUMENT_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")      # as SEC writes it
FORMS = frozenset({"10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "20-F/A", "40-F", "40-F/A", "6-K"})
WINDOW_DAYS = 1100                      # filings dated within this many days of today (about three years)
RELEASE_FORMS = frozenset({"8-K", "8-K/A"})     # an earnings release: one whose items include 2.02
RELEASE_ITEM = "2.02"                   # results of operations and financial condition
RELEASE_WINDOW_DAYS = 400               # earnings releases filed within this many days (the last four or five quarters)
PROXY_FORMS = frozenset({"DEF 14A"})    # the proxy statement: who runs the company and how they are paid
PROXY_WINDOW_DAYS = 800                 # proxies filed within this many days (the last two)
INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{nodash}/{accession}-index.htm"
MAX_BYTES = 25_000_000                  # a primary document over this is skipped
OUTAGE_AFTER = 3                        # this many requests in a row that SEC never answered (or answered 5xx): stop the run
PAUSE_SECONDS = 1.0                     # between companies asked of SEC, and between documents downloaded
HTML_SUFFIXES = (".htm", ".html")
GONE_STATUSES = (404, 410)               # SEC no longer has the document
TRACKED_TYPES = ("stock", "foreign_filer")      # the kinds of security that file these reports


def _no_answer(e: Exception) -> bool:
    """SEC didn't answer at all (a transport failure, status 0) or answered with a server error."""
    return isinstance(e, HttpError) and (e.status == 0 or e.status >= 500)


def _json_headers(user_agent: str) -> dict[str, str]:
    return {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate", "Accept": "application/json"}


def _html_headers(user_agent: str) -> dict[str, str]:
    return {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate", "Accept": "text/html,application/xhtml+xml"}


def _column(recent: dict, key: str, i: int):
    values = recent.get(key)
    return values[i] if isinstance(values, list) and i < len(values) else None


def _oldest(block: dict) -> date | None:
    """The oldest filing date a block of parallel arrays holds, or None when it holds none that can be read."""
    days = []
    for d in block.get("filingDate") or []:
        try:
            days.append(date.fromisoformat(d))
        except (TypeError, ValueError):
            continue
    return min(days) if days else None


def _page_names(files) -> list[str]:
    """The older pages `filings.files` names, newest first (by `filingTo` when given, else as listed); a name that
    isn't SEC's own pattern is dropped."""
    entries = [f for f in files or [] if isinstance(f, dict) and isinstance(f.get("name"), str)
               and PAGE_NAME.fullmatch(f["name"])]
    entries.sort(key=lambda f: str(f.get("filingTo") or ""), reverse=True)
    return [f["name"] for f in entries]


def _kind_of(form, items, filed: date, today: date) -> str | None:
    """The kind a listed filing is kept as, or None when it isn't kept: a periodic report (FORMS, within WINDOW_DAYS),
    an earnings release (an 8-K whose items include 2.02, within RELEASE_WINDOW_DAYS) or a proxy (a DEF 14A, within
    PROXY_WINDOW_DAYS)."""
    age = (today - filed).days
    if form in FORMS:
        return "report" if age <= WINDOW_DAYS else None
    if form in RELEASE_FORMS:
        said = [i.strip() for i in items.split(",")] if isinstance(items, str) else []
        return "earnings_release" if RELEASE_ITEM in said and age <= RELEASE_WINDOW_DAYS else None
    if form in PROXY_FORMS:
        return "proxy" if age <= PROXY_WINDOW_DAYS else None
    return None


def listed(symbol: str, cik: str, recent: dict, today: date) -> list[FilingDoc]:
    """The filings of SEC's `filings.recent` block worth keeping, in the order SEC lists them (newest first): a periodic
    report in FORMS filed within WINDOW_DAYS of `today`, an earnings release (an 8-K with item 2.02, RELEASE_WINDOW_DAYS)
    or a proxy (DEF 14A, PROXY_WINDOW_DAYS), whose primary document is HTML (a 6-K that is only a PDF, or exhibits, is
    left out). `recent` holds parallel arrays; a row whose accession, date or document can't be read is skipped.
    `period_end` is `reportDate` when it is a date, else None. An earnings release's `url` is the filing's index page:
    the document kept is the exhibit the index names, found when it is downloaded."""
    out: list[FilingDoc] = []
    for i, form in enumerate(recent.get("form") or []):
        accession = _column(recent, "accessionNumber", i)
        document = _column(recent, "primaryDocument", i)
        if not isinstance(accession, str) or not ACCESSION.fullmatch(accession):
            continue
        if not isinstance(document, str) or not document.lower().endswith(HTML_SUFFIXES):
            continue
        try:
            filed = date.fromisoformat(_column(recent, "filingDate", i))
        except (TypeError, ValueError):
            continue
        kind = _kind_of(form, _column(recent, "items", i), filed, today)
        if kind is None:
            continue
        try:
            period = date.fromisoformat(_column(recent, "reportDate", i)).isoformat()
        except (TypeError, ValueError):
            period = None
        nodash = accession.replace("-", "")
        url = (INDEX_URL.format(cik=int(cik), nodash=nodash, accession=accession) if kind == "earnings_release"
               else DOCUMENT_URL.format(cik=int(cik), accession=nodash, document=document))
        out.append(FilingDoc(symbol, cik, accession, form, period, filed.isoformat(), document, url, kind))
    return out


EXHIBIT_NAME = re.compile(r"[A-Za-z0-9._-]{1,120}")       # an exhibit's file name as an index lists it


class _IndexRows(HTMLParser):
    """The rows of a filing index page's document table: each row's cell texts and the last link's text in it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[list[str], str | None]] = []
        self._cells: list[str] | None = None
        self._cell: list[str] | None = None
        self._link: list[str] | None = None
        self._linked: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._cells, self._linked = [], None
        elif tag in ("td", "th") and self._cells is not None:
            self._cell = []
        elif tag == "a" and self._cell is not None:
            self._link = []

    def handle_endtag(self, tag):
        if tag == "a" and self._link is not None:
            self._linked = "".join(self._link).strip()
            self._link = None
        elif tag in ("td", "th") and self._cell is not None and self._cells is not None:
            self._cells.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr" and self._cells is not None:
            self.rows.append((self._cells, self._linked))
            self._cells = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        if self._link is not None:
            self._link.append(data)


def exhibit_of(index_html: str) -> str | None:
    """The file name of an earnings release's exhibit on its filing index page: the document typed EX-99.1, else the
    first typed EX-99.*, when it is an HTML page with a plain file name. None when there is none (a PDF exhibit, or no
    exhibit 99 at all)."""
    parser = _IndexRows()
    try:
        parser.feed(index_html)
        parser.close()
    except Exception:  # noqa: BLE001 - a page that can't be parsed has no exhibit we can name
        return None
    found: list[tuple[str, str]] = []
    type_col = 3                        # Seq, Description, Document, Type, Size: the layout SEC's index pages use
    for cells, linked in parser.rows:
        heads = [c.lower() for c in cells]
        if "type" in heads and linked is None:
            type_col = heads.index("type")
            continue
        kind = cells[type_col].upper() if len(cells) > type_col else ""
        if not kind.startswith("EX-99") or not linked:
            continue
        if EXHIBIT_NAME.fullmatch(linked) and linked.lower().endswith(HTML_SUFFIXES):
            found.append((kind, linked))
    first = next((name for kind, name in found if kind == "EX-99.1"), None)
    return first or (found[0][1] if found else None)


def file_name(cik: str, accession: str, primary_doc: str) -> str:
    """The name a document is saved under: `<CIK10>-<accession>-<primary document>`, the document part keeping only
    letters, digits, dot, underscore and hyphen (any other character becomes an underscore)."""
    return f"{cik}-{accession}-{re.sub(r'[^A-Za-z0-9._-]', '_', primary_doc)}"


def collect_filings(
    store: Store,
    names: list[tuple[str, str]],
    folder: Path,
    *,
    fetch: Fetch,
    sleep: Callable[[float], None],
    user_agent: str,
    today: date,
    now: datetime,
    max_downloads: int = 250,
) -> FilingsResult:
    """List each (symbol, cik) of `names` from SEC and add the filings the table doesn't hold; then download up to
    `max_downloads` documents still missing, in the store's queue order (each name's newest periodic report first, 6-Ks
    last, so a first run gets every name's latest filings and later runs catch up). Companies sharing a CIK are asked of SEC once, and a filing listed under several symbols
    is downloaded once and recorded on every one of them. One company's or document's failure is a line in `problems`
    and never stops the rest; but OUTAGE_AFTER requests in a row that SEC never answered end the run (one more line)."""
    result = FilingsResult(0, 0, 0, [])
    asked = 0                           # requests made to SEC this run: a pause comes before every one after the first
    silent = 0                          # requests in a row SEC never answered

    def say(what: str, e: Exception) -> None:
        result.problems.append(redact(f"{what}: {e}", [user_agent]))

    def count(e: Exception | None) -> bool:
        """Note one request's outcome; True once SEC has gone quiet."""
        nonlocal silent
        silent = silent + 1 if e is not None and _no_answer(e) else 0
        return silent >= OUTAGE_AFTER

    def pause() -> None:
        nonlocal asked
        if asked:
            sleep(PAUSE_SECONDS)
        asked += 1

    first = today - timedelta(days=max(WINDOW_DAYS, RELEASE_WINDOW_DAYS, PROXY_WINDOW_DAYS))
    answers: dict[str, list[dict] | Exception] = {}       # per CIK: the blocks of arrays that reach the window
    stopped = False
    for symbol, cik in names:
        if cik not in answers:
            if stopped:
                break
            pause()
            try:
                answer = json.loads(fetch(SUBMISSIONS_URL.format(cik=cik), _json_headers(user_agent)))
                blocks = [answer["filings"]["recent"]]
                older = _page_names(answer["filings"].get("files"))
                # `recent` holds only the newest ~1,000 filings: a heavy filer's may stop short of the window, so the
                # older pages are read, newest first, until one reaches back past the window's first day
                reach = _oldest(blocks[0])
            except Exception as e:      # one company's failure must not stop the others
                answers[cik] = e
                say(f"{symbol} filings list", e)
                if count(e):
                    stopped = True
                continue
            count(None)
            for name in older:
                if reach is None or reach <= first:
                    break
                pause()
                try:
                    page = json.loads(fetch(PAGE_URL.format(name=name), _json_headers(user_agent)))
                    oldest = _oldest(page)          # before the append: a page that is no object raises here, unused
                    blocks.append(page)
                    reach = oldest
                    count(None)
                except Exception as e:
                    say(f"{symbol} older filings list {name}", e)
                    if count(e):
                        stopped = True
                    break
            answers[cik] = blocks
        blocks = answers[cik]
        if isinstance(blocks, Exception):
            continue
        try:
            docs = [d for block in blocks for d in listed(symbol, cik, block, today)]
        except (KeyError, TypeError) as e:
            say(f"{symbol} filings list", ValueError(f"unexpected answer ({type(e).__name__})"))
            continue
        result.listed += len(docs)
        result.new += store.upsert_filing_docs(docs, now)

    if stopped:
        result.problems.append(f"SEC not answering; stopped after {len(answers)} companies")
        return result
    if max_downloads <= 0 or not names:
        return result
    folder.mkdir(parents=True, exist_ok=True)
    symbols = sorted({s for s, _ in names})
    todo, seen = [], set()
    for row in store.filing_docs_to_fetch(max_downloads * len(symbols), symbols=symbols):
        if row["accession"] not in seen:        # one download serves every symbol that lists it
            seen.add(row["accession"])
            todo.append(row)
    for tried, row in enumerate(todo[:max_downloads], 1):
        pause()
        fetched, problem, error = _download(store, row, folder, fetch=fetch, user_agent=user_agent, now=now, pause=pause)
        result.fetched += fetched
        if problem:
            result.problems.append(problem)
        if count(error):
            result.problems.append(f"SEC not answering; stopped after {tried} documents")
            break
    return result


def _download(store: Store, row, folder: Path, *, fetch: Fetch, user_agent: str,
              now: datetime, pause: Callable[[], None] | None = None) -> tuple[int, str | None, Exception | None]:
    """Download one listed filing's primary document into `folder` and record it. Returns (1, None, None) when it was
    saved, else (0, a problem line or None, the request's error or None): a 404 or 410 is noted `gone` and a document over
    MAX_BYTES `too_large` on every row of the accession that has no file yet (the first says nothing, the second says so),
    any other failure is a line and is tried again next run. An earnings release (migration 0051) is two requests: its
    filing index (`url`), then the exhibit 99 the index names (`exhibit_of`, with `pause` between them); an index that
    names no HTML exhibit is noted `not_html`."""
    accession, label = row["accession"], f"{row['symbol']} {row['form']} {row['accession']}"
    document, url = row["primary_doc"], row["url"]

    def say(what: str, e: Exception) -> str:
        return redact(f"{what}: {e}", [user_agent])

    if row["kind"] == "earnings_release":
        try:
            index = fetch(url, _html_headers(user_agent))
        except HttpError as e:
            if e.status in GONE_STATUSES:
                store.set_filing_problem(accession, "gone")
                return 0, None, None
            return 0, say(f"{label} index", e), e
        except Exception as e:
            return 0, say(f"{label} index", e), e
        document = exhibit_of(index.decode("utf-8", errors="replace"))
        if document is None:
            store.set_filing_problem(accession, "not_html")
            return 0, None, None
        url = DOCUMENT_URL.format(cik=int(row["cik"]), accession=accession.replace("-", ""), document=document)
        if pause is not None:
            pause()
    try:
        body = fetch(url, _html_headers(user_agent))
    except HttpError as e:
        if e.status in GONE_STATUSES:
            store.set_filing_problem(accession, "gone")
            return 0, None, None
        return 0, say(f"{label} download", e), e
    except Exception as e:
        return 0, say(f"{label} download", e), e
    if len(body) > MAX_BYTES:
        store.set_filing_problem(accession, "too_large")
        return 0, f"{label}: document is too large ({len(body):,} bytes), skipped", None
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / file_name(row["cik"], accession, document)
    part = target.with_name(f"{target.name}.{os.getpid()}.part")        # per process: two runs never share a temp file
    try:
        part.write_bytes(body)
        os.replace(part, target)
    except OSError as e:
        try:
            part.unlink(missing_ok=True)        # never leave half a file behind
        except OSError:
            pass                                # a locked file stays; it is the save that failed, and that is reported
        return 0, say(f"{label} save", e), None
    store.set_filing_fetched(accession, str(target.resolve()), len(body), now)
    return 1, None, None


def fetch_one(store: Store, symbol: str, accession: str, folder: Path, *, fetch: Fetch, user_agent: str,
              now: datetime, pause: Callable[[], None] | None = None) -> str | None:
    """Download `symbol`'s filing `accession` (already listed in the table) now, whatever its state: a document noted
    `gone` or `too_large` earlier, or saved but no longer on disk, is asked for again, since he asked for this one (a
    success clears the note, a fresh 404 or oversize sets it again, and any other failure leaves the old note as it was).
    Returns None when it was saved (or already was), else a line saying why not."""
    row = store.filing_doc(symbol, accession)
    if row is None:
        return f"{accession} is not one of {symbol}'s filings"
    if row["path"] is not None and Path(row["path"]).is_file():
        return None
    fetched, problem, _ = _download(store, row, folder, fetch=fetch, user_agent=user_agent, now=now, pause=pause)
    if fetched:
        return None
    if problem:
        return problem
    return f"{symbol} {row['form']} {accession}: SEC no longer has the document (404)"

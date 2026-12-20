"""His decision to sell out of a name, as the collector reads it (derive/exits.py): the `exit` record of the investing
folder's research status files, `research/pipeline/<T>.json`. An exit stands while it is neither cancelled nor closed;
a file that cannot be read is passed over and said, never raised. Every name and time here is made up."""
import json
from pathlib import Path

import pytest

from financial_data_collector.derive import exits as X

DECIDED = "2026-11-02T15:04:05Z"
LATER = "2026-11-09T10:00:00Z"


def _exit(decided: object = DECIDED, cancelled: object = None, closed: object = None, reason: str = "broken") -> dict:
    return {"reason": reason, "decided": decided, "cancelled": cancelled, "closed": closed}


def _content(tmp_path: Path, **files: object) -> Path:
    """An invented investing folder whose `research/pipeline/` holds one `<name>.json` per keyword: a dict is written
    as a status file with that `exit`, a string as the file's own text."""
    folder = tmp_path / "investing" / "research" / "pipeline"
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        text = body if isinstance(body, str) else json.dumps({"ticker": name, "stage": "audited", "exit": body})
        (folder / f"{name}.json").write_text(text, encoding="utf-8")
    return tmp_path / "investing"


def test_an_exit_stands_until_it_is_cancelled_or_closed(tmp_path: Path):
    content = _content(tmp_path, AAPL=_exit(), KO=_exit(cancelled=LATER), MSFT=_exit(closed=LATER), JNJ=None)
    (content / "research" / "pipeline" / "PG.json").write_text(json.dumps({"ticker": "PG"}), encoding="utf-8")
    got = X.read_exits(content)
    assert got.exiting == frozenset({"AAPL"})
    assert set(got.records) == {"AAPL", "KO", "MSFT"}            # no exit, or an empty one: no record
    assert got.records["AAPL"] == X.Exit("2026-11-02", cancelled=False, closed=False)
    assert got.records["AAPL"].standing
    assert got.records["KO"] == X.Exit("2026-11-02", cancelled=True, closed=False)
    assert got.records["MSFT"] == X.Exit("2026-11-02", cancelled=False, closed=True)
    assert not got.records["KO"].standing and not got.records["MSFT"].standing
    assert got.known == frozenset({"AAPL", "KO", "MSFT", "JNJ", "PG"}) and got.problems == ()


def test_the_record_of_task_one_without_a_closed_key_still_stands(tmp_path: Path):
    content = _content(tmp_path, AAPL={"reason": "harvest", "decided": DECIDED, "cancelled": None})
    assert X.read_exits(content).exiting == frozenset({"AAPL"})


def test_earlier_exits_are_not_the_exit(tmp_path: Path):
    """A name he flagged again: its closed exit sits under `exit_earlier` and `exit` is empty. It is ordinary."""
    folder = tmp_path / "investing" / "research" / "pipeline"
    folder.mkdir(parents=True)
    (folder / "KO.json").write_text(json.dumps({"ticker": "KO", "exit": None, "exit_earlier": [_exit(closed=LATER)]}),
                                    encoding="utf-8")
    got = X.read_exits(tmp_path / "investing")
    assert got.records == {} and got.exiting == frozenset() and got.problems == ()


def test_only_a_file_named_by_a_ticker_is_a_status_file(tmp_path: Path):
    content = _content(tmp_path, **{"AAPL": _exit(), "BRK-B": _exit(), "BRKB": None,
                                    "KO-close": _exit(), "msft": _exit(), "JNJ-audit": _exit()})
    folder = content / "research" / "pipeline"
    (folder / "PG-audit.md").write_text("not a status file", encoding="utf-8")
    (folder / "XOM.json.tmp").write_text(json.dumps({"exit": _exit()}), encoding="utf-8")
    (folder / "VOO.json").mkdir()                                  # a folder, whatever its name
    got = X.read_exits(content)
    # `<T>-close.json` is a close run's own status and a lower-case stem is a seat's file: neither is a name's
    assert got.exiting == frozenset({"AAPL", "BRK.B"}) and got.problems == ()
    assert [X.status_symbol(n) for n in ("AAPL.json", "BRK-B.json", "BRKB.json", "BRK.B.json", "AAPL.JSON")] == \
           ["AAPL", "BRK.B", "BRK.B", "BRK.B", "AAPL"]
    assert [X.status_symbol(n) for n in ("KO-close.json", "msft.json", "AAPL.md", "AAPL.json.tmp", ".json",
                                         "A B.json", "KO.B.C.json")] == [None] * 7


def test_two_files_of_one_name_read_as_the_one_that_bars_more(tmp_path: Path):
    # whichever file is read first or last: standing before closed before cancelled
    content = _content(tmp_path, **{"BRK-B": _exit(), "BRK.B": _exit(closed=LATER), "BRKB": _exit(cancelled=LATER)})
    got = X.read_exits(content)
    assert got.records["BRK.B"].standing and got.exiting == frozenset({"BRK.B"})
    assert got.known == frozenset({"BRK.B"})
    other = _content(tmp_path / "other", **{"BRK-B": _exit(closed=LATER), "BRKB": _exit(cancelled=LATER)})
    assert X.read_exits(other).records["BRK.B"] == X.Exit("2026-11-02", cancelled=False, closed=True)
    other = _content(tmp_path / "third", **{"BRK-B": _exit(cancelled=LATER), "BRKB": _exit()})
    assert X.read_exits(other).exiting == frozenset({"BRK.B"})
    # and when one of them cannot be read, what the name's state is, is not known
    (content / "research" / "pipeline" / "BRKB.json").write_text("{not json", encoding="utf-8")
    got = X.read_exits(content)
    assert got.known == frozenset() and got.problems == (("BRK.B", "status file cannot be read"),)


@pytest.mark.parametrize("text", ["{not json", "[]", '"exit"', "", "\ufeff[1]",
                                  pytest.param("[" * 100_000, id="nested too deeply")])
def test_a_file_that_cannot_be_read_is_passed_over_and_said(tmp_path: Path, text: str):
    content = _content(tmp_path, AAPL=text, KO=_exit())
    got = X.read_exits(content)                                    # never raises
    assert got.exiting == frozenset({"KO"}) and "AAPL" not in got.records
    assert got.known == frozenset({"KO"})                          # AAPL has a file, and what it says is not known
    assert got.problems == (("AAPL", "status file cannot be read"),)


def test_a_byte_order_mark_still_reads(tmp_path: Path):
    content = _content(tmp_path, AAPL="\ufeff" + json.dumps({"exit": _exit()}))
    assert X.read_exits(content).exiting == frozenset({"AAPL"})


@pytest.mark.parametrize("value", ["yes", 1, True, ["broken"], 0, ""])
def test_an_exit_that_is_not_a_record_is_not_known(tmp_path: Path, value: object):
    content = _content(tmp_path, AAPL=json.dumps({"ticker": "AAPL", "exit": value}))
    got = X.read_exits(content)
    assert got.records == {} and got.known == frozenset()
    assert got.problems == (("AAPL", "exit is not a record"),)


def test_a_record_not_written_as_its_contract_says_is_read_by_the_rule_and_said(tmp_path: Path):
    content = _content(tmp_path,
                       AAPL=_exit(decided="last week"),                    # stands; when is not known
                       KO=_exit(decided=20261102),
                       MSFT=_exit(cancelled="yes"),                        # not empty: it does not stand
                       JNJ=_exit(closed=True),
                       PG=_exit(cancelled=LATER, closed=LATER),            # never both: read as closed
                       XOM=_exit(decided="2026-13-45T00:00:00Z"))
    got = X.read_exits(content)
    assert got.exiting == frozenset({"AAPL", "KO", "XOM"})
    assert got.records["AAPL"] == X.Exit(None, False, False) and got.records["XOM"].decided is None
    assert got.records["MSFT"] == X.Exit("2026-11-02", True, False)
    assert got.records["JNJ"] == X.Exit("2026-11-02", False, True)
    assert got.records["PG"] == X.Exit("2026-11-02", True, True) and not got.records["PG"].standing
    assert got.known == frozenset(got.records)                     # each has a state by the rule
    assert dict(got.problems) == {
        "AAPL": "exit's decided time is not a UTC time", "KO": "exit's decided time is not a UTC time",
        "XOM": "exit's decided time is not a UTC time",
        "MSFT": "exit's cancelled or closed time is not a UTC time",
        "JNJ": "exit's cancelled or closed time is not a UTC time",
        "PG": "exit is both cancelled and closed"}
    assert [s for s, _ in got.problems] == sorted(s for s, _ in got.problems)      # by symbol


def test_no_folder_is_no_exit(tmp_path: Path):
    for content in (None, tmp_path / "missing", tmp_path):
        assert X.read_exits(content) == X.Exits({}, frozenset(), ())
    (tmp_path / "research").mkdir()
    (tmp_path / "research" / "pipeline").write_text("a file where the folder should be", encoding="utf-8")
    assert X.read_exits(tmp_path) == X.Exits({}, frozenset(), ())


def test_a_problem_never_carries_what_the_file_holds(tmp_path: Path):
    content = _content(tmp_path, AAPL=json.dumps({"exit": "a private sentence"}), KO='{"exit": {"decided": "secret"')
    text = repr(X.read_exits(content).problems)
    assert "private" not in text and "secret" not in text and str(tmp_path) not in text


def test_a_file_whose_kind_cannot_be_told_is_passed_over_and_said(tmp_path: Path, monkeypatch):
    """Asking whether an entry is a file can itself be refused (a share that went away, a permission). That is one
    name whose state is not known, never an error of the read."""
    content = _content(tmp_path, AAPL=_exit(), KO=_exit())
    real = Path.is_file

    def is_file(self, *args, **kwargs):
        if self.name == "AAPL.json":
            raise PermissionError(13, "denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", is_file)
    got = X.read_exits(content)                                    # never raises
    assert got.exiting == frozenset({"KO"}) and got.known == frozenset({"KO"})
    assert got.problems == (("AAPL", "status file cannot be read"),)


def test_a_folder_that_is_set_and_not_there_is_told_apart_from_none(tmp_path: Path):
    assert X.folder_missing(None) is False                         # none configured: nothing is missing
    assert X.folder_missing(tmp_path) is False                     # there, with or without research/pipeline
    assert X.folder_missing(tmp_path / "missing") is True
    (tmp_path / "a-file").write_text("x", encoding="utf-8")
    assert X.folder_missing(tmp_path / "a-file") is True


# ---- reviews together (investing, 2026-12-13): a name he decided to hold, or trim, after a broken review takes no new
# money until a later review reads intact or strike (`after_review.cleared` set). Read beside the exit, from the same
# status files.

def _after(choice: object = "hold", cleared: object = None) -> dict:
    return {"choice": choice, "reason": "the moat still holds", "date": DECIDED, "cleared": cleared}


def _status(tmp_path: Path, **after: object) -> Path:
    folder = tmp_path / "investing" / "research" / "pipeline"
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in after.items():
        doc = {"ticker": name, "stage": "review_done", "verdict": "broken", "exit": None}
        if body is not None:
            doc["after_review"] = body
        (folder / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    return tmp_path / "investing"


def test_a_hold_or_trim_after_a_broken_review_is_held_until_a_review_clears_it(tmp_path: Path):
    content = _status(tmp_path, MSFT=_after(), NVDA=_after("trim"), AAPL=_after(cleared=LATER), KO=None,
                      JNJ=_after("sell"), PG="hold")
    got = X.read_exits(content)
    assert got.held == frozenset({"MSFT", "NVDA"})
    assert got.exiting == frozenset() and "MSFT" in got.known
    assert X.read_exits(None).held == frozenset()


def test_held_is_beside_the_exit_and_never_instead_of_it(tmp_path: Path):
    content = _status(tmp_path, MSFT=_after())
    path = content / "research" / "pipeline" / "MSFT.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**doc, "exit": _exit()}), encoding="utf-8")
    got = X.read_exits(content)
    assert got.exiting == frozenset({"MSFT"}) and got.held == frozenset({"MSFT"})

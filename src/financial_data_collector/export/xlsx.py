"""A small .xlsx writer on the standard library: a zip of XML parts, written as text. No dependency.

It writes what a workbook of tables needs and nothing more: sheets of one header row and data rows, the header
frozen and bold with a filter on it, a width per column, numbers as numbers, dates as dates, text as shared strings
and formulas as formulas. No colour, no fill, no chart: one neutral look.

    write(path, [Sheet("Prices", ["Day", "Close"], [[date(2026, 11, 19), 131.25]], {1: "number"})])

A cell's value decides how it is written: None, "" and a number that is not finite leave the cell empty; a bool is a
boolean; an int or float a number in its column's format (`Sheet.formats`, by column from 0: one of FORMATS); a date
or datetime a date; anything else its text. A text is never read as a formula, whatever it begins with: only
`Sheet.formulas` makes one ((row, column) -> the formula, both from 0 with the row counted in `rows`; `ref` gives a
data cell's address for it), and the value at that place in `rows`, when there is one, is kept beside it as what the
cell shows until a program works the formula out (the workbook asks for that on load).

`write` builds the whole file in memory, writes it beside the target under a temporary name and puts it in place
with one `os.replace`: a reader never sees half a file, and when the replace is refused (the file is open in Excel
on Windows) the old file stays as it was, the temporary one is removed and the OSError is the caller's. The bytes
depend only on the sheets (the zip's times are fixed). Nothing here reads a workbook back. A file whose name Windows
keeps for a device (`device_name`: PRN.xlsx is the printer) is refused with a ValueError before anything is written.
"""
from __future__ import annotations

import io
import math
import os
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

# A number format by name: None is Excel's General. Each is one cell style; a date has its own.
FORMATS: dict[str, str | None] = {
    "general": None,
    "integer": "#,##0",
    "number": "#,##0.00",
    "percent": "0.0%",
    "date": "yyyy-mm-dd",
}
MAX_ROWS, MAX_COLUMNS, MAX_TEXT, MAX_NAME = 1_048_576, 16_384, 32_767, 31     # Excel's own limits
MIN_WIDTH, MAX_WIDTH = 8.0, 60.0
_EPOCH = date(1899, 12, 30)                         # day 0 of Excel's 1900 date system
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)                   # one fixed time on every part: the same sheets, the same bytes
_BAD_NAME = re.compile(r"[\[\]:*?/\\]")
# The names Windows keeps for devices, whatever extension follows: a file called NUL.xlsx is not a file.
DEVICE_NAMES = frozenset({"CON", "PRN", "AUX", "NUL"} | {f"{port}{n}" for port in ("COM", "LPT") for n in range(1, 10)})
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")     # what XML 1.0 cannot hold
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_STYLE_OF = {name: 2 + i for i, name in enumerate(n for n in FORMATS if n != "general")}    # 0 plain, 1 header
_HEADER_STYLE = 1


@dataclass
class Sheet:
    """One sheet: its tab's name, the header row, the data rows (each a list no longer than the header), a number
    format per column (`formats`: column -> a FORMATS name; a column not named is General), formulas (`formulas`:
    (row, column) -> text, with or without its leading "=") and, where the fitted width is not wanted, a width per
    column in characters (`widths`)."""
    name: str
    header: list[str]
    rows: list[list]
    formats: dict[int, str] = field(default_factory=dict)
    formulas: dict[tuple[int, int], str] = field(default_factory=dict)
    widths: dict[int, float] = field(default_factory=dict)


def column_letter(index: int) -> str:
    """A column's letters from its index: 0 -> A, 25 -> Z, 26 -> AA."""
    out = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(65 + rest) + out
    return out


def ref(row: int, column: int) -> str:
    """The address of a data cell: `row` counted in `Sheet.rows` from 0 (the header is row 1 of the sheet, so data
    row 0 is row 2), `column` from 0. ref(0, 0) is A2."""
    return f"{column_letter(column)}{row + 2}"


def _text(value: object) -> str:
    """A cell's text as XML can hold it: characters XML 1.0 forbids dropped, cut at Excel's limit, escaped."""
    return escape(_NOT_XML.sub("", str(value))[:MAX_TEXT])


def _serial(value: date) -> float:
    """A date or datetime as Excel counts days (a datetime keeps its time of day as the fraction)."""
    if isinstance(value, datetime):
        since = value.replace(tzinfo=None) - datetime(_EPOCH.year, _EPOCH.month, _EPOCH.day)
        return since.days + since.seconds / 86400
    return float((value - _EPOCH).days)


def _number(value: float) -> str:
    """A number as a cell holds it: a whole one without its ".0", any other at full precision."""
    if isinstance(value, int) or (float(value).is_integer() and abs(value) < 1e15):
        return repr(int(value))
    return repr(float(value))


class _Strings:
    """The workbook's shared strings: each distinct text once, by first use."""

    def __init__(self) -> None:
        self.index: dict[str, int] = {}
        self.uses = 0

    def add(self, text: str) -> int:
        self.uses += 1
        return self.index.setdefault(text, len(self.index))

    def xml(self) -> str:
        items = "".join(f'<si><t xml:space="preserve">{text}</t></si>' for text in self.index)
        return (f'{_HEAD}<sst xmlns="{_MAIN}" count="{self.uses}" uniqueCount="{len(self.index)}">{items}</sst>')


def _cell(address: str, value: object, style: int, formula: str | None, strings: _Strings) -> tuple[str, int]:
    """One cell's XML and the width its content wants, ("", 0) for a cell with nothing in it."""
    body, kind, shown = "", "", ""
    if isinstance(value, bool):
        body, kind, shown = f"<v>{int(value)}</v>", ' t="b"', "TRUE"
    elif isinstance(value, (int, float)):
        if math.isfinite(value):
            body, shown = f"<v>{_number(value)}</v>", f"{value:,.2f}"
    elif isinstance(value, date):
        body, style, shown = f"<v>{_number(_serial(value))}</v>", _STYLE_OF["date"], "0000-00-00"
    elif value is not None and str(value) != "":
        text = _text(value)
        if text:
            body, kind, shown = f"<v>{strings.add(text)}</v>", ' t="s"', str(value)
    if formula is not None:
        code = _text(formula[1:] if formula.startswith("=") else formula)
        if kind == ' t="s"':                 # a formula's own text result is kept inline, not as a shared string
            body, kind = f"<v>{_text(value)}</v>", ' t="str"'
        body = f"<f>{code}</f>{body}"
        shown = shown or "0.0%"
    if not body:
        return "", 0
    return f'<c r="{address}" s="{style}"{kind}>{body}</c>', len(shown)


def _sheet_xml(sheet: Sheet, strings: _Strings, first: bool) -> str:
    columns = len(sheet.header)
    wants = [float(len(str(title))) for title in sheet.header]
    out = [f'<row r="1">' + "".join(
        f'<c r="{column_letter(c)}1" s="{_HEADER_STYLE}" t="s"><v>{strings.add(_text(title))}</v></c>'
        for c, title in enumerate(sheet.header)) + "</row>"]
    styles = [_STYLE_OF.get(sheet.formats.get(c, "general"), 0) for c in range(columns)]
    for r, row in enumerate(sheet.rows):
        cells = []
        for c in range(columns):
            value = row[c] if c < len(row) else None
            xml, width = _cell(ref(r, c), value, styles[c], sheet.formulas.get((r, c)), strings)
            cells.append(xml)
            wants[c] = max(wants[c], width)
        out.append(f'<row r="{r + 2}">' + "".join(cells) + "</row>")
    last = f"{column_letter(columns - 1)}{len(sheet.rows) + 1}"
    fitted = [sheet.widths.get(c, min(max(wants[c] + 2, MIN_WIDTH), MAX_WIDTH)) for c in range(columns)]
    cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{fitted[c]:g}" customWidth="1"/>'
                   for c in range(columns))
    selected = ' tabSelected="1"' if first else ""
    return (f'{_HEAD}<worksheet xmlns="{_MAIN}"><dimension ref="A1:{last}"/>'
            f'<sheetViews><sheetView workbookViewId="0"{selected}>'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>'
            f'<sheetFormatPr defaultRowHeight="15"/><cols>{cols}</cols>'
            f'<sheetData>{"".join(out)}</sheetData><autoFilter ref="A1:{last}"/></worksheet>')


def _styles_xml() -> str:
    codes = [(164 + i, code) for i, code in enumerate(c for c in FORMATS.values() if c is not None)]
    formats = "".join(f'<numFmt numFmtId="{n}" formatCode={quoteattr(code)}/>' for n, code in codes)
    xfs = ('<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
           + "".join(f'<xf numFmtId="{n}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
                     for n, _ in codes))
    return (f'{_HEAD}<styleSheet xmlns="{_MAIN}"><numFmts count="{len(codes)}">{formats}</numFmts>'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{2 + len(codes)}">{xfs}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _check(sheets: list[Sheet]) -> None:
    if not sheets:
        raise ValueError("a workbook needs at least one sheet")
    seen: set[str] = set()
    for sheet in sheets:
        name = sheet.name
        if not name or len(name) > MAX_NAME or _BAD_NAME.search(name) or name[0] == "'" or name[-1] == "'":
            raise ValueError(f"sheet name {name!r}: 1 to {MAX_NAME} characters, none of [ ] : * ? / \\")
        if name.casefold() in seen:
            raise ValueError(f"sheet name {name!r} is used twice")
        seen.add(name.casefold())
        if not sheet.header or len(sheet.header) > MAX_COLUMNS or len(sheet.rows) >= MAX_ROWS:
            raise ValueError(f"sheet {name!r}: a header of 1 to {MAX_COLUMNS} columns and under {MAX_ROWS} rows")
        if any(len(row) > len(sheet.header) for row in sheet.rows):
            raise ValueError(f"sheet {name!r}: a row is longer than the header")
        unknown = sorted({str(f) for f in sheet.formats.values() if f not in FORMATS})
        if unknown:
            raise ValueError(f"sheet {name!r}: no number format {', '.join(unknown)}")


def to_bytes(sheets: list[Sheet]) -> bytes:
    """The workbook file as bytes. ValueError for a sheet Excel would refuse (its name, its size) or a number format
    FORMATS does not name."""
    _check(sheets)
    strings = _Strings()
    parts: dict[str, str] = {}
    for i, sheet in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{i}.xml"] = _sheet_xml(sheet, strings, first=i == 1)
    count = len(sheets)
    sheet_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
    types = (f'{_HEAD}<Types xmlns="{_PKG}/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/xl/workbook.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
             + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{sheet_type}"/>'
                       for i in range(1, count + 1))
             + '<Override PartName="/xl/styles.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
             '<Override PartName="/xl/sharedStrings.xml" '
             'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>')
    root_rels = (f'{_HEAD}<Relationships xmlns="{_PKG}/relationships"><Relationship Id="rId1" '
                 f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    book = (f'{_HEAD}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><bookViews><workbookView/></bookViews><sheets>'
            + "".join(f'<sheet name={quoteattr(_NOT_XML.sub("", s.name))} sheetId="{i}" r:id="rId{i}"/>'
                      for i, s in enumerate(sheets, start=1))
            + '</sheets><calcPr calcId="0" fullCalcOnLoad="1"/></workbook>')
    book_rels = (f'{_HEAD}<Relationships xmlns="{_PKG}/relationships">'
                 + "".join(f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                           for i in range(1, count + 1))
                 + f'<Relationship Id="rId{count + 1}" Type="{_REL}/styles" Target="styles.xml"/>'
                 f'<Relationship Id="rId{count + 2}" Type="{_REL}/sharedStrings" Target="sharedStrings.xml"/>'
                 '</Relationships>')
    ordered = {"[Content_Types].xml": types, "_rels/.rels": root_rels, "xl/workbook.xml": book,
               "xl/_rels/workbook.xml.rels": book_rels, "xl/styles.xml": _styles_xml(),
               "xl/sharedStrings.xml": strings.xml(), **parts}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in ordered.items():
            info = zipfile.ZipInfo(name, _ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


def device_name(name: str) -> bool:
    """Whether a file named `name` (with or without an extension) is one of Windows' device names, in any case: the
    part before its first dot is CON, PRN, AUX, NUL, COM1-9 or LPT1-9. Such a file cannot be written on Windows,
    and writing it may reach the device instead."""
    return name.split(".", 1)[0].strip().upper() in DEVICE_NAMES


def write(path: Path, sheets: list[Sheet]) -> None:
    """Write the workbook to `path`, whole or not at all: built in memory, written beside `path` as `<name>.tmp`,
    then put in place with one replace. When any of that is refused the OSError is raised, the file that was at
    `path` is as it was and no temporary file is left. The folder must exist. A file name Windows keeps for a device
    (`device_name`) is a ValueError on every system, and nothing is written."""
    path = Path(path)
    if device_name(path.name):
        raise ValueError(f"a Windows device name cannot name a workbook: {path.name}")
    data = to_bytes(sheets)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise

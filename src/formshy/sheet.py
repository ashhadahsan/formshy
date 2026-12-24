"""Read an Excel sheet with one person per row.

Only the column names go to the AI. So a first row that looks like a person is refused
here, and the person is asked about any other before the AI sees it.
"""

import re
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .flat import hide

TYPED = re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})")
YEAR_FIRST = re.compile(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})")
WRITTEN = ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y")
ONLY_ZEROS = re.compile(r'[0\-() /\\"]+')  # A number format such as 00000.
LONGEST = 10**15  # Excel turns every digit after the 15th into a zero.


class SheetError(Exception):
    """A problem the person can fix. Never holds a value from the sheet."""


@dataclass
class Row:
    number: int  # As Excel counts them.
    values: dict[str, str]
    unreadable: dict[str, str] = field(default_factory=dict)  # Column to reason.


@dataclass
class Sheet:
    titles: dict[str, str]  # The name the AI uses, to the name in the sheet.
    rows: list[Row]
    dates: set[str] = field(default_factory=set)
    unclear: set[str] = field(default_factory=set)  # Is 3/2 in March or February?
    mixed: set[str] = field(default_factory=set)  # Real dates and typed ones.
    hidden: int = 0
    sheets: int = 1


def _cells(path: Path, number: int) -> tuple[Any, int]:
    if not path.is_file():
        raise SheetError(f"There is no file at {path}.")
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise SheetError("I only read Excel files that end in .xlsx. Save it as one.")
    try:
        with warnings.catch_warnings(action="ignore"):
            book = load_workbook(path, data_only=True)
    except (BadZipFile, KeyError, ValueError, OSError, TypeError) as error:
        raise SheetError(
            "I can't open this file. It may have a password, or not be an Excel file."
        ) from error
    seen = [sheet for sheet in book.worksheets if sheet.sheet_state == "visible"]
    if not 1 <= number <= len(seen):
        raise SheetError(f"This workbook has {len(seen)} sheets I can read.")
    return seen[number - 1], len(seen)


def _same(cell: Any) -> str:
    return " ".join(str(cell.value).split()).casefold()


def _names(first: dict[int, Any], people: list[dict[int, Any]]) -> dict[int, str]:
    """The column names, or an error if this row looks like a person."""
    found = {}
    for column, cell in first.items():
        text = " ".join(str(cell.value).split())
        below = {_same(row[column]) for row in people if column in row}
        if (
            not isinstance(cell.value, str)
            or hide(text) != text
            or _same(cell) in below
        ):
            raise SheetError(
                f"Cell {cell.coordinate} should be a column name, but looks like a "
                "person's data. The first row must hold the column names, such as "
                "'Last name', because you see those. Ask the person to add or fix them."
            )
        found[column] = text
    return found


def _written(cell: Any) -> tuple[str, str]:
    """A cell as text, and what's wrong with it."""
    value = cell.value
    if isinstance(value, bool):
        return ("Yes" if value else "No"), ""
    if isinstance(value, datetime | date):
        return value.isoformat()[:10], ""
    if isinstance(value, int | float):
        if abs(value) >= LONGEST:
            return "", "Excel cut off this long number, so type it as text"
        if value != int(value):
            return f"{value:.15g}", ""
        shown = str(int(value))
        if ONLY_ZEROS.fullmatch(cell.number_format or ""):
            shown = shown.zfill(cell.number_format.count("0"))
        return shown, ""
    return " ".join(str(value).split()), ""


def _day(text: str, day_first: bool | None) -> str:
    """A typed date the way we save them, or nothing if it isn't one."""
    try:
        if parts := YEAR_FIRST.fullmatch(text):
            return date(int(parts[1]), int(parts[2]), int(parts[3])).isoformat()
        if parts := TYPED.fullmatch(text):
            day, month = int(parts[1]), int(parts[2])
            if day_first is False:
                day, month = month, day
            return date(int(parts[3]), month, day).isoformat()
    except ValueError:
        return ""
    plain = re.sub(r"(?<=\d)(st|nd|rd|th)\b|[.,/-]", " ", text)
    for how in WRITTEN:
        try:
            return datetime.strptime(" ".join(plain.split()), how).date().isoformat()
        except ValueError:
            continue
    return ""


def _read_dates(sheet: Sheet, name: str, real: set[int], told: bool | None) -> None:
    """Rewrite a column of dates as YYYY-MM-DD, if it is one."""
    typed = {
        row.number: row.values[name]
        for row in sheet.rows
        if row.values[name] and row.number not in real
    }
    like = [text for text in typed.values() if TYPED.fullmatch(text)]
    known = [x for x in typed.values() if TYPED.fullmatch(x) or _day(x, None)]
    dates, others = len(real) + len(known), len(typed) - len(known)
    if not dates or dates < others:
        return
    sheet.dates.add(name)
    pairs = [(int(m[1]), int(m[2])) for x in like if (m := TYPED.fullmatch(x))]
    day_first = told
    if told is None and any(a != b for a, b in pairs):
        first, second = any(a > 12 for a, _ in pairs), any(b > 12 for _, b in pairs)
        if first == second:
            sheet.unclear.add(name)
        day_first = first
    if real and like:
        sheet.mixed.add(name)
    for row in sheet.rows:
        if row.number in typed:
            row.values[name] = _day(typed[row.number], day_first)
            if not row.values[name]:
                row.unreadable[name] = "I can't read this date"


def read(path: Path, number: int = 1, day_first: bool | None = None) -> Sheet:
    """Every row a person would see, so not the ones that are hidden or filtered out."""
    source, sheets = _cells(path, number)
    rows: dict[int, dict[int, Any]] = {}
    # Only the cells that exist: a sheet can claim to be a million rows long.
    for (row, column), cell in sorted(source._cells.items()):
        if cell.value is not None and cell.data_type != "e" and str(cell.value).strip():
            rows.setdefault(row, {})[column] = cell
    # Rows above the column names with one filled cell are a title.
    widest = max(map(len, rows.values()), default=0)
    top = next((n for n, row in rows.items() if len(row) >= min(2, widest)), None)
    people = {n: row for n, row in rows.items() if top is not None and n > top}
    if top is None or not people:
        raise SheetError("I found no rows below the column names on this sheet.")

    if top in source.row_dimensions and source.row_dimensions[top].hidden:
        raise SheetError("The first row is hidden. Ask the person to unhide it.")

    named = _names(rows[top], list(people.values()))
    titles: dict[str, str] = {}
    columns: dict[int, str] = {}
    for column in sorted({c for row in people.values() for c in row} | named.keys()):
        letter = get_column_letter(column)
        title = named.get(column, f"Column {letter}")
        start = re.sub(r"\W+", "_", title.lower()).strip("_")[:60]
        name = start = start or f"column_{letter.lower()}"
        again = 2
        while name in titles:
            name, again = f"{start}_{again}", again + 1
        titles[name], columns[column] = title, name

    sheet = Sheet(titles, [], sheets=sheets)
    real: dict[str, set[int]] = {name: set() for name in titles}
    for n, cells in people.items():
        if n in source.row_dimensions and source.row_dimensions[n].hidden:
            sheet.hidden += 1
            continue
        row_ = Row(n, dict.fromkeys(titles, ""))
        for column, cell in cells.items():
            name = columns[column]
            row_.values[name], wrong = _written(cell)
            if wrong:
                row_.unreadable[name] = wrong
            if isinstance(cell.value, date):
                real[name].add(n)
        sheet.rows.append(row_)
    for name in titles:
        _read_dates(sheet, name, real[name], day_first)
    return sheet

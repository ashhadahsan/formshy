"""Fill in the same form for every row of a sheet, into one folder with a check list."""

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from .details import TICK_IF, fill_in, matches, names_in, put_in
from .form import Blank, FormError, free, write
from .sheet import Row, Sheet

LIST = "0 Check list.xlsx"
HEADINGS = ("Row", "File", "Empty in the sheet", "Check this")
WIDTHS = (6, 40, 40, 90)


@dataclass
class Done:
    folder: Path
    made: list[Path] = field(default_factory=list)
    left: int = 0
    empty: Counter[str] = field(default_factory=Counter)  # Column to rows.
    # Box and reason to rows. Leaves out the unspoken ones.
    problems: Counter[tuple[str, str]] = field(default_factory=Counter)


def unspoken(blank: Blank, answers: dict[str, str]) -> set[str]:
    """Ticks and choices that go by a detail. How they went would give it away."""
    return {
        key
        for key, answer in answers.items()
        if blank.boxes[key].kind != "text" and names_in(answer)
    }


def _listed(folder: Path) -> list[tuple[str, ...]]:
    path = folder / LIST
    if not path.exists():
        return []
    rows = load_workbook(path).worksheets[0].iter_rows(min_row=2, values_only=True)
    return [tuple(str(x or "") for x in row) for row in rows]


def _save_list(folder: Path, lines: list[tuple[str, ...]]) -> None:
    book = Workbook()
    page = book.worksheets[0]
    page.freeze_panes = "A2"
    for number, line in enumerate((HEADINGS, *lines), 1):
        for column, text in enumerate(line, 1):
            cell = page.cell(number, column, int(text) if text.isdigit() else text)
            if isinstance(cell.value, str):
                cell.data_type = "s"  # Text from a sheet must never run as a formula.
            cell.font = Font(bold=number == 1)
    for letter, width in zip("ABCD", WIDTHS, strict=True):
        page.column_dimensions[letter].width = width
    path = folder / LIST
    path.touch(mode=0o600)
    book.save(path)


def start(form: Path, sheet: Path) -> Path:
    folder = free(form.parent, f"{form.stem} - {sheet.stem}")
    folder.mkdir(mode=0o700)
    return folder


def started(form: Path, name: str) -> Path:
    """The folder of an earlier call. Only one that this tool made, next to the form."""
    for folder in form.parent.iterdir():
        if folder.name == name and (folder / LIST).is_file():
            return folder
    raise FormError("There is no such folder with a check list next to the form.")


def _to_check(
    row: Row, titles: dict[str, str], used: list[str], answers: dict[str, str]
) -> list[str]:
    """What the person should look at that isn't about how the form was filled."""
    found = [
        f"{titles[name]}: {why}" for name, why in row.unreadable.items() if name in used
    ]
    ticks: dict[str, list[str]] = {}
    for answer in answers.values():
        if wanted := TICK_IF.fullmatch(answer.strip()):
            ticks.setdefault(wanted[1], []).append(answer)
    for name, group in ticks.items():
        if (
            len(group) > 1
            and row.values[name]
            and not any(matches(answer, row.values) for answer in group)
        ):
            found.append(f"{titles[name]}: nothing ticked, no choice matches the sheet")
    return found


def run(
    blank: Blank,
    sheet: Sheet,
    answers: dict[str, str],
    file_name: str,
    folder: Path,
    seconds: float,
) -> Done:
    """Fill in every row that isn't on the list yet, until the time is up."""
    lines = _listed(folder)
    before = {line[0] for line in lines}
    rows = [row for row in sheet.rows if str(row.number) not in before]
    used = list(dict.fromkeys(n for x in answers.values() for n in names_in(x)))
    quiet = unspoken(blank, answers)
    done, until = Done(folder), time.monotonic() + seconds
    digits = max(3, len(str(sheet.rows[-1].number)))
    try:
        for row in rows:
            if done.made and time.monotonic() > until:
                break
            called = re.sub(r"[^\w .'-]+", " ", put_in(file_name, row.values))
            called = f"{row.number:0{digits}} {' '.join(called.split())[:80]}"
            out = free(folder, called.strip(" .-"), ".pdf")
            ready = fill_in(answers, row.values)
            problems = write(blank, {k: v for k, v in ready.items() if v}, out)
            done.made.append(out)

            empty = [n for n in used if not row.values[n] and n not in row.unreadable]
            done.empty.update(empty)
            done.problems.update((k, v) for k, v in problems.items() if k not in quiet)
            check = _to_check(row, sheet.titles, used, answers)
            for key, why in problems.items():
                box = blank.boxes[key]
                what = ", ".join(sheet.titles[n] for n in names_in(answers[key]))
                what = what or re.sub(r"^\w+: ", "", box.label)[:70].rstrip(" :")
                check.append(f"{what} (page {box.page}): {why}")
            lines.append(
                (
                    str(row.number),
                    out.name,
                    ", ".join(sheet.titles[name] for name in empty),
                    "; ".join(check),
                )
            )
    finally:
        _save_list(folder, lines)
    for name in used:
        if unread := sum(name in row.unreadable for row in rows[: len(done.made)]):
            done.problems[(name, "unreadable in the sheet")] = unread
    done.left = len(rows) - len(done.made)
    return done

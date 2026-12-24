"""Give a flat PDF real boxes: on its tick squares, its dotted lines, and the empty
space next to or under each question in a table.

ponytail: needs text and drawn table lines. Scans need reading by eye (OCR) first.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pypdfium2.raw as raw  # type: ignore[import-untyped]
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

NAME = "found_"  # What the boxes made here are called, so others can tell.
SQUARES = "☐□❏❑❒\uf0a8\uf06f\uf071\uf072"
THIN, WIDE_GAP, TWO_LINES = 2.5, 20.0, 24.0
EMAIL = re.compile(r"(?<!\S)\S+@\S+")
PRIVATE = re.compile(
    r"\b\d{1,2} ?[./-] ?\d{1,2} ?[./-] ?\d{2,4}\b"  # 3/2/90
    r"|\b(?=\w*\d\w*\d\w*\d)\w{5,}"  # X1234567, AB12C345
    r"|\d(?:[ ./-]{0,3}\d){4,}"  # 555 0100
)
# Only first on a line or after a colon: "born before January 2, 1962" is the form's.
WRITTEN_DATE = re.compile(
    r"(^|: *)(?:\d{1,2}(?:st|nd|rd|th)?[ ./-]*[^\W\d_]{3,9}[ .,/-]*\d{4}"
    r"|[^\W\d_]{3,9}\.? \d{1,2}(?:st|nd|rd|th)?,? \d{4})(?!\w)",
    re.M,
)
Rect = tuple[float, float, float, float]  # left, bottom, right, top
Found = tuple[str, Rect, str, int]  # Kind, place, label, one square per letter.


def hide(text: str) -> str:
    """Printed words without anything that looks like a person's own answer.

    A flat form may have been filled in before, and then answers are plain words.
    Give it the text as printed: cut or tidied text can hide what it was.
    """
    lines = (" ".join(line.split()) for line in text[:4000].splitlines())
    text = WRITTEN_DATE.sub(r"\1#", "\n".join(lines)).replace("\n", " ")
    # Emails first, or the digits in one get hidden and the rest of it stays.
    return PRIVATE.sub("#", EMAIL.sub("#", text)).strip()


@dataclass
class _Piece:
    kind: str  # text, tick or dots
    text: str
    rect: Rect
    row: int = 0


@dataclass
class _Cell:
    rect: Rect
    letters: list[tuple[str, Rect]] = field(default_factory=list)


def _lines(page: Any) -> tuple[list[Rect], list[Rect]]:
    """The lines drawn across and down."""
    across, down = [], []
    for item in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH], max_depth=4):
        left, low, right, high = item.get_bounds()
        if high - low < THIN:
            across.append((left, low, right, high))
        if right - left < THIN:
            down.append((left, low, right, high))
    return across, down


def _cell(x: float, y: float, across: list[Rect], down: list[Rect]) -> Rect | None:
    """The table cell around a point. A side without a line ends where the others do."""
    over = [(low + high) / 2 for a, low, b, high in across if a - 1 <= x <= b + 1]
    beside = [(a + b) / 2 for a, low, b, high in down if low - 1 <= y <= high + 1]
    top = min((line for line in over if line > y), default=None)
    bottom = max((line for line in over if line < y), default=None)
    right = min((line for line in beside if line > x), default=None)
    left = max((line for line in beside if line < x), default=None)
    if (top is None and bottom is None) or (left is None and right is None):
        return None
    rows = [r for r in across if r[0] - 1 <= x <= r[2] + 1]
    columns = [r for r in down if r[1] - 1 <= y <= r[3] + 1]
    if left is None:
        left = min(r[0] for r in rows)
    if right is None:
        right = max(r[2] for r in rows)
    if bottom is None:
        bottom = min(r[1] for r in columns)
    if top is None:
        top = max(r[3] for r in columns)
    return left, bottom, right, top


def _middle(rect: Rect) -> tuple[float, float]:
    return (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2


def _covers(rect: Rect, other: Rect) -> bool:
    x, y = _middle(other)
    return rect[0] < x < rect[2] and rect[1] < y < rect[3]


def _letters(page: Any) -> list[tuple[str, Rect]]:
    """Every letter and where it is. A square that's drawn or a picture counts as ☐."""
    text = page.get_textpage()
    found: list[tuple[str, Rect]] = []
    for index in range(text.count_chars()):
        letter = text.get_text_range(index, 1)
        if letter.strip():
            rect = text.get_charbox(index, loose=letter not in SQUARES)
            found.append(("-" if letter in "\x02\ufffe\xad" else letter, rect))
    kinds = [raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_IMAGE]
    for item in page.get_objects(filter=kinds, max_depth=4):
        rect = item.get_bounds()
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        square = 5 < width < 15 and 5 < height < 15 and abs(width - height) < 2
        if square and not any(_covers(rect, other) for _, other in found):
            found.append((SQUARES[0], rect))
    return found


def _cells(page: Any) -> list[_Cell]:
    """The letters of a page, by table cell. The rest of the page is one big cell."""
    across, down = _lines(page)
    rest = _Cell((0, 0, 0, 0))
    cells: list[_Cell] = []
    for letter, rect in _letters(page):
        x, y = _middle(rect)
        around = _cell(x, y, across, down)
        cell = rest
        if around:
            # Lines are drawn in pieces that don't meet exactly, hence the few points.
            for cell in cells:
                if all(abs(a - b) < 4 for a, b in zip(cell.rect, around, strict=True)):
                    break
            else:
                cell = _Cell(around)
                cells.append(cell)
        cell.letters.append((letter, rect))
    return [*cells, rest]


def _pieces(letters: list[tuple[str, Rect]]) -> list[_Piece]:
    """Letters in reading order, joined into words, ticks and dotted lines."""
    rows: list[list[tuple[str, Rect]]] = []
    last = 0.0
    for letter in sorted(letters, key=lambda x: -(x[1][1] + x[1][3])):
        middle = (letter[1][1] + letter[1][3]) / 2
        if not rows or last - middle > 5:
            rows.append([])
            last = middle
        rows[-1].append(letter)
    pieces: list[_Piece] = []
    for number, row in enumerate(rows):
        row.sort(key=lambda x: x[1][0])
        signs = [sign for sign, _ in row]
        for index, (sign, rect) in enumerate(row):
            dotted = "".join(signs[max(index - 1, 0) : index + 2])
            kind = "text"
            if sign in SQUARES:
                kind = "tick"
            elif sign in "…_" or (sign == "." and re.search(r"[.…]{2}", dotted)):
                kind = "dots"
            before = pieces[-1] if pieces and pieces[-1].row == number else None
            gap = rect[0] - before.rect[2] if before else 0
            if before and before.kind == kind != "tick" and gap < WIDE_GAP:
                space = " " if gap > (rect[3] - rect[1]) * 0.12 else ""
                before.text += space + sign
                old = before.rect
                before.rect = (
                    old[0],
                    min(old[1], rect[1]),
                    max(old[2], rect[2]),
                    max(old[3], rect[3]),
                )
            else:
                pieces.append(_Piece(kind, sign, rect, number))
    for piece in pieces:
        if piece.kind == "dots" and piece.rect[2] - piece.rect[0] < 25:
            piece.kind = "text"
        piece.text = hide(piece.text)
    return pieces


def _join(pieces: list[_Piece]) -> str:
    text = " ".join(piece.text for piece in pieces if piece.kind == "text")
    return hide(re.sub(r"(\w-) ", r"\1", text))


def _blank(cell: Rect, pieces: list[_Piece], index: int) -> Rect | None:
    """The room for an answer: beside the question, or under it if that fits more."""
    piece = pieces[index]
    row = [other for other in pieces if other.row == piece.row]
    later = [other for other in row if other.rect[0] > piece.rect[0]]
    low = min(other.rect[1] for other in row)
    under = [other.rect[3] for other in pieces if other.row > piece.row]
    floor = max(under, default=cell[1] + 1)
    end = later[0].rect[0] if later else cell[2]
    margin = min(other.rect[0] for other in pieces)
    start = margin if piece is row[0] else piece.rect[0]
    below = (start, floor, end - 3, low)
    beside = (piece.rect[2] + 3, piece.rect[1] - 1, end - 3, piece.rect[3] + 1)
    height, width = below[3] - below[1], beside[2] - beside[0]
    lines = max(int(height / 12), int(height >= 9))
    if lines * (below[2] - below[0]) > max(width * 1.5, 25):
        return below
    return beside if width > 25 else None


def _found(cell: _Cell) -> list[tuple[str, Rect, str]]:
    """Kind, place and label of everything to fill in, in one cell."""
    pieces = _pieces(cell.letters)
    table = cell.rect[2] > 0
    first = next((i for i, p in enumerate(pieces) if p.kind != "text"), len(pieces))
    question = _join(pieces[:first]) if table else ""  # The one ticks belong to.
    found: list[tuple[str, Rect, str]] = []
    start = 0  # Where the words of the current question begin.
    for index, piece in enumerate(pieces):
        after = pieces[index + 1] if index + 1 < len(pieces) else None
        ended = piece.text.endswith(":")
        if piece.kind == "text":
            words = _join(pieces[start : index + 1])
            answered = piece.text.endswith(".") or re.search(r":\s*\S", words)
            last = after is None and not found and not answered
            dots = after is not None and after.kind == "dots"
            # "Sex:" with tick squares after it needs no writing. "☐ Other:" does.
            ticks = after is not None and after.kind == "tick"
            own = start == 0 or pieces[start - 1].kind != "tick"
            wanted = table and not dots and not (ticks and own) and (ended or last)
            if wanted and (place := _blank(cell.rect, pieces, index)):
                more = "" if own else f" / above: {question[-110:]}"
                found.append(("text", place, f"question: {words[:170]}{more}"))
            if ended and own:
                question = words
            start = index + 1 if ended else start
            continue
        before = _join(pieces[start:index])[-60:]
        start = index + 1
        next_one = next(
            (i for i in range(start, len(pieces)) if pieces[i].kind != "text"),
            len(pieces),
        )
        words = _join(pieces[start:next_one])[:90]
        places = [("right", words), ("left", before), ("above", question[-110:])]
        if piece.kind == "dots":
            places = [("left", before), ("above", question[-110:])]
        label = " / ".join(f"{where}: {what}" for where, what in places if what)
        left, low, right, high = piece.rect
        if piece.kind == "dots":
            found.append(("text", (left, low, right, max(high, low + 12)), label))
        else:
            # A cross in a tiny square is a blob, so it may stick out like a pen's.
            x, y = _middle(piece.rect)
            half = max(right - left, high - low, 9) / 2 + 0.5
            found.append(("tick", (x - half, y - half, x + half, y + half), label))
    return found


def _numbers(*values: float) -> ArrayObject:
    return ArrayObject(FloatObject(round(value, 2)) for value in values)


def _look(writer: PdfWriter, width: float, height: float, on: bool) -> Any:
    """How a tick square looks: a cross, or nothing."""
    drawing = DecodedStreamObject()
    cross = f"0.9 w 1 1 m {width - 1:.2f} {height - 1:.2f} l S "
    cross += f"0.9 w 1 {height - 1:.2f} m {width - 1:.2f} 1 l S"
    drawing.set_data(cross.encode() if on else b"")
    drawing[NameObject("/Type")] = NameObject("/XObject")
    drawing[NameObject("/Subtype")] = NameObject("/Form")
    drawing[NameObject("/BBox")] = _numbers(0, 0, width, height)
    return writer._add_object(drawing)


def place(
    writer: PdfWriter,
    number: int,
    found: Iterable[Found],
    name: str = NAME,
) -> None:
    """Put boxes on a page: their kind, where they go, and their label."""
    root: Any = writer.root_object
    form = root.setdefault(NameObject("/AcroForm"), DictionaryObject()).get_object()
    fields = form.setdefault(NameObject("/Fields"), ArrayObject()).get_object()
    target: Any = writer.pages[number]
    notes = target.setdefault(NameObject("/Annots"), ArrayObject()).get_object()
    for index, (kind, rect, label, letters) in enumerate(found, 1):
        box = DictionaryObject()
        box[NameObject("/Type")] = NameObject("/Annot")
        box[NameObject("/Subtype")] = NameObject("/Widget")
        box[NameObject("/F")] = NumberObject(4)  # Also shows in print.
        box[NameObject("/Rect")] = _numbers(*rect)
        box[NameObject("/T")] = TextStringObject(f"{name}{number + 1}_{index}")
        box[NameObject("/TU")] = TextStringObject(label)
        if kind == "tick":
            size = rect[2] - rect[0], rect[3] - rect[1]
            looks = DictionaryObject()
            looks[NameObject("/Yes")] = _look(writer, *size, True)
            looks[NameObject("/Off")] = _look(writer, *size, False)
            box[NameObject("/FT")] = NameObject("/Btn")
            box[NameObject("/AS")] = NameObject("/Off")
            box[NameObject("/AP")] = DictionaryObject({NameObject("/N"): looks})
        else:
            many = rect[3] - rect[1] >= TWO_LINES
            box[NameObject("/FT")] = NameObject("/Tx")
            box[NameObject("/Ff")] = NumberObject(1 << 12 if many else 0)
            if letters:
                box[NameObject("/Ff")] = NumberObject(1 << 24)
                box[NameObject("/MaxLen")] = NumberObject(letters)
        reference = writer._add_object(box)
        notes.append(reference)
        fields.append(reference)


def add_boxes(path: Path, writer: PdfWriter) -> None:
    """Put boxes on the blanks of a flat PDF."""
    document = pdfium.PdfDocument(path)
    for number, page in enumerate(document):
        cells = _cells(page)
        printed = [r for c in cells for x, r in c.letters if x not in f"._…{SQUARES}"]
        found = [
            box
            for cell in cells
            for box in _found(cell)
            if box[0] == "tick" or not any(_covers(box[1], x) for x in printed)
        ]
        found.sort(key=lambda box: (-round(box[1][3] / 6), box[1][0]))
        place(writer, number, [(*box, 0) for box in found])
    document.close()

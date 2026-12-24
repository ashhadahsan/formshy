"""Read the boxes of a PDF form, and write a filled copy."""

import re
import secrets
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import wraps
from io import BytesIO
from pathlib import Path
from threading import RLock
from typing import Any, ParamSpec, TypeVar

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from pypdf import PdfReader, PdfWriter
from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS
from pypdf.errors import PyPdfError
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from .flat import add_boxes, hide

HIDDEN, NO_VIEW = 1 << 1, 1 << 5
READ_ONLY, MULTILINE, RADIO, PUSH = 1, 1 << 12, 1 << 15, 1 << 16
COMB = 1 << 24
FONT, SMALLEST = "/FormshyHelv", 4.5
HELVETICA = CORE_FONT_METRICS["Helvetica"]
_drawing = RLock()


P = ParamSpec("P")
R = TypeVar("R")


def alone(work: Callable[P, R]) -> Callable[P, R]:
    """One at a time: PDFium breaks when two threads use it."""

    @wraps(work)
    def wait(*args: P.args, **kwargs: P.kwargs) -> R:
        with _drawing:
            return work(*args, **kwargs)

    return wait


class FormError(Exception):
    """A problem the person can fix. Never holds a value from the form."""


@dataclass
class Box:
    id: str
    page: int
    name: str
    kind: str  # text, tick, radio, choice or signature
    label: str
    max_length: int = 0
    options: tuple[str, ...] = ()
    state: str = ""  # What a tick box is called inside the file when it's on.
    filled: bool = False
    lines: bool = False  # Room for more than one line.
    rect: tuple[float, ...] = ()


# 1,234.50 mustn't become 123450 to make it fit. A date like 03.02.90 isn't one.
CENTS = re.compile(r"\D*(?:\d+|\d{1,3}(?:\D\d{3})+)[.,]\d{1,2}\D*")


def tidy(text: object, limit: int = 140) -> str:
    """One short line, so a form can't fake extra lines in what the AI reads."""
    return re.sub(r"[\s.|…_\x00-\x1f\ufffe]+", " ", str(text or "")).strip()[:limit]


def _up(widget: Any, key: str) -> Any:
    """A field's setting, which may sit on a parent."""
    while widget is not None:
        if key in widget:
            return widget[key]
        widget = widget["/Parent"].get_object() if "/Parent" in widget else None
    return None


def _own_value(widget: Any) -> Any:
    """What's in a field itself, and not in one it sits under."""
    while widget is not None and "/V" not in widget and "/T" not in widget:
        widget = widget["/Parent"].get_object() if "/Parent" in widget else None
    return widget.get("/V") if widget is not None else None


def _name(widget: Any) -> str:
    parts: list[str] = []
    while widget is not None:
        if "/T" in widget:
            parts.append(str(widget["/T"]))
        widget = widget["/Parent"].get_object() if "/Parent" in widget else None
    return ".".join(reversed(parts))


def _around(text: Any, rect: list[float], tick: bool) -> str:
    """The words next to a box that has no label of its own."""
    x0, y0, x1, y1 = rect

    def words(left: float, bottom: float, right: float, top: float) -> str:
        found = text.get_text_bounded(left, bottom, right, top)
        return hide(found).strip()

    left = tidy(words(x0 - 260, y0 - 1, x0, y1 + 1)[-110:])
    above = tidy(words(x0 - 3, y1, max(x1, x0 + 200), y1 + 22)[:140])
    right = tidy(words(x1, y0 - 1, x1 + 230, y1 + 1)[:110]) if tick else ""
    places = (("right", right), ("left", left), ("above", above))
    return " / ".join(f"{where}: {what}" for where, what in places if what)


def _widgets(pages: Any) -> Iterator[tuple[int, int, Any]]:
    for page, content in enumerate(pages):
        for number, item in enumerate(content.get("/Annots") or [], 1):
            widget = item.get_object()
            if widget.get("/Subtype") == "/Widget":
                yield page, number, widget


def open_form(path: Path) -> PdfReader:
    if not path.is_file():
        raise FormError(f"There is no file at {path}.")
    try:
        reader = PdfReader(path)
        if not reader.pages:
            raise FormError("This PDF has no pages.")
        if next(_widgets(reader.pages), None) is None:
            writer = PdfWriter(clone_from=reader)
            add_boxes(path, writer)
            copy = BytesIO()
            writer.write(copy)
            reader = PdfReader(copy)
    except (PyPdfError, OSError) as error:
        raise FormError(
            "I can't open this file. It may be locked or not a PDF. If it's a photo, "
            "call choose_file, which takes those."
        ) from error
    return reader


@alone
def boxes(path: Path) -> list[Box]:
    """Every box a person could fill in, in page order. Never says what's in one."""
    reader = open_form(path)
    document = pdfium.PdfDocument(path)
    texts: dict[int, Any] = {}
    found: list[Box] = []
    for page, number, widget in _widgets(reader.pages):
        flags = int(_up(widget, "/Ff") or 0)
        rect = [float(x) for x in widget["/Rect"]]
        rect = [
            min(rect[0], rect[2]),
            min(rect[1], rect[3]),
            max(rect[0], rect[2]),
            max(rect[1], rect[3]),
        ]
        unseen = int(widget.get("/F", 0)) & (HIDDEN | NO_VIEW)
        if (
            unseen
            or flags & READ_ONLY
            or rect[2] - rect[0] < 2
            or rect[3] - rect[1] < 2
        ):
            continue
        what, state = _up(widget, "/FT"), ""
        options: tuple[str, ...] = ()
        if what == "/Btn" and not flags & PUSH:
            kind = "radio" if flags & RADIO else "tick"
            looks = widget.get("/AP", {}).get("/N", {})
            state = next((str(x) for x in looks if x != "/Off"), "")
            if not state:
                continue
        elif what == "/Tx":
            kind = "text"
        elif what == "/Ch":
            kind = "choice"
            options = tuple(
                str(x[1] if isinstance(x, ArrayObject) else x)
                for x in _up(widget, "/Opt") or []
            )
        elif what == "/Sig" and not _up(widget, "/V"):
            kind = "signature"
        else:
            continue
        label = tidy(hide(str(_up(widget, "/TU") or "")), 1000)
        if len(label) > 220:  # The end often holds the actual question.
            label = f"{label[:70]} [...] {label[-145:]}"
        if not label:
            if page not in texts:
                texts[page] = document[page].get_textpage()
            label = _around(texts[page], rect, bool(state))
            # What the form's maker called it. Often telling, sometimes just f1_01.
            called = tidy(re.sub(r"\[\d+\]", "", _name(widget)).split("#")[-1], 200)
            if re.search(r"[^\W\d_]{3}", called):
                label = f"{label} / name: {called[-50:]}".removeprefix(" / ")
        value = _own_value(widget)
        found.append(
            Box(
                id=f"p{page + 1}-{number}",
                page=page + 1,
                name=_name(widget),
                kind=kind,
                label=label,
                max_length=int(_up(widget, "/MaxLen") or 0),
                options=options,
                state=state,
                filled=bool(value) and value != "/Off" and str(value).strip() != "",
                lines=kind == "text" and bool(flags & MULTILINE),
                rect=tuple(rect),
            )
        )
    document.close()
    if not found:
        raise FormError(
            "I found nothing to fill in on this PDF. It's probably a scan or a photo, "
            "so call look_at_form and then add_boxes."
        )
    return found


def _fit(box: Box, value: str) -> str:
    """The value as it goes into the box, or an error that doesn't repeat it."""
    if box.kind in ("tick", "radio"):
        if value.lower() not in ("yes", "no"):
            raise FormError("a tick box takes yes or no")
        return box.state if value.lower() == "yes" else ""
    if box.kind == "choice" and box.options:
        for option in box.options:
            if tidy(option).lower() == tidy(value).lower():
                return option
        raise FormError("not one of the choices")
    if box.max_length and len(value) > box.max_length and not CENTS.fullmatch(value):
        value = re.sub(r"\W|_", "", value)  # 123-45-6789 in a box for 9 digits.
    if box.max_length and len(value) > box.max_length:
        raise FormError(f"too long, it only fits {box.max_length} characters")
    try:
        value.encode("cp1252")
    except UnicodeEncodeError:
        raise FormError("has letters I can't write in a PDF yet") from None
    return value


def _defuse(writer: PdfWriter) -> None:
    """Take out everything that runs by itself or sends the form somewhere."""
    root: Any = writer.root_object
    names = root.get("/Names")
    form: Any = root.get("/AcroForm")
    form = form.get_object() if form else {}  # A form to sign may have no boxes.
    for holder, key in (
        (root, "/OpenAction"),
        (root, "/AA"),
        (root, "/Perms"),
        (names.get_object() if names else {}, "/JavaScript"),
        (form, "/CO"),
        # Government forms carry a second copy of the form, and a seal that breaks
        # when the file changes. Readers would show those, not what we fill in.
        (form, "/XFA"),
    ):
        holder.pop(key, None)
    for page in writer.pages:
        page.pop("/AA", None)
        for item in page.get("/Annots") or []:
            field: Any = item.get_object()
            is_link = field.get("/Subtype") == "/Link"
            while field is not None:
                field.pop("/AA", None)
                action = field.get("/A")
                kind = action.get_object().get("/S") if action else None
                if action and not (is_link and kind in ("/URI", "/GoTo")):
                    field.pop("/A")
                parent = field.get("/Parent")
                field = parent.get_object() if parent and not is_link else None


def _width(text: str) -> float:
    """How wide a text is in Helvetica, at size 1."""
    widths = HELVETICA.character_widths
    return sum(widths.get(x, widths["default"]) for x in text) / 1000


def _lay_out(text: str, width: float, height: float, lines: bool) -> tuple[str, float]:
    """The text, split into lines if the box takes them, and a size that fits."""
    width, height = width - 5, height - 2
    if not lines:
        size = min(11.0, height * 0.8, width / max(_width(text), 0.01))
        return text, round(size, 1)
    size = 10.5
    while size > SMALLEST:
        rows = [""]
        for word in text.split():
            longer = f"{rows[-1]} {word}".strip()
            if _width(longer) * size <= width or not rows[-1]:
                rows[-1] = longer
            else:
                rows.append(word)
        fits_across = all(_width(row) * size <= width for row in rows)
        if fits_across and len(rows) * size * 1.4 <= height:
            return "\n".join(rows), size
        size -= 0.5
    return _lay_out(text, width + 5, height + 2, False)


def _prepare(writer: PdfWriter, values: dict[str, str]) -> set[str]:
    """Give each text box our own font, at a size that fits what goes in it.

    A form's own font may lack the letters, and then readers draw nonsense. Changes
    values to have line breaks. Returns the fields where the text can't fit.
    """
    form: Any = writer.root_object["/AcroForm"].get_object()
    fonts: Any = form.setdefault(NameObject("/DR"), DictionaryObject()).get_object()
    fonts = fonts.setdefault(NameObject("/Font"), DictionaryObject()).get_object()
    font = {"Type": "Font", "Subtype": "Type1", "BaseFont": "Helvetica"}
    font["Encoding"] = "WinAnsiEncoding"
    fonts[NameObject(FONT)] = writer._add_object(
        DictionaryObject(
            {NameObject(f"/{k}"): NameObject(f"/{v}") for k, v in font.items()}
        )
    )
    too_long = set()
    for _, _, widget in _widgets(writer.pages):
        name = _name(widget)
        if name not in values or _up(widget, "/FT") == "/Btn":
            continue
        flags = int(_up(widget, "/Ff") or 0)
        x0, y0, x1, y1 = (float(x) for x in widget["/Rect"])
        width, height = abs(x1 - x0), abs(y1 - y0)
        if flags & COMB and (most := _up(widget, "/MaxLen")):
            # pypdf only looks on the box itself, and piles up the letters without it.
            widget[NameObject("/MaxLen")] = NumberObject(most)
            size = round(min(11.0, height * 0.75), 1)
        else:
            lines = bool(flags & MULTILINE)
            values[name], size = _lay_out(values[name], width, height, lines)
        if size < SMALLEST:
            too_long.add(name)
        widget[NameObject("/DA")] = TextStringObject(f"{FONT} {size} Tf 0 g")
    return too_long


def _put(writer: PdfWriter, values: dict[str, str]) -> None:
    """Write each value in its own field and no other.

    pypdf also fills a field like "spouse.name" when it's given one for "name". So for
    a moment every field that gets a value has a name nothing else can have.
    """
    targets = [(w, name) for _, _, w in _widgets(writer.pages) if (name := _name(w))]
    renamed: dict[int, tuple[Any, Any]] = {}
    for widget, name in targets:
        if name in values:
            field = widget
            while "/T" not in field:
                field = field["/Parent"].get_object()
            if id(field) not in renamed:
                renamed[id(field)] = field, field["/T"]
                unique = TextStringObject(f"formshy-{secrets.token_hex(16)}")
                field[NameObject("/T")] = unique
    ready = {_name(widget): values[name] for widget, name in targets if name in values}
    writer.update_page_form_field_values(
        list(writer.pages), ready, auto_regenerate=False
    )
    for field, name in renamed.values():
        field[NameObject("/T")] = name


def _misdrawn(data: bytes, known: dict[str, Box], values: dict[str, str]) -> list[str]:
    """The boxes where a reader would show something else than what was filled in."""
    wrong = []
    document = pdfium.PdfDocument(data)
    document.init_forms()
    places = {
        f"p{page + 1}-{number}": [float(x) for x in widget["/Rect"]]
        for page, number, widget in _widgets(PdfReader(BytesIO(data)).pages)
    }
    pages: dict[int, Any] = {}
    letters: dict[int, list[tuple[float, ...]]] = {}
    for key, value in values.items():
        page = known[key].page - 1
        if page not in pages:
            document[page].flatten()  # Turns the boxes into ordinary text.
            text = pages[page] = document[page].get_textpage()
            letters[page] = [
                text.get_charbox(i, loose=True)
                for i in range(text.count_chars())
                if text.get_text_range(i, 1).strip()
            ]
        x0, y0, x1, y1 = places[key]
        x0, x1 = min(x0, x1) - 1, max(x0, x1) + 1
        y0, y1 = min(y0, y1) - 2, max(y0, y1) + 2
        seen = re.sub(r"\s", "", pages[page].get_text_bounded(x0, y0, x1, y1))
        wanted = re.sub(r"\s", "", value)
        # Letters on top of each other read fine, so count the places they start.
        starts = {
            (round(left, 1), round(low))
            for left, low, right, high in letters[page]
            if x0 <= (left + right) / 2 <= x1 and y0 <= (low + high) / 2 <= y1
        }
        if wanted not in seen or len(starts) < len(wanted):
            wrong.append(key)
    document.close()
    return wrong


def free(folder: Path, name: str, end: str = "") -> Path:
    """A path nothing exists at yet."""
    path, number = folder / f"{name}{end}", 2
    while path.exists():
        path, number = folder / f"{name} {number}{end}", number + 1
    return path


@dataclass
class Blank:
    """A form that was opened once and can be filled in many times."""

    boxes: dict[str, Box]
    data: bytes


def values(path: Path) -> dict[str, str]:
    """What a form already says, by box. Only for the person's own page."""
    found = {}
    for page, number, widget in _widgets(open_form(path).pages):
        value = str(widget.get("/AS") if "/AS" in widget else _own_value(widget) or "")
        if "/AS" in widget:
            value = "" if value == "/Off" else "yes"
        if value.strip():
            found[f"p{page + 1}-{number}"] = value
    return found


@alone
def blank_of(path: Path) -> Blank:
    known = {box.id: box for box in boxes(path)}
    writer = PdfWriter(clone_from=open_form(path))
    _defuse(writer)
    data = BytesIO()
    writer.write(data)
    return Blank(known, data.getvalue())


def write(blank: Blank, answers: dict[str, str], out: Path) -> dict[str, str]:
    """Write a filled copy. Returns what went wrong, by box."""
    data, problems = filled(blank, answers)
    out.touch(mode=0o600)
    out.write_bytes(data)
    return problems


@alone
def filled(blank: Blank, answers: dict[str, str]) -> tuple[bytes, dict[str, str]]:
    """A filled copy, and what went wrong, by box."""
    known = blank.boxes
    values: dict[str, str] = {}
    problems: dict[str, str] = {}
    texts: dict[str, str] = {}
    for key, value in answers.items():
        box = known[key]
        try:
            fitted = _fit(box, value)
        except FormError as error:
            problems[key] = str(error)
            continue
        if fitted:
            values[box.name] = fitted
            if box.kind == "text":
                texts[key] = fitted
        elif box.filled:  # The person took out what was there.
            empty = "/Off" if box.kind in ("tick", "radio") else ""
            values.setdefault(box.name, empty)

    writer = PdfWriter(clone_from=PdfReader(BytesIO(blank.data)))
    for name in _prepare(writer, values):
        del values[name]
        for key in [key for key in texts if known[key].name == name]:
            del texts[key]
            problems[key] = "too long to be readable in this box"
    _put(writer, values)
    out = BytesIO()
    writer.write(out)
    for key in _misdrawn(out.getvalue(), known, texts):
        problems[key] = "filled in, but it may not show correctly, so check this one"
    return out.getvalue(), problems

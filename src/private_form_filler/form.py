"""Read the boxes of a PDF form, and write a filled copy."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium  # type: ignore[import-untyped]
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError
from pypdf.generic import ArrayObject

HIDDEN, NO_VIEW = 1 << 1, 1 << 5
READ_ONLY, RADIO, PUSH = 1, 1 << 15, 1 << 16


class FormError(Exception):
    """A problem the person can fix. Never holds a value from the form."""


@dataclass
class Box:
    id: str
    page: int
    name: str
    kind: str  # text, tick, radio or choice
    label: str
    max_length: int = 0
    options: tuple[str, ...] = ()
    state: str = ""  # What a tick box is called inside the file when it's on.
    filled: bool = False


def _tidy(text: object, limit: int = 140) -> str:
    """One short line, so a form can't fake extra lines in what the AI reads."""
    return re.sub(r"[\s.|…_\x00-\x1f\ufffe]+", " ", str(text or "")).strip()[:limit]


def _up(widget: Any, key: str) -> Any:
    """A field's setting, which may sit on a parent."""
    while widget is not None:
        if key in widget:
            return widget[key]
        widget = widget["/Parent"].get_object() if "/Parent" in widget else None
    return None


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
        return re.sub(r"\s+", " ", found).strip()

    left = _tidy(words(x0 - 260, y0 - 1, x0, y1 + 1)[-110:])
    above = _tidy(words(x0 - 3, y1, max(x1, x0 + 200), y1 + 22)[:140])
    right = _tidy(words(x1, y0 - 1, x1 + 230, y1 + 1)[:110]) if tick else ""
    places = (("right", right), ("left", left), ("above", above))
    return " / ".join(f"{where}: {what}" for where, what in places if what)


def _widgets(pages: Any) -> Iterator[tuple[int, int, Any]]:
    for page, content in enumerate(pages):
        for number, item in enumerate(content.get("/Annots") or [], 1):
            widget = item.get_object()
            if widget.get("/Subtype") == "/Widget":
                yield page, number, widget


def _open(path: Path) -> PdfReader:
    if not path.is_file():
        raise FormError(f"There is no file at {path}.")
    try:
        reader = PdfReader(path)
        if not reader.pages:
            raise FormError("This PDF has no pages.")
    except (PyPdfError, OSError) as error:
        raise FormError(
            "I can't open this file. It may be locked or not a PDF."
        ) from error
    return reader


def boxes(path: Path) -> list[Box]:
    """Every box a person could fill in, in page order. Never says what's in one."""
    reader = _open(path)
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
        else:
            continue
        label = _tidy(_up(widget, "/TU"), 1000)
        if len(label) > 220:  # The end often holds the actual question.
            label = f"{label[:70]} [...] {label[-145:]}"
        if not label:
            if page not in texts:
                texts[page] = document[page].get_textpage()
            label = _around(texts[page], rect, bool(state))
        value = _up(widget, "/V")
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
            )
        )
    document.close()
    if not found:
        raise FormError(
            "This PDF has no boxes to fill in. It's probably a scan or a flat page, "
            "and I can't fill those yet."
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
            if option.strip().lower() == value.lower():
                return option
        raise FormError("not one of the choices")
    if box.max_length and len(value) > box.max_length:
        value = re.sub(r"\W|_", "", value)  # 123-45-6789 in a box for 9 digits.
        if len(value) > box.max_length:
            raise FormError(f"too long, it only fits {box.max_length} characters")
    try:
        value.encode("cp1252")
    except UnicodeEncodeError:
        raise FormError("has letters I can't write in a PDF yet") from None
    return value


def fill(path: Path, answers: dict[str, str]) -> tuple[Path, dict[str, str]]:
    """Write a filled copy next to the form. Returns it, and what didn't fit."""
    known = {box.id: box for box in boxes(path)}
    values: dict[int, dict[str, str]] = {}
    problems: dict[str, str] = {}
    for key, value in answers.items():
        box = known.get(key)
        if box is None:
            problems[key] = "there is no such box"
            continue
        try:
            fitted = _fit(box, value)
        except FormError as error:
            problems[key] = str(error)
            continue
        if fitted:
            values.setdefault(box.page - 1, {})[box.name] = fitted

    writer = PdfWriter(clone_from=_open(path))
    form: Any = writer.root_object["/AcroForm"].get_object()
    # Government forms carry a second copy of the form, and a seal that breaks when
    # the file changes. Readers would show those instead of what we fill in.
    form.pop("/XFA", None)
    writer.root_object.pop("/Perms", None)
    for page, fields in values.items():
        writer.update_page_form_field_values(
            writer.pages[page],
            fields,
            auto_regenerate=False,
        )
    out = path.with_name(f"{path.stem} - filled.pdf")
    number = 2
    while out.exists():
        out = path.with_name(f"{path.stem} - filled {number}.pdf")
        number += 1
    out.touch(mode=0o600)
    writer.write(out)
    return out, problems

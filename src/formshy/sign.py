"""Put the person's signature on a form.

Only a click on the private page gets here. The AI can open that page and suggest
where the signature goes, and that's all it can do.
"""

import ctypes
import re
import struct
import unicodedata
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Self

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pypdfium2.raw as raw  # type: ignore[import-untyped]
from pydantic import Base64Bytes, BaseModel, ConfigDict, Field, model_validator
from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.errors import PyPdfError
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    RectangleObject,
    StreamObject,
)
from pypdf.generic._font import Font

from . import letters
from .form import FormError, _defuse, _own_value, _up, _widgets, alone, free

SHARP = 1100  # How many dots wide the person sees a page.
FINE = 10_000
DATE_SIZE = 11
Point = tuple[float, float]
_Fonts = dict[str, Font]


class Ink(BaseModel):
    """A signature: how dark each dot is, from the top left. Never a picture file."""

    width: int = Field(ge=1, le=1000)
    height: int = Field(ge=1, le=1000)
    dots: Base64Bytes

    @model_validator(mode="after")
    def _whole(self) -> Self:
        if len(self.dots) != self.width * self.height or not any(self.dots):
            raise ValueError("not a signature")
        return self


class Mark(BaseModel):
    """A signature or a date on a page, by its bottom left as the person sees it."""

    model_config = ConfigDict(allow_inf_nan=False)
    page: int = Field(ge=1)
    x: float = Field(ge=-1000, le=20_000)
    y: float = Field(ge=-1000, le=20_000)
    width: float = Field(default=0, ge=0, le=2000)
    text: str = Field(default="", max_length=100)


@dataclass
class Page:
    """A page as the person sees it, and how that maps to the page in the file."""

    picture: bytes
    width: float
    height: float
    corner: Point  # The top left. A page can be turned or cut, so it isn't obvious.
    across: Point
    down: Point
    dots: int = 0  # How wide the picture is.
    of: int = 1  # How many pages there are.

    def inside(self, x: float, y: float) -> Point:
        (a, b), (c, d) = self.across, self.down
        return self.corner[0] + a * x + c * y, self.corner[1] + b * x + d * y

    def seen(self, rect: Iterable[Any]) -> tuple[float, float, float, float]:
        """Left, top, right and bottom of a box, as the person sees it."""
        x0, y0, x1, y1 = (float(value) for value in rect)
        points = []
        for x, y in ((x0, y0), (x1, y1)):
            x, y = x - self.corner[0], y - self.corner[1]
            (a, b), (c, d) = self.across, self.down
            points.append((a * x + b * y, c * x + d * y))
        (x0, y0), (x1, y1) = points
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


@dataclass(eq=False)
class Signing:
    """One form that's waiting for the person's signature."""

    data: bytes  # The form as they see it.
    pages: list[Page]
    path: Path | None = None  # Where it comes from, unless it's only in memory.
    places: list[dict[str, float]] = field(default_factory=list)
    first: int = 1
    folder: Path = Path()  # Where the signed copy goes, and its name.
    stem: str = "form"
    out: Path | None = None
    kept: Path | None = None  # The copy they saved without signing.
    problem: str = ""


def _png(width: int, height: int, stride: int, dots: bytes) -> bytes:
    rows = (dots[i * stride : i * stride + width * 3] for i in range(height))
    parts = {
        b"IHDR": struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
        b"IDAT": zlib.compress(b"".join(b"\0" + row for row in rows), 2),
        b"IEND": b"",
    }
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(what)) + kind + what
        + struct.pack(">I", zlib.crc32(kind + what))
        for kind, what in parts.items()
    )  # fmt: skip


def _page(page: Any, area: int) -> Page:
    width, height = page.get_size()

    def at(x: int, y: int) -> Point:
        found = ctypes.c_double(), ctypes.c_double()
        raw.FPDF_DeviceToPage(page, 0, 0, FINE, FINE, 0, x, y, *found)
        return found[0].value, found[1].value

    corner, right, low = at(0, 0), at(FINE, 0), at(0, FINE)
    scale = min(SHARP / width, 3 * SHARP / height)
    if area:
        scale = (area / (width * height)) ** 0.5
    bitmap = page.render(scale=scale, rev_byteorder=True)
    dots = bytes(bitmap.buffer)
    return Page(
        picture=_png(bitmap.width, bitmap.height, bitmap.stride, dots),
        width=width,
        height=height,
        corner=corner,
        across=((right[0] - corner[0]) / width, (right[1] - corner[1]) / width),
        down=((low[0] - corner[0]) / height, (low[1] - corner[1]) / height),
        dots=bitmap.width,
    )


@alone
def prepare(
    source: Path | bytes,
    boxes: Iterable[str] = (),
    first: int = 1,
    only: int = 0,
    area: int = 0,
) -> Signing:
    """Draw every page for the person to check, with the signature at these boxes.

    All of it now, because the PDF library can't be used by two threads at once.
    """
    path = source if isinstance(source, Path) else None
    if path and not path.is_file():
        raise FormError(f"There is no file at {path}.")
    try:
        # Read once: what they check is what gets signed, also if the file changes.
        data = path.read_bytes() if path else bytes(source)
        reader = PdfReader(BytesIO(data))
        widgets = {f"p{n + 1}-{k}": (n, w) for n, k, w in _widgets(reader.pages)}
        if any(_up(w, "/FT") == "/Sig" and _up(w, "/V") for _, w in widgets.values()):
            raise FormError(
                "This PDF already has a digital signature, and any change breaks it. "
                "It has to be signed in the program that is meant for it."
            )
        document = pdfium.PdfDocument(data)
        document.init_forms()
        count = len(document)
        wanted = range(count) if not only else [only - 1] if only <= count else []
        pages = [_page(document[number], area) for number in wanted]
        document.close()
        for page in pages:
            page.of = count
        if not pages:
            raise FormError(f"The last page is {count}.")
    except (PyPdfError, pdfium.PdfiumError, OSError) as error:
        raise FormError(
            "I can't open this file. It may be locked or not a PDF."
        ) from error
    job = Signing(data, pages, path=path, first=min(first, len(pages)))
    if path:
        job.folder, job.stem = path.parent, re.sub(r" - filled( \d+)?$", "", path.stem)
    for box in boxes:
        number, widget = widgets[box]
        x0, y0, x1, y1 = pages[number].seen(widget["/Rect"])
        # A box can be one line high, and a signature that small is a smudge.
        tall = min(max(y1 - y0, 24.0), 40.0)
        place = {"page": number + 1, "x": x0 + 3, "y": y1 - 1}
        job.places.append({**place, "width": min(x1 - x0 - 6, 170.0), "height": tall})
    if job.places:
        job.first = int(job.places[0]["page"])
    return job


def _numbers(*values: float) -> str:
    return " ".join(f"{value:.4f}" for value in values)


def draw_on(
    writer: PdfWriter,
    page: Any,
    what: bytes,
    images: dict[str, Any] | None = None,
    fonts: DictionaryObject | None = None,
) -> None:
    """Draw on top of a page. The font is /FHelv, next to the ones that are given."""
    font = {"Type": "Font", "Subtype": "Type1", "BaseFont": "Helvetica"}
    font["Encoding"] = "WinAnsiEncoding"
    helvetica = DictionaryObject(
        {NameObject(f"/{k}"): NameObject(f"/{v}") for k, v in font.items()}
    )
    drawing = DecodedStreamObject()
    drawing.set_data(what)
    layer = PageObject.create_blank_page(width=1, height=1)
    layer.mediabox = RectangleObject(tuple(page.mediabox))
    layer[NameObject("/Contents")] = writer._add_object(drawing)
    layer[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/XObject"): DictionaryObject(
                {NameObject(name): image for name, image in (images or {}).items()}
            ),
            NameObject("/Font"): DictionaryObject(
                {NameObject("/FHelv"): writer._add_object(helvetica), **(fonts or {})}
            ),
        }
    )
    page.merge_page(layer)


def _picture(writer: PdfWriter, ink: Ink) -> Any:
    """The signature in black, see-through where there is no ink."""

    def image(space: str, width: int, height: int, dots: bytes) -> StreamObject:
        stream = DecodedStreamObject()
        stream.set_data(dots)
        names = {"Type": "XObject", "Subtype": "Image", "ColorSpace": space}
        for key, name in names.items():
            stream[NameObject(f"/{key}")] = NameObject(f"/{name}")
        numbers = {"Width": width, "Height": height, "BitsPerComponent": 8}
        for key, number in numbers.items():
            stream[NameObject(f"/{key}")] = NumberObject(number)
        return stream.flate_encode()

    black = image("DeviceGray", ink.width, ink.height, bytes(len(ink.dots)))
    see_through = image("DeviceGray", ink.width, ink.height, ink.dots)
    black[NameObject("/SMask")] = writer._add_object(see_through)
    return writer._add_object(black)


def _embed(writer: PdfWriter, marks: list[Mark], fonts: DictionaryObject) -> _Fonts:
    """Our own fonts, for typed text that Helvetica doesn't have the letters for."""
    texts: dict[str, str] = {}
    for mark in marks:
        text = unicodedata.normalize("NFC", mark.text)
        if (name := letters.font_for(text)) is None:
            raise FormError("The text has letters I can't write yet.")
        if name:
            texts[name] = texts.get(name, "") + text
    return {x: letters.embed(writer, fonts, x, text) for x, text in texts.items()}


def _layer(page: Page, ink: Ink, marks: list[Mark], fonts: _Fonts) -> bytes:
    """What to draw on one page."""
    (a, b), (c, d) = page.across, page.down
    parts = []
    for mark in marks:
        x, y = page.inside(mark.x, mark.y)
        if mark.text:
            text = unicodedata.normalize("NFC", mark.text)
            if name := letters.font_for(text):
                codes = letters.codes(fonts[name], text)
            else:
                name, codes = "FHelv", text.encode("cp1252").hex()
            place = _numbers(a, b, -c, -d, x, y)
            parts.append(f"BT /{name} {DATE_SIZE} Tf 0 g {place} Tm <{codes}> Tj ET")
        else:
            wide, tall = mark.width, mark.width * ink.height / ink.width
            place = _numbers(a * wide, b * wide, -c * tall, -d * tall, x, y)
            parts.append(f"q {place} cm /FInk Do Q")
    return "\n".join(parts).encode()


def _make_room(target: Any, page: Page, ink: Ink, marks: list[Mark]) -> None:
    """Take out the empty box under each signature, which may be drawn over it."""
    for mark in (mark for mark in marks if not mark.text):
        x, y = mark.x + mark.width / 2, mark.y - mark.width * ink.height / ink.width / 2
        kept = ArrayObject()
        for item in target.get("/Annots") or []:
            widget = item.get_object()
            x0, y0, x1, y1 = page.seen(widget.get("/Rect") or (0, 0, 0, 0))
            under = x0 < x < x1 and y0 < y < y1 and widget.get("/Subtype") == "/Widget"
            if not (under and _up(widget, "/FT") != "/Btn" and not _own_value(widget)):
                kept.append(item)
        target[NameObject("/Annots")] = kept


def sign(job: Signing, ink: Ink, marks: list[Mark]) -> None:
    """Write a signed copy next to the form. Its answers can't be changed any more."""
    if not any(not mark.text and mark.width for mark in marks):
        raise FormError("There was no signature on any page.")
    if any(mark.page > len(job.pages) for mark in marks):
        raise FormError("There is no such page.")
    writer = PdfWriter(clone_from=PdfReader(BytesIO(job.data)))
    _defuse(writer)
    picture, embedded = _picture(writer, ink), DictionaryObject()
    fonts = _embed(writer, marks, embedded)
    for number, page in enumerate(job.pages, 1):
        if not (here := [mark for mark in marks if mark.page == number]):
            continue
        target = writer.pages[number - 1]
        _make_room(target, page, ink, here)
        what = _layer(page, ink, here, fonts)
        draw_on(writer, target, what, {"/FInk": picture}, embedded)
    for _, _, widget in _widgets(writer.pages):
        fixed: Any = widget
        while fixed is not None:
            fixed[NameObject("/Ff")] = NumberObject(int(_up(fixed, "/Ff") or 0) | 1)
            fixed = fixed["/Parent"].get_object() if "/Parent" in fixed else None
    out = free(job.folder, f"{job.stem} - signed", ".pdf")
    out.touch(mode=0o600)
    writer.write(out)
    job.out = out

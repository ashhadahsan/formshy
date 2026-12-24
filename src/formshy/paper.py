"""Forms on paper: make a PDF of photos, show the AI an empty page, and add the boxes
it finds there. The AI sees a page only after the person says that it may.
"""

import hashlib
import re
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    EncodedStreamObject,
    NameObject,
    NumberObject,
)

from . import flat
from .form import Box, FormError, alone, free, open_form
from .sign import Page, draw_on, prepare

A4 = 595.0, 842.0
NAME = "placed_"  # What the boxes the AI adds are called.
SEEN = 1_150_000  # Dots in a picture. A bigger one gets shrunk before the AI sees it.
SIZE = re.compile(rb"\xff[\xc0-\xc2]..\x08(..)(..)([\x01\x03])", re.S)


class Spot(BaseModel):
    """A place for an answer, as the AI sees it in the picture of the page."""

    kind: Literal["text", "tick"]
    label: str = Field(
        max_length=300, description="The question, or the words of a tick"
    )
    left: float
    top: float
    right: float
    bottom: float
    letters: int = Field(
        default=0,
        ge=0,
        le=60,
        description="Only if the paper has one little square per letter: how many",
    )


def pdf_of(photos: list[bytes]) -> bytes:
    """One page for each JPEG."""
    writer = PdfWriter()
    for photo in photos:
        found = SIZE.search(photo)
        if not photo.startswith(b"\xff\xd8") or not found:
            raise FormError("I can't read that picture.")
        high, wide = (int.from_bytes(found[n]) for n in (1, 2))
        if not (high and wide):
            raise FormError("I can't read that picture.")
        scale = min(A4[0] / wide, A4[1] / high) if high >= wide else A4[1] / wide
        width, height = wide * scale, high * scale
        image = EncodedStreamObject()
        image._data = photo
        names = {"Type": "XObject", "Subtype": "Image", "Filter": "DCTDecode"}
        names["ColorSpace"] = "DeviceRGB" if found[3] == b"\x03" else "DeviceGray"
        for key, name in names.items():
            image[NameObject(f"/{key}")] = NameObject(f"/{name}")
        for key, number in (("Width", wide), ("Height", high), ("BitsPerComponent", 8)):
            image[NameObject(f"/{key}")] = NumberObject(number)
        page = writer.add_blank_page(width, height)
        draw_on(
            writer,
            page,
            f"q {width:.2f} 0 0 {height:.2f} 0 0 cm /FPhoto Do Q".encode(),
            {"/FPhoto": writer._add_object(image)},
        )
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def mark(path: Path) -> list[str]:
    """What the person says yes to: the AI may look at exactly this file."""
    return ["\0look", hashlib.sha256(path.read_bytes()).hexdigest()]


@alone
def picture(path: Path, boxes: Iterable[Box], number: int, folder: Path) -> Page:
    """A page as the AI sees it, with the number of each box in red."""
    writer = PdfWriter(clone_from=PdfReader(path))
    if number > len(writer.pages):
        raise FormError(f"The last page is {len(writer.pages)}.")
    parts = ["0.85 0 0 rg 0.85 0 0 RG 0.6 w"]
    for box in boxes:
        if box.page == number:
            x0, y0, x1, y1 = box.rect
            tag = box.id.partition("-")[2].encode().hex()
            parts.append(f"{x0:.1f} {y0:.1f} {x1 - x0:.1f} {y1 - y0:.1f} re S")
            place = f"{x0 + 1:.1f} {max(y0 + 1.5, y1 - 7):.1f}"
            parts.append(f"BT /FHelv 6.5 Tf {place} Td <{tag}> Tj ET")
    draw_on(writer, writer.pages[number - 1], "\n".join(parts).encode())
    copy = free(folder, "look")
    copy.touch(mode=0o600)
    try:
        writer.write(copy)
        return prepare(copy, only=number, area=SEEN).pages[0]
    finally:
        copy.unlink()


@alone
def add(path: Path, number: int, spots: list[Spot], out: Path) -> None:
    """Write a copy with boxes at these places, instead of any added there before."""
    page = prepare(path, only=number, area=SEEN).pages[0]
    scale = page.width / page.dots
    found: list[flat.Found] = []
    for spot in spots:
        left, right = sorted((spot.left * scale, spot.right * scale))
        top, bottom = sorted((spot.top * scale, spot.bottom * scale))
        if not (0 <= left < right <= page.width and 0 <= top < bottom <= page.height):
            raise FormError(f"{spot.label[:40]!r} isn't inside the picture.")
        corners = page.inside(left, bottom), page.inside(right, top)
        (x0, x1), (y0, y1) = (sorted(values) for values in zip(*corners, strict=True))
        found.append((spot.kind, (x0, y0, x1, y1), spot.label, spot.letters))
    writer = PdfWriter(clone_from=open_form(path))
    target = writer.pages[number - 1]
    if notes := target.get("/Annots"):
        kept = [x for x in notes if NAME not in str(x.get_object().get("/T"))]
        target[NameObject("/Annots")] = ArrayObject(kept)
    flat.place(writer, number - 1, found, NAME)
    out.touch(mode=0o600)
    writer.write(out)

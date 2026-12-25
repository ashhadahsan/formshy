"""Letters that a PDF's usual font doesn't have, like the ones in Łukasz and محمد.

The usual font is Helvetica, which every reader brings along. For anything else, the
letters that are needed go into the PDF, from a font that comes with Formshy. A text
is written in one font, so that a name doesn't change its looks halfway.
"""

import unicodedata
from functools import cache
from io import BytesIO
from itertools import groupby
from pathlib import Path

from fontTools import subset  # type: ignore[import-untyped]
from fontTools.ttLib import TTFont  # type: ignore[import-untyped]
from pypdf import PdfWriter
from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS
from pypdf.generic import DictionaryObject, NameObject
from pypdf.generic._font import Font

DATA = Path(__file__).with_name("data")
HELVETICA = CORE_FONT_METRICS["Helvetica"]
# The first has Arabic and Urdu, and the second Greek, Cyrillic, Hebrew and Vietnamese.
OURS = ("NotoSansArabic", "DejaVuSans")
LAM, ALEFS, STRETCH = "\u0644", "\u0622\u0623\u0625\u0627", "\u0640"
MIRRORED = str.maketrans("()[]{}<>«»", ")(][}{><»«")


def usual(text: str) -> bool:
    """Whether Helvetica has every letter."""
    try:
        text.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


@cache
def _widths(name: str) -> dict[str, float]:
    """Every letter in one of our fonts, and how wide it is at size 1."""
    with TTFont(DATA / f"{name}.ttf", lazy=True) as font:
        wide, per = font["hmtx"], font["head"].unitsPerEm
        return {chr(x): wide[name][0] / per for x, name in font.getBestCmap().items()}


def font_for(text: str) -> str | None:
    """Which of our fonts has every letter, "" if Helvetica does, or None."""
    if usual(text):
        return ""
    needed = set(drawn(text)) - {"\n"}
    return next((name for name in OURS if _widths(name).keys() >= needed), None)


def width(text: str, font: str) -> float:
    """How wide a text is in a font, at size 1."""
    if font:
        return sum(_widths(font).get(x, 1) for x in drawn(text))
    widths = HELVETICA.character_widths
    return sum(widths.get(x, widths["default"]) for x in text) / 1000


@cache
def _shapes() -> dict[tuple[str, str], str]:
    """How an Arabic letter looks alone, and at the start, middle or end of a word."""
    found: dict[tuple[str, str], str] = {}
    for code in (*range(0xFB50, 0xFE00), *range(0xFE70, 0xFEFD)):
        how, _, letters = unicodedata.decomposition(chr(code)).partition(" ")
        if chr(code) in _widths(OURS[0]) and "0020" not in letters.split():
            plain = "".join(chr(int(x, 16)) for x in letters.split())
            found.setdefault((plain, how.strip("<>")), chr(code))
    return found


def _joined(text: str) -> str:
    """Arabic letters the way they look next to each other."""
    shapes = _shapes()

    def joins(letter: str, how: str) -> bool:
        return letter == STRETCH or (letter, how) in shapes

    # Vowel signs are optional, and would end up beside their letter.
    letters = [x for x in text if not (unicodedata.combining(x) and x >= "\u0600")]
    out, tied, skip = [], False, False
    for here, after in zip(letters, [*letters[1:], ""], strict=True):
        if skip:  # It went into the one before.
            skip = False
            continue
        if here == LAM and after and after in ALEFS:
            pair, how = here + after, "final" if tied else "isolated"
            out.append(shapes.get((pair, how), pair))
            tied, skip = False, True
            continue
        before = tied and joins(here, "final")
        tied = joins(here, "initial") and bool(after) and joins(after, "final")
        how = ("isolated", "initial", "final", "medial")[2 * before + tied]
        out.append(shapes.get((here, how), here))
    return "".join(out).replace("\u200c", "").replace("\u200d", "")


def _side(letter: str) -> str:
    kind = unicodedata.bidirectional(letter)
    if kind in ("R", "AL"):
        return "right"
    return {"L": "left", "EN": "number", "AN": "number"}.get(kind, "")


def _in_order(line: str) -> str:
    """The letters from left to right, also where a language is read the other way.

    ponytail: enough for names and addresses. Text with quotes in a second language
    inside a third needs the whole Unicode algorithm (python-bidi).
    """
    sides = [_side(x) for x in line]
    if "right" not in sides:
        return line
    first = next(x for x in sides if x in ("left", "right"))
    if first == "left":  # Turn only the part that needs it, with its numbers.
        start = sides.index("right")
        end = next((n for n in range(start, len(line)) if sides[n] == "left"), None)
        inside = line[start:end]
        while not _side(inside[-1]):
            inside = inside[:-1]
        end = start + len(inside)
        return line[:start] + _in_order(inside) + _in_order(line[end:])
    for at, letter in enumerate(line):
        near = sides[max(at - 1, 0)], sides[at + 1] if at + 1 < len(line) else ""
        if not sides[at] and letter in "-/.,:+" and near == ("number", "number"):
            sides[at] = "number"
    sides = ["left" if x == "number" else x for x in sides]
    for at, side in enumerate(sides):
        if not side:  # A space or a comma goes with its neighbours, if they agree.
            before = sides[at - 1] if at else "right"
            after = next((x for x in sides[at:] if x), "right")
            sides[at] = before if before == after else "right"
    parts = [
        (side, "".join(letter for letter, _ in group))
        for side, group in groupby(zip(line, sides, strict=True), lambda x: x[1])
    ]
    turned = [
        text[::-1].translate(MIRRORED) if side == "right" else text
        for side, text in parts
    ]
    return "".join(turned[::-1])


def drawn(text: str) -> str:
    """What to draw, from left to right, so that it reads as this text."""
    if usual(text):
        return text
    return "\n".join(_in_order(_joined(line)) for line in text.split("\n"))


def embed(writer: PdfWriter, fonts: DictionaryObject, name: str, text: str) -> Font:
    """Put one of our fonts in a PDF as /name, with only the letters of this text."""
    options = subset.Options(layout_features=[], notdef_outline=True)
    options.drop_tables += ["FFTM"]
    with TTFont(DATA / f"{name}.ttf") as whole:
        cut = subset.Subsetter(options)
        cut.populate(text=f"{drawn(text)} ")
        cut.subset(whole)
        # pypdf puts a line this far down. In a tall font it would leave the box.
        whole["hhea"].ascent = round(0.93 * whole["head"].unitsPerEm)
        out = BytesIO()
        whole.save(out)
    font = Font.from_truetype_font_file(out)
    font._add_to_writer(writer, fonts, NameObject(f"/{name}"))
    return font


def codes(font: Font, text: str) -> str:
    """The text as it goes into a page's drawing."""
    letters, numbers = font._get_typographic_maps()
    return b"".join(numbers[letters[x]] for x in drawn(text)).hex()

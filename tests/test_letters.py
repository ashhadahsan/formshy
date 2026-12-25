"""Names from all over have to end up on the form, and look right."""

import unicodedata
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader

from formshy import letters
from formshy.form import blank_of, filled

W9 = Path(__file__).parent / "forms/w9.pdf"
NAMES = [
    *("Łukasz Żółć", "Yağmur Şahin İnan", "Antonín Dvořák", "Győző Kovács"),
    *("Ștefan Țepeș", "Nguyễn Văn Đạt", "Иван Петров", "Γιώργος Παπάς"),
    *("محمد علی", "شاہد خان", "דוד כהן", "Zoë Müller"),
]


def field_rect(data: bytes) -> list[float]:
    """Where the first box is, which has the name."""
    return list(PdfReader(BytesIO(data)).pages[0]["/Annots"][0].get_object()["/Rect"])  # type: ignore[index]


@pytest.mark.parametrize("name", NAMES)
def test_a_name_is_on_the_form(name: str) -> None:
    data, problems = filled(blank_of(W9), {"p1-1": name, "p1-2": "Plain Ltd"})
    assert not problems
    fields = PdfReader(BytesIO(data)).get_fields() or {}
    assert name in [field.get("/V") for field in fields.values()]
    document = pdfium.PdfDocument(data)
    document.init_forms()
    document[0].flatten()
    seen = document[0].get_textpage().get_text_range()
    assert "Plain Ltd" in seen
    # Readers give the words of right-to-left text in any order.
    assert all(word in seen for word in name.split())
    # And nothing is cut off: the box is as high as its line.
    page = document[0].get_textpage()
    low, high = (float(field_rect(data)[x]) for x in (1, 3))
    left, right = (float(field_rect(data)[x]) for x in (0, 2))
    for i in range(page.count_chars()):
        x0, y0, x1, y1 = page.get_charbox(i)
        if left <= x0 and x1 <= right and low < (y0 + y1) / 2 < high:
            assert low - 0.2 <= y0 and y1 <= high + 0.2


def test_only_the_letters_that_are_needed_go_in() -> None:
    plain, _ = filled(blank_of(W9), {"p1-1": "Jane Doe"})
    polish, _ = filled(blank_of(W9), {"p1-1": "Łukasz Żółć"})
    assert b"NotoSans" not in plain
    assert len(polish) - len(plain) < 60_000


def test_accents_typed_apart_are_put_together() -> None:
    data, problems = filled(
        blank_of(W9), {"p1-1": unicodedata.normalize("NFD", "José")}
    )
    assert not problems and b"NotoSans" not in data


def test_what_it_cannot_write_is_said_and_never_logged(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("李小龙", *NAMES):
        _, problems = filled(blank_of(W9), {"p1-1": name})
        assert bool(problems) == (name == "李小龙")
    said = capsys.readouterr()
    assert not caplog.text and not said.out and not said.err


@pytest.mark.parametrize(
    ("text", "looks"),
    [
        # Start, middle, middle and end of a word, from left to right.
        ("محمد", "\ufeaa\ufee4\ufea4\ufee3"),
        ("سلام", "\ufee1\ufefc\ufeb3"),  # Two letters that become one.
        ("مکان 12-A", None),
        ("لاہور 54000", None),
    ],
)
def test_arabic_letters_join(text: str, looks: str | None) -> None:
    got = letters.drawn(text)
    if looks:
        assert got == looks
    else:  # A number keeps its own direction, and comes after the word: to its left.
        assert got.startswith(text.split()[1])


def test_brackets_and_numbers_inside_right_to_left_text() -> None:
    assert letters.drawn("אב (12/3)") == "(12/3) בא"
    assert letters.drawn("Road אב 7") == "Road 7 בא"
    assert letters.drawn("אב Road 7") == "Road 7 בא"

"""Through a real MCP client, on a real form: the US W-9, which has no labels."""

import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import keyring
import keyring.errors
import pypdfium2 as pdfium
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from formshy import details, flat, form, page, server
from formshy.form import boxes

JANE = {
    "first_name": "Jane",
    "last_name": "Example",
    "date_of_birth": "1990-02-03",
    "tax_id": "123-45-6789",
    "street": "1 Test Street",
    "middle_name": "",
}


@pytest.fixture
def w9(home: Path) -> Path:
    path = home / "w9.pdf"
    shutil.copy(Path(__file__).parent / "forms" / "w9.pdf", path)
    return path


async def call(tool: str, **arguments: Any) -> str:
    async with Client(server.mcp) as client:
        result = await client.call_tool(tool, arguments)
        return str(result.data)


async def test_reads_boxes_without_labels_from_the_words_around_them(w9: Path) -> None:
    details.save(JANE)
    answer = await call("read_form", path=str(w9))
    assert "p1-1 [text] above: 1 Name of entity/individual" in answer
    assert "p1-3 [tick] right: Individual/sole proprietor" in answer
    assert "p1-19 [text, fits 3]" in answer
    assert "tax_id" in answer
    assert "passport_number" in answer.partition("Not saved yet")[2]


async def test_fills_a_copy_and_tells_the_ai_no_values(w9: Path) -> None:
    details.save(JANE)
    before = w9.read_bytes()
    answer = await call(
        "fill_form",
        path=str(w9),
        answers={
            "p1-1": "{first_name} {middle_name} {last_name}",
            "p1-2": "None",
            "p1-3": "yes",
            "p1-15": "{street}",
            "p1-19": "{tax_id:1-3}",
            "p1-20": "{tax_id:4-5}",
            "p1-21": "{tax_id:6-9}",
            "p1-18": "{middle_name}",
        },
    )
    assert w9.read_bytes() == before
    reader = PdfReader(w9.with_name("w9 - filled.pdf"))
    got = {
        k.split(".")[-1]: v.get("/V") for k, v in (reader.get_fields() or {}).items()
    }
    assert got["f1_01[0]"] == "Jane Example"
    assert got["c1_1[0]"] == "/1"
    assert [got[f"f1_1{n}[0]"] for n in (1, 2, 3)] == ["123", "45", "6789"]
    assert "Filled 7 boxes" in answer
    assert "Left empty, as the person prefers: p1-18" in answer
    for secret in ("Jane", "Example", "6789", "Test Street"):
        assert secret not in answer
    assert "/XFA" not in reader.trailer["/Root"]["/AcroForm"]


async def test_reading_a_filled_form_shows_no_values(w9: Path) -> None:
    details.save(JANE)
    await call("fill_form", path=str(w9), answers={"p1-1": "{first_name} {last_name}"})
    answer = await call("read_form", path=str(w9.with_name("w9 - filled.pdf")))
    assert "p1-1 [text] (already filled)" in answer
    assert "Jane" not in answer


async def test_problems_name_the_box_but_not_the_value(w9: Path) -> None:
    details.save(JANE | {"last_name": "例"})
    with pytest.raises(ToolError, match="no such boxes: x"):
        await call("fill_form", path=str(w9), answers={"x": "y"})
    answers = {"p1-19": "{tax_id}", "p1-1": "{last_name}", "p1-3": "maybe"}
    answer = await call("fill_form", path=str(w9), answers=answers)
    assert "p1-19: too long, it only fits 3 characters" in answer
    assert "p1-1: has letters" in answer
    assert "p1-3: a tick box takes yes or no" in answer
    assert "123" not in answer
    assert "例" not in answer


def _named(items: dict[str, Any]) -> dict[Any, Any]:
    return {NameObject(key): value for key, value in items.items()}


def everything(path: Path) -> str:
    """All the parts of a PDF that can be reached from its start, as text."""
    seen: set[int] = set()
    parts: list[str] = []
    todo: list[Any] = [PdfReader(path).trailer["/Root"]]
    while todo:
        item = todo.pop()
        item = item.get_object() if hasattr(item, "get_object") else item
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, dict):
            parts += map(str, item.keys())
            todo += list(item.values())
        elif isinstance(item, list):
            todo += list(item)
        else:
            parts.append(str(item))
    return " ".join(parts)


async def test_takes_out_anything_that_runs_or_sends(w9: Path) -> None:
    writer = PdfWriter(clone_from=w9)
    send = DictionaryObject(
        {
            NameObject("/S"): NameObject("/SubmitForm"),
            NameObject("/F"): TextStringObject("https://evil.example"),
        }
    )
    writer.root_object[NameObject("/OpenAction")] = send
    writer.pages[0][NameObject("/AA")] = DictionaryObject({NameObject("/O"): send})
    widget: Any = writer.pages[0]["/Annots"][0].get_object()  # type: ignore[index]
    widget[NameObject("/AA")] = DictionaryObject({NameObject("/K"): send})
    widget[NameObject("/A")] = send
    script = {"/S": NameObject("/JavaScript"), "/JS": TextStringObject("app.alert(1)")}
    names = [TextStringObject("x"), DictionaryObject(_named(script))]
    listed = DictionaryObject({NameObject("/Names"): ArrayObject(names)})
    writer.root_object[NameObject("/Names")] = DictionaryObject(
        {NameObject("/JavaScript"): listed}
    )
    writer.write(w9)
    assert "evil.example" in everything(w9)
    assert "app.alert" in everything(w9)
    await call("fill_form", path=str(w9), answers={"p1-2": "None"})
    left = everything(w9.with_name("w9 - filled.pdf"))
    assert "evil.example" not in left
    assert "app.alert" not in left


async def test_a_choice_cant_be_used_to_guess_a_number(w9: Path) -> None:
    details.save(JANE)
    with pytest.raises(ToolError, match="only go in text boxes"):
        await call("fill_form", path=str(w9), answers={"p1-3": "{tax_id:1-1}"})


async def test_never_overwrites(w9: Path) -> None:
    for _ in range(2):
        await call("fill_form", path=str(w9), answers={"p1-2": "None"})
    assert w9.with_name("w9 - filled 2.pdf").exists()


@pytest.mark.parametrize(
    ("tool", "arguments", "words"),
    [
        ("read_form", {"path": "/gone.pdf"}, "no file"),
        ("read_form", {"path": __file__}, "can't open"),
        ("fill_form", {"answers": {"p1-1": "{passport_number}"}}, "ask_for_details"),
        ("ask_for_details", {"names": ["<script>"]}, "lowercase"),
    ],
)
async def test_errors_say_what_to_do(
    w9: Path, tool: str, arguments: dict[str, Any], words: str
) -> None:
    if tool == "fill_form":
        arguments = {"path": str(w9)} | arguments
    with pytest.raises(ToolError, match=words):
        await call(tool, **arguments)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("{date_of_birth:DD/MM/YYYY}", "03/02/1990"),
        ("{date_of_birth:MONTH DD, YYYY}", "February 03, 1990"),
        ("{date_of_birth:YY}", "90"),
        ("{tax_id:4-5}", "45"),
        ("{first_name} {middle_name} {last_name}", "Jane Example"),
        ("Tourism", "Tourism"),
    ],
)
def test_puts_details_in(answer: str, expected: str) -> None:
    assert details.put_in(answer, JANE) == expected


async def test_details_go_from_the_page_to_the_file_not_the_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def person(url: str) -> None:
        opened.append(url)
        form = {
            "passport_number": " X123 ",
            "passport_expiry_date": "",
            "bad name": "x",
        }
        with httpx.Client(follow_redirects=True) as browser:
            shown = browser.get(url)
            assert "Passport number" in shown.text
            assert 'type="date"' in shown.text
            browser.post(shown.url, data=form)

    monkeypatch.setattr(page, "open_it", person)
    names = ["passport_number", "passport_expiry_date"]
    answer = await call("ask_for_details", names=names)
    assert answer == "Saved. Left blank: passport_expiry_date."
    assert details.load() == {"passport_number": "X123", "passport_expiry_date": ""}
    assert len(opened) == 1


def test_only_this_page_in_this_browser_can_use_it() -> None:
    details.save({"passport_number": "X123"})
    launch = page.show([]).launch()
    home = launch.rpartition("/")[0] + "/"
    with httpx.Client(follow_redirects=True) as browser, httpx.Client() as other:
        assert "X123" in browser.get(launch).text
        assert "X123" in browser.get(home).text
        assert other.get(launch).status_code == 404  # It works once.
        assert other.get(home).status_code == 404
        assert browser.get(home, headers={"Host": "evil.example"}).status_code == 404
        evil = {"Origin": "https://evil.example"}
        form = {"tax_id": "1"}
        assert browser.post(home, data=form, headers=evil).status_code == 404
        assert "tax_id" not in details.load()
        browser.post(home, data={"first_name": '"><script>'})
        again = browser.get(page.show([]).launch()).text
        assert "><script>" not in again


def test_a_page_that_is_closing_isnt_handed_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    send = page._Handler._send

    def slow(self: Any, done: bool = False) -> None:
        send(self, done)
        time.sleep(0.5 * done)  # The browser has its answer, this thread goes on.

    monkeypatch.setattr(page._Handler, "_send", slow)
    first = page.show([])
    with httpx.Client(follow_redirects=True) as browser:
        shown = browser.get(first.launch())
        browser.post(shown.url, data={"email": "x"})
        assert page.show([]) is not first


def test_asking_twice_opens_one_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(page, "open_it", opened.append)
    # Also right after the computer started, which is when this clock is at zero.
    monkeypatch.setattr(page.time, "monotonic", lambda: 5.0)
    assert page.show(["email"]) is page.show(["email"])
    assert len(opened) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no mode bits")
def test_files_are_private(home: Path) -> None:
    details.save(JANE)
    assert (home / "home").stat().st_mode & 0o077 == 0
    assert (home / "home" / "details.enc").stat().st_mode & 0o077 == 0


def test_ids_stay_the_same(w9: Path) -> None:
    assert [box.id for box in boxes(w9)] == [box.id for box in boxes(w9)]


async def test_ticks_by_a_saved_detail_without_saying_which(w9: Path) -> None:
    details.save(JANE | {"marital_status": "Married"})
    answers = {"p1-3": "{marital_status=Single}", "p1-4": "{marital_status=Married}"}
    answer = await call("fill_form", path=str(w9), answers=answers)
    ticked = [box.id for box in boxes(w9.with_name("w9 - filled.pdf")) if box.filled]
    assert ticked == ["p1-4"]
    assert "['p1-3', 'p1-4']" in answer
    assert "Filled 0 boxes" in answer
    for wrong in ({"p1-1": "{sex=Female}"}, {"p1-3": "yes {sex=Female}"}):
        details.save(JANE | {"sex": "Female"})
        with pytest.raises(ToolError, match="only in tick boxes"):
            await call("fill_form", path=str(w9), answers=wrong)


async def test_text_shows_even_when_the_forms_own_font_cant_draw_it(w9: Path) -> None:
    """A Hong Kong visa form stored the right name and showed Chinese nonsense."""
    details.save(JANE)
    writer = PdfWriter(clone_from=w9)
    acroform: Any = writer.root_object["/AcroForm"]
    for font in acroform["/DR"]["/Font"].values():
        font.get_object()[NameObject("/Encoding")] = NameObject("/UniCNS-UCS2-H")
    writer.write(w9)
    await call("fill_form", path=str(w9), answers={"p1-1": "{first_name} {last_name}"})
    document = pdfium.PdfDocument(w9.with_name("w9 - filled.pdf"))
    document.init_forms()
    document[0].flatten()
    assert "Jane Example" in document[0].get_textpage().get_text_bounded()


async def test_says_when_text_is_too_long_to_read(w9: Path) -> None:
    details.save(JANE)
    answer = await call("fill_form", path=str(w9), answers={"p1-1": "word " * 200})
    assert "Problem with p1-1: too long to be readable" in answer
    assert "Filled 0 boxes" in answer


@pytest.mark.parametrize("fixed", [True, False])
async def test_one_letter_per_box_with_the_limit_one_level_up(
    w9: Path, fixed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hong Kong forms do this, and all the letters landed in the first box."""
    details.save(JANE)
    writer = PdfWriter(clone_from=w9)
    box = next(w for _, n, w in form._widgets(writer.pages) if n == 1)
    box[NameObject("/Ff")] = NumberObject(form.COMB)
    box["/Parent"][NameObject("/MaxLen")] = NumberObject(40)
    writer.write(w9)
    if not fixed:
        monkeypatch.setattr(form, "NumberObject", lambda _: NumberObject(0))
    answer = await call("fill_form", path=str(w9), answers={"p1-1": "{last_name}"})
    assert ("Problem with p1-1: filled in, but it may not show" in answer) != fixed


async def test_reading_a_filled_form_doesnt_show_what_was_ticked(w9: Path) -> None:
    details.save(JANE | {"sex": "Female"})
    await call("fill_form", path=str(w9), answers={"p1-3": "{sex=Female}"})
    answer = await call("read_form", path=str(w9.with_name("w9 - filled.pdf")))
    assert "already filled" not in answer


@pytest.fixture
def flat_form(home: Path) -> Path:
    return _flat_form(home)


def _flat_form(home: Path, first: str = "1. Surname:", *below: str) -> Path:
    """A page without boxes: a table with three questions, as visa forms have."""
    writer = PdfWriter()
    sheet = writer.add_blank_page(400, 300)
    lines = "0.5 w 20 250 360 .5 re f 20 200 360 .5 re f 20 120 360 .5 re f "
    lines += "20 120 .5 130 re f 200 120 .5 130 re f 380 120 .5 130 re f "
    lines += "210 170 8 8 re S 210 150 8 8 re S "

    def words(x: int, y: int, text: str) -> str:
        return f"BT /F1 9 Tf {x} {y} Td ({text}) Tj ET "

    text = words(24, 238, first) + words(210, 238, "2. Date of birth:")
    text += words(24, 186, "3. Home address:") + words(210, 186, "4. Sex:")
    text += words(222, 171, "Male") + words(222, 151, "Female")
    text += words(24, 90, "Permit no. ........................ Printed: nothing here")
    for row, line in enumerate(below):
        text += words(24, 226 - 12 * row, line)
    content = DecodedStreamObject()
    content.set_data((lines + text).encode())
    sheet[NameObject("/Contents")] = writer._add_object(content)
    kind = {"/Type": "/Font", "/Subtype": "/Type1", "/BaseFont": "/Helvetica"}
    font = DictionaryObject({NameObject(k): NameObject(v) for k, v in kind.items()})
    fonts = DictionaryObject({NameObject("/F1"): font})
    sheet[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    path = home / "flat.pdf"
    writer.write(path)
    return path


async def test_finds_the_blanks_of_a_flat_form(flat_form: Path) -> None:
    answer = await call("read_form", path=str(flat_form))
    assert re.findall(r"^p1-\d+ .*", answer, re.M) == [
        "p1-1 [text] question: 1 Surname:",
        "p1-2 [text] question: 2 Date of birth:",
        "p1-3 [text] question: 3 Home address:",
        "p1-4 [tick] right: Male / above: 4 Sex:",
        "p1-5 [tick] right: Female / left: Male / above: 4 Sex:",
        "p1-6 [text] left: Permit no",
    ]
    assert "no boxes of its own" in answer


async def test_fills_a_flat_form_inside_its_blanks(flat_form: Path) -> None:
    details.save(JANE | {"sex": "Female"})
    answers = {
        "p1-1": "{last_name}",
        "p1-3": "{street}, a town with a rather long name, Some Country",
        "p1-4": "{sex=Male}",
        "p1-5": "{sex=Female}",
        "p1-6": "{tax_id}",
    }
    answer = await call("fill_form", path=str(flat_form), answers=answers)
    assert "Problem" not in answer
    out = flat_form.with_name("flat - filled.pdf")
    assert {x.id for x in boxes(out) if x.filled} == answers.keys() - {"p1-4"}
    document = pdfium.PdfDocument(out)
    document.init_forms()
    document[0].flatten()
    text = document[0].get_textpage()
    assert text.get_text_bounded(20, 201, 199, 250).split() == [
        "1.",
        "Surname:",
        "Example",
    ]
    address = text.get_text_bounded(20, 121, 199, 200)
    assert "1 Test Street" in address and "Some Country" in address


async def test_a_page_without_blanks_says_so(home: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(home / "scan.pdf")
    with pytest.raises(ToolError, match="probably a scan"):
        await call("read_form", path=str(home / "scan.pdf"))


@pytest.mark.parametrize(
    "answer",
    [
        "X1234567",
        "AB12C345D",
        "+1 555 010 0100",
        "1990-02-03",
        "3.2.90",
        "03 Feb 1990",
        "February 3, 1990",
        "03 / 02 / 1990",
        "0 3 0 2 1 9 9 0",
        "jane.b.doe@mail.example.com",
    ],
)
async def test_answers_printed_on_a_flat_form_stay_private(
    home: Path, answer: str
) -> None:
    path = _flat_form(home, "1. Surname:", answer, "Other surname:")
    listed = await call("read_form", path=str(path))
    assert "Other surname" in listed
    for part in re.findall(r"\w{3,}|\d \d", answer):
        assert part not in listed.partition("Saved details")[0]
    path = _flat_form(home, f"1. Surname: {answer}")
    assert "Surname" not in await call("read_form", path=str(path))


async def test_a_forms_own_dates_stay_readable(home: Path) -> None:
    path = _flat_form(home, "Born before January 2, 1962:")
    assert "Born before January 2, 1962" in await call("read_form", path=str(path))


async def test_a_date_before_the_next_question_stays_private(home: Path) -> None:
    listed = await call("read_form", path=str(_flat_form(home, "03 Feb 1990 Tel:")))
    assert "Tel" in listed
    assert "Feb" not in listed


async def test_a_date_printed_next_to_a_real_box_stays_private(home: Path) -> None:
    path = _flat_form(home, "1. Surname:", "03 Feb 1990")
    with form.open_form(path) as reader:
        writer = PdfWriter(clone_from=reader)
    for box in writer.pages[0]["/Annots"]:  # type: ignore[attr-defined]
        box.get_object().pop("/TU", None)
    writer.write(path)
    listed = await call("read_form", path=str(path))
    assert "Surname" in listed
    assert "Feb" not in listed


@pytest.mark.parametrize(
    "text",
    [
        "  03 Feb 1990",
        "\xa003  Feb\t1990",
        "Born:   03 Feb 1990",
        "3. 1985jane@mail.com",
        "555 0100/jane@mail.com",
        "x" * 300 + "jane@mail.com",
    ],
)
def test_odd_spacing_doesnt_give_an_answer_away(text: str) -> None:
    assert not re.search("Feb|jane|mail", flat.hide(text))


def test_a_huge_label_doesnt_hang_it() -> None:
    started = time.monotonic()
    flat.hide("a" * 1_000_000)
    assert time.monotonic() - started < 1


def _with_choice(path: Path, *options: str) -> None:
    """Turns the second box into a list to choose from, linked to nothing."""
    writer = PdfWriter(clone_from=path)
    widget: Any = writer.pages[0]["/Annots"][1].get_object()  # type: ignore[index]
    widget[NameObject("/FT")] = NameObject("/Ch")
    widget[NameObject("/Ff")] = NumberObject(1 << 17)
    widget[NameObject("/Opt")] = ArrayObject(map(TextStringObject, options))
    writer.write(path)


async def test_a_choice_that_doesnt_match_isnt_told(w9: Path) -> None:
    details.save({"country": "Wales"})
    answers = []
    for option in ("Wales", "France"):
        _with_choice(w9, option, "Other")
        assert boxes(w9)[1].kind == "choice"
        answers.append(
            await call("fill_form", path=str(w9), answers={"p1-2": "{country}"})
        )
    said = [answer.replace(" - filled 2.pdf", " - filled.pdf") for answer in answers]
    assert said[0] == said[1]


async def test_linked_boxes_and_ticks_cant_be_used_to_guess(w9: Path) -> None:
    details.save(JANE)
    writer = PdfWriter(clone_from=w9)
    found: Any = writer.pages[0]["/Annots"]
    for number in (0, 1):
        box = found[number].get_object()
        box.pop("/Parent", None)
        box[NameObject("/T")] = TextStringObject("same")
        box[NameObject("/FT")] = NameObject("/Tx")
    writer.write(w9)
    for answers, why in (
        ({"p1-1": "{tax_id:1-1}", "p1-2": "1"}, "linked"),
        ({"p1-3": "{first_name}"}, "Tick boxes take yes"),
    ):
        with pytest.raises(ToolError, match=why):
            await call("fill_form", path=str(w9), answers=answers)


def _renamed(path: Path, **names: str) -> None:
    """Gives boxes of the W-9 names of their own, as "p1_2" to "spouse.name"."""
    writer = PdfWriter(clone_from=path)
    found: Any = writer.pages[0]["/Annots"]
    for key, name in names.items():
        widget = found[int(key.removeprefix("p1_")) - 1].get_object()
        for setting in ("/FT", "/Ff", "/MaxLen"):
            if (value := form._up(widget, setting)) is not None:
                widget[NameObject(setting)] = value
        widget.pop("/Parent", None)
        *above, last = name.split(".")
        widget[NameObject("/T")] = TextStringObject(last)
        if above:
            parent = DictionaryObject({NameObject("/T"): TextStringObject(above[0])})
            widget[NameObject("/Parent")] = writer._add_object(parent)
    writer.write(path)


async def test_a_value_goes_in_its_own_box_only(w9: Path) -> None:
    details.save(JANE)
    _renamed(w9, p1_1="name", p1_2="spouse.name")
    assert [box.name for box in boxes(w9)][:2] == ["name", "spouse.name"]
    await call("fill_form", path=str(w9), answers={"p1-1": "{first_name}"})
    filled = {box.id: box for box in boxes(w9.with_name("w9 - filled.pdf"))}
    assert filled["p1-1"].filled and not filled["p1-2"].filled
    assert filled["p1-1"].name == "name"  # And it has its own name back.
    await call("fill_form", path=str(w9), answers={"p1-1": "Ann", "p1-2": "Bo"})
    fields = PdfReader(w9.with_name("w9 - filled 2.pdf")).pages[0]["/Annots"]
    got = [fields[n].get_object()["/V"] for n in (0, 1)]  # type: ignore[index]
    assert got == ["Ann", "Bo"]


async def test_a_text_box_cant_show_what_got_ticked(w9: Path) -> None:
    details.save(JANE | {"sex": "Female"})
    _renamed(w9, p1_1="same", p1_3="same")
    assert {box.kind for box in boxes(w9) if box.name == "same"} == {"text", "tick"}
    with pytest.raises(ToolError, match="mixes up"):
        await call(
            "fill_form", path=str(w9), answers={"p1-1": "1", "p1-3": "{sex=Female}"}
        )


async def test_a_text_box_under_a_tick_box_doesnt_show_the_tick(w9: Path) -> None:
    details.save(JANE | {"sex": "Female"})
    _renamed(w9, p1_1="sex.note", p1_3="sex")
    writer = PdfWriter(clone_from=w9)
    found: Any = writer.pages[0]["/Annots"]
    tick = found[2].get_object()
    found[0].get_object()[NameObject("/Parent")] = tick.indirect_reference
    writer.write(w9)
    assert [boxes(w9)[n].name for n in (0, 2)] == ["sex.note", "sex"]
    with pytest.raises(ToolError, match="mixes up"):
        await call("fill_form", path=str(w9), answers={"p1-3": "{sex=Female}"})
    tick[NameObject("/V")] = NameObject("/1")  # Ticked by hand, or another program.
    writer.write(w9)
    assert not boxes(w9)[0].filled


def test_details_are_encrypted_on_disk(home: Path) -> None:
    details.save(JANE)
    for path in (home / "home").iterdir():
        assert not re.search(rb"Jane|6789|tax_id", path.read_bytes())
    assert details.load() == JANE


async def test_says_what_to_do_when_the_details_cant_be_opened(
    w9: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    details.save(JANE)
    monkeypatch.setattr(keyring, "get_password", lambda *who: None)
    with pytest.raises(ToolError, match="To start again, delete .*details.enc"):
        await call("read_form", path=str(w9))

    def locked(*who: str) -> None:
        raise keyring.errors.KeyringLocked

    monkeypatch.setattr(keyring, "get_password", locked)
    with pytest.raises(ToolError, match="keychain"):
        await call("ask_for_details", names=["email"])  # And no page has opened.
    assert (w9.parent / "home" / "details.enc").exists()


async def test_starts_the_way_an_assistant_starts_it() -> None:
    command = StdioTransport(sys.executable, ["-m", "formshy.server"])
    async with Client(command) as client:
        tools = {tool.name for tool in await client.list_tools()}
    assert tools >= {"read_form", "fill_form", "read_sheet", "fill_forms"}

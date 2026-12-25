"""The private page: signing, filling in step by step, the list of forms, and paper."""

import base64
import html
import json
import re
import struct
import threading
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

import httpx
import pypdfium2 as pdfium
import pytest
from fastmcp import Client
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject, TextStringObject
from test_all import JANE, _flat_form, call, everything, w9

from formshy import details, form, page, paper, server, sign, work

__all__ = ["w9"]
BLACK = {"width": 60, "height": 20, "dots": base64.b64encode(b"\xff" * 1200).decode()}


class Person:
    """Someone at the browser. Only they get the address of the page."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.opened: list[str] = []
        monkeypatch.setattr(page, "open_it", self.opened.append)
        monkeypatch.setattr(server, "WAIT", 0.05)
        self.browser = httpx.Client(follow_redirects=True)

    def go(self) -> Self:
        self.url = httpx.URL(self.opened[-1]).join("/")
        self.text = self.browser.get(self.opened[-1]).text
        return self

    def see(self) -> str:
        self.text = self.browser.get(self.url).text
        return self.text

    def view(self) -> str:
        found = re.search(r'<main[^>]*class="view-(\w+)"', self.see())
        assert found
        return found[1]

    def step(self, do: str, **more: Any) -> Any:
        answer = self.browser.post(self.url, json={"do": do, **more})
        return answer.json() if answer.is_success else answer.status_code

    def form(self) -> Any:
        found = re.search(r'data-work="([^"]*)"', self.see())
        assert found
        return json.loads(html.unescape(found[1]))

    def sign(self, *marks: dict[str, Any], ink: Any = BLACK) -> str:
        sent = {"answer": "sign", "ink": json.dumps(ink), "marks": json.dumps(marks)}
        return self.browser.post(self.url, data=sent).text


@pytest.fixture
def person(monkeypatch: pytest.MonkeyPatch) -> Iterator[Person]:
    yield Person(monkeypatch)
    for open_page in page._pages_open.values():
        if open_page.thread.is_alive():
            open_page.shutdown()
    page._pages_open.clear()
    page.chosen.clear()


def dark(path: Path, x: float, y: float, number: int = 0) -> bool:
    """Whether there's ink at this place, as someone who looks at the page sees it."""
    document = pdfium.PdfDocument(path)
    document.init_forms()
    bitmap = document[number].render(scale=2)
    at = int(y * 2) * bitmap.stride + int(x * 2) * bitmap.n_channels
    seen = bytes(bitmap.buffer)[at]
    document.close()
    return seen < 100


async def test_only_the_person_signs(w9: Path, person: Person) -> None:
    details.save(JANE)
    told = await call(
        "fill_form",
        path=str(w9),
        answers={"p1-1": "{first_name}", "p1-2": "{signature}"},
    )
    assert "Jane" not in told
    assert "check and sign it" in told
    assert not list(w9.parent.glob("*signed*"))
    assert person.go().view() == "sign"
    done = person.sign(
        {"page": 1, "x": 100, "y": 500, "width": 120},
        {"page": 1, "x": 300, "y": 500, "text": "24/12/2026"},
    )
    assert "w9 - signed.pdf" in done
    out = w9.parent / "w9 - signed.pdf"
    assert dark(out, 160, 480)
    assert not dark(out, 160, 440)
    assert "24/12/2026" in PdfReader(out).pages[0].extract_text()
    assert person.opened[-1] == str(out)
    flags = [int(w.get("/Ff", 0)) for _, _, w in form._widgets(PdfReader(out).pages)]
    assert all(flag & 1 for flag in flags), "the answers can still be changed"
    assert b"Jane" not in b"".join(x.read_bytes() for x in work._home().iterdir())
    # Drawn once: the next page has it already, and the file on disk is encrypted.
    assert details.load_signature() == BLACK
    assert (
        BLACK["dots"].encode() not in (details.folder() / "signature.enc").read_bytes()
    )


@pytest.mark.parametrize(
    ("marks", "ink"),
    [
        ([], BLACK),
        ([{"page": 1, "x": 9, "y": 9, "text": "only a date"}], BLACK),
        ([{"page": 99, "x": 9, "y": 9, "width": 50}], BLACK),
        ([{"page": 1, "x": 9, "y": 9, "width": 50}], {**BLACK, "width": 61}),
        ([{"page": 1, "x": 9, "y": 9, "width": 50}], "not ink"),
    ],
)
async def test_nothing_is_signed_by_accident(
    w9: Path, person: Person, marks: Any, ink: Any
) -> None:
    await call("sign_form", path=str(w9))
    assert "Not signed" in person.go().sign(*marks, ink=ink)
    assert not list(w9.parent.glob("*signed*"))


async def test_one_window_when_no_box_is_for_the_signature(
    w9: Path, person: Person
) -> None:
    details.save(JANE)
    answers = {"p1-1": "{first_name}"}
    await call("fill_form", path=str(w9), answers=answers, sign_on_page=1)
    assert len(person.opened) == 1
    assert person.go().view() == "sign"
    person.sign({"page": 1, "x": 100, "y": 500, "width": 120})
    assert [item.state for item in work.every()] == ["Signed"]


async def test_what_they_checked_is_what_gets_signed(w9: Path, person: Person) -> None:
    await call("sign_form", path=str(w9))
    person.go()
    w9.write_bytes(_flat_form(w9.parent, "I owe you a million").read_bytes())
    person.sign({"page": 1, "x": 100, "y": 500, "width": 120})
    out = w9.parent / "w9 - signed.pdf"
    assert "Request for Taxpayer" in PdfReader(out).pages[0].extract_text()


async def test_no_thanks_opens_and_makes_nothing(w9: Path, person: Person) -> None:
    await call("sign_form", path=str(w9))
    before = len(person.go().opened)
    assert (
        "stays as it is" in person.browser.post(person.url, data={"answer": "no"}).text
    )
    assert len(person.opened) == before
    assert [path.name for path in w9.parent.glob("*.pdf")] == ["w9.pdf"]


async def test_a_signature_goes_alone_and_only_where_it_fits(w9: Path) -> None:
    details.save(JANE)
    for answers in ({"p1-1": "{signature} {first_name}"}, {"p1-3": "{signature}"}):
        with pytest.raises(Exception, match="signature|Signature"):
            await call("fill_form", path=str(w9), answers=answers)
    with pytest.raises(Exception, match="Don't ask"):
        await call("ask_for_details", names=["signature"])


async def test_a_digitally_signed_file_stays_as_it_is(w9: Path) -> None:
    writer = PdfWriter(clone_from=PdfReader(w9))
    widget = next(form._widgets(writer.pages))[2]
    widget[NameObject("/FT")] = NameObject("/Sig")
    widget[NameObject("/V")] = TextStringObject("signed")
    writer.write(w9)
    with pytest.raises(Exception, match="already has a digital signature"):
        await call("sign_form", path=str(w9))


@pytest.mark.parametrize("turned", [0, 90, 180, 270])
def test_a_signature_lands_where_they_clicked(w9: Path, turned: int) -> None:
    writer = PdfWriter(clone_from=PdfReader(w9))
    writer.pages[0][NameObject("/Rotate")] = NumberObject(turned)
    writer.write(w9)
    job = sign.prepare(w9)
    first = job.pages[0]
    assert first.seen((*first.inside(50, 90), *first.inside(80, 70))) == pytest.approx(
        (50, 70, 80, 90)
    )
    mark = sign.Mark(page=1, x=400, y=300, width=90)
    sign.sign(job, sign.Ink.model_validate(BLACK), [mark])
    assert job.out
    assert dark(job.out, 445, 285)


async def test_a_form_as_a_page_with_steps(w9: Path, person: Person) -> None:
    details.save(JANE)
    told = await call(
        "open_form",
        path=str(w9),
        answers={"p1-1": "{first_name} {last_name}", "p1-15": "{phone}"},
        questions={"p1-1": "What is your name?"},
        headings={"p1-1": "You", "p1-15": "Address"},
        leave_out=["p1-2"],
    )
    assert "Jane" not in told
    assert "phone" not in told, "it said which detail isn't saved"
    shown = person.go().form()
    assert shown["values"]["p1-1"] == "Jane Example"
    first = shown["fields"][0]
    assert (first["ask"], first["heading"]) == ("What is your name?", "You")
    asked = [box["id"] for one in shown["fields"] for box in one["boxes"]]
    assert "p1-2" not in asked
    assert "p1-15" in asked
    picture = person.browser.get(person.url.join("/1"))
    assert picture.headers["content-type"] == "image/png"
    # Saved as they type, and still there after closing the browser.
    assert person.step("save", values={"p1-1": "Janet", "p1-3": "yes"}) == {}
    assert work.every()[0].values["p1-1"] == "Janet"
    kept = b"".join(path.read_bytes() for path in work._home().iterdir())
    assert b"Janet" not in kept
    assert person.form()["values"]["p1-1"] == "Janet"
    # What doesn't fit is said here, to the person.
    long = {"p1-19": "123456789"}
    problems = person.step("finish", values=long)["problems"]
    assert "only fits 3" in problems["p1-19"]
    assert person.view() == "fill"
    assert person.step("finish", values={"p1-19": "123"}) == {}
    assert person.view() == "sign"
    # Back to change something, and then they keep it without signing.
    person.browser.post(person.url, data={"answer": "back"})
    assert person.form()["values"]["p1-19"] == "123"
    person.step("finish", values={"p1-19": ""})
    assert "not signed" in person.browser.post(person.url, data={"answer": "no"}).text
    out = w9.parent / "w9 - filled.pdf"
    assert "Janet" in everything(out)
    assert "Jane Example" not in everything(out)
    assert [item.state for item in work.every()] == ["Filled in"]
    # Nothing readable is left behind: the empty form and the encrypted answers.
    assert sorted(path.suffix for path in work._home().iterdir()) == [
        ".answers",
        ".pdf",
    ]
    assert not form.values(work.every()[0].blank)


async def test_the_list_of_forms(w9: Path, person: Person) -> None:
    details.save(JANE)
    await call("fill_form", path=str(w9), answers={"p1-1": "{first_name}"})
    told = await call("show_forms")
    assert "Jane" not in told
    assert "w9" not in told
    assert person.go().view() == "history"
    item = work.every()[0]
    assert item.id in person.text
    assert person.step("open", id=item.id) == {}
    assert person.form()["values"]["p1-1"] == "Jane"
    assert person.step("delete", id=item.id) == 404, "only from the list"
    person.step("history")
    assert person.step("open", id="../../details")["wrong"]
    assert person.step("delete", id=item.id) == {}
    assert not list(work._home().iterdir())
    assert w9.with_name("w9 - filled.pdf").exists()


async def test_asking_for_a_detail_leaves_the_open_form_alone(
    w9: Path, person: Person
) -> None:
    await call("open_form", path=str(w9), answers={})
    person.go()
    await call("ask_for_details", names=["phone"])
    assert person.view() == "fill"


def photo(width: int = 60, height: int = 90) -> bytes:
    """A white JPEG, as small as they come. Only its size and start are checked."""
    size = struct.pack(">HH", height, width)
    return b"\xff\xd8\xff\xc0\x00\x0b\x08" + size + b"\x01\x01\x11\x00\xff\xd9"


async def choose(person: Person, name: str, body: bytes, sizes: str = "") -> int:
    await call("choose_file", kind="form")
    headers = {"X-File-Name": name, **({"X-Photos": sizes} if sizes else {})}
    return (
        person.go().browser.post(person.url, content=body, headers=headers).status_code
    )


async def test_a_file_dropped_in_the_chat(w9: Path, person: Person) -> None:
    assert await choose(person, "..%2F..%2Fmy%20form.pdf", w9.read_bytes()) == 200
    path = Path((await call("choose_file", kind="form")).rpartition(": ")[2])
    assert path.name == "my form.pdf"
    assert path.parent == page.files()
    assert "p1-1 [text]" in await call("read_form", path=str(path))


async def test_photos_become_one_form(person: Person) -> None:
    one, two = photo(), photo(90, 60)
    sizes = f"{len(one)},{len(two)}"
    assert await choose(person, "IMG_1.HEIC", one + two, sizes) == 200
    path = Path((await call("choose_file", kind="form")).rpartition(": ")[2])
    pages = [tuple(map(round, x.mediabox[2:])) for x in PdfReader(path).pages]
    assert pages == [(561, 842), (842, 561)]


@pytest.mark.parametrize(
    ("name", "body", "sizes"),
    [
        ("form.exe", b"%PDF-", ""),
        ("form.pdf", b"MZ", ""),
        ("a.jpg", b"GIF89a", "6"),
        ("a.jpg", b"", "0"),
        ("a.jpg", photo(0, 0), "15"),
    ],
)
async def test_other_files_are_refused(
    person: Person, name: str, body: bytes, sizes: str
) -> None:
    assert await choose(person, name, body, sizes) == 415
    assert "open in their browser" in await call("choose_file", kind="form")


async def look(path: Path, number: int = 1) -> Any:
    async with Client(server.mcp) as client:
        answer = await client.call_tool(
            "look_at_form", {"path": str(path), "form_page": number}
        )
        return answer.content


def scan(path: Path) -> Path:
    """A page that is only a picture."""
    path.write_bytes(paper.pdf_of([photo(600, 800)]))
    return path


async def test_the_ai_looks_only_when_they_say_so(home: Path, person: Person) -> None:
    path = scan(home / "scan.pdf")
    spots = [{"kind": "text", "label": "Name", "left": 90, "top": 90, "right": 400}]
    spots[0]["bottom"] = 120
    with pytest.raises(Exception, match="look_at_form first"):
        await call("add_boxes", path=str(path), form_page=1, spots=spots)
    with pytest.raises(Exception, match="asks if you may look"):
        await look(path)
    assert person.go().view() == "look"
    person.browser.post(person.url, data={"column_names": "no"})
    with pytest.raises(Exception, match="asks if you may look"):
        await look(path)
    person.go().browser.post(person.url, data={"column_names": "yes"})
    words, picture = await look(path)
    data = base64.b64decode(picture.data)
    assert data.startswith(b"\x89PNG")
    wide, high = struct.unpack(">II", data[16:24])
    assert f"{wide} dots wide and {high} high" in words.text
    assert wide * high < 1_160_000, "it would be shrunk, and then nothing lines up"
    # A yes is for this file only, not for what is in it later.
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(Exception, match="asks if you may look"):
        await look(path)


async def test_boxes_on_a_scan(home: Path, person: Person) -> None:
    path = scan(home / "scan.pdf")
    details.approve(paper.mark(path))
    name = {"kind": "text", "label": "Name", "left": 100, "top": 200}
    name |= {"right": 500, "bottom": 230}
    tick = {"kind": "tick", "label": "Female", "left": 100, "top": 300}
    tick |= {"right": 120, "bottom": 320}
    wrong = {**tick, "right": 9000}
    with pytest.raises(Exception, match="'Female' isn't inside"):
        await call("add_boxes", path=str(path), form_page=1, spots=[wrong])
    told = await call("add_boxes", path=str(path), form_page=1, spots=[tick])
    copy = home / "scan - with boxes.pdf"
    assert str(copy) in told
    # The second time replaces the first, in the same copy, and needs no new yes.
    await call("add_boxes", path=str(copy), form_page=1, spots=[name, tick])
    assert len(await look(copy)) == 2
    listed = await call("read_form", path=str(copy))
    assert "p1-1 [text] Name" in listed
    assert "p1-2 [tick] Female" in listed
    assert "p1-3" not in listed
    details.save({**JANE, "sex": "Female"})
    answers = {"p1-1": "{first_name}", "p1-2": "{sex=Female}"}
    await call("fill_form", path=str(copy), answers=answers)
    out = home / "scan - filled.pdf"
    seen = sign.prepare(path, only=1, area=paper.SEEN).pages[0]
    scale = seen.width / seen.dots
    assert dark(out, 110 * scale, 310 * scale)
    assert "Jane" in everything(out)


async def test_one_square_per_letter(home: Path) -> None:
    path = scan(home / "scan.pdf")
    details.approve(paper.mark(path))
    spot = {"kind": "text", "label": "ID", "left": 100, "top": 200, "right": 460}
    spot |= {"bottom": 230, "letters": 9}
    await call("add_boxes", path=str(path), form_page=1, spots=[spot])
    copy = home / "scan - with boxes.pdf"
    assert "p1-1 [text, fits 9] ID" in await call("read_form", path=str(copy))
    details.save(JANE)
    await call("fill_form", path=str(copy), answers={"p1-1": "{tax_id}"})
    page_ = pdfium.PdfDocument(home / "scan - filled.pdf")
    page_.init_forms()
    scale = page_[0].get_width() / sign.prepare(path, area=paper.SEEN).pages[0].dots
    bitmap = page_[0].render(scale=2)
    row = bytes(bitmap.buffer)
    inked = {
        int((x / 2 / scale - 100) // 40)
        for y in range(int(200 * scale * 2), int(230 * scale * 2))
        for x in range(bitmap.width)
        if row[y * bitmap.stride + x * bitmap.n_channels] < 100
    }
    assert inked == set(range(9)), "the digits don't spread over the squares"


async def test_a_missing_box_is_added_to_the_ones_found(home: Path) -> None:
    path = _flat_form(home)
    details.approve(paper.mark(path))
    before = len(form.boxes(path))
    spot = {"kind": "tick", "label": "Yes", "left": 9, "top": 9, "right": 20}
    await call("add_boxes", path=str(path), form_page=1, spots=[{**spot, "bottom": 20}])
    copy = path.with_name(f"{path.stem} - with boxes.pdf")
    assert len(form.boxes(copy)) == before + 1


def test_pages_can_be_drawn_at_the_same_time(w9: Path) -> None:
    """The PDF library crashes the whole program if two threads use it at once."""
    wrong: list[BaseException] = []

    def draw() -> None:
        try:
            sign.prepare(w9)
            form.boxes(w9)
        except BaseException as error:  # noqa: BLE001
            wrong.append(error)

    threads = [threading.Thread(target=draw) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not wrong


def test_the_pictures_are_real_pngs(w9: Path) -> None:
    data = sign.prepare(w9).pages[0].picture
    start = data.index(b"IDAT")
    size = struct.unpack(">I", data[start - 4 : start])[0]
    wide, high = struct.unpack(">II", data[16:24])
    dots = zlib.decompress(data[start + 4 : start + 4 + size])
    assert len(dots) == high * (1 + 3 * wide)


def test_the_app_bundle_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent / "desktop"))
    import build  # type: ignore[import-not-found]

    made = build.manifest()
    assert made["server"]["mcp_config"]["args"][-1] == "formshy"
    assert (build.ROOT / made["server"]["entry_point"]).is_file()
    assert {"choose_file", "open_form"} <= {tool["name"] for tool in made["tools"]}
    assert all(tool["description"].endswith(".") for tool in made["tools"])
    # The install line in the README must give this version.
    readme = (build.ROOT / "README.md").read_text("utf-8")
    assert set(re.findall(r"@v([\d.]+)", readme)) == {made["version"]}


async def test_typed_text_next_to_a_signature(w9: Path, person: Person) -> None:
    name = "Łukasz, شاہد"
    await call("sign_form", path=str(w9))
    done = person.go().sign(
        {"page": 1, "x": 100, "y": 500, "width": 120},
        {"page": 1, "x": 300, "y": 500, "text": name},
        {"page": 1, "x": 300, "y": 530, "text": "Köln"},
    )
    assert "Saved as" in done
    signed = pdfium.PdfDocument(w9.with_name("w9 - signed.pdf"))
    seen = signed[0].get_textpage().get_text_range()
    assert all(word in seen for word in ("Łukasz", "شاہد", "Köln"))


async def test_details_of_the_family(w9: Path, person: Person) -> None:
    await call("ask_for_details", names=["spouse_first_name", "child2_date_of_birth"])
    seen = person.go().text
    assert "Husband, wife or partner: First name" in seen
    assert re.search(r"Child 2: Date of birth<input [^>]*type=\"date\"", seen)
    assert "<summary>Child 3</summary>" in seen and "Child 4" not in seen
    assert re.search(r'<select name="spouse_sex">.*?<option>Female</option>', seen)
    sent = {"spouse_first_name": "Zoë", "child2_date_of_birth": "2020-02-01"}
    person.browser.post(person.url, data=sent)
    answers = {"p1-1": "{spouse_first_name}", "p1-2": "{child2_date_of_birth:DD.MM.YY}"}
    told = await call("fill_form", path=str(w9), answers=answers)
    assert "Zoë" not in told
    fields = PdfReader(w9.with_name("w9 - filled.pdf")).get_fields() or {}
    assert {"Zoë", "01.02.20"} <= {field.get("/V") for field in fields.values()}
    assert "spouse_first_name" in await call("read_form", path=str(w9))


def test_what_to_ask_about_the_family() -> None:
    assert list(details.others([]))[:2] == ["Husband, wife or partner", "Child 1"]
    every = details.others(["child9_first_name", "mother_maiden_name"])
    assert "mother_maiden_name" in every["Mother"]
    assert "Child 9" in every and "Child 10" not in every
    assert details.options("spouse_sex") and not details.options("first_name")


async def test_a_backup_moves_everything_to_another_computer(
    w9: Path, home: Path, person: Person, monkeypatch: pytest.MonkeyPatch
) -> None:
    details.save(JANE)
    details.save_signature(BLACK)
    answers = {"p1-1": "{first_name}"}
    await call("open_form", path=str(w9), answers=answers)
    await call("ask_for_details", names=[])
    person.go()
    short = person.step("backup", values={"password": "short"})
    assert "at least 10 characters" in short["wrong"]
    made = person.step("backup", values={"password": "correct horse Łódź"})
    (file,) = page.files().glob("*.formshy")
    assert file.name in made["made"]
    data = file.read_bytes()
    assert b"Jane" not in data and b"%PDF" not in data

    # The other computer has its own key, and something of its own.
    monkeypatch.setenv("FORMSHY_HOME", str(home / "other"))
    details.save({"last_name": "Newer", "phone": "123", "middle_name": "Q"})

    def bring(password: str, what: bytes = data) -> Any:
        headers = {"X-Password": quote(password)}
        return person.browser.post(person.url, content=what, headers=headers).json()

    assert "doesn't open" in bring("wrong password")["wrong"]
    assert "isn't a Formshy backup" in bring("correct horse Łódź", b"no")["wrong"]
    assert details.load()["last_name"] == "Newer"
    assert bring("correct horse Łódź") == {}
    seen = person.see()
    assert "Your backup is back: 5 details and 1 form." in seen
    assert 'value="Example"' in seen
    kept = details.load()
    assert (kept["phone"], kept["middle_name"], kept["last_name"]) == (
        *("123", "Q", "Example"),
    )
    assert details.load_signature() == BLACK
    (item,) = work.every()
    assert item.values["p1-1"] == "Jane"
    assert item.blank.read_bytes() == w9.read_bytes()


async def test_a_page_for_one_detail_takes_no_backup(person: Person) -> None:
    await call("ask_for_details", names=["phone"])
    person.go()
    assert re.search(r'<details id="everything" hidden>', person.text)
    assert person.step("backup", values={"password": "correct horse"}) == 404
    headers = {"X-Password": "x"}
    sent = person.browser.post(person.url, content=b"x", headers=headers)
    assert sent.status_code == 404

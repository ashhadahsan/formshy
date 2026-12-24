"""Through a real MCP client, on a real form: the US W-9, which has no labels."""

import shutil
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pypdf import PdfReader

from private_form_filler import details, page, server
from private_form_filler.form import boxes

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
    answers = {"p1-19": "{tax_id}", "p1-1": "{last_name}", "p1-3": "maybe", "x": "y"}
    answer = await call("fill_form", path=str(w9), answers=answers)
    assert "p1-19, too long, it only fits 3 characters" in answer
    assert "p1-1, has letters" in answer
    assert "p1-3, a tick box takes yes or no" in answer
    assert "x, there is no such box" in answer
    assert "123" not in answer
    assert "例" not in answer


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
        shown = httpx.get(url).text
        assert "Passport number" in shown
        assert 'type="date"' in shown
        form = {
            "passport_number": " X123 ",
            "passport_expiry_date": "",
            "bad name": "x",
        }
        httpx.post(url, data=form)

    monkeypatch.setattr(page, "open_it", person)
    names = ["passport_number", "passport_expiry_date"]
    answer = await call("ask_for_details", names=names)
    assert answer == "Saved. Left blank: passport_expiry_date."
    assert details.load() == {"passport_number": "X123", "passport_expiry_date": ""}
    assert len(opened) == 1


def test_only_this_page_in_this_browser_can_use_it() -> None:
    details.save({"passport_number": "X123"})
    url = page.show([]).url
    assert "X123" in httpx.get(url).text
    assert httpx.get(url.rpartition("/")[0] + "/").status_code == 404
    assert httpx.get(url, headers={"Host": "evil.example"}).status_code == 404
    evil = {"Origin": "https://evil.example"}
    assert httpx.post(url, data={"tax_id": "1"}, headers=evil).status_code == 404
    assert "tax_id" not in details.load()
    httpx.post(url, data={"first_name": '"><script>'})
    assert "><script>" not in httpx.get(page.show([]).url).text


def test_asking_twice_opens_one_tab(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(page, "open_it", opened.append)
    assert page.show(["email"]).url == page.show(["email"]).url
    assert len(opened) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no mode bits")
def test_files_are_private(home: Path) -> None:
    details.save(JANE)
    assert (home / "home").stat().st_mode & 0o077 == 0
    assert (home / "home" / "details.json").stat().st_mode & 0o077 == 0


def test_ids_stay_the_same(w9: Path) -> None:
    assert [box.id for box in boxes(w9)] == [box.id for box in boxes(w9)]

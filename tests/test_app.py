"""The desktop app: the person's own AI tool writes the questions, and sees no more."""

import base64
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import keyring
import pytest
from pypdf import PdfReader, PdfWriter
from test_all import JANE, everything, w9
from test_page import BLACK, Person, photo
from test_sheet import _sheet

from formshy import ai, app, details, page, server

__all__ = ["w9"]
FAKE = """#!{python}
import json, os, subprocess, sys
from pathlib import Path
here = Path(__file__).parent
if sys.argv[1:] in (["login", "status"], ["auth", "status"]):
    sys.exit(not (here / "signed in").exists())
turns = here / "turns"
turn = len(list(turns.iterdir()))
said = {{"args": sys.argv[1:], "text": sys.stdin.read(), "cwd": os.getcwd()}}
(turns / str(turn)).write_text(json.dumps(said))
answer = json.loads((here / "answers.json").read_text())[turn]
if answer == "wait":
    wait = "import time; time.sleep(60)"
    helper = subprocess.Popen([sys.executable, "-c", wait])
    (here / "helper").write_text(str(helper.pid))
    helper.wait()
if isinstance(answer, str):
    print(answer, file=sys.stderr)
    sys.exit(1)
if "exec" in sys.argv:
    out = sys.argv[sys.argv.index("--output-last-message") + 1]
    Path(out).write_text(json.dumps(answer))
else:
    print(json.dumps({{"is_error": False, "structured_output": answer}}))
"""
SPOT = {"kind": "text", "label": "Name", "letters": 0}
SPOT |= {"left": 100, "top": 100, "right": 500, "bottom": 140}
PLAN: dict[str, Any] = {
    "answers": [{"box": "p1-1", "text": "{first_name}"}],
    "questions": [{"box": "p1-1", "text": "What is your name?"}],
    "headings": [{"box": "p1-1", "text": "About you"}],
    "leave_out": [],
    "totals": [],
    "decimal_comma": False,
}


class Fake:
    """AI tools on this computer that say what the test wants."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        (folder / "turns").mkdir(parents=True)

    def install(self, *names: str, signed_in: bool = True) -> None:
        for name in names:
            script = self.folder / name
            if sys.platform == "win32":  # As npm installs them.
                script = script.with_suffix(".py")
                run = f'@"{sys.executable}" "%~dp0{name}.py" %*\n'
                script.with_suffix(".cmd").write_text(run)
            script.write_text(FAKE.format(python=sys.executable))
            script.chmod(0o755)
        if signed_in:
            (self.folder / "signed in").touch()

    def remove(self, name: str) -> None:
        for path in self.folder.glob(f"{name}*"):
            path.unlink()

    def answers(self, *answers: object) -> None:
        (self.folder / "answers.json").write_text(json.dumps(answers))

    def heard(self) -> list[dict[str, Any]]:
        turns = sorted((self.folder / "turns").iterdir())
        return [json.loads(turn.read_text()) for turn in turns]


@pytest.fixture
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nobody's shell was asked yet, and nobody's real one is."""
    monkeypatch.setenv("SHELL", "/nowhere/sh")
    monkeypatch.setattr(ai, "_said", {})
    ai._shell.cache_clear()


@pytest.fixture
def fake(fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    around = {
        **os.environ,
        "PATH": str(tmp_path / "bin"),
        "CODEX_HOME": str(tmp_path / "codex"),
    }
    monkeypatch.setattr(ai, "surroundings", lambda: around)
    return Fake(tmp_path / "bin")


def alive(process: int) -> bool:
    if sys.platform == "win32":
        ask = ["tasklist", "/NH", "/FI", f"PID eq {process}"]
        said = subprocess.run(ask, capture_output=True, text=True)  # noqa: S603
        return str(process) in said.stdout
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    return True


def soon(what: Callable[[], bool]) -> None:
    until = time.monotonic() + 20
    while not what():
        assert time.monotonic() < until
        time.sleep(0.02)


class Window(Person):
    """The app's window."""

    def __init__(self) -> None:
        self.app = app.App()
        self.app.thread.start()
        self.opened = [self.app.launch()]
        self.browser = httpx.Client(follow_redirects=True)
        self.go()

    def drop(self, *what: Path | bytes) -> int:
        """A form, and then a sheet if there is one. Or photos of a form."""
        form, *sheets = [x for x in what if isinstance(x, Path)] or [Path("a.jpg")]
        headers = {"X-File-Name": form.name} | ({"X-More": "yes"} if sheets else {})
        if photos := [x for x in what if isinstance(x, bytes)]:
            headers["X-Photos"] = ",".join(str(len(x)) for x in photos)
        body = b"".join(photos) or form.read_bytes()
        said = self.browser.post(self.url, content=body, headers=headers).status_code
        for sheet in sheets if said == 200 else []:
            headers = {"X-File-Name": sheet.name}
            body = sheet.read_bytes()
            said = self.browser.post(
                self.url, content=body, headers=headers
            ).status_code
        return said

    def wait(self) -> str:
        """Until the questions are there, or something went wrong."""
        self.settle()
        return self.view()

    def settle(self) -> None:
        soon(lambda: self.step("status")["view"] != "busy")


@pytest.fixture
def knows(monkeypatch: pytest.MonkeyPatch) -> None:
    """It knows the forms it comes with. In other tests it asks the AI for them too."""
    monkeypatch.setattr(app, "READY", page.DATA / "ready.json")


@pytest.fixture
def window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[[], Window]]:
    windows: list[Window] = []
    (tmp_path / "ready.json").write_text("{}")
    monkeypatch.setattr(app, "READY", tmp_path / "ready.json")

    def new() -> Window:
        windows.append(Window())
        return windows[-1]

    yield new
    for one in windows:
        one.app.close()


@pytest.mark.parametrize("tool", ["codex", "claude"])
def test_a_pdf_becomes_a_page_and_the_app_stays(
    tool: str, w9: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    details.save(JANE)
    fake.install(tool)
    fake.answers(PLAN, PLAN)
    mine = window()
    assert mine.view() == "home"
    assert mine.step("settings", values={"language": "French", "tool": tool}) == {}
    assert mine.drop(w9) == 200
    assert mine.wait() == "fill"
    asked = mine.form()["fields"][0]
    assert (asked["ask"], asked["heading"]) == ("What is your name?", "About you")
    assert mine.form()["values"]["p1-1"] == "Jane"
    mine.step("save", values={"p1-1": "Zebedee"})
    assert mine.step("finish", anyway=True) == {}
    assert mine.view() == "sign"
    mark = {"page": 1, "x": 100, "y": 100, "width": 60, "text": ""}
    after = mine.sign(mark)
    assert 'class="view-home"' in after
    assert "signed.pdf" in after
    assert "signed.pdf" not in mine.see().split('id="history"')[0]  # Said once.
    assert mine.drop(w9) == 200  # And it's ready for the next one.
    assert mine.wait() == "fill"

    first, _ = fake.heard()
    assert "in French" in first["text"]
    assert "p1-1" in first["text"]
    said = json.dumps(fake.heard())
    private = [*filter(None, JANE.values()), "Zebedee"]
    assert not [value for value in private if value in said]
    assert Path(first["cwd"]).resolve() != Path.cwd()
    assert not Path(first["cwd"]).exists()


def test_the_ai_gets_no_tools(
    w9: Path, fake: Fake, tmp_path: Path, window: Callable[[], Window]
) -> None:
    fake.install("codex", "claude")
    fake.answers(PLAN, PLAN)
    (tmp_path / "codex").mkdir()
    config = 'model = "x"\n[mcp_servers."my files"]\ncommand = "cat"\n'
    (tmp_path / "codex/config.toml").write_text(config)
    mine = window()
    for tool in ("codex", "claude"):
        mine.step("settings", values={"tool": tool})
        mine.drop(w9)
        assert mine.wait() == "fill"
        mine.step("history")
    codex, claude = (" ".join(turn["args"]) for turn in fake.heard())
    for name in ("shell_tool", "unified_exec", "view_image", "code_mode_host", "apps"):
        assert f"--disable {name}" in codex
    assert "--sandbox read-only" in codex
    assert "mcp_servers={ 'my files' = { enabled = false } }" in codex
    assert "--tools  --strict-mcp-config" in claude  # An empty list of tools.
    schema = fake.heard()[1]["args"][-1]
    assert json.loads(schema) == ai.Plan.model_json_schema()


def test_the_ai_hears_what_was_wrong(
    w9: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    fake.install("claude")
    bad = PLAN | {"questions": [{"box": "p9-99", "text": "What?"}]}
    fake.answers(bad, PLAN)
    mine = window()
    mine.drop(w9)
    assert mine.wait() == "fill"
    assert "p9-99" in fake.heard()[1]["text"]
    assert "It didn't work" in fake.heard()[1]["text"]


def test_it_gives_up_and_can_try_again(
    w9: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    fake.install("codex")
    bad = PLAN | {"questions": [{"box": "p9-99", "text": "What?"}]}
    fake.answers(bad, bad, bad, PLAN)
    mine = window()
    mine.drop(w9)
    assert mine.wait() == "home"
    assert len(fake.heard()) == 3
    assert mine.step("again") == {}
    assert mine.wait() == "fill"


def test_what_went_wrong_is_shown_once(
    w9: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    fake.install("codex")
    fake.answers("You have hit <your> limit")
    mine = window()
    mine.drop(w9)
    mine.settle()
    assert "Codex says: You have hit &lt;your&gt; limit" in mine.see()
    assert "You have hit" not in mine.see()


def test_stopping_stops_the_ai(
    w9: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    fake.install("claude")
    fake.answers("wait")
    mine = window()
    mine.drop(w9)
    assert mine.view() == "busy"
    job = mine.app.job
    assert job
    helper = fake.folder / "helper"
    soon(lambda: helper.exists() and bool(helper.read_text()))
    assert mine.step("stop") == {}
    assert mine.view() == "home"
    assert job.process
    job.process.wait(5)
    soon(lambda: not alive(int(helper.read_text())))
    assert mine.step("stop") == 404
    assert "listed here" in mine.see()


def test_setting_up_a_tool(
    fake: Fake, tmp_path: Path, window: Callable[[], Window]
) -> None:
    fake.install("codex", signed_in=False)
    mine = window()
    text = mine.see()
    assert "codex login" in text
    assert "https://code.claude.com/docs/en/setup" in text
    assert re.search(r"<div >\s*<p>An AI tool writes clearer questions", text)
    (fake.folder / "signed in").touch()
    assert mine.step("check") == {}
    assert re.search(r"<div hidden>\s*<p>An AI tool writes clearer", mine.see())


@pytest.mark.parametrize(
    ("config", "state"),
    [
        ("", "signed out"),
        ("not toml", "signed out"),
        ('model_provider = "mine"\n[model_providers.mine]\nname = "x"', "ready"),
        (
            'model_provider = "mine"\n[model_providers.mine]\n'
            "requires_openai_auth = true",
            "signed out",
        ),
    ],
)
def test_codex_with_the_persons_own_provider(
    config: str, state: str, fake: Fake, tmp_path: Path
) -> None:
    fake.install("codex", signed_in=False)
    (tmp_path / "codex").mkdir()
    (tmp_path / "codex/config.toml").write_text(config)
    assert ai.TOOLS["codex"].state() == state


def test_a_scan_needs_an_ai(
    tmp_path: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    mine = window()
    assert mine.drop(photo(600, 800)) == 200
    mine.settle()
    assert "takes an AI tool to see where" in mine.see()


@pytest.mark.parametrize("tool", ["codex", "claude"])
def test_photos_of_a_paper_form(
    tool: str, fake: Fake, window: Callable[[], Window]
) -> None:
    fake.install(tool)
    outside = SPOT | {"right": 9999}
    ask = {"box": "p1-1", "text": "What is your name?"}
    plan = PLAN | {"answers": [], "questions": [ask], "headings": []}
    # The first page takes two tries, and there's nothing to fill in on the second.
    fake.answers({"spots": [outside]}, {"spots": [SPOT]}, {"spots": []}, plan)
    mine = window()
    assert mine.drop(photo(600, 800), photo(600, 800)) == 200
    assert mine.wait() == "fill"
    (asked,) = mine.form()["fields"]
    assert asked["ask"] == "What is your name?"
    pages = fake.heard()
    assert "isn't inside the picture" in pages[1]["text"]
    assert "page 2 of 2" in pages[2]["text"]
    if tool == "codex":
        assert pages[0]["args"][pages[0]["args"].index("--image") + 1]
        assert "--image" not in pages[3]["args"]
    else:
        said = json.loads(pages[0]["text"])["message"]["content"][0]["source"]
        assert base64.b64decode(said["data"]).startswith(b"\x89PNG")
        assert pages[0]["args"][pages[0]["args"].index("--tools") + 1] == ""


def test_a_form_for_everyone_on_a_sheet(
    w9: Path, home: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    rows = ["Last name", "Born"], ["Doe", "03/02/1990"], ["Roe", "04/05/1991"]
    people = _sheet(home, *map(list, rows))
    fake.install("codex")
    born = {"box": "p1-2", "text": "{born:YYYY-MM-DD}"}
    good = {"answers": [{"box": "p1-1", "text": "{last_name}"}, born]}
    bad = {"answers": [{"box": "p1-1", "text": "{surname}"}]}
    name = {"file_name": "{last_name}"}
    fake.answers(bad | name, good | name)
    mine = window()
    assert mine.drop(w9, people) == 200
    assert mine.view() == "check"
    assert "<li>Last name</li>" in mine.text and "Doe" not in mine.text
    assert re.search(r"<label >In a date like 3/2", mine.text)
    mine.browser.post(mine.url, data={"column_names": "yes", "day_first": "no"})
    mine.settle()
    assert "Filled in 2 copies" in mine.see()
    (folder,) = [x for x in page.files().iterdir() if x.is_dir()]
    fields = PdfReader(next(folder.glob("*Doe.pdf"))).get_fields() or {}
    assert {"Doe", "1990-03-02"} <= {field.get("/V") for field in fields.values()}
    heard = json.dumps(fake.heard())
    assert "no column surname" in heard and "Doe" not in heard
    # The next form is for the person themselves again.
    fake.answers(PLAN, PLAN, PLAN)
    mine.drop(w9)
    assert mine.wait() == "fill"


def test_a_sheet_is_never_left_over(
    w9: Path, home: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    people, bad = _sheet(home, ["Last name"], ["Doe"]), home / "form.pdf"
    bad.write_text("not a PDF")
    fake.install("codex")
    fake.answers(PLAN)
    mine = window()
    assert mine.drop(bad, people) == 415 and mine.view() == "home"
    mine.drop(w9)
    assert mine.wait() == "fill"


def test_a_sheet_without_column_names(
    w9: Path, home: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    people = _sheet(home, ["Doe", "Berlin"], ["Roe", "Bonn"])
    mine = window()
    mine.drop(w9, people)
    after = mine.browser.post(mine.url, data={"column_names": "no"}).text
    assert "Add a first row" in after and mine.view() == "home"
    assert not fake.heard()
    mine.drop(w9, people)
    after = mine.browser.post(mine.url, data={"column_names": "yes"}).text
    mine.settle()
    assert "has to say which column goes where" in after + mine.see()


def test_choices_are_remembered(fake: Fake, window: Callable[[], Window]) -> None:
    fake.install("codex", "claude")
    window().step("settings", values={"language": " Urdu ", "tool": "claude"})
    assert window().app.settings == {"language": "Urdu", "tool": "claude"}
    fake.remove("claude")
    assert window().app.settings == {"language": "Urdu", "tool": "codex"}


def test_details_go_back_to_the_list(fake: Fake, window: Callable[[], Window]) -> None:
    fake.install("codex")
    mine = window()
    assert mine.step("details") == {}
    assert mine.view() == "form"
    after = mine.browser.post(mine.url, data={"first_name": "Zebedee"}).text
    assert "Your details are saved" in after
    assert details.load()["first_name"] == "Zebedee"


def test_a_locked_keychain_is_explained(
    w9: Path,
    fake: Fake,
    window: Callable[[], Window],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake.install("codex")
    fake.answers(PLAN)
    mine = window()
    mine.drop(w9)
    assert mine.wait() == "fill"
    mine.step("history")

    def locked(*who: str) -> None:
        raise keyring.errors.KeyringLocked

    monkeypatch.setattr(keyring, "get_password", locked)
    assert "reach this computer&#x27;s keychain" in mine.see()
    assert mine.step("details") == {}
    assert mine.view() == "home"
    mine.drop(w9)
    mine.settle()
    assert "reach this computer&#x27;s keychain" in mine.see().split('id="history"')[0]
    assert len(fake.heard()) == 1  # The AI wasn't asked for nothing.


def test_only_the_window_gets_in(fake: Fake, window: Callable[[], Window]) -> None:
    mine = window()
    assert httpx.get(mine.url).status_code == 404
    # With Strict, a Mac window drops it and shows nothing.
    assert "SameSite=Lax" in httpx.get(mine.app.launch()).headers["Set-Cookie"]
    assert httpx.get(mine.opened[0]).status_code == 404  # It works once.
    assert mine.step("save", values={"p1-1": "x"}) == 404
    assert mine.step("nonsense") == 404


def shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, start: str) -> Path:
    """The person's shell, with this as what it starts with. Notes when it's asked."""
    program, asked = tmp_path / "sh", tmp_path / "asked"
    program.write_text(f'#!/bin/sh\necho x >> "{asked}"\n{start}\neval "$2"\n')
    program.chmod(0o755)
    monkeypatch.setenv("SHELL", str(program))
    return asked


on_windows = pytest.mark.skipif(sys.platform == "win32", reason="Apps get it all there")


@on_windows
def test_the_shell_knows_more_than_an_app_opened_with_a_click(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = "echo 'Welcome back! A=1'\nexport PATH=/from/shell:/bin:/usr/bin\n"
    asked = shell(tmp_path, monkeypatch, start + 'export MY_KEY="two\nlines"')
    node = tmp_path / "node" / "v24" / "bin"
    node.mkdir(parents=True)
    monkeypatch.setattr(ai, "USUAL", (str(tmp_path / "node" / "*" / "bin"),))
    assert "MY_KEY" not in ai.surroundings()
    assert ai.ask_shell()
    found = ai.surroundings()
    assert "/from/shell" in found["PATH"].split(":")
    assert str(node) in found["PATH"].split(":")
    assert found["MY_KEY"] == "two\nlines"
    assert "A" not in found
    assert not ai.ask_shell()  # Nothing new to try with.
    assert asked.read_text() == "x\n"


@on_windows
def test_the_shell_is_left_alone_if_a_tool_is_ready(
    fake: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = shell(tmp_path, monkeypatch, "")
    fake.install("codex")
    assert ai.states() == {"codex": "ready", "claude": "missing"}
    assert not asked.exists()
    fake.remove("codex")
    assert ai.states() == {"codex": "missing", "claude": "missing"}
    assert asked.exists()


@on_windows
def test_a_key_that_only_the_shell_has(
    fake: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = shell(tmp_path, monkeypatch, "")
    fake.install("codex")
    fake.answers("There's no key", PLAN, "Still no", PLAN)
    assert ai.ask("codex", "form", ai.Job(), ai.Plan).questions
    assert asked.exists()
    with pytest.raises(ai.AIError, match="Still no"):  # The shell can't help twice.
        ai.ask("codex", "form", ai.Job(), ai.Plan)


@on_windows
def test_a_shell_that_hangs_is_ended_with_all_it_started(
    fresh: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = tmp_path / "helper"
    shell(tmp_path, monkeypatch, f"x=$(sh -c 'echo $$ > \"{note}\"; exec sleep 60')")
    monkeypatch.setattr(ai, "PATIENCE", 1)
    assert not ai.ask_shell()
    soon(lambda: not alive(int(note.read_text())))


def test_every_page_of_a_long_form_is_read(
    w9: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = tmp_path / "long.pdf"
    writer = PdfWriter()
    for number in range(12):
        reader = PdfReader(w9)
        reader.add_form_topname(f"n{number}")
        writer.append(reader)
    writer.write(long)
    text = app.prompt(long, "English")
    assert "call read_form again" in server.read_form(str(long))
    assert "p67-1 [" in text  # The first page of the last one.
    assert "call read_form again" not in text


def test_the_program_ends_with_the_window(
    fake: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Input:
        def read(self) -> str:
            return ""

    monkeypatch.setattr(sys, "stdin", Input())
    app.main()
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/\S+\n", capsys.readouterr().out)


assert everything
assert BLACK


def test_a_known_form_needs_no_ai(
    w9: Path, fake: Fake, window: Callable[[], Window], knows: None
) -> None:
    details.save(JANE)
    fake.install("codex")
    mine = window()
    mine.drop(w9)
    assert mine.wait() == "fill"
    assert not fake.heard()
    first = mine.form()["fields"][0]
    assert first["heading"] == "Your name" and "What is your name" in first["ask"]
    assert mine.form()["values"]["p1-1"] == "Jane Example"
    # The questions are in English, so for another language it takes the AI.
    fake.answers(PLAN)
    mine.step("history")
    mine.step("settings", values={"language": "German", "tool": "codex"})
    mine.drop(w9)
    assert mine.wait() == "fill" and len(fake.heard()) == 1


def test_any_form_works_without_an_ai(
    w9: Path, fake: Fake, window: Callable[[], Window]
) -> None:
    details.save(JANE)
    mine = window()
    assert "No AI is used" in mine.text and "Check again" in mine.text
    mine.drop(w9)
    assert mine.wait() == "fill"
    form = mine.form()
    assert form["fields"][0]["ask"].startswith("1 Name of entity/individual")
    assert not any(form["values"].values())
    assert ["Jane", "First name"] in form["mine"]
    assert ["02/03/1990", "Date of birth"] in form["mine"]
    # Someone who has a tool can also choose this, and it stays that way.
    fake.install("codex")
    mine.step("history")
    mine.step("check")
    assert mine.app.settings["tool"] == "codex"
    mine.step("settings", values={"language": "English", "tool": "none"})
    mine.step("check")
    assert mine.app.settings["tool"] == "none"
    mine.drop(w9)
    assert mine.wait() == "fill" and not fake.heard()

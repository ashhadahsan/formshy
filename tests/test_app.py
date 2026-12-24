"""The desktop app: the person's own AI tool writes the questions, and sees no more."""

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
from test_page import BLACK, Person

from formshy import ai, app, details, server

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

    def drop(self, form: Path) -> int:
        name, body = {"X-File-Name": form.name}, form.read_bytes()
        return self.browser.post(self.url, content=body, headers=name).status_code

    def wait(self) -> str:
        """Until the questions are there, or something went wrong."""
        self.settle()
        return self.view()

    def settle(self) -> None:
        soon(lambda: self.step("status")["view"] != "busy")


@pytest.fixture
def window() -> Iterator[Callable[[], Window]]:
    windows: list[Window] = []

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
    assert re.search(r"<div hidden>\s*<label class=\"drop\"", text)
    (fake.folder / "signed in").touch()
    assert mine.step("check") == {}
    assert re.search(r"<div >\s*<label class=\"drop\"", mine.see())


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


def test_a_scan_is_explained_without_asking_the_ai(
    fake: Fake, tmp_path: Path, window: Callable[[], Window]
) -> None:
    fake.install("codex")
    fake.answers()
    scan = tmp_path / "scan.pdf"
    writer = PdfWriter()
    writer.add_blank_page(300, 300)
    writer.write(scan)
    mine = window()
    mine.drop(scan)
    mine.settle()
    text = mine.see()
    assert "can&#x27;t do those yet" in text
    assert "add_boxes" not in text
    assert not fake.heard()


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
    assert ai.ask("codex", "form", ai.Job()).questions
    assert asked.exists()
    with pytest.raises(ai.AIError, match="Still no"):  # The shell can't help twice.
        ai.ask("codex", "form", ai.Job())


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

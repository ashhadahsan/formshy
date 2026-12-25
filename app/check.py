"""Uses the installed app in its real window, on Windows and Linux. Run by CI.

uv run --with playwright app/check.py <program> <folder for pictures>

It saves a made-up detail, drops in a form, fills it in, signs it and closes the window.
Codex is the real one, with a stand-in for the AI behind it.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx

FORM = Path(__file__).parent.parent / "tests" / "forms" / "w9.pdf"
WINDOWS = sys.platform == "win32"
PLAN = {
    "answers": [{"box": "p1-1", "text": "{first_name}"}],
    "questions": [{"box": "p1-1", "text": "What is your name?"}],
    "headings": [{"box": "p1-1", "text": "About you"}],
    "leave_out": [],
    "totals": [],
    "decimal_comma": False,
}
CONFIG = """model = "gpt-6.2-astra"
model_provider = "mine"
[model_providers.mine]
name = "Mine"
base_url = "http://127.0.0.1:4555/v1"
wire_api = "responses"
[mcp_servers."my files"]
command = "not-a-program"
"""
DROP = """
const bytes = Uint8Array.from(atob("%s"), (c) => c.charCodeAt(0));
const all = new DataTransfer();
all.items.add(new File([bytes], "My W-9.pdf", { type: "application/pdf" }));
const drop = { dataTransfer: all, bubbles: true, cancelable: true };
window.dispatchEvent(new DragEvent("drop", drop));
"""
LANGUAGE = """
const language = document.getElementById("language");
language.value = "Spanish";
language.dispatchEvent(new Event("change"));
"""
DRAW = """
const pad = document.getElementById("pad"), box = pad.getBoundingClientRect();
pad.setPointerCapture = () => {};
const go = (kind, x, y) => pad.dispatchEvent(new PointerEvent(kind,
  { pointerId: 1, clientX: box.left + x, clientY: box.top + y, bubbles: true }));
go("pointerdown", 40, 40);
for (let i = 0; i < 25; i++) go("pointermove", 40 + i * 8, 40 + (i % 2) * 30);
go("pointerup", 240, 40);
document.getElementById("keep").click();
"""
PLACE = """
const sheet = document.querySelector("figure"), box = sheet.getBoundingClientRect();
sheet.dispatchEvent(new MouseEvent("click", { bubbles: true,
  clientX: box.left + box.width / 3, clientY: box.top + box.height * 0.6 }));
return document.querySelectorAll(".mark").length;
"""
heard: list[str] = []


class Gateway(BaseHTTPRequestHandler):
    """Answers Codex the way an AI would."""

    def log_message(self, format: str, *args: object) -> None: ...

    def do_GET(self) -> None:
        self.send_error(404)

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length", 0))
        heard.append(self.rfile.read(size).decode("utf-8", "replace"))
        time.sleep(4)
        text = {"type": "output_text", "text": json.dumps(PLAN), "annotations": []}
        item = {"type": "message", "id": "m", "role": "assistant", "content": [text]}
        count = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in (
            {"type": "response.created", "response": {"id": "r"}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"id": "r", "usage": count}},
        ):
            said = f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
            self.wfile.write(said.encode())


Run = Callable[[str], Any]


@contextmanager
def on_windows(program: str, env: dict[str, str]) -> Iterator[tuple[Run, Run]]:
    from playwright.sync_api import sync_playwright

    subprocess.Popen([program], env=env)  # A policy opens port 9333: see app.yml.
    with sync_playwright() as tools:
        soon(lambda: "//127.0.0.1" in httpx.get("http://127.0.0.1:9333/json/list").text)
        browser = tools.chromium.connect_over_cdp("http://127.0.0.1:9333")
        page = browser.contexts[0].pages[0]
        yield (
            lambda script: page.evaluate(f"() => {{ {script} }}"),
            lambda path: page.screenshot(path=path),
        )
    # What the cross in the corner does.
    subprocess.run(["taskkill", "/IM", Path(program).name], check=True)


@contextmanager
def on_linux(program: str, env: dict[str, str]) -> Iterator[tuple[Run, Run]]:
    env = env | {"TAURI_WEBVIEW_AUTOMATION": "true", "TAURI_AUTOMATION": "true"}
    command = ["WebKitWebDriver", "--port=4445"]
    driver = subprocess.Popen(command, env=env)
    http = httpx.Client(base_url="http://127.0.0.1:4445", timeout=90)
    soon(lambda: http.get("/status").is_success)
    wanted = {"webkitgtk:browserOptions": {"binary": program, "args": []}}
    made = http.post("/session", json={"capabilities": {"alwaysMatch": wanted}})
    print("session", made.status_code, made.text[:300])
    session = f"/session/{made.json()['value']['sessionId']}"

    def run(script: str) -> Any:
        asked = {"script": script, "args": []}
        answer = http.post(f"{session}/execute/sync", json=asked)
        answer.raise_for_status()
        return answer.json()["value"]

    def shot(path: str) -> None:
        picture = http.get(f"{session}/screenshot").json()["value"]
        Path(path).write_bytes(base64.b64decode(picture))

    yield run, shot
    subprocess.run(["wmctrl", "-c", "Formshy"], check=True)  # The cross in the corner.
    soon(lambda: not still_there(), 15)
    driver.terminate()


def soon(what: Callable[[], Any], seconds: float = 60) -> None:
    until = time.monotonic() + seconds
    last: object = None
    while time.monotonic() < until:
        try:
            if what():
                return
        except Exception as error:  # Such as a page that is just changing.
            last = error
        time.sleep(0.2)
    raise TimeoutError(f"It never happened: {last}")


def still_there() -> bool:
    if not WINDOWS:
        return not subprocess.run(["pgrep", "-lx", "formshy|engine|codex"]).returncode
    listed = subprocess.run(["tasklist"], capture_output=True, text=True).stdout
    return any(f"{name}.exe" in listed for name in ("formshy", "engine", "codex"))


def black_windows() -> list[str]:
    """Consoles that people would see."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window: int, _: int) -> bool:
        name = ctypes.create_unicode_buffer(200)
        user.GetClassNameW(window, name, 200)
        if user.IsWindowVisible(window) and "CONSOLE" in name.value.upper():
            found.append(f"{name.value} {window}")
        return True

    user.EnumWindows(look, 0)
    return found


def main(program: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp())
    (home / "codex").mkdir()
    (home / "codex" / "config.toml").write_text(CONFIG)
    env = os.environ | {
        "FORMSHY_HOME": str(home / "saved"),
        "FORMSHY_FILES": str(home / "files"),
        "CODEX_HOME": str(home / "codex"),
    }
    gateway = HTTPServer(("127.0.0.1", 4555), Gateway)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    before = black_windows()
    started = time.monotonic()
    with (on_windows if WINDOWS else on_linux)(program, env) as (run, picture):

        def click(what: str) -> None:
            run(f"document.querySelector({json.dumps(what)}).click()")

        def see(view: str) -> None:
            now = "return document.querySelector('main').className"
            soon(lambda: run(now) == f"view-{view}")
            time.sleep(0.5)
            picture(str(out / f"{len(list(out.iterdir())) + 1}-{view}.png"))
            print(round(time.monotonic() - started, 1), "s", view, flush=True)

        def next_step() -> bool:
            click("#next")  # A second click says to go on in spite of empty boxes.
            now = "return document.querySelector('main').className"
            return bool(run(now) == "view-sign")

        see("home")
        print(run("return navigator.userAgent"))
        assert run("return document.getElementById('tool').value") == "codex"
        click("#mine")
        see("form")
        run("document.querySelector('[name=first_name]').value = 'Zebedee'")
        click(".form form button")
        see("home")
        assert "saved" in run("return document.querySelector('.news').textContent")
        # In English it knows the W-9 by itself, and never asks the AI.
        run(LANGUAGE)
        run(DROP % base64.b64encode(FORM.read_bytes()).decode())
        see("busy")
        assert black_windows() == before, black_windows()
        see("fill")
        question = run("return document.querySelector('#asks label').textContent")
        assert question == "What is your name?", question
        assert run("return document.querySelector('#asks input').value") == "Zebedee"
        soon(lambda: run("return document.getElementById('sheet').naturalWidth") > 500)
        soon(next_step)
        see("sign")
        run(DRAW)
        soon(lambda: run("return !document.getElementById('place').hidden"))
        seen = "return document.querySelector('figure[data-width] img').naturalWidth"
        soon(lambda: run(seen) > 500)
        assert run(PLACE) == 1
        run("document.querySelector('.mark').scrollIntoView({ block: 'center' })")
        time.sleep(0.5)
        picture(str(out / "placed.png"))
        click("#yes")
        see("home")
        note = run("return document.querySelector('.news').textContent")
        assert "My W-9 - signed.pdf" in note, note
        assert run("return document.querySelectorAll('article').length") == 1
    made = home / "files" / "My W-9 - signed.pdf"
    assert made.read_bytes().startswith(b"%PDF")
    soon(lambda: not still_there(), 15)
    said = "".join(heard)
    assert "Name of entity/individual" in said
    assert "Zebedee" not in said
    for tool in ("exec_command", "view_image", "my files"):
        assert f'"name":"{tool}"' not in said.replace('": "', '":"'), tool
    print("All of it works, and nothing is left running.")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))

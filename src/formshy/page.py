"""The details page: a small website on this computer, open only until it's saved.

Details go from the person's browser into a private file, never through the chat.
The address works once and leaves a cookie in that browser; anything without the
cookie gets a 404. So seeing the address later, in a list of running programs or in
the browser's history, is no use to anyone.
"""

import html
import os
import secrets
import subprocess
import sys
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from string import Template
from urllib.parse import parse_qs

from .details import GROUPS, NAME, OPTIONS, approve, is_date, load, save

LIFETIME = 30 * 60
REOPEN_AFTER = 60
PAGE = Template(
    Path(__file__).with_name("data").joinpath("details.html").read_text("utf-8")
)
# Takes what to open as input, because everyone logged in to this computer can read
# a command line.
OPENER = "import sys, webbrowser; webbrowser.open(sys.stdin.read())"


def label(name: str) -> str:
    words = name.replace("_", " ").capitalize()
    return words.replace(" id", " ID").replace("Tax ID", "Tax ID or SSN")


def _select(name: str, value: str) -> str:
    choices = "".join(
        f"<option{' selected' if x == value else ''}>{x}</option>"
        for x in OPTIONS[name]
    )
    return (
        f'<label>{label(name)}<select name="{name}"><option value=""></option>'
        f"{choices}</select></label>"
    )


def _inputs(names: list[str], saved: dict[str, str]) -> str:
    return "".join(
        _select(name, saved.get(name, ""))
        if name in OPTIONS
        else f"<label>{html.escape(label(name))}"
        f'<input name="{name}" type="{"date" if is_date(name) else "text"}" '
        f'value="{html.escape(saved.get(name, ""))}" autocomplete="off" '
        'spellcheck="false"></label>'
        for name in names
    )


def _render(nonce: str, needed: list[str], titles: list[str], done: bool) -> str:
    saved = {} if titles else load()
    known = [name for names in GROUPS.values() for name in names]
    other = [name for name in saved if name not in known and name not in needed]
    groups = {**GROUPS, "Other": other}
    sections = "".join(
        f"<details {'' if needed else 'open'}><summary>{title}</summary>"
        f"{_inputs(names, saved)}</details>"
        for title, group in groups.items()
        if (names := [name for name in group if name not in needed])
    )
    return PAGE.substitute(
        nonce=nonce,
        view="done" if done else "check" if titles else "form",
        titles="".join(f"<li>{html.escape(title)}</li>" for title in titles),
        title="This form needs a few details" if needed else "Your details",
        needed=_inputs(needed, saved),
        sections=sections,
        rest="Everything else you've saved" if needed else "",
    )


class _Handler(BaseHTTPRequestHandler):
    server: "_Page"
    timeout = 10

    def log_message(self, format: str, *args: object) -> None:
        """Quiet: the address is a secret."""

    def _allowed(self) -> bool:
        cookies = (self.headers.get("Cookie") or "").split("; ")
        ok = (
            self.path == "/"
            and any(
                secrets.compare_digest(cookie.encode(), self.server.cookie.encode())
                for cookie in cookies
            )
            and self.headers.get("Host") == self.server.host
            and self.headers.get("Origin") in (None, f"http://{self.server.host}")
        )
        if not ok:
            self.send_error(404)
        return ok

    def _send(self, done: bool = False) -> None:
        nonce = secrets.token_urlsafe(16)
        body = _render(nonce, self.server.needed, self.server.titles, done).encode()
        self.send_response(200)
        for name, value in {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                f"default-src 'none'; style-src 'nonce-{nonce}'; form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'"
            ),
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.headers.get("Host") == self.server.host and self.server.use(self.path):
            self.send_response(303)
            self.send_header(
                "Set-Cookie", f"{self.server.cookie}; HttpOnly; SameSite=Strict; Path=/"
            )
            self.send_header("Location", "/")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self._allowed():
            self._send()

    def do_POST(self) -> None:
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or int(size) > 50_000:
            self.send_error(404)
            return
        # Read before refusing, or the connection drops instead of saying 404.
        body = self.rfile.read(int(size)).decode("utf-8", "replace")
        if not self._allowed():
            return
        fields = parse_qs(body, keep_blank_values=True)
        if self.server.titles:
            if fields.get("column_names") == ["yes"]:
                approve(self.server.titles)
        else:
            self._keep(fields)
        # Before the browser hears it, or show() could hand out this page as it closes.
        self.server.saved.set()
        try:
            self._send(done=True)
        finally:
            threading.Thread(target=self.server.shutdown).start()

    def _keep(self, fields: dict[str, list[str]]) -> None:
        details = load()
        for name, values in fields.items():
            value = " ".join(values[0].split())
            # Blank counts as an answer only for what this form asked about.
            if NAME.fullmatch(name) and (
                value or name in {*details, *self.server.needed}
            ):
                details[name] = value
        save(details)


class _Page(ThreadingHTTPServer):
    def __init__(self, needed: list[str], titles: list[str]) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.needed, self.titles = needed, titles
        self.saved = threading.Event()
        self.shown = float("-inf")
        self.host = f"127.0.0.1:{self.server_address[1]}"
        self.cookie = f"formshy{self.server_address[1]}={secrets.token_urlsafe(24)}"
        self.launches: set[str] = set()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.timer = threading.Timer(LIFETIME, self.shutdown)
        self.timer.daemon = True

    def launch(self) -> str:
        """An address that opens the page once."""
        path = "/" + secrets.token_urlsafe(24)
        self.launches.add(path)
        return f"http://{self.host}{path}"

    def use(self, path: str) -> bool:
        try:
            self.launches.remove(path)  # Only one request can win this.
        except KeyError:
            return False
        return True

    def server_bind(self) -> None:
        # Skips HTTPServer's own version, which asks DNS for this computer's name
        # and can hang for many seconds.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    def _run(self) -> None:
        self.timer.start()
        with self:
            self.serve_forever(poll_interval=0.1)
        self.timer.cancel()


_lock = threading.Lock()
_page: _Page | None = None


def open_it(what: str) -> None:
    """Open a page or a file, in a separate process so nothing it prints gets out."""
    if sys.platform == "win32" and not what.startswith("http"):
        os.startfile(what)  # noqa: S606
        return
    opens_files = "open" if sys.platform == "darwin" else "xdg-open"
    is_page = what.startswith("http")
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-I", "-c", OPENER] if is_page else [opens_files, what],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    if process.stdin:
        with suppress(OSError), process.stdin as pipe:
            pipe.write(what if is_page else "")


def show(needed: list[str], titles: list[str] | None = None) -> _Page:
    """The open page, or a new one. Doesn't open a second tab for the same page.

    With titles, it asks whether those are column names instead of asking for details.
    """
    asked = (needed, titles or [])
    global _page
    with _lock:
        # A page that has just been saved is closing, so it can't be handed out again.
        if _page and ((_page.needed, _page.titles) != asked or _page.saved.is_set()):
            if _page.thread.is_alive():
                _page.shutdown()
            _page.thread.join()
        if not (_page and _page.thread.is_alive()):
            _page = _Page(*asked)
            _page.thread.start()
        if time.monotonic() - _page.shown > REOPEN_AFTER:
            _page.shown = time.monotonic()
            open_it(_page.launch())
        return _page

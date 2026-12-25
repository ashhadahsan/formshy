"""The private page: a small website on this computer, open only until it's answered.

It asks for details, for column names, for a file, or for a signature.

Details go from the person's browser into a private file, never through the chat.
The address works once and leaves a cookie in that browser; anything without the
cookie gets a 404. So seeing the address later, in a list of running programs or in
the browser's history, is no use to anyone.
"""

import html
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from contextlib import suppress
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from socketserver import TCPServer
from string import Template
from urllib.parse import parse_qs, unquote

from pydantic import BaseModel, TypeAdapter, ValidationError

from . import backup, paper, work
from .ai import TOOLS
from .details import (
    GROUPS,
    NAME,
    PEOPLE,
    LockedError,
    _one,
    approve,
    is_date,
    load,
    load_signature,
    options,
    others,
    save,
    save_signature,
    whose,
)
from .form import FormError, blank_of, boxes, filled, free
from .sign import Ink, Mark, Signing, prepare, sign
from .sign import Page as Sheet
from .work import Work

NOBODY = "none"  # The tool, for someone who doesn't want an AI to read the form.
LIFETIME = 30 * 60
LONG = 4 * 60 * 60  # A tax return takes a while. Counts from the last click.
REOPEN_AFTER = 60
DATA = Path(__file__).with_name("data")
PAGE = Template(DATA.joinpath("details.html").read_text("utf-8"))
SCRIPT = DATA.joinpath("page.js").read_text("utf-8")
# What a kind of file ends with, starts with, and is asked for with.
KINDS = {
    ".pdf": (
        b"%PDF-",
        "Choose your form",
        "A PDF, or photos of a paper form, one for each page. Your assistant reads the "
        "questions on it. Choose an empty form, because it may also be able to read "
        "answers that are already there.",
    ),
    ".xlsx": (
        b"PK",
        "Choose your Excel sheet",
        "An .xlsx file with one person per row. Your assistant sees the column names, "
        "and nobody's details.",
    ),
}
MOST = {
    "form": 200_000_000,  # A backup, with every empty form in it.
    "home": 50_000_000,
    "pick": 50_000_000,
    "sign": 500_000,
    "fill": 500_000,
}  # Bytes. Anything else is short.
MARKS = TypeAdapter(list[Mark])


class Step(BaseModel):
    """What the page for filling in a form asks for."""

    do: str
    values: dict[str, str] = {}
    id: str = ""
    anyway: bool = False


# Takes what to open as input, because everyone logged in to this computer can read
# a command line.
OPENER = "import sys, webbrowser; webbrowser.open(sys.stdin.read())"


def label(name: str, person: bool = True) -> str:
    who, what = whose(name)
    words = what.replace("_", " ").capitalize()
    words = words.replace(" id", " ID").replace("Tax ID", "Tax ID or SSN")
    if not (who and person):
        return words
    title = PEOPLE[who.rstrip("123456789")][0]
    return f"{title}{f' {who[5:]}' if who.startswith('child') else ''}: {words}"


def _select(name: str, value: str, words: str) -> str:
    choices = "".join(
        f"<option{' selected' if x == value else ''}>{x}</option>"
        for x in options(name)
    )
    return (
        f'<label>{words}<select name="{name}"><option value=""></option>'
        f"{choices}</select></label>"
    )


def _inputs(names: list[str], saved: dict[str, str], person: bool = True) -> str:
    return "".join(
        _select(name, saved.get(name, ""), html.escape(label(name, person)))
        if options(name)
        else f"<label>{html.escape(label(name, person))}"
        f'<input name="{name}" type="{"date" if is_date(name) else "text"}" '
        f'value="{html.escape(saved.get(name, ""))}" autocomplete="off" '
        'spellcheck="false"></label>'
        for name in names
    )


def files() -> Path:
    """Where chosen files go. Not in Documents, which Macs ask permission for."""
    path = Path(os.environ.get("FORMSHY_FILES") or Path.home() / "Formshy")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _pages(pages: list[Sheet]) -> str:
    return "".join(
        f'<figure data-width="{page.width}" data-height="{page.height}">'
        f'<img src="/{number}" alt="Page {number}" width="{page.width:.0f}" '
        f'height="{page.height:.0f}"></figure>'
        for number, page in enumerate(pages, 1)
    )


def _rows(works: list[Work]) -> str:
    """The list of forms."""
    if not works:
        return "<p>Forms you fill in will be listed here.</p>"
    return "".join(
        f'<article data-id="{item.id}"><div><b>{html.escape(item.name)}</b>'
        f"<span>{item.state}, {datetime.fromisoformat(item.changed):%d %b %Y, %H:%M}"
        '</span></div><button class="no" data-do="open">Open</button>'
        '<button class="no" data-do="delete">Delete</button></article>'
        for item in works
    )


def _works() -> str:
    try:
        return _rows(work.every())
    except LockedError as error:
        return f'<p class="wrong" role="alert">{html.escape(str(error))}</p>'


def _ended(job: Signing | None) -> tuple[str, str]:
    """What happened, once they've answered."""
    if not job:
        return "Saved", "Go back to your assistant."
    if job.out:
        return "Signed", f'Saved as "{job.out.name}".'
    if job.kept:
        return "Saved", f'Saved as "{job.kept.name}", not signed.'
    return "Not signed", job.problem or "The form stays as it is."


def _tools(page: "Page") -> str:
    """Who can write the questions."""
    now = page.settings.get("tool") or NOBODY
    names = {k: TOOLS[k].name for k, state in page.states.items() if state == "ready"}
    names[NOBODY] = "Nobody, use the words on the form"
    return "".join(
        f'<option value="{key}"{" selected" if key == now else ""}>{name}</option>'
        for key, name in names.items()
    )


def _mine() -> list[tuple[str, str]]:
    """The saved details with their names, to pick from while typing."""
    try:
        saved = load()
    except LockedError:
        return []
    ways = {k: ("DD.MM.YYYY", "MM/DD/YYYY") if is_date(k) else ("",) for k in saved}
    every = [(_one(saved[k], how), label(k)) for k in saved for how in ways[k]]
    return [(value, name) for value, name in every if value]


def _missing(page: "Page") -> str:
    return "".join(
        f"<li><b>{TOOLS[key].name}</b>: "
        + (
            f"sign in by typing <code>{TOOLS[key].sign_in}</code> in a terminal."
            if state == "signed out"
            else f"not on this computer yet. Get it at <code>{TOOLS[key].get}</code>"
        )
        + "</li>"
        for key, state in page.states.items()
    )


def _render(nonce: str, page: "Page", done: bool) -> str:
    needed, titles, job = page.needed, page.titles, page.signing
    ended = _ended(job)
    view = "done" if done else page.view
    _, pick, why = KINDS[page.kind or ".pdf"]
    tool = TOOLS[name].name if (name := page.settings.get("tool")) in TOOLS else ""
    signature = load_signature() if view == "sign" else None
    saved = load() if view == "form" else {}
    known = [name for names in GROUPS.values() for name in names]
    other = [name for name in saved if name not in known and not whose(name)[0]]
    people = others([*saved, *needed])
    groups = {**GROUPS, "Other": other, **people}
    sections = "".join(
        f"<details {'' if needed or title in people else 'open'}>"
        f"<summary>{title}</summary>{_inputs(names, saved, False)}</details>"
        for title, group in groups.items()
        if (names := [name for name in group if name not in needed])
    )
    return PAGE.substitute(
        nonce=nonce,
        view=view,
        done=ended[0],
        after=f"{html.escape(ended[1])} You can close this page.",
        app="data-app" if page.stays else "",
        note=html.escape(page.note),
        trouble=html.escape(page.trouble),
        again="" if page.trouble and page.form else "hidden",
        busy=html.escape(page.form.stem if page.form else ""),
        language=html.escape(page.settings.get("language", "")),
        tools=_tools(page) if view == "home" else "",
        none="hidden" if "ready" in page.states.values() else "",
        reads=(
            f"{tool} reads the form, or looks at your photos of it, to write the "
            "questions. So anything already filled in could be read too. It never gets "
            "what you type here."
            if tool
            else "No AI is used. The questions are the words printed on the form."
        ),
        missing=_missing(page) if view == "home" else "",
        tool=tool or "Formshy",
        pick=pick,
        why=why,
        accept=".pdf,image/*" if page.kind == ".pdf" else page.kind,
        many="multiple" if page.kind == ".pdf" else "",
        ink=html.escape(json.dumps(signature)),
        places=html.escape(json.dumps(job.places if job else [])),
        first=job.first if job else 1,
        pages=_pages(page.pages()) if view == "sign" else "",
        shown=_pages(page.pages()) if view == "look" else "",
        leave="Save without signing" if page.work else "Don't sign",
        back="" if page.work else "hidden",
        form=html.escape(page.work.name if page.work else ""),
        work=html.escape(json.dumps(page.fields())) if view == "fill" else "",
        works=_works() if view in ("history", "home") else "",
        script=f'<script nonce="{nonce}">{SCRIPT}</script>'
        if page.stays or view in ("form", "sign", "pick", "fill", "history")
        else "",
        titles="".join(f"<li>{html.escape(title)}</li>" for title in titles),
        dates="" if page.ask_dates else "hidden",
        everything="hidden" if needed else "",
        version=version("formshy"),
        title="This form needs a few details" if needed else "Your details",
        needed=_inputs(needed, saved),
        sections=sections,
        rest="Everything else you've saved" if needed else "",
    )


class _Handler(BaseHTTPRequestHandler):
    server: "Page"
    timeout = 10

    def log_message(self, format: str, *args: object) -> None:
        """Quiet: the address is a secret."""

    def _allowed(self) -> bool:
        cookies = (self.headers.get("Cookie") or "").split("; ")
        ok = (
            self.path in self.server.paths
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
        if self.path == "/":
            body = _render(nonce, self.server, done).encode()
            kind = "text/html; charset=utf-8"
            if self.server.stays:
                self.server.note = self.server.trouble = ""  # Said once.
        else:
            body = self.server.pages()[int(self.path[1:]) - 1].picture
            kind = "image/png"
        self._answer(kind, body, nonce)

    def _answer(self, kind: str, body: bytes, nonce: str = "") -> None:
        self.send_response(200)
        for name, value in {
            "Content-Type": kind,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "Referrer-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                f"default-src 'none'; style-src 'nonce-{nonce}'; script-src "
                f"'nonce-{nonce}'; img-src 'self' data:; connect-src 'self'; "
                "form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'"
            ),
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.headers.get("Host") == self.server.host and self.server.use(self.path):
            self.send_response(303)
            # The app's window comes from a page of its own, and counts as another site.
            site = "Lax" if self.server.stays else "Strict"
            self.send_header(
                "Set-Cookie", f"{self.server.cookie}; HttpOnly; SameSite={site}; Path=/"
            )
            self.send_header("Location", "/")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self._allowed():
            self._send()

    def do_POST(self) -> None:
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or int(size) > MOST.get(self.server.view, 50_000):
            self.send_error(404)
            return
        # Read before refusing, or the connection drops instead of saying 404.
        body = self.rfile.read(int(size))
        if not self._allowed():
            return
        self.server.rest()
        if password := self.headers.get("X-Password"):
            self._put_back(body, unquote(password))
            return
        if self.headers.get("Content-Type") == "application/json":
            self._step(body)
            return
        if self.server.view not in ("form", "check", "look", "pick", "sign", "home"):
            self.send_error(404)
            return
        taking = self.server.view in ("pick", "home")
        if taking:
            if not self._take(body):
                self.send_error(415)
                return
            if self.server.stays:
                # The sheet comes last, so it's never left over for another form.
                if not self.headers.get("X-More"):
                    with self.server.busy:
                        sheet = chosen.pop(".xlsx", None)
                        self.server.took(chosen.pop(".pdf"), sheet)
                self._answer("application/json", b"{}")
                return
            fields = {}
        else:
            text = body.decode("utf-8", "replace")
            fields = parse_qs(text, keep_blank_values=True)
        if self.server.work and fields.get("answer") == ["back"]:
            self.server.fill(self.server.work)
            self._again()
            return
        if self.server.stays and self.server.titles:
            yes = fields.get("column_names") == ["yes"]
            with self.server.busy:
                self.server.checked(yes, fields.get("day_first") != ["no"])
            self._again()
            return
        if self.server.signing:
            self._sign(self.server.signing, fields)
        elif taking:
            pass
        elif self.server.titles:
            if fields.get("column_names") == ["yes"]:
                approve(self.server.titles)
        else:
            self._keep(fields)
        if self.server.stays:
            job = self.server.signing
            self.server.note = _ended(job)[1] if job else "Your details are saved."
            if job and (made := job.out or job.kept):
                self.server.note += f" It's in {made.parent}"
            self.server.history()
            self._again()
            return
        # Before the browser hears it, or show() could hand out this page as it closes.
        self.server.saved.set()
        try:
            self._send(done=True)
        finally:
            threading.Thread(target=self.server.shutdown).start()

    def _again(self) -> None:
        """Show whatever the page is on now."""
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _step(self, body: bytes) -> None:
        """One click on the page for filling in a form, or on the list of forms."""
        page, answer = self.server, {}
        try:
            step = Step.model_validate_json(body)
            with page.busy:
                if step.do == "history" and page.view in ("fill", "history"):
                    page.history()
                elif step.do == "open" and page.view in ("history", "home"):
                    page.fill(work.find(step.id))
                elif step.do == "delete" and page.view in ("history", "home"):
                    work.find(step.id).delete()
                elif step.do in ("save", "total", "finish") and page.view == "fill":
                    again = step.id if step.do == "total" else ""
                    answer = page.keep(step.values, again)
                    if step.do == "finish":
                        answer = page.finish(step.anyway)
                elif step.do == "backup" and page.view == "form" and not page.needed:
                    made = backup.make(step.values.get("password", ""), files())
                    open_it(str(made.parent))
                    answer = {"made": f'Saved as "{made.name}", in {made.parent}.'}
                elif (more := page.more(step)) is not None:
                    answer = more
                else:
                    self.send_error(404)
                    return
        except ValidationError:
            self.send_error(400)
            return
        except (FormError, LockedError) as error:
            answer = {"wrong": str(error)}
        self._answer("application/json", json.dumps(answer).encode())

    def _put_back(self, body: bytes, password: str) -> None:
        """Bring in a backup, on the page with all details."""
        if self.server.view != "form" or self.server.needed:
            self.send_error(404)
            return
        try:
            with self.server.busy:
                self.server.note = backup.put_back(body, password)
            answer = {}
        except (FormError, LockedError) as error:
            answer = {"wrong": str(error)}
        self._answer("application/json", json.dumps(answer).encode())

    def _take(self, body: bytes) -> bool:
        """Keep the chosen file, if it's what it says it is."""
        end = self.server.kind
        name = Path(unquote(self.headers.get("X-File-Name") or "").replace("\\", "/"))
        if self.server.stays and ".pdf" in chosen and name.suffix.lower() == ".xlsx":
            end = ".xlsx"  # With one person per row, to fill in that form for.
        sizes = self.headers.get("X-Photos") or ""
        if end == ".pdf" and re.fullmatch(r"\d{1,9}(,\d{1,9}){0,49}", sizes):
            photos, start = [], 0
            for size in map(int, sizes.split(",")):
                photos.append(body[start : start + size])
                start += size
            try:
                body = paper.pdf_of(photos)
            except FormError:
                return False
        elif name.suffix.lower() != end or KINDS[end][0] not in body[:1024]:
            return False
        stem = " ".join(re.sub(r"[^\w .()-]+", " ", name.stem).split())[:80]
        path = free(files(), stem.strip(" .") or "form", end)
        path.touch(mode=0o600)
        path.write_bytes(body)
        chosen[end] = path
        return True

    def _sign(self, job: Signing, fields: dict[str, list[str]]) -> None:
        item = self.server.work
        if fields.get("answer") == ["sign"]:
            try:
                ink = Ink.model_validate_json(fields["ink"][0])
                sign(job, ink, MARKS.validate_json(fields["marks"][0])[:50])
                save_signature(ink.model_dump(mode="json"))
            except FormError as error:
                job.problem = str(error)
            except (ValidationError, KeyError):
                job.problem = "Something went wrong, so please try again."
        if item:
            if not job.out:
                job.kept = job.path or free(job.folder, f"{job.stem} - filled", ".pdf")
            if job.kept and not job.path:
                job.kept.touch(mode=0o600)
                job.kept.write_bytes(job.data)
            item.state = "Signed" if job.out else "Filled in"
            item.save()
        if made := job.out or job.kept:
            with suppress(OSError):  # Nothing here opens PDFs. It's saved anyway.
                open_it(str(made))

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


class Page(ThreadingHTTPServer):
    stays = False  # The desktop app's page does, and has more on it.
    note = trouble = ""
    ask_dates = False
    form: Path | None = None
    settings: dict[str, str] = {}
    states: dict[str, str] = {}

    def __init__(
        self,
        needed: list[str],
        titles: list[str],
        kind: str,
        signing: Signing | None,
        item: Work | None,
        history: bool,
        look: Path | None,
    ) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.asked = needed, titles, kind, signing, item, history, look
        self.needed, self.titles, self.kind, self.signing = self.asked[:4]
        self.work, self.busy = item, threading.Lock()
        self.empty: list[Sheet] = prepare(look).pages if look else []
        views = ("look", look), ("sign", signing), ("pick", kind), ("check", titles)
        self.view = next((view for view, asked in views if asked), "form")
        self.paths = {"/", *(f"/{n + 1}" for n in range(len(self.pages())))}
        if history:
            self.history()
        elif item and not signing:
            self.fill(item)
        self.saved = threading.Event()
        self.shown = float("-inf")
        self.host = f"127.0.0.1:{self.server_address[1]}"
        self.cookie = f"formshy{self.server_address[1]}={secrets.token_urlsafe(24)}"
        self.launches: set[str] = set()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.timer = threading.Timer(LIFETIME, self.shutdown)
        self.rest()

    def rest(self) -> None:
        """Start counting again until the page closes by itself."""
        self.timer.cancel()
        if self.stays:
            return
        long = self.work or self.view == "history"
        self.timer = threading.Timer(LONG if long else LIFETIME, self.shutdown)
        self.timer.daemon = True
        self.timer.start()

    def pages(self) -> list[Sheet]:
        return self.signing.pages if self.signing else self.empty

    def _show(self, view: str) -> None:
        self.view = view
        self.paths = {"/", *(f"/{n + 1}" for n in range(len(self.pages())))}

    def history(self) -> None:
        self.work, self.signing, self.empty = None, None, []
        self._show("history")

    def fill(self, item: Work) -> None:
        """Ask the questions of a form, with the answers so far."""
        self.work, self.signing = item, None
        self.empty = prepare(item.blank).pages
        self._show("fill")

    def fields(self) -> dict[str, object]:
        if not self.work:
            return {}
        found = work.fields(self.work, boxes(self.work.blank), self.empty)
        sizes = [(page.width, page.height) for page in self.empty]
        return {
            "fields": found,
            "values": self.work.values,
            "pages": sizes,
            "own": self.work.own,
            "unclear": self.unclear(),
            "mine": _mine(),
        }

    def unclear(self) -> dict[str, str]:
        """Why a total can't be worked out, for the person only."""
        if not (item := self.work) or not (wrong := item.add_up()[1]):
            return {}
        names = work.called(item, boxes(item.blank))
        return {
            key: f"not added up, because {names[those[0]]} isn't an amount"
            if those
            else "not added up, because there's no answer to this sum"
            for key, those in wrong.items()
        }

    def took(self, form: Path, sheet: Path | None = None) -> None:
        """They chose a form, in the app."""

    def checked(self, yes: bool, day_first: bool) -> None:
        """They looked at the column names of a sheet, in the app."""

    def more(self, step: Step) -> dict[str, object] | None:
        """Any other click, or nothing if there's no such thing."""
        return None

    def keep(self, values: dict[str, str], again: str = "") -> dict[str, object]:
        """Save what they typed, and give back the totals. Again: add that one up."""
        if not (item := self.work) or not (values or again):
            return {}
        item.values.update(values)
        own = {*item.own, *values} & item.totals.keys()
        item.own = sorted(own - {again})
        unclear = self.unclear()
        item.state = "Not finished"
        item.save()
        if not item.totals:
            return {}
        added = {k: item.values[k] for k in item.totals if k not in item.own}
        return {"totals": added, "unclear": unclear}

    def finish(self, anyway: bool) -> dict[str, object]:
        """Fill in the form and show it to the person, or say what doesn't fit."""
        if not (item := self.work):
            return {}
        blank = blank_of(item.blank)
        ready = {
            key: value or ("no" if blank.boxes[key].kind in ("tick", "radio") else "")
            for key, value in item.values.items()
            if key in blank.boxes and blank.boxes[key].kind != "signature"
        }
        data, problems = filled(blank, ready)  # Only in memory until they agree.
        problems |= self.unclear()
        if problems and not anyway:
            return {"problems": problems}
        self.signing = prepare(data, item.sign_at)
        self.signing.stem = item.name
        home = Path(item.folder)
        self.signing.folder = home if home.is_dir() else files()
        self._show("sign")
        return {}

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
        with self:
            self.serve_forever(poll_interval=0.1)
        self.timer.cancel()


_lock = threading.Lock()
_pages_open: dict[bool, Page] = {}  # A form in the works, and any other question.
chosen: dict[str, Path] = {}  # Files the person chose and nobody has asked for yet.


def open_it(what: str) -> None:
    """Open a page or a file, in a separate process so nothing it prints gets out."""
    if sys.platform == "win32" and not what.startswith("http"):
        os.startfile(what)  # noqa: S606
        return
    opens_files = "open" if sys.platform == "darwin" else "xdg-open"
    is_page = what.startswith("http://127.0.0.1")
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


def show(
    needed: list[str],
    titles: list[str] | None = None,
    kind: str = "",
    signing: Signing | None = None,
    item: Work | None = None,
    history: bool = False,
    look: Path | None = None,
) -> Page:
    """The open page, or a new one. Doesn't open a second tab for the same page.

    With titles, it asks whether those are column names instead of asking for details.
    With a kind, like ".pdf", it asks for a file, and with signing, for a signature.
    With a file to look at, it asks whether the AI may, and titles is what to approve.
    With an item it's the page to fill in that form, and with history, all of them.
    """
    asked = needed, titles or [], kind, signing, item, history, look
    # Asking for a detail in between mustn't close the form someone is working on.
    long = bool(signing or item or history)
    with _lock:
        page = _pages_open.get(long)
        # A page that has just been saved is closing, so it can't be handed out again.
        if page and (page.asked != asked or page.saved.is_set()):
            if page.thread.is_alive():
                page.shutdown()
            page.thread.join()
        if not (page and page.thread.is_alive()):
            page = _pages_open[long] = Page(*asked)
            page.thread.start()
        if time.monotonic() - page.shown > REOPEN_AFTER:
            page.shown = time.monotonic()
            open_it(page.launch())
        return page

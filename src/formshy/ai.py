"""Ask the AI tool that's already on this computer to write the questions for a form.

It runs Claude Code or Codex, which the person installed and signed in to themselves.
The AI gets the text of the form and no tools, so it can't open any file here. Of a
form on paper, it gets a picture of each page.
"""

import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from glob import glob
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

MARK = "--formshy--"
LONGEST = 15 * 60  # Seconds for one answer.
SYSTEM = "You turn PDF forms into web pages with clear questions. Answer with data."
PATIENCE = 10  # Seconds for the person's shell to start.
# Where these tools get installed.
USUAL = (
    *("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.npm-global/bin"),
    *("~/.bun/bin", "~/.volta/bin", "~/.nvm/versions/node/*/bin"),
    *("~/Library/pnpm", "~/.local/share/pnpm", "~/AppData/Roaming/npm"),
)
_said: dict[str, str] = {}  # By the person's shell, once it was asked.


class AIError(Exception):
    """The AI didn't give anything usable. Says what the person can do."""


class _Strict(BaseModel):
    # OpenAI wants every key to be there, and no others.
    model_config = ConfigDict(extra="forbid")


class For(_Strict):
    box: str
    text: str


class Plan(_Strict):
    """What open_form takes, in a shape that both tools can promise to stick to."""

    answers: list[For]
    questions: list[For]
    headings: list[For]
    leave_out: list[str]
    totals: list[For]
    decimal_comma: bool

    def options(self) -> dict[str, Any]:
        pairs = ("answers", "questions", "headings", "totals")
        return {
            **{name: {x.box: x.text for x in getattr(self, name)} for name in pairs},
            "leave_out": self.leave_out,
            "decimal_comma": self.decimal_comma,
        }


class Place(_Strict):
    """What paper.Spot takes."""

    kind: Literal["text", "tick"]
    label: str
    left: float
    top: float
    right: float
    bottom: float
    letters: int


class Places(_Strict):
    """What add_boxes takes, for one page."""

    spots: list[Place]


class Copies(_Strict):
    """What fill_forms takes."""

    answers: list[For]
    file_name: str


Shape = TypeVar("Shape", Plan, Places, Copies)


def _end(process: "subprocess.Popen[str]") -> None:
    """Stop it, with whatever it started. Codex can be a script around a program."""
    if sys.platform == "win32":
        kill = ["taskkill", "/T", "/F", "/PID", str(process.pid)]
        subprocess.run(kill, capture_output=True)  # noqa: S603
        return
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


@dataclass
class Job:
    """One question to the AI, which the person can stop."""

    stopped: bool = False
    process: "subprocess.Popen[str] | None" = field(default=None, repr=False)

    def stop(self) -> None:
        self.stopped = True
        if self.process:
            _end(self.process)

    def run(self, command: list[str], text: str, folder: str) -> str:
        with subprocess.Popen(  # noqa: S603
            command,
            cwd=folder,  # Empty, so no project settings or instructions get in.
            env=surroundings(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        ) as process:
            self.process = process
            if self.stopped:
                _end(process)
            try:
                out, wrong = process.communicate(text, timeout=LONGEST)
            except subprocess.TimeoutExpired:
                _end(process)
                raise AIError("It took too long. Please try again.") from None
        if self.stopped:
            raise AIError("Stopped.")
        if process.returncode and not out.strip():
            raise AIError((wrong.strip().splitlines() or ["It gave no answer."])[-1])
        return out


@cache
def _shell() -> dict[str, str]:
    """What a terminal would give these tools, such as where they are and a key."""
    if sys.platform == "win32":
        return {}  # Apps get it all there.
    command = [
        os.environ.get("SHELL") or "/bin/sh",
        "-ilc",
        f"printf %s '{MARK}'; env -0",
    ]
    try:
        process = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,  # Or it could take over a terminal.
        )
    except OSError:
        return {}
    with process:
        try:
            out, _ = process.communicate(timeout=PATIENCE)
        except subprocess.TimeoutExpired:
            _end(process)
            return {}
    pairs = out.partition(MARK)[2].split("\0")
    return dict(pair.split("=", 1) for pair in pairs if "=" in pair)


def ask_shell() -> bool:
    """Whether the person's shell knows anything that could still help.

    Only for when something doesn't work without. What a shell starts with can look into
    the person's folders, and then a Mac asks them if Formshy may, and holds it up.
    """
    if _said:
        return False
    _said.update(_shell())
    return bool(_said)


def surroundings() -> dict[str, str]:
    """What these tools run with. An app opened with a click gets very little."""
    every = [
        *os.environ.get("PATH", "").split(os.pathsep),
        *_said.get("PATH", "").split(os.pathsep),
        *(found for place in USUAL for found in glob(os.path.expanduser(place))),
    ]
    path = os.pathsep.join(dict.fromkeys(filter(None, every)))
    return {**_said, **os.environ, "PATH": path}


def _found(command: str) -> str | None:
    return shutil.which(command, path=surroundings()["PATH"])


def _claude(
    job: Job, tool: str, text: str, folder: str, schema: str, picture: bytes
) -> object:
    how = ["--output-format", "json"]
    if picture:  # Only this way of talking to it takes one.
        how = ["--input-format", "stream-json", "--output-format", "stream-json"]
        how.append("--verbose")
        data = base64.b64encode(picture).decode()
        source = {"type": "base64", "media_type": "image/png", "data": data}
        content = [{"type": "image", "source": source}, {"type": "text", "text": text}]
        said = {"type": "user", "message": {"role": "user", "content": content}}
        text = json.dumps(said) + "\n"
    out = job.run(
        [
            *(tool, "-p", "--tools", "", "--strict-mcp-config"),
            *("--setting-sources", "project", "--no-session-persistence"),
            *("--system-prompt", SYSTEM, *how, "--json-schema", schema),
        ],
        text,
        folder,
    )
    answer = json.loads(out.strip().splitlines()[-1] if picture else out)
    if answer.get("is_error") or not answer.get("structured_output"):
        raise AIError(str(answer.get("result") or "It gave no answer.")[:300])
    return answer["structured_output"]


def _config() -> dict[str, Any]:
    """The person's own Codex settings. Some use another provider than OpenAI."""
    home = surroundings().get("CODEX_HOME") or Path.home() / ".codex"
    try:
        return tomllib.loads(Path(home, "config.toml").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _own_provider() -> bool:
    """Whether Codex goes to a provider that needs no ChatGPT sign-in."""
    config = _config()
    name = config.get("model_provider", "openai")
    own = config.get("model_providers", {}).get(name, {})
    return name != "openai" and not own.get("requires_openai_auth")


def _servers() -> str:
    """The setting that keeps the person's own MCP servers out of it."""
    names = _config().get("mcp_servers", {})
    # On Windows this can go through a script that trips over double quotes.
    keys = (json.dumps(name) if "'" in name else f"'{name}'" for name in names)
    off = ", ".join(f"{key} = {{ enabled = false }}" for key in keys)
    return f"mcp_servers={{ {off} }}"


def _codex(
    job: Job, tool: str, text: str, folder: str, schema: str, picture: bytes
) -> object:
    shape, out = Path(folder, "schema.json"), Path(folder, "answer.json")
    shape.write_text(schema, "utf-8")
    seen = Path(folder, "page.png")
    if picture:
        seen.write_bytes(picture)
    job.run(
        [
            *(tool, "exec", "--ephemeral", "--skip-git-repo-check"),
            *("--sandbox", "read-only"),
            *(part for name in CODEX_OFF for part in ("--disable", name)),
            *("-c", _servers()),
            *("-c", "web_search='disabled'", "-c", "project_doc_max_bytes=0"),
            *("-c", "notify=[]", "-c", "model_reasoning_effort='medium'"),
            *(("--image", str(seen)) if picture else ()),
            *("--output-schema", str(shape), "--output-last-message", str(out), "-"),
        ],
        f"{SYSTEM}\n\n{text}",
        folder,
    )
    if not out.exists():
        raise AIError("It gave no answer.")
    return json.loads(out.read_bytes())


# Codex can run commands and read files unless these are off.
CODEX_OFF = (
    *("shell_tool", "unified_exec", "view_image", "apps", "plugins", "multi_agent"),
    *("image_generation", "browser_use", "computer_use", "code_mode_host"),
)


@dataclass(frozen=True)
class Tool:
    name: str
    command: str
    check: tuple[str, ...]  # Succeeds if they're signed in.
    sign_in: str  # What to type in a terminal.
    get: str
    ask: Callable[[Job, str, str, str, str, bytes], object]
    ready: Callable[[], bool] | None = None  # Ready without that check.

    def state(self) -> str:
        """Ready, signed out or missing."""
        if not (found := _found(self.command)):
            return "missing"
        if self.ready and self.ready():
            return "ready"
        try:
            done = subprocess.run(  # noqa: S603
                [found, *self.check],
                env=surroundings(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=20,
            )
        except (OSError, subprocess.SubprocessError):
            return "signed out"
        return "signed out" if done.returncode else "ready"


TOOLS = {
    "codex": Tool(
        "Codex",
        "codex",
        ("login", "status"),
        "codex login",
        "https://developers.openai.com/codex/cli",
        _codex,
        _own_provider,
    ),
    "claude": Tool(
        "Claude Code",
        "claude",
        ("auth", "status"),
        "claude auth login",
        "https://code.claude.com/docs/en/setup",
        _claude,
    ),
}


def states() -> dict[str, str]:
    """How it is with each tool."""
    now = {key: tool.state() for key, tool in TOOLS.items()}
    if "ready" in now.values() or not ask_shell():
        return now
    return {key: tool.state() for key, tool in TOOLS.items()}


def ask(
    which: str, text: str, job: Job, shape: type[Shape], picture: bytes = b""
) -> Shape:
    """An answer in this shape. Raises AIError with something the person can read."""
    try:
        return _ask(TOOLS[which], text, job, shape, picture)
    except AIError:
        if job.stopped or not ask_shell():
            raise
        return _ask(TOOLS[which], text, job, shape, picture)


def _ask(tool: Tool, text: str, job: Job, shape: type[Shape], picture: bytes) -> Shape:
    if not (found := _found(tool.command)):
        raise AIError(f"{tool.name} isn't on this computer any more.")
    schema = json.dumps(shape.model_json_schema())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        try:
            answer = tool.ask(job, found, text, folder, schema, picture)
            return shape.model_validate(answer)
        except AIError as error:
            if job.stopped:
                raise
            raise AIError(f"{tool.name} says: {error}") from None
        except (OSError, ValueError, ValidationError):
            raise AIError(f"{tool.name} gave an answer I can't read.") from None

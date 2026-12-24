"""Ask the AI tool that's already on this computer to write the questions for a form.

It runs Claude Code or Codex, which the person installed and signed in to themselves.
The AI gets the text of the form and no tools, so it can't open any file here.
"""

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
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

MARK = "--formshy--"
LONGEST = 15 * 60  # Seconds for one answer.
SYSTEM = "You turn PDF forms into web pages with clear questions. Answer with data."
# Where these tools get installed, in case the shell doesn't say.
USUAL = (
    *("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.npm-global/bin"),
    *("~/.bun/bin", "~/.volta/bin", "~/AppData/Roaming/npm"),
)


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
def surroundings() -> dict[str, str]:
    """What a terminal would give these tools, such as where they are and a key.

    An app opened with a click gets none of that, so ask the person's shell.
    """
    said: dict[str, str] = {}
    if sys.platform != "win32":
        shell = os.environ.get("SHELL") or "/bin/sh"
        with suppress(OSError, subprocess.SubprocessError):
            out = subprocess.run(  # noqa: S603
                [shell, "-ilc", f"printf %s '{MARK}'; env -0"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                start_new_session=True,  # Or it could take over a terminal.
            ).stdout.decode("utf-8", "replace")
            pairs = out.partition(MARK)[2].split("\0")
            said = dict(pair.split("=", 1) for pair in pairs if "=" in pair)
    every = [
        *os.environ.get("PATH", "").split(os.pathsep),
        *said.get("PATH", "").split(os.pathsep),
        *map(os.path.expanduser, USUAL),
    ]
    path = os.pathsep.join(dict.fromkeys(filter(None, every)))
    return {**said, **os.environ, "PATH": path}


def _found(command: str) -> str | None:
    return shutil.which(command, path=surroundings()["PATH"])


def _claude(job: Job, tool: str, text: str, folder: str) -> object:
    said = job.run(
        [
            *(tool, "-p", "--tools", "", "--strict-mcp-config"),
            *("--setting-sources", "project", "--no-session-persistence"),
            *("--system-prompt", SYSTEM, "--output-format", "json"),
            *("--json-schema", json.dumps(Plan.model_json_schema())),
        ],
        text,
        folder,
    )
    answer = json.loads(said)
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


def _codex(job: Job, tool: str, text: str, folder: str) -> object:
    schema, out = Path(folder, "schema.json"), Path(folder, "answer.json")
    schema.write_text(json.dumps(Plan.model_json_schema()), "utf-8")
    job.run(
        [
            *(tool, "exec", "--ephemeral", "--skip-git-repo-check"),
            *("--sandbox", "read-only"),
            *(part for name in CODEX_OFF for part in ("--disable", name)),
            *("-c", _servers()),
            *("-c", "web_search='disabled'", "-c", "project_doc_max_bytes=0"),
            *("-c", "notify=[]", "-c", "model_reasoning_effort='medium'"),
            *("--output-schema", str(schema), "--output-last-message", str(out), "-"),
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
    ask: Callable[[Job, str, str, str], object]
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


def ask(which: str, text: str, job: Job) -> Plan:
    """The questions for a form. Raises AIError with something the person can read."""
    tool = TOOLS[which]
    if not (found := _found(tool.command)):
        raise AIError(f"{tool.name} isn't on this computer any more.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        try:
            return Plan.model_validate(tool.ask(job, found, text, folder))
        except AIError as error:
            if job.stopped:
                raise
            raise AIError(f"{tool.name} says: {error}") from None
        except (OSError, ValueError, ValidationError):
            raise AIError(f"{tool.name} gave an answer I can't read.") from None

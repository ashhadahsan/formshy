"""The forms a person has filled in or is still working on, to edit and look back at.

The answers are encrypted like the other details. The empty form is kept next to them.
"""

import re
import secrets
import shutil
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .details import _load, _save, folder
from .form import Box, FormError
from .sign import Page

LABEL = re.compile(
    r"(?:^| / )(question|right|left|above|name): (.*?)"
    r"(?= / (?:right|left|above|name): |$)"
)


@dataclass(eq=False)
class Work:
    name: str
    folder: str  # Where the finished copy goes.
    values: dict[str, str]  # By box, as they go on the form. A tick is "yes".
    questions: dict[str, str] = field(default_factory=dict)
    headings: dict[str, str] = field(default_factory=dict)
    left_out: list[str] = field(default_factory=list)
    sign_at: list[str] = field(default_factory=list)
    state: str = "Not finished"
    changed: str = ""
    id: str = field(default_factory=lambda: secrets.token_hex(8))

    @property
    def blank(self) -> Path:
        return _home() / f"{self.id}.pdf"

    @property
    def draft(self) -> Path:
        """The filled copy while the person checks it."""
        return _home() / f"{self.id}.draft"

    def save(self) -> None:
        self.changed = datetime.now().isoformat(timespec="seconds")
        _save(f"forms/{self.id}.answers", asdict(self))

    def delete(self) -> None:
        for path in _home().glob(f"{self.id}.*"):
            path.unlink()


def _home() -> Path:
    path = folder() / "forms"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def start(form: Path, work: Work) -> Work:
    """Keep the form and the answers so far."""
    work.blank.touch(mode=0o600)
    shutil.copyfile(form, work.blank)
    work.save()
    return work


def every() -> list[Work]:
    """All of them, the latest first."""
    found = [_load(f"forms/{path.name}") for path in _home().glob("*.answers")]
    return sorted((Work(**x) for x in found), key=lambda x: x.changed, reverse=True)


def find(number: str) -> Work:
    for work in every():
        if work.id == number:
            return work
    raise FormError("That form isn't in your list any more.")


def _words(label: str) -> dict[str, str]:
    return dict(LABEL.findall(label)) or {"question": label}


def _ask(box: Box) -> str:
    words = _words(box.label)
    order = ("question", "left", "above", "name")
    if box.kind in ("tick", "radio"):
        order = ("question", "right", "left", "name")
    return next((words[x] for x in order if words.get(x)), "This box has no name")


def fields(work: Work, boxes: Iterable[Box], pages: list[Page]) -> list[dict[str, Any]]:
    """The questions to ask, in order. Boxes that are one field make one question."""
    away = {*work.left_out, *work.sign_at}
    groups: dict[str, list[Box]] = {}
    for box in boxes:
        if box.id not in away and box.kind != "signature":
            groups.setdefault(box.name or box.id, []).append(box)
    found: list[dict[str, Any]] = []
    page = 0
    for group in groups.values():
        first = group[0]
        ticks = first.kind in ("tick", "radio")
        ask = work.questions.get(first.id) or _ask(first)
        kind = first.kind
        if ticks:
            kind = "tick" if len(group) == 1 else "pick"
        if kind == "pick" and first.id not in work.questions:
            ask = _words(first.label).get("above") or "Choose one"
        elif first.lines:
            kind = "lines"
        heading = work.headings.get(first.id, "")
        if not work.headings and first.page != page:
            heading = f"Page {first.page}"
        page = first.page
        found.append(
            {
                "kind": kind,
                "ask": ask,
                "heading": heading,
                "max": first.max_length,
                "options": first.options,
                "boxes": [
                    {
                        "id": box.id,
                        "page": box.page,
                        "label": _ask(box),
                        "place": pages[box.page - 1].seen(box.rect),
                    }
                    for box in (group if ticks else group[:1])
                ],
            }
        )
    return found

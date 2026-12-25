"""The forms a person has filled in or is still working on, to edit and look back at.

The answers are encrypted like the other details. The empty form is kept next to them.
"""

import re
import secrets
import shutil
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import sums
from .details import _load, _save, folder
from .form import Box, FormError
from .sign import Page

ID = re.compile(r"[0-9a-f]{16}")
LABEL = re.compile(
    r"(?:^| / )(question|right|left|below|above|name): (.*?)"
    r"(?= / (?:right|left|below|above|name): |$)"
)
LINE = re.compile(r"((?:\w+ )?\d{1,3}[a-z]?)(?:: |\)? (?=[A-Z]))")


@dataclass(eq=False)
class Work:
    name: str
    folder: str  # Where the finished copy goes.
    values: dict[str, str]  # By box, as they go on the form. A tick is "yes".
    questions: dict[str, str] = field(default_factory=dict)
    headings: dict[str, str] = field(default_factory=dict)
    left_out: list[str] = field(default_factory=list)
    sign_at: list[str] = field(default_factory=list)
    totals: dict[str, str] = field(default_factory=dict)  # Box to how it adds up.
    own: list[str] = field(default_factory=list)  # Totals the person typed over.
    comma: bool = False  # 1.234,50 and not 1,234.50.
    state: str = "Not finished"
    changed: str = ""
    id: str = field(default_factory=lambda: secrets.token_hex(8))

    @property
    def blank(self) -> Path:
        return _home() / f"{self.id}.pdf"

    def save(self) -> None:
        self.changed = datetime.now().isoformat(timespec="seconds")
        _save(f"forms/{self.id}.answers", asdict(self))

    def add_up(self) -> tuple[dict[str, str], dict[str, list[str]]]:
        """Fill in the totals. Also gives the boxes that stand in the way of one."""
        done, unclear = sums.add_up(self.totals, self.values, set(self.own), self.comma)
        self.values.update(done)
        return done, unclear

    def delete(self) -> None:
        for path in _home().glob(f"{self.id}.*"):
            path.unlink()


def _home() -> Path:
    path = folder() / "forms"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def start(form: Path, work: Work) -> Work:
    """Keep the form and the answers so far."""
    work.add_up()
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
    order: tuple[str, ...] = ("question", "below", "left", "above", "name")
    if box.kind in ("tick", "radio"):
        order = ("question", "right", "left", "name")
    return next((words[x] for x in order if words.get(x)), "This box has no name")


def called(work: Work, boxes: Iterable[Box]) -> dict[str, str]:
    """A short name for each box: the 1a in "1a Wages", or how the question starts."""
    asks = {box.id: work.questions.get(box.id) or _ask(box) for box in boxes}
    lines = {key: LINE.match(ask) for key, ask in asks.items()}
    seen = Counter(line[1] for line in lines.values() if line)
    names = {}
    for key, ask in asks.items():
        short = ask if len(ask) <= 40 else f"{ask[:38].rstrip()}…"
        line = lines[key]
        names[key] = line[1] if line and seen[line[1]] == 1 else f"“{short}”"
    return names


def fields(work: Work, boxes: list[Box], pages: list[Page]) -> list[dict[str, Any]]:
    """The questions to ask, in order. Boxes that are one field make one question."""
    names = called(work, boxes) if work.totals else {}
    sums_ = {
        key: sums.words(how, names.__getitem__, work.comma)
        for key, how in work.totals.items()
    }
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
                "total": sums_.get(first.id, ""),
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

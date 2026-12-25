"""The person's details: one encrypted file on their computer, and how to use them.

The key to the file is kept by the system: Keychain on a Mac, Credential Manager on
Windows, GNOME Keyring or KWallet on Linux.

The AI writes answers like "{first_name} {last_name}". The real values go in here,
on this computer, and only names ever travel back.
"""

import hashlib
import json
import os
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

import keyring
from cryptography.fernet import Fernet, InvalidToken
from keyring.errors import KeyringError

GROUPS: dict[str, list[str]] = {
    "Name": ["first_name", "middle_name", "last_name"],
    "Birth": [
        "date_of_birth",
        "place_of_birth",
        "country_of_birth",
        "nationality",
        "country_of_citizenship",
        "sex",
        "marital_status",
    ],
    "Address": ["street", "city", "region", "postcode", "country"],
    "Contact": ["email", "phone"],
    "Passport and ID": [
        "passport_number",
        "passport_country",
        "passport_issue_date",
        "passport_expiry_date",
        "national_id_number",
        "tax_id",
    ],
    "Work": ["employer", "job_title"],
}
OPTIONS = {
    "sex": ["Female", "Male", "Other"],
    "marital_status": [
        "Single",
        "Married",
        "Registered partnership",
        "Separated",
        "Divorced",
        "Widowed",
    ],
}
# Other people on a form, and what to offer for them. Their details have the person in
# front, like spouse_first_name and child2_date_of_birth.
PEOPLE: dict[str, tuple[str, list[str]]] = {
    "spouse": ("Husband, wife or partner", list(GROUPS)),
    "child": ("Child", ["Name", "Birth", "Passport and ID"]),
    "mother": ("Mother", ["Name", "Birth"]),
    "father": ("Father", ["Name", "Birth"]),
}
PERSON = re.compile(r"(spouse|mother|father|child([1-9]))_(\w+)")
NAME = re.compile(r"[a-z][a-z0-9_]{1,40}")
TICK_IF = re.compile(r"\{(\w+)=([^{}]+)\}")
PART = re.compile(r"\{\w+:\d+-\d+\}")
SLOT = re.compile(r"\{(\w+)(?::([^{}]+))?\}")
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


class LockedError(Exception):
    """The saved details can't be opened. Says what the person can do."""


def whose(name: str) -> tuple[str, str]:
    """The person a detail is about, and which one: ("spouse", "first_name")."""
    found = PERSON.fullmatch(name)
    return (found[1], found[3]) if found else ("", name)


def others(saved: Iterable[str]) -> dict[str, list[str]]:
    """What to ask about other people, by title. Always has room for one more child."""
    names = {whose(name)[0]: 1 for name in saved}
    children = max((int(x[5:]) for x in names if x.startswith("child")), default=0)
    found = {}
    for person, (title, groups) in PEOPLE.items():
        usual = [name for group in groups for name in GROUPS[group]]
        numbers = range(1, min(children + 1, 9) + 1) if person == "child" else [""]
        for number in numbers:
            who = f"{person}{number}"
            own = [whose(name)[1] for name in saved if whose(name)[0] == who]
            every = dict.fromkeys([*usual, *own])
            found[f"{title} {number}".strip()] = [f"{who}_{x}" for x in every]
    return found


def options(name: str) -> list[str]:
    return OPTIONS.get(whose(name)[1], [])


def is_date(name: str) -> bool:
    name = whose(name)[1]
    return name.endswith("_date") or name.startswith("date_of_")


def folder() -> Path:
    home = Path.home() / ".formshy"
    path = Path(os.environ.get("FORMSHY_HOME") or home)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _key() -> str | None:
    try:
        return keyring.get_password("Formshy", "key to the saved details")
    except KeyringError as error:
        raise LockedError(
            "I can't reach this computer's keychain, which holds the key to the saved "
            "details. Unlock it or allow access, then try again. On Linux this needs "
            "GNOME Keyring or KWallet."
        ) from error


def make_key() -> str:
    """The key, and a new one the first time. Call it before asking for any details."""
    if not (key := _key()):
        try:
            keyring.set_password(
                "Formshy", "key to the saved details", Fernet.generate_key().decode()
            )
        except KeyringError as error:
            raise LockedError(
                "This computer's keychain didn't let me save a key, so I can't keep "
                "details safely."
            ) from error
        key = _key()
    if not key:
        raise LockedError("This computer's keychain didn't keep the key I saved.")
    return key


def _load(name: str) -> Any:
    path = folder() / name
    if not path.exists():
        return None
    try:
        plain = Fernet(_key() or "").decrypt(path.read_bytes())
    except (InvalidToken, ValueError) as error:
        raise LockedError(
            "The key to the saved details is gone from this computer's keychain, so "
            f"nobody can open them. To start again, delete {path}."
        ) from error
    return json.loads(plain)


def _save(name: str, what: Any) -> None:
    _write(name, Fernet(make_key()).encrypt(json.dumps(what).encode()))


def load() -> dict[str, str]:
    """Every saved detail. An empty one means: leave it blank on forms."""
    return dict(_load("details.enc") or {})


def save(details: dict[str, str]) -> None:
    _save("details.enc", details)


def load_signature() -> Any:
    """The signature the person drew, as sign.Ink takes it, or nothing."""
    return _load("signature.enc")


def save_signature(ink: Any) -> None:
    _save("signature.enc", ink)


def _mark(titles: list[str]) -> str:
    return hashlib.sha256(json.dumps(titles).encode()).hexdigest()


def _marks() -> list[str]:
    path = folder() / "column-names.json"
    return list(json.loads(path.read_bytes())) if path.exists() else []


def approved(titles: list[str]) -> bool:
    """Whether the person has said that this first row holds column names."""
    return _mark(titles) in _marks()


def approve(titles: list[str]) -> None:
    _write("column-names.json", json.dumps([*_marks(), _mark(titles)]).encode())


def _write(name: str, what: bytes) -> None:
    """Private from the first byte, and never half written."""
    path = folder() / name
    new = path.with_suffix(".new")
    new.unlink(missing_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with open(os.open(new, flags, 0o600), "wb") as file:
        file.write(what)
    new.replace(path)


def names_in(answer: str) -> list[str]:
    return [match[1] for how in (SLOT, TICK_IF) for match in how.finditer(answer)]


def dated(answer: str) -> set[str]:
    """The names that are asked for as a date, like {date_of_birth:YYYY}."""
    found = SLOT.finditer(answer)
    return {x[1] for x in found if x[2] and not re.fullmatch(r"\d+-\d+", x[2])}


def _one(value: str, how: str | None) -> str:
    if not how or not value:
        return value
    if part := re.fullmatch(r"(\d+)-(\d+)", how):
        plain = re.sub(r"\W|_", "", value)
        return plain[int(part[1]) - 1 : int(part[2])]
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return value
    words = {
        "MONTH": MONTHS[day.month - 1],
        "MON": MONTHS[day.month - 1][:3],
        "YYYY": f"{day.year:04}",
        "YY": f"{day.year % 100:02}",
        "MM": f"{day.month:02}",
        "DD": f"{day.day:02}",
    }
    return re.sub("|".join(words), lambda match: words[match[0]], how)


def matches(answer: str, details: dict[str, str]) -> bool:
    """Whether a tick like {sex=Female} or {sex=Female|F} applies to this person."""
    if not (wanted := TICK_IF.fullmatch(answer.strip())):
        return False
    words = [word.strip().lower() for word in wanted[2].split("|")]
    return bool(have := details[wanted[1]].lower()) and have in words


def put_in(answer: str, details: dict[str, str]) -> str:
    """Swap each {name}, {name:DD/MM/YYYY} or {name:1-3} for the real value."""
    have = [bool(details[match[1]]) for match in SLOT.finditer(answer)]
    if have and not any(have):
        return ""  # And not just the "Mr" of "Mr {last_name}".
    text = SLOT.sub(lambda match: _one(details[match[1]], match[2]), answer)
    if not all(have):  # "{street}, {city}" without a street is just the city.
        text = re.sub(r"[,;/-]\s*(?=[,;/-])", "", text).strip(" ,;/-")
    return " ".join(text.split())


def fill_in(answers: dict[str, str], details: dict[str, str]) -> dict[str, str]:
    """Every answer with the real values in it, or nothing where they're blank."""
    return {
        key: ("yes" if matches(answer, details) else "")
        if TICK_IF.search(answer)
        else put_in(answer, details)
        for key, answer in answers.items()
    }

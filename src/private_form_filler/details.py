"""The person's details: one private file on their computer, and how to use them.

The AI writes answers like "{first_name} {last_name}". The real values go in here,
on this computer, and only names ever travel back.
"""

import json
import os
import re
from datetime import date
from pathlib import Path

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


def is_date(name: str) -> bool:
    return name.endswith("_date") or name.startswith("date_of_")


def folder() -> Path:
    home = Path.home() / ".private-form-filler"
    path = Path(os.environ.get("PFF_HOME") or home)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def load() -> dict[str, str]:
    """Every saved detail. An empty one means: leave it blank on forms."""
    path = folder() / "details.json"
    return dict(json.loads(path.read_bytes())) if path.exists() else {}


def save(details: dict[str, str]) -> None:
    """Private from the first byte, and never half written."""
    path = folder() / "details.json"
    new = path.with_suffix(".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        json.dump(details, file, indent=2)
    new.replace(path)


def names_in(answer: str) -> list[str]:
    return [match[1] for how in (SLOT, TICK_IF) for match in how.finditer(answer)]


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
    """Whether a tick like {sex=Female} applies to this person."""
    if not (wanted := TICK_IF.fullmatch(answer.strip())):
        return False
    return details[wanted[1]].lower() == wanted[2].strip().lower()


def put_in(answer: str, details: dict[str, str]) -> str:
    """Swap each {name}, {name:DD/MM/YYYY} or {name:1-3} for the real value."""
    text = SLOT.sub(lambda match: _one(details[match[1]], match[2]), answer)
    return " ".join(text.split())

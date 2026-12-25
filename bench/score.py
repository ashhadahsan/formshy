"""Compare what a model put in each box with the right answers.

    uv run python bench/score.py           one line per model and form
    uv run python bench/score.py --wrong   also every box that went wrong

Each number is there once for every time the model was asked.

An answer is judged by what ends up on the paper. It's filled in for two made-up
people, and it's only right if it's right for both.
"""

import hashlib
import json
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import NameObject, TextStringObject

from formshy.details import fill_in, names_in
from formshy.form import Box, FormError, _fit, _widgets, boxes

HERE = Path(__file__).parent
NAMES = (
    *("first_name", "middle_name", "last_name", "date_of_birth", "place_of_birth"),
    *("country_of_birth", "nationality", "country_of_citizenship", "sex"),
    *("marital_status", "street", "city", "region", "postcode", "country", "email"),
    *("phone", "passport_number", "passport_country", "passport_issue_date"),
    *("passport_expiry_date", "national_id_number", "tax_id", "employer", "job_title"),
    *("today", "signature"),
)
# No two of one person's details are the same, or a mix-up could look right.
PEOPLE = [
    dict(zip(NAMES, person, strict=True))
    for person in (
        (
            *("Amina", "Noor", "Rahimi", "1991-07-23", "Herat"),
            *("Afghanistan", "Pakistani", "Pakistan", "Female"),
            *("Married", "418 Juniper Lane", "Fresno", "CA", "93704", "United States"),
            *("amina@example.com", "559-555-0142", "XK2208415"),
            *("Islamic Republic of Pakistan", "2021-03-14", "2031-04-13"),
            *("35202-7719046-8", "000-12-3456", "Larkfield Foods", "Line cook"),
            *("2026-01-29", "signature"),
        ),
        (
            *("Carl", "Owen", "Brandt", "1984-11-05", "Graz"),
            *("Austria", "American", "United States", "Male"),
            *("Single", "77 Mill Road", "Dayton", "OH", "45402", "USA"),
            *("carl@example.org", "937-555-0178", "P90317762"),
            *("United States of America", "2019-08-26", "2029-09-25"),
            *("D8814420", "000-98-7601", "Orchard Printing", "Bookbinder"),
            *("2026-01-30", "signature"),
        ),
    )
]
# In the wrong box, these do the most harm.
SENSITIVE = {"passport_number", "national_id_number", "tax_id", "signature"}


def form(name: str) -> Path:
    """The empty form. It's downloaded the first time, and never a changed one."""
    known = json.loads((HERE / "forms.json").read_text("utf-8"))[name]
    path = HERE / "forms" / f"{name}.pdf"
    if not path.exists():
        ask = urllib.request.Request(known["url"])  # noqa: S310
        ask.add_header("User-Agent", "Mozilla/5.0")
        with urllib.request.urlopen(ask, timeout=60) as answer:  # noqa: S310
            data = answer.read()
        if hashlib.sha256(data).hexdigest() != known["sha256"]:
            raise SystemExit(f"{name} has changed, so check its right answers again.")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    return path


def bare(name: str) -> Path:
    """The form without its hidden labels and names, as many forms are.

    What's left for the model is what a person sees: the words around each box.
    """
    path = HERE / "forms" / f"{name} bare.pdf"
    if not path.exists():
        writer, count = PdfWriter(clone_from=form(name)), 0
        for _, _, field in _widgets(writer.pages):
            while field is not None:
                field.pop("/TU", None)
                if "/T" in field:
                    count += 1
                    field[NameObject("/T")] = TextStringObject(f"b{count}")
                field = field["/Parent"].get_object() if "/Parent" in field else None
        writer.write(path)
    return path


def gold(name: str) -> tuple[dict[str, Box], dict[str, list[str]]]:
    """The boxes of a form, and every answer that's right for each."""
    found = {box.id: box for box in boxes(form(name))}
    right = json.loads((HERE / "gold" / f"{name}.json").read_text("utf-8"))
    if found.keys() != right.keys():
        raise SystemExit(f"{name}: {sorted(found.keys() ^ right.keys())} don't match.")
    for key, (first, *_) in right.items():
        if first and "=" not in first and not on_paper(found[key], first, PEOPLE[0]):
            raise SystemExit(f"{name}: {first} doesn't fit in {key}.")
    return found, right


def on_paper(box: Box, answer: str, person: dict[str, str]) -> str:
    """What Formshy would write. Nothing if it doesn't fit: then the person is asked."""
    value = fill_in({box.id: answer.strip()}, defaultdict(str, person))[box.id]
    try:
        value = _fit(box, value) if value else ""
    except FormError:
        return ""
    return re.sub(r"\W|_", "", value).lower()


def judge(box: Box, right: list[str], answer: str) -> str:
    """right, wrong, missed, or left: empty, as it should be."""
    seen = set()
    for person in PEOPLE:
        got = on_paper(box, answer, person)
        if got in {on_paper(box, one, person) for one in right}:
            seen.add("right" if got else "left")
        else:
            seen.add("wrong" if got else "missed")
    return next(x for x in ("wrong", "missed", "right", "left") if x in seen)


def score(
    found: dict[str, Box], right: dict[str, list[str]], answers: dict[str, str]
) -> tuple[Counter[str], dict[str, str]]:
    """How many boxes went which way, and how it went for each."""
    how = {key: judge(found[key], right[key], answers.get(key, "")) for key in found}
    how |= {key: "wrong" for key in answers.keys() - found.keys()}  # Made up.
    total = Counter(how.values())
    total["harmful"] = sum(
        how[key] == "wrong" and bool(SENSITIVE & set(names_in(answer)))
        for key, answer in answers.items()
    )
    return total, how


def main() -> None:
    runs = defaultdict(list)
    for path in sorted((HERE / "raw").glob("*/*.json")):
        run = json.loads(path.read_text("utf-8"))
        runs[run["model"], run["form"], run["hard"]].append(run)
    print(f"{'model':20}{'form':13}{'right':14}{'missed':10}{'wrong':10}", end="")
    print(f"{'harmful':10}{'seconds':12}dollars each")
    for (model, name, hard), every in sorted(runs.items()):
        found, right = gold(name)
        must = [x for x in found if judge(found[x], right[x], "") == "missed"]
        rows, went = [], Counter[str]()
        for run in every:
            answers = {one["box"]: one["text"] for one in run["plan"]["answers"]}
            total, how = score(found, right, answers)
            # Boxes that could have stayed empty don't count as right.
            good = sum(how[key] == "right" for key in must)
            rows.append((good, *(total[x] for x in ("missed", "wrong", "harmful"))))
            went.update(
                f"{one} {key}: {answers.get(key, 'nothing')}"
                for key, one in how.items()
                if one in ("wrong", "missed")
            )
        good, *others = (" ".join(map(str, x)) for x in zip(*rows, strict=True))
        took = " ".join(f"{run['seconds']:.0f}" for run in every)
        dollars = sum(run["dollars"] for run in every) / len(every)
        print(
            f"{model:20}{name + ' hard' * hard:13}{good + f' /{len(must)}':14}", end=""
        )
        print("".join(f"{x:10}" for x in others) + f"{took:12}{dollars:.3f}")
        if "--wrong" in sys.argv:
            for what, times in went.most_common():
                print(f"    {times}x {what}")


if __name__ == "__main__":
    main()

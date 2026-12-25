"""Made-up answers must give the numbers we expect. Needs no model and no internet."""

import json
from itertools import combinations
from pathlib import Path

import pytest
from score import HERE, PEOPLE, gold, judge, score

from formshy.app import READY, fingerprint
from formshy.details import GROUPS
from formshy.form import Box, boxes


def box(kind: str = "text", most: int = 0, options: tuple[str, ...] = ()) -> Box:
    state = "/1" if kind == "tick" else ""
    return Box("p1-1", 1, "a", kind, "", most, options, state)


NAME = ["{first_name} {last_name}", "{first_name} {middle_name} {last_name}"]
CITIZEN = "{country_of_citizenship=United States|USA}"


@pytest.mark.parametrize(
    ("where", "right", "answer", "how"),
    [
        (box(), NAME, "{first_name} {last_name}", "right"),
        (box(), NAME, "{first_name} {middle_name} {last_name}", "right"),
        (box(), NAME, "{last_name}", "wrong"),
        (box(), NAME, "", "missed"),
        (box(), [""], "", "left"),
        (box(), [""], "{passport_number}", "wrong"),
        (box(), [""], "1040", "wrong"),
        (box(), [""], "{spouse_name}", "left"),  # Not a detail, so it gets asked.
        (box(), ["{employer}", ""], "{employer}", "right"),
        (box(), ["{employer}", ""], "", "left"),
        # The date has to be the way round that the form wants.
        *[
            (box(), ["{date_of_birth:MM/DD/YYYY}"], f"{{date_of_birth:{one}}}", how)
            for one, how in (("MM-DD-YYYY", "right"), ("DD/MM/YYYY", "wrong"))
        ],
        # A number that's split over boxes, and one that doesn't fit.
        (box(most=3), ["{tax_id:1-3}"], "{tax_id:1-3}", "right"),
        (box(most=3), ["{tax_id:1-3}"], "{tax_id:2-4}", "wrong"),
        (box(most=3), ["{tax_id:1-3}"], "{tax_id}", "missed"),
        (box(most=9), ["{tax_id}"], "{tax_id}", "right"),
        # A tick must be right for the one it applies to, and for the one it doesn't.
        (box("tick"), ["{sex=Female}"], "{sex=Female}", "right"),
        (box("tick"), ["{sex=Female}"], "yes", "wrong"),
        (box("tick"), ["{sex=Female}"], "", "missed"),
        (box("tick"), [CITIZEN, ""], "{country=United States|USA}", "wrong"),
        (box("tick"), [""], "no", "left"),
        (box("choice", options=("CA", "OH")), ["{region}"], "{region}", "right"),
        (box("choice", options=("CA", "OH")), ["{region}"], "{city}", "missed"),
    ],
)
def test_judge(where: Box, right: list[str], answer: str, how: str) -> None:
    assert judge(where, right, answer) == how


def test_counts() -> None:
    found = {key: box() for key in ("p1-1", "p1-2", "p1-3", "p1-4")}
    right = {"p1-1": NAME, "p1-2": ["{tax_id}"], "p1-3": [""], "p1-4": [""]}
    answers = {"p1-1": NAME[0], "p1-3": "{passport_number}", "p9-9": "{city}"}
    total, how = score(found, right, answers)
    assert how == {
        **{"p1-1": "right", "p1-2": "missed", "p1-3": "wrong", "p1-4": "left"},
        "p9-9": "wrong",
    }
    assert (total["wrong"], total["harmful"]) == (2, 1)


def test_a_mix_up_always_shows() -> None:
    details = [name for names in GROUPS.values() for name in names]
    for person in PEOPLE:
        assert person.keys() == {*details, "today", "signature"}
        for one, other in combinations(person.values(), 2):
            assert one.lower() != other.lower()


def test_right_answers_are_right() -> None:
    """With the W-9 that comes with the tests. score.gold checks the others."""
    found = {x.id: x for x in boxes(Path(HERE, "../tests/forms/w9.pdf"))}
    right = json.loads(Path(HERE, "gold/w-9.json").read_text("utf-8"))
    assert found.keys() == right.keys()
    total, _ = score(found, right, {key: one[0] for key, one in right.items()})
    assert (total["right"], total["missed"], total["wrong"]) == (7, 0, 0)


@pytest.mark.skipif(
    not all((HERE / f"forms/{x.stem}.pdf").exists() for x in HERE.glob("ready/*")),
    reason="run.py or ready.py downloads the forms",
)
def test_the_forms_the_app_knows_are_up_to_date() -> None:
    """Run bench/ready.py if not."""
    ready = json.loads(READY.read_text("utf-8"))
    assert {plan["form"] for plan in ready.values()} == {"w-9", "4506-t", "i-9"}
    for blank, plan in ready.items():
        found, right = gold(plan["form"])
        assert blank == fingerprint([*found.values()])
        _, how = score(found, right, plan["answers"])
        needed = {x for x in found if judge(found[x], right[x], "") == "missed"}
        assert {how[key] for key in needed} == {"right"}
        assert not {key for key, one in how.items() if one == "wrong"}
        asked = {*plan["questions"], *plan["leave_out"]}
        assert asked == found.keys()

"""Totals: the AI says how the form adds up, and only this computer sees the amounts."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_all import JANE, call, everything, w9
from test_page import Person, person

from formshy import details, form, sums, work

__all__ = ["person", "w9"]


@pytest.mark.parametrize(
    ("typed", "comma", "worth"),
    [
        ("1200", False, "1200"),
        ("$1,200.50", False, "1200.50"),
        ("1,00,000", False, "100000"),
        ("1 200", False, "1200"),
        ("1'200.50", False, "1200.50"),
        ("(500)", False, "-500"),
        ("-500", False, "-500"),
        ("1200 USD", False, "1200"),
        ("1.200,50 €", True, "1200.50"),
        ("1.200", True, "1200"),
        ("1200,5", True, "1200.5"),
        ("0", False, "0"),
        # Never guess: 1,5 is one and a half to some, and it isn't fifteen to anyone.
        ("1,5", False, None),
        ("1.200,50", False, None),
        ("1,200.50", True, None),
        ("12.50.1", False, None),
        ("5%", False, None),
        ("two", False, None),
        ("12 and 13", False, None),
        ("9" * 16, False, None),
        ("", False, None),
    ],
)
def test_reads_amounts_or_says_it_cant(typed: str, comma: bool, worth: Any) -> None:
    assert sums.number(typed, comma) == (worth and Decimal(worth))


@pytest.mark.parametrize(
    ("formula", "given", "result"),
    [
        ("p1-1 + p1-2", {"p1-1": "100", "p1-2": "20"}, "120"),
        ("p1-1+p1-2-p1-3", {"p1-1": "100", "p1-3": "30"}, "70"),
        ("sum(p1-1, p1-2, p1-3)", {"p1-1": "0.10", "p1-2": "0.20"}, "0.30"),
        ("p1-1 + p1-2", {"p1-1": "1,000", "p1-2": "500"}, "1,500"),
        ("p1-1 + p1-2", {"p1-1": "1000.5", "p1-2": "500"}, "1500.50"),
        ("p1-1 + p1-2", {}, ""),
        ("p1-1 + p1-2", {"p1-1": "0"}, "0"),
        ("p1-1 - p1-2", {"p1-1": "10", "p1-2": "30"}, "-20"),
        ("max(0, p1-1 - p1-2)", {"p1-1": "10", "p1-2": "30"}, "0"),
        ("over(p1-1, p1-2)", {"p1-1": "10", "p1-2": "30"}, ""),
        ("over(p1-1, p1-2)", {"p1-1": "30", "p1-2": "10"}, "20"),
        ("min(p1-1, 10000)", {"p1-1": "12000"}, "10000"),
        ("p1-1 * 0.0145", {"p1-1": "1000"}, "14.50"),
        ("p1-1 * 0.5", {"p1-1": "0.05"}, "0.03"),
        ("(p1-1 + p1-2) * 2", {"p1-1": "1", "p1-2": "2"}, "6"),
        ("p1-9 * 1500 + p1-1", {"p1-9": "yes", "p1-1": "1"}, "1501"),
        ("p1-1 / p1-2", {"p1-1": "10"}, ""),
    ],
)
def test_adds_up(formula: str, given: dict[str, str], result: str) -> None:
    done, unclear = sums.add_up({"p1-50": formula}, given, set(), False)
    assert done == {"p1-50": result}
    assert bool(unclear) == ("/" in formula)


def test_the_way_people_write_amounts_stays() -> None:
    given = {"p1-1": "1.000,50", "p1-2": "2.000"}
    assert sums.add_up({"p1-5": "p1-1 + p1-2"}, given, set(), True)[0] == {
        "p1-5": "3.000,50"
    }


def test_totals_of_totals_and_ones_own_amount() -> None:
    how = {"p1-9": "p1-3 - p1-4", "p1-3": "p1-1 + p1-2"}
    given = {"p1-1": "10", "p1-2": "20", "p1-4": "5"}
    assert sums.add_up(how, given, set(), False)[0] == {"p1-3": "30", "p1-9": "25"}
    # What the person typed over a total counts from there on.
    given["p1-3"] = "100"
    assert sums.add_up(how, given, {"p1-3"}, False)[0] == {"p1-9": "95"}


def test_a_word_among_the_amounts_gives_no_total() -> None:
    how = {"p1-3": "p1-1 + p1-2", "p1-9": "p1-3 + p1-4"}
    done, unclear = sums.add_up(how, {"p1-1": "10", "p1-2": "ten"}, set(), False)
    assert done == {"p1-3": "", "p1-9": ""}
    assert unclear == {"p1-3": ["p1-2"], "p1-9": ["p1-2"]}


@pytest.mark.parametrize(
    "formula",
    [
        "p1-1 ** 99",
        "__import__('os')",
        "p1-1.real",
        "p1-1 if p1-2 else 3",
        "p1-1 +",
        "",
        "'a'",
        "True",
        "1e999",
        "min()",
        "over(p1-1)",
        "pow(p1-1, 2)",
        "max(*p1-1)",
        "max(p1-1, key=p1-2)",
        "(" * 900 + "p1-1" + ")" * 900,
        "-" * 1500 + "p1-1",
        "p1-1 + " * 400 + "p1-1",
    ],
)
def test_a_formula_is_only_sums(formula: str) -> None:
    with pytest.raises(form.FormError):
        sums.check({"p1-50": formula}, {"p1-50"}, {"p1-1", "p1-2"})


def test_a_total_cant_go_round_in_circles() -> None:
    both = {"p1-1", "p1-2"}
    with pytest.raises(form.FormError, match="p1-2"):
        sums.check({"p1-1": "p1-2 + 1", "p1-2": "p1-1"}, both, both)


def test_says_how_in_the_words_of_the_form() -> None:
    called = {"p1-1": "1a", "p1-2": "1b", "p1-3": "12"}.__getitem__
    assert sums.words("p1-1+p1-2", called) == "1a + 1b"
    assert sums.words("(p1-1 - p1-2) * 0.5", called) == "(1a − 1b) × 0.5"
    assert sums.words("p1-1 - (p1-2 + p1-3)", called) == "1a − (1b + 12)"
    assert sums.words("sum(p1-1, p1-2)", called) == "1a + 1b"
    assert sums.words("p1-3 - sum(p1-1, p1-2)", called) == "12 − (1a + 1b)"
    assert sums.words("max(0, p1-1)", called) == "1a, or 0 if that's less than 0"
    assert sums.words("max(p1-1, p1-2)", called) == "the larger of 1a and 1b"
    assert sums.words("p1-1 * 16100", called) == "1a × 16,100"
    assert sums.words("p1-1 * 0.5", called, comma=True) == "1a × 0,5"
    assert sums.words("over(p1-1, p1-2)", called) == "1a − 1b, if that's more than 0"


async def test_the_page_adds_up_and_the_ai_hears_nothing(
    w9: Path, person: Person
) -> None:
    details.save(JANE)
    told = await call(
        "open_form",
        path=str(w9),
        answers={"p1-1": "4321"},
        questions={"p1-1": "1a: Wages", "p1-2": "1b: Tips", "p1-15": "2: Total"},
        totals={"p1-15": "p1-1 + p1-2"},
    )
    assert "4321" not in told
    shown = person.go().form()
    assert shown["values"]["p1-15"] == "4321"
    total = next(x for x in shown["fields"] if x["boxes"][0]["id"] == "p1-15")
    assert total["total"] == "1a + 1b"
    saved = person.step("save", values={"p1-2": "1000"})
    assert saved["totals"] == {"p1-15": "5321"}
    # Their own amount wins, until they ask for the sum again.
    assert person.step("save", values={"p1-15": "9"})["totals"] == {}
    assert person.step("save", values={"p1-2": "2000"})["totals"] == {}
    assert person.form()["own"] == ["p1-15"]
    assert person.step("total", id="p1-15")["totals"] == {"p1-15": "6321"}
    # A word is pointed out to them before the form is made.
    answer = person.step("finish", values={"p1-2": "lots"})
    assert "1b isn't an amount" in answer["problems"]["p1-15"]
    assert person.view() == "fill"
    assert person.step("finish", values={"p1-2": "2,000"}) == {}
    person.browser.post(person.url, data={"answer": "no"})
    assert "6,321" in everything(w9.parent / "w9 - filled.pdf")
    # And it still adds up when they open it again later.
    assert work.every()[0].totals == {"p1-15": "p1-1 + p1-2"}


@pytest.mark.parametrize(
    ("more", "why"),
    [
        ({"totals": {"p1-15": "p1-1 + p9-9"}}, "p9-9"),
        ({"totals": {"p1-3": "p1-1 + p1-2"}}, "p1-3"),
        ({"totals": {"p1-15": "p1-1"}, "answers": {"p1-15": "5"}}, "p1-15"),
        ({"totals": {"p1-15": "p1-1"}, "leave_out": ["p1-15"]}, "p1-15"),
        ({"totals": {"p1-15": "p1-1 +"}}, "p1-15"),
    ],
)
async def test_wrong_recipes_are_refused(w9: Path, more: Any, why: str) -> None:
    with pytest.raises(Exception, match=why):
        await call("open_form", **{"path": str(w9), "answers": {}, **more})


def test_an_amount_never_loses_its_decimal_point() -> None:
    small = form.Box(id="p1-1", page=1, name="x", kind="text", label="", max_length=6)
    for amount in ("1234.56", "1,234.56", "1234,56"):
        with pytest.raises(form.FormError, match="too long"):
            form._fit(small, amount)
    assert form._fit(small, "03.02.90") == "030290"
    assert form._fit(small, "12-34-56") == "123456"


def test_a_box_is_called_by_its_line_number_when_that_is_clear() -> None:
    asks = {
        "p1-1": "1a. Wages",
        "p1-2": "1b: tips",
        "p1-3": "12 months in work",
        "p1-4": "7 Name",
        "p1-5": "7 Date of birth",
    }
    item = work.Work(
        "Form", "", {}, questions={k: form.tidy(v) for k, v in asks.items()}
    )
    boxes = [SimpleNamespace(id=key, label="") for key in asks]
    names = work.called(item, boxes)  # type: ignore[arg-type]
    assert list(names.values()) == [
        "1a",
        "1b",
        "“12 months in work”",
        "“7 Name”",
        "“7 Date of birth”",
    ]


@pytest.mark.parametrize("formula", ["p1-1 + p1_2", "p1-1 + p1\uff3f2", "p\uff11-1"])
def test_a_box_written_another_way_is_refused_before_any_amount_counts(
    formula: str,
) -> None:
    with pytest.raises(form.FormError):
        sums.check({"p1-50": formula}, {"p1-50"}, {"p1-1", "p1-2"})

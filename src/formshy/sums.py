"""Totals on a form. The AI writes how it adds up, like "p1-4 + p1-5", from what the
form says. The sums are done here, while the person types, so it never sees an amount.
"""

import ast
import re
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal, DecimalException

from .form import FormError

ID = re.compile(r"\bp(\d+)-(\d+)\b")
NAME = re.compile(r"p\d+_\d+")
SIGNS = {ast.Add: " + ", ast.Sub: " − ", ast.Mult: " × ", ast.Div: " ÷ "}
CALLS = {"sum": "", "min": "the smaller of ", "max": "the larger of ", "over": ""}
MARKS = str.maketrans(",.", ".,")
MONEY = "$€£¥₹₨₩₪₱฿₫₺₽"


def _amount(mark: str, gaps: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?P<minus>[-−(]?) ?[^\W\d_]{{0,3}}\.?[{MONEY}]? ?(?P<less>[-−]?)"
        rf"(?P<whole>\d+|\d{{1,3}}(?P<gap>[{gaps}'’ \xa0\u202f])"
        rf"(?:\d{{2,3}}(?P=gap))*\d{{3}})(?:{re.escape(mark)}(?P<cents>\d+))?"
        rf" ?(?:[{MONEY}]|[^\W\d_]{{2,3}})?\)?"
    )


AMOUNTS = {False: _amount(".", ","), True: _amount(",", ".")}


def _read(typed: str, comma: bool) -> re.Match[str] | None:
    typed = typed.strip()
    found = AMOUNTS[comma].fullmatch(typed) if len(typed) <= 40 else None
    if not found or len(re.findall(r"\d", typed)) > 15:
        return None
    return found if typed.startswith("(") == typed.endswith(")") else None


def _worth(found: re.Match[str]) -> Decimal:
    worth = Decimal(re.sub(r"\D", "", found["whole"]) + "." + (found["cents"] or "0"))
    return -worth if found["minus"] or found["less"] else worth


def number(typed: str, comma: bool) -> Decimal | None:
    """What someone typed as an amount, or None rather than a guess."""
    found = _read(typed, comma)
    return _worth(found) if found else None


def _sound(node: ast.AST) -> bool:
    match node:
        case ast.BinOp(left, op, right):
            return type(op) in SIGNS and _sound(left) and _sound(right)
        case ast.UnaryOp(ast.USub(), inner):
            return _sound(inner)
        case ast.Constant(value):
            return type(value) in (int, float) and abs(value) < 10**12  # type: ignore[arg-type]
        case ast.Name(name):
            return bool(NAME.fullmatch(name))
        case ast.Call(ast.Name(name), args, []) if name in CALLS:
            enough = len(args) == 2 if name == "over" else bool(args)
            return enough and all(map(_sound, args))
    return False


def _parse(formula: str) -> ast.expr:
    if len(formula) > 2000:
        raise FormError("too long")
    if re.search(r"\d,\d{3}(?!\d)", formula):
        raise FormError("write 10000, not 10,000")
    try:
        tree = ast.parse(ID.sub(r"p\1_\2", formula).strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise FormError("not a sum") from None
    # Counted first, because it isn't deep then either.
    if sum(1 for _ in ast.walk(tree)) > 400 or not _sound(tree):
        raise FormError("only + - * / and sum, min, max or over(a, b), with box ids")
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    # Else a box could get past check(), and fail only once there are amounts.
    if names - CALLS.keys() != {key.replace("-", "_") for key in used(formula)}:
        raise FormError("write boxes like p1-4")
    return tree


def used(formula: str) -> list[str]:
    """The boxes in a formula."""
    return [found[0] for found in ID.finditer(formula)]


def check(formulas: dict[str, str], texts: set[str], others: set[str]) -> None:
    """Refuse what can't be worked out. Only looks at the form, never at an answer."""
    for key, formula in formulas.items():
        try:
            _parse(formula)
        except FormError as error:
            raise FormError(f"The total for {key} doesn't work: {error}.") from None
        if unknown := sorted(({key} - texts) | (set(used(formula)) - others)):
            raise FormError(
                f"The total for {key} can't use {', '.join(unknown)}. Totals go in "
                "text boxes, and add up boxes that are on the form."
            )
    left = dict(formulas)
    while ready := [k for k, how in left.items() if not left.keys() & set(used(how))]:
        for key in ready:
            del left[key]
    if left:
        raise FormError(f"These totals need each other: {', '.join(sorted(left))}.")


def add_up(
    formulas: dict[str, str], values: dict[str, str], own: set[str], comma: bool
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """The totals, and which boxes stand in the way of one because they're no amounts.

    One the person typed over stays, and counts in the others. Nothing filled in gives
    an empty total, and not a 0 that looks like an answer.
    """
    done: dict[str, str] = {}
    unclear: dict[str, list[str]] = {}

    def total(key: str) -> None:
        amounts: dict[str, Decimal] = {}
        written: list[re.Match[str]] = []
        wrong: list[str] = []
        for box in dict.fromkeys(used(formulas[key])):
            if box in formulas and box not in own and box not in done:
                total(box)
            typed = done.get(box, values.get(box, "")).strip()
            amounts[box] = Decimal(typed == "yes")  # A tick counts as 1.
            if box in unclear:
                wrong += unclear[box] or [box]
            elif typed in ("", "yes", "no"):
                pass
            elif found := _read(typed, comma):
                amounts[box] = _worth(found)
                written.append(found)
            else:
                wrong.append(box)
        done[key] = ""
        if wrong:
            unclear[key] = list(dict.fromkeys(wrong))
        elif written or any(amounts.values()):
            try:
                result = _work_out(_parse(formulas[key]), amounts)
                if result is not None:
                    done[key] = _write(result, written, comma)
            except DecimalException:
                unclear[key] = []  # Divided by nothing, or far too big.

    for key in formulas:
        if key not in own and key not in done:
            total(key)
    return done, unclear


def _work_out(node: ast.AST, amounts: dict[str, Decimal]) -> Decimal | None:
    """None is for "if line 3 is more than line 4" when it isn't."""

    def worth(inner: ast.AST) -> Decimal:
        return _work_out(inner, amounts) or Decimal(0)

    match node:
        case ast.BinOp(left, op, right):
            a, b = worth(left), worth(right)
            if isinstance(op, ast.Add):
                return a + b
            if isinstance(op, ast.Sub):
                return a - b
            return a * b if isinstance(op, ast.Mult) else a / b
        case ast.UnaryOp(_, inner):
            return -worth(inner)
        case ast.Constant(value):
            return Decimal(str(value))
        case ast.Name(name):
            return amounts[name.replace("_", "-")]
        case ast.Call(ast.Name(name), args):
            each = [worth(arg) for arg in args]
            if name == "over":
                return each[0] - each[1] if each[0] > each[1] else None
            if name == "sum":
                return sum(each, Decimal(0))
            return min(each) if name == "min" else max(each)
    raise AssertionError  # _parse has seen to it.


def _write(result: Decimal, like: list[re.Match[str]], comma: bool) -> str:
    """An amount, written the way the person writes theirs."""
    result = result.quantize(Decimal("0.01"), ROUND_HALF_UP)
    whole = result == result.to_integral_value()
    whole = whole and not any(found["cents"] for found in like)
    gap = next((found["gap"] for found in like if found["gap"]), "")
    text = f"{abs(result):,.{0 if whole else 2}f}"
    text = text.translate({ord(","): gap, ord("."): "," if comma else "."})
    return f"-{text}" if result < 0 else text


def words(formula: str, called: Callable[[str], str], comma: bool = False) -> str:
    """The formula for the person to check, with the names that are on the form."""

    def say(node: ast.AST, least: int = 0) -> str:
        """In brackets if it's looser than what's around it: 0 words, 1 +, 2 ×."""
        level = 3
        match node:
            case ast.BinOp(left, op, right):
                level = 1 if isinstance(op, ast.Add | ast.Sub) else 2
                after = level + isinstance(op, ast.Sub | ast.Div)
                text = say(left, level) + SIGNS[type(op)] + say(right, after)
            case ast.UnaryOp(_, inner):
                level, text = 2, f"−{say(inner, 3)}"
            case ast.Call(ast.Name("sum"), args):
                level, text = 1, " + ".join(say(arg, 1) for arg in args)
            case ast.Call(ast.Name("over"), [a, b]):
                level, text = 0, f"{say(a, 1)} − {say(b, 2)}, if that's more than 0"
            case ast.Call(ast.Name("max"), [ast.Constant(0), a]):
                level, text = 0, f"{say(a, 1)}, or 0 if that's less than 0"
            case ast.Call(ast.Name(name), args):
                level, text = 0, CALLS[name] + " and ".join(say(x, 1) for x in args)
            case ast.Name(name):
                text = called(name.replace("_", "-"))
            case ast.Constant(int() | float() as value):
                text = f"{value:,}".translate(MARKS if comma else {})
        return text if level >= least else f"({text})"

    return say(_parse(formula))

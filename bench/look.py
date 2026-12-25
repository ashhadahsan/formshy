"""Draw the right answers on the empty forms, to check them by eye.

    uv run python bench/look.py ~/Downloads/answers

A box that has to stay empty shows a dash.
"""

import sys
from dataclasses import replace
from pathlib import Path

from score import form, gold

from formshy.paper import picture


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for path in sorted(Path(__file__).parent.glob("gold/*.json")):
        found, right = gold(path.stem)
        # A picture shows what comes after the first dash of a box's id.
        shown = [
            replace(box, id="-" + " or ".join(x or "-" for x in right[key][:3]))
            for key, box in found.items()
        ]
        for page in sorted({box.page for box in shown}):
            drawn = picture(form(path.stem), shown, page).picture
            (out / f"{path.stem} page {page}.png").write_bytes(drawn)


if __name__ == "__main__":
    main()

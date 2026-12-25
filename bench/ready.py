"""Write src/formshy/data/ready.json: forms the app can open at once, without an AI.

    uv run python bench/ready.py

The answers are the checked ones from gold/. The questions come from ready/, where
someone has compared each of them with the form. Run it after changing either, or how
Formshy reads labels.
"""

import json

from score import HERE, form

from formshy.app import READY, fingerprint
from formshy.form import boxes


def main() -> None:
    found = {}
    for path in sorted((HERE / "ready").glob("*.json")):
        plan = json.loads(path.read_text("utf-8"))
        gold = json.loads((HERE / "gold" / path.name).read_text("utf-8"))
        # Where empty is fine too, it's for the person to say.
        answers = {key: right[0] for key, right in gold.items() if "" not in right}
        blank = fingerprint(boxes(form(path.stem)))
        found[blank] = {"form": path.stem, "answers": answers, **plan}
    READY.write_text(json.dumps(found, indent=1) + "\n", "utf-8")


if __name__ == "__main__":
    main()

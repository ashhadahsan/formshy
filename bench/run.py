"""Have a model read forms the way the app does, and keep what it answers.

    uv run python bench/run.py claude-haiku-5-5 w-9 i-9
    uv run python bench/run.py claude-haiku-5-5 --hard w-9 i-9

It runs Claude Code, so it uses your own plan there. Run it again for a second
answer: models don't always say the same. With --hard, the model doesn't get the
labels that are hidden in the file.
"""

import json
import os
import sys
import time
from dataclasses import dataclass

from score import HERE, PEOPLE, bare, form

from formshy import ai, server
from formshy.app import prompt


@dataclass
class Job(ai.Job):
    """Asks for one model, and keeps all of what comes back."""

    model: str = ""
    said: str = ""

    def run(self, command: list[str], text: str, folder: str) -> str:
        self.said = super().run([*command, "--model", self.model], text, folder)
        return self.said


def main() -> None:
    hard = "--hard" in sys.argv
    model, *names = [x for x in sys.argv[1:] if x != "--hard"] or [""]
    if not names:
        raise SystemExit(__doc__)
    os.environ.pop("CLAUDE_EFFORT", None)  # Or where it's started from would count.
    # Only the names of these get to the model. Your own saved details stay out of it.
    server.load = lambda: {
        key: value
        for key, value in PEOPLE[0].items()
        if key not in ("today", "signature")
    }
    out = HERE / "raw" / model
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        text = prompt(bare(name) if hard else form(name), "English")
        job, since = Job(model=model), time.time()
        plan = ai.ask("claude", text, job, ai.Plan)
        said = json.loads(job.said)
        run = {
            **{"model": model, "form": name, "hard": hard},
            "seconds": round(time.time() - since, 1),
            "dollars": said["total_cost_usd"],
            "used": [*said["modelUsage"]],
            "plan": plan.model_dump(),
        }
        # Several can run at once, so the name has the time in it.
        path = out / f"{name}{' hard' * hard} {time.time_ns()}.json"
        path.write_text(json.dumps(run, indent=1), "utf-8")
        print(path)


if __name__ == "__main__":
    main()

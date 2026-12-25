# Which model fills in forms best?

A test for Formshy. A model gets an official form and the names of the saved details, such as `first_name` and `passport_number`. It says which detail goes in which box. We compare that with the right answers.

A wrong box is worse than an empty one: people see an empty box, but not a passport number in the wrong place. So these are counted apart.

| Count | What it means |
|---|---|
| right | The right detail is in the box, the way the form wants it |
| missed | The box is empty, so Formshy asks the person |
| wrong | Something is in the box that doesn't belong there |
| harmful | One of the wrong ones, with a passport, ID or tax number, or a signature |

**Normal** is what Formshy sends today. **Hard** leaves out the labels that are hidden in the file, so the model only has the words printed around each box. Many forms have no hidden labels.

## Results

The average of 3 runs on 4 forms (W-9, 4506-T, I-9 and I-130), 25 December 2026. Together the forms have 586 boxes, and a saved detail belongs in 43 of them.

| Model | Right, of 43 | Missed | Wrong | Harmful | Cost for all 4 |
|---|---|---|---|---|---|
| Claude Sonnet 5.6 | 43 | 0 | 0 | 0 | $0.30 |
| Claude Sonnet 5.6, hard | 42 | 1 | 1.7 | 0 | $0.35 |
| Claude Haiku 5.5 | 41.7 | 0.7 | 2.7 | 1 | $0.04 |
| Claude Haiku 5.5, hard | 39 | 3 | 5.7 | 1.7 | $0.05 |

Haiku's harmful boxes are a passport number on the I-9, which not everyone needs to give, and a signature in the wrong box of the 4506-T. Three runs are few, so small differences may be chance.

## Run it

```bash
uv run python bench/run.py claude-haiku-5-5 w-9 i-9         # ask a model
uv run python bench/run.py claude-haiku-5-5 --hard w-9 i-9
uv run python bench/score.py --wrong                         # see how it did
uv run python bench/look.py ~/Downloads/answers              # check the right answers by eye
```

`run.py` uses Claude Code on your computer, and so your own plan. The people in the test are made up.

## Add a form

1. Put its link and checksum in `forms.json`.
2. Write `gold/<form>.json`: for each box, every answer that's right, the best one first. `""` means the box may stay empty.
3. Look at the pictures from `look.py`. Don't trust the hidden labels: on page 3 of the I-9, a box for the first name is labelled "Last Name".

## Forms that need no AI

`ready/<form>.json` holds plain questions for a form. Compare them with the printed form before you add one. `uv run python bench/ready.py` puts them together with the right answers in `src/formshy/data/ready.json`, and the app then opens that form without asking an AI. A new edition of the form no longer matches, so it goes to the AI as before.

## Good to know

- The answers are judged by what ends up on the paper, for two made-up people. So `{sex=Female}` is right and a plain `yes` isn't.
- Models may know famous forms like the W-9 by heart.
- [FormGym](https://github.com/mtoles/FormGym) also tests finding the place on the page. Here Formshy reads the places from the file, so this only tests understanding.

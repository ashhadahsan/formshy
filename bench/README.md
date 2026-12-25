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

## Good to know

- The answers are judged by what ends up on the paper, for two made-up people. So `{sex=Female}` is right and a plain `yes` isn't.
- Models may know famous forms like the W-9 by heart.
- [FormGym](https://github.com/mtoles/FormGym) also tests finding the place on the page. Here Formshy reads the places from the file, so this only tests understanding.

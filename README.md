# Formshy

Your AI assistant fills in your PDF forms, and never sees your personal details.

[![20-second demo: Claude reads a visa form, you type your details on a private page, and the form is filled while Claude sees only codes such as {passport_number}](docs/demo.gif)](docs/demo.mp4)

A real run, sped up, with made-up people.

Visa, tax, HR and school forms ask for your passport number, tax ID and address. With Formshy your assistant only decides which box is what. Your real details go in on your own computer, and the assistant hears "filled, two boxes need you".

It's an [MCP](https://modelcontextprotocol.io) server, so it works with Claude Code and other assistants that support MCP. No account and no API key.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). Then, for Claude Code:

```bash
claude mcp add --scope user formshy -- uvx --from git+https://github.com/ashhadahsan/formshy@v0.1.0 formshy
```

The first start downloads about 170 MB, so if Claude says it couldn't connect, give it a minute and try again.

For another assistant, add a server with the command `uvx` and the arguments `--from git+https://github.com/ashhadahsan/formshy@v0.1.0 formshy`.

## Fill in a form

```bash
claude --tools "" "Fill in this form for me: /path/to/form.pdf"
```

1. The assistant reads the form's questions.
2. A page opens in your browser and asks only for the details this form needs. You type them there, not in the chat. Next time they're already saved.
3. The filled copy opens for you to check and sign. Your original stays as it is.

**Keep the `--tools ""`.** It stops Claude from opening files by itself. Without it, Claude is told not to open the finished form, but it could. The same goes for any other tool you've connected that can read your files.

## Fill in one form for many people

Give it an Excel sheet with one person per row:

```bash
claude --tools "" "Fill in /path/to/form.pdf for everyone in /path/to/people.xlsx"
```

You get a folder with one PDF per person, and a check list that says for each person what was empty or needs a look. There's a [made-up sheet of 20 people](examples/20%20people.xlsx) to try it with.

- The first row must hold the column names, such as "Last name". The assistant sees those words and none of the rows, and a page asks you first if they really are column names.
- Save the sheet as `.xlsx`. Hidden and filtered-out rows are skipped.
- Put first and last names in separate columns if the form asks for them separately.
- If a date like 3/2/1990 could be read two ways, it asks you.

## What the assistant sees

| It sees | It doesn't see |
|---|---|
| The words printed on the form | Your saved details |
| The names of your details, like `passport_number` | Which box was ticked because of a detail, like sex or marital status |
| The column names of a sheet, and how many cells are empty | Any row of the sheet |
| That a detail was too long, or has letters it can't write | The filled form |
| Whatever you type in the chat | |

If a PDF without real boxes was already partly filled in, names and addresses on it look like printed words, so the assistant can read them. Long numbers, email addresses and most dates are hidden. A blank form avoids this.

Your details are saved in one encrypted file, `~/.formshy/details.enc`. The key is in your system's own keychain: Keychain on a Mac, Credential Manager on Windows, GNOME Keyring or KWallet on Linux. The finished forms are ordinary PDFs and aren't encrypted.

To see or change your details:

```bash
uvx --from git+https://github.com/ashhadahsan/formshy@v0.1.0 formshy details
```

## What it can't do yet

This is an early version, so always check a form before you send it.

- **Scans and photos of forms.** It needs a PDF with real boxes, or with printed lines and tick squares it can find.
- **Letters outside the Latin alphabet**, such as Chinese, Arabic or Cyrillic. It leaves those boxes empty and says so.
- **Signatures.** You sign yourself.

It was tried on 31 official forms from the US, Europe, Asia and Australia, and could fill 30 of them.

## Work on it

```bash
git clone https://github.com/ashhadahsan/formshy && cd formshy
uv sync
uv run pytest
```

Ideas and problems are welcome as issues. Please don't attach a form with real details on it.

[MIT licence](LICENSE)

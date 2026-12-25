# Formshy

**Turn a PDF form into a web page.** Your AI assistant asks the questions in plain words and in your language, and never sees your answers.

![A PDF tax return turns into a web page with named steps and plain questions. Then a French visa form is dropped into the desktop app and comes back with questions in English. After that: totals that add up by themselves, questions in Urdu and Spanish, a signature, a paper form filled from a photo, and 20 forms from one spreadsheet](https://ashhadahsan.github.io/formshy/tour.gif?v=0.4.0)

Real runs, sped up, with made-up people. [See each feature on the product page](https://ashhadahsan.github.io/formshy/).

Visa, tax, HR and school forms ask for your passport number, tax ID and address. With Formshy your assistant only decides which box is what. Your real details go in on your own computer, and the assistant hears "filled, two boxes need you".

Use it as [an app of its own](#the-desktop-app) on Windows, Mac or Linux, or [add it to the AI app you already use](#add-it-to-your-ai-app). Formshy itself needs no account and no API key.

## The desktop app

| Download | For |
|---|---|
| [**Windows**](https://github.com/ashhadahsan/formshy/releases/latest/download/Formshy-Windows.exe) | PCs with an Intel or AMD chip |
| [**Mac**](https://github.com/ashhadahsan/formshy/releases/latest/download/Formshy-Mac.dmg) | Macs with an Apple chip (M1 or later) and macOS 13 or later |
| [**Ubuntu and Debian**](https://github.com/ashhadahsan/formshy/releases/latest/download/Formshy-Linux.deb) | Ubuntu 22.04 or later, Intel or AMD |
| [**Other Linux**](https://github.com/ashhadahsan/formshy/releases/latest/download/Formshy-Linux.AppImage) | An AppImage. Allow it to run as a program first |

Open Formshy and drop in an empty form. It becomes a web page that you fill in, sign and save.

**With an AI tool**, the questions are in plain words and in your language, and your saved details are already in the right places. That takes about a minute. Formshy uses [Codex](https://developers.openai.com/codex/cli) or [Claude Code](https://code.claude.com/docs/en/setup) if one is on the same computer and signed in. The AI gets the words on the form and the names of your saved details, such as "passport number". It runs with its tools turned off, so it can't open your files, and it never gets what you type.

**Without one**, the questions are the words printed on the form, and you pick your saved details from a list as you type. The US forms W-9, I-9 and 4506-T open at once with plain questions in English, because Formshy already knows them.

You can also drop in:

- **Photos of a paper form**, one per page. The AI tool looks at them to see where the answers go.
- **A form together with an Excel sheet** with one person per row. You get a filled copy for each of them. The AI tool sees the column names and none of the rows. [More about sheets](#fill-in-one-form-for-many-people)

**Your computer warns you the first time**, because the app isn't signed with a paid certificate yet:

- **Windows:** click "More info", then "Run anyway".
- **Mac:** open it once and close the warning. Then go to System Settings, Privacy & Security, and click "Open Anyway".

To let the AI fill in a whole form for you in a chat, add Formshy to your AI app instead.

This is the first version of the app. It was tested on Windows and on Ubuntu 22.04, 24.04 and 26.04 by a script that installs it, fills in a form and signs it, and with real Codex and Claude Code on a Mac.

## Add it to your AI app

Formshy is an [MCP](https://modelcontextprotocol.io) server, so it works in any AI app that can start MCP servers on your computer, such as Claude, Codex, Gemini CLI, Cursor and VS Code.

**In the Claude desktop app:** download [formshy.mcpb](https://github.com/ashhadahsan/formshy/releases/latest/download/formshy.mcpb) and double-click it. You don't need anything else.

**In any other app:** install [uv](https://docs.astral.sh/uv/getting-started/installation/) first, then add Formshy:

| App | How |
|---|---|
| Claude Code | `claude mcp add --scope user formshy -- uvx --from git+https://github.com/ashhadahsan/formshy@v0.4.0 formshy` |
| Codex | `codex mcp add formshy -- uvx --from git+https://github.com/ashhadahsan/formshy@v0.4.0 formshy` |
| Gemini CLI | `gemini mcp add --scope user formshy uvx -- --from git+https://github.com/ashhadahsan/formshy@v0.4.0 formshy` |
| VS Code | `code --add-mcp '{"name":"formshy","type":"stdio","command":"uvx","args":["--from","git+https://github.com/ashhadahsan/formshy@v0.4.0","formshy"]}'` |
| Cursor, and most others | Add this to the app's MCP settings, in Cursor `~/.cursor/mcp.json`: |

```json
{
  "mcpServers": {
    "formshy": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/ashhadahsan/formshy@v0.4.0", "formshy"]
    }
  }
}
```

Apps that only connect to MCP servers on the internet can't use it, because Formshy runs on your own computer.

This way, whole forms were only filled in with Claude so far. For Codex, Gemini CLI, Cursor and OpenCode it was checked that they connect to Formshy. If a form goes wrong in your app, please open an issue.

The first start downloads about 170 MB, so if the app says it couldn't connect, give it a minute and try again.

## Turn a form into a web page

Say "Turn this form into a web page", and choose the file on the page that opens. You can also give the path to it. A long form, such as a tax return, becomes a web page with named steps and questions in plain words, next to the real form. It saves while you type, so you can stop and go on later. Ask the assistant whenever you don't understand a question.

**Totals add up by themselves.** Where the form says how, such as "add lines 1a to 1h", the assistant writes the recipe and your computer does the sum while you type. You see under each total how it was made, and you can type over it. The assistant doesn't see any amount.

Formshy isn't a tax adviser. It only does the sums that are printed on the form. It doesn't look up tax rates or tables, and the assistant can misread a form, so check each sum before you send it.

### Forms in another language

The form can be in one language and the questions in yours. Say "I don't speak French, ask me in English". It was tried on a French visa form with the questions in English and in Urdu, and on a US tax form in Spanish. The buttons on the page are in English.

Answers can be in Latin letters with any accents (Łukasz, Yağmur, Nguyễn), and in Greek, Cyrillic, Hebrew, Arabic, Persian and Urdu.

## Or let the assistant fill it in

For a form that mostly asks for details you've saved, the assistant can do it all.

Ask "Fill in a form for me with Formshy", and a page opens where you choose the file. You can also give the path to the form. In Claude Code:

```bash
claude --tools "" "Fill in this form for me: /path/to/form.pdf"
```

1. The assistant reads the form's questions.
2. A page opens in your browser and asks only for the details this form needs. You type them there, not in the chat. Next time they're already saved.
3. The filled copy opens for you to check. Your original stays as it is.

**Many assistants can open files by themselves.** Formshy tells them not to open the finished form, but they could. In Claude Code, `--tools ""` stops that. In other apps, turn off the tools that read files or run commands while you fill in a form, if the app lets you. The same goes for any other tool you've connected that can read your files.

### Forms about your family

Visa forms also ask about your husband or wife, your children and your parents. You can save their details too, each under their own name. Ask for "my wife's details" or "both children", or open [your details](#what-the-assistant-sees) and fill them in there.

### Paper forms

Choose photos of the paper, one per page. A page asks if the form is empty and if your assistant may look at it. It then marks where the answers go, and you go on as with any other form. Take the photos straight from above, in good light.

### Sign

Say that you want to sign it. You draw your signature once, or use a photo of it. After that you click where it goes and press Sign. The assistant can open that page, but only you can sign on it. You can also type a date, or anything else that's missing, anywhere on the form.

This puts a picture of your signature on the PDF. Some offices only accept ink on paper or a certified digital signature, so check that first.

### Change a form later

Say "show my forms", or run:

```bash
uvx --from git+https://github.com/ashhadahsan/formshy@v0.4.0 formshy forms
```

You see every form you filled in for yourself, and can open, change or delete it.

## Fill in one form for many people

Give it an Excel sheet with one person per row. In Claude Code:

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
| Whatever you type in the chat | What you type on its pages, and your signature |
| A photo or scan of an empty form, after you say yes | Your list of forms |

If a PDF without real boxes was already partly filled in, names and addresses on it look like printed words, so the assistant can read them. Long numbers, email addresses and most dates are hidden. A blank form avoids this.

Your details, your signature and the answers on each form are saved encrypted, in the folder `~/.formshy`. The key is in your system's own keychain: Keychain on a Mac, Credential Manager on Windows, GNOME Keyring or KWallet on Linux. The empty form and the finished PDFs are ordinary files and aren't encrypted. Files you choose on the page are copied to a `Formshy` folder in your home folder.

To see or change your details:

```bash
uvx --from git+https://github.com/ashhadahsan/formshy@v0.4.0 formshy details
```

### Back up, or move to another computer

At the bottom of the page with your details you can save a backup: one file with your details, your signature and all your forms, locked with a password you choose. On the other computer, open the same page and put it back. Nobody can open the file without the password, and nobody can reset it.

## What it can't do yet

This is an early version, so always check a form before you send it.

- **Chinese, Japanese, Korean, Hindi, Thai and other letters it has no font for.** It leaves those boxes empty and says so.
- **Update itself.** The app has a link that shows whether there's a newer version.
- **Forms with a digital signature in them.** Any change would break it, so it refuses those.
- **Crumpled or slanted photos.** The answers go in straight, so they can land beside the line.

It was tried on 31 official forms from the US, Europe, Asia and Australia, and could fill 30 of them.

## Work on it

```bash
git clone https://github.com/ashhadahsan/formshy && cd formshy
uv sync
uv run pytest
uv run python desktop/build.py  # makes formshy.mcpb
uv run app/build.py             # makes the desktop app, needs Rust and Node too
```

Ideas and problems are welcome as issues. Please don't attach a form with real details on it.

[MIT licence](LICENSE). The fonts for other letters are [Noto Sans Arabic](src/formshy/data/NotoSansArabic-LICENSE.txt) and [DejaVu Sans](src/formshy/data/DejaVuSans-LICENSE.txt), under their own free licences.

# Private Form Filler (rough version)

Fills in PDF forms without the AI seeing your personal details.

You save your details once, on a page on your own computer. Your AI assistant reads the form and decides which box is what. This tool puts in the real values and opens the finished copy.

## Try it

In this folder, with your own PDF:

```bash
claude "Fill in this form for me: /path/to/form.pdf" --strict-mcp-config --mcp-config .mcp.json --tools ""
```

To see or change your details: `uv run private-form-filler details`

## One form for many people

Give it an Excel sheet with one person per row:

```bash
claude "Fill in /path/to/form.pdf for everyone in /path/to/people.xlsx" --strict-mcp-config --mcp-config .mcp.json --tools ""
```

You get a folder next to the form with one PDF per row, and `0 Check list.xlsx`, which says per person what was empty or needs a look. Try it with the made-up `examples/20 people.xlsx`.

- **The first row must hold the column names**, such as "Last name". The assistant sees that row and no other, so a page first shows you those words and asks if they are column names. It asks once per set of names.
- Rows that are hidden or filtered out are skipped.
- Put first and last names in separate columns if the form asks for them separately.
- Dates typed as text can be read two ways (3/2). It works that out from the whole column, and asks if it can't.
- Your own saved details never go on these forms.

## Good to know

- Details are saved in `~/.private-form-filler/details.json`. Only your user account can open it, but it isn't encrypted yet.
- `--tools ""` matters: an assistant that can open any file could read that one, or the finished form.
- What you type in the chat, the assistant does see. It also sees the words printed on the form. If a flat PDF was already partly filled in, names and addresses on it count as printed words. Long numbers, email addresses and dates that look like answers are hidden.
- Flat PDFs, without boxes you can click into, work if the questions sit in a table or have dotted lines and tick squares. It works out where the blanks are, so check those extra carefully.
- Scans don't work yet, and neither do alphabets other than Latin.
- Always check the form before you send it, and sign it yourself.

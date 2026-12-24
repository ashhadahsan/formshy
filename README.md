# Private Form Filler (rough version)

Fills in PDF forms without the AI seeing your personal details.

You save your details once, on a page on your own computer. Your AI assistant reads the form and decides which box is what. This tool puts in the real values and opens the finished copy.

## Try it

In this folder, with your own PDF:

```bash
claude "Fill in this form for me: /path/to/form.pdf" --strict-mcp-config --mcp-config .mcp.json --tools ""
```

To see or change your details: `uv run private-form-filler details`

## Good to know

- Details are saved in `~/.private-form-filler/details.json`. Only your user account can open it, but it isn't encrypted yet.
- `--tools ""` matters: an assistant that can open any file could read that one, or the finished form.
- What you type in the chat, the assistant does see. It also sees the words printed on the form. If a flat PDF was already partly filled in, names and addresses on it count as printed words. Long numbers, email addresses and dates that look like answers are hidden.
- Flat PDFs, without boxes you can click into, work if the questions sit in a table or have dotted lines and tick squares. It works out where the blanks are, so check those extra carefully.
- Scans don't work yet, and neither do alphabets other than Latin.
- Always check the form before you send it, and sign it yourself.

# Clipboard
triggers: clipboard, copy, copied, paste, cut, what did i copy, put on my clipboard
---
- `clipboard_get` — read the current clipboard text. Use for "what's in my clipboard", "what did I
  copy", or to act on something the user just copied.
- `clipboard_set(text)` — put text on the clipboard so the user can paste it elsewhere.
- To paste into the focused app after setting: `press_keys "ctrl+v"`.

For "copy this" about on-screen content, first read the text (`capture_screen` for a native app, or
`browser_read` for a web page), then `clipboard_set` it. Confirm briefly what you copied.

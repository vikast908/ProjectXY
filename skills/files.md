# Files & folders
triggers: file, files, folder, directory, downloads, documents, document, rename, move file, copy file, delete, find file, find my, create folder, open folder, path, save as, pdf, spreadsheet, screenshot
---
Use `run_shell` (Windows cmd) for file/folder work — it's deterministic. Recipes:
- Find a file: `dir /s /b "%USERPROFILE%\*keyword*"` (searches your whole home; narrow the start
  folder if you know it, e.g. `...\Documents\`).
- Open a file or folder: `start "" "<full path>"` (opens in its default app / Explorer).
- List a folder: `dir "<path>"`.   Create: `mkdir "<path>"`.
- Move/rename: `move "<src>" "<dst>"`.   Copy: `copy "<src>" "<dst>"`.
- Common roots: `%USERPROFILE%\Downloads`, `\Documents`, `\Desktop`, `\Pictures`.

Rules: quote EVERY path (spaces). Anything destructive — delete (`del` / `rmdir`), overwriting an
existing file, or a move that clobbers one — `ask_user` FIRST, then run. Read the real result back
(paths found, done/failed); if a search finds nothing, say so — never invent a path.

Local files live on the DISK, not in any browser: even if a browser window is open or focused,
file work is ALWAYS `run_shell` — never a web/cloud file manager (Drive/OneDrive), never
browser_* tools, and never a detour like opening a URL "to check". Verify with the same shell
(`if exist "<path>" (echo EXISTS) else (echo NOT_FOUND)`), not with a screenshot.

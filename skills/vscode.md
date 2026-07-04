# VS Code / coding
triggers: vscode, vs code, code editor, open project, open folder in code, command palette, integrated terminal, open in editor, in vscode
---
- Open a project/file: `run_shell` with `code "<path>"` (opens a folder or file in VS Code), or
  `open_app "code"` for an empty window.
- Then drive it with keyboard shortcuts via `press_keys` (first `capture_screen` to confirm VS Code
  is the focused window):
  command palette `"ctrl+shift+p"` · quick-open file `"ctrl+p"` · find in files `"ctrl+shift+f"` ·
  integrated terminal ``"ctrl+`"`` (control + backtick) · toggle sidebar `"ctrl+b"` · save `"ctrl+s"`.
- Run a palette command: `press_keys "ctrl+shift+p"`, `type_text` the command name, `press_keys "enter"`,
  then `capture_screen` to verify.
- To type code: make sure the editor pane is focused (click it, or `capture_screen` to check), then `type_text`.

Verify each step with `capture_screen` before the next. Don't guess file paths — if unsure, `ask_user`.

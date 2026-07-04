# Windows 11 desktop
triggers: open, launch, app, application, file, folder, run, command, powershell, terminal, cmd, notepad, explorer, calculator, settings, close, minimize, maximize, window, desktop, screenshot, type into, click on
---
Prefer keyboard shortcuts and commands over hunting for pixels. Actuator order:
browser tools (web) → shell/shortcuts → UIA click_element (native apps) → last resort click_target.

Tools:
- `open_app(name)` — launch by Start-menu name / path / protocol: "notepad", "chrome",
  "explorer", "calc", "ms-settings:". After launching, `capture_screen` to confirm it opened
  and is focused before you type.
- `run_shell(command)` — Windows cmd for scriptable work: file/folder ops (`dir`, `copy`,
  `mkdir`, `move`, `del`), launching (`start ...`), quick checks. Needs confirmation; prefer it
  over clicking when a command can do the job.
- `press_keys(keys)` — global shortcuts: "win+r" (Run box), "win+e" (Explorer), "alt+tab"
  (switch window), "ctrl+l" (address bar), "win+d" (show desktop), "ctrl+s" (save).
- `capture_screen` then `click_element(id)` — for native Windows apps (menus, buttons,
  dialogs); the accessibility ids are reliable there. `type_text` types into the focused field.

Habits:
- Always `capture_screen` to verify the right window is focused before typing or clicking.
- One step at a time; re-`capture_screen` after an action to confirm it worked.
- Destructive actions (deleting files, closing unsaved work, overwriting) → `ask_user` first.

"""Desktop control primitives (Phase 2). Pure, synchronous functions — the
permission layer (permissions.guarded) decides whether they run. Lazy dep:
pyautogui. Coordinates are real-screen coordinates (from the UIA tree)."""
from __future__ import annotations

import subprocess


def _gui():
    import pyautogui
    pyautogui.FAILSAFE = True   # slam mouse to a corner to abort
    return pyautogui


def split_chord(keys: str) -> list[str]:
    """'ctrl+s' / 'Ctrl + S' -> ['ctrl','s']. Shared so the chord syntax has one
    definition (used by press_keys here, the media-key check, and browser.press)."""
    return [k.strip().lower() for k in str(keys).replace(" ", "").split("+") if k.strip()]


def click_at(x: int, y: int) -> str:
    g = _gui()
    g.click(int(x), int(y))
    return f"clicked ({x}, {y})"


def type_text(text: str) -> str:
    g = _gui()
    g.typewrite(str(text), interval=0.01)
    return f"typed {len(str(text))} chars"


def press_keys(keys: str) -> str:
    """`keys` like 'ctrl+s' or 'enter'."""
    g = _gui()
    parts = split_chord(keys)
    if len(parts) > 1:
        g.hotkey(*parts)
    elif parts:
        g.press(parts[0])
    return f"pressed {keys}"


def scroll(direction: str = "down", amount: int = 3) -> str:
    g = _gui()
    clicks = int(amount) * (1 if str(direction).lower() == "up" else -1) * 200
    g.scroll(clicks)
    return f"scrolled {direction} {amount}"


def open_app(name: str) -> str:
    # Pass the name via an env var to PowerShell Start-Process so it is NEVER parsed by
    # a shell — this avoids the `cmd /c start` injection/space-splitting (e.g. a name
    # like 'foo & calc' or a spaced path). Start-Process resolves Start-menu apps,
    # executables on PATH, protocols (ms-settings:), and full paths.
    import os
    env = {**os.environ, "PXY_APP": str(name)}
    subprocess.Popen(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Start-Process -FilePath $env:PXY_APP"],
        env=env, shell=False,
    )
    return f"launched {name}"


def run_shell(command: str) -> str:
    proc = subprocess.run(str(command), shell=True, capture_output=True,
                          text=True, timeout=60)
    out = (proc.stdout or "") + (proc.stderr or "")
    return f"exit={proc.returncode}\n{out[:1500]}"

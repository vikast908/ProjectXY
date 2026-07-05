"""Browser control via Chrome DevTools Protocol (Playwright, async).

Deterministic web actuation — read the DOM, click/type by element index, navigate,
switch tabs — which is *far* more reliable than pixel-clicking a browser window
(browsers are the worst case for UIA/OCR). This is the primary path for web tasks;
see `skills/browser.md` for the actuator hierarchy.

Attaches to a Chrome exposing `--remote-debugging-port` (config.CDP_PORT). If none is
listening, launches Chrome on a persistent automation profile (config.CHROME_PROFILE_DIR)
with the port — logins persist there and your main Chrome is untouched. To drive your
REAL profile instead, start Chrome via scripts/start_chrome_debug.ps1 (opens the port
on your default profile), and this attaches to it.

All calls run as coroutines on the core's asyncio loop (Playwright objects are loop-
bound); the agent loop awaits them directly (no worker thread).
"""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess

from core import config, trace

_pw = None
_browser = None
_page = None            # the tab the agent is currently operating on

# DOM extractor: visible interactive elements (tagged with data-xy for click/type) + page text.
_READ_JS = r"""() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return false;
    const s = getComputedStyle(el);
    return !(s.visibility === 'hidden' || s.display === 'none' || s.opacity === '0');
  };
  const sel = 'a,button,input,textarea,select,[role=button],[role=link],[role=textbox],[role=tab],[role=menuitem],[role=checkbox],[contenteditable=true]';
  const out = []; let i = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (!vis(el)) continue;
    el.setAttribute('data-xy', i);
    const label = (el.innerText || el.value || el.getAttribute('aria-label') ||
                   el.getAttribute('placeholder') || el.getAttribute('title') ||
                   el.name || '').replace(/\s+/g, ' ').trim().slice(0, 90);
    out.push({ idx: i, tag: el.tagName.toLowerCase(),
               type: el.getAttribute('type') || '', role: el.getAttribute('role') || '',
               text: label });
    if (++i >= 150) break;
  }
  const body = document.body ? document.body.innerText : '';
  return { title: document.title, url: location.href, elements: out,
           text: body.replace(/\n{3,}/g, '\n\n') };
}"""


def available() -> bool:
    try:
        import playwright  # noqa: F401
        return os.path.exists(config.CHROME_PATH) or _port_open(config.CDP_PORT)
    except Exception:
        return False


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


async def _launch_chrome() -> bool:
    args = [config.CHROME_PATH, f"--remote-debugging-port={config.CDP_PORT}",
            f"--user-data-dir={config.CHROME_PROFILE_DIR}",
            "--no-first-run", "--no-default-browser-check", "about:blank"]
    subprocess.Popen(args, close_fds=True)
    trace.event("browser_launch", profile=config.CHROME_PROFILE_DIR, port=config.CDP_PORT)
    for _ in range(40):                     # up to ~10s for the port to come up
        if _port_open(config.CDP_PORT):
            await asyncio.sleep(0.6)         # let CDP finish initializing
            return True
        await asyncio.sleep(0.25)
    return False


async def _ensure() -> None:
    global _pw, _browser, _page
    if _browser is not None and _browser.is_connected():
        return
    from playwright.async_api import async_playwright
    if _pw is None:
        _pw = await async_playwright().start()
    if not _port_open(config.CDP_PORT):
        if not await _launch_chrome():
            raise RuntimeError(f"Chrome did not open a debug port on {config.CDP_PORT}")
    _browser = await _pw.chromium.connect_over_cdp(f"http://127.0.0.1:{config.CDP_PORT}")
    ctx = _browser.contexts[0] if _browser.contexts else await _browser.new_context()
    pages = [p for p in ctx.pages if not p.is_closed()]
    _page = pages[-1] if pages else await ctx.new_page()


def _ctx():
    ctxs = _browser.contexts
    return ctxs[0] if ctxs else None


def _live_pages():
    ctx = _ctx()
    return [p for p in ctx.pages if not p.is_closed()] if ctx else []


# --- tool operations (all async, run on the core loop) ----------------------

async def list_tabs() -> str:
    await _ensure()
    lines = []
    for i, p in enumerate(_live_pages()):
        try:
            title = await p.title()
        except Exception:
            title = ""
        star = " *" if p is _page else ""
        lines.append(f"#{i}{star} {title[:60]}  —  {p.url}")
    return "Open tabs (* = active):\n" + "\n".join(lines) if lines else "No open tabs."


async def open_url(url: str, new_tab: bool = False) -> str:
    global _page
    await _ensure()
    if new_tab or _page is None or _page.is_closed():
        _page = await _ctx().new_page()
    if not str(url).startswith(("http://", "https://", "chrome:", "about:", "file:")):
        url = "https://" + url
    await _page.goto(url, wait_until="domcontentloaded", timeout=25000)
    await _page.bring_to_front()
    return f"navigated to {url}"


async def switch_tab(index) -> str:
    global _page
    await _ensure()
    pages = _live_pages()
    try:
        index = int(index)
    except (TypeError, ValueError):
        return f"[bad tab index {index!r}]"
    if not (0 <= index < len(pages)):
        return f"[no tab #{index}; {len(pages)} open — use browser_tabs]"
    _page = pages[index]
    await _page.bring_to_front()
    return f"switched to tab #{index} ({_page.url})"


async def read_page() -> str:
    await _ensure()
    if _page is None or _page.is_closed():
        return "[no active tab — use browser_open first]"
    try:
        await _page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    data = await _page.evaluate(_READ_JS)
    els = data.get("elements", [])
    if str(data.get("url", "")).startswith("about:blank") and not els:
        return ("[the automation browser has no page loaded (about:blank), and it is SEPARATE from "
                "the window on the user's screen. Do NOT guess a URL from what's on screen. To control "
                "a video already playing on screen, use media keys (press_keys 'playpause'); to browse "
                "yourself, browser_open a URL first.]")
    lines = [f"#{e['idx']} <{e['tag']}{('/' + e['type']) if e['type'] else ''}"
             f"{(' role=' + e['role']) if e['role'] else ''}> {e['text']}" for e in els]
    out = f"Tab: {data.get('title', '')}  —  {data.get('url', '')}\n\n"
    out += "Interactive elements (click/type by #):\n" + ("\n".join(lines) or "(none found)")
    txt = (data.get("text") or "").strip()
    if txt:
        out += "\n\nPage text:\n" + txt[:5000]
    return out


async def click(index) -> str:
    await _ensure()
    if _page is None or _page.is_closed():
        return "[no active tab]"
    try:
        await _page.click(f'[data-xy="{int(index)}"]', timeout=6000)
        return f"clicked element #{index}"
    except Exception as e:
        return (f"[could not click #{index}: {type(e).__name__} — re-run browser_read; "
                f"the page may have changed and indices are stale]")


async def type_text(index, text) -> str:
    await _ensure()
    if _page is None or _page.is_closed():
        return "[no active tab]"
    loc = _page.locator(f'[data-xy="{int(index)}"]')
    typed = str(text)
    try:
        await loc.fill(typed, timeout=6000)              # inputs/textareas
    except Exception:
        try:
            await loc.click(timeout=6000)                 # contenteditable (e.g. rich bodies)
            await _page.keyboard.type(typed)
        except Exception as e:
            return f"[could not type into #{index}: {type(e).__name__} — re-read the page]"
    # Post-condition: read the field back so the model gets ground truth, not a hopeful
    # "done" (the turn-11 bug: claimed success while the composer stayed empty).
    got = ""
    try:
        got = await loc.input_value(timeout=1500)
    except Exception:
        try:
            got = (await loc.inner_text(timeout=1500)) or ""
        except Exception:
            got = ""
    probe = typed.strip()[:40]
    if got and (probe in got or got.strip()[:40] in typed):
        return f"typed into #{index}: {typed[:50]} (verified — the field now contains the text)"
    if got:
        return (f"[typed into #{index} but the field shows {got[:60]!r} — the text did NOT land as "
                f"expected; re-run browser_read and retry (maybe a different element/composer)]")
    return f"typed into #{index}: {typed[:50]} (could not read the field back to confirm — verify with browser_read)"


_KEYMAP = {"ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift",
           "cmd": "Meta", "win": "Meta", "meta": "Meta", "enter": "Enter", "return": "Enter",
           "tab": "Tab", "esc": "Escape", "escape": "Escape", "space": "Space",
           "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
           "backspace": "Backspace", "delete": "Delete", "home": "Home", "end": "End",
           "pageup": "PageUp", "pagedown": "PageDown"}


async def press(keys: str) -> str:
    await _ensure()
    if _page is None or _page.is_closed():
        return "[no active tab]"
    from core.actions.desktop import split_chord
    parts = []
    for p in split_chord(keys):              # already lowercased tokens
        # single letters stay LOWERCASE: Playwright treats "A" as Shift+a, so an
        # uppercased letter turns e.g. ctrl+a into Ctrl+Shift+A (wrong shortcut).
        parts.append(_KEYMAP.get(p, p if len(p) == 1 else p.capitalize()))
    combo = "+".join(parts)
    await _page.keyboard.press(combo)
    return f"pressed {combo}"


async def wait(arg) -> str:
    await _ensure()
    if _page is None or _page.is_closed():
        return "[no active tab]"
    s = str(arg).strip()
    if s.replace(".", "", 1).isdigit():
        await _page.wait_for_timeout(min(float(s), 15) * 1000)
        return f"waited {s}s"
    try:
        await _page.get_by_text(s, exact=False).first.wait_for(timeout=12000)
        return f"'{s}' appeared on the page"
    except Exception:
        return f"[timed out waiting for '{s}']"


async def shutdown() -> None:
    global _browser, _page
    try:
        if _browser is not None:
            await _browser.close()      # detaches CDP; the user's Chrome stays open
    except Exception:
        pass
    _browser = _page = None

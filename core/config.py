"""Central configuration for ProjectXY.

All modules import from here so constants (model, WS address, hotkeys, denylist)
have a single source of truth. Values can be overridden via environment / .env.
"""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()  # load .env from cwd / project root if present
except Exception:  # python-dotenv not installed yet — env vars still work
    pass

# --- paths ---
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "projectxy.sqlite"

# --- brain / OpenRouter ---
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
MODEL = os.environ.get("PROJECTXY_MODEL", "deepseek/deepseek-v4-flash")
REASONING_EFFORT = os.environ.get("PROJECTXY_REASONING_EFFORT", "low")  # low | medium | high | xhigh
# During multi-step task EXECUTION (after the first tool call, when desktop actions
# are enabled) the loop escalates to this tier so planning/verification is deeper.
# The first response of a turn stays at REASONING_EFFORT to keep the voice loop snappy.
ACTION_REASONING_EFFORT = os.environ.get("PROJECTXY_ACTION_EFFORT", "high")
# Vision helper: a vision-capable model that describes screenshots as TEXT for the
# text-only brain (deepseek-v4-flash has no image input). Empty string disables it.
VISION_MODEL = os.environ.get("PROJECTXY_VISION_MODEL", "google/gemini-3.1-flash-lite-image")
VISION_HELPER_MAX_TOKENS = 200   # output tokens dominate describe latency; terse is fast
# OpenRouter attribution headers (optional but recommended)
OPENROUTER_HEADERS = {
    "HTTP-Referer": "http://localhost",
    "X-Title": "ProjectXY",
}

# --- IPC (WebSocket to the Electron overlay) ---
WS_HOST = os.environ.get("PROJECTXY_WS_HOST", "127.0.0.1")
WS_PORT = int(os.environ.get("PROJECTXY_WS_PORT", "8765"))

# --- browser control (Chrome DevTools Protocol via Playwright) ---
# Deterministic web actuation beats pixel-clicking a browser window. We attach to a
# Chrome exposing a debug port; if none is up, we launch Chrome on a persistent
# automation profile (logins persist, your main Chrome is untouched). To use your
# REAL profile/logins instead, start Chrome via scripts/start_chrome_debug.ps1.
CHROME_PATH = os.environ.get("PROJECTXY_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
CDP_PORT = int(os.environ.get("PROJECTXY_CDP_PORT", "9222"))
CHROME_PROFILE_DIR = os.environ.get("PROJECTXY_CHROME_PROFILE", str(DATA_DIR / "chrome-automation"))

# --- perception ---
UIA_MAX_ELEMENTS = 80        # cap element list to bound tokens/latency (design §5)
RICH_UIA_ELEMENTS = 10       # >= this many UIA elements => skip screenshot+vision (fast path)
LOCATE_MAX_WIDTH = 1366      # downscale for the on-demand screenshot (OCR + vision + click coords)
# OCR compute device — user-selectable in Settings. "auto" uses the GPU when the installed
# onnxruntime exposes a GPU provider (onnxruntime-gpu / onnxruntime-directml), else CPU.
# "gpu"/"cpu" force it (gpu silently falls back to cpu if no GPU provider is present).
OCR_DEVICE = os.environ.get("PROJECTXY_OCR_DEVICE", "auto").lower()   # auto | gpu | cpu

# --- safety (design §9) ---
# Substring/regex-ish markers that force a confirmation even in autonomous mode.
DESTRUCTIVE_MARKERS = [
    "rm ", "del ", "rmdir", "format ", "drop table", "git push", "git reset --hard",
    "shutdown", "reg delete", "mkfs", "> /dev/", "sudo ",
]
DESTRUCTIVE_TOOLS = {"run_shell"}  # tools always requiring confirm

# --- audio ---
# distil-small.en: markedly better than base.en on names/technical words, still CPU-fast.
# (One-time ~150MB model download on first run.) Override with PROJECTXY_WHISPER_SIZE.
STT_MODEL_SIZE = os.environ.get("PROJECTXY_WHISPER_SIZE", "distil-small.en")  # tiny/base/small/distil-small.en...
STT_BEAM_SIZE = int(os.environ.get("PROJECTXY_WHISPER_BEAM", "1"))  # distil is greedy-tuned; bench: b5 = +0.15s, same text
# Biases the decoder toward this domain's vocabulary so proper nouns aren't mangled
# (the "agent"->"Asian" class of error). Keep it short; it's prepended each decode.
STT_INITIAL_PROMPT = os.environ.get(
    "PROJECTXY_WHISPER_PROMPT",
    "Jarvis assistant. Terms: OpenRouter, DeepSeek, agent, GitHub, README, Python, "
    "VS Code, Chrome, screenshot, overlay, memory, Kokoro.")
SAMPLE_RATE = 16000
VAD_SILENCE_MS = 600          # end-of-utterance silence to endpoint (preroll guards onsets)
VAD_PREROLL_MS = 300          # audio kept BEFORE speech onset, so word starts aren't clipped

# --- TTS voice / accent / speed / effect (design §7) ---
# Kokoro voice id; the FIRST char selects accent/language pipeline (a=US, b=UK English).
TTS_VOICE = os.environ.get("PROJECTXY_TTS_VOICE", "af_heart")
TTS_SPEED = float(os.environ.get("PROJECTXY_TTS_SPEED", "1.0"))     # 0.5–2.0, Kokoro-native
TTS_EFFECT = os.environ.get("PROJECTXY_TTS_EFFECT", "none")        # see core.audio.effects.CATALOG
# Curated, offline-verified Kokoro voices across US & UK accents (id, label).
VOICE_CATALOG = [
    ("af_heart", "Heart — US female"), ("af_bella", "Bella — US female"),
    ("af_nicole", "Nicole — US female · soft"), ("af_aoede", "Aoede — US female"),
    ("af_kore", "Kore — US female"), ("af_sarah", "Sarah — US female"),
    ("am_michael", "Michael — US male"), ("am_adam", "Adam — US male"),
    ("am_echo", "Echo — US male"), ("am_onyx", "Onyx — US male · deep"),
    ("am_fenrir", "Fenrir — US male"),
    ("bf_emma", "Emma — UK female"), ("bf_isabella", "Isabella — UK female"),
    ("bf_alice", "Alice — UK female"),
    ("bm_george", "George — UK male"), ("bm_lewis", "Lewis — UK male"),
    ("bm_daniel", "Daniel — UK male"), ("bm_fable", "Fable — UK male"),
]

# --- memory (design §12: facts / episodic / skills / lessons) ---
MEMORY_ENABLED = os.environ.get("PROJECTXY_MEMORY", "1") == "1"
MEMORY_WRITE_APPROVAL = os.environ.get("PROJECTXY_MEMORY_APPROVAL", "0") == "1"  # gate auto-writes
MEM_FACTS_MAX = int(os.environ.get("PROJECTXY_MEM_FACTS_MAX", "200"))
MEM_LESSONS_MAX = int(os.environ.get("PROJECTXY_MEM_LESSONS_MAX", "200"))
MEM_INJECT_FACTS = 8         # top facts injected into a turn's context
MEM_INJECT_LESSONS = 6       # top lessons injected into a turn's context
# Periodic background consolidation ("dreaming"): summarize idle sessions + re-synthesize
# the user profile. 0 disables. Kept long so it's cheap and never competes with a turn.
MEM_DREAM_MINUTES = int(os.environ.get("PROJECTXY_MEM_DREAM_MIN", "20"))

# --- Hermes brain (prototype: drive Hermes Agent over ACP instead of the local loop) ---
# ProjectXY becomes a thin voice/overlay client; Hermes owns model+tools+memory+skills.
HERMES_MODE = os.environ.get("PROJECTXY_HERMES", "0") == "1"     # default OFF → local Brain unchanged
HERMES_ACP_CMD = os.environ.get(
    "PROJECTXY_HERMES_CMD",
    os.path.expandvars(r"%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\hermes.exe"))
HERMES_ACP_CWD = os.environ.get("PROJECTXY_HERMES_CWD", str(Path.home()))
# Safety: deny Hermes's tool-permission requests by default (no unattended action from a
# misheard command). Flip to 1 to auto-approve while watching (design §9 confirm is the real fix).
HERMES_AUTO_APPROVE = os.environ.get("PROJECTXY_HERMES_AUTO_APPROVE", "0") == "1"
# Per-turn ACP session/prompt cap (seconds). A complex multi-step task (record + edit a
# video, etc.) needs far more than a quick chat turn; 180s guillotined real work mid-flight.
# On timeout HermesBrain hard-resets the ACP session so the next turn starts clean.
HERMES_TURN_TIMEOUT = int(os.environ.get("PROJECTXY_HERMES_TURN_TIMEOUT", "600"))
# MCP servers handed to Hermes at session/new. When PROJECTXY_HERMES_ACTUATORS=1, expose
# ProjectXY's Windows actuators (core.mcp_actuators) so the Hermes brain can call our
# actions (capture_screen / press_media_key / etc.) alongside its own — the "keep our
# extras, one brain" seam. Off by default so the voice path stays minimal until validated.
HERMES_MCP_SERVERS: list = []
if os.environ.get("PROJECTXY_HERMES_ACTUATORS", "0") == "1":
    HERMES_MCP_SERVERS = [{
        "name": "projectxy",
        "command": str(ROOT / ".venv312" / "Scripts" / "python.exe"),
        # Embed the repo on sys.path so Hermes can spawn it from ANY cwd (the ACP session
        # cwd is the user's home, where `-m core.mcp_actuators` wouldn't resolve).
        "args": ["-c", f"import sys; sys.path.insert(0, r'{ROOT}'); "
                        "from core.mcp_actuators import main; main()"],
        "env": [],
    }]

# --- wake word (phase 3) — openWakeWord (open source, local, no key) ---
WAKE_MODEL = os.environ.get("PROJECTXY_WAKE_MODEL", "hey_jarvis")
WAKE_THRESHOLD = float(os.environ.get("PROJECTXY_WAKE_THRESHOLD", "0.5"))


def missing_key() -> bool:
    return not OPENROUTER_API_KEY


def dlog(msg: str) -> None:
    """Unified flushed debug log for the whole app -> data/projectxy.log."""
    try:
        from datetime import datetime
        with open(DATA_DIR / "projectxy.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} {msg}\n")
    except Exception:
        pass

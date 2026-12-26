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
PROFILE = Path(os.environ.get("PROJECTXY_PROFILE", ROOT)).resolve()
SKILLS_DIR = PROFILE / "skills"
DATA_DIR = PROFILE / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "projectxy.sqlite"

# --- brain / OpenRouter ---
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
MODEL = os.environ.get("PROJECTXY_MODEL", "openrouter/free")
REASONING_EFFORT = os.environ.get("PROJECTXY_REASONING_EFFORT", "low")  # low | medium | high | xhigh
# During multi-step task EXECUTION (after the first tool call, when desktop actions
# are enabled) the loop escalates to this tier so planning/verification is deeper.
# The first response of a turn stays at REASONING_EFFORT to keep the voice loop snappy.
ACTION_REASONING_EFFORT = os.environ.get("PROJECTXY_ACTION_EFFORT", "high")
# Vision helper: a vision-capable model that describes screenshots as TEXT for the
# brain when needed. Empty string disables it.
VISION_MODEL = os.environ.get("PROJECTXY_VISION_MODEL", "openrouter/free")
VISION_HELPER_MAX_TOKENS = 200   # output tokens dominate describe latency; terse is fast
# OpenRouter attribution headers (optional but recommended)
OPENROUTER_HEADERS = {
    "HTTP-Referer": "http://localhost",
    "X-Title": "ProjectXY",
}

# --- Langfuse tracing (optional LLM observability; see core/telemetry.py) ---
# OFF unless BOTH keys are set AND the `langfuse` package is installed. Uses the
# standard LANGFUSE_* env var names (same as the langfuse skill / CLI), loaded from
# .env above. PROJECTXY_TRACING=0 force-disables even when keys are present.
LANGFUSE_PUBLIC_KEY = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY = os.environ.get("LANGFUSE_SECRET_KEY", "")
# The Python SDK reads LANGFUSE_HOST; the langfuse CLI/skill uses LANGFUSE_BASE_URL. Accept
# either so a self-hosted instance set for the CLI still points the SDK at the right server
# (else traces silently go to cloud.langfuse.com). telemetry exports the resolved value back
# into LANGFUSE_HOST so the SDK singleton picks it up.
LANGFUSE_HOST = (os.environ.get("LANGFUSE_HOST")
                 or os.environ.get("LANGFUSE_BASE_URL")
                 or "https://cloud.langfuse.com")
TRACING = os.environ.get("PROJECTXY_TRACING", "1") != "0"

def tracing_enabled() -> bool:
    """User intent to trace: master switch on + both Langfuse keys present. Whether the
    SDK actually loaded is decided in telemetry (so this stays import-cheap on the loop)."""
    return TRACING and bool(LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY)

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
DESTRUCTIVE_TOOLS = {"run_shell"}  # tools always requiring confirm (in "ask" mode)
# Permission mode for destructive actions (Settings → Permissions, WS set_permissions, persisted).
# "allow" = always allow: no confirm prompts for destructive actions (kill switch, spoken "stop",
#           and the ask_user tool still work). "ask" = confirm each destructive action (design §9).
PERMISSION_MODE = os.environ.get("PROJECTXY_PERMISSIONS", "ask").lower()

# --- audio: speech-to-text (OpenRouter Fish Audio primary, faster-whisper fallback; design §7) ---
# Backend: "openrouter" (cloud via /audio/transcriptions), "local" (faster-whisper), or "auto" (openrouter if key set, else local).
STT_BACKEND = os.environ.get("PROJECTXY_STT_BACKEND", "openrouter").lower()
STT_MODEL = os.environ.get("PROJECTXY_STT_MODEL", "fish-audio/transcribe-2-pro:free")
# Compute device for local faster-whisper fallback (Settings → Speech recognition). GPU via
# faster-whisper/CTranslate2 needs the CUDA runtime (pip nvidia-cublas-cu12 + nvidia-cudnn-cu12);
# stt.py adds their DLLs to PATH and falls back to CPU if CUDA can't load.
STT_DEVICE = os.environ.get("PROJECTXY_STT_DEVICE", "auto").lower()      # auto | gpu | cpu
# Whisper model per device. large-v3-turbo is fast + accurate on GPU; the CPU fallback keeps a small
# distilled model so voice stays usable without a GPU.
STT_MODEL_GPU = os.environ.get("PROJECTXY_WHISPER_GPU", "large-v3-turbo")
STT_MODEL_CPU = os.environ.get("PROJECTXY_WHISPER_CPU", "distil-small.en")
STT_MODEL_SIZE = os.environ.get("PROJECTXY_WHISPER_SIZE", "")            # explicit override (both devices)
STT_BEAM_SIZE = int(os.environ.get("PROJECTXY_WHISPER_BEAM", "5"))       # beam search aids accented speech
# Prepended each decode to bias vocabulary AND prime the accent (proper nouns, domain terms).
STT_INITIAL_PROMPT = os.environ.get(
    "PROJECTXY_WHISPER_PROMPT",
    "The following is clear speech from an Indian English speaker talking to their assistant. "
    "Terms: Jarvis, OpenRouter, DeepSeek, agentic, GitHub, README, Python, VS Code, Chrome, "
    "screenshot, overlay, memory, Kokoro, Hermes.")
SAMPLE_RATE = 16000

# --- audio: voice activity + endpointing (design §7) ---
VAD_PREROLL_MS = 300          # audio kept BEFORE speech onset so word starts aren't clipped
VAD_SILENCE_MS = int(os.environ.get("PROJECTXY_VAD_SILENCE_MS", "800"))  # end-of-turn silence (was 600 — too eager)
VAD_USE_SILERO = os.environ.get("PROJECTXY_VAD_SILERO", "1") != "0"      # neural VAD (bundled) ADDS to energy
VAD_SPEECH_PROB = float(os.environ.get("PROJECTXY_VAD_PROB", "0.5"))     # Silero speech probability threshold
VAD_MIN_SPEECH_MS = int(os.environ.get("PROJECTXY_VAD_MIN_SPEECH_MS", "250"))  # shorter = catch "hi"; guards clicks
# Semantic endpointing: if the transcript trails off on a continuation word ("… and", "… to"),
# the speaker likely isn't done — wait this long for them to resume, then MERGE, before finalizing.
VAD_CONTINUE_MS = int(os.environ.get("PROJECTXY_VAD_CONTINUE_MS", "1500"))
# Barge-in: keep the mic open while the assistant speaks so you can talk over it. Echo-aware —
# needs sustained speech (BARGE_MIN_MS) ABOVE the measured echo floor × BARGE_ECHO_FACTOR to
# interrupt, so it doesn't trip on the assistant's own voice. Best with headphones. 0 disables.
# Spoken "stop" mid-task: keep the mic open during a turn's SILENT tool execution (not just
# while speaking) so a said "stop"/"cancel" kills the running turn — barge-in alone needs
# sustained loud speech and misses a short word. Off = prior gated behavior. See main._maybe_stop.
VOICE_STOP = os.environ.get("PROJECTXY_VOICE_STOP", "1") != "0"
BARGE_IN = os.environ.get("PROJECTXY_BARGE_IN", "1") != "0"
BARGE_MIN_MS = int(os.environ.get("PROJECTXY_BARGE_MIN_MS", "500"))
BARGE_ECHO_FACTOR = float(os.environ.get("PROJECTXY_BARGE_ECHO_FACTOR", "2.5"))
# Reference-informed barge (speaker echo, without headphones): the mic consults
# tts.playback_level() — the KNOWN output at the playhead — and drops to the normal
# speech threshold whenever the speaker is momentarily silent (between words/sentences).
# Speech during those gaps is the USER, not echo. Not full AEC (still deferred): during
# LOUD playback the conservative echo-factor threshold still applies.
BARGE_ECHO_REF = os.environ.get("PROJECTXY_BARGE_ECHO_REF", "1") != "0"
# If the open mic's input stream dies mid-session (headset unplug / Bluetooth switch), try to
# reopen it (with a device re-scan) instead of silently going deaf while the orb says "listening".
MIC_RECOVER = os.environ.get("PROJECTXY_MIC_RECOVER", "1") != "0"
MIC_RECOVER_INTERVAL_S = float(os.environ.get("PROJECTXY_MIC_RECOVER_S", "2.0"))

# --- attention / addressing (open mic) ---
# With the mic open, EVERYTHING in the room is transcribed — including videos, calls, and other
# people. "smart" only sends an utterance to the brain when it's addressed to the assistant:
# it contains a wake phrase ("Jarvis …"), or it arrives inside the attention window (an ongoing
# conversation — the window restarts every time you or the assistant speak). "always" = old
# behavior (answer everything the mic hears).
ATTENTION_MODE = os.environ.get("PROJECTXY_ATTENTION", "smart").lower()   # smart | always
ATTENTION_WINDOW_S = float(os.environ.get("PROJECTXY_ATTENTION_WINDOW_S", "75"))
WAKE_PHRASES = [p.strip() for p in os.environ.get(
    "PROJECTXY_WAKE_PHRASES", "jarvis,hey jarvis,ok jarvis,okay jarvis,jervis").split(",") if p.strip()]

# --- feedback sounds (earcons) + audio ducking ---
EARCONS = os.environ.get("PROJECTXY_EARCONS", "1") != "0"   # chime on listen/ack/error/ready
# Lower other apps' volume while the assistant speaks (Windows per-session volume via pycaw).
DUCK_OTHERS = os.environ.get("PROJECTXY_DUCK", "1") != "0"
DUCK_FACTOR = float(os.environ.get("PROJECTXY_DUCK_FACTOR", "0.3"))   # others' volume × this while speaking

# --- spoken progress on long turns ---
# If a turn runs longer than this with no audio playing, say a short "still working on it" so a
# multi-step task isn't 30-60s of dead air. 0 disables.
PROGRESS_SPEECH_S = float(os.environ.get("PROJECTXY_PROGRESS_S", "12"))

# --- TTS backend / model / voice / accent / speed / effect (design §7) ---
# Backend: "openrouter" (cloud via /audio/speech), "kokoro" / "sapi" (local), or "auto".
TTS_BACKEND = os.environ.get("PROJECTXY_TTS_BACKEND", "openrouter").lower()
TTS_MODEL = os.environ.get("PROJECTXY_TTS_MODEL", "fish-audio/s3-pro:free")
# Voice id: "default" uses the active OpenRouter TTS model's default speaker (Fish Audio voice
# IDs can also be passed via PROJECTXY_TTS_VOICE). Kokoro voice IDs start with accent/lang
# char (a=US, b=UK, h=Hindi).
TTS_VOICE = os.environ.get("PROJECTXY_TTS_VOICE", "default")
TTS_SPEED = float(os.environ.get("PROJECTXY_TTS_SPEED", "1.0"))     # 0.5–2.0
TTS_EFFECT = os.environ.get("PROJECTXY_TTS_EFFECT", "none")        # see core.audio.effects.CATALOG
# Curated voices per TTS backend.
FISH_VOICE_CATALOG = [
    ("default", "Default — Fish Audio S3 Pro"),
]
KOKORO_VOICE_CATALOG = [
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
    ("hf_alpha", "Alpha — Hindi female"), ("hf_beta", "Beta — Hindi female"),
    ("hm_omega", "Omega — Hindi male"), ("hm_psi", "Psi — Hindi male"),
]
VOICE_CATALOG = FISH_VOICE_CATALOG if TTS_BACKEND == "openrouter" else KOKORO_VOICE_CATALOG


def voice_catalog(engine: str | None = None) -> list[tuple[str, str]]:
    eng = (engine or TTS_BACKEND or "openrouter").lower()
    return FISH_VOICE_CATALOG if eng == "openrouter" else KOKORO_VOICE_CATALOG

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
# Daily memory maintenance (runs inside the dream loop, gated to once per 24h via mem_kv):
# re-synthesize the profile from current facts + prune superseded facts and never-hit
# lessons older than this many days. 0 disables the pruning half.
MEM_PRUNE_DAYS = int(os.environ.get("PROJECTXY_MEM_PRUNE_DAYS", "30"))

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

# --- wake word — openWakeWord (open source, local, no key) ---
WAKE_MODEL = os.environ.get("PROJECTXY_WAKE_MODEL", "hey_jarvis")
WAKE_THRESHOLD = float(os.environ.get("PROJECTXY_WAKE_THRESHOLD", "0.5"))
# Acoustic wake detection runs INSIDE the open-mic listener thread (a frame tap — never a
# second mic stream, which would fight the listener for the device). Its unique value is
# hearing "hey jarvis" WHILE THE ASSISTANT SPEAKS: the transcript gate is echo-gated then,
# so without this only a sustained barge-in could interrupt. No-op if openwakeword isn't
# installed; needs live tuning like all mic-side behavior.
WAKE_ACOUSTIC = os.environ.get("PROJECTXY_WAKE_ACOUSTIC", "1") != "0"

# --- mic level stream (voice-reactive orb) ---
# While the open mic runs, broadcast a coarse input level (WS {type:"level"}, ~10Hz, local
# only) so the orb visibly reacts to the user's voice instead of sitting at a flat
# "listening" intensity. Costs one tiny JSON message per ~100ms; 0 disables.
MIC_LEVEL_STREAM = os.environ.get("PROJECTXY_MIC_LEVEL", "1") != "0"


def missing_key() -> bool:
    return not OPENROUTER_API_KEY


def save_json(path, obj) -> None:
    """Atomic JSON write (temp + os.replace) — a crash mid-write must never corrupt
    a prefs/state file (ui_prefs.json, cloned_voices.json)."""
    import json
    import os as _os
    p = Path(path)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    _os.replace(tmp, p)


_LOG_MAX_BYTES = 20 * 1024 * 1024
_log_writes = 0


VERBOSE_DIAGNOSTICS = os.environ.get("PROJECTXY_VERBOSE_DIAGNOSTICS") == "1"


def dlog(msg: str) -> None:
    """Unified flushed debug log for the whole app -> data/projectxy.log.
    Size-capped: rotates to .1 (keeping one generation) so weeks of always-on
    use can't silently fill the disk."""
    global _log_writes
    if not VERBOSE_DIAGNOSTICS:
        return
    try:
        from datetime import datetime
        path = DATA_DIR / "projectxy.log"
        _log_writes += 1
        if _log_writes % 500 == 0:            # stat every 500 writes, not every line
            try:
                if path.stat().st_size > _LOG_MAX_BYTES:
                    bak = path.with_suffix(".log.1")
                    if bak.exists():
                        bak.unlink()
                    path.rename(bak)
            except Exception:
                pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%H:%M:%S.%f')[:-3]} {msg}\n")
    except Exception:
        pass

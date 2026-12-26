"""Persist panel preferences as a single snapshot and restore on failed writes."""
from core import config

APP_FIELDS = {
    "orb": "orb_design", "orb_color": "orb_color", "memory": "memory_on",
    "hermes": "hermes_mode", "attention": "attention_mode", "permissions": "permission_mode",
    "actions": "enable_actions", "shadow": "shadow_mode", "cloud_consent": "cloud_consent",
}
CONFIG_FIELDS = ("TTS_BACKEND", "TTS_VOICE", "TTS_SPEED", "TTS_EFFECT", "OCR_DEVICE",
                 "STT_BACKEND", "STT_DEVICE", "BARGE_IN")


def snapshot(app):
    values = {key: getattr(app, attr) for key, attr in APP_FIELDS.items()}
    values.update({attr.lower(): getattr(config, attr) for attr in CONFIG_FIELDS})
    return values


def save(app):
    values = snapshot(app)
    try:
        config.save_json(config.DATA_DIR / "ui_prefs.json", values)
    except OSError as exc:
        for key, attr in APP_FIELDS.items():
            setattr(app, attr, app.saved_preferences[key])
        for attr in CONFIG_FIELDS:
            setattr(config, attr, app.saved_preferences[attr.lower()])
        raise ValueError("Could not save preferences. Check disk access.") from exc
    app.saved_preferences = values


def validate(message):
    kind = message["type"]
    value = message.get("value")
    choices = {
        "set_permissions": ("ask", "allow"), "set_attention": ("smart", "always"),
        "set_effort": ("low", "medium", "high", "xhigh"),
        "set_ocr_device": ("cpu", "gpu", "auto"),
        "set_stt_device": ("cpu", "gpu", "auto", "cloud"),
        "set_tts_backend": ("auto", "openrouter", "sapi", "kokoro"),
        "set_orb": ("plasma", "aurora", "halo", "pulse", "constellation", "vortex", "ripple",
                    "flame", "crystal", "hologram", "nova", "hud", "molten", "singularity"),
    }
    if kind in choices and value not in choices[kind]:
        raise ValueError("Unknown setting value.")
    if kind == "set_orb_color" and value != "auto" and not (type(value) is int and 0 <= value <= 360):
        raise ValueError("Invalid hue.")
    if kind == "set_speed" and not (type(value) in (int, float) and 0.5 <= value <= 2):
        raise ValueError("Invalid speech speed.")
    if kind in {"set_model", "set_vision_model", "set_voice", "set_effect", "set_profile"}:
        if not isinstance(value, str) or len(value) > 600 or (kind == "set_model" and not value.strip()):
            raise ValueError("Invalid text field.")

"""Optional Langfuse tracing — LLM observability for the local brain (design: obs layer).

OFF unless LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY are set AND the `langfuse` package
is installed; `PROJECTXY_TRACING=0` force-disables. When off, every function here is a
cheap no-op and the app runs byte-for-byte as before — same pattern as the app's other
optional features (GPU STT, vision helper, Hermes).

Best practices baked in (per the langfuse `instrumentation` skill):
  • Framework integration over manual spans: `make_client()` hands out the Langfuse OpenAI
    *drop-in* when tracing is on, so model name + token usage + latency + the correct
    "generation" observation type are captured automatically for EVERY LLM call.
  • Span hierarchy: `turn_span()` opens one span per turn; because asyncio.to_thread copies
    contextvars into the worker thread, the streamed brain rounds (and any tool-time vision
    calls) nest under that turn's trace automatically.
  • Descriptive trace names + explicit trace input/output (never the raw function args).
  • Session grouping: the app's episodic session id becomes the Langfuse session_id, so a
    whole conversation groups in the Sessions view.
  • Flush on shutdown so a "Turn off" doesn't drop buffered traces.

The Langfuse client is a process-wide singleton shared with the `langfuse.openai` drop-in,
so we fetch it via get_client() (NOT a fresh Langfuse()) — otherwise our flush() wouldn't
flush the drop-in's traces.

Docs: https://langfuse.com/docs/integrations/openai/python
"""
from __future__ import annotations

import contextlib
import os

from core import config

_lf = None          # the shared Langfuse client (singleton)
_ready = False       # tracing is live (keys + master switch + SDK import all OK)
_checked = False     # _setup() has run once


def _setup() -> None:
    """Resolve tracing state once. Import-only (no network) so it's safe to trigger from
    anywhere, including the event loop — the langfuse import itself is the one cost and is
    paid off-loop by init() during warmup."""
    global _lf, _ready, _checked
    if _checked:
        return
    _checked = True
    if not config.tracing_enabled():
        return
    # The SDK reads host + keys straight from env; make sure the resolved host (which may
    # have come from LANGFUSE_BASE_URL) is the one the SDK singleton sees.
    os.environ["LANGFUSE_HOST"] = config.LANGFUSE_HOST
    try:
        from langfuse import get_client
        import langfuse.openai  # noqa: F401 — warm the drop-in module (it patches on import)
        _lf = get_client()      # reads LANGFUSE_* from env (already loaded by config.load_dotenv())
        _ready = True
    except Exception as e:      # not installed / bad env — degrade silently to no-op
        config.dlog(f"[telemetry] Langfuse unavailable, tracing OFF: {e}")
        _ready = False


def init() -> bool:
    """Warm the SDK off the event loop (call via asyncio.to_thread in _warm_all). Does an
    auth check purely for a log line — a failure here does NOT disable tracing (a boot-time
    network blip shouldn't kill observability for the session)."""
    _setup()
    if _ready and _lf is not None:
        try:
            ok = _lf.auth_check()
            config.dlog(f"[telemetry] Langfuse tracing ON -> {config.LANGFUSE_HOST} (auth={ok})")
        except Exception as e:
            config.dlog(f"[telemetry] Langfuse tracing ON (auth check skipped: {e})")
    return _ready


def enabled() -> bool:
    _setup()
    return _ready


def openai_class():
    """The OpenAI client class to instantiate. The Langfuse drop-in when tracing is on
    (auto-captures model / token usage / latency as a 'generation'), else the plain SDK.
    Import is lazy so nothing pulls in OpenTelemetry when tracing is off."""
    if enabled():
        try:
            from langfuse.openai import OpenAI
            return OpenAI
        except Exception:
            pass
    from openai import OpenAI
    return OpenAI


@contextlib.contextmanager
def turn_span(name: str, *, user_text: str, session_id=None, user_id=None, tags=None):
    """One trace per turn; LLM generations inside nest under it (Langfuse v4 API). Yields the
    span, or None when tracing is off. Trace input is set explicitly to the user's message —
    never the raw call args — per the skill's guidance. session_id/user_id/tags are applied at
    the trace level via propagate_attributes. Any Langfuse error degrades to untraced."""
    if not enabled():
        yield None
        return
    # Enter the Langfuse context managers under a guard: if SETUP fails we degrade to untraced
    # (yield None) instead of crashing the turn. Once setup succeeds we yield inside `with stack`
    # so an exception from the turn BODY propagates normally through the spans' __exit__ (marking
    # the span failed) and back to the caller — never swallowed here.
    span = None
    stack = contextlib.ExitStack()
    try:
        from langfuse import propagate_attributes
        stack.enter_context(propagate_attributes(
            trace_name=name,
            session_id=(str(session_id) if session_id is not None else None),
            user_id=user_id,
            tags=tags,
        ))
        span = stack.enter_context(_lf.start_as_current_observation(
            as_type="span", name=name, input=user_text))
        try:
            span.set_trace_io(input=user_text)   # trace-level input (not just the span's)
        except Exception:
            pass
    except Exception as e:
        config.dlog(f"[telemetry] turn_span setup error (continuing untraced): {e}")
        stack.close()
        yield None
        return
    with stack:
        yield span


def set_output(span, output: str) -> None:
    """Record the turn's final answer as both span and trace output. No-op when off."""
    if span is None or not _ready:
        return
    try:
        span.update(output=output)
        span.set_trace_io(output=output)
    except Exception:
        pass


def flush() -> None:
    if _ready and _lf is not None:
        try:
            _lf.flush()
        except Exception:
            pass


def shutdown() -> None:
    """Flush + stop the background exporter so 'Turn off' never drops buffered traces."""
    if _lf is not None:
        try:
            _lf.flush()
        except Exception:
            pass
        try:
            _lf.shutdown()
        except Exception:
            pass

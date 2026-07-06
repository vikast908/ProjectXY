"""OpenRouter client wrapper + a single streaming round.

OpenRouter is OpenAI-compatible; we point the OpenAI SDK at its base URL
(design.md §2). `stream_round` runs one model call synchronously (meant to be
called via asyncio.to_thread), streaming text deltas to `on_delta` and
accumulating any tool calls.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Optional

from core import config


def make_client():
    # telemetry hands back the Langfuse OpenAI drop-in when tracing is on (auto-captures
    # model/tokens/latency), else the plain SDK — either way it's the OpenAI client API.
    from core import telemetry
    OpenAI = telemetry.openai_class()
    return OpenAI(
        base_url=config.OPENROUTER_BASE_URL,
        api_key=config.OPENROUTER_API_KEY,
        default_headers=config.OPENROUTER_HEADERS,
    )


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict = field(default_factory=dict)
    raw_args: str = ""


@dataclass
class RoundResult:
    text: str
    tool_calls: list[ToolCall]
    finish_reason: Optional[str]


def _retryable(exc: Exception) -> bool:
    """Transient API failures worth one silent retry: network drops, timeouts,
    rate limits, and 5xx. Auth/4xx (other than 429) are NOT — they won't heal."""
    name = type(exc).__name__
    if name in ("APIConnectionError", "APITimeoutError", "RateLimitError",
                "InternalServerError", "ConnectError", "ReadTimeout", "ConnectTimeout"):
        return True
    status = getattr(exc, "status_code", None)
    return status is not None and (status == 429 or status >= 500)


def stream_round(
    client,
    messages: list[dict],
    tools: Optional[list[dict]],
    on_delta: Callable[[str], None],
    effort: Optional[str] = None,
) -> RoundResult:
    """One streaming completion. Blocking — run in a worker thread.
    `effort` overrides config.REASONING_EFFORT for this call (the loop raises it
    during multi-step task execution).

    Transient failures (network blip, 429, 5xx) are retried with backoff — but ONLY
    while no delta has been surfaced yet: once text streamed to the user/TTS, a
    retry would re-speak it, so mid-stream failures propagate instead."""
    last_exc: Exception | None = None
    for attempt in range(3):
        streamed = False

        def _delta(t, _on=on_delta):
            nonlocal streamed
            streamed = True
            _on(t)

        try:
            return _stream_round_once(client, messages, tools, _delta, effort)
        except Exception as e:
            last_exc = e
            if streamed or attempt == 2 or not _retryable(e):
                raise
            import time
            config.dlog(f"[brain] transient API error ({type(e).__name__}: {e}); "
                        f"retry {attempt + 1}/2 in {1 + 2 * attempt}s")
            time.sleep(1 + 2 * attempt)
    raise last_exc or RuntimeError("stream_round: retries exhausted")  # unreachable with attempts>0


def _stream_round_once(
    client,
    messages: list[dict],
    tools: Optional[list[dict]],
    on_delta: Callable[[str], None],
    effort: Optional[str] = None,
) -> RoundResult:
    eff = effort or config.REASONING_EFFORT
    kwargs = dict(
        model=config.MODEL,
        messages=messages,
        stream=True,
    )
    # Only request extended reasoning for the higher tiers; low/medium omit it
    # entirely so the model responds fast (right default for a real-time voice loop).
    if eff in ("high", "xhigh"):
        kwargs["extra_body"] = {"reasoning": {"effort": eff}}
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"

    # With Langfuse tracing on, ask OpenRouter to emit a final usage chunk (empty choices,
    # already skipped by the loop below) so the drop-in can record token counts → cost, and
    # give the generation a descriptive name. Gated so the untraced path is unchanged.
    from core import telemetry
    if telemetry.enabled():
        kwargs["stream_options"] = {"include_usage": True}
        kwargs["name"] = "brain-round"

    stream = client.chat.completions.create(**kwargs)

    text_parts: list[str] = []
    partial: dict[int, dict] = {}   # index -> {"id","name","args"}
    finish: Optional[str] = None

    for chunk in stream:
        if not chunk.choices:
            continue
        choice = chunk.choices[0]
        delta = choice.delta
        if getattr(delta, "content", None):
            text_parts.append(delta.content)
            on_delta(delta.content)
        if getattr(delta, "tool_calls", None):
            for tc in delta.tool_calls:
                slot = partial.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                if tc.id:
                    slot["id"] = tc.id
                fn = getattr(tc, "function", None)
                if fn:
                    if fn.name:
                        slot["name"] += fn.name
                    if fn.arguments:
                        slot["args"] += fn.arguments
        if choice.finish_reason:
            finish = choice.finish_reason

    tool_calls: list[ToolCall] = []
    for _, slot in sorted(partial.items()):
        try:
            args = json.loads(slot["args"]) if slot["args"].strip() else {}
        except json.JSONDecodeError:
            args = {}
        tool_calls.append(
            ToolCall(id=slot["id"] or f"call_{len(tool_calls)}",
                     name=slot["name"], args=args, raw_args=slot["args"])
        )

    return RoundResult(text="".join(text_parts), tool_calls=tool_calls, finish_reason=finish)

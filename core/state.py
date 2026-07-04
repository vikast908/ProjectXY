"""Agent lifecycle state machine (design.md §8).

    Off ──▶ Listening (armed) ──▶ Active (in a turn) ──▶ Listening
                 ▲                        │
                 └──── Paused ◀───────────┘

Kept deliberately tiny: it validates transitions and notifies a listener so the
overlay can reflect state. All the heavy work lives elsewhere.
"""
from __future__ import annotations

from enum import Enum
from typing import Callable, Optional


class State(str, Enum):
    OFF = "off"
    LISTENING = "listening"   # armed, waiting for push-to-talk / wake word
    ACTIVE = "active"         # a turn is in progress (thinking / acting / speaking)
    PAUSED = "paused"         # mic muted, overlay dimmed


# Allowed transitions. ACTIVE can only be entered from LISTENING; PAUSED from
# either armed state; everything can go OFF.
_ALLOWED = {
    State.OFF: {State.LISTENING},
    State.LISTENING: {State.ACTIVE, State.PAUSED, State.OFF},
    State.ACTIVE: {State.LISTENING, State.PAUSED, State.OFF},
    State.PAUSED: {State.LISTENING, State.OFF},
}


class StateMachine:
    def __init__(self, on_change: Optional[Callable[[State], None]] = None):
        self._state = State.OFF
        self._on_change = on_change

    @property
    def state(self) -> State:
        return self._state

    def can(self, target: State) -> bool:
        return target in _ALLOWED.get(self._state, set()) or target == self._state

    def to(self, target: State) -> bool:
        """Transition if allowed. Returns True if the state changed."""
        if target == self._state:
            return False
        if target not in _ALLOWED.get(self._state, set()):
            return False
        self._state = target
        if self._on_change:
            self._on_change(target)
        return True

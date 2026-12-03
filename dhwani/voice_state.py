"""Centralized Voice Lifecycle State Machine for Dhwani."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import threading
import time
from typing import Callable


class VoiceState(str, Enum):
    DISABLED = "DISABLED"
    IDLE = "IDLE"
    WAKE_WORD_STANDBY = "WAKE_WORD_STANDBY"
    WAKE_WORD_DETECTED = "WAKE_WORD_DETECTED"
    LISTENING = "LISTENING"
    SPEECH_DETECTED = "SPEECH_DETECTED"
    RECORDING = "RECORDING"
    ENDPOINT_DETECTED = "ENDPOINT_DETECTED"
    PROCESSING = "PROCESSING"
    TRANSCRIBING = "TRANSCRIBING"
    UNDERSTANDING = "UNDERSTANDING"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    SPEAKING = "SPEAKING"
    RECOVERING = "RECOVERING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    NOT_UNDERSTOOD = "NOT_UNDERSTOOD"
    UNSUPPORTED = "UNSUPPORTED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    ERROR = "ERROR"
    TIMED_OUT = "TIMED_OUT"
    DEVICE_UNAVAILABLE = "DEVICE_UNAVAILABLE"
    STT_FAILED = "STT_FAILED"
    TTS_FAILED = "TTS_FAILED"


TERMINAL_STATES: set[VoiceState] = {
    VoiceState.COMPLETED,
    VoiceState.PARTIAL,
    VoiceState.NOT_UNDERSTOOD,
    VoiceState.UNSUPPORTED,
    VoiceState.REJECTED,
    VoiceState.CANCELLED,
    VoiceState.FAILED,
    VoiceState.ERROR,
    VoiceState.TIMED_OUT,
    VoiceState.DEVICE_UNAVAILABLE,
    VoiceState.STT_FAILED,
    VoiceState.TTS_FAILED,
}

_ALL_EXCEPTIONAL = {
    VoiceState.NOT_UNDERSTOOD,
    VoiceState.UNSUPPORTED,
    VoiceState.REJECTED,
    VoiceState.CANCELLED,
    VoiceState.FAILED,
    VoiceState.ERROR,
    VoiceState.TIMED_OUT,
    VoiceState.DEVICE_UNAVAILABLE,
    VoiceState.STT_FAILED,
    VoiceState.TTS_FAILED,
}

VALID_TRANSITIONS: dict[VoiceState, set[VoiceState]] = {
    VoiceState.DISABLED: {VoiceState.IDLE, VoiceState.WAKE_WORD_STANDBY, VoiceState.LISTENING},
    VoiceState.IDLE: {VoiceState.DISABLED, VoiceState.WAKE_WORD_STANDBY, VoiceState.LISTENING, VoiceState.WAKE_WORD_DETECTED, VoiceState.PROCESSING, VoiceState.UNDERSTANDING, VoiceState.CANCELLED},
    VoiceState.WAKE_WORD_STANDBY: {VoiceState.DISABLED, VoiceState.IDLE, VoiceState.WAKE_WORD_DETECTED, VoiceState.LISTENING, VoiceState.SPEAKING, VoiceState.RECOVERING, VoiceState.CANCELLED, VoiceState.ERROR},
    VoiceState.WAKE_WORD_DETECTED: {VoiceState.LISTENING, VoiceState.RECORDING, VoiceState.ENDPOINT_DETECTED, VoiceState.SPEAKING, VoiceState.TRANSCRIBING, VoiceState.UNDERSTANDING, VoiceState.WAKE_WORD_STANDBY, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR, VoiceState.IDLE},
    VoiceState.LISTENING: {VoiceState.SPEECH_DETECTED, VoiceState.RECORDING, VoiceState.ENDPOINT_DETECTED, VoiceState.TIMED_OUT, VoiceState.WAKE_WORD_STANDBY, VoiceState.RECOVERING, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR, VoiceState.IDLE},
    VoiceState.SPEECH_DETECTED: {VoiceState.RECORDING, VoiceState.ENDPOINT_DETECTED, VoiceState.CANCELLED, VoiceState.TIMED_OUT, VoiceState.FAILED, VoiceState.ERROR},
    VoiceState.RECORDING: {VoiceState.ENDPOINT_DETECTED, VoiceState.TIMED_OUT, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR, VoiceState.NOT_UNDERSTOOD},
    VoiceState.ENDPOINT_DETECTED: {VoiceState.PROCESSING, VoiceState.TRANSCRIBING, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR, VoiceState.NOT_UNDERSTOOD},
    VoiceState.PROCESSING: {VoiceState.TRANSCRIBING, VoiceState.UNDERSTANDING, VoiceState.CONFIRMATION_REQUIRED, VoiceState.EXECUTING, VoiceState.SPEAKING, VoiceState.NOT_UNDERSTOOD, VoiceState.UNSUPPORTED, VoiceState.REJECTED, VoiceState.DEVICE_UNAVAILABLE, VoiceState.STT_FAILED, VoiceState.TIMED_OUT, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR},
    VoiceState.TRANSCRIBING: {VoiceState.PROCESSING, VoiceState.UNDERSTANDING, VoiceState.WAKE_WORD_DETECTED, VoiceState.NOT_UNDERSTOOD, VoiceState.STT_FAILED, VoiceState.TIMED_OUT, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR},
    VoiceState.UNDERSTANDING: {VoiceState.CONFIRMATION_REQUIRED, VoiceState.EXECUTING, VoiceState.SPEAKING, VoiceState.NOT_UNDERSTOOD, VoiceState.UNSUPPORTED, VoiceState.REJECTED, VoiceState.DEVICE_UNAVAILABLE, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR},
    VoiceState.CONFIRMATION_REQUIRED: {VoiceState.EXECUTING, VoiceState.SPEAKING, VoiceState.REJECTED, VoiceState.CANCELLED, VoiceState.TIMED_OUT, VoiceState.FAILED, VoiceState.ERROR},
    VoiceState.EXECUTING: {VoiceState.VERIFYING, VoiceState.SPEAKING, VoiceState.COMPLETED, VoiceState.PARTIAL, VoiceState.DEVICE_UNAVAILABLE, VoiceState.TIMED_OUT, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR},
    VoiceState.VERIFYING: {VoiceState.SPEAKING, VoiceState.COMPLETED, VoiceState.PARTIAL, VoiceState.FAILED, VoiceState.ERROR, VoiceState.TIMED_OUT, VoiceState.CANCELLED, VoiceState.DEVICE_UNAVAILABLE},
    VoiceState.SPEAKING: {VoiceState.COMPLETED, VoiceState.PARTIAL, VoiceState.WAKE_WORD_STANDBY, VoiceState.LISTENING, VoiceState.RECOVERING, VoiceState.NOT_UNDERSTOOD, VoiceState.UNSUPPORTED, VoiceState.REJECTED, VoiceState.CANCELLED, VoiceState.FAILED, VoiceState.ERROR, VoiceState.TIMED_OUT, VoiceState.DEVICE_UNAVAILABLE, VoiceState.STT_FAILED, VoiceState.TTS_FAILED, VoiceState.CONFIRMATION_REQUIRED, VoiceState.IDLE, VoiceState.DISABLED},
    VoiceState.RECOVERING: {VoiceState.WAKE_WORD_STANDBY, VoiceState.IDLE, VoiceState.DISABLED, VoiceState.ERROR, VoiceState.CANCELLED},
}
for _term in TERMINAL_STATES:
    VALID_TRANSITIONS[_term] = {VoiceState.IDLE, VoiceState.DISABLED, VoiceState.WAKE_WORD_STANDBY, VoiceState.LISTENING, VoiceState.SPEAKING, VoiceState.TTS_FAILED}


class InvalidStateTransition(RuntimeError):
    """Raised when attempting an illegal voice lifecycle state transition."""


@dataclass
class StateTransitionRecord:
    request_id: str
    from_state: str
    to_state: str
    detail: str
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "from_state": self.from_state,
            "to_state": self.to_state,
            "detail": self.detail,
            "timestamp": round(self.timestamp, 3),
        }


class VoiceStateMachine:
    """Thread-safe voice lifecycle state machine with request-ID correlation."""

    def __init__(self, on_transition: Callable[[StateTransitionRecord], None] | None = None):
        self._lock = threading.Lock()
        self._state: VoiceState = VoiceState.IDLE
        self._active_request_id: str | None = None
        self._history: list[StateTransitionRecord] = []
        self._on_transition = on_transition

    @property
    def state(self) -> VoiceState:
        with self._lock:
            return self._state

    @property
    def active_request_id(self) -> str | None:
        with self._lock:
            return self._active_request_id

    def begin_request(self, request_id: str, initial_state: VoiceState = VoiceState.LISTENING, detail: str = "") -> StateTransitionRecord:
        with self._lock:
            if self._state in TERMINAL_STATES or self._state in {VoiceState.DISABLED, VoiceState.WAKE_WORD_STANDBY}:
                self._state = VoiceState.IDLE
            if self._state != VoiceState.IDLE:
                raise InvalidStateTransition(f"Cannot start request '{request_id}' while in state {self._state.value}.")
            self._active_request_id = request_id
            return self._transition_unlocked(request_id, initial_state, detail)

    def transition(self, request_id: str, target: VoiceState, detail: str = "") -> StateTransitionRecord | None:
        """Transition to target state for request_id. Ignores duplicate target or stale request_id."""
        with self._lock:
            if self._active_request_id and request_id != self._active_request_id:
                return None  # Stale request cannot overwrite newer request state
            if self._state == target:
                return None  # Suppress duplicate state change
            allowed = VALID_TRANSITIONS.get(self._state, set())
            if target not in allowed:
                raise InvalidStateTransition(
                    f"Illegal voice state transition for {request_id}: {self._state.value} -> {target.value}"
                )
            return self._transition_unlocked(request_id, target, detail)

    def force_terminal(self, request_id: str, target: VoiceState, detail: str = "") -> StateTransitionRecord | None:
        """Safely force an exceptional terminal state during recovery/cancellation."""
        if target not in TERMINAL_STATES:
            raise ValueError(f"{target} is not a terminal state.")
        with self._lock:
            if self._active_request_id and request_id != self._active_request_id:
                return None
            if self._state == target:
                return None
            return self._transition_unlocked(request_id, target, detail)

    def finish_to_idle(self, request_id: str, detail: str = "Returned to IDLE") -> StateTransitionRecord | None:
        with self._lock:
            if self._active_request_id and request_id != self._active_request_id:
                return None
            if self._state == VoiceState.IDLE:
                self._active_request_id = None
                return None
            rec = self._transition_unlocked(request_id, VoiceState.IDLE, detail)
            self._active_request_id = None
            return rec

    def reset(self) -> None:
        with self._lock:
            self._state = VoiceState.IDLE
            self._active_request_id = None

    def get_history(self, limit: int = 30) -> list[dict]:
        with self._lock:
            return [r.to_dict() for r in self._history[-limit:]]

    def _transition_unlocked(self, request_id: str, target: VoiceState, detail: str) -> StateTransitionRecord:
        rec = StateTransitionRecord(
            request_id=request_id,
            from_state=self._state.value,
            to_state=target.value,
            detail=detail,
        )
        self._state = target
        self._history.append(rec)
        if len(self._history) > 200:
            self._history = self._history[-200:]
        if self._on_transition:
            try:
                self._on_transition(rec)
            except Exception:
                pass
        return rec

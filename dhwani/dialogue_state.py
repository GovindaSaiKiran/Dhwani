"""Isolated multi-turn DialogueStateManager, short-term memory & consent-gated long-term preferences."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import json
from pathlib import Path
import re
import threading
import time
from typing import Any

from dhwani.config import WORKSPACE_DIR, sanitize_diagnostic_text


USER_PREFERENCES_FILE = WORKSPACE_DIR / "user_preferences.json"

_SENSITIVE_MEMORY_PATTERNS = (
    re.compile(r"\b(?:otp|verification\s+code|pin|password|passcode|cvv|mpin)\s*(?:is|:|=)?\s*[A-Za-z0-9\-]{3,10}\b", re.IGNORECASE),
    re.compile(r"\b\d{4,6}\s+(?:is\s+your\s+)?(?:otp|pin|code)\b", re.IGNORECASE),
)


def sanitize_conversation_text(text: str | None) -> str:
    """Strip OTPs, PINs, passwords, and API secrets before storing turn history."""
    cleaned = sanitize_diagnostic_text(text)
    if not cleaned:
        return ""
    for pat in _SENSITIVE_MEMORY_PATTERNS:
        cleaned = pat.sub("[SENSITIVE_REDACTED]", cleaned)
    return cleaned


class PendingTaskStatus(str, Enum):
    NONE = "NONE"
    COLLECTING_INFORMATION = "COLLECTING_INFORMATION"
    WAITING_FOR_CLARIFICATION = "WAITING_FOR_CLARIFICATION"
    READY_FOR_CONFIRMATION = "READY_FOR_CONFIRMATION"
    WAITING_FOR_CONFIRMATION = "WAITING_FOR_CONFIRMATION"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    PARTIAL_COMPLETION = "PARTIAL_COMPLETION"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


_TERMINAL_TASK_STATES = {
    PendingTaskStatus.NONE,
    PendingTaskStatus.COMPLETED,
    PendingTaskStatus.PARTIAL_COMPLETION,
    PendingTaskStatus.FAILED,
    PendingTaskStatus.CANCELLED,
    PendingTaskStatus.EXPIRED,
}


@dataclass
class PendingTask:
    """Represents an in-progress multi-turn slot collection or confirmation request."""

    request_id: str
    intent: str  # e.g. SEND_WHATSAPP | CALL_CONTACT | OPEN_APP | COMPLEX_TASK
    action_summary: str = ""
    original_goal: str = ""
    collected_entities: dict[str, Any] = field(default_factory=dict)
    missing_entities: list[str] = field(default_factory=list)
    pending_question: str = ""
    status: PendingTaskStatus = PendingTaskStatus.NONE
    requires_confirmation: bool = False
    created_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + 180.0)
    last_updated_at: float = field(default_factory=time.time)

    def is_expired(self, now: float | None = None) -> bool:
        t = now if now is not None else time.time()
        return self.status not in _TERMINAL_TASK_STATES and t > self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "intent": self.intent,
            "action_summary": self.action_summary,
            "original_goal": self.original_goal,
            "collected_entities": dict(self.collected_entities),
            "missing_entities": list(self.missing_entities),
            "pending_question": self.pending_question,
            "status": self.status.value,
            "requires_confirmation": self.requires_confirmation,
            "created_at": round(self.created_at, 3),
            "expires_at": round(self.expires_at, 3),
        }


@dataclass
class ConversationTurn:
    """One bounded conversational turn in short-term memory."""

    turn_id: int
    role: str  # user | assistant
    text: str
    language: str = "te-IN"
    decision_type: str = "CHAT"
    intent: str | None = None
    entities: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "role": self.role,
            "text": self.text,
            "language": self.language,
            "decision_type": self.decision_type,
            "intent": self.intent,
            "entities": dict(self.entities),
            "timestamp": round(self.timestamp, 3),
        }


@dataclass
class ConversationContext:
    """Isolated short-term dialogue state for one (user_id, conversation_id)."""

    conversation_id: str
    user_id: str = "default"
    user_language: str = "te-IN"
    current_topic: str = "general"
    turns: deque[ConversationTurn] = field(default_factory=lambda: deque(maxlen=12))
    recent_entities: dict[str, Any] = field(default_factory=dict)
    pending_task: PendingTask | None = None
    last_task_result: dict[str, Any] | None = None
    generation: int = 0
    turn_counter: int = 0
    updated_at: float = field(default_factory=time.time)

    def add_turn(
        self,
        role: str,
        text: str,
        language: str,
        decision_type: str = "CHAT",
        intent: str | None = None,
        entities: dict[str, Any] | None = None,
    ) -> ConversationTurn:
        self.turn_counter += 1
        safe_txt = sanitize_conversation_text(text)
        # Never store raw message body long-term inside recent_entities
        safe_ents = {
            k: v for k, v in (entities or {}).items()
            if k not in {"message", "raw_text", "otp", "password", "pin"}
        }
        t = ConversationTurn(
            turn_id=self.turn_counter,
            role=role,
            text=safe_txt,
            language=language,
            decision_type=decision_type,
            intent=intent,
            entities=safe_ents,
        )
        self.turns.append(t)
        self.updated_at = time.time()
        return t

    def active_pending_task(self) -> PendingTask | None:
        if self.pending_task is None:
            return None
        if self.pending_task.is_expired():
            self.pending_task.status = PendingTaskStatus.EXPIRED
            return None
        if self.pending_task.status in _TERMINAL_TASK_STATES:
            return None
        return self.pending_task

    def to_prompt_summary(self, max_turns: int = 6) -> dict[str, Any]:
        recent = [t.to_dict() for t in list(self.turns)[-max_turns:]]
        active_pt = self.active_pending_task()
        return {
            "conversation_id": self.conversation_id,
            "current_topic": self.current_topic,
            "user_language": self.user_language,
            "recent_entities": dict(self.recent_entities),
            "pending_task": active_pt.to_dict() if active_pt else None,
            "last_task_result": self.last_task_result,
            "recent_turns": recent,
        }


class DialogueStateManager:
    """Thread-safe manager keeping separate isolated contexts per conversation & user."""

    def __init__(self, max_turns: int = 12, default_pending_ttl_s: float = 180.0):
        self.max_turns = max(4, int(max_turns))
        self.default_pending_ttl_s = float(default_pending_ttl_s)
        self._lock = threading.RLock()
        self._contexts: dict[tuple[str, str], ConversationContext] = {}

    def get_context(
        self,
        conversation_id: str,
        user_id: str = "default",
        default_language: str = "te-IN",
    ) -> ConversationContext:
        cid = (conversation_id or "default-conv").strip() or "default-conv"
        uid = (user_id or "default").strip() or "default"
        key = (uid, cid)
        with self._lock:
            ctx = self._contexts.get(key)
            if ctx is None:
                ctx = ConversationContext(
                    conversation_id=cid,
                    user_id=uid,
                    user_language=default_language or "te-IN",
                    turns=deque(maxlen=self.max_turns),
                )
                self._contexts[key] = ctx
            else:
                # Automatically expire stale pending tasks cleanly on access
                ctx.active_pending_task()
            return ctx

    def update_pending_task(
        self,
        ctx: ConversationContext,
        task: PendingTask | None,
        expected_generation: int | None = None,
    ) -> bool:
        """Update pending task safely; rejects stale async writers whose generation mismatches."""
        with self._lock:
            if expected_generation is not None and ctx.generation != expected_generation:
                return False
            ctx.generation += 1
            ctx.pending_task = task
            ctx.updated_at = time.time()
            return True

    def record_turn_pair(
        self,
        ctx: ConversationContext,
        user_text: str,
        assistant_text: str,
        language: str,
        decision_type: str,
        intent: str | None = None,
        entities: dict[str, Any] | None = None,
        topic: str | None = None,
        expected_generation: int | None = None,
    ) -> bool:
        with self._lock:
            if expected_generation is not None and ctx.generation != expected_generation:
                return False
            ctx.generation += 1
            if topic:
                ctx.current_topic = topic
            if language:
                ctx.user_language = language
            ctx.add_turn("user", user_text, language, decision_type, intent, entities)
            ctx.add_turn("assistant", assistant_text, language, decision_type, intent, entities)
            if entities:
                if entities.get("target") or entities.get("contact_name"):
                    ctx.recent_entities["last_contact"] = entities.get("contact_name") or entities.get("target")
                if entities.get("app_name") or entities.get("package_name"):
                    ctx.recent_entities["last_app"] = entities.get("app_name") or entities.get("package_name")
            return True

    def reset_conversation(self, conversation_id: str, user_id: str = "default") -> ConversationContext:
        cid = (conversation_id or "default-conv").strip() or "default-conv"
        uid = (user_id or "default").strip() or "default"
        key = (uid, cid)
        with self._lock:
            old = self._contexts.get(key)
            next_gen = (old.generation + 10) if old else 1
            lang = old.user_language if old else "te-IN"
            fresh = ConversationContext(
                conversation_id=cid,
                user_id=uid,
                user_language=lang,
                turns=deque(maxlen=self.max_turns),
                generation=next_gen,
            )
            self._contexts[key] = fresh
            return fresh


class PreferenceMemoryStore:
    """Consent-controlled long-term user preferences (never stores private chats, OTPs, or secrets)."""

    ALLOWED_FIELDS = {
        "preferred_language",
        "preferred_voice",
        "speech_speed",
        "response_style",
        "accessibility_mode",
        "consent_granted",
    }

    DEFAULT_PREFS = {
        "preferred_language": "te-IN",
        "preferred_voice": "Lakshmi",
        "speech_speed": "normal",
        "response_style": "warm_brief",
        "accessibility_mode": "standard",
        "consent_granted": False,
        "updated_at": 0.0,
    }

    def __init__(self, filepath: Path = USER_PREFERENCES_FILE):
        self.filepath = Path(filepath)
        self._lock = threading.Lock()

    def _load_all(self) -> dict[str, dict[str, Any]]:
        if not self.filepath.exists():
            return {}
        try:
            data = json.loads(self.filepath.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_all(self, data: dict[str, dict[str, Any]]) -> None:
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        self.filepath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def get_preferences(self, user_id: str = "default") -> dict[str, Any]:
        uid = (user_id or "default").strip() or "default"
        with self._lock:
            all_data = self._load_all()
            prefs = dict(self.DEFAULT_PREFS)
            if uid in all_data and isinstance(all_data[uid], dict):
                for k, v in all_data[uid].items():
                    if k in self.ALLOWED_FIELDS or k == "updated_at":
                        prefs[k] = v
            return prefs

    def update_preferences(
        self,
        updates: dict[str, Any],
        user_id: str = "default",
        consented: bool | None = None,
    ) -> tuple[bool, dict[str, Any], str]:
        """Update long-term user preferences ONLY when user consent is present."""
        uid = (user_id or "default").strip() or "default"
        with self._lock:
            all_data = self._load_all()
            cur = dict(self.DEFAULT_PREFS)
            cur.update(all_data.get(uid) or {})

            effective_consent = bool(cur.get("consent_granted")) if consented is None else bool(consented)
            if "consent_granted" in updates:
                effective_consent = bool(updates["consent_granted"])

            if not effective_consent:
                return (
                    False,
                    cur,
                    "Explicit user consent is required before saving long-term preferences.",
                )

            cur["consent_granted"] = True
            for k, v in updates.items():
                if k in self.ALLOWED_FIELDS and k != "consent_granted" and v is not None:
                    cur[k] = str(v).strip()
            cur["updated_at"] = round(time.time(), 3)
            all_data[uid] = cur
            self._save_all(all_data)
            return True, cur, "Preferences saved."

    def clear_preferences(self, user_id: str = "default") -> dict[str, Any]:
        uid = (user_id or "default").strip() or "default"
        with self._lock:
            all_data = self._load_all()
            all_data.pop(uid, None)
            self._save_all(all_data)
            return dict(self.DEFAULT_PREFS)

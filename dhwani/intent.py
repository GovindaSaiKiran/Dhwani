"""Centralized Intent Schema, Validation, and Extraction for Dhwani."""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import re

from dhwani.acknowledgements import format_acknowledgement
from dhwani.config import (
    APP_ALIAS_INDEX,
    APP_REGISTRY,
    SENSITIVE_GOAL_KEYWORDS,
    SENSITIVE_INTENTS,
)
from dhwani.language import LanguageDetectionResult, NormalizationResult


EXECUTION_ROUTES = {"FAST_PATH", "ARTEMIS", "CLARIFY", "UNSUPPORTED"}

SUPPORTED_INTENTS = {
    "OPEN_APP",
    "CLOSE_APP",
    "GO_HOME",
    "GO_BACK",
    "OPEN_SETTINGS",
    "TAKE_SCREENSHOT",
    "TURN_ON_FLASHLIGHT",
    "TURN_OFF_FLASHLIGHT",
    "INCREASE_VOLUME",
    "DECREASE_VOLUME",
    "SET_VOLUME",
    "GET_DEVICE_STATUS",
    "CALL_CONTACT",
    "SEND_WHATSAPP",
    "SEARCH_YOUTUBE",
    "SEARCH_AMAZON",
    "SEARCH_FLIPKART",
    "SEARCH_PLAY_STORE",
    "TYPE_TEXT",
    "RECENT_APPS",
    "OPEN_NOTIFICATIONS",
    "QUICK_SETTINGS",
    "MEDIA_MUTE",
    "MEDIA_PLAY_PAUSE",
    "SCROLL_UP",
    "SCROLL_DOWN",
    "COMPLEX_TASK",
    "CLARIFY",
    "UNSUPPORTED",
}


class IntentValidationError(ValueError):
    """Raised when a CommandIntent fails schema validation."""


@dataclass
class CommandIntent:
    request_id: str
    original_text: str
    detected_language: str
    normalized_text: str
    intent: str
    entities: dict = field(default_factory=dict)
    confidence: float = 0.0
    execution_route: str = "CLARIFY"
    requires_confirmation: bool = False
    confirmation_prompt: str | None = None
    clarification_prompt: str | None = None
    language_details: dict = field(default_factory=dict)

    def validate(self) -> "CommandIntent":
        if not self.request_id or not isinstance(self.request_id, str):
            raise IntentValidationError("request_id must be a non-empty string.")
        if not isinstance(self.original_text, str):
            raise IntentValidationError("original_text must be a string.")
        if not isinstance(self.detected_language, str) or not self.detected_language:
            raise IntentValidationError("detected_language must be a non-empty string.")
        if not isinstance(self.normalized_text, str):
            raise IntentValidationError("normalized_text must be a string.")
        if self.intent not in SUPPORTED_INTENTS:
            raise IntentValidationError(f"Unsupported intent '{self.intent}'.")
        if not isinstance(self.entities, dict):
            raise IntentValidationError("entities must be a dict.")
        if not isinstance(self.confidence, (int, float)) or not (0.0 <= float(self.confidence) <= 1.0):
            raise IntentValidationError("confidence must be between 0.0 and 1.0.")
        if self.execution_route not in EXECUTION_ROUTES:
            raise IntentValidationError(f"Invalid execution_route '{self.execution_route}'.")

        # Validate per-intent required entities
        if self.intent in {"OPEN_APP", "CLOSE_APP"}:
            app_key = self.entities.get("app_key")
            if not app_key or app_key not in APP_REGISTRY:
                raise IntentValidationError(f"{self.intent} requires a valid registered app_key.")
        elif self.intent == "SET_VOLUME":
            lvl = self.entities.get("level")
            if not isinstance(lvl, int) or not (0 <= lvl <= 15):
                raise IntentValidationError("SET_VOLUME requires integer 'level' in range 0..15.")
        elif self.intent == "CALL_CONTACT":
            if not self.entities.get("target"):
                raise IntentValidationError("CALL_CONTACT requires 'target'.")
        elif self.intent == "SEND_WHATSAPP":
            if not self.entities.get("target") or not self.entities.get("message"):
                raise IntentValidationError("SEND_WHATSAPP requires 'target' and 'message'.")
        elif self.intent in {"SEARCH_YOUTUBE", "SEARCH_AMAZON", "SEARCH_FLIPKART", "SEARCH_PLAY_STORE"}:
            if not self.entities.get("query"):
                raise IntentValidationError(f"{self.intent} requires 'query'.")
        elif self.intent == "TYPE_TEXT":
            if not self.entities.get("text"):
                raise IntentValidationError("TYPE_TEXT requires 'text'.")
        elif self.intent == "COMPLEX_TASK":
            if not self.entities.get("goal"):
                raise IntentValidationError("COMPLEX_TASK requires 'goal'.")

        return self

    def to_dict(self) -> dict:
        return {
            "request_id": self.request_id,
            "original_text": self.original_text,
            "detected_language": self.detected_language,
            "normalized_text": self.normalized_text,
            "intent": self.intent,
            "entities": self.entities,
            "confidence": round(float(self.confidence), 3),
            "execution_route": self.execution_route,
            "requires_confirmation": self.requires_confirmation,
            "confirmation_prompt": self.confirmation_prompt,
            "clarification_prompt": self.clarification_prompt,
            "language_details": self.language_details,
        }


def resolve_app_from_registry(raw_app: str) -> tuple[str | None, str | None, float]:
    """Resolve an app string against APP_REGISTRY. Returns (app_key, app_name, score)."""
    if not raw_app:
        return None, None, 0.0
    cleaned = re.sub(r"\s+", " ", raw_app.strip().lower())
    cleaned = re.sub(r"^(?:the|my|app)\s+|\s+(?:app|application)$", "", cleaned).strip()
    if not cleaned:
        return None, None, 0.0

    if cleaned in APP_ALIAS_INDEX:
        key = APP_ALIAS_INDEX[cleaned]
        return key, APP_REGISTRY[key]["name"], 1.0

    # High-threshold fuzzy match only (avoid unsafe over-matching)
    matches = difflib.get_close_matches(cleaned, list(APP_ALIAS_INDEX.keys()), n=1, cutoff=0.84)
    if matches:
        key = APP_ALIAS_INDEX[matches[0]]
        score = difflib.SequenceMatcher(None, cleaned, matches[0]).ratio()
        return key, APP_REGISTRY[key]["name"], score

    return None, None, 0.0


def _contains_sensitive_goal(text: str) -> bool:
    lower = f" {text.lower()} "
    return any(kw in lower for kw in SENSITIVE_GOAL_KEYWORDS)


def _is_multi_step_command(text: str) -> bool:
    lower = text.lower()
    return any(sep in lower for sep in (" and ", " then ", " after that ", " saying ", " with text "))


def _looks_gibberish_or_unrecognized(norm_text: str) -> bool:
    tokens = re.findall(r"[a-zA-Z0-9]+", norm_text.lower())
    # If normalized text still contains non-Latin scripts without any recognized action verb/noun,
    # it may be an unmapped regional phrase or ambiguous command.
    has_non_ascii = any(ord(ch) > 127 for ch in norm_text)
    if has_non_ascii and len(tokens) == 0:
        return True
    if not tokens:
        return True
    if len(tokens) == 1 and tokens[0] not in APP_ALIAS_INDEX and tokens[0] not in {
        "home", "back", "settings", "battery", "screenshot", "flashlight",
        "mute", "play", "pause", "recent", "notifications", "status",
    }:
        return True
    return False


_UNSAFE_PATTERNS = (
    r"\bfactory\s+reset\b",
    r"\bwipe\s+(?:all\s+)?data\b",
    r"\bformat\s+(?:phone|device|sdcard)\b",
    r"\brm\s+-rf\b",
    r"\badb\s+shell\b",
    r"\bsu\s+-c\b",
)


def extract_intent(
    request_id: str,
    detection: LanguageDetectionResult,
    norm: NormalizationResult,
    contacts_lookup=None,
) -> CommandIntent:
    """Extract and validate a language-independent CommandIntent."""
    raw_text = norm.original_text
    clean = norm.normalized_text.strip()
    lower = clean.lower()
    lang_details = detection.to_dict()

    def _build(
        intent: str,
        entities: dict | None = None,
        confidence: float = 0.9,
        route: str = "FAST_PATH",
        requires_confirmation: bool = False,
        confirmation_prompt: str | None = None,
        clarification_prompt: str | None = None,
    ) -> CommandIntent:
        obj = CommandIntent(
            request_id=request_id,
            original_text=raw_text,
            detected_language=detection.primary_language,
            normalized_text=clean,
            intent=intent,
            entities=entities or {},
            confidence=confidence,
            execution_route=route,
            requires_confirmation=requires_confirmation,
            confirmation_prompt=confirmation_prompt,
            clarification_prompt=clarification_prompt,
            language_details=lang_details,
        )
        return obj.validate()

    # 0. Empty input
    if not clean:
        return _build(
            "CLARIFY",
            confidence=0.0,
            route="CLARIFY",
            clarification_prompt="Command was empty. Please enter a command.",
        )

    # 1. Explicit unsupported/dangerous requests
    if any(re.search(pat, lower) for pat in _UNSAFE_PATTERNS):
        return _build(
            "UNSUPPORTED",
            entities={"reason": "Destructive or raw shell commands are blocked."},
            confidence=0.95,
            route="UNSUPPORTED",
            clarification_prompt="That system/shell operation is blocked for device safety.",
        )

    # 2. Multi-step / complex command check BEFORE single-step fast paths
    #    Exception: direct single-intent "send whatsapp to X saying Y" or "whatsapp <contact> <msg>"
    _NON_CONTACT_VERBS = {
        "open", "close", "launch", "start", "run", "kholo", "band", "please",
        "karo", "pannu", "cheyyi", "madu", "settings", "app", "status", "check",
    }
    wa_direct = re.match(
        r"^(?:send\s+)?whatsapp\s+(?:message\s+)?(?:to\s+)?(?P<target>[a-zA-Z0-9\s\+]+?)\s+(?:saying|message|with\s+text)\s+(?P<msg>.+)$",
        clean,
        re.IGNORECASE,
    )
    if not wa_direct:
        shorthand_m = re.match(r"^whatsapp\s+(?P<target>[a-zA-Z0-9\+]+)\s+(?P<msg>.+)$", clean, re.IGNORECASE)
        if shorthand_m and shorthand_m.group("target").strip().lower() not in _NON_CONTACT_VERBS:
            wa_direct = shorthand_m

    if wa_direct and " and " not in lower:
        target = wa_direct.group("target").strip()
        msg_text = wa_direct.group("msg").strip()
        resolved = contacts_lookup(target) if contacts_lookup else None
        display_target = resolved["name"] if resolved else target
        entities = {
            "target": target,
            "contact_name": display_target,
            "phone": resolved.get("phone", "") if resolved else "",
            "message": msg_text,
        }
        return _build(
            "SEND_WHATSAPP",
            entities=entities,
            confidence=0.92,
            route="FAST_PATH",
            requires_confirmation=True,
            confirmation_prompt=f"Confirm sending WhatsApp message to {display_target}: \"{msg_text}\"?",
        )

    # 3. Deterministic System Navigation & Hardware Intents (supports flexible word order)
    if re.match(r"^(?:please\s+)?(?:go\s+(?:to\s+)?(?:the\s+)?home(?:\s+screen)?|home(?:\s+screen)?(?:\s+go)?)$", lower):
        return _build("GO_HOME", confidence=0.98)

    if re.match(r"^(?:please\s+)?(?:go\s+(?:to\s+)?back|navigate\s+back|back(?:\s+go)?)$", lower):
        return _build("GO_BACK", confidence=0.98)

    if re.match(r"^(?:please\s+)?(?:(?:open|launch|start|go\s+(?:to\s+)?|show)\s+)?(?:the\s+)?(?:device\s+|phone\s+)?settings$", lower):
        return _build("OPEN_SETTINGS", entities={"app_key": "settings", "app_name": "Settings"}, confidence=0.98)

    if re.match(r"^(?:please\s+)?(?:(?:take|capture|grab|click)\s+)?(?:a\s+)?screenshot$", lower):
        return _build("TAKE_SCREENSHOT", confidence=0.97)

    if re.match(
        r"^(?:please\s+)?(?:(?:turn|switch)\s+on\s+(?:the\s+)?(?:flashlight|torch(?:light)?)|"
        r"(?:turn|switch)\s+(?:the\s+)?(?:flashlight|torch(?:light)?)\s+on|"
        r"(?:flashlight|torch(?:light)?)\s+on|"
        r"open\s+(?:the\s+)?(?:flashlight|torch(?:light)?)|"
        r"(?:flashlight|torch(?:light)?))$",
        lower,
    ):
        return _build("TURN_ON_FLASHLIGHT", confidence=0.96)

    if re.match(
        r"^(?:please\s+)?(?:(?:turn|switch)\s+off\s+(?:the\s+)?(?:flashlight|torch(?:light)?)|"
        r"(?:turn|switch)\s+(?:the\s+)?(?:flashlight|torch(?:light)?)\s+off|"
        r"(?:flashlight|torch(?:light)?)\s+off|"
        r"close\s+(?:the\s+)?(?:flashlight|torch(?:light)?))$",
        lower,
    ):
        return _build("TURN_OFF_FLASHLIGHT", confidence=0.96)

    if not _is_multi_step_command(clean):
        if re.search(r"\b(?:increase|raise|up)\b.*\bvolume\b|\bvolume\b.*\b(?:increase|raise|up)\b|\blouder\b", lower):
            return _build("INCREASE_VOLUME", confidence=0.95)

        if re.search(r"\b(?:decrease|lower|reduce|down)\b.*\bvolume\b|\bvolume\b.*\b(?:decrease|lower|reduce|down)\b|\bquieter\b", lower):
            return _build("DECREASE_VOLUME", confidence=0.95)

        set_vol_m = re.search(r"\bset\s+volume(?:\s+to)?\s+(?P<lvl>\d{1,2})\b|\bvolume\s+(?:to\s+)?(?P<lvl2>\d{1,2})\b", lower)
        if set_vol_m:
            raw_lvl = int(set_vol_m.group("lvl") or set_vol_m.group("lvl2"))
            clamped = max(0, min(15, raw_lvl))
            return _build("SET_VOLUME", entities={"level": clamped}, confidence=0.94)

    if any(k in lower for k in ("battery", "device status", "phone status", "check status")) and not _is_multi_step_command(clean):
        return _build("GET_DEVICE_STATUS", confidence=0.94)

    if lower in {"recent", "recent apps", "open recent apps"}:
        return _build("RECENT_APPS", confidence=0.95)
    if lower in {"open notifications", "notifications", "show notifications"}:
        return _build("OPEN_NOTIFICATIONS", confidence=0.95)
    if lower in {"quick settings", "open quick settings"}:
        return _build("QUICK_SETTINGS", confidence=0.95)
    if lower in {"mute", "mute audio"}:
        return _build("MEDIA_MUTE", confidence=0.93)
    if lower in {"play", "pause", "play pause"}:
        return _build("MEDIA_PLAY_PAUSE", confidence=0.9)
    if lower == "scroll down":
        return _build("SCROLL_DOWN", confidence=0.95)
    if lower == "scroll up":
        return _build("SCROLL_UP", confidence=0.95)

    # 4. Call contact
    call_m = re.match(r"^(?:call|dial|make\s+a\s+call\s+to)\s+(?P<target>.+)$", clean, re.IGNORECASE)
    if call_m and not _is_multi_step_command(clean):
        target = call_m.group("target").strip()
        resolved = contacts_lookup(target) if contacts_lookup else None
        display_target = resolved["name"] if resolved else target
        return _build(
            "CALL_CONTACT",
            entities={
                "target": target,
                "contact_name": display_target,
                "phone": resolved.get("phone", "") if resolved else "",
            },
            confidence=0.92,
            route="FAST_PATH",
            requires_confirmation=True,
            confirmation_prompt=f"Confirm placing phone call to {display_target}?",
        )

    # 5. Play Store / YouTube / Amazon / Flipkart / Type
    play_m = re.search(
        r"(?:open\s+)?play\s*store\s+(?:and\s+)?(?:download|install|search\s+for|search|get)\s+(?P<app1>.+)",
        clean,
        re.IGNORECASE,
    ) or re.search(
        r"(?:download|install|get)\s+(?P<app2>.+?)\s+(?:from|on|in)\s+(?:the\s+)?play\s*store",
        clean,
        re.IGNORECASE,
    )
    if play_m:
        q = (play_m.groupdict().get("app1") or play_m.groupdict().get("app2") or "").strip()
        if q:
            return _build("SEARCH_PLAY_STORE", entities={"query": q}, confidence=0.92)

    yt_m = re.match(r"^(?:search\s+youtube\s+for|search\s+for\s+(?P<q1>.+?)\s+on\s+youtube)$", clean, re.IGNORECASE)
    if yt_m:
        q = (yt_m.groupdict().get("q1") or re.sub(r"^search\s+youtube\s+for\s+", "", clean, flags=re.I)).strip()
        if q:
            return _build("SEARCH_YOUTUBE", entities={"query": q}, confidence=0.92)
    if lower.startswith("search youtube for "):
        q = clean[len("search youtube for "):].strip()
        if q:
            return _build("SEARCH_YOUTUBE", entities={"query": q}, confidence=0.92)

    amz_m = re.match(r"^(?:search\s+amazon\s+for|amazon\s+search)\s+(?P<q>.+)$", clean, re.IGNORECASE)
    if amz_m:
        return _build("SEARCH_AMAZON", entities={"query": amz_m.group("q").strip()}, confidence=0.92)

    fk_m = re.match(r"^(?:search\s+flipkart\s+for|flipkart\s+search)\s+(?P<q>.+)$", clean, re.IGNORECASE)
    if fk_m:
        return _build("SEARCH_FLIPKART", entities={"query": fk_m.group("q").strip()}, confidence=0.92)

    type_m = re.match(r"^(?:type|enter\s+text)\s+(?P<txt>.+)$", clean, re.IGNORECASE)
    if type_m:
        return _build("TYPE_TEXT", entities={"text": type_m.group("txt").strip()}, confidence=0.93)

    # 6. Open App / Close App (single-step only!)
    if not _is_multi_step_command(clean):
        open_m = re.match(r"^(?:open|launch|start|run|turn\s+on)\s+(?P<app>.+)$", clean, re.IGNORECASE)
        if open_m:
            raw_app = open_m.group("app").strip()
            app_key, app_name, score = resolve_app_from_registry(raw_app)
            if app_key == "settings":
                return _build("OPEN_SETTINGS", entities={"app_key": "settings", "app_name": "Settings"}, confidence=0.97)
            if app_key:
                return _build(
                    "OPEN_APP",
                    entities={"app_key": app_key, "app_name": app_name},
                    confidence=round(0.95 * score, 3),
                )
            # Unknown app in "open X" -> don't guess wrong app; clarify!
            return _build(
                "CLARIFY",
                entities={"requested_app": raw_app},
                confidence=0.35,
                route="CLARIFY",
                clarification_prompt=f"Application '{raw_app}' was not recognized in the app registry. Please specify a supported app name or describe a full task.",
            )

        close_m = re.match(r"^(?:close|force\s+stop|exit|turn\s+off)\s+(?P<app>.+)$", clean, re.IGNORECASE)
        if close_m:
            raw_app = close_m.group("app").strip()
            app_key, app_name, score = resolve_app_from_registry(raw_app)
            if app_key and APP_REGISTRY[app_key].get("package"):
                return _build(
                    "CLOSE_APP",
                    entities={"app_key": app_key, "app_name": app_name},
                    confidence=round(0.92 * score, 3),
                    requires_confirmation=("CLOSE_APP" in SENSITIVE_INTENTS),
                    confirmation_prompt=f"Confirm closing {app_name}?",
                )
            return _build(
                "CLARIFY",
                entities={"requested_app": raw_app},
                confidence=0.35,
                route="CLARIFY",
                clarification_prompt=f"Cannot safely close '{raw_app}' (not a registered package).",
            )

        # Bare app name (e.g., "whatsapp")
        app_key, app_name, score = resolve_app_from_registry(clean)
        if app_key and score == 1.0:
            return _build("OPEN_APP", entities={"app_key": app_key, "app_name": app_name}, confidence=0.92)

    # 7. Ambiguous / short / untranslated input check before routing to Artemis
    if _looks_gibberish_or_unrecognized(clean):
        loc_clarify = format_acknowledgement("not_understood", lang=detection.primary_language)
        return _build(
            "CLARIFY",
            confidence=0.25,
            route="CLARIFY",
            clarification_prompt=loc_clarify,
        )

    # 8. Prevent unactionable / ambiguous multi-word phrases from unnecessarily spawning Artemis
    _ACTIONABLE_UI_TOKENS = {
        "open", "close", "launch", "select", "click", "tap", "scroll", "swipe", "send",
        "search", "find", "play", "book", "order", "download", "install", "check", "enable",
        "disable", "toggle", "change", "set", "type", "write", "copy", "share", "delete",
        "and", "then", "gallery", "photo", "chrome", "youtube", "whatsapp", "settings",
    }
    lower_tokens = set(re.findall(r"[a-zA-Z0-9]+", lower))
    word_count = len(clean.split())
    if (word_count < 3 and not _is_multi_step_command(clean)) or not (lower_tokens & _ACTIONABLE_UI_TOKENS):
        loc_clarify = format_acknowledgement("not_understood", lang=detection.primary_language)
        return _build(
            "CLARIFY",
            confidence=0.35,
            route="CLARIFY",
            clarification_prompt=loc_clarify,
        )

    sensitive = _contains_sensitive_goal(clean)
    return _build(
        "COMPLEX_TASK",
        entities={"goal": clean},
        confidence=0.82,
        route="ARTEMIS",
        requires_confirmation=sensitive,
        confirmation_prompt=f"This multi-step task may perform a sensitive action: \"{raw_text}\". Proceed?" if sensitive else None,
    )

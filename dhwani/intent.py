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
    "SEARCH_MAPS_NEARBY",
    "SEARCH_MAPS_PLACE",
    "START_MAPS_NAVIGATION",
    "SELECT_MAPS_CANDIDATE",
    "MAPS_CHANGE_MODE",
    "MAPS_NAVIGATION_CONTROL",
    "LOOKUP_CONTACT",
    "ADD_CONTACT",
    "CALL_HISTORY_REDIAL",
    "CALL_ANSWER_REJECT",
    "READ_WHATSAPP_MESSAGES",
    "SHARE_FILE_WHATSAPP",
    "YOUTUBE_CONTROL",
    "FIND_AND_OPEN_FILE",
    "TRAVEL_ASSISTANCE",
    "CHECK_APP_INSTALLED",
    "CONTROL_BLUETOOTH",
    "OPEN_WIFI_SETTINGS",
    "SET_BRIGHTNESS",
    "SET_ALARM",
    "CAMERA_CAPTURE",
    "REPEAT_LAST_RESPONSE",
    "READ_SCREEN",
    "PERMISSION_ACTION",
    "TAP_CONTROL",
    "GRANT_APP_PERMISSIONS",
    "CLEAR_BACKGROUND_APPS",
    "READ_NOTIFICATIONS",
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
            has_dynamic = bool(
                self.entities.get("dynamic_lookup")
                and (
                    self.entities.get("package_name")
                    or self.entities.get("app_name")
                    or self.entities.get("raw_app")
                )
            )
            if not has_dynamic and (not app_key or app_key not in APP_REGISTRY):
                raise IntentValidationError(f"{self.intent} requires a valid app_name, package_name, or app_key.")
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
    app_resolver=None,
    device_serial: str | None = None,
    inventory_catalog: list[dict] | None = None,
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
        r"^(?:send\s+)?whatsapp\s+(?:message\s+)?(?:to\s+)?(?P<target>[a-zA-Z\u0900-\u0D7F0-9_\s\+]+?)\s+(?:saying|message|with\s+text)\s+(?P<msg>.+)$",
        clean,
        re.IGNORECASE,
    )
    if not wa_direct:
        shorthand_m = re.match(r"^whatsapp\s+(?P<target>[a-zA-Z\u0900-\u0D7F0-9_\+]+)\s+(?P<msg>.+)$", clean, re.IGNORECASE)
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

    # 3a. Close / Clear All Background or Recent Apps
    if re.search(
        r"(?:(?:close|clear|remove|kill)\s+(?:all\s+)?(?:background|recent)?\s*apps|"
        r"(?:all\s+)?(?:background\s*)?apps?\s*(?:anni|all)?\s*(?:close|clear|remove|kill)|"
        r"apps?\s*(?:anni|అన్నీ)\s*(?:close|clear|remove|kill|క్లోజ్|క్లియర్)|"
        r"బ్యాక్‌?గ్రౌండ్\s*యాప్స్?\s*అన్నీ\s*(?:క్లోజ్|క్లియర్|మూసివేయి)|"
        r"सभी\s*बैकग्राउंड\s*ऐप्स\s*बंद\s*करो)",
        raw_text.strip(),
        re.IGNORECASE,
    ):
        return _build("CLEAR_BACKGROUND_APPS", confidence=0.94)

    # 3b. Read Recent Notifications (with OTP safety redaction downstream)
    if re.search(
        r"(?:(?:read|check|show|tell|what(?:'s| are)?(?:\s+my)?)\s+(?:(?:new|recent|latest|my|the|all)\s+)*notifications?|"
        r"notifications?\s*(?:chaduvu|chadu|cheppu|padho|batao|emochayo|check\s+chey)|"
        r"నోటిఫికేషన్(?:స్|లు)?\s*(?:చదువు|చెప్పు|ఏమొచ్చాయి|చూడు)|"
        r"नोटिफिकेशन(?:्स)?\s*(?:पढ़ो|बताओ|सुनाओ|दिखाओ))",
        raw_text.strip(),
        re.IGNORECASE,
    ):
        return _build("READ_NOTIFICATIONS", confidence=0.94)

    # 3b. Voice-first Accessibility: Read Screen, Live Permission Dialogs, Runtime Permission Grant, and Tap Any Control
    if re.search(
        r"^(?:please\s+)?(?:read\s+(?:the\s+|my\s+)?screen|what(?:'s|\s+is)\s+on\s+(?:the\s+|my\s+)?screen|"
        r"describe\s+(?:the\s+|my\s+)?screen|screen\s+(?:read|lo\s+em\s+undi|lo\s+enti)|"
        r"నా\s*స్క్రీన్\s*లో\s*ఏముంది|స్క్రీన్\s*చదువు|स्क्रीन\s*पढ़ो|स्क्रीन\s*पर\s*क्या\s*है|என்\s*திரையில்\s*என்ன\s*இருக்கு)[?.!]*$",
        raw_text.strip(),
        re.IGNORECASE,
    ):
        return _build("READ_SCREEN", entities={"lang": detection.primary_language}, confidence=0.95)

    _perm_m = re.match(
        r"^(?:please\s+)?(?P<pchoice>"
        r"allow\s+while\s+using(?:\s+the)?\s+app|while\s+using(?:\s+the)?\s+app|"
        r"allow\s+all\s+the\s+time|always\s+allow|"
        r"allow\s+only\s+this\s+time|only\s+this\s+time|allow\s+once|"
        r"don'?t\s+allow|do\s+not\s+allow|deny(?:\s+permission)?|"
        r"allow(?:\s+permission|\s+it)?|grant\s+permission|"
        r"అనుమతి\s*ఇవ్వు|అలౌ\s*చేయి|అలౌ\s*చెయ్యి|ఈసారి\s*మాత్రమే|వద్దు\s*అలౌ\s*చేయకు|"
        r"अनुमति\s*दो|अलाऊ\s*करो|केवल\s*इस\s*बार|अस्वीकार\s*करो"
        r")[?.!]*$",
        raw_text.strip(),
        re.IGNORECASE,
    )
    if _perm_m:
        choice_raw = _perm_m.group("pchoice").strip().lower()
        if any(k in choice_raw for k in ("don't allow", "dont allow", "do not allow", "deny", "వద్దు", "अस्वीकार")):
            perm_action = "deny"
        elif any(k in choice_raw for k in ("only this time", "once", "ఈసారి మాత్రమే", "केवल इस बार")):
            perm_action = "only_this_time"
        elif any(k in choice_raw for k in ("all the time", "always")):
            perm_action = "allow_always"
        elif any(k in choice_raw for k in ("while using",)):
            perm_action = "while_using"
        else:
            perm_action = "allow"
        return _build("PERMISSION_ACTION", entities={"choice": perm_action, "raw_choice": choice_raw}, confidence=0.95)

    _grant_m = (
        re.match(r"^(?:grant|allow|give)\s+(?:all\s+)?permissions?\s+(?:for|to)\s+(?P<app>.+?)[?.!]*$", clean, re.IGNORECASE)
        or re.match(r"^(?P<app2>.+?)\s+permissions?\s+(?:allow|grant)(?:\s+cheyyi|\s+karo)?[?.!]*$", clean, re.IGNORECASE)
    )
    if _grant_m:
        app_q = (_grant_m.groupdict().get("app") or _grant_m.groupdict().get("app2") or "").strip()
        if app_q:
            return _build("GRANT_APP_PERMISSIONS", entities={"app_query": app_q}, confidence=0.92)

    _tap_m = re.match(
        r"^(?:please\s+)?(?:tap|click|press|select)\s+(?:on\s+)?(?:the\s+)?(?P<target>.+?)(?:\s+button)?[?.!]*$",
        clean,
        re.IGNORECASE,
    )
    if _tap_m and not _is_multi_step_command(clean):
        tgt = _tap_m.group("target").strip()
        if tgt and tgt.lower() not in {"here", "there"}:
            return _build("TAP_CONTROL", entities={"target": tgt}, confidence=0.90)

    if lower in {"continue", "next", "skip", "skip ad", "got it", "accept", "dismiss", "close popup"}:
        return _build("TAP_CONTROL", entities={"target": lower}, confidence=0.90)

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

    # Helper: resolve cached dynamic app inventory without blocking on ADB
    inv_cat = inventory_catalog
    if inv_cat is None and app_resolver is not None and device_serial:
        try:
            inv_obj = getattr(getattr(app_resolver, "inventory", None), "_inventories", {}).get(device_serial)
            if inv_obj is not None:
                inv_cat = [
                    {"display_name": r.display_name, "package_name": r.package_name, "aliases": r.aliases}
                    for r in inv_obj.packages.values()
                    if r.launchable and r.enabled
                ]
        except Exception:
            inv_cat = None

    # 5a. Holistic Semantic Request Understanding BEFORE Maps/Daily keyword rules!
    from dhwani.semantic_understanding import understand_request
    sem = understand_request(
        raw_text,
        normalized_text=clean,
        inventory_catalog=inv_cat,
        resp_lang=detection.primary_language,
    )
    if sem.requires_clarification and sem.suggested_intent in {None, "CLARIFY"}:
        return _build(
            "CLARIFY",
            entities={"request_understanding": sem.to_dict()},
            confidence=sem.confidence,
            route="CLARIFY",
            clarification_prompt=sem.clarification_question or "Please clarify your request.",
        )

    if sem.suggested_intent == "TRAVEL_ASSISTANCE" and sem.confidence >= 0.85:
        orig_ent = (sem.entities.get("origin") or {}).get("spoken_name") if isinstance(sem.entities.get("origin"), dict) else sem.entities.get("origin")
        dest_ent = (sem.entities.get("destination") or {}).get("spoken_name") if isinstance(sem.entities.get("destination"), dict) else sem.entities.get("destination")
        return _build(
            "TRAVEL_ASSISTANCE",
            entities={
                "travel_kind": "bus" if sem.domain == "bus" else "train",
                "user_goal": sem.user_goal,
                "target_application": sem.target_application,
                "target_package": sem.target_package,
                "origin": orig_ent or "",
                "destination": dest_ent or "",
                "pnr": sem.entities.get("pnr") or "",
                "train_number": sem.entities.get("train_number") or "",
                "sub_tasks": sem.sub_tasks,
                "missing_information": sem.missing_information,
                "clarification_question": sem.clarification_question,
                "request_understanding": sem.to_dict(),
            },
            confidence=sem.confidence,
            route="FAST_PATH",
        )

    if sem.suggested_intent == "YOUTUBE_CONTROL" and sem.confidence >= 0.85:
        return _build(
            "YOUTUBE_CONTROL",
            entities={
                "action": "play_search",
                "query": sem.entities.get("query", ""),
                "autoplay": bool(sem.entities.get("autoplay", True)),
                "sub_tasks": sem.sub_tasks,
                "request_understanding": sem.to_dict(),
            },
            confidence=sem.confidence,
            route="FAST_PATH",
        )

    if sem.suggested_intent in {"SEARCH_FLIPKART", "SEARCH_AMAZON"} and sem.confidence >= 0.85:
        return _build(
            sem.suggested_intent,
            entities={
                "query": sem.entities.get("query", ""),
                "site": sem.entities.get("site", ""),
                "sub_tasks": sem.sub_tasks,
                "request_understanding": sem.to_dict(),
            },
            confidence=sem.confidence,
            route="FAST_PATH",
        )

    if sem.suggested_intent in {"FIND_AND_OPEN_FILE", "SHARE_FILE_WHATSAPP"} and sem.confidence >= 0.85:
        ent_f = dict(sem.entities)
        ent_f["request_understanding"] = sem.to_dict()
        return _build(
            sem.suggested_intent,
            entities=ent_f,
            confidence=sem.confidence,
            route="FAST_PATH",
            requires_confirmation=sem.requires_confirmation,
            confirmation_prompt=sem.confirmation_prompt,
        )

    if sem.suggested_intent == "SEARCH_MAPS_NEARBY" and sem.confidence >= 0.85:
        dest_m = str(sem.entities.get("destination_query") or "railway station")
        return _build(
            "SEARCH_MAPS_NEARBY",
            entities={
                "request_kind": "nearby_category",
                "destination_query": dest_m,
                "search_query": f"{dest_m} near me",
                "category": dest_m,
                "nearby": True,
                "travel_mode": "driving",
                "target": dest_m,
                "request_understanding": sem.to_dict(),
            },
            confidence=sem.confidence,
            route="FAST_PATH",
        )

    if sem.suggested_intent == "OPEN_APP" and sem.target_application and sem.confidence >= 0.85:
        app_nm = sem.target_application
        app_pkg = sem.target_package
        ent_app = {
            "app_key": app_nm.lower(),
            "app_name": app_nm,
            "raw_app": app_nm,
            "dynamic_lookup": True,
            "request_understanding": sem.to_dict(),
        }
        if app_pkg:
            ent_app["package_name"] = app_pkg
        elif app_resolver is not None and device_serial:
            dyn_app = app_resolver.resolve(app_nm, device_serial, require_launchable=True)
            if dyn_app.status == "resolved":
                ent_app["app_name"] = dyn_app.display_name or app_nm
                ent_app["package_name"] = dyn_app.package_name
                ent_app["launcher_activity"] = dyn_app.launcher_activity
        return _build("OPEN_APP", entities=ent_app, confidence=sem.confidence, route="FAST_PATH")

    # 5b. API-Free Google Maps Location, Nearby Search & Navigation Intents
    from dhwani.maps_navigation import parse_location_request
    loc_req = parse_location_request(raw_text, normalized_text=clean, inventory_catalog=inv_cat)
    if loc_req.matched:
        maps_entities = {
            "request_kind": loc_req.request_kind,
            "destination_query": loc_req.destination_query,
            "search_query": loc_req.search_query,
            "category": loc_req.category,
            "category_te": loc_req.category_te,
            "nearby": loc_req.nearby,
            "travel_mode": loc_req.travel_mode,
            "travel_mode_explicit": loc_req.travel_mode_explicit,
            "open_now_filter": loc_req.open_now_filter,
            "candidate_index": loc_req.candidate_index,
            "control_action": loc_req.control_action,
            "target": loc_req.destination_query or loc_req.search_query,
        }
        return _build(loc_req.intent_name, entities=maps_entities, confidence=loc_req.confidence, route="FAST_PATH")

    # 5c. Daily-Life Real-World Essentials Intents (Modules A-I)
    from dhwani.daily_workflows import parse_daily_life_intent
    dl = parse_daily_life_intent(raw_text, clean)
    if dl is not None:
        ent_dl = dict(dl.get("entities") or {})
        if dl["intent"] == "CALL_CONTACT" and contacts_lookup and ent_dl.get("target"):
            resolved = contacts_lookup(ent_dl["target"])
            if resolved:
                ent_dl["contact_name"] = resolved["name"]
                ent_dl["phone"] = resolved.get("phone", "")
        if dl["intent"] == "SEND_WHATSAPP" and contacts_lookup and ent_dl.get("target"):
            resolved = contacts_lookup(ent_dl["target"])
            if resolved:
                ent_dl["contact_name"] = resolved["name"]
                ent_dl["phone"] = resolved.get("phone", "")
        return _build(
            dl["intent"],
            entities=ent_dl,
            confidence=float(dl.get("confidence", 0.9)),
            route="FAST_PATH",
            requires_confirmation=bool(dl.get("requires_confirmation", False)),
            confirmation_prompt=dl.get("confirmation_prompt"),
        )

    # 6. Open App / Close App (single-step only, dynamic device-inventory-first!)
    if not _is_multi_step_command(clean):
        def _try_resolve_app(query_str: str, require_launchable: bool = True):
            app_key, app_name, score = resolve_app_from_registry(query_str)
            if app_resolver is not None and device_serial:
                dyn = app_resolver.resolve(query_str, device_serial, require_launchable=require_launchable)
                total_inv = int((dyn.diagnostics or {}).get("total_packages", 0))
                if dyn.status == "resolved":
                    ent = {
                        "app_key": app_key or dyn.display_name or dyn.package_name,
                        "app_name": dyn.display_name or query_str,
                        "package_name": dyn.package_name,
                        "launcher_activity": dyn.launcher_activity,
                        "raw_app": query_str,
                        "dynamic_lookup": True,
                        "match_type": dyn.match_type,
                    }
                    return "ok", ent, dyn.confidence, None
                if dyn.status == "ambiguous":
                    ent = {
                        "app_key": app_key or query_str,
                        "app_name": query_str,
                        "raw_app": query_str,
                        "dynamic_lookup": True,
                        "candidates": dyn.candidates,
                    }
                    return "ambiguous", ent, dyn.confidence, dyn.message
                if dyn.status in {"disabled", "not_launchable", "unavailable_to_user"}:
                    return "blocked", {"requested_app": query_str, "resolution": dyn.to_dict()}, dyn.confidence, dyn.message
                if total_inv > 0 and dyn.status == "not_found":
                    # Device inventory succeeded and app is genuinely absent (except OS intents like camera/clock)
                    if app_key and "intent" in APP_REGISTRY.get(app_key, {}):
                        return "ok", {"app_key": app_key, "app_name": app_name}, 0.95, None
                    return "not_found", {"requested_app": query_str, "resolution": dyn.to_dict()}, 0.25, dyn.message
            if app_key:
                return "ok", {"app_key": app_key, "app_name": app_name}, round(0.95 * score, 3), None
            # Direct Android package ID without resolver
            if re.match(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+$", query_str.strip()):
                pkg_id = query_str.strip()
                return "ok", {"app_name": pkg_id, "package_name": pkg_id, "raw_app": pkg_id, "dynamic_lookup": True}, 0.90, None
            return "not_found", {"requested_app": query_str}, 0.35, None

        open_m = re.match(r"^(?:open|launch|start|run|turn\s+on)\s+(?P<app>.+)$", clean, re.IGNORECASE)
        if open_m:
            raw_app = open_m.group("app").strip()
            status, ent, conf, reason = _try_resolve_app(raw_app, require_launchable=True)
            if status in {"ok", "ambiguous"}:
                if ent.get("app_key") == "settings" and not ent.get("dynamic_lookup"):
                    return _build("OPEN_SETTINGS", entities={"app_key": "settings", "app_name": "Settings"}, confidence=0.97)
                return _build("OPEN_APP", entities=ent, confidence=conf)
            return _build(
                "CLARIFY",
                entities=ent,
                confidence=conf,
                route="CLARIFY",
                clarification_prompt=reason or f"Application '{raw_app}' could not be located on the connected device inventory.",
            )

        close_m = re.match(r"^(?:close|force\s+stop|exit|turn\s+off)\s+(?P<app>.+)$", clean, re.IGNORECASE)
        if close_m:
            raw_app = close_m.group("app").strip()
            status, ent, conf, reason = _try_resolve_app(raw_app, require_launchable=False)
            if status == "ok":
                disp = ent.get("app_name") or raw_app
                return _build(
                    "CLOSE_APP",
                    entities=ent,
                    confidence=conf,
                    requires_confirmation=("CLOSE_APP" in SENSITIVE_INTENTS),
                    confirmation_prompt=f"Confirm closing {disp}?",
                )
            return _build(
                "CLARIFY",
                entities=ent,
                confidence=conf,
                route="CLARIFY",
                clarification_prompt=reason or f"Cannot safely close '{raw_app}' (not found in device inventory).",
            )

        # Bare app name (e.g., "whatsapp", "canva", "notion")
        status, ent, conf, _ = _try_resolve_app(clean, require_launchable=True)
        if status in {"ok", "ambiguous"} and conf >= 0.90:
            return _build("OPEN_APP", entities=ent, confidence=conf)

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
        "open", "close", "launch", "select", "click", "tap", "press", "long", "clear",
        "scroll", "swipe", "send", "search", "find", "play", "book", "order", "download",
        "install", "check", "enable", "disable", "toggle", "change", "set", "type",
        "write", "enter", "copy", "share", "delete", "remove", "read", "describe",
        "summarize", "list", "show", "options", "screen", "buttons", "menu", "next",
        "previous", "back", "allow", "accept", "dismiss", "cancel", "update", "refresh",
        "edit", "sort", "filter", "add", "and", "then", "gallery", "photo", "chrome",
        "youtube", "whatsapp", "settings", "notifications",
    }
    lower_tokens = set(re.findall(r"[a-zA-Z0-9]+", lower))
    word_count = len(clean.split())
    has_actionable = bool(lower_tokens & _ACTIONABLE_UI_TOKENS)
    if not has_actionable or (word_count < 2 and not _is_multi_step_command(clean)):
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

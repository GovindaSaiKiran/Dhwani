"""Centralized Conversational Intelligence Engine for Dhwani (Telugu-first NLU & Dialogue Routing)."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import time
from typing import Any
import uuid

from dhwani.dialogue_state import (
    ConversationContext,
    DialogueStateManager,
    PendingTask,
    PendingTaskStatus,
    PreferenceMemoryStore,
)
from dhwani.intent import CommandIntent, extract_intent
from dhwani.language import LanguageDetectionResult, NormalizationResult, detect_language, normalize_command
from dhwani.llm_client import DhwaniLLMClient


DECISION_TYPES = {
    "CHAT",
    "INFORMATION_REQUEST",
    "CLARIFICATION_REQUIRED",
    "ACTION_REQUEST",
    "CONFIRMATION_REQUIRED",
    "CANCELLATION",
    "CONTEXT_UPDATE",
}

_PRONOUN_REF_PATTERNS = re.compile(
    r"\b(?:him|her|them|that\s+person|same\s+person|that\s+app|it)\b|"
    r"(?:అతనికి|ఆమెకి|వాళ్ళకి|వారికి|అదే|దాన్ని|उनको|उन्हें|उसे|उसको)",
    re.IGNORECASE,
)

_GREETING_OR_CHAT_HINT = re.compile(
    r"^(?:hi|hello|hey|namaste|namaskaram|good\s+morning|good\s+evening|how\s+are\s+you|"
    r"who\s+are\s+you|thank\s+you|thanks|"
    r"నమస్తే|నమస్కారం|బాగున్నారా|ఎలా\s+ఉన్నారు|మీరు\s+ఎవరు|ధన్యవాదాలు|థాంక్స్|"
    r"नमस्ते|कैसे\s+हैं|आप\s+कौन\s+हैं|धन्यवाद|शुक्रिया)"
    r"(?:[\s,]+(?:ధ్వని|dhwani|అండీ|గారు|garu|ji|sir))?[\s!?.]*$",
    re.IGNORECASE,
)

_PARTIAL_MSG_PATTERN = re.compile(
    r"(?:send\s+(?:a\s+)?(?:whatsapp\s+)?message\s+to|whatsapp\s+(?:to\s+)?|message\s+to)\s+(?P<target>[A-Za-z\u0C00-\u0C7F\u0900-\u097F0-9_\s]{2,30})$",
    re.IGNORECASE,
)

_TELUGU_PARTIAL_MSG_PATTERN = re.compile(
    r"(?P<target>[A-Za-z\u0C00-\u0C7F0-9_]+?)\s*(?:కి|కు|గారికి|ki|ku)\s*(?:వాట్సాప్\s*|whatsapp\s*(?:lo|లో)?\s*)?(?:మెసేజ్|మ్యాసేజ్|సందేశం|message)\s*(?:పంపాలి|పంపు|పంపించు|పెట్టు|pampali|pampu|pampinchu|pettu)",
    re.IGNORECASE,
)

_COMPLETE_DETERMINISTIC_INTENTS = {
    "OPEN_APP",
    "CLOSE_APP",
    "OPEN_SETTINGS",
    "GO_HOME",
    "GO_BACK",
    "RECENT_APPS",
    "TAKE_SCREENSHOT",
    "TURN_ON_FLASHLIGHT",
    "TURN_OFF_FLASHLIGHT",
    "INCREASE_VOLUME",
    "DECREASE_VOLUME",
    "SET_VOLUME",
    "GET_DEVICE_STATUS",
    "OPEN_NOTIFICATIONS",
    "QUICK_SETTINGS",
    "MEDIA_MUTE",
    "MEDIA_PLAY_PAUSE",
    "SCROLL_UP",
    "SCROLL_DOWN",
    "SEARCH_YOUTUBE",
    "SEARCH_AMAZON",
    "SEARCH_FLIPKART",
    "SEARCH_PLAY_STORE",
    "SEARCH_MAPS_NEARBY",
    "SEARCH_MAPS_PLACE",
    "START_MAPS_NAVIGATION",
    "SELECT_MAPS_CANDIDATE",
    "MAPS_CHANGE_MODE",
    "MAPS_NAVIGATION_CONTROL",
    "LOOKUP_CONTACT",
    "CALL_HISTORY_REDIAL",
    "CALL_ANSWER_REJECT",
    "YOUTUBE_CONTROL",
    "FIND_AND_OPEN_FILE",
    "TRAVEL_ASSISTANCE",
    "CHECK_APP_INSTALLED",
    "CONTROL_BLUETOOTH",
    "OPEN_WIFI_SETTINGS",
    "SET_BRIGHTNESS",
    "SET_ALARM",
    "CAMERA_CAPTURE",
    "READ_SCREEN",
    "PERMISSION_ACTION",
    "TAP_CONTROL",
    "GRANT_APP_PERMISSIONS",
    "CLEAR_BACKGROUND_APPS",
    "READ_NOTIFICATIONS",
}

_CONFIRM_YES_WORDS = {
    "yes", "y", "ok", "okay", "confirm", "proceed", "sure", "go ahead", "do it", "send", "send it", "next",
    "yes proceed", "ok proceed", "okay proceed", "please proceed", "yes please",
    "yes open", "yes open it", "yes send", "yes send it", "yes call",
    "haan", "ha", "ji", "haan ji", "haan karo", "theek hai",
    "avunu", "sare", "sre", "cheyyi", "chey", "pampu", "avunu cheyyi", "sare cheyyi",
    "అవును", "సరే", "ఓకే", "చేయండి", "చేయి", "పంపు", "అవును చేయండి", "సరే చేయండి",
    "पंपु", "हाँ", "ठीक है", "हां", "हाँ कर दो", "हां करो",
}
_CONFIRM_NO_WORDS = {
    "no", "n", "cancel", "stop", "abort", "dont", "don't", "never mind",
    "no cancel", "cancel it", "dont do it", "don't do it", "no thanks", "skip",
    "nahi", "nahi cancel", "mat karo", "vaddu", "oddu", "vaddu cancel", "ledu", "illai", "beda", "nako",
    "వద్దు", "కాదు", "ఆపు", "వద్దు ఆపు", "రద్దు", "రద్దు చేయి",
    "रद्द", "नहीं", "मत करो", "रोको", "नहीं रद्द करो", "नहीं रहने दो",
}

def _match_confirmation_reply(raw_text: str, normalized_text: str) -> str | None:
    """Match natural spoken Yes/No confirmation replies (including multi-word phrases)."""
    for candidate in (raw_text, normalized_text):
        cleaned = re.sub(r"[,!?.।]+", " ", (candidate or "").strip().lower())
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned:
            continue
        if cleaned in _CONFIRM_YES_WORDS:
            return "yes"
        if cleaned in _CONFIRM_NO_WORDS:
            return "no"
        tokens = set(cleaned.split())
        yes_hit = bool(tokens & {"yes", "proceed", "confirm", "avunu", "haan", "అవును", "సరే", "हाँ", "हां"})
        no_hit = bool(tokens & {"no", "cancel", "abort", "stop", "vaddu", "oddu", "nahi", "వద్దు", "కాదు", "ఆపు", "नहीं", "रद्द"})
        if no_hit and not yes_hit:
            return "no"
        if yes_hit and not no_hit:
            return "yes"
    return None


@dataclass
class DialogueDecision:
    """Validated structured output produced by ConversationalEngine before action handoff."""

    decision_type: str  # CHAT | INFORMATION_REQUEST | CLARIFICATION_REQUIRED | ACTION_REQUEST | CONFIRMATION_REQUIRED | CANCELLATION | CONTEXT_UPDATE
    response_text: str
    language: str = "te-IN"
    topic: str = "general"
    intent_name: str | None = None
    action_command: str | None = None
    entities: dict[str, Any] = field(default_factory=dict)
    missing_entities: list[str] = field(default_factory=list)
    clarification_question: str | None = None
    confirmation_prompt: str | None = None
    requires_confirmation: bool = False
    is_fast_path_bypass: bool = False
    llm_used: bool = False
    llm_latency_ms: float = 0.0
    model: str = ""
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_type": self.decision_type,
            "response_text": self.response_text,
            "language": self.language,
            "topic": self.topic,
            "intent_name": self.intent_name,
            "action_command": self.action_command,
            "entities": dict(self.entities),
            "missing_entities": list(self.missing_entities),
            "clarification_question": self.clarification_question,
            "confirmation_prompt": self.confirmation_prompt,
            "requires_confirmation": self.requires_confirmation,
            "is_fast_path_bypass": self.is_fast_path_bypass,
            "llm_used": self.llm_used,
            "llm_latency_ms": round(self.llm_latency_ms, 2),
            "model": self.model,
            "fallback_reason": self.fallback_reason,
        }


def _choose_response_lang(
    detection: LanguageDetectionResult,
    language_hint: str | None,
    prefs: dict[str, Any],
) -> str:
    if language_hint and language_hint.lower() != "auto":
        return language_hint
    if detection.primary_language and detection.primary_language not in {"auto", "unknown"}:
        if detection.primary_language == "en" and detection.mixture_label == "Tenglish":
            return "te-IN"
        if detection.primary_language == "en" and detection.mixture_label == "Hinglish (hi+en)":
            return "hi-IN"
        if detection.primary_language == "en" and detection.mixture_label == "Tanglish (ta+en)":
            return "ta-IN"
        from dhwani.voice_provider import resolve_language
        return resolve_language(detection.primary_language)
    return prefs.get("preferred_language") or "en-IN"


_LANG_NAMES_FOR_PROMPT: dict[str, str] = {
    "en-IN": "natural, warm, concise Indian English (1-3 short sentences). Do NOT reply in Telugu or Hindi unless the user spoke Telugu or Hindi.",
    "te-IN": "natural everyday spoken Telugu (Telugu script, 1-3 short sentences suitable for speech). Avoid stiff textbook words.",
    "hi-IN": "natural everyday spoken Hindi (Devanagari script, 1-3 short sentences suitable for speech).",
    "ta-IN": "natural everyday spoken Tamil (Tamil script, 1-3 short sentences suitable for speech).",
    "kn-IN": "natural everyday spoken Kannada (Kannada script, 1-3 short sentences suitable for speech).",
    "ml-IN": "natural everyday spoken Malayalam (Malayalam script, 1-3 short sentences suitable for speech).",
    "bn-IN": "natural everyday spoken Bengali (Bengali script, 1-3 short sentences suitable for speech).",
    "mr-IN": "natural everyday spoken Marathi (Devanagari script, 1-3 short sentences suitable for speech).",
    "gu-IN": "natural everyday spoken Gujarati (Gujarati script, 1-3 short sentences suitable for speech).",
    "pa-IN": "natural everyday spoken Punjabi (Gurmukhi script, 1-3 short sentences suitable for speech).",
    "or-IN": "natural everyday spoken Odia (Odia script, 1-3 short sentences suitable for speech).",
}

_TRANSLATE_REQ_RE = re.compile(
    r"^(?:please\s+)?(?:translate|how\s+(?:do\s+you|to)\s+say)\s+[\"']?(?P<phrase>.+?)[\"']?\s+(?:to|into|in)\s+(?P<target_lang>[a-zA-Z]+)\s*[?.!]*$",
    re.IGNORECASE,
)


def _sanitize_llm_action_command(action_cmd: str | None, intent_name: str | None, entities: dict[str, Any]) -> str | None:
    """Convert structured pseudocode like 'open_app:com.whatsapp' into clean commands for intent.py."""
    if not action_cmd:
        if intent_name == "OPEN_APP":
            app_val = entities.get("app_name") or entities.get("target") or entities.get("app")
            if app_val:
                return f"open {app_val}"
        return None
    s = action_cmd.strip()
    m_open = re.match(r"^(?:open_app|launch_app)\s*:\s*(.+)$", s, re.IGNORECASE)
    if m_open:
        raw_app = m_open.group(1).strip()
        # Map known package names like com.whatsapp -> whatsapp
        from dhwani.config import APP_REGISTRY
        for key, info in APP_REGISTRY.items():
            if info.get("package", "").lower() == raw_app.lower():
                return f"open {key}"
        cleaned = re.sub(r"^(?:com|in|org)\.(?:android|google\.android\.apps?|sec\.android\.app)\.", "", raw_app, flags=re.IGNORECASE)
        cleaned = cleaned.replace(".", " ").strip()
        return f"open {cleaned}"
    m_call = re.match(r"^(?:call_contact|call|dial)\s*:\s*(.+)$", s, re.IGNORECASE)
    if m_call:
        return f"call {m_call.group(1).strip()}"
    m_wa = re.match(r"^(?:send_whatsapp|whatsapp)\s*:\s*(.+)$", s, re.IGNORECASE)
    if m_wa:
        tgt = entities.get("target") or m_wa.group(1).strip()
        msg = entities.get("message") or ""
        return f"send whatsapp to {tgt} saying {msg}".strip()
    return s


def format_natural_outcome_response(
    status: str,
    raw_message: str,
    lang: str,
    accessibility_mode: str = "standard",
    intent_name: str | None = None,
    entities: dict[str, Any] | None = None,
) -> str:
    """Turn structured execution outcomes into warm, non-robotic Telugu/localized speech."""
    ent = entities or {}
    is_te = (lang or "").startswith("te")
    is_hi = (lang or "").startswith("hi")
    app_label = ent.get("app_name") or ent.get("display_name") or ""
    target = ent.get("contact_name") or ent.get("target") or ""

    if status == "completed":
        if is_te:
            if ent.get("spoken_te"):
                return str(ent["spoken_te"])
            if intent_name == "OPEN_APP" and app_label:
                return f"{app_label} యాప్ ఓపెన్ చేశాను. ఇంకేమైనా సహాయం కావాలా?"
            if intent_name == "OPEN_SETTINGS":
                return "ఫోన్ సెట్టింగ్స్ ఓపెన్ చేశాను."
            if intent_name == "SEND_WHATSAPP" and target:
                return f"{target} గారికి వాట్సాప్ మెసేజ్ పంపాను."
            if intent_name == "CALL_CONTACT" and target:
                return f"{target} గారికి ఫోన్ కాల్ చేస్తున్నాను."
            if intent_name == "GET_DEVICE_STATUS":
                return f"ఇదిగో మీ ఫోన్ వివరాలు: {raw_message}"
            if intent_name == "GO_HOME":
                return "హోమ్ స్క్రీన్ కి వచ్చాను."
            if intent_name == "GO_BACK":
                return "వెనుక స్క్రీన్ కి వచ్చాను."
            return f"మీరు చెప్పిన పని పూర్తయింది: {raw_message}"
        if is_hi:
            if intent_name == "OPEN_APP" and app_label:
                return f"{app_label} खोल दिया है। क्या कुछ और मदद चाहिए?"
            return f"काम पूरा हो गया: {raw_message}"
        if intent_name == "OPEN_APP" and app_label:
            return f"I've opened {app_label}. Let me know what you'd like to do next."
        if intent_name in {
            "SEARCH_MAPS_NEARBY",
            "SEARCH_MAPS_PLACE",
            "START_MAPS_NAVIGATION",
            "SELECT_MAPS_CANDIDATE",
            "MAPS_CHANGE_MODE",
            "MAPS_NAVIGATION_CONTROL",
        } and ent.get("spoken_en"):
            return str(ent["spoken_en"])
        return raw_message

    if status == "partial":
        if is_te:
            return f"కొంత పని పూర్తయింది, కానీ పూర్తి కాలేదు: {raw_message}"
        return f"Part of your request completed, but the rest could not finish: {raw_message}"

    if status == "rejected":
        if is_te:
            return "సరే, మీరు అనుమతి ఇవ్వనందున ఆ పని చేయలేదు. వేరే ఏమైనా కావాలా?"
        return "Okay, I did not perform that action."

    if status == "cancelled":
        if is_te:
            return "సరే అండీ, ఆ పని ఆపేశాను."
        return "Okay, I've cancelled that operation."

    if status == "device_unavailable":
        if is_te:
            return "క్షమించండి, మీ ఫోన్ ఇప్పుడు కనెక్ట్ అయి లేదు. దయచేసి USB లేదా ADB కనెక్షన్ ఒకసారి చూడండి."
        return f"I cannot reach your phone right now: {raw_message}"

    if status == "waiting_for_confirmation":
        if ent.get("spoken_te") and is_te:
            return str(ent["spoken_te"])
        if any(tok in (raw_message or "") for tok in ("1.", "Did you mean", "ఒకటి కంటే ఎక్కువ", "కనిపించాయి")):
            return raw_message
        if is_te and intent_name == "SEND_WHATSAPP" and target:
            msg = ent.get("message", "")
            return f"{target} గారికి \"{msg}\" అని వాట్సాప్ మెసేజ్ పంపాలా? అవును లేదా వద్దు అని చెప్పండి."
        if is_te and intent_name == "CALL_CONTACT" and target:
            return f"{target} గారికి ఇప్పుడు ఫోన్ కాల్ చేయాలా? అవును లేదా వద్దు అని చెప్పండి."
        if is_te and intent_name == "CLOSE_APP" and app_label:
            return f"{app_label} యాప్ ని మూసివేయాలా? అవును లేదా వద్దు అని చెప్పండి."
        return raw_message

    if status == "clarification_needed":
        return raw_message

    if status == "waiting_for_user":
        return raw_message or (
            "భద్రతా కారణాల వల్ల మీ సహాయం అవసరం. దయచేసి ఫోన్ లో పూర్తి చేసి చెప్పండి."
            if is_te
            else "Your help is required on the phone screen before I can continue."
        )

    # Honest failure reporting without blaming the user
    if is_te:
        if ent.get("spoken_te"):
            return str(ent["spoken_te"])
        return f"క్షమించండి, ఆ పని చేయలేకపోయాను: {raw_message}"
    if is_hi:
        return f"माफ़ कीजिए, यह काम पूरा नहीं हो पाया: {raw_message}"
    if ent.get("spoken_en"):
        return str(ent["spoken_en"])
    return f"Sorry, I couldn't complete that: {raw_message}"


class ConversationalEngine:
    """Orchestrates conversational NLU, multi-turn slot filling, Telugu responses, and safe handoff."""

    def __init__(
        self,
        llm_client: DhwaniLLMClient | None = None,
        state_manager: DialogueStateManager | None = None,
        preference_store: PreferenceMemoryStore | None = None,
    ):
        self.llm = llm_client or DhwaniLLMClient()
        self.state = state_manager or DialogueStateManager()
        self.prefs = preference_store or PreferenceMemoryStore()

    def reason(
        self,
        raw_text: str,
        ctx: ConversationContext,
        detection: LanguageDetectionResult,
        norm: NormalizationResult,
        language_hint: str | None = None,
        contacts_lookup=None,
        contact_names: list[str] | None = None,
        installed_apps_sample: list[str] | None = None,
        app_resolver=None,
        device_serial: str | None = None,
        active_pending_confirmation: dict[str, Any] | None = None,
    ) -> DialogueDecision:
        """Analyze turn in conversation context and return a validated DialogueDecision."""
        prefs = self.prefs.get_preferences(ctx.user_id)
        resp_lang = _choose_response_lang(detection, language_hint, prefs)
        clean = norm.normalized_text.strip()
        raw_clean = (raw_text or "").strip()
        low = clean.lower()
        raw_low = raw_clean.lower()

        # 0. Explicit Cancellation check
        if raw_low in _CONFIRM_NO_WORDS and ctx.active_pending_task() is None and not active_pending_confirmation:
            return DialogueDecision(
                decision_type="CANCELLATION",
                response_text="సరే అండీ, ఏం ఫర్వాలేదు. ఇంకేమైనా కావాలా?" if resp_lang.startswith("te") else "Okay, nothing to cancel right now.",
                language=resp_lang,
                topic=ctx.current_topic,
            )

        # 1. Handle active pending confirmation carefully (bound strictly to its question/request_id!)
        if active_pending_confirmation:
            reply_match = _match_confirmation_reply(raw_clean, clean)
            is_yes = reply_match == "yes"
            is_no = reply_match == "no"
            if is_yes:
                return DialogueDecision(
                    decision_type="ACTION_REQUEST",
                    response_text="",
                    language=resp_lang,
                    topic=ctx.current_topic,
                    intent_name="CONFIRM_YES",
                    entities={"answer": "Yes", "pending_request_id": active_pending_confirmation.get("request_id")},
                )
            if is_no:
                return DialogueDecision(
                    decision_type="CANCELLATION",
                    response_text="",
                    language=resp_lang,
                    topic=ctx.current_topic,
                    intent_name="CONFIRM_NO",
                    entities={"answer": "No", "pending_request_id": active_pending_confirmation.get("request_id")},
                )
            ptype = active_pending_confirmation.get("type")
            if ptype in {"select_app", "select_maps_candidate", "select_contact"}:
                cands = active_pending_confirmation.get("candidates") or []
                picked = raw_low.isdigit() and 1 <= int(raw_low) <= len(cands)
                if not picked and ptype == "select_maps_candidate":
                    from dhwani.maps_navigation import parse_location_request
                    pick_req = parse_location_request(raw_clean, normalized_text=clean, has_pending_candidates=True)
                    picked = pick_req.intent_name == "SELECT_MAPS_CANDIDATE"
                if not picked and ptype == "select_contact":
                    picked = raw_low in {"first", "second", "third", "మొదటిది", "రెండోది", "మూడోది"}
                if not picked:
                    for c in cands:
                        lbl = str(c.get("display_name") or c.get("name") or "").lower()
                        if lbl and (raw_low in lbl or any(w in lbl for w in raw_low.split() if len(w) >= 3)):
                            picked = True
                            break
                if picked:
                    intent_pick = (
                        "CONFIRM_SELECT_APP"
                        if ptype == "select_app"
                        else ("SELECT_MAPS_CANDIDATE" if ptype == "select_maps_candidate" else "CONFIRM_SELECT_CONTACT")
                    )
                    return DialogueDecision(
                        decision_type="ACTION_REQUEST",
                        response_text="",
                        language=resp_lang,
                        topic=ctx.current_topic,
                        intent_name=intent_pick,
                        entities={"answer": raw_clean, "pending_request_id": active_pending_confirmation.get("request_id")},
                    )
            # If user says something unrelated instead of confirming -> do NOT auto-confirm!
            # Let topic change / chat proceed safely while mentioning the pending confirmation remains unapproved.

        # 2. Fast check for pure greetings (zero LLM latency unless user wants conversational depth)
        # Wait: even greetings sound warmer through fast localized response OR LLM; keep ultra-crisp if offline or quick!
        has_pronoun_ref = bool(_PRONOUN_REF_PATTERNS.search(raw_clean) or _PRONOUN_REF_PATTERNS.search(clean))
        active_pt = ctx.active_pending_task()

        # Build cached dynamic inventory catalog safely without blocking on ADB
        inv_cat: list[dict[str, Any]] | None = None
        if app_resolver is not None and device_serial:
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

        # 2b. Semantic Understanding Layer for Active Context, Corrections, References & Clarification Slots
        from dhwani.semantic_understanding import understand_request
        pt_dict = active_pt.to_dict() if active_pt is not None else None
        if pt_dict is not None:
            pt_dict["missing_information"] = list(active_pt.missing_entities)
            pt_dict["domain"] = active_pt.collected_entities.get("domain", "general")
            pt_dict["target_application"] = active_pt.collected_entities.get("target_application")

        sem_u = understand_request(
            raw_clean,
            normalized_text=clean,
            inventory_catalog=inv_cat,
            pending_task=pt_dict,
            recent_entities=ctx.recent_entities,
            llm_client=None,
            resp_lang=resp_lang,
        )

        # Handle entity correction on active task ("Palakollu kaadu, Vijayawada")
        if sem_u.user_goal == "entity_correction" and active_pt is not None:
            new_v = str(sem_u.entities.get("new_value") or "").strip()
            corr_field = str(sem_u.entities.get("corrected_field") or "destination")
            updated_ent = dict(active_pt.collected_entities)
            updated_ent[corr_field] = {"spoken_name": new_v, "resolved_name": None, "station_code": None}
            if active_pt.missing_entities:
                q_next = (
                    f"సరే, {new_v} కి అప్‌డేట్ చేశాను. " + (active_pt.pending_question or "మిగతా వివరాలు చెప్పండి.")
                    if resp_lang.startswith("te")
                    else f"Updated {corr_field} to {new_v}. Please provide the remaining detail."
                )
                return DialogueDecision(
                    decision_type="CLARIFICATION_REQUIRED",
                    response_text=q_next,
                    language=resp_lang,
                    topic=ctx.current_topic,
                    intent_name=active_pt.intent,
                    entities=updated_ent,
                    missing_entities=list(active_pt.missing_entities),
                    clarification_question=q_next,
                    fallback_reason="semantic_entity_correction",
                )
            orig_v = (updated_ent.get("origin") or {}).get("spoken_name") if isinstance(updated_ent.get("origin"), dict) else updated_ent.get("origin")
            cmd_upd = f"search trains from {orig_v} to {new_v}" if orig_v else f"open {new_v}"
            return DialogueDecision(
                decision_type="ACTION_REQUEST",
                response_text="",
                language=resp_lang,
                topic="travel",
                intent_name="TRAVEL_ASSISTANCE",
                action_command=cmd_upd,
                entities=updated_ent,
                is_fast_path_bypass=True,
            )

        # Handle active SEMANTIC_TRAVEL_PLAN slot progression or pronoun reference
        if sem_u.conversation_context_required and sem_u.user_goal != "general_or_delegate":
            if sem_u.requires_clarification:
                return DialogueDecision(
                    decision_type="CLARIFICATION_REQUIRED",
                    response_text=sem_u.clarification_question or "",
                    language=resp_lang,
                    topic="travel",
                    intent_name="SEMANTIC_TRAVEL_PLAN",
                    entities={**sem_u.entities, "domain": sem_u.domain, "target_application": sem_u.target_application, "request_understanding": sem_u.to_dict()},
                    missing_entities=list(sem_u.missing_information),
                    clarification_question=sem_u.clarification_question,
                    fallback_reason="semantic_context_slot",
                )
            if sem_u.suggested_intent == "TRAVEL_ASSISTANCE":
                orig_sp = (sem_u.entities.get("origin") or {}).get("spoken_name") if isinstance(sem_u.entities.get("origin"), dict) else ""
                dest_sp = (sem_u.entities.get("destination") or {}).get("spoken_name") if isinstance(sem_u.entities.get("destination"), dict) else ""
                act_cmd = f"search trains from {orig_sp} to {dest_sp}" if (orig_sp and dest_sp) else raw_clean
                return DialogueDecision(
                    decision_type="ACTION_REQUEST",
                    response_text="",
                    language=resp_lang,
                    topic="travel",
                    intent_name="TRAVEL_ASSISTANCE",
                    action_command=act_cmd,
                    entities={**sem_u.entities, "request_understanding": sem_u.to_dict()},
                    is_fast_path_bypass=True,
                )
            if sem_u.suggested_intent == "OPEN_APP" and sem_u.target_application:
                return DialogueDecision(
                    decision_type="ACTION_REQUEST",
                    response_text="",
                    language=resp_lang,
                    topic="device_action",
                    intent_name="OPEN_APP",
                    action_command=f"open {sem_u.target_application}",
                    entities={"app_name": sem_u.target_application, "raw_app": sem_u.target_application, "request_understanding": sem_u.to_dict()},
                    is_fast_path_bypass=True,
                )
            if sem_u.suggested_intent == "SEARCH_MAPS_PLACE":
                dest_q = str(sem_u.entities.get("destination_query") or "")
                return DialogueDecision(
                    decision_type="ACTION_REQUEST",
                    response_text="",
                    language=resp_lang,
                    topic="navigation",
                    intent_name="SEARCH_MAPS_PLACE",
                    action_command=f"{dest_q} route chupinchu",
                    entities=dict(sem_u.entities),
                    is_fast_path_bypass=True,
                )

        # Handle new semantic clarification questions BEFORE falling into generic CLARIFY ("Naaku Palakollu vellali", "Train ekkada undho telusukovali", "Ee document share cheyyali")
        if active_pt is None and sem_u.requires_clarification and sem_u.clarification_question:
            next_intent = "SEMANTIC_TRAVEL_PLAN" if sem_u.domain in {"railway", "travel", "bus"} else (sem_u.suggested_intent or "SEMANTIC_CLARIFY")
            next_ent = dict(sem_u.entities)
            next_ent["domain"] = sem_u.domain
            if sem_u.target_application:
                next_ent["target_application"] = sem_u.target_application
            next_ent["request_understanding"] = sem_u.to_dict()
            return DialogueDecision(
                decision_type="CLARIFICATION_REQUIRED",
                response_text=sem_u.clarification_question,
                language=resp_lang,
                topic=sem_u.domain,
                intent_name=next_intent,
                entities=next_ent,
                missing_entities=list(sem_u.missing_information),
                clarification_question=sem_u.clarification_question,
                fallback_reason="semantic_missing_slot",
            )

        # 3. Deterministic Fast-Path Bypass (ONLY when no pending slot collection, no pronoun ref, and complete command)
        det_intent: CommandIntent | None = None
        if active_pt is None and not has_pronoun_ref:
            probe_resolver = app_resolver if app_resolver is not None else None
            try:
                det_intent = extract_intent(
                    "conv-probe",
                    detection,
                    norm,
                    contacts_lookup=contacts_lookup,
                    app_resolver=probe_resolver,
                    device_serial=device_serial,
                    inventory_catalog=inv_cat,
                )
            except Exception:
                det_intent = None

            if det_intent is not None:
                if det_intent.execution_route == "UNSUPPORTED":
                    msg_tel = "క్షమించండి, భద్రతా కారణాల వల్ల ఫోన్ రీసెట్ లేదా సిస్టమ్ ఆదేశాలు నేను చేయలేను."
                    return DialogueDecision(
                        decision_type="CHAT",
                        response_text=msg_tel if resp_lang.startswith("te") else (det_intent.clarification_prompt or "That operation is blocked for device safety."),
                        language=resp_lang,
                        topic="safety",
                    )

                if det_intent.intent in _COMPLETE_DETERMINISTIC_INTENTS and det_intent.execution_route == "FAST_PATH":
                    return DialogueDecision(
                        decision_type="ACTION_REQUEST",
                        response_text="",
                        language=resp_lang,
                        topic="device_action",
                        intent_name=det_intent.intent,
                        action_command=raw_clean,
                        entities=dict(det_intent.entities),
                        requires_confirmation=det_intent.requires_confirmation,
                        confirmation_prompt=det_intent.confirmation_prompt,
                        is_fast_path_bypass=True,
                    )

                if det_intent.intent == "REPEAT_LAST_RESPONSE":
                    last_reply = ""
                    for trn in reversed(list(ctx.turns)):
                        if trn.role == "assistant" and trn.text:
                            last_reply = trn.text
                            break
                    rep_txt = last_reply or ("ఇంకా మునుపటి సమాధానం ఏదీ లేదు అండీ." if resp_lang.startswith("te") else "I don't have a previous response to repeat yet.")
                    return DialogueDecision(
                        decision_type="CHAT",
                        response_text=rep_txt,
                        language=resp_lang,
                        topic=ctx.current_topic,
                        intent_name="REPEAT_LAST_RESPONSE",
                    )

                if det_intent.intent == "ADD_CONTACT" and (not det_intent.entities.get("target") or not det_intent.entities.get("phone")):
                    q_add = "కొత్త కాంటాక్ట్ పేరు మరియు ఫోన్ నంబర్ చెప్పగలరా? ఉదాహరణకు 'save contact Ravi 9876543210'." if resp_lang.startswith("te") else "Please tell me the new contact's name and phone number."
                    return DialogueDecision(
                        decision_type="CLARIFICATION_REQUIRED",
                        response_text=q_add,
                        language=resp_lang,
                        topic="communication",
                        intent_name="ADD_CONTACT",
                        entities=dict(det_intent.entities),
                        missing_entities=["target", "phone"],
                        clarification_question=q_add,
                    )

                if det_intent.intent in {"CALL_CONTACT", "SEND_WHATSAPP", "ADD_CONTACT", "READ_WHATSAPP_MESSAGES", "SHARE_FILE_WHATSAPP"}:
                    prompt_msg = format_natural_outcome_response(
                        "waiting_for_confirmation",
                        det_intent.confirmation_prompt or "",
                        resp_lang,
                        intent_name=det_intent.intent,
                        entities=det_intent.entities,
                    )
                    return DialogueDecision(
                        decision_type="CONFIRMATION_REQUIRED",
                        response_text=prompt_msg,
                        language=resp_lang,
                        topic="communication",
                        intent_name=det_intent.intent,
                        action_command=raw_clean,
                        entities=dict(det_intent.entities),
                        confirmation_prompt=prompt_msg,
                        requires_confirmation=True,
                        is_fast_path_bypass=True,
                    )

        # 3b. Contextual Google Maps follow-up handling (candidate choice, travel mode change, ETA/cancel)
        has_maps_cands = bool(ctx.recent_entities.get("maps_candidates"))
        has_maps_dest = bool(ctx.recent_entities.get("maps_active_destination"))
        if has_maps_cands or has_maps_dest:
            from dhwani.maps_navigation import parse_location_request
            follow_req = parse_location_request(
                raw_clean,
                normalized_text=clean,
                has_pending_candidates=has_maps_cands,
                has_active_destination=has_maps_dest,
            )
            if follow_req.matched:
                return DialogueDecision(
                    decision_type="ACTION_REQUEST",
                    response_text="",
                    language=resp_lang,
                    topic="navigation",
                    intent_name=follow_req.intent_name,
                    action_command=raw_clean,
                    entities=follow_req.to_dict(),
                    is_fast_path_bypass=True,
                )
            if has_maps_cands:
                low_raw = raw_clean.lower()
                for cand in ctx.recent_entities.get("maps_candidates", []):
                    cname = str(cand.get("name", "")).lower()
                    if cname and (low_raw in cname or any(w in cname for w in low_raw.split() if len(w) >= 3)):
                        return DialogueDecision(
                            decision_type="ACTION_REQUEST",
                            response_text="",
                            language=resp_lang,
                            topic="navigation",
                            intent_name="SELECT_MAPS_CANDIDATE",
                            action_command=raw_clean,
                            entities={"candidate_index": cand.get("index"), "answer": raw_clean},
                            is_fast_path_bypass=True,
                        )

        # 3c. Direct translation request via Sarvam Mayura (mayura:v1)
        m_tr = _TRANSLATE_REQ_RE.match(raw_clean)
        if m_tr:
            phrase = m_tr.group("phrase").strip()
            tgt_raw = m_tr.group("target_lang").strip()
            try:
                from sarvam_bridge import is_supported_language, resolve_language, translate_text
                if is_supported_language(tgt_raw):
                    tgt_code = resolve_language(tgt_raw)
                    ok_tr, translated, _ = translate_text(phrase, target_language_code=tgt_code, source_language_code="auto")
                    if ok_tr and translated:
                        if resp_lang.startswith("te"):
                            reply_tr = f"{tgt_raw} లో దీన్ని ఇలా అంటారు: {translated}"
                        elif resp_lang.startswith("hi"):
                            reply_tr = f"{tgt_raw} में इसे ऐसे कहते हैं: {translated}"
                        else:
                            reply_tr = f"In {tgt_raw}, that is: {translated}"
                        return DialogueDecision(
                            decision_type="INFORMATION_REQUEST",
                            response_text=reply_tr,
                            language=resp_lang,
                            topic="translation",
                            intent_name="TRANSLATE",
                            entities={"source_text": phrase, "target_language": tgt_code, "translated_text": translated},
                            llm_used=False,
                        )
            except Exception:
                pass

        # 3d. Explicit multi-step or compound Android action bypass (prevents LLM from dropping steps or over-clarifying)
        if active_pt is None and det_intent is not None and det_intent.execution_route == "ARTEMIS":
            from dhwani.multitask import split_multitask_clauses
            mt_clauses = split_multitask_clauses(clean or raw_clean)
            has_compound_action = len(mt_clauses) > 1
            is_question_or_chat = bool(
                not has_compound_action
                and (
                    raw_clean.rstrip().endswith("?")
                    or re.match(r"^(?:who|what|when|where|why|how|tell\s+me|explain|can\s+you\s+explain)\b", raw_low)
                    or _GREETING_OR_CHAT_HINT.match(raw_clean)
                )
            )
            if not is_question_or_chat:
                has_explicit_ui_action = bool(
                    has_compound_action
                    or re.search(
                        r"\b(?:open|launch|select|click|tap|press|scroll|swipe|search|play|set\s+alarm|turn\s+on|turn\s+off|install|download|share)\b",
                        clean or raw_clean,
                        re.IGNORECASE,
                    )
                )
                if has_explicit_ui_action:
                    return DialogueDecision(
                        decision_type="CONFIRMATION_REQUIRED" if det_intent.requires_confirmation else "ACTION_REQUEST",
                        response_text=det_intent.confirmation_prompt or "",
                        language=resp_lang,
                        topic="multitask",
                        intent_name=det_intent.intent,
                        action_command=raw_clean,
                        entities=dict(det_intent.entities),
                        requires_confirmation=det_intent.requires_confirmation,
                        confirmation_prompt=det_intent.confirmation_prompt,
                        is_fast_path_bypass=True,
                    )

        # 4. Handle active PendingTask slot-filling BEFORE calling full open LLM when possible,
        # OR let LLM decide if this turn answers the pending slot vs switches topic!
        if self.llm.is_configured():
            llm_dec = self._reason_with_llm(
                raw_clean=raw_clean,
                norm_clean=clean,
                ctx=ctx,
                resp_lang=resp_lang,
                prefs=prefs,
                contact_names=contact_names or [],
                installed_apps_sample=installed_apps_sample or [],
            )
            if llm_dec is not None:
                return llm_dec

        # 5. Deterministic Offline / Rule-Assisted Conversational Fallback
        return self._fallback_reason(
            raw_clean=raw_clean,
            norm_clean=clean,
            ctx=ctx,
            resp_lang=resp_lang,
            det_intent=det_intent,
            contacts_lookup=contacts_lookup,
        )

    def _reason_with_llm(
        self,
        raw_clean: str,
        norm_clean: str,
        ctx: ConversationContext,
        resp_lang: str,
        prefs: dict[str, Any],
        contact_names: list[str],
        installed_apps_sample: list[str],
    ) -> DialogueDecision | None:
        summary = ctx.to_prompt_summary(max_turns=6)
        acc_mode = prefs.get("accessibility_mode", "standard")
        style_mode = prefs.get("response_style", "warm_brief")

        lang_directive = _LANG_NAMES_FOR_PROMPT.get(
            resp_lang,
            f"natural everyday speech in language '{resp_lang}' (1-3 short sentences).",
        )
        system_prompt = (
            "You are Dhwani (ధ్వని), a warm, patient, respectful Pan-Indian AI smartphone assistant "
            "built for elderly users, rural citizens, and blind/low-vision users.\n"
            "STRICT PERSONA & SAFETY RULES:\n"
            f"1. MANDATORY OUTPUT LANGUAGE: Write `response_text` strictly in {lang_directive}\n"
            "2. Be transparent that you are an AI assistant; NEVER claim to be human.\n"
            "3. Distinguish carefully between:\n"
            "   - CHAT: greetings, small talk, emotional reassurance, general chat (NEVER set action_command!).\n"
            "   - INFORMATION_REQUEST: general questions, smartphone guidance, health/daily advice, explaining how things work. If live real-time data (today's weather, live train status, bank balance) isn't available to you directly, state that honestly!\n"
            "   - CLARIFICATION_REQUIRED: missing required detail (e.g. missing message body for WhatsApp, missing contact name, ambiguous recipient/app). Ask ONLY ONE clear question while retaining previously collected entities in 'entities'! NEVER return CLARIFICATION_REQUIRED if the user gave a complete new standalone command like 'open YouTube' or 'open WhatsApp' (topic changes override earlier unrelated turns!).\n"
            "   - ACTION_REQUEST: clear smartphone action (open app, settings, battery status, screenshot, flashlight, navigation, multi-step UI goal). `action_command` MUST be a clean plain English phrase like 'open whatsapp', 'open youtube', 'turn on flashlight', 'increase volume', NEVER 'open_app:...' or package names or shell/adb commands. NEVER drop the second step of a multi-step command (e.g. for 'open Calculator and compute 100 plus 200', keep ALL steps in action_command, NOT just 'open calculator').\n"
            "   - CONFIRMATION_REQUIRED: complete sensitive action (calling someone, sending WhatsApp/SMS, closing an app, financial/deleting actions). Set requires_confirmation=true and ask a simple Yes/No confirmation question.\n"
            "   - CANCELLATION: user wants to cancel/stop/forget the pending request.\n"
            "   - CONTEXT_UPDATE: user corrected a field in the active pending_task (e.g. 'not Rahul, message Nanna').\n"
            "4. Never treat an unrelated 'yes'/'సరే' during normal chat as approving an unrelated sensitive task.\n"
            f"Response Language Tag: {resp_lang}. Accessibility: {acc_mode}. Style: {style_mode}.\n"
            "Return ONLY valid JSON with keys: "
            "decision_type, topic, response_text, intent_name, action_command, entities, missing_entities, requires_confirmation."
        )

        # Keep prompt tightly bounded
        user_payload = {
            "latest_user_utterance": raw_clean,
            "normalized_hint": norm_clean,
            "conversation_context": summary,
            "saved_contact_names": contact_names[:20],
            "installed_app_names": installed_apps_sample[:30],
        }
        import json
        llm_resp = self.llm.generate_json(
            system_prompt=system_prompt,
            user_prompt=json.dumps(user_payload, ensure_ascii=False),
            max_output_tokens=280,
            temperature=0.25,
        )
        if not llm_resp.ok or not isinstance(llm_resp.parsed_json, dict):
            return None

        d = llm_resp.parsed_json
        dtype = str(d.get("decision_type") or "CHAT").strip().upper()
        if dtype not in DECISION_TYPES:
            dtype = "CHAT"

        resp_txt = str(d.get("response_text") or "").strip()
        topic = str(d.get("topic") or ctx.current_topic or "general").strip()[:48]
        intent_name = str(d.get("intent_name") or "").strip().upper() or None
        action_cmd = d.get("action_command")
        if action_cmd is not None:
            action_cmd = str(action_cmd).strip() or None
        entities = d.get("entities") if isinstance(d.get("entities"), dict) else {}
        missing = d.get("missing_entities") if isinstance(d.get("missing_entities"), list) else []
        req_conf = bool(d.get("requires_confirmation", False))
        action_cmd = _sanitize_llm_action_command(action_cmd, intent_name, entities)

        # Anti-truncation guard: never let LLM reduce a multi-clause command ('Calculator open chesi 100+200...') to just 'open calculator'
        from dhwani.multitask import split_multitask_clauses
        if len(split_multitask_clauses(norm_clean)) > 1 and action_cmd and re.match(r"^(?:open|launch)\s+[a-z0-9\s]{2,25}$", action_cmd.strip(), re.IGNORECASE):
            action_cmd = raw_clean
            intent_name = "COMPLEX_TASK"

        # Opening an app is never sensitive; promote out of false confirmation
        if intent_name == "OPEN_APP" and dtype == "CONFIRMATION_REQUIRED":
            dtype = "ACTION_REQUEST"
            req_conf = False

        # Safety sanitization: block any raw adb/shell attempts suggested by model
        if action_cmd and re.search(r"\b(?:adb\s+shell|rm\s+-rf|su\s+-c|factory\s+reset)\b", action_cmd, re.IGNORECASE):
            dtype = "CHAT"
            action_cmd = None
            resp_txt = "క్షమించండి, భద్రతా కారణాల వల్ల ఆ పని చేయలేను." if resp_lang.startswith("te") else "That operation is blocked for safety."

        # If sensitive action is ready with no missing entities, enforce confirmation gate
        if intent_name in {"SEND_WHATSAPP", "CALL_CONTACT", "CLOSE_APP"} and not missing:
            if dtype in {"ACTION_REQUEST", "CLARIFICATION_REQUIRED"}:
                if (intent_name == "CALL_CONTACT" and entities.get("target")) or (
                    intent_name == "SEND_WHATSAPP" and entities.get("target") and entities.get("message")
                ) or intent_name == "CLOSE_APP":
                    dtype = "CONFIRMATION_REQUIRED"
                    req_conf = True

        # Handle multi-turn WhatsApp/Call slot completeness
        if intent_name == "SEND_WHATSAPP" and (not entities.get("target") or not entities.get("message")):
            dtype = "CLARIFICATION_REQUIRED"
            if not entities.get("target"):
                missing = ["target"]
                resp_txt = resp_txt or ("ఎవరికి వాట్సాప్ మెసేజ్ పంపమంటారు?" if resp_lang.startswith("te") else "Who would you like to send the WhatsApp message to?")
            else:
                missing = ["message"]
                tgt = entities["target"]
                resp_txt = resp_txt or (f"{tgt} గారికి ఏమని మెసేజ్ పంపమంటారు?" if resp_lang.startswith("te") else f"What message should I send to {tgt}?")

        if intent_name == "CALL_CONTACT" and not entities.get("target"):
            dtype = "CLARIFICATION_REQUIRED"
            missing = ["target"]
            resp_txt = resp_txt or ("ఎవరికి ఫోన్ కాల్ చేయమంటారు?" if resp_lang.startswith("te") else "Who would you like me to call?")

        if not resp_txt:
            resp_txt = "చెప్పండి, నేను వింటున్నాను." if resp_lang.startswith("te") else "I'm listening."

        return DialogueDecision(
            decision_type=dtype,
            response_text=resp_txt,
            language=resp_lang,
            topic=topic,
            intent_name=intent_name,
            action_command=action_cmd,
            entities=entities,
            missing_entities=[str(x) for x in missing],
            clarification_question=resp_txt if dtype in {"CLARIFICATION_REQUIRED", "CONTEXT_UPDATE"} else None,
            confirmation_prompt=resp_txt if dtype == "CONFIRMATION_REQUIRED" else None,
            requires_confirmation=req_conf or (dtype == "CONFIRMATION_REQUIRED"),
            llm_used=True,
            llm_latency_ms=llm_resp.latency_ms,
            model=llm_resp.model,
        )

    def _fallback_reason(
        self,
        raw_clean: str,
        norm_clean: str,
        ctx: ConversationContext,
        resp_lang: str,
        det_intent: CommandIntent | None,
        contacts_lookup=None,
    ) -> DialogueDecision:
        """Deterministic fallback preserving slot-filling, pronoun resolution & Telugu warmth offline."""
        is_te = resp_lang.startswith("te")
        active_pt = ctx.active_pending_task()

        # Continue active slot filling cleanly offline
        if active_pt is not None and active_pt.status == PendingTaskStatus.COLLECTING_INFORMATION:
            if any(tok in norm_clean.lower() for tok in ("cancel", "stop", "never mind")) or any(t in raw_clean for t in ("వద్దు", "ఆపు")):
                return DialogueDecision(
                    decision_type="CANCELLATION",
                    response_text="సరే అండీ, ఆ మెసేజ్ ఆపేశాను." if is_te else "Okay, I've cancelled that request.",
                    language=resp_lang,
                    topic=ctx.current_topic,
                )
            collected = dict(active_pt.collected_entities)
            if active_pt.intent == "SEND_WHATSAPP" and "message" in active_pt.missing_entities:
                collected["message"] = raw_clean
                tgt = collected.get("contact_name") or collected.get("target", "")
                q = f"{tgt} గారికి \"{raw_clean}\" అని వాట్సాప్ మెసేజ్ పంపాలా?" if is_te else f"Confirm sending WhatsApp message to {tgt}: \"{raw_clean}\"?"
                return DialogueDecision(
                    decision_type="CONFIRMATION_REQUIRED",
                    response_text=q,
                    language=resp_lang,
                    topic="communication",
                    intent_name="SEND_WHATSAPP",
                    action_command=f"send whatsapp to {tgt} saying {raw_clean}",
                    entities=collected,
                    confirmation_prompt=q,
                    requires_confirmation=True,
                )
            if active_pt.intent in {"SEND_WHATSAPP", "CALL_CONTACT"} and "target" in active_pt.missing_entities:
                collected["target"] = raw_clean
                if active_pt.intent == "CALL_CONTACT":
                    q = f"{raw_clean} గారికి కాల్ చేయాలా?" if is_te else f"Confirm calling {raw_clean}?"
                    return DialogueDecision(
                        decision_type="CONFIRMATION_REQUIRED",
                        response_text=q,
                        language=resp_lang,
                        topic="communication",
                        intent_name="CALL_CONTACT",
                        action_command=f"call {raw_clean}",
                        entities=collected,
                        confirmation_prompt=q,
                        requires_confirmation=True,
                    )
                q = f"{raw_clean} గారికి ఏమని మెసేజ్ పంపమంటారు?" if is_te else f"What message should I send to {raw_clean}?"
                return DialogueDecision(
                    decision_type="CLARIFICATION_REQUIRED",
                    response_text=q,
                    language=resp_lang,
                    topic="communication",
                    intent_name="SEND_WHATSAPP",
                    entities=collected,
                    missing_entities=["message"],
                    clarification_question=q,
                )

        # Greetings
        if _GREETING_OR_CHAT_HINT.match(raw_clean):
            reply = (
                "నమస్తే అండీ! నేను ధ్వని, మీ AI సహాయకుడిని. ఫోన్లో ఏదైనా పని చేయాలన్నా లేదా ఏదైనా మాట్లాడాలన్నా చెప్పండి."
                if is_te
                else "Namaste! I'm Dhwani, your AI phone assistant. How can I help you today?"
            )
            return DialogueDecision(decision_type="CHAT", response_text=reply, language=resp_lang, topic="greeting", fallback_reason="rule_greeting")

        # Partial WhatsApp detection (e.g. "రాహుల్ కి మెసేజ్ పంపాలి" or "send message to Rahul")
        m_te = _TELUGU_PARTIAL_MSG_PATTERN.search(raw_clean)
        m_en = _PARTIAL_MSG_PATTERN.search(norm_clean)
        if m_te or m_en:
            tgt = (m_te.group("target") if m_te else m_en.group("target")).strip()
            q = f"{tgt} గారికి ఏమని మెసేజ్ పంపమంటారు?" if is_te else f"What message should I send to {tgt}?"
            return DialogueDecision(
                decision_type="CLARIFICATION_REQUIRED",
                response_text=q,
                language=resp_lang,
                topic="communication",
                intent_name="SEND_WHATSAPP",
                entities={"target": tgt},
                missing_entities=["message"],
                clarification_question=q,
                fallback_reason="rule_partial_slot",
            )

        # Pronoun resolution to recent_entities["last_contact"]
        if _PRONOUN_REF_PATTERNS.search(raw_clean) and ctx.recent_entities.get("last_contact"):
            last_c = ctx.recent_entities["last_contact"]
            if any(k in norm_clean.lower() for k in ("call", "dial")) or "కాల్" in raw_clean or "ఫోన్" in raw_clean:
                q = f"{last_c} గారికి ఫోన్ కాల్ చేయాలా?" if is_te else f"Confirm calling {last_c}?"
                return DialogueDecision(
                    decision_type="CONFIRMATION_REQUIRED",
                    response_text=q,
                    language=resp_lang,
                    topic="communication",
                    intent_name="CALL_CONTACT",
                    action_command=f"call {last_c}",
                    entities={"target": last_c},
                    confirmation_prompt=q,
                    requires_confirmation=True,
                    fallback_reason="rule_pronoun_call",
                )

        # Existing complex task or clarification from rule extractor
        if det_intent and det_intent.execution_route == "ARTEMIS":
            return DialogueDecision(
                decision_type="CONFIRMATION_REQUIRED" if det_intent.requires_confirmation else "ACTION_REQUEST",
                response_text=det_intent.confirmation_prompt or "",
                language=resp_lang,
                topic="multitask",
                intent_name=det_intent.intent,
                action_command=raw_clean,
                entities=dict(det_intent.entities),
                requires_confirmation=det_intent.requires_confirmation,
                confirmation_prompt=det_intent.confirmation_prompt,
                is_fast_path_bypass=True,
            )

        clar = (
            "నాకు పూర్తిగా స్పష్టంగా అర్థం కాలేదు అండీ. కాస్త వివరంగా చెప్పగలరా?"
            if is_te
            else "I didn't quite catch that clearly. Could you tell me a little more?"
        )
        return DialogueDecision(
            decision_type="CLARIFICATION_REQUIRED",
            response_text=clar,
            language=resp_lang,
            topic=ctx.current_topic,
            clarification_question=clar,
            fallback_reason="offline_fallback",
        )

"""Central Context-Aware Semantic Request Understanding Layer for Dhwani.

Replaces fragile keyword-first precedence with holistic goal/domain/operation
understanding, dynamic installed-app span recognition, multi-clause extraction,
entity extraction, ambiguity/missing-slot checks, and validated capability plans.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any


VALID_RISK_LEVELS = {"LOW", "MEDIUM", "HIGH"}


@dataclass
class RequestUnderstanding:
    """Validated structured semantic representation of a natural user utterance."""

    user_goal: str
    domain: str
    operation: str
    target_application: str | None = None
    target_package: str | None = None
    entities: dict[str, Any] = field(default_factory=dict)
    sub_tasks: list[dict[str, Any]] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    requires_clarification: bool = False
    clarification_question: str | None = None
    ambiguity_candidates: list[str] = field(default_factory=list)
    requires_confirmation: bool = False
    confirmation_prompt: str | None = None
    conversation_context_required: bool = False
    risk_level: str = "LOW"
    expected_outcome: str = ""
    suggested_intent: str | None = None
    confidence: float = 0.0
    reasoning_source: str = "semantic_deterministic"

    def validate(self) -> "RequestUnderstanding":
        if not self.user_goal or not isinstance(self.user_goal, str):
            raise ValueError("user_goal must be a non-empty string.")
        if not self.domain or not isinstance(self.domain, str):
            raise ValueError("domain must be a non-empty string.")
        if not self.operation or not isinstance(self.operation, str):
            raise ValueError("operation must be a non-empty string.")
        if self.risk_level not in VALID_RISK_LEVELS:
            self.risk_level = "LOW"
        if not isinstance(self.entities, dict):
            self.entities = {}
        if not isinstance(self.sub_tasks, list):
            self.sub_tasks = []
        if not isinstance(self.missing_information, list):
            self.missing_information = []
        self.confidence = max(0.0, min(1.0, float(self.confidence or 0.0)))
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_goal": self.user_goal,
            "domain": self.domain,
            "operation": self.operation,
            "target_application": self.target_application,
            "target_package": self.target_package,
            "entities": dict(self.entities),
            "sub_tasks": list(self.sub_tasks),
            "missing_information": list(self.missing_information),
            "requires_clarification": self.requires_clarification,
            "clarification_question": self.clarification_question,
            "ambiguity_candidates": list(self.ambiguity_candidates),
            "requires_confirmation": self.requires_confirmation,
            "confirmation_prompt": self.confirmation_prompt,
            "conversation_context_required": self.conversation_context_required,
            "risk_level": self.risk_level,
            "expected_outcome": self.expected_outcome,
            "suggested_intent": self.suggested_intent,
            "confidence": round(self.confidence, 3),
            "reasoning_source": self.reasoning_source,
        }


# Well-known multi-word app name shapes ONLY used if live inventory hasn't loaded yet;
# when live inventory_catalog is provided, ALL installed app display_names take precedence dynamically!
_SEEDED_MULTIWORD_APPS: tuple[tuple[str, str, str], ...] = (
    ("where is my train", "Where is my Train", "com.whereismytrain.android"),
    ("irctc rail connect", "IRCTC Rail Connect", "cris.org.in.prs.ima"),
    ("google maps", "Maps", "com.google.android.apps.maps"),
    ("google pay", "Google Pay", "com.google.android.apps.nbu.paisa.user"),
    ("play store", "Google Play Store", "com.android.vending"),
    ("files by google", "Files by Google", "com.google.android.apps.nbu.files"),
    ("my files", "My Files", "com.sec.android.app.myfiles"),
)

_RAIL_CUE_RE = re.compile(
    r"(?:\btrains?\b|\brailway\b|\birctc\b|\bixigo\b|\bpnr\b|\bexpress\b|\blive\s+status\b|"
    r"where\s+is\s+my\s+train|ట్రైన్|రైలు|రైళ్లు|రైల్వే)",
    re.IGNORECASE,
)

_PHYSICAL_ROUTE_CUE_RE = re.compile(
    r"(?:\broute\b|\bdirections?\b|\bnavigat(?:e|ion)\b|\bnear(?:est|by|\s+me)?\b|\bwalking\b|\bwalk\b|"
    r"\bdriving\b|\bbike\b|\bhow\s+to\s+reach\b|దారి|రూట్|దగ్గరలో|నడిచి|పక్కన)",
    re.IGNORECASE,
)

_FILE_NOUN_RE = re.compile(
    r"(?:\bpdf\b|\bdocx?\b|\bdocument\b|\bfile\b|\bphoto\b|\bpic\b|\bimage\b|\bvideo\b|"
    r"\bcertificate\b|\baadhaar\b|\bmarksheet\b|\bhall\s*ticket\b|\bration\s*card\b|"
    r"\bpassbook\b|\breceipt\b|\bbill\b|\breport\b|\bletter\b|\bdownloaded\b|"
    r"ఫైల్|పిడిఎఫ్|డాక్యుమెంట్|సర్టిఫికేట్|ఫోటో|ఆధార్|కాగితం|డౌన్‌లోడ్)",
    re.IGNORECASE,
)

_INCOMPLETE_TRAVEL_RE = re.compile(
    r"^(?:naaku|naku|నాకు|నేను|i\s+want\s+to\s+go\s+to)\s+(?P<dest>[A-Za-z\u0C00-\u0C7F\s,]{2,40}?)\s*(?:కి|కు|ki|ku)?\s*(?:vellali|వెళ్ళాలి|వెళ్ళాలనుకుంటున్నాను)\.?$",
    re.IGNORECASE,
)

_CORRECTION_RE = re.compile(
    r"(?:^(?:destination|origin|source|from|to|contact|app|place)\s+)?"
    r"(?P<old>[A-Za-z\u0C00-\u0C7F0-9_\s]{2,25}?)\s*(?:kaadu|kadu|కాదు|not)\s*[,:]?\s*(?P<new>[A-Za-z\u0C00-\u0C7F0-9_\s]{2,35})[.!?]*$",
    re.IGNORECASE,
)

_REFERENCE_OPEN_APP_RE = re.compile(
    r"^(?:aa\s+app|ఆ\s+యాప్|that\s+app|adhi|అది)\s+(?:open|తెరువు|launch|చూపించు)",
    re.IGNORECASE,
)

_REFERENCE_SEARCH_SAME_RE = re.compile(
    r"^(?:ade|అదే|same|repeat\s+that|ఆ\s+సెర్చ్)\s+(?:search|వెతుకు|చూడు)",
    re.IGNORECASE,
)

_SELF_LOCATION_RE = re.compile(
    r"(?:nenu\s+ekkada\s+unna|నేను\s+ఎక్కడ\s+ఉన్నాను|where\s+am\s+i|my\s+current\s+location)",
    re.IGNORECASE,
)


def extract_app_mentions(
    text: str,
    inventory_catalog: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, str]], str]:
    """Identify installed app spans inside natural text BEFORE keyword routing runs.

    Returns (matched_apps_list, masked_text_without_app_names).
    Masking matched app spans prevents internal app words (like 'Where is' inside
    'Where is my Train') from falsely triggering location/map intents.
    """
    raw = (text or "").strip()
    if not raw:
        return [], ""

    candidates: list[tuple[str, str, str]] = []  # (phrase_lower, display_name, pkg)
    seen_phrases: set[str] = set()

    if inventory_catalog:
        for item in inventory_catalog:
            disp = str(item.get("display_name") or "").strip()
            pkg = str(item.get("package_name") or "").strip()
            if disp and len(disp) >= 3 and disp.lower() not in seen_phrases:
                seen_phrases.add(disp.lower())
                candidates.append((disp.lower(), disp, pkg))
            for al in item.get("aliases") or []:
                al_s = str(al or "").strip()
                if al_s and len(al_s) >= 4 and al_s.lower() not in seen_phrases:
                    seen_phrases.add(al_s.lower())
                    candidates.append((al_s.lower(), disp or al_s, pkg))

    for phr, disp, pkg in _SEEDED_MULTIWORD_APPS:
        if phr not in seen_phrases:
            seen_phrases.add(phr)
            candidates.append((phr, disp, pkg))

    # Match longest phrase first so 'Where is my Train' matches before 'Train'
    candidates.sort(key=lambda c: len(c[0]), reverse=True)
    matched: list[dict[str, str]] = []
    masked = raw
    for phr, disp, pkg in candidates:
        if phr in {"home", "phone", "settings", "files", "camera", "maps"}:
            # Avoid masking single generic words needed for semantic domain hints unless explicitly multi-word
            continue
        pat = re.compile(rf"\b{re.escape(phr)}\b", re.IGNORECASE)
        if pat.search(masked):
            tok = f"__APP_{len(matched)}__"
            matched.append({"display_name": disp, "package_name": pkg, "matched_phrase": phr, "token": tok})
            masked = pat.sub(tok, masked)

    return matched, masked


def extract_route_endpoints(text: str) -> tuple[str | None, str | None]:
    """Extract clean origin and destination names preserving 'City, State' syntax."""
    s = re.sub(r"__APP_\d+__", " ", text or "").strip()
    # Clean trailing action verbs while preserving commas inside City, State
    s_clean = re.sub(r"[.?!]+$", "", s).strip()

    # English: "from <origin> to <destination>"
    m_en = re.search(
        r"\bfrom\s+(?P<orig>[A-Za-z\u0C00-\u0C7F0-9,\s-]{2,50}?)\s+\bto\b\s+(?P<dest>[A-Za-z\u0C00-\u0C7F0-9,\s-]{2,50}?)(?:\s+(?:trains?|buses?|please|on|tomorrow|today)\b|$)",
        s_clean,
        re.IGNORECASE,
    )
    if m_en:
        return _clean_place_phrase(m_en.group("orig")), _clean_place_phrase(m_en.group("dest"))

    # Telugu / Tenglish: "<orig> nunchi/నుండి <dest> ki/కు"
    m_te = re.search(
        r"(?P<orig>[A-Za-z\u0C00-\u0C7F0-9,\s-]{2,40}?)\s*(?:nunchi|nundi|నుండి|నుంచి)\s+(?P<dest>[A-Za-z\u0C00-\u0C7F0-9,\s-]{2,40}?)(?:\s*(?:కి|కు|ki|ku)\b|\s+(?:trains?|buses?|రైలు|ట్రైన్|చూడు|choodu|chudu))",
        s_clean,
        re.IGNORECASE,
    )
    if m_te:
        # Trim leading "open chesi / search" words from origin if attached
        orig = re.sub(r"^(?:open|chesi|చేసి|search|find|చూడు|trains?|ట్రైన్)\s+", "", m_te.group("orig").strip(), flags=re.I)
        orig = re.sub(r"^.*\bchesi\b\s+", "", orig, flags=re.I)
        return _clean_place_phrase(orig), _clean_place_phrase(m_te.group("dest"))

    # Destination-only train request: "Palakollu ki velladaniki best train enti?"
    m_dest_only = re.search(
        r"(?P<dest>[A-Za-z\u0C00-\u0C7F0-9,\s-]{2,35}?)\s*(?:కి|కు|ki|ku)\s*(?:velladaniki|వెళ్ళడానికి|vellali|వెళ్ళాలి|trains?|ట్రైన్)",
        s_clean,
        re.IGNORECASE,
    )
    if m_dest_only:
        return None, _clean_place_phrase(m_dest_only.group("dest"))

    return None, None


def _clean_place_phrase(txt: str | None) -> str | None:
    if not txt:
        return None
    t = re.sub(r"\s+", " ", txt).strip(" ,.-")
    t = re.sub(r"\s+(?:ki|ku|to|trains?|choodu|chudu|search|please)$", "", t, flags=re.I).strip(" ,.-")
    return t or None


def _resolve_railway_app(app_mentions: list[dict[str, str]], inventory_catalog: list[dict[str, Any]] | None) -> tuple[str, str | None]:
    for m in app_mentions:
        low = (m["display_name"] + " " + m["package_name"]).lower()
        if any(k in low for k in ("train", "rail", "irctc", "ixigo")):
            return m["display_name"], (m["package_name"] or None)
    if inventory_catalog:
        # Prefer installed 'Where is my Train' / 'ixigo' / 'IRCTC' dynamically
        ranked: list[tuple[int, str, str]] = []
        for item in inventory_catalog:
            disp = str(item.get("display_name") or "")
            pkg = str(item.get("package_name") or "")
            low = f"{disp} {pkg}".lower()
            if "where is my train" in low or "whereismytrain" in low:
                ranked.append((3, disp, pkg))
            elif "irctc" in low or "ixigo" in low or "confirmtkt" in low or "railyatri" in low:
                ranked.append((2, disp, pkg))
        if ranked:
            ranked.sort(reverse=True)
            return ranked[0][1], ranked[0][2]
    return "Where is my Train", None


def understand_request(
    raw_text: str,
    normalized_text: str = "",
    inventory_catalog: list[dict[str, Any]] | None = None,
    pending_task: dict[str, Any] | None = None,
    recent_entities: dict[str, Any] | None = None,
    llm_client: Any = None,
    resp_lang: str = "te-IN",
) -> RequestUnderstanding:
    """Central semantic understanding entrypoint separating meaning from execution."""
    raw = re.sub(r"\s+", " ", (raw_text or "")).strip()
    norm = re.sub(r"\s+", " ", (normalized_text or "")).strip()
    recent = recent_entities or {}
    is_te = str(resp_lang).startswith("te")

    if not raw:
        return RequestUnderstanding(
            user_goal="clarify_request",
            domain="general",
            operation="clarify",
            requires_clarification=True,
            clarification_question="దయచేసి మీకు ఏమి కావాలో చెప్పండి." if is_te else "Please tell me what you would like to do.",
            suggested_intent="CLARIFY",
            confidence=0.0,
        ).validate()

    # 1. Contextual Entity Correction ("Palakollu kaadu, Vijayawada" / "Destination X kaadu, Y")
    corr_m = _CORRECTION_RE.match(raw)
    if corr_m and (pending_task or recent.get("active_destination") or recent.get("last_contact")):
        new_val = _clean_place_phrase(corr_m.group("new")) or corr_m.group("new").strip()
        old_val = _clean_place_phrase(corr_m.group("old")) or corr_m.group("old").strip()
        if pending_task and (pending_task.get("domain") == "railway" or pending_task.get("intent") in {"TRAVEL_ASSISTANCE", "SEARCH_MAPS_PLACE"}):
            return RequestUnderstanding(
                user_goal="entity_correction",
                domain=pending_task.get("domain") or "railway",
                operation="change",
                target_application=pending_task.get("target_application"),
                entities={"corrected_field": "destination", "old_value": old_val, "new_value": new_val},
                conversation_context_required=True,
                expected_outcome="updated_entity_in_active_task",
                confidence=0.92,
                reasoning_source="context_resolution",
            ).validate()

    # 2. Contextual Pronoun References ("Aa app open cheyyi", "Ade search cheyyi")
    if _REFERENCE_OPEN_APP_RE.match(raw) and recent.get("last_app"):
        app_ref = str(recent["last_app"])
        return RequestUnderstanding(
            user_goal="open_application",
            domain="apps",
            operation="open",
            target_application=app_ref,
            entities={"app_name": app_ref},
            conversation_context_required=True,
            expected_outcome="application_opened",
            suggested_intent="OPEN_APP",
            confidence=0.93,
            reasoning_source="context_resolution",
        ).validate()

    if _REFERENCE_SEARCH_SAME_RE.match(raw) and recent.get("last_search_query"):
        return RequestUnderstanding(
            user_goal="repeat_search",
            domain=str(recent.get("last_domain") or "general"),
            operation="search",
            target_application=recent.get("last_app"),
            entities={"query": recent["last_search_query"]},
            conversation_context_required=True,
            expected_outcome="search_executed",
            confidence=0.90,
            reasoning_source="context_resolution",
        ).validate()

    # 3. Handle Multi-Turn Pending Travel Slot Collection ("Naaku Palakollu vellali" -> "Avunu" -> "Cherlapally")
    if pending_task and pending_task.get("intent") == "SEMANTIC_TRAVEL_PLAN":
        collected = dict(pending_task.get("collected_entities") or {})
        missing = list(pending_task.get("missing_information") or [])
        raw_low = raw.lower().strip(" .!?")
        if "travel_mode_choice" in missing:
            if raw_low in {"yes", "y", "avunu", "అవును", "sare", "సరే", "train", "ట్రైన్", "రైలు"}:
                missing_next = [] if (collected.get("origin") or {}).get("spoken_name") else ["origin"]
                q = "ఎక్కడి నుండి బయలుదేరాలి? స్టేషన్ పేరు చెప్పండి." if is_te else "Where are you starting from?"
                app_name, app_pkg = _resolve_railway_app([], inventory_catalog)
                return RequestUnderstanding(
                    user_goal="search_trains",
                    domain="railway",
                    operation="train_search",
                    target_application=app_name,
                    target_package=app_pkg,
                    entities={**collected, "travel_mode": "train"},
                    missing_information=missing_next,
                    requires_clarification=bool(missing_next),
                    clarification_question=q if missing_next else None,
                    conversation_context_required=True,
                    expected_outcome="verified_train_search_results",
                    suggested_intent="TRAVEL_ASSISTANCE",
                    confidence=0.92,
                    reasoning_source="context_resolution",
                ).validate()
            if any(w in raw_low for w in ("bus", "బస్సు", "abhibus", "redbus")):
                return RequestUnderstanding(
                    user_goal="search_buses",
                    domain="bus",
                    operation="search",
                    entities={**collected, "travel_mode": "bus"},
                    conversation_context_required=True,
                    expected_outcome="bus_app_opened",
                    suggested_intent="TRAVEL_ASSISTANCE",
                    confidence=0.92,
                    reasoning_source="context_resolution",
                ).validate()
            if any(w in raw_low for w in ("maps", "మ్యాప్స్", "car", "bike", "walk", "driving", "route", "దారి")):
                dest_sp = (collected.get("destination") or {}).get("spoken_name", "")
                return RequestUnderstanding(
                    user_goal="navigate_to_place",
                    domain="navigation",
                    operation="navigate",
                    target_application="Maps",
                    entities={"destination_query": dest_sp},
                    conversation_context_required=True,
                    expected_outcome="maps_navigation_opened",
                    suggested_intent="SEARCH_MAPS_PLACE",
                    confidence=0.92,
                    reasoning_source="context_resolution",
                ).validate()
        elif "origin" in missing:
            orig_name = _clean_place_phrase(raw)
            dest_sp = (collected.get("destination") or {}).get("spoken_name", "")
            app_name, app_pkg = _resolve_railway_app([], inventory_catalog)
            if orig_name:
                return RequestUnderstanding(
                    user_goal="search_trains",
                    domain="railway",
                    operation="train_search",
                    target_application=app_name,
                    target_package=app_pkg,
                    entities={
                        "origin": {"spoken_name": orig_name, "resolved_name": None, "station_code": None},
                        "destination": {"spoken_name": dest_sp, "resolved_name": None, "station_code": None},
                    },
                    sub_tasks=[
                        {"step": 1, "action": "OPEN_APP", "target_application": app_name, "package_name": app_pkg},
                        {"step": 2, "action": "TRAIN_SEARCH", "origin": orig_name, "destination": dest_sp},
                    ],
                    conversation_context_required=True,
                    expected_outcome="verified_train_search_results",
                    suggested_intent="TRAVEL_ASSISTANCE",
                    confidence=0.94,
                    reasoning_source="context_resolution",
                ).validate()

    # 4. Identify Dynamic App Mentions FIRST (prevents 'Where is my Train' -> Maps 'where is' hijack!)
    app_mentions, masked_text = extract_app_mentions(raw, inventory_catalog=inventory_catalog)
    masked_low = masked_text.lower()

    # 5. Pure App Open / Close after removing masked app span ("Where Is My Train open cheyyi.")
    if app_mentions:
        residual = re.sub(r"__APP_\d+__", " ", masked_text).strip(" .!?,-")
        if re.match(r"^(?:open|launch|start|run|తెరువు|ఓపెన్\s*(?:చేయి|చెయ్యి|చేయండి)?|open\s+cheyyi|open\s+chey)$", residual, re.IGNORECASE):
            m0 = app_mentions[0]
            return RequestUnderstanding(
                user_goal="open_application",
                domain="apps",
                operation="open",
                target_application=m0["display_name"],
                target_package=m0["package_name"] or None,
                entities={"app_name": m0["display_name"], "package_name": m0["package_name"]},
                expected_outcome="application_foreground_verified",
                suggested_intent="OPEN_APP",
                confidence=0.97,
            ).validate()

    # 6. Holistic Railway vs Physical Station Navigation Disambiguation
    is_railway_app = any(
        any(k in (m["display_name"] + m["package_name"]).lower() for k in ("train", "rail", "irctc", "ixigo"))
        for m in app_mentions
    )
    has_rail_cue = bool(_RAIL_CUE_RE.search(raw)) or is_railway_app
    has_route_cue = bool(_PHYSICAL_ROUTE_CUE_RE.search(masked_text))
    orig_sp, dest_sp = extract_route_endpoints(masked_text)

    if has_rail_cue:
        # Case 6a: Asking physical route/directions TO a railway station ("Railway station ki route chupinchu")
        if has_route_cue and not (orig_sp and dest_sp) and not is_railway_app and "live status" not in raw.lower() and "ekkada undho" not in raw.lower():
            return RequestUnderstanding(
                user_goal="navigate_to_place",
                domain="navigation",
                operation="navigate",
                target_application="Maps",
                entities={"destination_query": "railway station", "nearby": True},
                expected_outcome="maps_search_results",
                suggested_intent="SEARCH_MAPS_NEARBY",
                confidence=0.93,
            ).validate()

        rail_app, rail_pkg = _resolve_railway_app(app_mentions, inventory_catalog)
        pnr_m = re.search(r"\b(\d{10})\b", raw)
        train_num_m = re.search(r"\b(\d{5})\b", raw)

        # Case 6b: PNR Status
        if "pnr" in raw.lower():
            missing = [] if pnr_m else ["pnr"]
            return RequestUnderstanding(
                user_goal="check_pnr_status",
                domain="railway",
                operation="check",
                target_application=rail_app,
                target_package=rail_pkg,
                entities={"pnr": pnr_m.group(1) if pnr_m else None},
                missing_information=missing,
                requires_clarification=bool(missing),
                clarification_question="దయచేసి 10 అంకెల PNR నంబర్ చెప్పగలరా?" if (missing and is_te) else ("Please share your 10-digit PNR number." if missing else None),
                expected_outcome="pnr_status_checked",
                suggested_intent="TRAVEL_ASSISTANCE",
                confidence=0.92,
            ).validate()

        # Case 6c: Live Train Tracking ("Train ekkada undho telusukovali" / "Naa train live status cheppu")
        is_tracking = bool(re.search(r"(?:live\s+status|train\s+status|ekkada\s+undho|ఎక్కడ\s*ఉందో|train\s+where|track)", raw, re.IGNORECASE))
        if is_tracking and not (orig_sp and dest_sp):
            missing = [] if train_num_m else ["train_number_or_name"]
            return RequestUnderstanding(
                user_goal="track_train_status",
                domain="railway",
                operation="track",
                target_application=rail_app,
                target_package=rail_pkg,
                entities={"train_number": train_num_m.group(1) if train_num_m else None},
                sub_tasks=[
                    {"step": 1, "action": "OPEN_APP", "target_application": rail_app, "package_name": rail_pkg},
                    {"step": 2, "action": "TRACK_TRAIN", "train_number": train_num_m.group(1) if train_num_m else None},
                ],
                missing_information=missing,
                requires_clarification=bool(missing),
                clarification_question=(
                    f"మీ ట్రైన్ నంబర్ లేదా పేరు చెబితే {rail_app} లో లైవ్ స్టేటస్ చూస్తాను అండీ."
                    if (missing and is_te)
                    else (f"Please tell me the train number or name to track in {rail_app}." if missing else None)
                ),
                expected_outcome="live_train_status_readout",
                suggested_intent="TRAVEL_ASSISTANCE",
                confidence=0.93,
            ).validate()

        # Case 6d: Train Search between stations (multi-step open + search supported!)
        sub_tasks: list[dict[str, Any]] = []
        if app_mentions or (orig_sp and dest_sp):
            sub_tasks.append({"step": 1, "action": "OPEN_APP", "target_application": rail_app, "package_name": rail_pkg})
            sub_tasks.append({
                "step": 2,
                "action": "TRAIN_SEARCH",
                "origin": orig_sp,
                "destination": dest_sp,
            })

        missing: list[str] = []
        clar_q = None
        if not dest_sp:
            missing = ["origin", "destination"]
            clar_q = "మీరు ఎక్కడి నుండి ఏ స్టేషన్‌కు వెళ్ళాలో చెప్పగలరా?" if is_te else "From which station to which station do you want to search trains?"
        elif not orig_sp:
            missing = ["origin"]
            clar_q = f"{dest_sp} కి ట్రైన్లు చూడాలంటే మీరు ఎక్కడి నుండి బయలుదేరాలో చెప్పండి." if is_te else f"From which starting station would you like to search trains to {dest_sp}?"

        return RequestUnderstanding(
            user_goal="search_trains",
            domain="railway",
            operation="train_search",
            target_application=rail_app,
            target_package=rail_pkg,
            entities={
                "origin": {"spoken_name": orig_sp, "resolved_name": None, "station_code": None},
                "destination": {"spoken_name": dest_sp, "resolved_name": None, "station_code": None},
            },
            sub_tasks=sub_tasks,
            missing_information=missing,
            requires_clarification=bool(missing),
            clarification_question=clar_q,
            expected_outcome="verified_train_search_results",
            suggested_intent="TRAVEL_ASSISTANCE",
            confidence=0.95 if (orig_sp and dest_sp) else 0.86,
        ).validate()

    # 7. Compound YouTube Search / Play ("YouTube open chesi devotional songs play cheyyi" / "Naa phonelo YouTube open chesi best smartphone under 20000 ani vetuku")
    has_yt = any("youtube" in (m["display_name"] + m["package_name"]).lower() for m in app_mentions) or ("youtube" in raw.lower() or "యూట్యూబ్" in raw)
    if has_yt and re.search(r"(?:chesi|చేసి|and|then)", raw, re.IGNORECASE):
        # Prefer the post-connector clause after "YouTube open chesi / and / then" so phone/opening prefixes don't leak into query
        m_after = re.search(r"(?:\byoutube\b|__APP_\d+__|యూట్యూబ్‌లో?)\s*(?:open|launch|kholo?|తెరువు)?\s*(?:chesi|చేసి|and|then)\s+(?P<rest>.+)$", masked_text, re.IGNORECASE)
        q_yt = m_after.group("rest") if m_after else re.sub(r"__APP_\d+__", " ", masked_text)
        q_yt = re.sub(
            r"(?:\byoutube\b|__APP_\d+__|యూట్యూబ్‌లో?|naa\s+phonelo|na\s+phone[\-\s]*lo|in\s+my\s+phone|"
            r"open|chesi|చేసి|and|then|play|search|vetuku|vethuku|vetaku|వెతుకు|వెతకండి|chupinchu|చూపించు|"
            r"pettu|పెట్టు|cheyyi|cheyi|చేయి|చెయ్యి|పాటలు|\bani\b|అని|\bgurinchi\b|గురించి|\bfor\b)",
            " ",
            q_yt,
            flags=re.IGNORECASE,
        )
        q_yt = re.sub(r"\s+", " ", q_yt).strip(" ,.?!-\"'")
        wants_autoplay = bool(re.search(r"\b(?:play|pettu|vinipinchu|పెట్టు|ప్లే|చలావో)\b", raw, re.IGNORECASE)) and not bool(
            re.search(r"\b(?:vetuku|vethuku|vetaku|వెతుకు|వెతకండి|search)\b", raw, re.IGNORECASE)
        )
        if q_yt:
            return RequestUnderstanding(
                user_goal="play_media" if wants_autoplay else "search_media",
                domain="media",
                operation="play" if wants_autoplay else "search",
                target_application="YouTube",
                target_package="com.google.android.youtube",
                entities={"query": q_yt, "autoplay": wants_autoplay},
                sub_tasks=[
                    {"step": 1, "action": "OPEN_APP", "target_application": "YouTube"},
                    {"step": 2, "action": "YOUTUBE_PLAY_SEARCH" if wants_autoplay else "YOUTUBE_SEARCH", "query": q_yt},
                ],
                expected_outcome="youtube_video_playing_verified" if wants_autoplay else "youtube_search_results_opened",
                suggested_intent="YOUTUBE_CONTROL",
                confidence=0.94,
            ).validate()

    # 7b. Compound E-Commerce Search ("Naa phonelo Flipkart open chesi 15000 lopu oka manchi sofa choosi pettava")
    ecom_site = None
    if any("flipkart" in (m["display_name"] + m["package_name"]).lower() for m in app_mentions) or "flipkart" in raw.lower() or "ఫ్లిప్‌కార్ట్" in raw or "ఫ్లిప్కార్ట్" in raw:
        ecom_site = "flipkart"
    elif any("amazon" in (m["display_name"] + m["package_name"]).lower() for m in app_mentions) or "amazon" in raw.lower() or "అమెజాన్" in raw:
        ecom_site = "amazon"

    if ecom_site and (
        re.search(r"(?:\b(?:flipkart|amazon)\b|ఫ్లిప్‌?కార్ట్|అమెజాన్)\s*(?:open|launch|kholo?|తెరువు)?\s*(?:chesi|చేసి|and|then|lo\b|లో)", raw, re.IGNORECASE)
        or re.search(r"(?:\b(?:flipkart|amazon)\b|ఫ్లిప్‌?కార్ట్|అమెజాన్).+?(?:under|lopu|లోపు|ke\s+andar|search|vetuku|choosi|chupinchu)", raw, re.IGNORECASE)
    ):
        m_after_ec = re.search(
            r"(?:\b(?:flipkart|amazon)\b|__APP_\d+__|ఫ్లిప్‌?కార్ట్|అమెజాన్)\s*(?:open|launch|kholo?|తెరువు)?\s*(?:chesi|చేసి|and|then|lo\b|లో)?\s*(?P<rest>.+)$",
            masked_text,
            re.IGNORECASE,
        )
        q_ec = m_after_ec.group("rest") if m_after_ec else re.sub(r"__APP_\d+__", " ", masked_text)
        # Convert Telugu/Hindi budget markers ("15000 lopu" / "15000 ke andar") -> "under 15000"
        q_ec = re.sub(r"\b(\d{3,6})\s*(?:lopu|లోపు|ke\s+andar|ke\s+niche|below)\b", r"under \1", q_ec, flags=re.IGNORECASE)
        q_ec = re.sub(
            r"(?:\b(?:flipkart|amazon)\b|__APP_\d+__|ఫ్లిప్‌?కార్ట్|అమెజాన్|naa\s+phonelo|na\s+phone[\-\s]*lo|okasari|"
            r"open|chesi|చేసి|and|then|oka|manchi|good|best|search|vetuku|vethuku|చూసి|పెట్టవా|choosi|chusi|"
            r"pettava|pettu|chupinchu|cheyava|cheyyava|cheyagalava|cheyyi|cheyi|చేయి|చెయ్యి|కొను|తీసుకో|kholo|\bani\b|అని)",
            " ",
            q_ec,
            flags=re.IGNORECASE,
        )
        # Keep 'under <price>' AFTER the product noun for crisp search results ("under 15000 sofa" -> "sofa under 15000")
        q_ec = re.sub(r"[?.!,]+", " ", q_ec)
        m_under = re.search(r"\b(under\s+\d{3,6})\b", q_ec, re.IGNORECASE)
        if m_under:
            under_part = m_under.group(1)
            prod_part = re.sub(r"\bunder\s+\d{3,6}\b", " ", q_ec, flags=re.IGNORECASE)
            q_ec = f"{prod_part} {under_part}"
        q_ec = re.sub(r"\s+", " ", q_ec).strip(" ,.?!-\"'")
        if q_ec and len(q_ec) >= 2:
            s_intent = "SEARCH_FLIPKART" if ecom_site == "flipkart" else "SEARCH_AMAZON"
            return RequestUnderstanding(
                user_goal="search_shopping",
                domain="shopping",
                operation="search",
                target_application=ecom_site.title(),
                target_package="com.flipkart.android" if ecom_site == "flipkart" else "in.amazon.mShop.android.shopping",
                entities={"query": q_ec, "site": ecom_site},
                sub_tasks=[
                    {"step": 1, "action": "OPEN_APP", "target_application": ecom_site.title()},
                    {"step": 2, "action": s_intent, "query": q_ec},
                ],
                expected_outcome="shopping_search_results_readback",
                suggested_intent=s_intent,
                confidence=0.94,
            ).validate()

    # 8. Semantic File / Document Discovery ("Na certificate ekkada undo choodu", "Ee document share cheyyali")
    has_doc_cue = bool(re.search(
        r"(?:\bpdf\b|\bdocx?\b|\bdocument\b|\bcertificate\b|\baadhaar\b|\bmarksheet\b|\bhall\s*ticket\b|"
        r"\bration\s*card\b|\bpassbook\b|\bdownloaded\b|\bwhere\b|ekkada|ఎక్కడ|చదువు|చదివి|chadivi|డౌన్‌లోడ్|"
        r"ఫైల్|పిడిఎఫ్|డాక్యుమెంట్|సర్టిఫికేట్|\bfind\b|\bsearch\b|\blocate\b)",
        raw,
        re.IGNORECASE,
    ))
    is_gallery_ui = bool(re.search(r"\b(?:open|in)\s+gallery\b.*\b(?:select|tap|click|delete|edit)\b", raw, re.IGNORECASE))
    if _FILE_NOUN_RE.search(raw) and has_doc_cue and not is_gallery_ui:
        wants_share = bool(re.search(r"(?:\bshare\b|\bsend\b|pampu|pampinchu|పంపు|షేర్)", raw, re.IGNORECASE))
        wants_read = bool(re.search(r"(?:\bread\b|chadivi|చదువు|చదివి|em\s+undho|ఏం\s*ఉందో)", raw, re.IGNORECASE))
        wants_open = bool(re.search(r"(?:\bopen\b|తెరువు)", raw, re.IGNORECASE)) and not wants_read
        # Extract meaningful file keywords (e.g., 'certificate', 'aadhaar', 'marksheet', 'hall ticket')
        f_toks = [
            t for t in re.findall(r"[A-Za-z\u0C00-\u0C7F0-9_-]{3,}", raw)
            if t.lower() not in {
                "naa", "ekkada", "undo", "undhi", "undi", "choodu", "chudu", "open", "cheyyi", "cheyyali",
                "find", "search", "share", "send", "chesina", "download", "downloaded", "file", "document",
                "please", "naku", "naaku", "my", "this",
            }
        ]
        f_query = " ".join(f_toks[:4]) or "latest"
        ftype = "pdf" if "pdf" in raw.lower() else ("photo" if any(k in raw.lower() for k in ("photo", "pic", "image", "ఫోటో")) else "")
        if wants_share:
            # Check if recipient is missing ("Ee document share cheyyali" without person name!)
            has_tgt = bool(re.search(r"(?:కి|కు|ki|ku|\bto\b|\bwith\b)\s*[A-Za-z\u0C00-\u0C7F]{2,}", raw, re.IGNORECASE))
            if not has_tgt:
                return RequestUnderstanding(
                    user_goal="share_document",
                    domain="files",
                    operation="share",
                    target_application="Files / WhatsApp",
                    entities={"file_query": f_query, "file_type": ftype},
                    missing_information=["recipient"],
                    requires_clarification=True,
                    clarification_question="ఈ డాక్యుమెంట్‌ను ఎవరికి వాట్సాప్ లేదా షేర్ ద్వారా పంపమంటారు?" if is_te else "Who would you like to share this document with?",
                    risk_level="MEDIUM",
                    requires_confirmation=True,
                    expected_outcome="file_shared_with_confirmation",
                    suggested_intent="SHARE_FILE_WHATSAPP",
                    confidence=0.90,
                ).validate()
        else:
            return RequestUnderstanding(
                user_goal="find_document",
                domain="files",
                operation="read" if wants_read else ("open" if wants_open else "search"),
                target_application="My Files",
                entities={"file_query": f_query, "file_type": ftype, "mode": "read" if wants_read else ("open" if wants_open else "find")},
                expected_outcome="matching_file_found_or_opened",
                suggested_intent="FIND_AND_OPEN_FILE",
                confidence=0.90,
            ).validate()

    # 9. Self-Location Check ("Nenu ekkada unna?") -> Honest explanation + open Maps My Location
    if _SELF_LOCATION_RE.search(raw):
        return RequestUnderstanding(
            user_goal="check_current_location",
            domain="navigation",
            operation="locate",
            target_application="Maps",
            entities={"destination_query": "my location", "nearby": True},
            expected_outcome="maps_current_location_shown",
            suggested_intent="OPEN_APP",
            confidence=0.89,
        ).validate()

    # 10. Incomplete Travel Goal ("Naaku Palakollu vellali") -> Ask Train vs Bus vs Maps!
    inc_m = _INCOMPLETE_TRAVEL_RE.match(raw)
    if inc_m and not _RAIL_CUE_RE.search(raw):
        dest_sp = _clean_place_phrase(inc_m.group("dest"))
        if dest_sp:
            return RequestUnderstanding(
                user_goal="plan_travel",
                domain="travel",
                operation="clarify",
                entities={"destination": {"spoken_name": dest_sp, "resolved_name": None, "station_code": None}},
                missing_information=["travel_mode_choice"],
                requires_clarification=True,
                ambiguity_candidates=["Train", "Bus", "Google Maps"],
                clarification_question=(
                    f"{dest_sp} కి ట్రైన్ లో వెళ్ళాలనుకుంటున్నారా, బస్సు లోనా, లేక గూగుల్ మ్యాప్స్ దారి చూపించాలా?"
                    if is_te
                    else f"Would you like to go to {dest_sp} by train, by bus, or navigate using Google Maps?"
                ),
                expected_outcome="clarified_travel_mode",
                suggested_intent="SEMANTIC_TRAVEL_PLAN",
                confidence=0.88,
            ).validate()

    # 11. Optional LLM Semantic Analysis when genuinely ambiguous & Gemini configured
    if llm_client is not None and hasattr(llm_client, "is_configured") and llm_client.is_configured():
        # Only invoke LLM when deterministic semantics didn't yield an unambiguous route
        llm_u = _semantic_llm_understand(raw, norm, inventory_catalog, llm_client, is_te)
        if llm_u is not None:
            return llm_u

    return RequestUnderstanding(
        user_goal="general_or_delegate",
        domain="general",
        operation="process",
        entities={"raw_text": raw, "masked_text": masked_text},
        confidence=0.45,
        reasoning_source="semantic_deterministic",
    ).validate()


def _semantic_llm_understand(
    raw: str,
    norm: str,
    inventory_catalog: list[dict[str, Any]] | None,
    llm_client: Any,
    is_te: bool,
) -> RequestUnderstanding | None:
    """Use configured Gemini Flash-Lite ONLY when deterministic semantic extraction needs deep reasoning."""
    app_names = [str(a.get("display_name", "")) for a in (inventory_catalog or [])[:30] if a.get("display_name")]
    sys_prompt = (
        "You are Dhwani's Semantic Understanding Engine for Telugu/English users.\n"
        "Analyze meaning holistically — NEVER trigger Google Maps just because an app name or question contains 'where' or 'to'.\n"
        "Return STRICT JSON:\n"
        "{\n"
        '  "user_goal": "short_snake_case",\n'
        '  "domain": "railway|bus|navigation|communication|media|files|device|apps|knowledge|general",\n'
        '  "operation": "open|search|read|send|share|play|book|track|navigate|explain|change|cancel|call",\n'
        '  "target_application": "app display name or null",\n'
        '  "entities": {},\n'
        '  "missing_information": [],\n'
        '  "requires_clarification": false,\n'
        '  "clarification_question": "short simple Telugu/English question or null",\n'
        '  "requires_confirmation": false,\n'
        '  "risk_level": "LOW|MEDIUM|HIGH",\n'
        '  "confidence": 0.0\n'
        "}"
    )
    payload = {"utterance": raw, "normalized": norm, "installed_apps_sample": app_names}
    resp = llm_client.generate_json(
        system_prompt=sys_prompt,
        user_prompt=json.dumps(payload, ensure_ascii=False),
        max_output_tokens=260,
        temperature=0.1,
    )
    if not getattr(resp, "ok", False) or not isinstance(getattr(resp, "parsed_json", None), dict):
        return None
    d = resp.parsed_json
    try:
        return RequestUnderstanding(
            user_goal=str(d.get("user_goal") or "general_query"),
            domain=str(d.get("domain") or "general"),
            operation=str(d.get("operation") or "explain"),
            target_application=str(d["target_application"]) if d.get("target_application") else None,
            entities=d.get("entities") if isinstance(d.get("entities"), dict) else {},
            missing_information=[str(x) for x in (d.get("missing_information") or [])],
            requires_clarification=bool(d.get("requires_clarification", False)),
            clarification_question=str(d["clarification_question"]) if d.get("clarification_question") else None,
            requires_confirmation=bool(d.get("requires_confirmation", False)),
            risk_level=str(d.get("risk_level") or "LOW").upper(),
            confidence=float(d.get("confidence", 0.75)),
            reasoning_source="llm_semantic",
        ).validate()
    except Exception:
        return None

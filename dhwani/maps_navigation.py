"""API-free Google Maps Android integration for Dhwani.

Uses only the installed Google Maps Android application (`com.google.android.apps.maps`),
documented Android View/Navigation URIs, ADB package/setting diagnostics, and
GenericUIEngine / multimodal UI inspection. Does NOT call or require any paid
Google Maps Platform APIs, API keys, or external routing endpoints.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
import shlex
import time
from typing import Any
import urllib.parse


DEFAULT_MAPS_PACKAGE = "com.google.android.apps.maps"


class MapsErrorCode(str, Enum):
    """Explicit failure and boundary states for API-free Maps execution."""

    MAPS_NOT_INSTALLED = "MAPS_NOT_INSTALLED"
    MAPS_DISABLED = "MAPS_DISABLED"
    LOCATION_DISABLED = "LOCATION_DISABLED"
    LOCATION_PERMISSION_DENIED = "LOCATION_PERMISSION_DENIED"
    DEVICE_OFFLINE = "DEVICE_OFFLINE"
    DEVICE_LOCKED = "DEVICE_LOCKED"
    SEARCH_NO_RESULTS = "SEARCH_NO_RESULTS"
    SEARCH_AMBIGUOUS = "SEARCH_AMBIGUOUS"
    UI_EXTRACTION_FAILED = "UI_EXTRACTION_FAILED"
    NAVIGATION_START_BUTTON_NOT_FOUND = "NAVIGATION_START_BUTTON_NOT_FOUND"
    ROUTE_PREVIEW_ONLY = "ROUTE_PREVIEW_ONLY"
    NAVIGATION_HANDOFF_FAILED = "NAVIGATION_HANDOFF_FAILED"
    NAVIGATION_CANCELLED_BY_USER = "NAVIGATION_CANCELLED_BY_USER"
    USER_DISAMBIGUATION_REQUIRED = "USER_DISAMBIGUATION_REQUIRED"
    TALKBACK_AUDIO_CONFLICT_RISK = "TALKBACK_AUDIO_CONFLICT_RISK"


MAPS_REQUEST_KINDS = {
    "nearby_category",
    "nearby_named",
    "explicit_destination",
    "locality_destination",
    "landmark_search",
    "directions_to_known",
    "change_travel_mode",
    "alternate_option",
    "navigation_status",
    "cancel_navigation",
}

TRAVEL_MODES: dict[str, str] = {
    "driving": "d",
    "walking": "w",
    "bicycling": "b",
    "two_wheeler": "l",
    "transit": "r",
}

_MODE_TELUGU_LABELS: dict[str, str] = {
    "driving": "కారు / ఆటో",
    "walking": "నడక దారి",
    "two_wheeler": "బైక్",
    "bicycling": "సైకిల్",
    "transit": "బస్సు / ట్రైన్ / మెట్రో",
}

# Canonical category synonyms (Telugu native, Tenglish, Hindi, English).
# Used ONLY for clarifying generic category searches ("ఆసుపత్రి" -> "hospital");
# never blocks arbitrary named places/landmarks/localities.
_CATEGORY_ALIASES: tuple[tuple[str, str, str], ...] = (
    (r"(?:గవర్నమెంట్\s*హాస్పిటల్|ప్రభుత్వ\s*ఆసుపత్రి|సర్కారి\s*ఆసుపత్రి|सरकारी\s*अस्पताल|government\s+hospital|govt\s+hospital)", "government hospital", "ప్రభుత్వ ఆసుపత్రి"),
    (r"(?:ఆసుపత్రి|ఆస్పత్రి|దావఖానా|హాస్పిటల్|హోస్పిటల్|దావాఖానా|దవాఖానా|अस्पताल|हॉस्पिटल|மருத்துவமனை|ಆಸ್ಪತ್ರೆ|aaspataal|aaspitri|asupatri|davakhana|daavakhana|hospitals?)", "hospital", "ఆసుపత్రి"),
    (r"(?:మందుల\s*షాప్|మందుల\s*దుకాణం|మెడికల్\s*షాప్|మెడికల్\s*స్టోర్|ఫార్మసీ|దవాఖానా\s*షాప్|दवा\s*की\s*दुकान|मेडिकल\s*स्टोर|केमिस्ट|pharmacy|medical\s+shop|medical\s+store|chemist|drug\s*store)", "pharmacy", "మెడికల్ షాప్"),
    (r"(?:రైల్వే\s*స్టేషన్|రైల్వేస్టేషన్|ట్రైన్\s*స్టేషన్|रेलवे\s*स्टेशन|railway\s+station|train\s+station)", "railway station", "రైల్వే స్టేషన్"),
    (r"(?:మెట్రో\s*స్టేషన్|మెట్రో|मेट्रो\s*स्टेशन|metro\s+station)", "metro station", "మెట్రో స్టేషన్"),
    (r"(?:బస్\s*స్టాండ్|బస్టాండ్|బస్\s*స్టాప్|బస్టాప్|बस\s*स्टैंड|बस\s*स्टॉप|bus\s+stand|bus\s+stop|bus\s+station)", "bus stand", "బస్ స్టాండ్"),
    (r"(?:ఏటీఎం|ఎటిఎం|ఎటిఎమ్|एटीएम|atms?)", "atm", "ఏటీఎం"),
    (r"(?:పెట్రోల్\s*బంక్|పెట్రోల్\s*పంప్|పెట్రోల్\s*పంపు|डीजल|पेट्रोल\s*पंप|petrol\s+pump|petrol\s+bunk|gas\s+station|fuel\s+station)", "petrol pump", "పెట్రోల్ బంక్"),
    (r"(?:పోలీస్\s*స్టేషన్|పోలీస్\s*చౌకీ|पुलिस\s*स्टेशन|police\s+station)", "police station", "పోలీస్ స్టేషన్"),
    (r"(?:బ్యాంకు|బ్యాంక్|बैंक|banks?)", "bank", "బ్యాంక్"),
    (r"(?:గుడి|ఆలయం|దేవాలయం|मंदिर|temples?|mandir)", "temple", "గుడి"),
    (r"(?:రెస్టారెంట్|భోజన\s*హోటల్|టిఫిన్\s*సెంటర్|హోటల్|होटल|रेस्टोरेंट|restaurants?|tiffin\s+center|eatery|dhaba)", "restaurant", "హోటల్"),
    (r"(?:కిరాణా\s*షాప్|కిరాణా\s*దుకాణం|కిరాణా|సూపర్\s*మార్కెట్|किराना|kirana\s+store|grocery\s+store|supermarket)", "grocery store", "కిరాణా షాప్"),
    (r"(?:ఎయిర్\s*పోర్ట్|విమానాశ్రయం|एयरपोर्ट|airport)", "airport", "విమానాశ్రయం"),
    (r"(?:క్లినిక్|చిన్న\s*ఆసుపత్రి|ప్రాథమిక\s*ఆరోగ్య\s*కేంద్రం|primary\s+health\s+cent(?:er|re)|phc|clinic)", "clinic", "క్లినిక్"),
)

_RURAL_CATEGORY_FALLBACKS: dict[str, list[str]] = {
    "government hospital": ["hospital near me", "primary health center", "clinic"],
    "primary health center": ["government hospital", "hospital", "clinic"],
    "hospital": ["clinic", "government hospital", "medical shop"],
    "pharmacy": ["medical store", "chemist", "clinic"],
    "atm": ["bank", "bank atm"],
    "bus stand": ["bus stop", "rtc bus stand"],
    "grocery store": ["supermarket", "kirana store"],
}

_MODE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?:కాలినడకన|నడిచి|నడవాలి|నడక|నడుస్తూ|पैदल|चलकर|on\s+foot|\bwalk(?:ing)?\b|\bby\s+walk\b)", "walking"),
    (r"(?:టూ\s*వీలర్|బైక్|స్కూటీ|స్కూటర్|మోటార్\s*సైకిల్|बाइक|स्कूटर|two\s*wheeler|\bbike\b|\bscooter\b|\bmotorcycle\b)", "two_wheeler"),
    (r"(?:సైకిల్|సైకిల్\s*మీద|साइकिल|\bbicycle\b|\bcycling\b|\bbicycling\b|\bcycle\b)", "bicycling"),
    (r"(?:బస్సు|బస్\s*లో|ట్రైన్\s*లో|రైలు|మెట్రో\s*లో|పబ్లిక్\s*ట్రాన్స్\s*పోర్ట్|बस\s*से|ट्रेन\s*से|मेट्रो\s*से|\btransit\b|\bpublic\s+transport\b|\bby\s+bus\b|\bby\s+train\b|\bby\s+metro\b)", "transit"),
    (r"(?:కారు|కార్\s*లో|ఆటో|టాక్సీ|క్యాబ్|డ్రైవింగ్|कार\s*से|ऑटो\s*से|\bcar\b|\bauto\b|\bcab\b|\bdriving\b|\bdrive\b)", "driving"),
)

_NEARBY_RE = re.compile(
    r"(?:నాకు\s*దగ్గరలో|నా\s*దగ్గరలో|ఇక్కడ\s*దగ్గరలో|దగ్గరలో|దగ్గరగా|సమీపంలో|పక్కన|చుట్టుపక్కల|చుట్టూ|"
    r"पास\s*में|नजदीक|मेरे\s*पास|आस\s*पास|"
    r"அருகில்|பக்கத்தில்|ಹತ್ತಿರ|അടുത്ത്|কাছে|"
    r"\bdaggara(?:lo)?\b|\bdaggera(?:lo)?\b|\bpakkana\b|\bsameepamlo\b|"
    r"\bnear\s+me\b|\bnearby\b|\bnearest\b|\bclosest\b|\baround\s+here\b|\baround\s+me\b)",
    re.IGNORECASE,
)

_NAVIGATE_VERB_RE = re.compile(
    r"(?:దారి\s*చూపించు|దారి\s*చెప్పు|రూట్\s*చూపించు|రూట్\s*పెట్టు|తీసుకెళ్ళు|తీసుకెళ్ళండి|వెళ్ళాలి|వెళ్ళడం\s*ఎలా|ఎలా\s*వెళ్ళాలి|"
    r"నావిగేట్\s*చెయ్యి|నావిగేషన్\s*స్టార్ట్|నావిగేషన్\s*మొదలుపెట్టు|నావిగేషన్|డైరెక్షన్స్|"
    r"रास्ता\s*दिखाओ|नेविगेट\s*करो|दिशा\s*बताओ|कैसे\s*जाएं|"
    r"\bdaari\b|\brout[e]?\b|\bdirections?\b|\bnavigat(?:e|ion)\b|\btake\s+me\b|\bguide\s+me\b|\bhow\s+(?:to|do\s+i)\s+(?:go|reach|get)\b)",
    re.IGNORECASE,
)

_SEARCH_VERB_RE = re.compile(
    r"(?:చూపించు|చూపించండి|వెతుకు|వెతకండి|ఎక్కడ\s*ఉంది|ఎక్కడ\s*ఉందో|ఎక్కడ|గురించి\s*చూడు|తెలియజేయి|"
    r"दिखाओ|खोजो|कहाँ\s*है|ढूंढो|"
    r"\bchupinchu\b|\bchupinchandi\b|\bekkada\b|\bfind\b|\bsearch\b|\blocate\b|\bshow(?:\s+me)?\b|\bwhere\s+is\b|\blook\s+for\b)",
    re.IGNORECASE,
)

_MAPS_CONTEXT_RE = re.compile(
    r"(?:గూగుల్\s*మ్యాప్స్|మ్యాప్స్|मैप्स|google\s*maps|\bmaps\b)",
    re.IGNORECASE,
)

_OPEN_NOW_RE = re.compile(
    r"(?:ఇప్పుడు\s*తెరిచి\s*ఉన్న|తెరిచి\s*ఉన్న|ఓపెన్\s*ఉన్న|24\s*గంటలు|अभी\s*खुला|\bopen\s+now\b|\bcurrently\s+open\b|\b24\s*hours?\b)",
    re.IGNORECASE,
)

_CANCEL_NAV_RE = re.compile(
    r"(?:నావిగేషన్\s*(?:ఆపేయి|ఆపు|క్యాన్సిల్|బంద్)|మ్యాప్స్\s*ఆపేయి|దారి\s*ఆపేయి|"
    r"नेविगेशन\s*(?:रोको|बंद\s*करो)|"
    r"\b(?:stop|cancel|exit|end|quit)\s+(?:navigation|directions|route|maps\s+navigation)\b)",
    re.IGNORECASE,
)

_NAV_STATUS_RE = re.compile(
    r"(?:ఎంత\s*దూరం|ఎంత\s*టైమ్|ఇంకా\s*ఎంత\s*సమయం|ఎక్కడికి\s*వెళ్తున్నాం|మళ్ళీ\s*చెప్పు|"
    r"कितनी\s*दूर|कितना\s*टाइम|"
    r"\b(?:how\s+far|eta|remaining\s+time|where\s+are\s+we\s+going|repeat\s+directions|navigation\s+status|current\s+turn)\b)",
    re.IGNORECASE,
)

_ALTERNATE_OPTION_RE = re.compile(
    r"(?:వేరే\s*(?:దారి|ఆప్షన్|చూపించు)|ఇంకో\s*(?:దారి|ఆప్షన్|చూపించు|ఆసుపత్రి|షాప్)|తర్వాతిది|నెక్స్ట్\s*ఆప్షన్|"
    r"दूसरा\s*रास्ता|कोई\s*और|"
    r"\b(?:alternate|other|next|different)\s+(?:route|option|place|hospital|shop|one)\b)",
    re.IGNORECASE,
)

_ORDINAL_PATTERNS: tuple[tuple[str, int], ...] = (
    (r"(?:మొదటిది|మొదటి|ఫస్ట్|पहला|पहले\s*वाला|\bfirst(?:\s+one)?\b|\bnumber\s*(?:1|one)\b|\boption\s*1\b|^1$)", 1),
    (r"(?:రెండోది|రెండవది|రెండో|సెకండ్|दूसरा|दूसरे\s*वाला|\bsecond(?:\s+one)?\b|\bnumber\s*(?:2|two)\b|\boption\s*2\b|^2$)", 2),
    (r"(?:మూడోది|మూడవది|మూడో|థర్డ్|तीसरा|तीसरे\s*वाला|\bthird(?:\s+one)?\b|\bnumber\s*(?:3|three)\b|\boption\s*3\b|^3$)", 3),
    (r"(?:నాలుగోది|నాల్గవది|ఫోర్త్|\bfourth(?:\s+one)?\b|\bnumber\s*(?:4|four)\b|\boption\s*4\b|^4$)", 4),
)

_TELUGU_STOP_WORDS_RE = re.compile(
    r"(?:గూగుల్\s*మ్యాప్స్\s*లో|గూగుల్\s*మ్యాప్స్|మ్యాప్స్\s*లో|మ్యాప్స్|"
    r"దయచేసి|కొంచెం|జరా|నాకు|మనకి|ఇక్కడ|ఉన్న|ఉంది|ఉందో|"
    r"కోసం|గురించి|లోకి|లో|పై|వరకు|దారిలో|దారి|ద్వారా|"
    r"వెళ్ళాలి|వెళ్ళడం|వెళ్దాం|వెళదాం|వెళ్ళదాం|వెళ్తున్నాం|ఎలా|ఎక్కడ|"
    r"వల్ల|కావాలి|అవసరం|చెయ్యి|చేయి|చేయండి|చెప్పు|చెప్పండి|"
    r"తీసుకెళ్ళు|తీసుకెళ్ళండి|చూపించు|చూపించండి|వెతుకు|వెతకండి|పెట్టు|మొదలుపెట్టు|స్టార్ట్|"
    r"\bin\s+google\s+maps\b|\bon\s+google\s+maps\b|\bgoogle\s+maps\b|\bmaps\b|"
    r"\bplease\b|\bme\b|\bi\s+want\s+to\s+go\b|\bhow\s+to\s+go\b|\bfind\b|\bsearch(?:\s+for)?\b|"
    r"\bshow(?:\s+me)?\b|\bdirections?\s+to\b|\bnavigate\s+to\b|\btake\s+me\s+to\b|\broute\s+to\b|"
    r"\bswitch\s+to\b|\bchange\s+to\b|\bby\b|\blo\b|\bveldam\b|\bto\b|\bfor\b)",
    re.IGNORECASE,
)


def normalize_travel_mode(text: str) -> tuple[str, bool]:
    """Detect requested Google Maps travel mode from multilingual text."""
    raw = (text or "").strip()
    if not raw:
        return "driving", False
    for pat, mode in _MODE_PATTERNS:
        if re.search(pat, raw, re.IGNORECASE):
            return mode, True
    return "driving", False


def build_search_uri(query: str, prefer_https: bool = False) -> str:
    """Build a purely API-free Android intent URI for Google Maps search."""
    cleaned = re.sub(r"\s+", " ", (query or "")).strip()
    if not cleaned:
        raise ValueError("Search query cannot be empty.")
    encoded = urllib.parse.quote(cleaned, safe="")
    if prefer_https:
        return f"https://www.google.com/maps/search/?api=1&query={encoded}"
    return f"geo:0,0?q={encoded}"


def build_navigation_uri(
    destination: str,
    travel_mode: str = "driving",
    prefer_https: bool = False,
) -> str:
    """Build an API-free Android intent URI for Google Maps navigation."""
    cleaned = re.sub(r"\s+", " ", (destination or "")).strip()
    if not cleaned:
        raise ValueError("Navigation destination cannot be empty.")
    mode = travel_mode if travel_mode in TRAVEL_MODES else "driving"
    encoded = urllib.parse.quote(cleaned, safe="")

    # `google.navigation:` natively supports d/w/b/l; use universal https for transit or explicit HTTPS preference.
    if prefer_https or mode == "transit":
        return (
            f"https://www.google.com/maps/dir/?api=1"
            f"&destination={encoded}&travelmode={mode}&dir_action=navigate"
        )
    mode_code = TRAVEL_MODES[mode]
    return f"google.navigation:q={encoded}&mode={mode_code}"


def build_directions_preview_uri(
    destination: str,
    travel_mode: str = "driving",
    origin: str | None = None,
) -> str:
    """Build an API-free Google Maps route preview URI (no Turn-by-Turn auto-launch)."""
    cleaned = re.sub(r"\s+", " ", (destination or "")).strip()
    if not cleaned:
        raise ValueError("Destination cannot be empty.")
    mode = travel_mode if travel_mode in TRAVEL_MODES else "driving"
    encoded_dest = urllib.parse.quote(cleaned, safe="")
    uri = f"https://www.google.com/maps/dir/?api=1&destination={encoded_dest}&travelmode={mode}"
    if origin and origin.strip():
        uri += f"&origin={urllib.parse.quote(origin.strip(), safe='')}"
    return uri


def _strip_telugu_case_suffixes(text: str) -> str:
    """Trim common Telugu dative/locative postpositions cleanly from destination names."""
    out = re.sub(r"\s+", " ", (text or "")).strip()
    # Attached suffixes like అపోలోకి -> అపోలో, కొండాపూర్‌కి -> కొండాపూర్
    out = re.sub(r"([^\s\d]{2,})(?:కి|కు|లో|లోని|వద్ద|దగ్గర)(?=\s|$)", r"\1", out)
    # Separated Romanized dative markers ("Apollo ki", "Charminar ku")
    out = re.sub(r"\b([A-Za-z0-9]{2,})\s+(?:ki|ku|ko|lo|nundi|kelli)\b", r"\1", out, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", out).strip(" ,.!?-")


@dataclass
class LocationRequest:
    """Structured parsed representation of any natural Maps / location utterance."""

    matched: bool = False
    intent_name: str = ""
    request_kind: str = ""
    raw_text: str = ""
    destination_query: str = ""
    search_query: str = ""
    category: str = ""
    category_te: str = ""
    nearby: bool = False
    travel_mode: str = "driving"
    travel_mode_explicit: bool = False
    open_now_filter: bool = False
    candidate_index: int | None = None
    control_action: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "matched": self.matched,
            "intent_name": self.intent_name,
            "request_kind": self.request_kind,
            "raw_text": self.raw_text,
            "destination_query": self.destination_query,
            "search_query": self.search_query,
            "category": self.category,
            "category_te": self.category_te,
            "nearby": self.nearby,
            "travel_mode": self.travel_mode,
            "travel_mode_explicit": self.travel_mode_explicit,
            "open_now_filter": self.open_now_filter,
            "candidate_index": self.candidate_index,
            "control_action": self.control_action,
            "confidence": round(self.confidence, 3),
        }


def parse_location_request(
    raw_text: str,
    normalized_text: str = "",
    has_pending_candidates: bool = False,
    has_active_destination: bool = False,
    inventory_catalog: list[dict[str, Any]] | None = None,
) -> LocationRequest:
    """Extract general structured location & navigation intent without hardcoded POI lists."""
    raw = re.sub(r"\s+", " ", (raw_text or "")).strip()
    norm = re.sub(r"\s+", " ", (normalized_text or "")).strip()
    combined = f"{raw} {norm}".strip()
    if not raw:
        return LocationRequest()

    # Guard against isolated keyword hijacks inside app titles, train tracking, or file queries!
    if not has_pending_candidates and not has_active_destination:
        from dhwani.semantic_understanding import extract_app_mentions
        mentions, masked_raw = extract_app_mentions(raw, inventory_catalog=inventory_catalog)
        non_maps = [m for m in mentions if "map" not in (m["display_name"] + m["package_name"]).lower()]
        if non_maps:
            return LocationRequest(raw_text=raw)
        # Do not hijack live train status or document lookup as Maps!
        if re.search(r"(?:\btrains?\b|\bpnr\b|\birctc\b|\bixigo\b|ట్రైన్|రైలు)", raw, re.IGNORECASE) and not re.search(
            r"(?:\broute\b|\bdirections?\b|దారి|రూట్|\bnear\s+me\b|దగ్గరలో|నడిచి)", masked_raw, re.IGNORECASE
        ):
            return LocationRequest(raw_text=raw)
        if re.search(r"(?:\bcertificate\b|\bdocument\b|\bpdf\b|\bfile\b|\bdownloaded\b|ఫైల్|డాక్యుమెంట్)", raw, re.IGNORECASE):
            return LocationRequest(raw_text=raw)

    travel_mode, mode_explicit = normalize_travel_mode(raw)
    open_now = bool(_OPEN_NOW_RE.search(raw))
    nearby = bool(_NEARBY_RE.search(raw))

    # 1. Explicit navigation stop / cancel
    if _CANCEL_NAV_RE.search(raw):
        return LocationRequest(
            matched=True,
            intent_name="MAPS_NAVIGATION_CONTROL",
            request_kind="cancel_navigation",
            raw_text=raw,
            control_action="cancel",
            travel_mode=travel_mode,
            travel_mode_explicit=mode_explicit,
            confidence=0.95,
        )

    # 2. Navigation status / ETA / repeat instructions
    if _NAV_STATUS_RE.search(raw) and (has_active_destination or _MAPS_CONTEXT_RE.search(raw) or "దూరం" in raw or "eta" in raw.lower() or "directions" in raw.lower()):
        return LocationRequest(
            matched=True,
            intent_name="MAPS_NAVIGATION_CONTROL",
            request_kind="navigation_status",
            raw_text=raw,
            control_action="status",
            travel_mode=travel_mode,
            travel_mode_explicit=mode_explicit,
            confidence=0.90,
        )

    # 3. Candidate ordinal selection during active Maps disambiguation
    if has_pending_candidates:
        for pat, idx in _ORDINAL_PATTERNS:
            if re.search(pat, raw, re.IGNORECASE):
                return LocationRequest(
                    matched=True,
                    intent_name="SELECT_MAPS_CANDIDATE",
                    request_kind="directions_to_known",
                    raw_text=raw,
                    candidate_index=idx,
                    travel_mode=travel_mode,
                    travel_mode_explicit=mode_explicit,
                    confidence=0.94,
                )

    # 4. Alternate option / route follow-up
    if _ALTERNATE_OPTION_RE.search(raw) and (has_pending_candidates or has_active_destination or _MAPS_CONTEXT_RE.search(raw)):
        return LocationRequest(
            matched=True,
            intent_name="MAPS_NAVIGATION_CONTROL",
            request_kind="alternate_option",
            raw_text=raw,
            control_action="alternate",
            travel_mode=travel_mode,
            travel_mode_explicit=mode_explicit,
            confidence=0.88,
        )

    # 5. Travel mode change with no new place name
    cleaned_for_place = raw
    for pat, _ in _MODE_PATTERNS:
        cleaned_for_place = re.sub(pat, " ", cleaned_for_place, flags=re.IGNORECASE)
    cleaned_for_place = _NEARBY_RE.sub(" ", cleaned_for_place)
    cleaned_for_place = _OPEN_NOW_RE.sub(" ", cleaned_for_place)
    cleaned_for_place = _NAVIGATE_VERB_RE.sub(" ", cleaned_for_place)
    cleaned_for_place = _SEARCH_VERB_RE.sub(" ", cleaned_for_place)
    cleaned_for_place = _TELUGU_STOP_WORDS_RE.sub(" ", cleaned_for_place)
    cleaned_for_place = _strip_telugu_case_suffixes(cleaned_for_place)

    if mode_explicit and not cleaned_for_place and (has_active_destination or has_pending_candidates):
        return LocationRequest(
            matched=True,
            intent_name="MAPS_CHANGE_MODE",
            request_kind="change_travel_mode",
            raw_text=raw,
            travel_mode=travel_mode,
            travel_mode_explicit=True,
            confidence=0.92,
        )

    # Guard: bare "open google maps" / "గూగుల్ మ్యాప్స్ తెరువు" with NO query must stay OPEN_APP!
    has_nav_verb = bool(_NAVIGATE_VERB_RE.search(raw))
    has_search_verb = bool(_SEARCH_VERB_RE.search(raw))

    matched_cat = ""
    matched_cat_te = ""
    for pat, cat_en, cat_te in _CATEGORY_ALIASES:
        if re.search(pat, raw, re.IGNORECASE):
            matched_cat = cat_en
            matched_cat_te = cat_te
            break

    # Bail out early if non-location request (e.g. just "open google maps" or "open youtube")
    is_where_question = bool(re.search(r"(?:ఎక్కడ\s*ఉంది|ఎక్కడ\s*ఉందో|\bwhere\s+is\b|\blocate\b)", raw, re.IGNORECASE))
    if not nearby and not has_nav_verb and not matched_cat and not is_where_question:
        if not (has_search_verb and _MAPS_CONTEXT_RE.search(raw)) and not re.search(
            r"\b(?:directions|navigate|route|nearest|nearby)\b", combined, re.IGNORECASE
        ):
            return LocationRequest(raw_text=raw)

    # Extract residual freeform place/landmark text beyond generic category words
    residual = cleaned_for_place
    for pat, _, _ in _CATEGORY_ALIASES:
        residual = re.sub(pat, " ", residual, flags=re.IGNORECASE)
    residual = re.sub(r"\s+", " ", residual).strip(" ,.!?-")

    # Build clean Maps query string preserving freeform locality / proper nouns!
    if residual and matched_cat:
        # Named place inside a category OR locality + category (e.g. "Apollo hospital", "Madhapur hospital")
        # Keep the user's phrasing cleanly mapped when Telugu category word appeared
        if re.search(r"[\u0c00-\u0c7f]", cleaned_for_place):
            destination_query = f"{residual} {matched_cat}".strip()
        else:
            destination_query = cleaned_for_place
        request_kind = "nearby_named" if nearby else ("locality_destination" if has_nav_verb else "landmark_search")
    elif matched_cat:
        destination_query = matched_cat
        request_kind = "nearby_category" if (nearby or not has_nav_verb) else "nearby_category"
        if not nearby and has_nav_verb:
            # Asking "ఆసుపత్రికి దారి చూపించు" without a specific name is still nearby/category discovery!
            nearby = True
    elif residual:
        destination_query = residual
        if nearby:
            request_kind = "nearby_named"
        elif has_nav_verb:
            request_kind = "directions_to_known"
        else:
            request_kind = "explicit_destination"
    else:
        return LocationRequest(raw_text=raw)

    search_query = destination_query
    if nearby and "near" not in search_query.lower():
        search_query = f"{destination_query} near me"
    if open_now and "open now" not in search_query.lower():
        search_query = f"{search_query} open now"

    # Determine intent name:
    # Ambiguous generic categories MUST search & inspect results first even if user said "దారి చూపించు",
    # UNLESS user gave an explicit destination name AND explicitly asked to navigate / take directions.
    if request_kind in {"nearby_category", "nearby_named"}:
        intent_name = "SEARCH_MAPS_NEARBY"
    elif has_nav_verb and request_kind == "directions_to_known":
        intent_name = "START_MAPS_NAVIGATION"
    elif has_nav_verb:
        intent_name = "START_MAPS_NAVIGATION"
    else:
        intent_name = "SEARCH_MAPS_PLACE"

    return LocationRequest(
        matched=True,
        intent_name=intent_name,
        request_kind=request_kind,
        raw_text=raw,
        destination_query=destination_query,
        search_query=search_query,
        category=matched_cat,
        category_te=matched_cat_te,
        nearby=nearby,
        travel_mode=travel_mode,
        travel_mode_explicit=mode_explicit,
        open_now_filter=open_now,
        confidence=0.90 if (nearby or has_nav_verb or matched_cat) else 0.80,
    )


@dataclass
class MapsEnvironmentReport:
    """Live Android device preflight report for Google Maps & Location."""

    serial: str
    maps_package: str = DEFAULT_MAPS_PACKAGE
    maps_installed: bool = False
    maps_enabled: bool = False
    maps_launchable: bool = False
    location_mode: int | None = None
    location_enabled: bool = False
    fine_location_granted: bool | None = None
    coarse_location_granted: bool | None = None
    talkback_active: bool = False
    accessibility_enabled: bool = False
    enabled_accessibility_services: str = ""
    device_locked: bool = False
    active_user_id: int = 0
    intent_resolved_component: str = ""
    blocker_code: str | None = None
    blocker_message_en: str = ""
    blocker_message_te: str = ""

    @property
    def ready_for_nearby_search(self) -> bool:
        return (
            self.maps_installed
            and self.maps_enabled
            and not self.device_locked
            and self.location_enabled
            and (self.fine_location_granted is not False or self.coarse_location_granted is not False)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "maps_package": self.maps_package,
            "maps_installed": self.maps_installed,
            "maps_enabled": self.maps_enabled,
            "maps_launchable": self.maps_launchable,
            "location_mode": self.location_mode,
            "location_enabled": self.location_enabled,
            "fine_location_granted": self.fine_location_granted,
            "coarse_location_granted": self.coarse_location_granted,
            "talkback_active": self.talkback_active,
            "accessibility_enabled": self.accessibility_enabled,
            "enabled_accessibility_services": self.enabled_accessibility_services,
            "device_locked": self.device_locked,
            "active_user_id": self.active_user_id,
            "intent_resolved_component": self.intent_resolved_component,
            "blocker_code": self.blocker_code,
            "blocker_message_en": self.blocker_message_en,
            "blocker_message_te": self.blocker_message_te,
        }


@dataclass
class MapsCandidate:
    """Structured place candidate extracted strictly from live Google Maps screen."""

    index: int
    name: str
    category: str = ""
    rating: str = ""
    distance_text: str = ""
    travel_time_text: str = ""
    open_status: str = ""
    address_snippet: str = ""
    tap_bounds: tuple[int, int, int, int] | None = None
    directions_bounds: tuple[int, int, int, int] | None = None
    source: str = "accessibility_xml"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "category": self.category,
            "rating": self.rating,
            "distance_text": self.distance_text,
            "travel_time_text": self.travel_time_text,
            "open_status": self.open_status,
            "address_snippet": self.address_snippet,
            "tap_bounds": list(self.tap_bounds) if self.tap_bounds else None,
            "directions_bounds": list(self.directions_bounds) if self.directions_bounds else None,
            "source": self.source,
        }


@dataclass
class MapsScreenState:
    """Classified Google Maps screen state with extracted UI elements and candidates."""

    screen_type: str = "UNKNOWN"  # SEARCH_RESULTS | PLACE_DETAILS | ROUTE_PREVIEW | ACTIVE_NAVIGATION | PERMISSION_DIALOG | LOCATION_OFF_DIALOG | APP_CHOOSER | NO_RESULTS | LOADING | UNKNOWN
    foreground_package: str = ""
    foreground_activity: str = ""
    candidates: list[MapsCandidate] = field(default_factory=list)
    eta_text: str = ""
    distance_text: str = ""
    next_instruction_text: str = ""
    selected_place_name: str = ""
    start_button_bounds: tuple[int, int, int, int] | None = None
    directions_button_bounds: tuple[int, int, int, int] | None = None
    exit_button_bounds: tuple[int, int, int, int] | None = None
    accessibility_quality: str = "unknown"
    raw_lines: list[str] = field(default_factory=list)
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "screen_type": self.screen_type,
            "foreground_package": self.foreground_package,
            "foreground_activity": self.foreground_activity,
            "candidates": [c.to_dict() for c in self.candidates],
            "eta_text": self.eta_text,
            "distance_text": self.distance_text,
            "next_instruction_text": self.next_instruction_text,
            "selected_place_name": self.selected_place_name,
            "start_button_bounds": list(self.start_button_bounds) if self.start_button_bounds else None,
            "directions_button_bounds": list(self.directions_button_bounds) if self.directions_button_bounds else None,
            "exit_button_bounds": list(self.exit_button_bounds) if self.exit_button_bounds else None,
            "accessibility_quality": self.accessibility_quality,
            "error_code": self.error_code,
        }


_MAPS_UI_CHROME_NOISE = {
    "search here", "try gas stations, atms", "search google maps", "directions",
    "start", "call", "save", "share", "overview", "updates", "reviews", "photos",
    "about", "more", "filter", "sort", "open now", "top rated", "re-center",
    "mute", "exit", "steps", "preview", "add stop", "explore", "you", "contribute",
    "clear", "back", "navigate up", "close", "voice search", "layers", "my location",
    "all filters", "nearest", "relevance", "distance", "rating",
    "tickets", "book", "book online", "services", "website", "visit site",
    "sponsored", "about this ad", "more filters", "wheelchair accessible",
    "wheelchair-accessible entrance", "menu", "reserve", "order", "follow",
}

_SPONSORED_AD_RE = re.compile(r"(?:^|\b)(?:sponsored|visit\s+site|about\s+this\s+ad)(?:\b|$)", re.IGNORECASE)

_DISTANCE_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:km|m|mi|ft))\b", re.IGNORECASE)
_DURATION_RE = re.compile(r"\b(\d+\s*(?:hr|hrs|hour|hours|min|mins|minute|minutes|sec)(?:\s+\d+\s*(?:min|mins))?)\b", re.IGNORECASE)
_RATING_RE = re.compile(r"(?:^|\s)([1-5]\.\d)\s*(?:\([\d,kKmM]+\)|★|\bstars?\b)?")
_OPEN_STATUS_RE = re.compile(r"(?:open\s*24\s*hours|open\s*(?:now)?|closes?\s+(?:soon|\d)|closed(?:\s+now)?|opens?\s+\d)", re.IGNORECASE)


def classify_maps_screen_from_elements(
    elements: list[Any],
    foreground_package: str = "",
    foreground_activity: str = "",
    accessibility_quality: str = "high",
) -> MapsScreenState:
    """Classify live Google Maps screen state and extract verified visible candidates."""
    state = MapsScreenState(
        foreground_package=foreground_package,
        foreground_activity=foreground_activity,
        accessibility_quality=accessibility_quality,
    )

    lines: list[str] = []
    start_bounds: tuple[int, int, int, int] | None = None
    directions_bounds: tuple[int, int, int, int] | None = None
    exit_bounds: tuple[int, int, int, int] | None = None

    for el in elements:
        text = (getattr(el, "text", "") or "").strip()
        desc = (getattr(el, "content_desc", "") or "").strip()
        res_id = (getattr(el, "resource_id", "") or "").strip().lower()
        bounds = getattr(el, "bounds", None)
        label = desc if (desc and len(desc) >= len(text)) else text
        if not label and text:
            label = text
        if label:
            lines.append(label)
        if text and text != label:
            lines.append(text)

        t_low = text.lower()
        d_low = desc.lower()
        if bounds and not start_bounds:
            if t_low in {"start", "start navigation"} or d_low in {"start", "start navigation"} or "start_navigation" in res_id or res_id.endswith(":id/start_button"):
                start_bounds = bounds
        if bounds and not directions_bounds:
            if t_low in {"directions", "get directions"} or d_low in {"directions", "get directions"} or "directions_button" in res_id:
                directions_bounds = bounds
        if bounds and not exit_bounds:
            if t_low in {"exit", "exit navigation", "close navigation"} or d_low in {"exit", "exit navigation", "close navigation"} or "nav_exit" in res_id:
                exit_bounds = bounds

    state.raw_lines = lines[:80]
    state.start_button_bounds = start_bounds
    state.directions_button_bounds = directions_bounds
    state.exit_button_bounds = exit_bounds

    joined_low = " | ".join(lines).lower()
    fg_low = (foreground_package or "").lower()

    # Check interrupting system / dialog states BEFORE Maps content
    if "permissioncontroller" in fg_low or "packageinstaller" in fg_low:
        state.screen_type = "PERMISSION_DIALOG"
        state.error_code = MapsErrorCode.LOCATION_PERMISSION_DENIED.value
        return state

    if "resolveractivity" in (foreground_activity or "").lower() or "open with" in joined_low and "just once" in joined_low:
        state.screen_type = "APP_CHOOSER"
        return state

    if any(k in joined_low for k in (
        "for a better experience, turn on device location",
        "turn on location",
        "device location is off",
        "use location?",
        "location services are disabled",
    )):
        state.screen_type = "LOCATION_OFF_DIALOG"
        state.error_code = MapsErrorCode.LOCATION_DISABLED.value
        return state

    if any(k in joined_low for k in (
        "can't find",
        "no results found",
        "didn't find any",
        "check your internet",
        "you're offline",
        "can't connect to maps",
    )):
        state.screen_type = "NO_RESULTS"
        state.error_code = MapsErrorCode.DEVICE_OFFLINE.value if ("offline" in joined_low or "internet" in joined_low) else MapsErrorCode.SEARCH_NO_RESULTS.value
        return state

    # Active Turn-by-Turn Navigation detection
    if exit_bounds or any(k in joined_low for k in ("re-center", "recenter", "exit navigation", "arriving at", "head north", "head south", "head east", "head west", "turn left", "turn right")):
        state.screen_type = "ACTIVE_NAVIGATION"
        dur_m = _DURATION_RE.search(joined_low)
        dist_m = _DISTANCE_RE.search(joined_low)
        if dur_m:
            state.eta_text = dur_m.group(1)
        if dist_m:
            state.distance_text = dist_m.group(1)
        for ln in lines[:12]:
            if any(t in ln.lower() for t in ("head ", "turn ", "keep ", "merge ", "onto ", "towards ")):
                state.next_instruction_text = ln
                break
        return state

    # Route Preview screen (Start + Steps/Preview OR ETA + Start)
    has_preview_markers = any(k in joined_low for k in ("steps", "preview", "add stop", "route options", "fastest route"))
    if start_bounds and (has_preview_markers or directions_bounds is None):
        state.screen_type = "ROUTE_PREVIEW"
        dur_m = _DURATION_RE.search(joined_low)
        dist_m = _DISTANCE_RE.search(joined_low)
        if dur_m:
            state.eta_text = dur_m.group(1)
        if dist_m:
            state.distance_text = dist_m.group(1)
        return state

    # Extract structured place cards from accessible elements
    candidates = _extract_candidates_from_elements(elements)
    state.candidates = candidates

    # Distinguish Place Details vs Search Results List
    if directions_bounds and len(candidates) <= 1:
        state.screen_type = "PLACE_DETAILS"
        if candidates:
            state.selected_place_name = candidates[0].name
        else:
            for ln in lines:
                low = ln.strip().lower()
                if len(ln.strip()) >= 3 and low not in _MAPS_UI_CHROME_NOISE and not low.startswith("search"):
                    state.selected_place_name = ln.strip()
                    break
        return state

    if candidates:
        state.screen_type = "SEARCH_RESULTS"
        return state

    if any(k in joined_low for k in ("searching", "loading route", "finding best route")):
        state.screen_type = "LOADING"
        return state

    return state


def _extract_candidates_from_elements(elements: list[Any], max_items: int = 6) -> list[MapsCandidate]:
    """Extract verified visible place candidates from UIElement list without invention."""
    candidates: list[MapsCandidate] = []
    seen_names: set[str] = set()

    for el in elements:
        clickable = bool(getattr(el, "clickable", False))
        bounds = getattr(el, "bounds", None)
        text = (getattr(el, "text", "") or "").strip()
        desc = (getattr(el, "content_desc", "") or "").strip()
        raw = desc if (desc and len(desc) >= len(text)) else text
        if not raw:
            continue

        # Multi-line or rich content-desc cards in Google Maps list items
        parts = [p.strip() for p in re.split(r"[\n·•|]", raw) if p.strip()]
        head = parts[0] if parts else raw
        head_low = head.lower()

        if len(head) < 3 or len(head) > 90:
            continue
        if _SPONSORED_AD_RE.search(raw):
            continue
        if bounds and bounds[1] < 280 and not (_DISTANCE_RE.search(raw) or _RATING_RE.search(raw)):
            # Skip Google Maps top search input pill
            continue
        if head_low in _MAPS_UI_CHROME_NOISE or head_low.startswith("directions to"):
            continue
        if re.match(r"^\d+(?:\.\d+)?\s*(?:km|m|min|mins|hr|hrs)$", head_low):
            continue
        if re.match(r"^[1-5]\.\d(?:\s*\([\d,]+\))?$", head_low):
            continue
        if not clickable and len(parts) < 2 and not _DISTANCE_RE.search(raw) and not _RATING_RE.search(raw):
            continue

        # Check supporting metadata present strictly within this node's text/desc
        dist_m = _DISTANCE_RE.search(raw)
        dur_m = _DURATION_RE.search(raw)
        rat_m = _RATING_RE.search(raw)
        open_m = _OPEN_STATUS_RE.search(raw)

        # Avoid non-place filter chips (must either have location metadata or plausible multi-word/title text on a card)
        is_chip_like = bounds and (bounds[3] - bounds[1]) <= 145 and not (dist_m or rat_m or open_m)
        if is_chip_like:
            continue

        norm_key = re.sub(r"\s+", " ", head_low)
        if norm_key in seen_names:
            continue
        seen_names.add(norm_key)

        candidates.append(
            MapsCandidate(
                index=len(candidates) + 1,
                name=head,
                rating=rat_m.group(1) if rat_m else "",
                distance_text=dist_m.group(1) if dist_m else "",
                travel_time_text=dur_m.group(1) if dur_m else "",
                open_status=open_m.group(0) if open_m else "",
                tap_bounds=bounds,
            )
        )
        if len(candidates) >= max_items:
            break

    return candidates


def build_accessible_safety_note(travel_mode: str, language: str, accessibility_mode: str = "standard", talkback_active: bool = False) -> str:
    """Provide honest, concise Telugu/English guidance for low-vision & walking users."""
    needs_extra = talkback_active or accessibility_mode in {"elderly", "low_vision"} or travel_mode == "walking"
    if not needs_extra:
        return ""
    if language.startswith("en"):
        if travel_mode == "walking":
            return "Listen carefully to Google Maps walking voice guidance and stay alert for traffic, crossings, and obstacles."
        return "Google Maps voice guidance will run on your phone."
    if travel_mode == "walking":
        return "గూగుల్ మ్యాప్స్ నడక వాయిస్ సూచనలను వింటూ, రోడ్డు మరియు ట్రాఫిక్‌ను జాగ్రత్తగా గమనించండి."
    return "ఫోన్‌లో గూగుల్ మ్యాప్స్ వాయిస్ సూచనలు వస్తాయి."


class MapsNavigator:
    """High-level coordinator for API-free Google Maps inspection, search, disambiguation & navigation."""

    def __init__(self, adb_service: Any, ui_engine: Any = None):
        self.adb = adb_service
        self.ui_engine = ui_engine

    def inspect_environment(
        self,
        serial: str,
        sample_uri: str = "geo:0,0?q=hospital",
    ) -> MapsEnvironmentReport:
        """Inspect device Maps package, permissions, location_mode, TalkBack, and lock state via ADB."""
        report = MapsEnvironmentReport(serial=serial)
        if not serial:
            report.blocker_code = MapsErrorCode.NAVIGATION_HANDOFF_FAILED.value
            report.blocker_message_en = "No Android device connected."
            report.blocker_message_te = "ఆండ్రాయిడ్ ఫోన్ కనెక్ట్ కాలేదు."
            return report

        # 1. Dynamic app inventory resolution (no hard failure on OEM builds)
        inv = self.adb.inventory.get_inventory(serial)
        pkg = DEFAULT_MAPS_PACKAGE
        rec = inv.packages.get(DEFAULT_MAPS_PACKAGE)
        if rec is None:
            res_obj = self.adb.resolver.resolve("google maps", serial, require_launchable=False)
            if res_obj.package_name:
                pkg = res_obj.package_name
                rec = inv.packages.get(pkg)

        report.active_user_id = inv.active_user_id or 0
        report.maps_package = pkg
        if rec is not None:
            report.maps_installed = bool(rec.installed and rec.available_to_current_user)
            report.maps_enabled = bool(rec.enabled)
            report.maps_launchable = bool(rec.launchable)
        else:
            # Direct fallback pm query when inventory wasn't populated
            pm_res = self.adb.run(["shell", f"pm list packages --user {report.active_user_id} {shlex.quote(pkg)}"], serial=serial, timeout=4.0)
            if pm_res.ok and pkg in (pm_res.stdout or ""):
                report.maps_installed = True
                report.maps_enabled = True
                report.maps_launchable = True

        # 2. Single batched shell probe for permissions, location_mode, accessibility, and intent resolution
        uid = report.active_user_id
        cmd_script = (
            "echo ==LOCMODE==; settings get secure location_mode; "
            "echo ==ACCENABLED==; settings get secure accessibility_enabled; "
            "echo ==ACCSVC==; settings get secure enabled_accessibility_services; "
            f"echo ==RESOLVE==; cmd package resolve-activity --brief --user {uid} -a android.intent.action.VIEW -d {shlex.quote(sample_uri)} {shlex.quote(pkg)}; "
            f"echo ==PERMS==; dumpsys package {shlex.quote(pkg)}"
        )
        probe = self.adb.run(["shell", cmd_script], serial=serial, timeout=8.0)
        if probe.ok and probe.stdout:
            sections = self._split_probe_sections(probe.stdout)
            loc_str = sections.get("LOCMODE", "").strip()
            if loc_str.isdigit():
                report.location_mode = int(loc_str)
                report.location_enabled = report.location_mode > 0

            acc_en = sections.get("ACCENABLED", "").strip()
            report.accessibility_enabled = acc_en == "1"
            acc_svcs = sections.get("ACCSVC", "").strip()
            if acc_svcs and acc_svcs.lower() != "null":
                report.enabled_accessibility_services = acc_svcs
                report.talkback_active = "talkback" in acc_svcs.lower()

            resolve_txt = sections.get("RESOLVE", "").strip()
            for ln in resolve_txt.splitlines():
                if "/" in ln and not ln.lower().startswith("priority="):
                    report.intent_resolved_component = ln.strip()
                    break

            perms_txt = sections.get("PERMS", "")
            user_section = self._slice_user_section(perms_txt, uid)
            if "ACCESS_FINE_LOCATION: granted=true" in user_section:
                report.fine_location_granted = True
            elif "ACCESS_FINE_LOCATION: granted=false" in user_section:
                report.fine_location_granted = False
            if "ACCESS_COARSE_LOCATION: granted=true" in user_section:
                report.coarse_location_granted = True
            elif "ACCESS_COARSE_LOCATION: granted=false" in user_section:
                report.coarse_location_granted = False

            if "installed=true" in user_section and not report.maps_installed:
                report.maps_installed = True
            if re.search(r"enabled=[234]", user_section):
                report.maps_enabled = False

        # Assign explicit primary blocker state (never conflate causes)
        if not report.maps_installed:
            report.blocker_code = MapsErrorCode.MAPS_NOT_INSTALLED.value
            report.blocker_message_en = "Google Maps is not installed on this phone."
            report.blocker_message_te = "ఈ ఫోన్‌లో గూగుల్ మ్యాప్స్ ఇన్‌స్టాల్ చేయబడి లేదు."
        elif not report.maps_enabled:
            report.blocker_code = MapsErrorCode.MAPS_DISABLED.value
            report.blocker_message_en = "Google Maps is currently disabled on this phone."
            report.blocker_message_te = "ఈ ఫోన్‌లో గూగుల్ మ్యాప్స్ డిసేబుల్ చేయబడి ఉంది."
        elif report.fine_location_granted is False and report.coarse_location_granted is False:
            report.blocker_code = MapsErrorCode.LOCATION_PERMISSION_DENIED.value
            report.blocker_message_en = "Google Maps does not have location permission enabled."
            report.blocker_message_te = "గూగుల్ మ్యాప్స్‌కి లొకేషన్ అనుమతి లేదు. దయచేసి లొకేషన్ పర్మిషన్ ఇవ్వండి."
        elif report.location_mode == 0:
            report.blocker_code = MapsErrorCode.LOCATION_DISABLED.value
            report.blocker_message_en = "Device Location (GPS) is turned off on the phone."
            report.blocker_message_te = "ఫోన్‌లో లొకేషన్ (GPS) ఆఫ్ చేసి ఉంది. దయచేసి లొకేషన్ ఆన్ చేయండి."

        return report

    @staticmethod
    def _split_probe_sections(stdout: str) -> dict[str, str]:
        sections: dict[str, str] = {}
        current = ""
        buf: list[str] = []
        for line in stdout.splitlines():
            s = line.strip()
            if s.startswith("==") and s.endswith("=="):
                if current:
                    sections[current] = "\n".join(buf)
                current = s.strip("=")
                buf = []
            elif current:
                buf.append(line)
        if current:
            sections[current] = "\n".join(buf)
        return sections

    @staticmethod
    def _slice_user_section(dumpsys_text: str, user_id: int) -> str:
        """Collect all package permission & state lines for target user across split/multi-APK blocks."""
        chunks: list[str] = []
        marker = f"User {user_id}:"
        pos = 0
        while True:
            idx = dumpsys_text.find(marker, pos)
            if idx < 0:
                break
            next_u = dumpsys_text.find(f"User {user_id + 1}:", idx + len(marker))
            end = min(len(dumpsys_text), idx + 3000) if next_u < 0 else min(next_u, idx + 3000)
            chunks.append(dumpsys_text[idx:end])
            pos = end
        if chunks:
            return "\n".join(chunks)
        return dumpsys_text[:3000]

    def _launch_uri(self, serial: str, uri: str, maps_package: str = DEFAULT_MAPS_PACKAGE) -> tuple[bool, str]:
        """Execute an Android VIEW intent targeted explicitly at Google Maps with safe shell quoting."""
        cmd = f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(uri)} -p {shlex.quote(maps_package)}"
        res = self.adb.run(["shell", cmd], serial=serial, timeout=6.0)
        if not res.ok:
            return False, res.message
        out_low = (res.stdout or "").lower()
        if "error:" in out_low or "activity not started, unable to resolve" in out_low:
            # Retry without -p in case an older Android/OEM rejects package flag on start
            retry_cmd = f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(uri)}"
            retry_res = self.adb.run(["shell", retry_cmd], serial=serial, timeout=6.0)
            if not retry_res.ok or "error:" in (retry_res.stdout or "").lower():
                return False, retry_res.stdout or retry_res.message or res.stdout
        return True, res.stdout or "OK"

    def inspect_maps_screen(
        self,
        serial: str,
        allow_visual_fallback: bool = True,
    ) -> tuple[MapsScreenState, dict[str, Any]]:
        """Capture and classify the live Google Maps screen via GenericUIEngine."""
        if self.ui_engine is None:
            return MapsScreenState(screen_type="UNKNOWN", error_code=MapsErrorCode.UI_EXTRACTION_FAILED.value), {}

        snap = self.ui_engine.observe_ui(
            serial,
            capture_screenshot=False,
            force_refresh=True,
            use_cache=False,
        )
        fg_pkg = getattr(snap, "foreground_package", None) or getattr(snap, "package_name", None) or ""
        fg_act = getattr(snap, "foreground_activity", None) or getattr(snap, "activity_name", None) or ""
        acc_quality = snap.understanding.accessibility_quality if snap.understanding else ("none" if snap.error else "high")
        state = classify_maps_screen_from_elements(
            snap.elements,
            foreground_package=fg_pkg,
            foreground_activity=fg_act,
            accessibility_quality=acc_quality,
        )
        snap_ok = bool(getattr(snap, "hierarchy_available", False) or getattr(snap, "visual_elements", None))
        if not snap_ok and not state.candidates and state.screen_type == "UNKNOWN":
            state.error_code = MapsErrorCode.UI_EXTRACTION_FAILED.value

        # Google Maps custom-drawn / Compose cards often omit place names from accessibility XML
        # even when Directions/Start/Filter chips are visible -> inspect screenshot via Gemini Vision.
        llm_client = getattr(self.ui_engine, "llm", None)
        if (
            allow_visual_fallback
            and llm_client is not None
            and hasattr(llm_client, "is_configured")
            and llm_client.is_configured()
            and DEFAULT_MAPS_PACKAGE in fg_pkg.lower()
            and not state.candidates
            and state.screen_type in {"UNKNOWN", "PLACE_DETAILS", "SEARCH_RESULTS"}
            and hasattr(self.ui_engine, "capture_and_pull_screenshot")
        ):
            _, img_bytes = self.ui_engine.capture_and_pull_screenshot(serial)
            if img_bytes:
                self._merge_visual_maps_state(state, llm_client, img_bytes)

        snap_summary = snap.summary_dict() if hasattr(snap, "summary_dict") else (snap.to_dict() if hasattr(snap, "to_dict") else {})
        return state, snap_summary

    @staticmethod
    def _merge_visual_maps_state(state: MapsScreenState, llm_client: Any, img_bytes: bytes) -> None:
        """Extract visible non-sponsored Google Maps place cards from screenshot when XML lacks card text."""
        send_bytes = img_bytes
        mime_type = "image/png"
        if len(img_bytes) > 220_000:
            try:
                from io import BytesIO
                from PIL import Image
                with Image.open(BytesIO(img_bytes)) as im:
                    im.thumbnail((1080, 1080))
                    buf = BytesIO()
                    im.convert("RGB").save(buf, format="JPEG", quality=78, optimize=True)
                    send_bytes = buf.getvalue()
                    mime_type = "image/jpeg"
            except Exception:
                send_bytes = img_bytes

        sys_prompt = (
            "You inspect a Google Maps Android screenshot. Extract ONLY what is visibly written on screen.\n"
            "STRICT RULES:\n"
            "- NEVER invent place names, distances, ratings, or open status.\n"
            "- Skip entries labeled 'Sponsored' or ads.\n"
            "- Return STRICT JSON:\n"
            "{\n"
            '  "screen_type": "SEARCH_RESULTS|PLACE_DETAILS|ROUTE_PREVIEW|ACTIVE_NAVIGATION|NO_RESULTS|LOCATION_OFF_DIALOG|PERMISSION_DIALOG",\n'
            '  "eta_text": "",\n'
            '  "distance_text": "",\n'
            '  "next_instruction_text": "",\n'
            '  "candidates": [{"name": "...", "rating": "", "distance_text": "", "travel_time_text": "", "open_status": "", "is_sponsored": false}]\n'
            "}"
        )
        resp = llm_client.generate_multimodal_json(
            system_prompt=sys_prompt,
            user_prompt="Read visible Google Maps places, route ETA/distance, or navigation state from this screenshot.",
            image_bytes=send_bytes,
            mime_type=mime_type,
            max_output_tokens=450,
            temperature=0.0,
        )
        if not getattr(resp, "ok", False) or not isinstance(getattr(resp, "parsed_json", None), dict):
            return
        d = resp.parsed_json
        vis_scr = str(d.get("screen_type") or "").strip().upper()
        if vis_scr in {"SEARCH_RESULTS", "PLACE_DETAILS", "ROUTE_PREVIEW", "ACTIVE_NAVIGATION", "NO_RESULTS", "LOCATION_OFF_DIALOG"}:
            state.screen_type = vis_scr
        if d.get("eta_text") and not state.eta_text:
            state.eta_text = str(d["eta_text"]).strip()
        if d.get("distance_text") and not state.distance_text:
            state.distance_text = str(d["distance_text"]).strip()
        if d.get("next_instruction_text") and not state.next_instruction_text:
            state.next_instruction_text = str(d["next_instruction_text"]).strip()

        raw_cands = d.get("candidates") if isinstance(d.get("candidates"), list) else []
        for rc in raw_cands[:6]:
            if not isinstance(rc, dict) or rc.get("is_sponsored"):
                continue
            cname = str(rc.get("name") or "").strip()
            if not cname or _SPONSORED_AD_RE.search(cname):
                continue
            state.candidates.append(
                MapsCandidate(
                    index=len(state.candidates) + 1,
                    name=cname,
                    rating=str(rc.get("rating") or "").strip(),
                    distance_text=str(rc.get("distance_text") or "").strip(),
                    travel_time_text=str(rc.get("travel_time_text") or "").strip(),
                    open_status=str(rc.get("open_status") or "").strip(),
                    source="visual_screenshot",
                )
            )
        if state.candidates and state.screen_type in {"UNKNOWN", "PLACE_DETAILS"} and len(state.candidates) >= 2:
            state.screen_type = "SEARCH_RESULTS"
        elif len(state.candidates) == 1 and state.screen_type in {"PLACE_DETAILS", "SEARCH_RESULTS"}:
            state.selected_place_name = state.candidates[0].name

    def search_places(
        self,
        serial: str,
        req: LocationRequest,
        allow_location_off_explicit: bool = True,
        allow_visual_fallback: bool = True,
        stabilize_wait_s: float = 1.6,
    ) -> dict[str, Any]:
        """Run API-free Google Maps search, inspect real UI results, and resolve ambiguity."""
        t0 = time.perf_counter()
        timings: dict[str, float] = {}

        t_pre = time.perf_counter()
        env = self.inspect_environment(serial)
        timings["preflight_ms"] = round((time.perf_counter() - t_pre) * 1000, 1)

        if env.blocker_code in {
            MapsErrorCode.MAPS_NOT_INSTALLED.value,
            MapsErrorCode.MAPS_DISABLED.value,
            MapsErrorCode.LOCATION_PERMISSION_DENIED.value,
        }:
            return {
                "ok": False,
                "status": "error",
                "error_code": env.blocker_code,
                "message": env.blocker_message_en,
                "spoken_te": env.blocker_message_te,
                "spoken_en": env.blocker_message_en,
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        # Block nearby ("near me") search cleanly when Device Location is OFF
        if env.blocker_code == MapsErrorCode.LOCATION_DISABLED.value and (req.nearby or not allow_location_off_explicit):
            return {
                "ok": False,
                "status": "error",
                "error_code": MapsErrorCode.LOCATION_DISABLED.value,
                "message": env.blocker_message_en,
                "spoken_te": env.blocker_message_te,
                "spoken_en": env.blocker_message_en,
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        query = req.search_query or req.destination_query
        intent_uri = build_search_uri(query)

        t_disp = time.perf_counter()
        launched, launch_msg = self._launch_uri(serial, intent_uri, env.maps_package)
        timings["intent_dispatch_ms"] = round((time.perf_counter() - t_disp) * 1000, 1)

        if not launched:
            # Fallback to HTTPS universal Maps search URI
            https_uri = build_search_uri(query, prefer_https=True)
            launched, launch_msg = self._launch_uri(serial, https_uri, env.maps_package)
            if launched:
                intent_uri = https_uri

        if not launched:
            return {
                "ok": False,
                "status": "error",
                "error_code": MapsErrorCode.NAVIGATION_HANDOFF_FAILED.value,
                "message": f"Failed to launch Maps search: {launch_msg}",
                "spoken_te": "గూగుల్ మ్యాప్స్ తెరవడం సాధ్యం కాలేదు.",
                "spoken_en": f"Could not launch Google Maps search: {launch_msg}",
                "intent_uri": intent_uri,
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        if stabilize_wait_s > 0:
            time.sleep(stabilize_wait_s)

        t_ui = time.perf_counter()
        screen_state, _snap_dict = self.inspect_maps_screen(serial, allow_visual_fallback=allow_visual_fallback)
        # If Maps is still loading or settled cleanly after a second brief wait
        if screen_state.screen_type in {"LOADING", "UNKNOWN"} and stabilize_wait_s > 0:
            time.sleep(1.0)
            screen_state, _snap_dict = self.inspect_maps_screen(serial, allow_visual_fallback=allow_visual_fallback)
        timings["ui_inspection_ms"] = round((time.perf_counter() - t_ui) * 1000, 1)

        # Rural / broad query fallback when zero results on specific category
        fallback_used = ""
        if screen_state.screen_type == "NO_RESULTS" and req.category and req.category in _RURAL_CATEGORY_FALLBACKS:
            for alt_q in _RURAL_CATEGORY_FALLBACKS[req.category][:1]:
                alt_uri = build_search_uri(alt_q)
                ok_alt, _ = self._launch_uri(serial, alt_uri, env.maps_package)
                if ok_alt:
                    fallback_used = alt_q
                    intent_uri = alt_uri
                    time.sleep(max(0.5, stabilize_wait_s))
                    screen_state, _snap_dict = self.inspect_maps_screen(serial, allow_visual_fallback=allow_visual_fallback)
                    break

        timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)

        # Handle permission / location-off / no-results explicitly
        if screen_state.screen_type == "LOCATION_OFF_DIALOG":
            return {
                "ok": False,
                "status": "error",
                "error_code": MapsErrorCode.LOCATION_DISABLED.value,
                "message": "Google Maps asked to turn on device location.",
                "spoken_te": "ఫోన్‌లో లొకేషన్ ఆన్ చేయమని గూగుల్ మ్యాప్స్ అడుగుతోంది. దయచేసి లొకేషన్ ఆన్ చేయండి.",
                "intent_uri": intent_uri,
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }
        if screen_state.screen_type == "PERMISSION_DIALOG":
            return {
                "ok": False,
                "status": "error",
                "error_code": MapsErrorCode.LOCATION_PERMISSION_DENIED.value,
                "message": "Google Maps is waiting for location permission.",
                "spoken_te": "గూగుల్ మ్యాప్స్ లొకేషన్ అనుమతి అడుగుతోంది. దయచేసి 'While using the app' ఎంచుకోండి.",
                "intent_uri": intent_uri,
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }
        if screen_state.screen_type == "NO_RESULTS":
            err_code = screen_state.error_code or MapsErrorCode.SEARCH_NO_RESULTS.value
            return {
                "ok": False,
                "status": "error",
                "error_code": err_code,
                "message": f"No Google Maps results found for '{query}'.",
                "spoken_te": f"'{req.category_te or query}' కోసం గూగుల్ మ్యాప్స్‌లో ఫలితాలు దొరకలేదు.",
                "intent_uri": intent_uri,
                "fallback_query": fallback_used,
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        cands = screen_state.candidates
        if len(cands) >= 2:
            top3 = cands[:3]
            te_lines = [f"{c.index}. {c.name}" + (f" ({c.distance_text})" if c.distance_text else "") for c in top3]
            spoken_te = (
                f"గూగుల్ మ్యాప్స్‌లో ఈ స్థలాలు కనిపించాయి: " + ", ".join(te_lines) + ". ఏదానికి నావిగేట్ చెయ్యమంటారు? మొదటిది, రెండోది లేదా పేరు చెప్పండి."
            )
            spoken_en = (
                f"Found {len(cands)} places in Google Maps: " + ", ".join(te_lines) + ". Which one should I navigate to?"
            )
            return {
                "ok": True,
                "status": "clarify",
                "disambiguation_required": True,
                "error_code": MapsErrorCode.USER_DISAMBIGUATION_REQUIRED.value,
                "message": spoken_en,
                "spoken_te": spoken_te,
                "spoken_en": spoken_en,
                "intent_uri": intent_uri,
                "query": query,
                "travel_mode": req.travel_mode,
                "candidates": [c.to_dict() for c in cands],
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        # Single exact place open on screen (PLACE_DETAILS or single candidate)
        chosen = cands[0].name if cands else (screen_state.selected_place_name or query)
        if cands and len(cands) == 1:
            dist_part = f" ({cands[0].distance_text})" if cands[0].distance_text else ""
        else:
            dist_part = ""
        return {
            "ok": True,
            "status": "resolved_single",
            "disambiguation_required": False,
            "selected_place": chosen,
            "message": f"Opened '{chosen}' in Google Maps.",
            "spoken_te": f"గూగుల్ మ్యాప్స్‌లో {chosen}{dist_part} చూపించాను. దీనికి నావిగేషన్ మొదలుపెట్టాలా?",
            "spoken_en": f"Opened {chosen}{dist_part} in Google Maps. Would you like to start navigation?",
            "intent_uri": intent_uri,
            "query": query,
            "travel_mode": req.travel_mode,
            "candidates": [c.to_dict() for c in cands],
            "screen": screen_state.to_dict(),
            "environment": env.to_dict(),
            "timings_ms": timings,
        }

    def start_navigation(
        self,
        serial: str,
        destination: str,
        travel_mode: str = "driving",
        accessibility_mode: str = "standard",
        tap_start_if_preview: bool = True,
        stabilize_wait_s: float = 2.0,
    ) -> dict[str, Any]:
        """Launch verified Google Maps turn-by-turn navigation & distinguish Route Preview vs Active Navigation."""
        t0 = time.perf_counter()
        timings: dict[str, float] = {}

        env = self.inspect_environment(serial)
        timings["preflight_ms"] = round((time.perf_counter() - t0) * 1000, 1)

        if env.blocker_code in {
            MapsErrorCode.MAPS_NOT_INSTALLED.value,
            MapsErrorCode.MAPS_DISABLED.value,
            MapsErrorCode.LOCATION_PERMISSION_DENIED.value,
            MapsErrorCode.LOCATION_DISABLED.value,
        }:
            return {
                "ok": False,
                "status": "error",
                "error_code": env.blocker_code,
                "message": env.blocker_message_en,
                "spoken_te": env.blocker_message_te,
                "spoken_en": env.blocker_message_en,
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        nav_uri = build_navigation_uri(destination, travel_mode=travel_mode)
        t_disp = time.perf_counter()
        launched, launch_msg = self._launch_uri(serial, nav_uri, env.maps_package)
        timings["intent_dispatch_ms"] = round((time.perf_counter() - t_disp) * 1000, 1)
        if not launched:
            https_nav = build_navigation_uri(destination, travel_mode=travel_mode, prefer_https=True)
            launched, launch_msg = self._launch_uri(serial, https_nav, env.maps_package)
            if launched:
                nav_uri = https_nav

        if not launched:
            return {
                "ok": False,
                "status": "error",
                "error_code": MapsErrorCode.NAVIGATION_HANDOFF_FAILED.value,
                "message": f"Navigation launch failed: {launch_msg}",
                "spoken_te": "నావిగేషన్ ప్రారంభించడం సాధ్యం కాలేదు.",
                "intent_uri": nav_uri,
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        if stabilize_wait_s > 0:
            time.sleep(stabilize_wait_s)

        screen_state, _ = self.inspect_maps_screen(serial, allow_visual_fallback=True)

        # If Google Maps stopped on ROUTE_PREVIEW and Start button is visible, tap Start once
        if screen_state.screen_type == "ROUTE_PREVIEW" and tap_start_if_preview and screen_state.start_button_bounds:
            x1, y1, x2, y2 = screen_state.start_button_bounds
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial, timeout=4.0)
            time.sleep(1.5)
            screen_state, _ = self.inspect_maps_screen(serial, allow_visual_fallback=True)

        timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        fg_pkg = (screen_state.foreground_package or "").lower()
        mode_te = _MODE_TELUGU_LABELS.get(travel_mode, travel_mode)
        safety_te = build_accessible_safety_note(travel_mode, "te", accessibility_mode, env.talkback_active)
        safety_en = build_accessible_safety_note(travel_mode, "en", accessibility_mode, env.talkback_active)

        if screen_state.screen_type == "ACTIVE_NAVIGATION":
            eta_part_te = f" సుమారు సమయం {screen_state.eta_text}." if screen_state.eta_text else ""
            spoken_te = f"{destination}కి {mode_te} ద్వారా నావిగేషన్ మొదలైంది.{eta_part_te} {safety_te}".strip()
            spoken_en = f"Navigation started to {destination} by {travel_mode}. {safety_en}".strip()
            return {
                "ok": True,
                "status": "active_navigation",
                "navigation_verified": True,
                "destination": destination,
                "travel_mode": travel_mode,
                "intent_uri": nav_uri,
                "suppress_extra_tts_after": True,
                "message": spoken_en,
                "spoken_te": spoken_te,
                "spoken_en": spoken_en,
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        if screen_state.screen_type in {"ROUTE_PREVIEW", "PLACE_DETAILS"}:
            return {
                "ok": True,
                "status": "route_preview_only",
                "navigation_verified": False,
                "error_code": MapsErrorCode.ROUTE_PREVIEW_ONLY.value,
                "destination": destination,
                "travel_mode": travel_mode,
                "intent_uri": nav_uri,
                "message": f"Google Maps opened route preview for {destination}, not active turn-by-turn navigation yet.",
                "spoken_te": f"{destination}కి రూట్ ప్రివ్యూ తెరవబడింది, కానీ లైవ్ నావిగేషన్ ఇంకా స్టార్ట్ కాలేదు. {safety_te}".strip(),
                "spoken_en": f"Route preview is open for {destination}, but active navigation did not start yet.",
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        if fg_pkg and env.maps_package.lower() not in fg_pkg:
            return {
                "ok": False,
                "status": "error",
                "error_code": MapsErrorCode.NAVIGATION_HANDOFF_FAILED.value,
                "destination": destination,
                "travel_mode": travel_mode,
                "intent_uri": nav_uri,
                "message": f"Navigation launch shifted foreground to {fg_pkg} instead of Google Maps.",
                "spoken_te": "గూగుల్ మ్యాప్స్ నావిగేషన్ తెరవడం ఆగిపోయింది.",
                "screen": screen_state.to_dict(),
                "environment": env.to_dict(),
                "timings_ms": timings,
            }

        # Fallback: Maps foreground active & google.navigation URI launched, but turn screen still loading/unverified
        return {
            "ok": True,
            "status": "navigation_launched_unverified",
            "navigation_verified": False,
            "error_code": MapsErrorCode.UI_EXTRACTION_FAILED.value,
            "destination": destination,
            "travel_mode": travel_mode,
            "intent_uri": nav_uri,
            "suppress_extra_tts_after": True,
            "message": f"Launched navigation intent to {destination}; Maps is foreground ({screen_state.screen_type}).",
            "spoken_te": f"{destination}కి నావిగేషన్ తెరిచాను. ఫోన్ స్క్రీన్ మరియు వాయిస్ సూచనలను గమనించండి. {safety_te}".strip(),
            "spoken_en": f"Opened navigation to {destination} in Google Maps. {safety_en}".strip(),
            "screen": screen_state.to_dict(),
            "environment": env.to_dict(),
            "timings_ms": timings,
        }

    def read_navigation_status(self, serial: str) -> dict[str, Any]:
        """Read current Google Maps screen / ETA / next turn honestly from UI."""
        screen_state, _ = self.inspect_maps_screen(serial, allow_visual_fallback=True)
        if screen_state.screen_type == "ACTIVE_NAVIGATION":
            parts_te = []
            if screen_state.eta_text:
                parts_te.append(f"ఇంకా {screen_state.eta_text}")
            if screen_state.distance_text:
                parts_te.append(f"{screen_state.distance_text} దూరం")
            if screen_state.next_instruction_text:
                parts_te.append(f"తర్వాతి సూచన: {screen_state.next_instruction_text}")
            spoken_te = " . ".join(parts_te) if parts_te else "గూగుల్ మ్యాప్స్ నావిగేషన్ ప్రస్తుతం కొనసాగుతోంది."
            return {"ok": True, "screen": screen_state.to_dict(), "spoken_te": spoken_te, "message": spoken_te}
        if screen_state.screen_type == "ROUTE_PREVIEW":
            return {
                "ok": True,
                "screen": screen_state.to_dict(),
                "spoken_te": f"ప్రస్తుతం రూట్ ప్రివ్యూలో ఉంది{' (' + screen_state.eta_text + ')' if screen_state.eta_text else ''}.",
                "message": "Currently on Google Maps route preview.",
            }
        return {
            "ok": False,
            "error_code": MapsErrorCode.NAVIGATION_HANDOFF_FAILED.value,
            "screen": screen_state.to_dict(),
            "spoken_te": "ప్రస్తుతం ఫోన్‌లో యాక్టివ్ గూగుల్ మ్యాప్స్ నావిగేషన్ కనిపించడం లేదు.",
            "message": "No active Google Maps navigation visible on screen.",
        }

    def cancel_navigation(self, serial: str) -> dict[str, Any]:
        """Exit active Google Maps navigation cleanly."""
        screen_state, _ = self.inspect_maps_screen(serial, allow_visual_fallback=False)
        if screen_state.exit_button_bounds:
            x1, y1, x2, y2 = screen_state.exit_button_bounds
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial, timeout=4.0)
            return {
                "ok": True,
                "error_code": MapsErrorCode.NAVIGATION_CANCELLED_BY_USER.value,
                "spoken_te": "గూగుల్ మ్యాప్స్ నావిగేషన్ ఆపేశాను.",
                "message": "Stopped active Google Maps navigation.",
            }
        self.adb.send_keyevent(4, "exit maps navigation", serial)
        return {
            "ok": True,
            "error_code": MapsErrorCode.NAVIGATION_CANCELLED_BY_USER.value,
            "spoken_te": "నావిగేషన్ వెనక్కి వెళ్ళాను / ఆపేశాను.",
            "message": "Sent back command to exit navigation.",
        }

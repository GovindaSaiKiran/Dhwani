"""Multilingual Language Detection and Safe Text Normalization for Dhwani.

Supports 10 primary target languages (plus Odia) across native scripts,
Romanized transliterations, and mixed-language inputs (Hinglish, Tenglish, Tanglish):
  te (Telugu), hi (Hindi), ta (Tamil), kn (Kannada), ml (Malayalam),
  bn (Bengali), mr (Marathi), gu (Gujarati), pa (Punjabi), en (English), or (Odia).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata


@dataclass
class LanguageDetectionResult:
    primary_language: str
    is_mixed: bool
    mixture_label: str
    scripts: list[str] = field(default_factory=list)
    confidence: float = 0.0
    uncertain: bool = False

    def to_dict(self) -> dict:
        return {
            "primary_language": self.primary_language,
            "is_mixed": self.is_mixed,
            "mixture_label": self.mixture_label,
            "scripts": self.scripts,
            "confidence": round(self.confidence, 3),
            "uncertain": self.uncertain,
        }


@dataclass
class NormalizationResult:
    original_text: str
    normalized_text: str
    steps_applied: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "original_text": self.original_text,
            "normalized_text": self.normalized_text,
            "steps_applied": self.steps_applied,
        }


LANG_DISPLAY_NAMES = {
    "en": "English",
    "te": "Telugu",
    "hi": "Hindi",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "bn": "Bengali",
    "mr": "Marathi",
    "gu": "Gujarati",
    "pa": "Punjabi",
    "or": "Odia",
    "unknown": "Unknown",
}

_SCRIPT_RANGES: list[tuple[str, str, int, int]] = [
    ("Telugu", "te", 0x0C00, 0x0C7F),
    ("Devanagari", "hi", 0x0900, 0x097F),
    ("Tamil", "ta", 0x0B80, 0x0BFF),
    ("Kannada", "kn", 0x0C80, 0x0CFF),
    ("Malayalam", "ml", 0x0D00, 0x0D7F),
    ("Bengali", "bn", 0x0980, 0x09FF),
    ("Gujarati", "gu", 0x0A80, 0x0AFF),
    ("Gurmukhi", "pa", 0x0A00, 0x0A7F),
    ("Odia", "or", 0x0B00, 0x0B7F),
]

_MARATHI_DEVANAGARI_HINTS = (
    "उघडा", "उघड", "करा", "पाठवा", "थांबवा", "थांबा", "नाही", "लावा",
    "बाबा", "बाबांना", "आई", "आईला", "व्हॉट्सअॅप", "व्हॉट्सॲप", "अॅप", "ॲप",
    "वाढवा", "कमी", "मागे", "घरी", "घ्या", "बंद करा", "चालू करा",
    "किती", "होमवर", "व्हॉल्यूम", "फ्लॅशलाइट", "बॅटरी", "सेटिंग्ज", "सुरू करा",
)

_ROMANIZED_MARKERS: dict[str, set[str]] = {
    "te": {
        "cheyyi", "cheyi", "chey", "che", "cheyandi", "cheyagalava", "cheyava", "cheyyava",
        "okasari", "na", "teruvu", "teravandi", "pampu", "pettu",
        "aapu", "aapandi", "vaddu", "avunu", "kaadu", "nanna", "amma", "kottu",
        "penchu", "tagginchu", "theesko", "teeyyi", "veliginchu", "aarpu",
        "entha", "undi", "cheppu", "choodu", "vellu", "vellandi", "konchem", "dayachesi",
        "ela", "unnavu", "unnaru", "bagunnava", "bagunnara", "emiti", "enti", "andi",
    },
    "hi": {
        "kholo", "khol", "karo", "bhejo", "lagao", "roko", "ruko", "band",
        "chalu", "jalao", "badhao", "ghatao", "kam", "haan", "nahi", "papa",
        "mummy", "dikhao", "lo", "rakho", "batao", "chalao", "wapas",
        "kitni", "kitna", "hai", "jao", "chalo", "bhai", "zara", "thoda", "kardo",
        "kaise", "kaisa", "ho", "kya", "aap", "mera", "namaste",
    },
    "ta": {
        "thira", "pannu", "pannunga", "anuppu", "podu", "niruthu", "nillu",
        "aama", "illai", "vendaam", "appa", "kku", "eduthu", "kattu", "aathu",
        "evlo", "irukku", "iruku", "sollu", "ponga", "konjam",
    },
    "kn": {
        "madu", "madi", "tere", "tereyiri", "kalisu", "nillisu", "haudu", "beda",
        "hechhisu", "kadime", "eshtu", "ide", "hogu", "nodu", "jasti",
    },
    "ml": {
        "thurakku", "thurakkuka", "thura", "ayakkuka", "vilikku", "nirthu",
        "akku", "koodu", "kurakku", "ethra", "undu", "poku", "nokku",
    },
    "bn": {
        "korun", "koro", "pathao", "pathan", "bondho", "khulo", "barao", "komao",
        "koto", "ache", "jao", "dekho",
    },
    "mr": {
        "ughada", "ughad", "pathva", "thambva", "thamba", "nako", "baba", "aai",
        "lava", "vadhava", "kiti", "aahe",
    },
    "gu": {
        "moklo", "vadharo", "ghatado", "bandh", "pachha",
    },
    "pa": {
        "vadhao", "khul", "veere", "nu", "chakk",
    },
}

_ENGLISH_INDICATORS = {
    "open", "close", "launch", "start", "stop", "call", "dial", "send", "message",
    "whatsapp", "youtube", "settings", "home", "back", "screenshot", "flashlight",
    "torch", "volume", "increase", "decrease", "set", "battery", "status", "search",
    "type", "play", "pause", "mute", "turn", "on", "off", "to", "for", "saying",
    "screen", "go", "take", "check", "device", "app", "please", "the",
}


def _normalize_hint(hint: str | None) -> str | None:
    if not hint:
        return None
    h = hint.strip().lower().split("-")[0]
    return h if h in LANG_DISPLAY_NAMES else None


def detect_language(text: str, hint: str | None = None) -> LanguageDetectionResult:
    """Detect primary language, script(s), and mixed-language usage without calling external APIs."""
    if not text or not text.strip():
        return LanguageDetectionResult("unknown", False, "Empty", [], 0.0, True)

    cleaned = unicodedata.normalize("NFC", text.strip())
    hint_lang = _normalize_hint(hint)

    script_counts: dict[str, int] = {}
    script_langs: dict[str, str] = {}
    latin_count = 0

    for ch in cleaned:
        cp = ord(ch)
        if ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            latin_count += 1
            continue
        for s_name, s_lang, lo, hi in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                script_counts[s_name] = script_counts.get(s_name, 0) + 1
                script_langs[s_name] = s_lang
                break

    scripts: list[str] = [k for k, _ in sorted(script_counts.items(), key=lambda x: -x[1])]
    if latin_count > 0:
        scripts.append("Latin")

    # 1. Native Indic script present
    if script_counts:
        top_script = max(script_counts, key=lambda k: script_counts[k])
        primary = script_langs[top_script]
        if top_script == "Devanagari":
            if any(m in cleaned for m in _MARATHI_DEVANAGARI_HINTS) or "ळ" in cleaned or hint_lang == "mr":
                primary = "mr"
            else:
                primary = "hi"

        has_latin = latin_count >= 2
        total_alpha = sum(script_counts.values()) + latin_count
        conf = min(0.99, 0.72 + 0.25 * (script_counts[top_script] / max(1, total_alpha)))
        if has_latin:
            label = f"{LANG_DISPLAY_NAMES[primary]} + English"
            return LanguageDetectionResult(primary, True, label, scripts, conf, False)
        return LanguageDetectionResult(primary, False, LANG_DISPLAY_NAMES[primary], scripts, conf, False)

    # 2. Pure Latin script: distinguish English vs Romanized / Mixed Indic
    tokens = re.findall(r"[a-zA-Z]+", cleaned.lower())
    if not tokens:
        return LanguageDetectionResult("unknown", False, "Uncertain", scripts, 0.2, True)

    token_set = set(tokens)
    lang_scores: dict[str, int] = {}
    for lang_code, markers in _ROMANIZED_MARKERS.items():
        hits = len(token_set & markers)
        if hits > 0:
            lang_scores[lang_code] = hits

    eng_hits = len(token_set & _ENGLISH_INDICATORS)

    if lang_scores:
        # Break ties using hint if provided
        if hint_lang in lang_scores and lang_scores[hint_lang] == max(lang_scores.values()):
            best_indic = hint_lang
        else:
            best_indic = max(lang_scores, key=lambda k: lang_scores[k])
        is_mixed = eng_hits > 0
        if best_indic == "hi" and is_mixed:
            label = "Hinglish (hi+en)"
        elif best_indic == "te" and is_mixed:
            label = "Tenglish (te+en)"
        elif best_indic == "ta" and is_mixed:
            label = "Tanglish (ta+en)"
        elif is_mixed:
            label = f"{LANG_DISPLAY_NAMES[best_indic]} + English"
        else:
            label = f"Romanized {LANG_DISPLAY_NAMES[best_indic]}"
        conf = min(0.95, 0.65 + 0.1 * lang_scores[best_indic] + 0.04 * eng_hits)
        return LanguageDetectionResult(best_indic, is_mixed, label, ["Latin"], conf, False)

    if eng_hits > 0:
        conf = min(0.98, 0.68 + 0.08 * eng_hits)
        return LanguageDetectionResult("en", False, "English", ["Latin"], conf, False)

    # Pure Latin with no recognizable English or Indic command words
    if len(tokens) == 1 and len(tokens[0]) <= 2:
        return LanguageDetectionResult("unknown", False, "Uncertain", ["Latin"], 0.25, True)

    return LanguageDetectionResult(hint_lang or "en", False, "English (inferred)", ["Latin"], 0.45, True)


# ==============================================================================
# Pan-Indian Script & Transliteration Normalization Dictionaries
# ==============================================================================

# Map native-script & common colloquial app names -> canonical English registry key
APP_NAME_SYNONYMS: list[tuple[str, str]] = [
    # WhatsApp across all 10+ scripts & variants (longest/suffixed forms first!)
    (r"(?:व्हाट्सऐप|व्हाट्सएप|वाट्सएप|वॉट्सऐप|वॉट्सएप|व्हॉट्सअॅप|व्हॉट्सॲप|व्हॉट्सअप|వాట్సాప్‌?|వాట్స్‌?యాప్‌?|வாட்ஸ்அப்பை|வாட்ஸ்அப்|ವಾಟ್ಸಾಪ್‌?|ವಾಟ್ಸ್‌?ಆ್ಯಪ್‌?|വാട്ട്സ്ആപ്പ്|വാട്സ്ആപ്പ്|വാട്ട്സാപ്പ്|হোয়াটসঅ্যাপ|হোয়াটসঅ্যাপ|হোয়াটস্যাপ|વોટ્સએપ|વ્હોટ્સએપ|ਵਟਸਐਪ|ਵੱਟਸਐਪ|ହ୍ୱାଟ୍ସଆପ୍|what'?s\s*app|whats\s*up|watsap|vatsap|wattsapp|watsapp|thasup|wtsp)", "whatsapp"),
    # YouTube
    (r"(?:यूट्यूब|युट्युब|యూట్యూబ్|யூடியூபை|யூடியூப்|ಯೂಟ್ಯೂಬ್|യൂട്യൂബ്|ইউটিউব|यूट्यूब|યુટ્યુબ|ਯੂਟਿਊਬ|ୟୁଟ୍ୟୁବ୍|you\s*tube|utube|yutube|yotube|youtub)", "youtube"),
    # Settings
    (r"(?:सेटिंग्स|सेटिंग्ज|सेटिंग|సెట్టింగ్స్|సెట్టింగులు|செட்டிங்ஸ்|அமைப்புகள்|ಸೆಟ್ಟಿಂಗ್ಸ್|ಸೆಟ್ಟಿಂಗ್|സെറ്റിംഗ്സ്|സെറ്റിങ്സ്|সেটিংস|सेटिंग्ज|સેટિંગ્સ|ਸੈਟਿੰਗਜ਼|ਸੈਟਿੰਗਸ|ସେଟିଂସ୍|\bsettings\b|\bsetings\b|\bsatting\b|\bsetting\b)", "settings"),
    # Camera
    (r"(?:कैमरा|कॅमेरा|కెమెరా|கேமரா|ಕ್ಯಾಮೆರಾ|ക്യാമറ|ক্যামেরা|કેમેરા|ਕੈਮਰਾ|କ୍ୟାମେରା|cemera|camra)", "camera"),
    # Chrome / Browser
    (r"(?:क्रोम|క్రోమ్|குரோம்|ಕ್ರೋಮ್|ക്രോം|ক্রোম|ક્રੋમ|ਕ੍ਰੋਮ|କ୍ରୋମ୍|crome|crom|chrom)", "chrome"),
    # Play Store
    (r"(?:प्ले\s*स्टोर|ప్లే\s*స్టోర్|பிளே\s*ஸ்டோர்|ಪ್ಲೇ\s*ಸ್ಟೋರ್|പ്ലേ\s*സ്റ്റോർ|প্লে\s*স্টোর|પ્લે\s*સ્ટોર|ਪਲੇ\s*ਸਟੋਰ|play\s*stor|play\s*star|place\s*store|pleystore)", "play store"),
    # Gallery / Photos
    (r"(?:गैलरी|गॅलरी|గ్యాలరీ|கேலரி|ಗ್ಯಾಲರಿ|ഗാലറി|গ্যালারি|ગેલેરી|ਗੈਲਰੀ|galary|gallary|gelary)", "gallery"),
    (r"(?:फ़ोटोज़|फोटोज|ఫోటోలు|போட்டோஸ்|ಫೋಟೋಗಳು|ഫോട്ടോസ്|ফটো|ફોટોઝ|ਫੋਟੋਆਂ|photoes)", "photos"),
    # Maps
    (r"(?:గూగుల్\s*మ్యాప్స్‌?|गूगल\s*मैप्स|मैप्स|మ్యాప్స్‌?|மேப்ஸ்|ಮ್ಯಾಪ್ಸ್|മാപ്സ്|ম্যাপ|મેપ્સ|ਮੈਪਸ)", "maps"),
    # Calculator
    (r"(?:कैलकुलेटर|कॅल्क्युलेटर|క్యాలిక్యులేటర్|கால்குலேட்டர்|ಕ್ಯಾಲ್ಕುಲೇಟರ್|കാൽക്കുലേറ്റർ|ক্যালকুলেটর|કેલ્ક્યુલેટર|ਕੈਲਕੁਲੇਟਰ)", "calculator"),
    # Messages / Phone / Clock
    (r"(?:मैसेजेस|मेसेजेस|మెసేజెస్|மெசேஜஸ்|ಮೆಸೇಜಸ್|മെസേജസ്|মেসেজ|મેસેજીસ|ਮੈਸੇਜ)", "messages"),
    (r"(?:गूगल\s*पे|जीपे|గూగుల్\s*పే|ஜிபே|ಗೂಗಲ್\s*ಪೇ|ഗൂഗിൾ\s*പേ|গুগল\s*পে|ગૂગલ\s*પે|ਗੂਗਲ\s*ਪੇ)", "google pay"),
    (r"(?:फोनपे|फोन\s*पे|ఫోన్‌పే|ಫೋನ್‌ಪೇ|ഫോൺപേ|ফোনপে|ફોનપે|ਫ਼ੋਨਪੇ)", "phonepe"),
    (r"(?:पेटीएम|పేటీఎం|பேடிஎம்|ಪೇಟಿಎಂ|പേടിഎം|পেটিএম|પેટીએમ|ਪੇਟੀਐਮ)", "paytm"),
    (r"(?:अमेज़न|अमेज़ॉन|అమెజాన్|அமேசான்|ಅಮೆಜಾನ್|ആമസോൺ|অ্যামাজন|એમેઝોન|ਐਮਾਜ਼ਾਨ)", "amazon"),
    (r"(?:फ्लिपकार्ट|ఫ్లిప్‌కార్ట్|ఫ్లిప్కార్ట్|பிளிப்கார்ட்|ಫ್ಲಿಪ್‌ಕಾರ್ಟ್|ഫ്ലിപ്പ്കാർട്ട്|ফ্লিপকার্ট|ફ્લિપকার্ট|ਫਲਿੱਪਕਾਰਟ)", "flipkart"),
    (r"(?:इंस्टाग्राम|ఇన్‌స్టాగ్రామ్|ఇన్స్టాగ్రామ్|இன்ஸ்டாகிராம்|ಇನ್‌ಸ್ಟಾಗ್ರಾಮ್|ഇൻസ്റ്റാഗ്രാം|ইনস্টাগ্রাম|ઇન્સ્ટાગ્રામ|ਇੰਸਟਾਗ੍ਰਾਮ)", "instagram"),
    (r"(?:स्पॉटिफाई|స్పాటిఫై|ஸ்பாடிஃபை|ಸ್ಪಾಟಿಫೈ|സ്പോട്ടിഫൈ|স্পটিফাই|સ્પોટિફાય|ਸਪੋਟੀਫਾਈ)", "spotify"),
    (r"(?:स्विगी|స్విగ్గీ|ஸ்விகி|ಸ್ವಿಗ್ಗಿ|സ്വിഗ്ഗി|সুইগি|સ્વિગી|ਸਵਿਗੀ)", "swiggy"),
    (r"(?:ज़ोमैटो|जोमैटो|జొమాటో|சொமேட்டோ|ಝೊಮ್ಯಾಟೊ|സൊമാറ്റോ|জোমাটো|ઝોમેટો|ਜ਼ੋਮੈਟੋ)", "zomato"),
    (r"(?:ज़ेप्टो|जेप्टो|జెప్టో|செப்டோ|ಝೆಪ್ಟೋ|സെപ്റ്റോ|জেপ্টো|ઝેપ્ટો|ਜ਼ੈਪਟੋ)", "zepto"),
    (r"(?:ब्लिंकिट|బ్లింకిట్|பிளிங்கிட்|ಬ್ಲಿಂಕಿಟ್|ബ്ലിങ്കിറ്റ്|ব্লিঙ্কিট|બ્લિંકિટ|ਬਲਿੰਕਿਟ)", "blinkit"),
    (r"(?:उबर|ऊबर|ఉబర్|உபர்|ಉಬರ್|ഉബർ|উবার|ઉબર|ਉਬਰ)", "uber"),
    (r"(?:ओला|ఓలా|ஓலா|ಓಲಾ|ഒല|ওলা|ઓલા|ਓਲਾ)", "ola"),
    (r"(?:जीमेल|జీమెయిల్|ஜிமெயில்|ಜಿಮೇಲ್|ജിമെയിൽ|জিমেইল|જીમેઇલ|ਜੀਮੇਲ)", "gmail"),
    (r"(?:नेटफ्लिक्स|నెట్‌ఫ్లిక్స్|நெட்பிளிக்ஸ்|ನೆಟ್‌ಫ್ಲಿಕ್ಸ್|നെറ്റ്ഫ്ലിക്സ്|নেটফ্লিক্স|નેટફ્લિક્સ|ਨੈੱਟਫਲਿਕਸ)", "netflix"),
    (r"(?:फ़ाइल्स|फाइल्स|మై\s*ఫైల్స్|फायली|my\s*file|file\s*manajar|fayls|files\s*app)", "files"),
]

# Device nouns & control concepts across 10+ languages
DEVICE_NOUN_SYNONYMS: list[tuple[str, str]] = [
    # Flashlight / Torch
    (r"(?:ఫ్లాష్‌?లైట్|ఫ్లాష్\s*లైట్|టార్చ్‌?\s*లైట్|టార్చ్|లైట్|टॉर्च\s*लाइट|टॉर्च|फ्लैशलाइट|बत्ती|डार्च|டார்ச்\s*லைட்|டார்ச்|விளக்கு|ಫ್ಲ್ಯಾಶ್‌?ಲೈಟ್|ಟಾರ್ಚ್\s*ಲೈಟ್|ಟಾರ್ಚ್|ഫ്ലാഷ്‌?ലൈറ്റ്|ടോർച്ച്\s*ലൈറ്റ്|ടോർച്ച്|ফ্ল্যাশলাইট|টর্চ|ફ્લેશલાઇટ|ટૉર્ચ|ਟਾਰਚ|ਫਲੈਸ਼ਲਾਈਟ|फ्लॅशलाइट|टॉर्च|ଟର୍ଚ୍ଚ|touch\s*light|torch\s*light|torchlight|flaslight|torch)", "flashlight"),
    # Screenshot
    (r"(?:स्क्रीनशॉट|स्क्रीन\s*शॉट|స్క్రీన్‌?షాట్|స్క్రీన్\s*షాట్|ஸ்கிரீன்ஷாட்|ಸ್ಕ್ರೀನ್‌?ಶಾಟ್|സ്ക്രീൻഷോട്ട്|স্ক্রিনশট|સ્ક્રીનશોટ|ਸਕ੍ਰੀਨਸ਼ਾਟ|स्क्रीनशॉट|screen\s*shot)", "screenshot"),
    # Volume
    (r"(?:वॉल्यूम|आवाज़|आवाज|साउंड|వాల్యూమ్|సౌండ్|శబ్దం|வால்யூம்|சத்தம்|ஒலி|ವಾಲ್ಯೂಮ್|ಶಬ್ದ|ശബ്ദം|വോളിയം|ভলিউম|শব্দ|আওয়াজ|व्हॉल्यूम|आवाज|વોલ્યુમ|અવાજ|ਵਾਲੀਅਮ|ਆਵਾਜ਼)", "volume"),
    # Battery / Status
    (r"(?:बैटरी|బ్యాటరీ|பேட்டரி|ಬ್ಯಾಟರಿ|ബാറ്ററി|ব্যাটারি|बॅटरी|બેટરી|ਬੈਟਰੀ)", "battery"),
    # Home screen
    (r"(?:होम\s*स्क्रीन|होम\s*पर|होमवर|होम|मुख्य\s*स्क्रीन|घर|హోమ్\s*స్క్రీన్|హోమ్|ముఖపు\s*తెర|முகப்பு|ஹோம்|ಹೋಮ್\s*ಸ್ಕ್ರೀನ್|ಹೋಮ್|ഹോം\s*സ്ക്രീൻ|ഹോമിൽ|ഹോം|হোম\s*স্ক্রিন|হোমে|হোম|घरी|હોમ\s*સ્ક્રીન|હોમ\s*પર|હોમ|ਹੋਮ\s*ਸਕ੍ਰੀਨ|ਹੋਮ)", "home"),
    # Back
    (r"(?:पीछे\s*जाओ|वापस\s*जाओ|बैक|వెనక్కి\s*వెళ్ళు|వెనక్కి|బ్యాక్|பின்னால்\s*போ|பேக்|ಹಿಂದಕ್ಕೆ\s*ಹೋಗು|ಹಿಂದೆ|ಬ್ಯಾಕ್|പിന്നിലേക്ക്\s*പോകൂ|ബാക്ക്|পিছনে\s*যাও|ব্যাক|मागे\s*जा|बॅक|પાછા\s*જાઓ|ਬੈਕ|ਪਿੱਛੇ\s*ਜਾਓ)", "back"),
]

# Multi-word & single-word Indic action verbs/phrases across all 10+ languages (longest matches first!)
INDIC_ACTION_SYNONYMS: list[tuple[str, str]] = [
    # Turn on / Turn off (must precede generic open/close)
    (r"(?:ఆన్\s*చేయండి|ఆన్\s*చేయి|ఆన్\s*చెయ్యి|వెలిగించండి|వెలిగించు|\bon\s*cheyi\b|\bon\s*cheyyi\b|\bon\s*cheyandi\b)", "turn on"),
    (r"(?:ఆఫ్\s*చేయండి|ఆఫ్\s*చేయి|ఆఫ్\s*చెయ్యి|ఆర్పు|\boff\s*cheyi\b|\boff\s*cheyyi\b|\boff\s*cheyandi\b)", "turn off"),
    (r"(?:ऑन\s*कर\s*दो|ऑन\s*करो|ऑन\s*करें|जला\s*दो|जलाओ|चालू\s*कर\s*दो|चालू\s*करो|\bon\s*karo\b|\bchalu\s*karo\b|\bjalao\b)", "turn on"),
    (r"(?:ऑफ\s*कर\s*दो|ऑफ़\s*कर\s*दो|ऑफ\s*करो|ऑफ़\s*करो|बंद\s*कर\s*दो|बंद\s*करो|\boff\s*karo\b|\bband\s*karo\b|\bbandh\s*karo\b)", "turn off"),
    (r"(?:ஆன்\s*பண்ணுங்கள்|ஆன்\s*பண்ணுங்க|ஆன்\s*பண்ணு|ஆன்\s*செய்|\bon\s*pannu\b|\bon\s*pannunga\b)", "turn on"),
    (r"(?:ஆஃப்\s*பண்ணுங்கள்|ஆஃப்\s*பண்ணுங்க|ஆஃப்\s*பண்ணு|ஆஃப்\s*செய்|\boff\s*pannu\b|\boff\s*pannunga\b)", "turn off"),
    (r"(?:ಆನ್\s*ಮಾಡಿ|ಆನ್\s*ಮಾಡು|\bon\s*madu\b|\bon\s*madi\b)", "turn on"),
    (r"(?:ಆಫ್\s*ಮಾಡಿ|ಆಫ್\s*ಮಾಡು|\boff\s*madu\b|\boff\s*madi\b)", "turn off"),
    (r"(?:ഓൺ\s*ആക്കുക|ഓൺ\s*ആക്കൂ|ഓണാക്കൂ|\bon\s*akku\b)", "turn on"),
    (r"(?:ഓഫ്\s*ആക്കുക|ഓഫ്\s*ആക്കൂ|ഓഫാക്കൂ|\boff\s*akku\b)", "turn off"),
    (r"(?:অন\s*করুন|অন\s*করো|চালু\s*করো|\bon\s*koro\b|\bon\s*korun\b)", "turn on"),
    (r"(?:অফ\s*করো|বন্ধ\s*করুন|বন্ধ\s*করো|\boff\s*koro\b|\bbondho\s*koro\b)", "turn off"),
    (r"(?:चालू\s*करा|ऑन\s*करा|\bchalu\s*kara\b|\bon\s*kara\b)", "turn on"),
    (r"(?:बंद\s*करा|ऑफ\s*करा|\bband\s*kara\b|\boff\s*kara\b)", "turn off"),
    (r"(?:ચાલુ\s*કરો|ઓન\s*કરો)", "turn on"),
    (r"(?:બંધ\s*કરો|ઓફ\s*કરો)", "turn off"),
    (r"(?:ਚਾਲੂ\s*ਕਰੋ|ਆਨ\s*ਕਰੋ)", "turn on"),
    (r"(?:ਬੰਦ\s*ਕਰੋ|ਆਫ਼\s*ਕਰੋ)", "turn off"),
    (r"(?:ଅନ୍\s*କର)", "turn on"),
    (r"(?:ବନ୍ଦ\s*କର)", "turn off"),
    (r"(?:\bmake\s+on\b|\bput\s+on\b)", "turn on"),
    (r"(?:\bmake\s+off\b|\bput\s+off\b)", "turn off"),

    # Increase / Decrease (Volume)
    (r"(?:పెంచు|పెంచండి|ఎక్కువ\s*చేయి|\bpenchu\b|बढ़ाओ|बढ़ा\s*दो|तेज़\s*करो|तेज\s*करो|\bbadhao\b|அதிகரி|அதிகப்படுத்து|கூட்டு|ஏத்து|ಕೂಡಿಸು|ಹೆಚ್ಚಿಸು|ಜಾಸ್ತಿ\s*ಮಾಡು|ಜಾಸ್ತಿ\s*ಮಾಡಿ|കൂട്ടൂ|കൂട്ടുക|বাড়াও|বাড়ান|वाढवा|વધારો|ਵਧਾਓ)", "increase"),
    (r"(?:తగ్గించు|తగ్గించండి|తక్కువ\s*చేయి|\btagginchu\b|कम\s*कर\s*दो|कम\s*करो|घटाओ|धीमा\s*करो|\bkam\s*karo\b|\bghatao\b|குறை|கடமை|ಕಡಿಮೆ\s*ಮಾಡು|ಕಡಿಮೆ\s*ಮಾಡಿ|കുറയ്ക്കൂ|കുറക്കുക|কমাও|कमी\s*करा|ઘટાડો|ਘਟਾਓ)", "decrease"),

    # Take (Screenshot)
    (r"(?<!\S)(?:తీయండి|తీయు|తీసుకోండి|తీసుకో|తీయి|theesko|ले\s*लो|लो|खींचो|எடு|எடுங்கள்|ತೆಗೆ|ತೆಗೆಯಿರಿ|എടുക്കൂ|എടുക്കുക|নাও|নিন|तोला|घ्या|લો|ਲਓ)(?!\S)", "take"),

    # Go (Home / Back / Settings navigation)
    (r"(?<!\S)(?:వెళ్ళండి|వెళ్ళు|వెళ్ళిపో|vellu|vellandi|जाओ|चलो|jao|chalo|போங்க|போ|po|ponga|ಹೋಗು|ಹೋಗಿ|hogu|പോകൂ|പോകുക|poku|যাও|যান|जा|જાઓ|ਜਾਓ)(?!\S)", "go"),

    # Open (all 10+ languages + polite/colloquial forms + transliterations)
    (r"(?<!\S)(?:తెరవండి|తెరువు|ఓపెన్\s*చేయగలవా|ఓపెన్\s*చేయవా|ఓపెన్\s*చేయండి|ఓపెన్\s*చేయి|ఓపెన్\s*చెయ్యి|ఓపెన్|teruvu|teravandi|open\s*cheyagalava|open\s*cheyava|open\s*cheyyava|open\s*cheyandi|open\s*cheyyi|open\s*cheyi|open\s*chey|open\s*che)(?!\S)", "open"),
    (r"(?<!\S)(?:खोलो|खोलिए|खोलें|खोल\s*दो|ओपन\s*कर\s*दो|ओपन\s*करो|kholo|kholiye|khol\s*do|kholdo|open\s*kardo|open\s*kar\s*do|open\s*karo)(?!\S)", "open"),
    (r"(?<!\S)(?:திறக்கவும்|திறவுங்கள்|திறங்க|திற|தெர|ஓபன்\s*பண்ணுங்க|ஓபன்\s*பண்ணு|thira|open\s*pannu|open\s*pannunga)(?!\S)", "open"),
    (r"(?<!\S)(?:ತೆರೆಯಿರಿ|ತೆರೆ|ಓಪನ್\s*ಮಾಡಿ|ಓಪನ್\s*ಮಾಡು|tereyiri|tere|open\s*madu|open\s*madi)(?!\S)", "open"),
    (r"(?<!\S)(?:തുറക്കൂ|തുറക്കുക|തുറക്കു|ഓപ്പൺ\s*ആക്കൂ|ഓപ്പൺ\s*ആക്കുക|ഓപ്പൺ\s*ചെയ്യൂ|thurakku|thurakkuka|thura)(?!\S)", "open"),
    (r"(?<!\S)(?:খোলো|খুলুন|ওপেন\s*করুন|ওপেন\s*করো|khulo|open\s*koro|open\s*korun)(?!\S)", "open"),
    (r"(?<!\S)(?:उघडा|उघड|सुरू\s*करा|ओपन\s*करा|ughada|ughad|open\s*kara)(?!\S)", "open"),
    (r"(?<!\S)(?:ખોલો|ખોલજો|ખોલ|ઓપન\s*કરો)(?!\S)", "open"),
    (r"(?<!\S)(?:ਖੋਲ੍ਹੋ|ਖੋਲੋ|ਓਪਨ\s*ਕਰੋ)(?!\S)", "open"),
    (r"(?<!\S)(?:ଖୋଲ|khola)(?!\S)", "open"),

    # Battery / Status check colloquial questions
    (r"(?:ఎంత\s*ఉందో\s*చూడు|ఎంత\s*ఉంది\s*చెప్పు|ఎంత\s*ఉంది|\bentha\s+undi(?:\s+cheppu)?\b|कितनी\s*है(?:\s*बताओ)?|कितना\s*है|\bkitni\s+hai\b|\bkitna\s+hai\b|எவ்வளவு\s*இருக்கு|ಎಷ್ಟಿದೆ(?:\s*ನೋಡು)?|എത്രയുണ്ട്|কত\s*আছে(?:\s*দেখাও)?|किती\s*आहे|કેટલી\s*છે|ਕਿੰਨੀ\s*ਹੈ|चेक\s*करो|\bcheck\s*pannu\b)", "check status"),

    # Close
    (r"(?:మూసివేయి|మూయి|క్లోజ్\s*చేయి|क्लोज़\s*करो|क्लोज\s*करो|बंद\s*कर\s*दो|மூடு|க்ளோஸ்\s*பண்ணு|ಮುಚ್ಚು|അടയ്ക്കൂ|বন্ধ\s*করে\s*দাও|बंद\s*करा|બંધ\s*કરો|ਬੰਦ\s*ਕਰੋ)", "close"),

    # Call
    (r"(?:కాల్\s*చేయండి|కాల్\s*చేయి|కాల్\s*చెయ్యి|ఫోన్\s*చేయి|ఫోన్\s*చెయ్యి|\bcall\s*cheyava\b|\bcall\s*cheyyava\b|\bcall\s*cheyi\b|\bcall\s*cheyyi\b|\bphone\s*cheyava\b|\bphone\s*cheyi\b)", "call"),
    (r"(?:कॉल\s*करो|फोन\s*लगाओ|कॉल\s*लगाओ|\bcall\s*kardo\b|\bcall\s*kar\s*do\b|\bcall\s*karo\b|\bphone\s*lagao\b)", "call"),
    (r"(?:கால்\s*பண்ணு|போன்\s*போடு|\bcall\s*pannu\b|\bphone\s*podu\b)", "call"),
    (r"(?:ಕಾಲ್\s*ಮಾಡು|ಫೋನ್\s*ಮಾಡು|\bcall\s*madu\b)", "call"),
    (r"(?:വിളിക്കൂ|കോൾ\s*ചെയ്യൂ|\bvilikku\b)", "call"),
    (r"(?:কল\s*করো|ফোন\s*করো)", "call"),
    (r"(?:कॉल\s*करा|फोन\s*लावा|\bcall\s*kara\b|\bphone\s*lava\b)", "call"),
    (r"(?:કૉલ\s*કરો|ફોન\s*કરો)", "call"),
    (r"(?:ਕਾਲ\s*ਕਰੋ|ਫ਼ੋਨ\s*ਕਰੋ)", "call"),
    (r"(?:କଲ୍\s*କର)", "call"),

    # Send message
    (r"(?:మెసేజ్\s*పెట్టు|మెసేజ్\s*పంపు|మెసేజ్\s*చెయ్యి|\bmessage\s*pettu\b|\bmessage\s*pampu\b)", "send message"),
    (r"(?:मैसेज\s*भेजो|संदेश\s*भेजो|\bmessage\s*bhejo\b)", "send message"),
    (r"(?:மெசேஜ்\s*அனுப்பு|\bmessage\s*anuppu\b)", "send message"),
    (r"(?:ಮೆಸೇಜ್\s*ಕಳಿಸು|\bmessage\s*kalisu\b)", "send message"),
    (r"(?:മെസ്സേജ്\s*അയക്കൂ|മെസേജ്\s*അയക്കൂ|\bmessage\s*ayakkuka\b)", "send message"),
    (r"(?:মেসেজ\s*পাঠাও|\bmessage\s*pathao\b)", "send message"),
    (r"(?:मेसेज\s*पाठवा|\bmessage\s*pathva\b)", "send message"),
    (r"(?:મેસેજ\s*મોકલો)", "send message"),
    (r"(?:ਮੈਸੇਜ\s*ਭੇਜੋ)", "send message"),
    (r"(?:ମେସେଜ୍\s*ପଠାଅ|\bmessage\s*pathao\b)", "send message"),
    (r"(?:\bput\s+whatsapp\s+message\b|\bdrop\s+whatsapp\s+message\b)", "send whatsapp message"),
    (r"(?:\bput\s+message\b|\bkeep\s+message\b|\bdrop\s+message\b)", "send message"),

    # Common kinship names (optional helper when stored in contacts)
    (r"(?:నాన్న\s*కి|నాన్నకి|నాన్న|पापा\s*को|पापा|அப்பாவுக்கு|அப்பா|ಅಪ್ಪನಿಗೆ|ಅಪ್ಪ|അച്ഛനെ|അച്ഛൻ|বাবাকে|বাবা|बाबांना|बाबा|પપ્પાને|પપ્પા|ਪਾਪਾ\s*ਨੂੰ|ਪਾਪਾ|ବାପାଙ୍କୁ|ବାପା)", "nanna"),
    (r"(?:అమ్మ\s*కి|అమ్మకి|అమ్మ|मम्मी\s*को|मम्मी|माँ|அம்மாவுக்கு|அம்மா|ಅಮ್ಮನಿಗೆ|ಅಮ್ಮ|അമ്മയെ|അമ്മ|মাকে|মা|आईला|आई|મમ્મીને|મમ્મી|ਮੰਮੀ\s*ਨੂੰ|ਮੰਮੀ|ମାଆଙ୍କୁ|ମାଆ)", "amma"),

    # Yes / No
    (r"(?<!\S)(?:అవును|avunu|సరే|sare|हाँ|haan|ஆமா|aama|சரி|sari|ಹೌದು|haudu|അതെ|হ্যাঁ|हो|હા|ਹਾਂ|ହଁ)(?!\S)", "yes"),
    (r"(?<!\S)(?:వద్దు|vaddu|కాదు|kaadu|नहीं|nahi|இல்லை|illai|வேண்டாம்|vendaam|ಬೇಡ|beda|ഇಲ್ಲ|illa|വേണ്ട|না|नाही|nako|ના|ਨਹੀਂ|ନା)(?!\S)", "no"),
]

# Postposition particles (native & Romanized) attached after canonical tokens
_TRAILING_CASE_MARKERS = (
    r"(?:కి|కు|ను|ని|కోసం|లో|పై|को|में|से|पर|के\s*लिए|க்கு|ஐ|ல்|ಗೆ|ನ್ನು|ಲ್ಲಿ|ക്ക്|നെ|ൽ|কে|রে|লা|ने|ને|માં|ਨੂੰ|ਤੇ|କୁ|ଙ୍କୁ)"
)


def normalize_command(raw_text: str, detection: LanguageDetectionResult | None = None) -> NormalizationResult:
    """Safely normalize multilingual/mixed-language commands without destroying entities."""
    if not raw_text:
        return NormalizationResult("", "", [])

    steps: list[str] = []
    # Step 1: Unicode NFC + zero-width cleanup + trim outer punctuation (preserve Indic marks!)
    text = unicodedata.normalize("NFC", raw_text)
    text = text.replace("\u200c", "").replace("\u200d", "").replace("\ufeff", "")
    text = re.sub(r"^\s*[.!?,;:\"']+|[.!?,;:\"']+\s*$", "", text).strip()
    if text != raw_text:
        steps.append("unicode_nfc_and_trim")

    # Step 2: Canonicalize known app names (native scripts & colloquial spellings)
    before = text
    for pat, rep in APP_NAME_SYNONYMS:
        text = re.sub(pat, f" {rep} ", text, flags=re.IGNORECASE)
    if text != before:
        steps.append("canonicalize_app_names")

    # Step 3: Canonicalize device nouns (flashlight, screenshot, volume, battery, home, back)
    before = text
    for pat, rep in DEVICE_NOUN_SYNONYMS:
        text = re.sub(pat, f" {rep} ", text, flags=re.IGNORECASE)
    if text != before:
        steps.append("canonicalize_device_nouns")

    # Step 4: Canonicalize Indic/transliterated verbs & action phrases
    before = text
    for pat, rep in INDIC_ACTION_SYNONYMS:
        text = re.sub(pat, f" {rep} ", text, flags=re.IGNORECASE)
    if text != before:
        steps.append("canonicalize_indic_verbs")

    # Step 5: Clean leftover trailing Indic case markers & polite fillers (preserving quoted/message bodies)
    before = text
    text = re.sub(
        rf"\b([a-zA-Z0-9]+)\s*{_TRAILING_CASE_MARKERS}(?=\s|$)",
        r"\1",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(home|back|settings|battery|volume|screenshot|flashlight|whatsapp|youtube)\s+(?:ki|ku|ko|ka|ke|lo|par|pe|te|ge|kku|il|nu|var|madhe)\b",
        r"\1",
        text,
        flags=re.IGNORECASE,
    )
    # Strip polite/colloquial conversational particles (only outside 'saying / type / message' content)
    if not re.search(r"\b(?:saying|type|message|search)\b", text, re.IGNORECASE):
        text = re.sub(
            r"(?:^|\s+)(?:hello|hi|hey|please|plz|kindly|could\s+you|can\s+you|would\s+you|"
            r"okasari|oka\s+sari|ek\s+baar|na\s+phone[\-\s]*lo|phone[\-\s]*lo|in\s+my\s+phone|my\s+phone|phone\s+mein|"
            r"bhai|yaar|bro|దయచేసి|కొంచెం|ఒకసారి|జరా|जरा|ज़रा|थोड़ा|थोड़ी|एक\s+बार|कृपया|भाई|यार|"
            r"கொஞ்சம்|தயவுசெய்து|கிருபயா|ಸ್ವಲ್ಪ|ദയവായി|দয়া\s*করে|જરા|ਕਿਰਪਾ\s*ਕਰਕੇ|"
            r"dayachesi|konchem|zara|thoda|kripaya)(?=\s|$)",
            " ",
            text,
            flags=re.IGNORECASE,
        )
        # Clean Telugu/Tenglish postposition 'ni' before open/close/call (e.g. 'Big B ni open che')
        text = re.sub(r"\s+\bni\b(?=\s+(?:open|close|call|launch|turn)\b)", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s+\b(?:che|chey|cheyi|cheyyi|cheyandi|cheyava|cheyyava|cheyagalava)\b(?=$|\s)", "", text, flags=re.IGNORECASE)
    # Strip trailing standalone Indic auxiliary imperatives left over after noun/verb swap
    text = re.sub(
        r"(?:^|\s+)(?:చేయి|చెయ్యి|చేయండి|करो|करें|कर\s*दो|पண்ணு|பண்ணு|பண்ணுங்கள்|பண்ணுங்க|ಮಾಡು|ಮಾಡಿ|ചെയ്യൂ|ചെയ്യുക|করো|করুন|करा|કરો|ਕਰੋ|କର)(?=\s|$)",
        " ",
        text,
    )
    text = re.sub(r"\s+", " ", text).strip()
    if text != before:
        steps.append("cleanup_postpositions")

    # Step 6: Safe SOV -> SVO inversion for canonicalized action structures
    before = text
    # Pattern A: "<obj> <verb>" -> "<verb> <obj>"
    text = re.sub(
        r"^(?P<obj>.+?)\s+(?P<verb>turn\s+on|turn\s+off|increase|decrease|open|close|launch|start|call|dial|take|go)$",
        r"\g<verb> \g<obj>",
        text,
        flags=re.IGNORECASE,
    ).strip()
    # Pattern B: "call <name> <postposition>" or "<name> <postposition> call"
    text = re.sub(
        r"\bcall\s+(?:to\s+)?(?P<name>.+?)\s+(?:ki|ko|ku|kku|ge|la|nu|ne)\b",
        r"call \g<name>",
        text,
        flags=re.IGNORECASE,
    ).strip()
    text = re.sub(
        r"^(?P<name>.+?)\s+(?:ki|ko|ku|kku|ge|la|nu|ne)\s+call$",
        r"call \g<name>",
        text,
        flags=re.IGNORECASE,
    ).strip()
    # Pattern C: "<noun> go" / "go <noun>" for home/back/settings
    text = re.sub(r"^(?:home\s+go|go\s+(?:to\s+)?(?:the\s+)?home(?:\s+screen)?)$", "go home", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:back\s+go|go\s+(?:to\s+)?back)$", "go back", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:go\s+(?:to\s+)?settings)$", "open settings", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    if text != before:
        steps.append("sov_to_svo_inversion")

    return NormalizationResult(original_text=raw_text, normalized_text=text, steps_applied=steps)

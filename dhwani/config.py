"""Central configuration, app registry, and security helpers for Dhwani."""

from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import shutil

try:
    from dotenv import load_dotenv
    _ROOT = Path(__file__).resolve().parent.parent
    load_dotenv(_ROOT / ".env", override=False)
    load_dotenv(_ROOT / "artemis" / ".env", override=False)
except ImportError:
    pass


WORKSPACE_DIR: Path = Path(__file__).resolve().parent.parent
ARTEMIS_DIR: Path = WORKSPACE_DIR / "artemis"
MEMORY_FILE: Path = WORKSPACE_DIR / "user_memory.json"
PENDING_CONFIRMATION_FILE: Path = WORKSPACE_DIR / "pending_confirmation.json"

ADB_TIMEOUT_SEC: float = float(os.getenv("DHWANI_ADB_TIMEOUT", "6.0"))
ARTEMIS_TIMEOUT_SEC: float = float(os.getenv("DHWANI_ARTEMIS_TIMEOUT", "180.0"))
DEV_DIAGNOSTICS: bool = os.getenv("DHWANI_DEV_MODE", "1").strip().lower() in {"1", "true", "yes"}

WAKE_WORD: str = (os.getenv("DHWANI_WAKE_WORD", "meow").strip().lower() or "meow")
WAKE_WORD_SENSITIVITY: float = max(0.1, min(1.0, float(os.getenv("DHWANI_WAKE_WORD_SENSITIVITY", "0.65"))))
WAKE_WORD_MODEL_DIR: Path = Path(
    os.getenv("DHWANI_WAKE_MODEL_DIR", str(WORKSPACE_DIR / ".models" / "vosk-model-small-en-in-0.4"))
)


def get_wake_word(override: str | None = None) -> str:
    """Return active lowercase wake word (env DHWANI_WAKE_WORD or default 'meow')."""
    raw = override if (override and override.strip()) else os.getenv("DHWANI_WAKE_WORD", WAKE_WORD)
    clean = (raw or "meow").strip().lower()
    return clean or "meow"


def get_wake_word_sensitivity(override: float | None = None) -> float:
    """Return normalized wake-word sensitivity in [0.1, 1.0]."""
    val = override if override is not None else float(os.getenv("DHWANI_WAKE_WORD_SENSITIVITY", str(WAKE_WORD_SENSITIVITY)))
    return max(0.1, min(1.0, float(val)))


def get_flask_secret_key() -> str:
    """Return configured Flask secret key or a safe ephemeral key."""
    return os.getenv("DHWANI_SECRET_KEY") or os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)


def find_adb_binary() -> str:
    """Locate the ADB executable safely."""
    candidates = [
        os.getenv("ADB_PATH"),
        shutil.which("adb"),
        r"C:\Users\Asus\Downloads\Android\platform-tools-latest-windows\platform-tools\adb.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\platform-tools\adb.exe"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(candidate)
    return "adb"


def find_artemis_python() -> str:
    """Locate the Python interpreter for Artemis (.venv preferred)."""
    venv_py = ARTEMIS_DIR / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return str(venv_py)
    import sys
    return sys.executable


# Centralized Application Registry (single source of truth)
APP_REGISTRY: dict[str, dict] = {
    # Quick Commerce & Grocery
    "blinkit": {"package": "com.grofers.customerapp", "category": "grocery", "name": "Blinkit", "aliases": ["grofers"]},
    "zepto": {"package": "com.zeptoconsumerapp", "category": "grocery", "name": "Zepto", "aliases": []},
    "instamart": {"package": "in.swiggy.android", "category": "grocery", "name": "Swiggy Instamart", "aliases": ["swiggy instamart"]},
    "bigbasket": {"package": "com.bigbasket.mobileapp", "category": "grocery", "name": "BigBasket", "aliases": ["big basket", "bbnow", "bb now", "big b", "bigb"]},

    # Food Delivery
    "swiggy": {"package": "in.swiggy.android", "category": "food", "name": "Swiggy", "aliases": []},
    "zomato": {"package": "com.application.zomato", "category": "food", "name": "Zomato", "aliases": []},
    "eatsure": {"package": "com.done.faasos", "category": "food", "name": "EatSure", "aliases": ["eat sure"]},

    # Shopping & E-Commerce
    "amazon": {"package": "in.amazon.mShop.android.shopping", "category": "shopping", "name": "Amazon", "aliases": ["amazon shopping"]},
    "flipkart": {"package": "com.flipkart.android", "category": "shopping", "name": "Flipkart", "aliases": []},
    "meesho": {"package": "com.meesho.supply", "category": "shopping", "name": "Meesho", "aliases": []},
    "myntra": {"package": "com.myntra.android", "category": "shopping", "name": "Myntra", "aliases": []},
    "ajio": {"package": "com.ril.ajio", "category": "shopping", "name": "Ajio", "aliases": []},

    # Payments & UPI
    "google pay": {"package": "com.google.android.apps.nbu.paisa.user", "category": "payments", "name": "Google Pay", "aliases": ["gpay", "g pay"]},
    "phonepe": {"package": "com.phonepe.app", "category": "payments", "name": "PhonePe", "aliases": ["phone pe", "phone pay"]},
    "paytm": {"package": "net.one97.paytm", "category": "payments", "name": "Paytm", "aliases": ["pay tm"]},
    "bhim": {"package": "in.org.npci.upiapp", "category": "payments", "name": "BHIM", "aliases": ["bhim upi"]},

    # Rides & Travel
    "uber": {"package": "com.ubercab", "category": "ride", "name": "Uber", "aliases": []},
    "ola": {"package": "com.olacabs.customer", "category": "ride", "name": "Ola", "aliases": ["ola cabs"]},
    "rapido": {"package": "com.rapido.passenger", "category": "ride", "name": "Rapido", "aliases": []},
    "redbus": {"package": "in.redbus.android", "category": "travel", "name": "redBus", "aliases": ["red bus"]},
    "irctc": {"package": "cris.org.in.prs.ima", "category": "travel", "name": "IRCTC Rail Connect", "aliases": ["irctc rail"]},

    # Social & Messaging
    "whatsapp": {"package": "com.whatsapp", "category": "social", "name": "WhatsApp", "aliases": ["whats app", "watsapp", "what's up"]},
    "youtube": {"package": "com.google.android.youtube", "category": "video", "name": "YouTube", "aliases": ["you tube", "yt"]},
    "instagram": {"package": "com.instagram.android", "category": "social", "name": "Instagram", "aliases": ["insta"]},
    "facebook": {"package": "com.facebook.katana", "category": "social", "name": "Facebook", "aliases": ["fb"]},
    "telegram": {"package": "org.telegram.messenger", "category": "social", "name": "Telegram", "aliases": []},
    "snapchat": {"package": "com.snapchat.android", "category": "social", "name": "Snapchat", "aliases": ["snap"]},
    "twitter": {"package": "com.twitter.android", "category": "social", "name": "Twitter / X", "aliases": ["x"]},
    "linkedin": {"package": "com.linkedin.android", "category": "social", "name": "LinkedIn", "aliases": []},
    "gmail": {"package": "com.google.android.gm", "category": "communication", "name": "Gmail", "aliases": ["mail", "email"]},

    # Entertainment & Music
    "hotstar": {"package": "in.startv.hotstar", "category": "ott", "name": "Disney+ Hotstar", "aliases": ["disney hotstar"]},
    "jiocinema": {"package": "com.jio.media.ondemand", "category": "ott", "name": "JioCinema", "aliases": ["jio cinema"]},
    "netflix": {"package": "com.netflix.mediaclient", "category": "ott", "name": "Netflix", "aliases": []},
    "prime video": {"package": "com.amazon.avod.thirdpartyclient", "category": "ott", "name": "Prime Video", "aliases": ["amazon prime", "prime"]},
    "spotify": {"package": "com.spotify.music", "category": "music", "name": "Spotify", "aliases": []},
    "wynk": {"package": "com.bsbportal.music", "category": "music", "name": "Wynk Music", "aliases": ["wynk music"]},
    "jiosaavn": {"package": "com.jio.media.jiobeats", "category": "music", "name": "JioSaavn", "aliases": ["saavn", "jio saavn"]},

    # Core Android & Samsung Tools
    "play store": {"package": "com.android.vending", "category": "store", "name": "Google Play Store", "aliases": ["playstore", "google play store"]},
    "chrome": {"package": "com.android.chrome", "category": "browser", "name": "Google Chrome", "aliases": ["browser", "google chrome"]},
    "settings": {"intent": "android.settings.SETTINGS", "package": "com.android.settings", "category": "system", "name": "Settings", "aliases": ["device settings", "phone settings"]},
    "camera": {"intent": "android.media.action.STILL_IMAGE_CAMERA", "category": "system", "name": "Camera", "aliases": []},
    "gallery": {"package": "com.sec.android.gallery3d", "alt_packages": ["com.google.android.apps.photos"], "category": "media", "name": "Gallery", "aliases": []},
    "photos": {"package": "com.google.android.apps.photos", "category": "media", "name": "Google Photos", "aliases": ["google photos"]},
    "calculator": {"package": "com.sec.android.app.popupcalculator", "alt_packages": ["com.google.android.calculator"], "category": "tools", "name": "Calculator", "aliases": ["calc"]},
    "files": {"package": "com.sec.android.app.myfiles", "alt_packages": ["com.google.android.documentsui", "com.google.android.apps.nbu.files"], "category": "tools", "name": "Files", "aliases": ["my files", "file manager"]},
    "clock": {"intent": "android.intent.action.SHOW_ALARMS", "category": "tools", "name": "Clock", "aliases": ["alarm", "alarms"]},
    "phone": {"intent": "android.intent.action.DIAL", "category": "communication", "name": "Phone", "aliases": ["dialer"]},
    "messages": {"package": "com.samsung.android.messaging", "alt_packages": ["com.google.android.apps.messaging"], "category": "communication", "name": "Messages", "aliases": ["sms"]},
    "maps": {"package": "com.google.android.apps.maps", "category": "navigation", "name": "Google Maps", "aliases": ["google maps"]},
    "where is my train": {"package": "com.whereismytrain.android", "category": "travel", "name": "Where is my Train", "aliases": ["where is my train", "train app"]},
    "chess": {"package": "com.chess", "category": "games", "name": "Chess", "aliases": ["chess.com"]},
    "truecaller": {"package": "com.truecaller", "category": "communication", "name": "Truecaller", "aliases": []},
    "chatgpt": {"package": "com.openai.chatgpt", "category": "tools", "name": "ChatGPT", "aliases": ["chat gpt"]},
    "gemini": {"package": "com.google.android.apps.bard", "category": "tools", "name": "Gemini", "aliases": ["google gemini"]},
}

CATEGORY_FALLBACKS: dict[str, list[str]] = {
    "grocery": ["zepto", "blinkit", "instamart", "bigbasket"],
    "food": ["swiggy", "zomato", "eatsure"],
    "shopping": ["amazon", "flipkart", "meesho", "myntra"],
    "payments": ["google pay", "phonepe", "paytm", "bhim"],
    "ride": ["uber", "ola", "rapido"],
    "ott": ["hotstar", "jiocinema", "netflix", "prime video", "youtube"],
    "media": ["gallery", "photos"],
}

# Build fast alias -> canonical registry key index
APP_ALIAS_INDEX: dict[str, str] = {}
for _key, _info in APP_REGISTRY.items():
    APP_ALIAS_INDEX[_key] = _key
    APP_ALIAS_INDEX[_info["name"].lower()] = _key
    for _alias in _info.get("aliases", []):
        APP_ALIAS_INDEX[_alias.lower()] = _key


SENSITIVE_INTENTS: set[str] = {
    "SEND_WHATSAPP",
    "CALL_CONTACT",
    "CLOSE_APP",
}

SENSITIVE_GOAL_KEYWORDS: tuple[str, ...] = (
    "send ", "message", "whatsapp", "sms", "email", "mail", "reply",
    "delete", "remove", "uninstall", "erase", "clear all",
    "pay ", "payment", "upi", "transfer", "buy ", "order ", "checkout",
    "factory reset", "reset ", "disable ", "turn off security", "permission",
    "call ", "dial ",
)


_SECRET_PATTERNS = [
    re.compile(r"(vach_[A-Za-z0-9_\-]+)"),
    re.compile(r"(AIza[0-9A-Za-z_\-]{15,})"),
    re.compile(r"(sk-[A-Za-z0-9_\-]{15,})"),
    re.compile(r"(sk-or-[A-Za-z0-9_\-]{15,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\._\-]{10,})", re.IGNORECASE),
]


def sanitize_diagnostic_text(text: str | None) -> str:
    """Redact potential API keys, tokens, or sensitive credentials from diagnostic strings."""
    if not text:
        return ""
    sanitized = str(text)
    for pat in _SECRET_PATTERNS:
        sanitized = pat.sub("[REDACTED]", sanitized)
    return sanitized

# Copyright 2026 Dhwani Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Pan-Indian Multilingual Speech-to-Text & Text-to-Speech Bridge using Sarvam AI.

Integrates:
- Sarvam Saaras v4 (STT) — `POST https://api.sarvam.ai/speech-to-text`
  Supports modes: transcribe, translate, verbatim, translit, codemix.
- Sarvam Bulbul v3 (TTS) — `POST https://api.sarvam.ai/text-to-speech`
  Supports 11 Indian languages + Indian English with 37 named speakers.

Preserves the exact interface & dataclasses (`STTResult`, `TTSResult`) used by
`dhwani.voice_provider` and `dhwani.voice_session.VoiceSessionManager`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import io
import os
from pathlib import Path
import threading
import time
import wave

import requests
from requests.adapters import HTTPAdapter
import sounddevice as sd
import soundfile as sf

_PLAYBACK_LOCK = threading.Lock()

# ==============================================================================
# Pan-Indian Language Configuration (STT & TTS)
# ==============================================================================
PAN_INDIAN_LANGUAGES = {
    "en-IN": {
        "name": "English",
        "native": "English (India)",
        "stt_code": "en-IN",
        "tts_code": "en-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "te-IN": {
        "name": "Telugu",
        "native": "తెలుగు",
        "stt_code": "te-IN",
        "tts_code": "te-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "hi-IN": {
        "name": "Hindi",
        "native": "हिन्दी",
        "stt_code": "hi-IN",
        "tts_code": "hi-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "ta-IN": {
        "name": "Tamil",
        "native": "தமிழ்",
        "stt_code": "ta-IN",
        "tts_code": "ta-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "kn-IN": {
        "name": "Kannada",
        "native": "ಕನ್ನಡ",
        "stt_code": "kn-IN",
        "tts_code": "kn-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "ml-IN": {
        "name": "Malayalam",
        "native": "മലയാളം",
        "stt_code": "ml-IN",
        "tts_code": "ml-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "bn-IN": {
        "name": "Bengali",
        "native": "বাংলা",
        "stt_code": "bn-IN",
        "tts_code": "bn-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "mr-IN": {
        "name": "Marathi",
        "native": "मराठी",
        "stt_code": "mr-IN",
        "tts_code": "mr-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "gu-IN": {
        "name": "Gujarati",
        "native": "ગુજરાતી",
        "stt_code": "gu-IN",
        "tts_code": "gu-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "pa-IN": {
        "name": "Punjabi",
        "native": "ਪੰਜਾਬੀ",
        "stt_code": "pa-IN",
        "tts_code": "pa-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
    "or-IN": {
        "name": "Odia",
        "native": "ଓଡ଼ିଆ",
        "stt_code": "or-IN",
        "tts_code": "or-IN",
        "default_voice": "priya",
        "fallback_voices": ["simran", "aditya", "ishita", "shubh"],
    },
}

LANGUAGE_ALIASES = {
    "en": "en-IN", "english": "en-IN", "en-in": "en-IN", "indian english": "en-IN",
    "te": "te-IN", "telugu": "te-IN", "te-in": "te-IN", "తెలుగు": "te-IN",
    "ta": "ta-IN", "tamil": "ta-IN", "ta-in": "ta-IN", "தமிழ்": "ta-IN",
    "kn": "kn-IN", "kannada": "kn-IN", "kn-in": "kn-IN", "ಕನ್ನಡ": "kn-IN",
    "hi": "hi-IN", "hindi": "hi-IN", "hi-in": "hi-IN", "हिन्दी": "hi-IN", "हिंदी": "hi-IN",
    "ml": "ml-IN", "malayalam": "ml-IN", "ml-in": "ml-IN", "മലയാളം": "ml-IN",
    "bn": "bn-IN", "bengali": "bn-IN", "bangla": "bn-IN", "bn-in": "bn-IN", "বাংলা": "bn-IN",
    "mr": "mr-IN", "marathi": "mr-IN", "mr-in": "mr-IN", "मराठी": "mr-IN",
    "gu": "gu-IN", "gujarati": "gu-IN", "gu-in": "gu-IN", "ગુજરાતી": "gu-IN",
    "pa": "pa-IN", "punjabi": "pa-IN", "pa-in": "pa-IN", "ਪੰਜਾਬੀ": "pa-IN",
    "or": "or-IN", "odia": "or-IN", "oriya": "or-IN", "or-in": "or-IN", "ଓଡ଼ିଆ": "or-IN",
}


@dataclass
class STTResult:
    ok: bool
    status: str  # recognized | empty_transcript | unconfigured | unsupported_language | audio_missing | timeout | network_error | http_error | invalid_response
    transcript: str = ""
    language_code: str = "en-IN"
    latency_ms: float = 0.0
    http_status: int | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status": self.status,
            "transcript": self.transcript,
            "language_code": self.language_code,
            "latency_ms": round(self.latency_ms, 1),
            "http_status": self.http_status,
            "error": self.error,
        }


@dataclass
class TTSResult:
    ok: bool
    status: str  # synthesized | unconfigured | unsupported_language | timeout | network_error | http_error | empty_audio
    audio_path: str = ""
    language_code: str = "en-IN"
    voice: str = "priya"
    bytes_len: int = 0
    latency_ms: float = 0.0
    http_status: int | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status": self.status,
            "audio_path": self.audio_path,
            "language_code": self.language_code,
            "voice": self.voice,
            "bytes_len": self.bytes_len,
            "latency_ms": round(self.latency_ms, 1),
            "http_status": self.http_status,
            "error": self.error,
        }


def is_supported_language(lang_input: str | None) -> bool:
    if not lang_input:
        return False
    cleaned = str(lang_input).strip().lower().replace("_", "-")
    return cleaned in LANGUAGE_ALIASES or any(k.lower() == cleaned for k in PAN_INDIAN_LANGUAGES)


def resolve_language(lang_input: str | None) -> str:
    """Resolve arbitrary language name or abbreviation into a canonical language code."""
    if not lang_input or str(lang_input).strip().lower() == "auto":
        return "en-IN"
    cleaned = str(lang_input).strip().lower()
    return LANGUAGE_ALIASES.get(cleaned, LANGUAGE_ALIASES.get(cleaned.replace("_", "-"), "en-IN"))


def play_audio_file(audio_path: str, output_device: int | str | None = None) -> tuple[bool, str | None]:
    """Play WAV audio synchronously under a playback lock to prevent overlapping speech."""
    if not audio_path or not os.path.exists(audio_path):
        return False, f"Audio file '{audio_path}' missing."
    with _PLAYBACK_LOCK:
        try:
            data, fs = sf.read(audio_path, dtype="float32")
            if len(data) == 0:
                return False, "Audio file is empty."
            dev_arg = None
            if output_device not in (None, ""):
                dev_arg = int(output_device) if str(output_device).isdigit() else output_device
            sd.play(data, fs, device=dev_arg)
            sd.wait()
            return True, None
        except Exception as exc:
            print(f"[AudioPlay] Warning: Could not play audio through speakers: {exc}")
            return False, f"Speaker playback error: {exc}"

try:
    from dotenv import load_dotenv
    load_dotenv()
    load_dotenv(Path(__file__).resolve().parent / ".env")
    load_dotenv(Path(__file__).resolve().parent / "artemis" / ".env")
except ImportError:
    pass

# ==============================================================================
# Sarvam AI Endpoints & Defaults
# ==============================================================================
SARVAM_STT_ENDPOINT = "https://api.sarvam.ai/speech-to-text"
SARVAM_TTS_ENDPOINT = "https://api.sarvam.ai/text-to-speech"
SARVAM_TRANSLATE_ENDPOINT = "https://api.sarvam.ai/translate"
SARVAM_CHAT_ENDPOINT = "https://api.sarvam.ai/v2/chat/completions"
SARVAM_DECISIONS_ENDPOINT = "https://api.sarvam.ai/v2/systemone"

DEFAULT_STT_MODEL = "saaras:v4"
DEFAULT_STT_MODE = "codemix"
VALID_STT_MODES = frozenset({"transcribe", "translate", "verbatim", "translit", "codemix"})
MAX_STT_KEYTERMS = 50

DEFAULT_TTS_MODEL = "bulbul:v3"
DEFAULT_TTS_SPEAKER = "priya"
DEFAULT_TTS_FALLBACK_SPEAKER = "shubh"
DEFAULT_TTS_SAMPLE_RATE = 22050
MAX_TTS_CHARS = 2500

DEFAULT_TRANSLATE_MODEL = "mayura:v1"
DEFAULT_VISION_MODEL = "gemma4"

# Canonical Dhwani code -> Sarvam BCP-47 code (Odia uses od-IN on Sarvam)
SARVAM_LANG_MAP: dict[str, str] = {
    "en-IN": "en-IN",
    "te-IN": "te-IN",
    "hi-IN": "hi-IN",
    "ta-IN": "ta-IN",
    "kn-IN": "kn-IN",
    "ml-IN": "ml-IN",
    "bn-IN": "bn-IN",
    "mr-IN": "mr-IN",
    "gu-IN": "gu-IN",
    "pa-IN": "pa-IN",
    "or-IN": "od-IN",
}
SARVAM_REVERSE_LANG_MAP: dict[str, str] = {v: k for k, v in SARVAM_LANG_MAP.items()}
SARVAM_REVERSE_LANG_MAP["od-in"] = "or-IN"

# Complete verified Bulbul v3 named speakers (lowercase)
ALL_BULBUL_V3_SPEAKERS: frozenset[str] = frozenset({
    # Male
    "shubh", "aditya", "rahul", "amit", "dev", "ratan", "varun", "manan",
    "sumit", "kabir", "aayan", "ashutosh", "advait", "anand", "tarun", "sunny",
    "mani", "gokul", "vijay", "mohit", "rehan", "soham",
    # Female
    "ritu", "priya", "neha", "pooja", "simran", "kavya", "ishita", "shreya",
    "roopa", "tanya", "shruti", "suhani", "kavitha", "rupali", "amelia", "sophia",
})

# Curated voices surfaced in WebUI selector
SARVAM_VOICES: list[dict[str, str]] = [
    {"id": "priya", "label": "Priya", "style": "Universal", "gender": "F", "desc": "Warm & Universal Female Voice (Bulbul v3)"},
    {"id": "simran", "label": "Simran", "style": "Expressive", "gender": "F", "desc": "Expressive Modern Female Voice (Bulbul v3)"},
    {"id": "aditya", "label": "Aditya", "style": "Deep Male", "gender": "M", "desc": "Clear & Confident Male Voice (Bulbul v3)"},
    {"id": "ishita", "label": "Ishita", "style": "Soft", "gender": "F", "desc": "Soft & Calm Female Voice (Bulbul v3)"},
    {"id": "shubh", "label": "Shubh", "style": "Default", "gender": "M", "desc": "Sarvam Default Conversational Male Voice (Bulbul v3)"},
]

# Graceful mapping for legacy Gnani voice names so existing callers/configs keep working
LEGACY_VOICE_MAP: dict[str, str] = {
    "lakshmi": "priya",
    "shivani": "simran",
    "avinash": "aditya",
    "nalini": "ishita",
    "chitralekha": "kavya",
    "manoj": "rahul",
}

_THREAD_LOCAL = threading.local()

LAST_STT_LATENCY_MS: float = 0.0
LAST_TTS_LATENCY_MS: float = 0.0


def _get_http_session() -> requests.Session:
    """Return a per-thread persistent HTTP session for safe TLS/TCP reuse with api.sarvam.ai."""
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        _THREAD_LOCAL.session = sess
    return sess


def _reset_http_session() -> None:
    """Discard stale thread-local keep-alive session after socket timeout/reset."""
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is not None:
        try:
            sess.close()
        except Exception:
            pass
        _THREAD_LOCAL.session = None


def get_api_key() -> str:
    return (os.getenv("SARVAM_API_KEY") or "").strip()


def get_stt_model() -> str:
    return (os.getenv("SARVAM_STT_MODEL") or DEFAULT_STT_MODEL).strip() or DEFAULT_STT_MODEL


def get_stt_mode() -> str:
    mode = (os.getenv("SARVAM_STT_MODE") or DEFAULT_STT_MODE).strip().lower()
    return mode if mode in VALID_STT_MODES else DEFAULT_STT_MODE


def get_tts_model() -> str:
    return (os.getenv("SARVAM_TTS_MODEL") or DEFAULT_TTS_MODEL).strip() or DEFAULT_TTS_MODEL


def get_tts_sample_rate() -> int:
    try:
        sr = int(os.getenv("SARVAM_TTS_SAMPLE_RATE", str(DEFAULT_TTS_SAMPLE_RATE)))
        if sr in {8000, 16000, 22050, 24000, 32000, 44100, 48000}:
            return sr
    except ValueError:
        pass
    return DEFAULT_TTS_SAMPLE_RATE


def get_last_stt_latency_ms() -> float:
    return LAST_STT_LATENCY_MS


def get_last_tts_latency_ms() -> float:
    return LAST_TTS_LATENCY_MS


def to_sarvam_language_code(lang: str | None) -> str:
    """Convert Dhwani/ISO language input to Sarvam BCP-47 code (`unknown` for auto)."""
    if not lang or str(lang).strip().lower() == "auto":
        return "unknown"
    cleaned = str(lang).strip().lower().replace("_", "-")
    if cleaned == "od-in":
        return "od-IN"
    canonical = resolve_language(lang)
    return SARVAM_LANG_MAP.get(canonical, canonical)


def from_sarvam_language_code(code: str | None) -> str:
    """Convert Sarvam response language code (e.g. `od-IN`) back to canonical Dhwani code."""
    if not code or str(code).strip().lower() == "unknown":
        return "en-IN"
    raw = str(code).strip()
    if raw in SARVAM_REVERSE_LANG_MAP:
        return SARVAM_REVERSE_LANG_MAP[raw]
    if raw.lower() in SARVAM_REVERSE_LANG_MAP:
        return SARVAM_REVERSE_LANG_MAP[raw.lower()]
    return resolve_language(raw)


def resolve_speaker(voice: str | None, model: str | None = None) -> str:
    """Resolve UI/legacy voice names to a valid lowercase Sarvam Bulbul speaker."""
    env_default = (os.getenv("SARVAM_TTS_SPEAKER") or DEFAULT_TTS_SPEAKER).strip().lower()
    raw = (voice or env_default or DEFAULT_TTS_SPEAKER).strip().lower()
    mapped = LEGACY_VOICE_MAP.get(raw, raw)
    active_model = (model or get_tts_model()).lower()
    # For bulbul:v4-flash persona names like `simran_en_customer` contain underscores; pass through as-is.
    if active_model.startswith("bulbul:v4"):
        return mapped if "_" in mapped else "shubh_enhi_ads"
    if mapped in ALL_BULBUL_V3_SPEAKERS:
        return mapped
    return DEFAULT_TTS_FALLBACK_SPEAKER


def _auth_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers: dict[str, str] = {"api-subscription-key": get_api_key()}
    if extra:
        headers.update(extra)
    return headers


def _combine_wav_chunks(chunks: list[bytes]) -> bytes:
    """Concatenate one or more base64-decoded WAV byte chunks into a single valid WAV."""
    valid = [c for c in chunks if c]
    if not valid:
        return b""
    if len(valid) == 1:
        return valid[0]
    try:
        out_buf = io.BytesIO()
        params = None
        with wave.open(out_buf, "wb") as out_wav:
            for idx, chunk in enumerate(valid):
                with wave.open(io.BytesIO(chunk), "rb") as in_wav:
                    if idx == 0:
                        params = in_wav.getparams()
                        out_wav.setparams(params)
                    out_wav.writeframes(in_wav.readframes(in_wav.getnframes()))
        return out_buf.getvalue()
    except Exception:
        # Fallback to first chunk if payload uses a non-WAV codec (e.g. mp3)
        return valid[0]


# ==============================================================================
# Speech-to-Text (STT) via Sarvam Saaras v4
# ==============================================================================
def transcribe_audio_detailed(
    audio_path: str,
    lang: str = "en-IN",
    timeout: float = 15.0,
    mode: str | None = None,
    keyterms: list[str] | None = None,
    http_post=None,
) -> STTResult:
    """Upload WAV audio to Sarvam AI Saaras STT and return a structured STTResult."""
    global LAST_STT_LATENCY_MS
    post_fn = http_post or _get_http_session().post

    api_key = get_api_key()
    if not api_key:
        return STTResult(False, "unconfigured", error="SARVAM_API_KEY is not configured.")

    lang_raw = str(lang or "").strip().lower()
    if lang_raw and lang_raw not in {"auto", "unknown"} and lang_raw.replace("_", "-") != "od-in":
        if not is_supported_language(lang):
            return STTResult(
                False,
                "unsupported_language",
                language_code=str(lang),
                error=f"Unsupported STT language '{lang}'.",
            )

    if not audio_path or not os.path.exists(audio_path):
        return STTResult(False, "audio_missing", error=f"Audio file '{audio_path}' not found.")

    if os.path.getsize(audio_path) < 512:
        return STTResult(False, "audio_missing", error="Audio file is too small or incomplete for STT.")

    sarvam_lang = to_sarvam_language_code(lang)
    stt_model = get_stt_model()
    stt_mode = (mode or get_stt_mode()).strip().lower()
    if stt_mode not in VALID_STT_MODES:
        stt_mode = DEFAULT_STT_MODE

    canonical_hint = from_sarvam_language_code(sarvam_lang)
    lang_label = PAN_INDIAN_LANGUAGES.get(canonical_hint, {}).get("name", sarvam_lang)
    print(f"[STT:Sarvam] Uploading '{audio_path}' to {stt_model} (mode={stt_mode}, lang={sarvam_lang}/{lang_label})...")
    t_start = time.perf_counter()

    def _post(req_timeout=None):
        headers = _auth_headers()
        eff_post = http_post or _get_http_session().post
        eff_timeout = req_timeout if req_timeout is not None else ((5.0, float(timeout)) if http_post is None else timeout)
        with open(audio_path, "rb") as f:
            files = {"file": (Path(audio_path).name, f, "audio/wav")}
            data: dict[str, object] = {
                "model": stt_model,
                "mode": stt_mode,
                "language_code": sarvam_lang,
            }
            if keyterms:
                data["keyterms"] = list(keyterms)[:MAX_STT_KEYTERMS]
            return eff_post(SARVAM_STT_ENDPOINT, headers=headers, files=files, data=data, timeout=eff_timeout)

    try:
        try:
            resp = _post()
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if http_post is not None:
                raise
            # Recover from stale keep-alive TLS socket on Windows by resetting session and retrying once
            _reset_http_session()
            resp = _post(req_timeout=(5.0, max(20.0, float(timeout))))
        if resp.status_code >= 500:
            resp = _post()

        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms

        if resp.status_code != 200:
            err_msg = f"Sarvam STT HTTP {resp.status_code}"
            print(f"[STT:Sarvam] {err_msg}")
            return STTResult(
                False,
                "http_error",
                language_code=canonical_hint,
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error=err_msg,
            )

        try:
            result = resp.json()
        except ValueError as exc:
            return STTResult(
                False,
                "invalid_response",
                language_code=canonical_hint,
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error=f"Malformed JSON from Sarvam STT: {exc}",
            )

        if not isinstance(result, dict):
            return STTResult(
                False,
                "invalid_response",
                language_code=canonical_hint,
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error="Unexpected non-object JSON payload from Sarvam STT.",
            )

        detected_code = result.get("language_code") or sarvam_lang
        resolved_lang = from_sarvam_language_code(detected_code) if detected_code else canonical_hint
        transcript = str(result.get("transcript", "")).strip()

        if not transcript:
            print(f"[STT:Sarvam] HTTP 200 OK but empty transcript ({resolved_lang}, {latency_ms:.0f}ms)")
            return STTResult(
                False,
                "empty_transcript",
                transcript="",
                language_code=resolved_lang,
                latency_ms=latency_ms,
                http_status=200,
                error="No recognizable speech found in audio.",
            )

        print(f"[STT:Sarvam] HTTP 200 OK ({resolved_lang}): \"{transcript}\" ({latency_ms:.0f}ms)")
        return STTResult(
            True,
            "recognized",
            transcript=transcript,
            language_code=resolved_lang,
            latency_ms=latency_ms,
            http_status=200,
        )

    except requests.exceptions.Timeout:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms
        return STTResult(False, "timeout", language_code=canonical_hint, latency_ms=latency_ms, error="Sarvam STT request timed out.")
    except requests.exceptions.RequestException as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms
        return STTResult(False, "network_error", language_code=canonical_hint, latency_ms=latency_ms, error=f"Sarvam STT network error: {exc}")
    except Exception as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms
        return STTResult(False, "network_error", language_code=canonical_hint, latency_ms=latency_ms, error=f"Sarvam STT error: {exc}")


def transcribe_audio(audio_path: str, lang: str = "en-IN") -> str:
    """Backward-compatible wrapper returning transcript text or empty string."""
    return transcribe_audio_detailed(audio_path, lang=lang).transcript


# ==============================================================================
# Text-to-Speech (TTS) via Sarvam Bulbul v3
# ==============================================================================
def synthesize_speech_detailed(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    pace: float = 1.0,
    pitch: float | None = None,
    loudness: float | None = None,
    timeout: float = 12.0,
    http_post=None,
) -> TTSResult:
    """Synthesize speech in supported Pan-Indian languages via Sarvam Bulbul TTS."""
    global LAST_TTS_LATENCY_MS
    post_fn = http_post or _get_http_session().post

    api_key = get_api_key()
    if not api_key:
        return TTSResult(False, "unconfigured", error="SARVAM_API_KEY is not configured.")

    lang_raw = str(lang or "").strip().lower()
    if lang_raw and lang_raw != "auto" and lang_raw.replace("_", "-") != "od-in":
        if not is_supported_language(lang):
            return TTSResult(
                False,
                "unsupported_language",
                language_code=str(lang),
                error=f"Unsupported TTS language '{lang}'.",
            )

    clean_text = str(text or "").strip()
    if not clean_text:
        return TTSResult(False, "empty_audio", error="Cannot synthesize empty text.")
    if len(clean_text) > MAX_TTS_CHARS:
        clean_text = clean_text[:MAX_TTS_CHARS].rsplit(" ", 1)[0] or clean_text[:MAX_TTS_CHARS]

    canonical_lang = from_sarvam_language_code(lang) if lang_raw.replace("_", "-") == "od-in" else resolve_language(lang)
    sarvam_lang = SARVAM_LANG_MAP.get(canonical_lang, "en-IN")
    tts_model = get_tts_model()
    speaker = resolve_speaker(voice, model=tts_model)
    safe_pace = max(0.5, min(2.0, float(pace)))

    payload: dict[str, object] = {
        "text": clean_text,
        "language_code": sarvam_lang,
        "model": tts_model,
        "speaker": speaker,
        "pace": safe_pace,
        "speech_sample_rate": get_tts_sample_rate(),
        "output_audio_codec": "wav",
    }
    if tts_model.lower().startswith("bulbul:v4"):
        if pitch is not None:
            payload["pitch"] = max(-0.5, min(0.5, float(pitch)))
        if loudness is not None:
            payload["loudness"] = max(0.1, min(2.5, float(loudness)))

    lang_label = PAN_INDIAN_LANGUAGES.get(canonical_lang, {}).get("name", canonical_lang)
    print(f"[TTS:Sarvam] Synthesizing ({lang_label} - {tts_model}/{speaker}): \"{clean_text[:120]}\"")
    t_start = time.perf_counter()

    try:
        headers = _auth_headers({"Content-Type": "application/json"})
        resp = post_fn(SARVAM_TTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

        fallback_speaker = "shubh_enhi_ads" if tts_model.lower().startswith("bulbul:v4") else DEFAULT_TTS_FALLBACK_SPEAKER
        if resp.status_code != 200 and speaker != fallback_speaker:
            payload["speaker"] = fallback_speaker
            resp = post_fn(SARVAM_TTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms

        if resp.status_code != 200:
            err_msg = f"Sarvam TTS HTTP {resp.status_code}"
            print(f"[TTS:Sarvam] {err_msg}")
            return TTSResult(
                False,
                "http_error",
                language_code=canonical_lang,
                voice=payload["speaker"],
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error=err_msg,
            )

        try:
            body = resp.json()
        except ValueError as exc:
            return TTSResult(
                False,
                "invalid_response",
                language_code=canonical_lang,
                voice=payload["speaker"],
                latency_ms=latency_ms,
                http_status=200,
                error=f"Malformed JSON from Sarvam TTS: {exc}",
            )

        audios = body.get("audios") if isinstance(body, dict) else None
        if not isinstance(audios, list) or not audios:
            return TTSResult(
                False,
                "empty_audio",
                language_code=canonical_lang,
                voice=payload["speaker"],
                latency_ms=latency_ms,
                http_status=200,
                error="Sarvam TTS returned no audio chunks.",
            )

        decoded_chunks: list[bytes] = []
        for item in audios:
            if isinstance(item, str) and item.strip():
                try:
                    decoded_chunks.append(base64.b64decode(item))
                except Exception as exc:
                    return TTSResult(
                        False,
                        "invalid_response",
                        language_code=canonical_lang,
                        voice=payload["speaker"],
                        latency_ms=latency_ms,
                        http_status=200,
                        error=f"Invalid base64 audio from Sarvam TTS: {exc}",
                    )

        content = _combine_wav_chunks(decoded_chunks)
        if len(content) < 100:
            return TTSResult(
                False,
                "empty_audio",
                language_code=canonical_lang,
                voice=payload["speaker"],
                bytes_len=len(content),
                latency_ms=latency_ms,
                http_status=200,
                error="Sarvam TTS returned empty audio payload.",
            )

        with open(output_path, "wb") as f:
            f.write(content)
        print(f"[TTS:Sarvam] HTTP 200 OK | Saved '{output_path}' ({len(content)} bytes, {latency_ms:.0f}ms)")
        return TTSResult(
            True,
            "synthesized",
            audio_path=output_path,
            language_code=canonical_lang,
            voice=payload["speaker"],
            bytes_len=len(content),
            latency_ms=latency_ms,
            http_status=200,
        )

    except requests.exceptions.Timeout:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms
        return TTSResult(False, "timeout", language_code=canonical_lang, voice=speaker, latency_ms=latency_ms, error="Sarvam TTS request timed out.")
    except requests.exceptions.RequestException as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms
        return TTSResult(False, "network_error", language_code=canonical_lang, voice=speaker, latency_ms=latency_ms, error=f"Sarvam TTS network error: {exc}")
    except Exception as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms
        return TTSResult(False, "network_error", language_code=canonical_lang, voice=speaker, latency_ms=latency_ms, error=f"Sarvam TTS error: {exc}")


# ==============================================================================
# Text Translation via Sarvam Mayura (mayura:v1) / Sarvam Translate
# ==============================================================================
def translate_text(
    text: str,
    target_language_code: str = "en-IN",
    source_language_code: str = "auto",
    model: str | None = None,
    mode: str = "code-mixed",
    speaker_gender: str = "Female",
    timeout: float = 10.0,
    http_post=None,
) -> tuple[bool, str, str | None]:
    """Translate text via Sarvam AI `POST /translate`.

    Uses `mayura:v1` by default (11 languages, auto source detection, <=1000 chars).
    Pass `model="sarvam-translate:v1"` with an explicit `source_language_code` for
    formal translation across 22 scheduled Indian languages + English (<=2000 chars).

    Returns `(ok, translated_text, error)`.
    """
    post_fn = http_post or _get_http_session().post
    if not get_api_key():
        return False, "", "SARVAM_API_KEY is not configured."
    clean_text = str(text or "").strip()
    if not clean_text:
        return False, "", "Cannot translate empty text."

    active_model = (model or os.getenv("SARVAM_TRANSLATE_MODEL") or DEFAULT_TRANSLATE_MODEL).strip()
    max_chars = 2000 if active_model == "sarvam-translate:v1" else 1000
    if len(clean_text) > max_chars:
        clean_text = clean_text[:max_chars]

    target_code = to_sarvam_language_code(target_language_code)
    source_code = "auto" if str(source_language_code).strip().lower() == "auto" else to_sarvam_language_code(source_language_code)
    if active_model == "sarvam-translate:v1" and source_code == "auto":
        return False, "", "sarvam-translate:v1 requires an explicit source_language_code."

    payload: dict[str, object] = {
        "input": clean_text,
        "source_language_code": source_code,
        "target_language_code": target_code,
        "model": active_model,
        "speaker_gender": speaker_gender,
    }
    if active_model == "mayura:v1":
        payload["mode"] = mode

    try:
        resp = post_fn(
            SARVAM_TRANSLATE_ENDPOINT,
            json=payload,
            headers=_auth_headers({"Content-Type": "application/json"}),
            timeout=timeout,
        )
        if resp.status_code != 200:
            return False, "", f"Sarvam Translate HTTP {resp.status_code}"
        body = resp.json()
        translated = str(body.get("translated_text", "")).strip() if isinstance(body, dict) else ""
        if not translated:
            return False, "", "Sarvam Translate returned empty text."
        return True, translated, None
    except requests.exceptions.Timeout:
        return False, "", "Sarvam Translate request timed out."
    except Exception as exc:
        return False, "", f"Sarvam Translate error: {exc}"


def synthesize_speech(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
) -> str:
    """Backward-compatible wrapper returning audio path or empty string."""
    return synthesize_speech_detailed(text, output_path=output_path, lang=lang, voice=voice).audio_path


def synthesize_and_play(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    play_audio: bool = True,
) -> str:
    """Synthesize speech via Sarvam Bulbul and optionally play it aloud."""
    res_path = synthesize_speech(text, output_path=output_path, lang=lang, voice=voice)
    if res_path and play_audio:
        play_audio_file(res_path)
    return res_path


__all__ = [
    "ALL_BULBUL_V3_SPEAKERS",
    "DEFAULT_STT_MODE",
    "DEFAULT_STT_MODEL",
    "DEFAULT_TRANSLATE_MODEL",
    "DEFAULT_TTS_MODEL",
    "DEFAULT_TTS_SPEAKER",
    "DEFAULT_VISION_MODEL",
    "LANGUAGE_ALIASES",
    "LEGACY_VOICE_MAP",
    "MAX_STT_KEYTERMS",
    "PAN_INDIAN_LANGUAGES",
    "SARVAM_DECISIONS_ENDPOINT",
    "SARVAM_LANG_MAP",
    "SARVAM_STT_ENDPOINT",
    "SARVAM_TRANSLATE_ENDPOINT",
    "SARVAM_TTS_ENDPOINT",
    "SARVAM_VOICES",
    "STTResult",
    "TTSResult",
    "from_sarvam_language_code",
    "get_api_key",
    "get_last_stt_latency_ms",
    "get_last_tts_latency_ms",
    "get_stt_mode",
    "get_stt_model",
    "get_tts_model",
    "is_supported_language",
    "play_audio_file",
    "resolve_language",
    "resolve_speaker",
    "synthesize_and_play",
    "synthesize_speech",
    "synthesize_speech_detailed",
    "to_sarvam_language_code",
    "transcribe_audio",
    "transcribe_audio_detailed",
    "translate_text",
]

# Copyright 2026 Google LLC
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

"""Pan-Indian Multilingual Speech-to-Text & Text-to-Speech Bridge using Gnani AI.

Integrates Gnani Prisma v3.0 (STT) and Gnani Timbre v3.0 (TTS) with verified support for:
- English (India) [en-IN]
- Telugu (తెలుగు) [te-IN]
- Hindi (हिन्दी) [hi-IN]
- Tamil (தமிழ்) [ta-IN]
- Kannada (ಕನ್ನಡ) [kn-IN]
- Malayalam (മലയാളം) [ml-IN]
- Bengali (বাংলা) [bn-IN]
- Marathi (मराठी) [mr-IN]
- Gujarati (ગુજરાતી) [gu-IN]
- Punjabi (ਪੰਜਾਬੀ) [pa-IN]
- Odia (ଓଡ଼ିଆ) [or-IN]
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import threading
import time

import requests
from requests.adapters import HTTPAdapter
import sounddevice as sd
import soundfile as sf

try:
    from dotenv import load_dotenv
    load_dotenv()
    load_dotenv(Path(__file__).resolve().parent / ".env")
    load_dotenv(Path(__file__).resolve().parent / "artemis" / ".env")
except ImportError:
    pass

# ==============================================================================
# Gnani API Credentials & Endpoints
# ==============================================================================
GNANI_API_KEY = os.getenv("GNANI_API_KEY", "").strip()
KEY_ID_HEADER = os.getenv("GNANI_KEY_ID", "").strip()

STT_ENDPOINT = "https://api.vachana.ai/stt/v3"
STT_MODEL = "prisma-v3.0"

TTS_ENDPOINT = "https://api.vachana.ai/api/v1/tts/inference"
TTS_MODEL = "timbre-v3.0"

_PLAYBACK_LOCK = threading.Lock()
_SESSION_LOCK = threading.Lock()
_HTTP_SESSION: requests.Session | None = None


def _get_http_session() -> requests.Session:
    """Return a shared persistent HTTP session for TLS/TCP connection reuse with api.vachana.ai."""
    global _HTTP_SESSION
    with _SESSION_LOCK:
        if _HTTP_SESSION is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            _HTTP_SESSION = sess
        return _HTTP_SESSION

# ==============================================================================
# Pan-Indian Language Configuration (STT & TTS)
# ==============================================================================
PAN_INDIAN_LANGUAGES = {
    "en-IN": {
        "name": "English",
        "native": "English (India)",
        "stt_code": "en-IN",
        "tts_code": "en-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash", "Nalini"],
    },
    "te-IN": {
        "name": "Telugu",
        "native": "తెలుగు",
        "stt_code": "te-IN",
        "tts_code": "te-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "hi-IN": {
        "name": "Hindi",
        "native": "हिन्दी",
        "stt_code": "hi-IN",
        "tts_code": "hi-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "ta-IN": {
        "name": "Tamil",
        "native": "தமிழ்",
        "stt_code": "ta-IN",
        "tts_code": "ta-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "kn-IN": {
        "name": "Kannada",
        "native": "ಕನ್ನಡ",
        "stt_code": "kn-IN",
        "tts_code": "kn-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "ml-IN": {
        "name": "Malayalam",
        "native": "മലയാളം",
        "stt_code": "ml-IN",
        "tts_code": "ml-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "bn-IN": {
        "name": "Bengali",
        "native": "বাংলা",
        "stt_code": "bn-IN",
        "tts_code": "bn-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "mr-IN": {
        "name": "Marathi",
        "native": "मराठी",
        "stt_code": "mr-IN",
        "tts_code": "mr-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "gu-IN": {
        "name": "Gujarati",
        "native": "ગુજરાતી",
        "stt_code": "gu-IN",
        "tts_code": "gu-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "pa-IN": {
        "name": "Punjabi",
        "native": "ਪੰਜਾਬੀ",
        "stt_code": "pa-IN",
        "tts_code": "pa-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
    },
    "or-IN": {
        "name": "Odia",
        "native": "ଓଡ଼ିଆ",
        "stt_code": "or-IN",
        "tts_code": "or-IN",
        "default_voice": "Lakshmi",
        "fallback_voices": ["Shivani", "Avinash"],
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
    voice: str = "Lakshmi"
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
    """Resolve arbitrary language name or abbreviation into a canonical Gnani code."""
    if not lang_input or str(lang_input).strip().lower() == "auto":
        return "en-IN"
    cleaned = str(lang_input).strip().lower()
    return LANGUAGE_ALIASES.get(cleaned, LANGUAGE_ALIASES.get(cleaned.replace("_", "-"), "en-IN"))


LAST_STT_LATENCY_MS: float = 0.0
LAST_TTS_LATENCY_MS: float = 0.0


def get_last_stt_latency_ms() -> float:
    return LAST_STT_LATENCY_MS


def get_last_tts_latency_ms() -> float:
    return LAST_TTS_LATENCY_MS


def _auth_headers(extra: dict | None = None, bearer: bool = False) -> dict[str, str]:
    api_key = os.getenv("GNANI_API_KEY", "").strip() or GNANI_API_KEY
    key_id = os.getenv("GNANI_KEY_ID", "").strip() or KEY_ID_HEADER
    headers: dict[str, str] = {}
    if extra:
        headers.update(extra)
    if bearer:
        headers["X-API-Key-ID"] = key_id
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["X-API-Key-ID"] = api_key
        if key_id:
            headers["X-User-Key-ID"] = key_id
    return headers


# ==============================================================================
# Speech-to-Text (STT) via Gnani Prisma v3.0
# ==============================================================================
def transcribe_audio_detailed(
    audio_path: str,
    lang: str = "en-IN",
    timeout: float = 15.0,
    http_post=None,
) -> STTResult:
    """Send WAV audio to Gnani Prisma v3.0 STT endpoint and return structured STTResult."""
    global LAST_STT_LATENCY_MS
    post_fn = http_post or _get_http_session().post

    api_key = os.getenv("GNANI_API_KEY", "").strip() or GNANI_API_KEY
    if not api_key:
        return STTResult(False, "unconfigured", error="GNANI_API_KEY is not configured.")

    if lang and str(lang).strip().lower() != "auto" and not is_supported_language(lang):
        return STTResult(False, "unsupported_language", language_code=str(lang), error=f"Unsupported STT language '{lang}'.")

    if not audio_path or not os.path.exists(audio_path):
        return STTResult(False, "audio_missing", error=f"Audio file '{audio_path}' not found.")

    if os.path.getsize(audio_path) < 512:
        return STTResult(False, "audio_missing", error="Audio file is too small or incomplete for STT.")

    canonical_lang = resolve_language(lang)
    lang_info = PAN_INDIAN_LANGUAGES[canonical_lang]
    stt_lang_code = lang_info["stt_code"]

    print(f"[STT] 📤 Uploading '{audio_path}' to Gnani Prisma v3.0 ({lang_info['name']} - {stt_lang_code})...")
    t_start = time.perf_counter()

    def _post(bearer: bool = False):
        headers = _auth_headers(bearer=bearer)
        with open(audio_path, "rb") as f:
            files = {"audio_file": (Path(audio_path).name, f, "audio/wav")}
            data = {"language_code": stt_lang_code, "model": STT_MODEL}
            return post_fn(STT_ENDPOINT, headers=headers, files=files, data=data, timeout=timeout)

    try:
        resp = _post(bearer=False)
        if resp.status_code == 401:
            resp = _post(bearer=True)
        elif resp.status_code >= 500:
            # Single retry for transient 5xx server error
            resp = _post(bearer=False)

        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms

        if resp.status_code != 200:
            err_msg = f"Gnani STT HTTP {resp.status_code}"
            print(f"[STT] ❌ {err_msg}")
            return STTResult(
                False,
                "http_error",
                language_code=stt_lang_code,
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
                language_code=stt_lang_code,
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error=f"Malformed JSON from Gnani STT: {exc}",
            )

        if not isinstance(result, dict):
            return STTResult(
                False,
                "invalid_response",
                language_code=stt_lang_code,
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error="Unexpected non-object JSON payload from Gnani STT.",
            )

        transcript = str(result.get("transcript", "")).strip()
        if not transcript:
            print(f"[STT] ⚠️ HTTP 200 OK but empty transcript ({stt_lang_code}, {latency_ms:.0f}ms)")
            return STTResult(
                False,
                "empty_transcript",
                transcript="",
                language_code=stt_lang_code,
                latency_ms=latency_ms,
                http_status=200,
                error="No recognizable speech found in audio.",
            )

        print(f"[STT] ✔ HTTP 200 OK | Transcribed ({stt_lang_code}): \"{transcript}\" ({latency_ms:.0f}ms)")
        return STTResult(
            True,
            "recognized",
            transcript=transcript,
            language_code=stt_lang_code,
            latency_ms=latency_ms,
            http_status=200,
        )

    except requests.exceptions.Timeout:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms
        return STTResult(False, "timeout", language_code=stt_lang_code, latency_ms=latency_ms, error="Gnani STT request timed out.")
    except requests.exceptions.RequestException as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms
        return STTResult(False, "network_error", language_code=stt_lang_code, latency_ms=latency_ms, error=f"Gnani STT network error: {exc}")
    except Exception as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_STT_LATENCY_MS = latency_ms
        return STTResult(False, "network_error", language_code=stt_lang_code, latency_ms=latency_ms, error=f"Gnani STT error: {exc}")


def transcribe_audio(audio_path: str, lang: str = "en-IN") -> str:
    """Backward-compatible wrapper returning transcript text or empty string."""
    return transcribe_audio_detailed(audio_path, lang=lang).transcript


# ==============================================================================
# Text-to-Speech (TTS) via Gnani Timbre v3.0
# ==============================================================================
def synthesize_speech_detailed(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    timeout: float = 12.0,
    http_post=None,
) -> TTSResult:
    """Synthesize speech in supported Pan-Indian languages via Gnani Timbre v3.0."""
    global LAST_TTS_LATENCY_MS
    post_fn = http_post or _get_http_session().post

    api_key = os.getenv("GNANI_API_KEY", "").strip() or GNANI_API_KEY
    if not api_key:
        return TTSResult(False, "unconfigured", error="GNANI_API_KEY is not configured.")

    if lang and str(lang).strip().lower() != "auto" and not is_supported_language(lang):
        return TTSResult(False, "unsupported_language", language_code=str(lang), error=f"Unsupported TTS language '{lang}'.")

    if not text or not str(text).strip():
        return TTSResult(False, "empty_audio", error="Cannot synthesize empty text.")

    canonical_lang = resolve_language(lang)
    lang_info = PAN_INDIAN_LANGUAGES[canonical_lang]
    tts_lang_code = lang_info["tts_code"]
    selected_voice = voice or lang_info["default_voice"]

    payload = {
        "text": text.strip(),
        "voice": selected_voice,
        "model": TTS_MODEL,
        "language": tts_lang_code,
        "audio_config": {
            "encoding": "linear_pcm",
            "container": "wav",
            "sample_rate": 16000,
        },
    }

    print(f"[TTS] 🔊 Synthesizing ({lang_info['name']} - {selected_voice}): \"{text.strip()}\"")
    t_start = time.perf_counter()

    try:
        headers = _auth_headers({"Content-Type": "application/json"}, bearer=False)
        resp = post_fn(TTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

        if resp.status_code == 401:
            headers = _auth_headers({"Content-Type": "application/json"}, bearer=True)
            resp = post_fn(TTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

        if resp.status_code != 200 and selected_voice != "Lakshmi":
            payload["voice"] = "Lakshmi"
            resp = post_fn(TTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms

        if resp.status_code != 200:
            err_msg = f"Gnani TTS HTTP {resp.status_code}"
            print(f"[TTS] ❌ {err_msg}")
            return TTSResult(
                False,
                "http_error",
                language_code=tts_lang_code,
                voice=payload["voice"],
                latency_ms=latency_ms,
                http_status=resp.status_code,
                error=err_msg,
            )

        content = resp.content or b""
        if len(content) < 100:
            return TTSResult(
                False,
                "empty_audio",
                language_code=tts_lang_code,
                voice=payload["voice"],
                bytes_len=len(content),
                latency_ms=latency_ms,
                http_status=200,
                error="Gnani TTS returned empty audio payload.",
            )
        if content[:1] in (b"{", b"["):
            return TTSResult(
                False,
                "invalid_response",
                language_code=tts_lang_code,
                voice=payload["voice"],
                bytes_len=len(content),
                latency_ms=latency_ms,
                http_status=200,
                error="Gnani TTS returned JSON instead of audio bytes.",
            )

        with open(output_path, "wb") as f:
            f.write(content)
        print(f"[TTS] ✔ HTTP 200 OK | Saved '{output_path}' ({len(content)} bytes, {latency_ms:.0f}ms)")
        return TTSResult(
            True,
            "synthesized",
            audio_path=output_path,
            language_code=tts_lang_code,
            voice=payload["voice"],
            bytes_len=len(content),
            latency_ms=latency_ms,
            http_status=200,
        )

    except requests.exceptions.Timeout:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms
        return TTSResult(False, "timeout", language_code=tts_lang_code, voice=selected_voice, latency_ms=latency_ms, error="Gnani TTS request timed out.")
    except requests.exceptions.RequestException as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms
        return TTSResult(False, "network_error", language_code=tts_lang_code, voice=selected_voice, latency_ms=latency_ms, error=f"Gnani TTS network error: {exc}")
    except Exception as exc:
        latency_ms = (time.perf_counter() - t_start) * 1000.0
        LAST_TTS_LATENCY_MS = latency_ms
        return TTSResult(False, "network_error", language_code=tts_lang_code, voice=selected_voice, latency_ms=latency_ms, error=f"Gnani TTS error: {exc}")


def synthesize_speech(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
) -> str:
    """Backward-compatible wrapper returning audio path or empty string."""
    return synthesize_speech_detailed(text, output_path=output_path, lang=lang, voice=voice).audio_path


# ==============================================================================
# Audio Playback
# ==============================================================================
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


def synthesize_and_play(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    play_audio: bool = True,
) -> str:
    """Synthesize speech and optionally play it aloud through speakers."""
    res_path = synthesize_speech(text, output_path=output_path, lang=lang, voice=voice)
    if res_path and play_audio:
        play_audio_file(res_path)
    return res_path

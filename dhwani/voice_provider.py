"""Provider-agnostic voice router selecting Sarvam AI (preferred) or Gnani AI."""

from __future__ import annotations

import os

import gnani_bridge
import sarvam_bridge
from gnani_bridge import (
    PAN_INDIAN_LANGUAGES,
    STTResult,
    TTSResult,
    is_supported_language,
    play_audio_file,
    resolve_language,
)


def get_active_provider(override: str | None = None) -> str:
    """Resolve active STT/TTS provider: 'sarvam' or 'gnani'.

    Priority:
      1. Explicit `override` argument (`sarvam` / `gnani`).
      2. Env `DHWANI_VOICE_PROVIDER` (`sarvam` / `gnani` / `auto`).
      3. In `auto` mode: prefer `sarvam` if `SARVAM_API_KEY` is configured,
         else `gnani` if `GNANI_API_KEY` is configured, else `sarvam`.
    """
    choice = (override or os.getenv("DHWANI_VOICE_PROVIDER") or "auto").strip().lower()
    if choice == "sarvam":
        return "sarvam"
    if choice == "gnani":
        return "gnani"
    if sarvam_bridge.get_api_key():
        return "sarvam"
    if (os.getenv("GNANI_API_KEY") or "").strip():
        return "gnani"
    return "sarvam"


def _get_module(provider: str | None = None):
    return sarvam_bridge if get_active_provider(provider) == "sarvam" else gnani_bridge


def get_provider_status() -> dict[str, object]:
    """Return structured status metadata for WebUI/health diagnostics."""
    active = get_active_provider()
    sarvam_ready = bool(sarvam_bridge.get_api_key())
    gnani_ready = bool((os.getenv("GNANI_API_KEY") or "").strip())
    if active == "sarvam":
        return {
            "provider": "sarvam",
            "label": "Sarvam AI",
            "stt_model": sarvam_bridge.get_stt_model(),
            "stt_mode": sarvam_bridge.get_stt_mode(),
            "tts_model": sarvam_bridge.get_tts_model(),
            "default_voice": sarvam_bridge.resolve_speaker(None),
            "configured": sarvam_ready,
            "sarvam_configured": sarvam_ready,
            "gnani_configured": gnani_ready,
        }
    return {
        "provider": "gnani",
        "label": "Gnani AI",
        "stt_model": gnani_bridge.STT_MODEL,
        "stt_mode": "transcribe",
        "tts_model": gnani_bridge.TTS_MODEL,
        "default_voice": "Lakshmi",
        "configured": gnani_ready,
        "sarvam_configured": sarvam_ready,
        "gnani_configured": gnani_ready,
    }


def get_available_voices(provider: str | None = None) -> list[dict[str, str]]:
    if get_active_provider(provider) == "sarvam":
        return list(sarvam_bridge.SARVAM_VOICES)
    return [
        {"id": "Lakshmi", "label": "Lakshmi", "style": "Universal", "gender": "F", "desc": "Warm & Universal Female Voice (Timbre v3.0)"},
        {"id": "Shivani", "label": "Shivani", "style": "Expressive", "gender": "F", "desc": "Expressive Modern Female Voice (Timbre v3.0)"},
        {"id": "Avinash", "label": "Avinash", "style": "Deep Male", "gender": "M", "desc": "Clear & Confident Male Voice (Timbre v3.0)"},
        {"id": "Nalini", "label": "Nalini", "style": "Soft", "gender": "F", "desc": "Soft Female Voice (Timbre v3.0)"},
    ]


def transcribe_audio_detailed(
    audio_path: str,
    lang: str = "en-IN",
    timeout: float = 15.0,
    provider: str | None = None,
    **kwargs,
) -> STTResult:
    return _get_module(provider).transcribe_audio_detailed(
        audio_path,
        lang=lang,
        timeout=timeout,
        **kwargs,
    )


def transcribe_audio(audio_path: str, lang: str = "en-IN", provider: str | None = None) -> str:
    return transcribe_audio_detailed(audio_path, lang=lang, provider=provider).transcript


def synthesize_speech_detailed(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    timeout: float = 12.0,
    provider: str | None = None,
    **kwargs,
) -> TTSResult:
    return _get_module(provider).synthesize_speech_detailed(
        text,
        output_path=output_path,
        lang=lang,
        voice=voice,
        timeout=timeout,
        **kwargs,
    )


def synthesize_speech(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    provider: str | None = None,
) -> str:
    return synthesize_speech_detailed(
        text,
        output_path=output_path,
        lang=lang,
        voice=voice,
        provider=provider,
    ).audio_path


def synthesize_and_play(
    text: str,
    output_path: str = "response.wav",
    lang: str = "en-IN",
    voice: str | None = None,
    play_audio: bool = True,
    provider: str | None = None,
) -> str:
    return _get_module(provider).synthesize_and_play(
        text,
        output_path=output_path,
        lang=lang,
        voice=voice,
        play_audio=play_audio,
    )


def get_last_stt_latency_ms(provider: str | None = None) -> float:
    return _get_module(provider).get_last_stt_latency_ms()


def get_last_tts_latency_ms(provider: str | None = None) -> float:
    return _get_module(provider).get_last_tts_latency_ms()


__all__ = [
    "PAN_INDIAN_LANGUAGES",
    "STTResult",
    "TTSResult",
    "get_active_provider",
    "get_available_voices",
    "get_last_stt_latency_ms",
    "get_last_tts_latency_ms",
    "get_provider_status",
    "is_supported_language",
    "play_audio_file",
    "resolve_language",
    "synthesize_and_play",
    "synthesize_speech",
    "synthesize_speech_detailed",
    "transcribe_audio",
    "transcribe_audio_detailed",
]

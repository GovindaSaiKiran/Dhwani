"""Lightweight LLM client reusing Dhwani/Artemis .env provider configuration."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import threading
import time
from typing import Any

import requests

from dhwani.config import sanitize_diagnostic_text


@dataclass
class LLMResponse:
    ok: bool
    text: str
    parsed_json: dict[str, Any] | None = None
    provider: str = ""
    model: str = ""
    latency_ms: float = 0.0
    error: str | None = None


class DhwaniLLMClient:
    """Thread-safe pooled Gemini / OpenRouter client for conversational reasoning only."""

    def __init__(
        self,
        model_name: str | None = None,
        timeout_s: float = 8.0,
    ):
        self.model_name = model_name or os.getenv("DHWANI_CHAT_MODEL", "gemini-flash-lite-latest")
        self.fallback_model = os.getenv("DHWANI_CHAT_FALLBACK_MODEL", "gemini-2.5-flash")
        self.timeout_s = float(timeout_s)
        self._lock = threading.Lock()
        self._genai_client = None
        self._http = requests.Session()

    def _get_sarvam_key(self) -> str:
        return (os.getenv("SARVAM_API_KEY") or "").strip()

    def _get_sarvam_chat_model(self) -> str:
        return (os.getenv("SARVAM_CHAT_MODEL") or "sarvam-105b-conversations").strip()

    def _get_sarvam_vision_model(self) -> str:
        # Open-weight multimodal model hosted on Sarvam Token Factory (/v2)
        return (os.getenv("SARVAM_VISION_MODEL") or "gemma4").strip()

    def _get_gemini_key(self) -> str:
        return (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()

    def _get_openrouter_key(self) -> str:
        return (os.getenv("OPENROUTER_API_KEY") or os.getenv("OPEN_ROUTER_API_KEY") or "").strip()

    def is_configured(self) -> bool:
        if os.getenv("DHWANI_DISABLE_LLM", "").strip() == "1":
            return False
        return bool(self._get_sarvam_key() or self._get_gemini_key() or self._get_openrouter_key())

    def _ensure_genai(self):
        with self._lock:
            if self._genai_client is not None:
                return self._genai_client
            key = self._get_gemini_key()
            if not key:
                return None
            from google import genai
            self._genai_client = genai.Client(api_key=key)
            return self._genai_client

    def _invoke_gemini_or_openrouter(
        self,
        system_prompt: str,
        user_prompt: str,
        max_output_tokens: int = 280,
        temperature: float = 0.3,
        image_bytes: bytes | None = None,
        mime_type: str = "image/png",
        require_json: bool = False,
    ) -> LLMResponse:
        if os.getenv("DHWANI_DISABLE_LLM", "").strip() == "1":
            return LLMResponse(ok=False, text="", error="LLM disabled via DHWANI_DISABLE_LLM=1")

        t0 = time.perf_counter()
        last_err = "No LLM API key configured."

        # 0. Sarvam AI Chat Completions V2 (Sarvam 105B Conversations for text; Token Factory Gemma 4 31B for vision)
        sarvam_key = self._get_sarvam_key()
        if sarvam_key:
            sarvam_model = self._get_sarvam_vision_model() if image_bytes else self._get_sarvam_chat_model()
            if image_bytes:
                import base64
                b64 = base64.b64encode(image_bytes).decode("ascii")
                sarvam_user_content: Any = [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                ]
            else:
                sarvam_user_content = user_prompt
            try:
                r = self._http.post(
                    "https://api.sarvam.ai/v2/chat/completions",
                    headers={
                        "api-subscription-key": sarvam_key,
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": sarvam_model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": sarvam_user_content},
                        ],
                        "max_completion_tokens": max_output_tokens,
                        "temperature": temperature,
                    },
                    timeout=self.timeout_s,
                )
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if r.status_code == 200:
                    data = r.json()
                    raw_text = (data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
                    parsed = self._extract_json(raw_text)
                    if raw_text and (not require_json or parsed is not None):
                        return LLMResponse(
                            ok=True,
                            text=raw_text,
                            parsed_json=parsed,
                            provider="sarvam",
                            model=sarvam_model,
                            latency_ms=round(dt_ms, 2),
                        )
                    if raw_text and require_json and parsed is None:
                        last_err = f"Sarvam {sarvam_model} returned non-JSON visual output; falling back."
                else:
                    last_err = f"Sarvam Chat HTTP {r.status_code}"
            except Exception as exc:
                last_err = sanitize_diagnostic_text(str(exc))

        # 1. Native Gemini via installed google.genai SDK
        if self._get_gemini_key():
            for model in (self.model_name, self.fallback_model):
                if not model:
                    continue
                try:
                    client = self._ensure_genai()
                    if client is None:
                        break
                    from google.genai import types
                    cfg = types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=temperature,
                        max_output_tokens=max_output_tokens,
                        response_mime_type="application/json",
                    )
                    if image_bytes:
                        contents: Any = [
                            user_prompt,
                            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                        ]
                    else:
                        contents = user_prompt
                    resp = client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=cfg,
                    )
                    raw_text = (getattr(resp, "text", None) or "").strip()
                    parsed = self._extract_json(raw_text)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    if parsed is not None or raw_text:
                        return LLMResponse(
                            ok=True,
                            text=raw_text,
                            parsed_json=parsed,
                            provider="gemini",
                            model=model,
                            latency_ms=round(dt_ms, 2),
                        )
                except Exception as exc:
                    last_err = sanitize_diagnostic_text(str(exc))

        # 2. OpenRouter / OpenAI-compatible HTTP fallback if configured
        or_key = self._get_openrouter_key()
        if or_key:
            try:
                if image_bytes:
                    import base64
                    b64 = base64.b64encode(image_bytes).decode("ascii")
                    user_msg_content: Any = [
                        {"type": "text", "text": user_prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
                    ]
                else:
                    user_msg_content = user_prompt
                r = self._http.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {or_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": os.getenv("DHWANI_OPENROUTER_MODEL", "google/gemini-2.0-flash-lite-001"),
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_msg_content},
                        ],
                        "max_tokens": max_output_tokens,
                        "temperature": temperature,
                    },
                    timeout=self.timeout_s,
                )
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if r.status_code == 200:
                    data = r.json()
                    raw_text = (data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
                    return LLMResponse(
                        ok=True,
                        text=raw_text,
                        parsed_json=self._extract_json(raw_text),
                        provider="openrouter",
                        model="openrouter-flash",
                        latency_ms=round(dt_ms, 2),
                    )
                last_err = f"OpenRouter HTTP {r.status_code}"
            except Exception as exc:
                last_err = sanitize_diagnostic_text(str(exc))

        return LLMResponse(
            ok=False,
            text="",
            error=last_err,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_output_tokens: int = 280,
        temperature: float = 0.3,
    ) -> LLMResponse:
        """Request a bounded structured JSON response from the configured LLM provider."""
        return self._invoke_gemini_or_openrouter(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
        )

    def generate_multimodal_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/png",
        max_output_tokens: int = 420,
        temperature: float = 0.1,
    ) -> LLMResponse:
        """Request multimodal (screenshot + prompt) structured JSON grounding."""
        return self._invoke_gemini_or_openrouter(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            image_bytes=image_bytes,
            mime_type=mime_type,
            require_json=True,
        )

    @staticmethod
    def _extract_json(text: str) -> dict[str, Any] | None:
        if not text:
            return None
        clean = text.strip()
        if clean.startswith("```"):
            clean = clean.strip("`")
            if clean.lower().startswith("json"):
                clean = clean[4:].strip()
        try:
            obj = json.loads(clean)
            return obj if isinstance(obj, dict) else None
        except Exception:
            pass
        start = clean.find("{")
        end = clean.rfind("}")
        if start >= 0 and end > start:
            try:
                obj = json.loads(clean[start : end + 1])
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
        return None

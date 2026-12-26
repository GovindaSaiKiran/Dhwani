"""Unified Voice Session Manager tying AudioManager, VoiceStateMachine, Sarvam/Gnani voice provider, DhwaniPipeline, and Acknowledgements together."""

from __future__ import annotations

from collections import OrderedDict
import os
from pathlib import Path
import re
import threading
import time
import uuid

from dhwani.acknowledgements import format_acknowledgement, resolve_session_language
from dhwani.audio_capture import AudioManager, CaptureResult, VADConfig, WakeCaptureResult
from dhwani.config import WORKSPACE_DIR, get_wake_word, get_wake_word_sensitivity, sanitize_diagnostic_text
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_state import VoiceState, VoiceStateMachine
from dhwani.wake_word import LocalWakeWordSpotter, strip_wake_word_prefix
from dhwani.voice_provider import (
    STTResult,
    TTSResult,
    get_provider_status,
    resolve_language,
    synthesize_speech_detailed,
    transcribe_audio_detailed,
)


_STOP_PHRASE_RE = re.compile(
    r"^(?:please\s+)?(?:stop|quit|cancel|abort|halt|never\s*mind|exit|kill|terminate|"
    r"ruk|roko|aapu|aapandi|band\s*karo|band\s*kara|thambva|"
    r"ఆపు|ఆపండి|వద్దు|క్విట్|రుకో|रोको|रुक|बंद\s*करो|रोक\s*दो|थांबवा|थांबा|நிறுத்து|நில்|ನಿಲ್ಲಿಸು|ನಿಲ್ಲು|ବନ୍ଦ\s*କର)"
    r"(?:\s+(?:the\s+|that\s+|this\s+|current\s+|going\s+)*(?:going\s+task|current\s+task|task|it|now)?)?$",
    re.IGNORECASE,
)


def extract_wake_word(text: str, wake_word: str | None = None) -> tuple[bool, str]:
    """Configurable wake-word prefix isolator (replaces legacy hardcoded Vinda matcher)."""
    return strip_wake_word_prefix(text, wake_word=wake_word)


def is_voice_stop_phrase(text: str) -> bool:
    if not text:
        return False
    clean = re.sub(r"^[^\w\s]+|[.!?,;:\"']+$", "", text.strip().lower()).strip()
    return bool(_STOP_PHRASE_RE.match(clean))


class VoiceSessionManager:
    """Manages push-to-talk and always-on voice sessions using DhwaniPipeline."""

    def __init__(
        self,
        pipeline: DhwaniPipeline,
        audio_manager: AudioManager | None = None,
        stt_fn=transcribe_audio_detailed,
        tts_fn=synthesize_speech_detailed,
        emit_event=None,
        work_dir: Path = WORKSPACE_DIR,
        wake_spotter=None,
    ):
        self.pipeline = pipeline
        self.audio = audio_manager or AudioManager()
        self.stt_fn = stt_fn
        self.tts_fn = tts_fn
        self._emit_cb = emit_event
        self.work_dir = Path(work_dir)
        self._injected_wake_spotter = wake_spotter

        self.state_machine = VoiceStateMachine(on_transition=self._on_state_transition)
        self._session_lock = threading.Lock()
        self._capture_stop_event = threading.Event()
        self._stop_event = threading.Event()
        self._session_stop_event = threading.Event()
        self._wake_stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._always_on = False
        self._wake_word_mode = False
        self._wake_word = get_wake_word()
        self._wake_sensitivity = get_wake_word_sensitivity()
        self._wake_status_label = "disabled"
        self._wake_stats = {"detections": 0, "commands_processed": 0, "last_wake_latency_ms": 0.0, "last_pattern": None}
        self._conversation_mode = False
        self._conversation_id = "default-conv"
        self._user_id = "default"
        self._session_timeout_s = 120.0
        self._mic_active = False
        self._ui_status = "IDLE"
        self._active_voice = "Lakshmi"
        self._active_lang = "en-IN"
        self._active_lang_hint = "auto"
        self._active_device: str | None = None
        self._input_device: int | str | None = None
        self._output_device: int | str | None = None
        self._voice_responses_enabled = True
        self._last_tts_status: dict = {"status": "idle"}
        self._last_error_info: dict | None = None
        self._pending_request_id: str | None = None
        self._awaiting_voice_reply: bool = False
        self._tts_cache_lock = threading.Lock()
        self._tts_cache: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
        self._req_mono: dict[str, dict[str, float]] = {}
        self._last_latency_report: dict | None = None
        self._last_recognition_diag: dict | None = None

    def _set_mic_active(self, active: bool, request_id: str | None = None, reason: str = "") -> None:
        self._mic_active = bool(active)
        self._emit("mic_state", {
            "request_id": request_id or self.state_machine.active_request_id,
            "mic_active": self._mic_active,
            "ui_status": self._ui_status,
            "reason": reason,
        })

    def _set_ui_status(self, ui_status: str, request_id: str | None = None, detail: str = "") -> None:
        self._ui_status = ui_status
        self._emit("voice_lifecycle", {
            "request_id": request_id or self.state_machine.active_request_id,
            "mic_active": self._mic_active,
            "ui_status": self._ui_status,
            "detail": sanitize_diagnostic_text(detail),
        })

    def _emit_wake_state(self, status_label: str, request_id: str | None = None, detail: str = "", **extra) -> None:
        self._wake_status_label = status_label
        self._emit("wake_word_state", {
            "active": self._wake_word_mode,
            "status": status_label,
            "wake_word": self._wake_word,
            "sensitivity": self._wake_sensitivity,
            "mic_active": self._mic_active,
            "request_id": request_id or self.state_machine.active_request_id,
            "detail": sanitize_diagnostic_text(detail),
            "stats": dict(self._wake_stats),
            **extra,
        })

    def _on_state_transition(self, rec) -> None:
        self._emit("voice_state", {
            "request_id": rec.request_id,
            "state": rec.to_state,
            "from_state": rec.from_state,
            "detail": rec.detail,
            "mic_active": self._mic_active,
            "ui_status": self._ui_status,
            "always_on": self._always_on,
            "wake_word_mode": self._wake_word_mode,
            "wake_word": self._wake_word,
            "timestamp": rec.timestamp,
        })

    def get_status(self) -> dict:
        return {
            "state": self.state_machine.state.value,
            "ui_status": self._ui_status,
            "mic_active": self._mic_active,
            "busy": bool(self.is_active() or self._mic_active),
            "active_request_id": self.state_machine.active_request_id or self._pending_request_id,
            "always_on": self._always_on,
            "wake_word_mode": self._wake_word_mode,
            "wake_word": self._wake_word,
            "wake_word_sensitivity": self._wake_sensitivity,
            "wake_word_status": self._wake_status_label,
            "wake_word_stats": dict(self._wake_stats),
            "language": self._active_lang,
            "voice": self._active_voice,
            "voice_responses_enabled": self._voice_responses_enabled,
            "input_device": self._input_device,
            "output_device": self._output_device,
            "tts_status": self._last_tts_status,
            "voice_provider": get_provider_status(),
            "last_error": self._last_error_info,
            "last_latency_report": self._last_latency_report,
            "last_recognition_diag": self._last_recognition_diag,
            "history": self.state_machine.get_history(15),
        }

    def _emit(self, name: str, payload: dict) -> None:
        if self._emit_cb:
            try:
                self._emit_cb(name, payload)
            except Exception:
                pass

    def is_active(self) -> bool:
        return (
            self._worker_thread is not None
            and self._worker_thread.is_alive()
            and not self._session_stop_event.is_set()
        )

    def _synth_with_cache(self, text: str, output_path: str, lang: str, voice: str) -> TTSResult:
        """Use in-memory WAV cache for repeated deterministic phrases when using live voice TTS."""
        use_cache = (self.tts_fn is synthesize_speech_detailed) and len(text) <= 180
        cache_key = (lang, voice, text.strip())
        if use_cache:
            with self._tts_cache_lock:
                cached_bytes = self._tts_cache.get(cache_key)
                if cached_bytes:
                    self._tts_cache.move_to_end(cache_key)
            if cached_bytes:
                with open(output_path, "wb") as f:
                    f.write(cached_bytes)
                return TTSResult(
                    True,
                    "synthesized",
                    audio_path=output_path,
                    language_code=lang,
                    voice=voice,
                    bytes_len=len(cached_bytes),
                    latency_ms=0.5,
                    http_status=200,
                )

        res: TTSResult = self.tts_fn(text, output_path=output_path, lang=lang, voice=voice)
        if use_cache and res.ok and res.audio_path and os.path.exists(res.audio_path):
            try:
                with open(res.audio_path, "rb") as f:
                    raw = f.read()
                if len(raw) > 100:
                    with self._tts_cache_lock:
                        self._tts_cache[cache_key] = raw
                        while len(self._tts_cache) > 64:
                            self._tts_cache.popitem(last=False)
            except OSError:
                pass
        return res

    def speak_acknowledgement(
        self,
        stage_key: str,
        lang: str,
        request_id: str,
        voice: str | None = None,
        speak_audio: bool = True,
        **fmt_kwargs,
    ) -> tuple[str, bool, str | None]:
        """Format localized acknowledgement and optionally synthesize+play via Gnani TTS.

        Returns (text, tts_ok, tts_error_or_None). Never claims spoken success if TTS/playback failed.
        """
        canon_lang = resolve_language(lang)
        text = format_acknowledgement(stage_key, lang=canon_lang, **fmt_kwargs)
        chosen_voice = voice or self._active_voice or "Lakshmi"
        prior_ui_status = self._ui_status
        mono = self._req_mono.setdefault(request_id, {})

        self._emit("acknowledgement", {
            "request_id": request_id,
            "stage": stage_key,
            "language": canon_lang,
            "voice": chosen_voice,
            "text": text,
        })

        if not speak_audio or not self._voice_responses_enabled or not text:
            self._last_tts_status = {"request_id": request_id, "status": "muted", "text": text, "language": canon_lang}
            self._emit("tts_status", self._last_tts_status)
            return text, True, None

        out_wav = str(self.work_dir / f"ack_live_{request_id}.wav")
        self._last_tts_status = {"request_id": request_id, "status": "synthesizing", "text": text, "language": canon_lang, "voice": chosen_voice}
        self._emit("tts_status", self._last_tts_status)
        mono.setdefault("tts_started", time.monotonic())

        try:
            tts_res: TTSResult = self._synth_with_cache(text, output_path=out_wav, lang=canon_lang, voice=chosen_voice)
            mono["tts_audio_received"] = time.monotonic()
            if not tts_res.ok:
                err = sanitize_diagnostic_text(tts_res.error or f"TTS failed ({tts_res.status})")
                self._last_tts_status = {
                    "request_id": request_id,
                    "status": "tts_failed",
                    "text": text,
                    "language": canon_lang,
                    "error": err,
                }
                if stage_key != "progress":
                    if self._last_error_info and self._last_error_info.get("request_id") == request_id:
                        self._last_error_info["tts_error"] = err
                    else:
                        self._last_error_info = {
                            "request_id": request_id,
                            "failing_stage": "tts",
                            "error": err,
                            "timestamp": time.time(),
                        }
                        if stage_key != "completed":
                            self._set_ui_status("ERROR", request_id, f"Voice playback unavailable: {err}")
                self._emit("tts_status", self._last_tts_status)
                return text, False, err

            mono["tts_audio_playback_started"] = time.monotonic()
            # Preserve ERROR / CANCELLED status instead of overwriting with SPEAKING -> IDLE
            if prior_ui_status not in {"ERROR", "CANCELLED"}:
                self._set_ui_status("SPEAKING", request_id, text)
            self._last_tts_status = {
                "request_id": request_id,
                "status": "speaking",
                "text": text,
                "language": canon_lang,
                "voice": tts_res.voice,
                "latency_ms": round(tts_res.latency_ms, 1),
            }
            self._emit("tts_status", self._last_tts_status)

            if self._wake_word_mode:
                # Allow Windows Bluetooth headsets ~250ms to switch from HFP mic to A2DP speaker
                time.sleep(0.25)
            play_ok, play_err = self.audio.play_wav(
                tts_res.audio_path,
                output_device=self._output_device,
                stop_event=self._stop_event,
            )
            mono["tts_playback_completed"] = time.monotonic()
            if not play_ok:
                clean_err = sanitize_diagnostic_text(play_err)
                self._last_tts_status = {
                    "request_id": request_id,
                    "status": "tts_failed",
                    "text": text,
                    "language": canon_lang,
                    "error": clean_err,
                }
                if stage_key != "progress":
                    if self._last_error_info and self._last_error_info.get("request_id") == request_id:
                        self._last_error_info["tts_error"] = clean_err
                    else:
                        self._last_error_info = {
                            "request_id": request_id,
                            "failing_stage": "tts_playback",
                            "error": clean_err,
                            "timestamp": time.time(),
                        }
                        if stage_key != "completed":
                            self._set_ui_status("ERROR", request_id, f"Speaker playback failed: {clean_err}")
                self._emit("tts_status", self._last_tts_status)
                return text, False, clean_err

            self._last_tts_status = {
                "request_id": request_id,
                "status": "spoken",
                "text": text,
                "language": canon_lang,
                "voice": tts_res.voice,
                "latency_ms": round(tts_res.latency_ms, 1),
            }
            self._emit("tts_status", self._last_tts_status)
            return text, True, None
        finally:
            try:
                if os.path.exists(out_wav):
                    os.remove(out_wav)
            except OSError:
                pass

    def start_session(
        self,
        lang: str = "en-IN",
        voice: str = "Lakshmi",
        selected_device: str | None = None,
        continuous: bool = False,
        input_device: int | str | None = None,
        output_device: int | str | None = None,
        voice_responses_enabled: bool = True,
        vad_config: VADConfig | None = None,
        clicked_at_mono: float | None = None,
        conversation_mode: bool = False,
        conversation_id: str | None = None,
        user_id: str = "default",
        session_timeout_s: float = 120.0,
        wake_word_mode: bool = False,
        wake_word: str | None = None,
        wake_word_sensitivity: float | None = None,
    ) -> tuple[bool, str]:
        """Start a push-to-talk, local Meow wake-word, or explicit continuous conversation session."""
        with self._session_lock:
            if self.is_active() or self._mic_active:
                return False, "A voice request is already active. Wait for IDLE or click Cancel Processing."

            self._capture_stop_event.clear()
            self._stop_event.clear()
            self._session_stop_event = threading.Event()
            session_stop = self._session_stop_event
            self._awaiting_voice_reply = False
            self._wake_stop_event.clear()
            self._wake_word_mode = bool(wake_word_mode or continuous)
            self._wake_word = get_wake_word(wake_word)
            self._wake_sensitivity = get_wake_word_sensitivity(wake_word_sensitivity)
            self._always_on = bool(self._wake_word_mode or conversation_mode)
            self._conversation_mode = bool(conversation_mode)
            if conversation_id:
                self._conversation_id = conversation_id.strip()
            self._user_id = (user_id or "default").strip()
            self._session_timeout_s = max(15.0, float(session_timeout_s))
            self._mic_active = False
            self._last_error_info = None
            self._last_latency_report = None
            self._last_recognition_diag = None
            self._active_lang = resolve_language(lang) if (lang and lang.lower() != "auto") else "en-IN"
            self._active_lang_hint = lang or "auto"
            self._active_voice = voice or "Lakshmi"
            self._active_device = selected_device
            self._input_device = input_device
            self._output_device = output_device
            self._voice_responses_enabled = bool(voice_responses_enabled)

            req_id = f"vreq-{uuid.uuid4().hex[:8]}"
            self._pending_request_id = req_id
            self._req_mono[req_id] = {"voice_button_clicked": clicked_at_mono or time.monotonic()}
            if len(self._req_mono) > 20:
                oldest = next(iter(self._req_mono))
                if oldest != req_id:
                    self._req_mono.pop(oldest, None)

            if self._wake_word_mode:
                target = self._wake_word_worker
                args = (vad_config,)
            elif self._conversation_mode:
                target = self._continuous_conversation_worker
                args = (vad_config,)
            else:
                target = self._single_shot_worker
                args = (vad_config, req_id, session_stop)
            self._worker_thread = threading.Thread(
                target=target,
                args=args,
                daemon=True,
                name="DhwaniVoiceWorker",
            )
            self._worker_thread.start()
            msg = (
                f"Wake Word Mode ({self._wake_word.upper()}) enabled."
                if self._wake_word_mode
                else ("Continuous conversation started." if self._conversation_mode else "Voice capture started.")
            )
            return True, msg

    def disable_wake_word_mode(self, cancel_active_task: bool = False) -> dict:
        """Cleanly shut down continuous wake-word monitoring without confusing it with task cancel."""
        self._wake_word_mode = False
        self._always_on = False
        self._wake_stop_event.set()
        self._capture_stop_event.set()
        if cancel_active_task:
            self._stop_event.set()
        req_id = self.state_machine.active_request_id or self._pending_request_id
        self._set_mic_active(False, req_id, reason="wake_word_disabled")
        if cancel_active_task:
            self.pipeline.cancel_active(serial=self._active_device, request_id=req_id)

        if self._worker_thread and self._worker_thread.is_alive() and threading.current_thread() != self._worker_thread:
            self._worker_thread.join(timeout=2.5)

        if self.state_machine.state != VoiceState.IDLE:
            self.state_machine.reset()
        self._set_ui_status("IDLE", req_id, "Wake Word Mode disabled")
        self._emit_wake_state("disabled", req_id, f"Wake Word Mode ({self._wake_word.upper()}) disabled.")
        self._pending_request_id = None
        return {
            "status": "disabled",
            "wake_word_mode": False,
            "wake_word": self._wake_word,
            "mic_active": False,
            "ui_status": "IDLE",
        }

    def stop_listening_only(self) -> dict:
        """Manually turn Voice OFF during capture without cancelling post-capture processing."""
        if self._wake_word_mode and self.state_machine.state in {VoiceState.WAKE_WORD_STANDBY, VoiceState.WAKE_WORD_DETECTED}:
            return self.disable_wake_word_mode(cancel_active_task=False)
        req_id = self.state_machine.active_request_id or self._pending_request_id
        if not self._mic_active:
            return {
                "status": "already_stopped",
                "mic_active": False,
                "ui_status": self._ui_status,
                "request_id": req_id,
                "message": "Microphone is already OFF; processing continues.",
            }
        self._capture_stop_event.set()
        self._ui_status = "CANCELLED"
        self._set_mic_active(False, req_id, reason="manual_stop")
        return {
            "status": "stopping_mic",
            "mic_active": False,
            "ui_status": "CANCELLED",
            "request_id": req_id,
            "message": "Microphone stopped manually before speech completed.",
        }

    def stop_session(self, cancel_active_task: bool = True) -> dict:
        """Cancel microphone capture AND any active STT/pipeline/Artemis/TTS processing."""
        self._capture_stop_event.set()
        self._wake_stop_event.set()
        self._stop_event.set()
        self._session_stop_event.set()
        self._always_on = False
        self._wake_word_mode = False
        req_id = self.state_machine.active_request_id or self._pending_request_id
        self._set_mic_active(False, req_id, reason="cancelled")

        if cancel_active_task:
            self.pipeline.cancel_active(serial=self._active_device, request_id=req_id)

        old_worker = self._worker_thread
        if old_worker and old_worker.is_alive() and threading.current_thread() != old_worker:
            old_worker.join(timeout=0.6)
        self._worker_thread = None

        if req_id:
            try:
                self._set_ui_status("CANCELLED", req_id, "Operation cancelled by user.")
                self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, "Cancelled by user.")
                self.state_machine.finish_to_idle(req_id, "Returned to IDLE after cancel")
            except Exception:
                self.state_machine.reset()
        else:
            self.state_machine.reset()

        self._set_ui_status("IDLE", req_id, "Idle")
        self._emit_wake_state("disabled", req_id, "Stopped.")
        self._pending_request_id = None
        return {"status": "cancelled", "mic_active": False, "ui_status": "IDLE", "request_id": req_id}

    def _single_shot_worker(
        self,
        vad_config: VADConfig | None = None,
        preallocated_req_id: str | None = None,
        session_stop: threading.Event | None = None,
    ) -> None:
        req_id = preallocated_req_id or f"vreq-{uuid.uuid4().hex[:8]}"
        session_lang = self._active_lang
        s_stop = session_stop or self._session_stop_event
        try:
            self._set_ui_status("LISTENING", req_id, "Listening for one utterance...")
            self.state_machine.begin_request(req_id, VoiceState.LISTENING, "One-shot listening started")
            self._execute_single_utterance(
                req_id,
                vad_config=vad_config,
                require_wake_word=False,
                strip_optional_wake=True,
            )
        except Exception as exc:
            if s_stop.is_set():
                return
            err_msg = sanitize_diagnostic_text(str(exc))
            self._last_error_info = {
                "request_id": req_id,
                "failing_stage": "voice_worker",
                "error": err_msg,
                "timestamp": time.time(),
            }
            self._set_mic_active(False, req_id, reason="error")
            self._set_ui_status("ERROR", req_id, err_msg)
            self.state_machine.force_terminal(req_id, VoiceState.ERROR, err_msg)
            self.speak_acknowledgement("failed", session_lang, req_id, reason=err_msg)
        finally:
            if not s_stop.is_set():
                # Only finalize shared state if this session was NOT force-stopped via /api/stop.
                if self._mic_active:
                    self._set_mic_active(False, req_id, reason="finished")
                self.state_machine.finish_to_idle(req_id)
                self._pending_request_id = None
                if self._ui_status not in {"ERROR", "CANCELLED"}:
                    self._set_ui_status("IDLE", req_id, "Ready")
                self._emit("tx_complete", {
                    "request_id": req_id,
                    "status": self._ui_status.lower(),
                    "mic_active": False,
                    "ui_status": self._ui_status,
                    "last_error": self._last_error_info,
                    "latency_report": self._last_latency_report,
                    "recognition_diag": self._last_recognition_diag,
                })

    def _continuous_worker(self, vad_config: VADConfig | None = None) -> None:
        self._wake_word_worker(vad_config=vad_config)

    def _wake_word_worker(self, vad_config: VADConfig | None = None) -> None:
        """Continuous local wake-word standby loop supporting Pattern A & Pattern B without cloud standby audio."""
        standby_cfg = vad_config or VADConfig(no_speech_timeout_s=7.0, silence_duration_s=0.65)
        try:
            spotter = self._injected_wake_spotter or LocalWakeWordSpotter(
                wake_word=self._wake_word,
                sensitivity=self._wake_sensitivity,
            )
        except Exception as exc:
            err_msg = sanitize_diagnostic_text(str(exc))
            self._wake_word_mode = False
            self._always_on = False
            self._set_ui_status("ERROR", None, f"Wake Word setup failed: {err_msg}")
            self._emit_wake_state("recognition_failed", None, err_msg)
            self._emit("tx_complete", {"stopped_by_user": False, "status": "error", "error": err_msg})
            return

        self._emit("log_event", {
            "type": "WAKE",
            "line": f"Local Wake Word Mode engaged for '{self._wake_word.upper()}' (standby audio stays offline in RAM).",
            "timestamp": time.strftime("%H:%M:%S"),
        })

        try:
            while not self._wake_stop_event.is_set() and not self._stop_event.is_set():
                # Half-duplex guard: wait until any TTS finishes playing before opening mic
                if not self.audio.half_duplex.wait_until_clear(stop_event=self._wake_stop_event):
                    break

                req_id = f"vwake-{uuid.uuid4().hex[:8]}"
                self._pending_request_id = req_id
                self._req_mono[req_id] = {"voice_button_clicked": time.monotonic()}
                wav_path = str(self.work_dir / f"voice_wake_{req_id}.wav")

                try:
                    self.state_machine.begin_request(
                        req_id,
                        VoiceState.WAKE_WORD_STANDBY,
                        f"Waiting for '{self._wake_word}'",
                    )
                    self._set_ui_status("WAKE_WORD_STANDBY", req_id, f"Waiting for '{self._wake_word}'...")
                    self._emit_wake_state("waiting_for_wake_word", req_id, f"Listening locally for '{self._wake_word}'")

                    def _on_standby_ready():
                        self._set_mic_active(True, req_id, reason="wake_standby")

                    def _on_wake_hit(ev_dict: dict):
                        self._wake_stats["detections"] = int(self._wake_stats.get("detections", 0)) + 1
                        self._wake_stats["last_wake_latency_ms"] = float(ev_dict.get("latency_ms", 0.0))
                        try:
                            if self.state_machine.state == VoiceState.WAKE_WORD_STANDBY:
                                self.state_machine.transition(req_id, VoiceState.WAKE_WORD_DETECTED, f"Detected '{self._wake_word}'")
                        except Exception:
                            pass
                        self._set_ui_status("WAKE_WORD_DETECTED", req_id, f"Wake word '{self._wake_word}' detected")
                        self._emit_wake_state("wake_word_detected", req_id, f"Heard '{self._wake_word}'", event=ev_dict)

                    def _on_cmd_cont():
                        self._set_ui_status("RECORDING", req_id, "Capturing command immediately after wake word...")
                        try:
                            if self.state_machine.state == VoiceState.WAKE_WORD_DETECTED:
                                self.state_machine.transition(req_id, VoiceState.LISTENING, "Continuing command stream")
                                self.state_machine.transition(req_id, VoiceState.RECORDING, "Recording Pattern B utterance")
                        except Exception:
                            pass
                        self._emit_wake_state("listening_for_command", req_id, "Listening for command (Pattern B)")

                    wres: WakeCaptureResult = self.audio.monitor_wake_word_or_command(
                        spotter=spotter,
                        command_output_path=wav_path,
                        config=standby_cfg,
                        input_device=self._input_device,
                        stop_event=self._wake_stop_event,
                        on_mic_ready=_on_standby_ready,
                        on_wake_detected=_on_wake_hit,
                        on_command_speech_start=_on_cmd_cont,
                    )
                    self._set_mic_active(False, req_id, reason=wres.pattern or "standby_exit")

                    if wres.pattern == "stopped" or self._wake_stop_event.is_set() or self._stop_event.is_set():
                        self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, "Wake word mode stopped")
                        break

                    if wres.pattern == "suppressed":
                        self.state_machine.transition(req_id, VoiceState.RECOVERING, "Paused cleanly for TTS")
                        continue

                    if wres.pattern == "error":
                        err_msg = wres.error or wres.reason or "Microphone error"
                        status_tag = "mic_unavailable" if wres.reason in {"mic_unavailable", "device_disconnected"} else "recognition_failed"
                        self._set_ui_status("ERROR", req_id, err_msg)
                        self._emit_wake_state(status_tag, req_id, err_msg)
                        self.state_machine.force_terminal(req_id, VoiceState.ERROR, err_msg)
                        break

                    session_lang = self._active_lang

                    if wres.pattern == "A":
                        # Pattern A: "Meow" followed by pause -> play short prompt, then capture command
                        self._wake_stats["last_pattern"] = "A"
                        self.speak_acknowledgement("wake_prompt", session_lang, req_id, speak_audio=self._voice_responses_enabled)
                        if self._wake_stop_event.is_set() or self._stop_event.is_set():
                            break
                        self._emit_wake_state("listening_for_command", req_id, "Listening for command after wake prompt")
                        self.state_machine.finish_to_idle(req_id)

                        cmd_req_id = f"vcmd-{uuid.uuid4().hex[:8]}"
                        self._pending_request_id = cmd_req_id
                        self._req_mono[cmd_req_id] = {"voice_button_clicked": time.monotonic()}
                        self._set_ui_status("LISTENING", cmd_req_id, "Listening for your command...")
                        self.state_machine.begin_request(cmd_req_id, VoiceState.LISTENING, "Pattern A command capture")
                        had_cmd, _ = self._execute_single_utterance(
                            cmd_req_id,
                            vad_config=standby_cfg,
                            require_wake_word=False,
                            cycle_silently_on_timeout=False,
                            strip_optional_wake=True,
                        )
                        if had_cmd:
                            self._wake_stats["commands_processed"] = int(self._wake_stats.get("commands_processed", 0)) + 1
                        self.state_machine.finish_to_idle(cmd_req_id)
                        req_id = cmd_req_id

                    elif wres.pattern == "B" and wres.capture and wres.capture.ok:
                        # Pattern B: Require explicit trigger-word prefix in transcript so ambient speech never fires
                        self._wake_stats["last_pattern"] = "B"
                        self._emit_wake_state("command_captured", req_id, "Wake word + command captured together (Pattern B)")
                        had_cmd, _ = self._process_captured_audio(
                            req_id=req_id,
                            cap=wres.capture,
                            wav_path=wav_path,
                            session_lang=session_lang,
                            require_wake_word=True,
                            strip_optional_wake=False,
                        )
                        if had_cmd:
                            self._wake_stats["commands_processed"] = int(self._wake_stats.get("commands_processed", 0)) + 1

                    # Hands-free blind accessibility: if Dhwani just asked for confirmation / permission / clarification,
                    # immediately open a direct follow-up listen window (no need to repeat "Hey Chinna"!).
                    followup_turns = 0
                    while (
                        self._awaiting_voice_reply
                        and followup_turns < 2
                        and self._wake_word_mode
                        and not self._wake_stop_event.is_set()
                        and not self._stop_event.is_set()
                    ):
                        self._awaiting_voice_reply = False
                        followup_turns += 1
                        fu_id = f"vreply-{uuid.uuid4().hex[:8]}"
                        self._pending_request_id = fu_id
                        self._req_mono[fu_id] = {"voice_button_clicked": time.monotonic()}
                        self._set_ui_status("LISTENING", fu_id, "Listening for your Yes / No / reply...")
                        self.state_machine.finish_to_idle(req_id)
                        self.state_machine.begin_request(fu_id, VoiceState.LISTENING, "Blind hands-free follow-up reply")
                        self._execute_single_utterance(
                            fu_id,
                            vad_config=standby_cfg,
                            require_wake_word=False,
                            cycle_silently_on_timeout=True,
                            strip_optional_wake=True,
                        )
                        self.state_machine.finish_to_idle(fu_id)
                        req_id = fu_id

                except Exception as exc:
                    err_msg = sanitize_diagnostic_text(str(exc))
                    self.state_machine.force_terminal(req_id, VoiceState.FAILED, err_msg)
                    self._emit_wake_state("recognition_failed", req_id, err_msg)
                    time.sleep(0.25)
                finally:
                    try:
                        if os.path.exists(wav_path):
                            os.remove(wav_path)
                    except OSError:
                        pass
                    spotter.reset()
                    self.state_machine.finish_to_idle(req_id)
                    if self._wake_word_mode and not self._wake_stop_event.is_set() and not self._stop_event.is_set():
                        self._emit_wake_state("returned_to_standby", req_id, f"Returned to standby for '{self._wake_word}'")
        finally:
            self._wake_word_mode = False
            self._always_on = False
            self._set_mic_active(False, self._pending_request_id, reason="wake_worker_exit")
            self._pending_request_id = None
            if self._wake_status_label not in {"mic_unavailable", "recognition_failed"}:
                self._set_ui_status("IDLE", None, "Wake Word Mode stopped")
                self._emit_wake_state("disabled", None, "Wake Word Mode disabled.")
            self._emit("tx_complete", {"stopped_by_user": self._wake_stop_event.is_set() or self._stop_event.is_set(), "status": "idle"})

    def _continuous_conversation_worker(self, vad_config: VADConfig | None = None) -> None:
        """Hands-free turn-by-turn continuous conversation loop (explicitly started/stopped).

        Enforces one-utterance-at-a-time capture, stops mic BEFORE STT & TTS playback to
        prevent TTS self-capture, recovers cleanly after STT failures, and honors inactivity timeout.
        """
        cfg = vad_config or VADConfig(no_speech_timeout_s=7.0)
        deadline = time.monotonic() + self._session_timeout_s
        consecutive_empty = 0
        max_empty_cycles = 2
        self._emit("conversation_session_state", {
            "active": True,
            "conversation_id": self._conversation_id,
            "timeout_s": self._session_timeout_s,
        })
        try:
            while not self._stop_event.is_set():
                if time.monotonic() >= deadline:
                    self._emit("log_event", {
                        "type": "SYS",
                        "line": "Continuous conversation ended due to inactivity timeout.",
                        "timestamp": time.strftime("%H:%M:%S"),
                    })
                    break
                req_id = f"vconv-{uuid.uuid4().hex[:8]}"
                self._pending_request_id = req_id
                self._req_mono[req_id] = {"voice_button_clicked": time.monotonic()}
                had_speech = False
                try:
                    self._set_ui_status("LISTENING", req_id, "Listening (continuous conversation)...")
                    self.state_machine.begin_request(req_id, VoiceState.LISTENING, "Conversation turn started")
                    had_speech, _ = self._execute_single_utterance(
                        req_id,
                        vad_config=cfg,
                        require_wake_word=False,
                        cycle_silently_on_timeout=True,
                    )
                except Exception as exc:
                    self.state_machine.force_terminal(req_id, VoiceState.FAILED, sanitize_diagnostic_text(str(exc)))
                finally:
                    if self._mic_active:
                        self._set_mic_active(False, req_id, reason="turn_finished")
                    self.state_machine.finish_to_idle(req_id)

                if had_speech:
                    consecutive_empty = 0
                    deadline = time.monotonic() + self._session_timeout_s
                    # Brief acoustic guard after TTS playback ends so speaker echo never triggers VAD
                    time.sleep(0.15)
                else:
                    consecutive_empty += 1
                    if consecutive_empty >= max_empty_cycles:
                        break
        finally:
            self._conversation_mode = False
            self._always_on = False
            self._pending_request_id = None
            self._set_ui_status("IDLE", None, "Conversation ended")
            self._emit("conversation_session_state", {
                "active": False,
                "conversation_id": self._conversation_id,
            })
            self._emit("tx_complete", {
                "stopped_by_user": self._stop_event.is_set(),
                "status": "idle",
                "ui_status": "IDLE",
                "mic_active": False,
            })

    def _execute_single_utterance(
        self,
        req_id: str,
        vad_config: VADConfig | None = None,
        require_wake_word: bool = False,
        cycle_silently_on_timeout: bool = False,
        strip_optional_wake: bool = False,
    ) -> tuple[bool, bool]:
        """Run Capture -> STT -> Pipeline -> Acknowledgement for one utterance.

        Returns (had_valid_command, opened_wake_window).
        """
        session_lang = self._active_lang
        wav_path = str(self.work_dir / f"voice_cmd_{req_id}.wav")

        def _on_speech():
            self._set_ui_status("RECORDING", req_id, "Speech detected — recording utterance")
            self.state_machine.transition(req_id, VoiceState.SPEECH_DETECTED, "Speech energy detected")
            self.state_machine.transition(req_id, VoiceState.RECORDING, "Recording utterance")

        mono = self._req_mono.setdefault(req_id, {"voice_button_clicked": time.monotonic()})
        self._set_mic_active(True, req_id, reason="capture_started")
        cap: CaptureResult = self.audio.record_utterance(
            output_path=wav_path,
            config=vad_config or VADConfig(),
            input_device=self._input_device,
            stop_event=self._capture_stop_event,
            on_speech_start=_on_speech,
        )
        if isinstance(getattr(cap, "timings_mono", None), dict):
            mono.update(cap.timings_mono)
        # Immediately turn Voice OFF as soon as capture stops (endpoint, timeout, error, or manual stop)
        self._set_mic_active(False, req_id, reason=cap.reason)
        self._emit("vad_capture", {"request_id": req_id, **cap.to_dict()})

        try:
            if not cap.ok:
                if cap.reason in {"cancelled", "stopped"} or self._stop_event.is_set() or (self._wake_word_mode and self._wake_stop_event.is_set()):
                    self._set_ui_status("CANCELLED", req_id, "Listening stopped manually before speech completed.")
                    self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, cap.error or "Cancelled")
                elif cap.reason in {"no_speech_timeout", "speech_too_short", "buffer_error"}:
                    fail_stage = "audio_buffer" if cap.reason in {"speech_too_short", "buffer_error"} else "vad_capture"
                    self._set_ui_status("ERROR", req_id, cap.error or "No speech detected.")
                    self._last_error_info = {
                        "request_id": req_id,
                        "failing_stage": fail_stage,
                        "failure_class": "B_MALFORMED_AUDIO" if cap.reason == "buffer_error" else "A_NO_AUDIO_OR_SILENT",
                        "audio_file": None,
                        "audio_duration_s": round(cap.duration_s, 3),
                        "transcript": "",
                        "error": cap.error or "No speech detected.",
                        "timestamp": time.time(),
                    }
                    self.state_machine.force_terminal(req_id, VoiceState.TIMED_OUT, cap.error or "No speech detected")
                    if not cycle_silently_on_timeout:
                        self.speak_acknowledgement("not_understood", session_lang, req_id)
                else:
                    err_msg = cap.error or "Microphone error"
                    self._set_ui_status("ERROR", req_id, err_msg)
                    self._last_error_info = {
                        "request_id": req_id,
                        "failing_stage": "microphone",
                        "failure_class": "A_NO_AUDIO_OR_SILENT",
                        "audio_file": None,
                        "audio_duration_s": round(cap.duration_s, 3),
                        "transcript": "",
                        "error": sanitize_diagnostic_text(err_msg),
                        "timestamp": time.time(),
                    }
                    self.state_machine.force_terminal(req_id, VoiceState.ERROR, err_msg)
                    self.speak_acknowledgement("failed", session_lang, req_id, reason=err_msg)
                return False, False

            return self._process_captured_audio(
                req_id=req_id,
                cap=cap,
                wav_path=wav_path,
                session_lang=session_lang,
                require_wake_word=require_wake_word,
                strip_optional_wake=strip_optional_wake,
            )
        finally:
            try:
                if os.path.exists(wav_path):
                    os.remove(wav_path)
            except OSError:
                pass

    def _process_captured_audio(
        self,
        req_id: str,
        cap: CaptureResult,
        wav_path: str,
        session_lang: str,
        require_wake_word: bool = False,
        strip_optional_wake: bool = False,
    ) -> tuple[bool, bool]:
        """Shared post-capture stage: STT -> Wake-Word Prefix Guard -> Conversational/Action Pipeline -> TTS."""
        mono = self._req_mono.setdefault(req_id, {})

        def _preserve_failed_audio(stage: str, err: str, transcript: str = "") -> None:
            diag_wav = None
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 0:
                try:
                    import shutil
                    dest = self.work_dir / "voice_last_failed.wav"
                    shutil.copyfile(wav_path, dest)
                    diag_wav = dest.name
                except Exception:
                    diag_wav = None
            self._last_error_info = {
                "request_id": req_id,
                "failing_stage": stage,
                "audio_file": diag_wav,
                "audio_duration_s": round(cap.duration_s, 3),
                "transcript": transcript,
                "error": sanitize_diagnostic_text(err),
                "timestamp": time.time(),
            }
            self._emit("voice_error", self._last_error_info)

        if self._stop_event.is_set() or (self._wake_word_mode and self._wake_stop_event.is_set()):
            self._set_ui_status("CANCELLED", req_id, "Processing cancelled by user.")
            self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, "Cancelled before STT")
            return False, False

        self._set_ui_status("PROCESSING", req_id, "Processing your command (transcribing speech)...")
        self.state_machine.transition(req_id, VoiceState.ENDPOINT_DETECTED, f"Stopped ({cap.reason}, {cap.duration_s:.2f}s)")
        self.state_machine.transition(req_id, VoiceState.PROCESSING, "Voice OFF — processing captured utterance")
        self.state_machine.transition(req_id, VoiceState.TRANSCRIBING, f"Calling STT ({session_lang})")
        wav_bytes = os.path.getsize(wav_path) if os.path.exists(wav_path) else 0
        print(f"[VoiceSession] Captured {cap.duration_s:.2f}s ({wav_bytes} bytes, reason={cap.reason}) -> STT ({session_lang})")

        mono["stt_started"] = time.monotonic()
        stt_res: STTResult = self.stt_fn(wav_path, lang=session_lang)
        mono["stt_completed"] = time.monotonic()
        self._emit("stt_result", {"request_id": req_id, **stt_res.to_dict()})

        if self._stop_event.is_set():
            self._set_ui_status("CANCELLED", req_id, "Processing cancelled by user.")
            self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, "Cancelled during STT")
            return False, False

        if not stt_res.ok:
            err_msg = stt_res.error or f"STT failed ({stt_res.status})"
            fail_stage = "stt_empty" if stt_res.status == "empty_transcript" else "stt"
            _preserve_failed_audio(fail_stage, err_msg)
            self._last_recognition_diag = {
                "request_id": req_id,
                "audio_meta": cap.to_dict(),
                "raw_stt_transcript": stt_res.transcript,
                "stt_language": stt_res.language_code,
                "stt_status": stt_res.status,
                "recognized_language": None,
                "normalized_transcript": None,
                "intent": None,
                "entities": None,
                "execution_route": None,
                "error_source": "ASR",
            }
            if self._last_error_info:
                self._last_error_info["failure_class"] = (
                    "C_VALID_AUDIO_EMPTY_TRANSCRIPT" if stt_res.status == "empty_transcript" else "D_STT_REQUEST_FAILED"
                )
            self._set_ui_status("ERROR", req_id, err_msg)
            if self._wake_word_mode:
                self._emit_wake_state("recognition_failed", req_id, err_msg)
            if stt_res.status == "empty_transcript":
                self.state_machine.force_terminal(req_id, VoiceState.NOT_UNDERSTOOD, err_msg)
                self.speak_acknowledgement("not_understood", session_lang, req_id)
            elif stt_res.status == "timeout":
                self.state_machine.force_terminal(req_id, VoiceState.TIMED_OUT, err_msg)
                self.speak_acknowledgement("timed_out", session_lang, req_id)
            elif stt_res.status == "unsupported_language":
                self.state_machine.force_terminal(req_id, VoiceState.UNSUPPORTED, err_msg)
                self.speak_acknowledgement("unsupported", session_lang, req_id)
            else:
                self.state_machine.force_terminal(req_id, VoiceState.STT_FAILED, err_msg)
                self.speak_acknowledgement("stt_failed", session_lang, req_id)
            return False, False

        transcript = stt_res.transcript.strip()
        self._emit("speech_decoded", {"request_id": req_id, "text": transcript, "language": stt_res.language_code})

        effective_text = transcript
        if require_wake_word:
            has_wake, stripped = strip_wake_word_prefix(transcript, wake_word=self._wake_word)
            if not has_wake:
                self._emit("wake_filtered", {"request_id": req_id, "line": f"Ambient filtered: {transcript}"})
                self.state_machine.force_terminal(req_id, VoiceState.COMPLETED, "Ambient speech filtered")
                return False, False
            effective_text = stripped
            if not effective_text:
                self.state_machine.transition(req_id, VoiceState.WAKE_WORD_DETECTED, f"Wake word '{self._wake_word}' detected")
                self.speak_acknowledgement("wake_prompt", session_lang, req_id)
                self.state_machine.force_terminal(req_id, VoiceState.COMPLETED, "Wake prompt spoken")
                return True, True
        elif strip_optional_wake:
            has_wake, stripped = strip_wake_word_prefix(transcript, wake_word=self._wake_word)
            if has_wake:
                effective_text = stripped
                if not effective_text:
                    # User said ONLY "Meow" in Pattern B/follow-up -> never route bare wake word as Android action!
                    self.speak_acknowledgement("wake_prompt", session_lang, req_id)
                    self.state_machine.force_terminal(req_id, VoiceState.COMPLETED, "Bare wake word handled")
                    return False, False

        if is_voice_stop_phrase(effective_text):
            self.pipeline.cancel_active(serial=self._active_device, request_id=req_id)
            self._set_ui_status("CANCELLED", req_id, "Voice stop phrase received")
            self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, "Voice stop phrase received")
            self.speak_acknowledgement("cancelled", session_lang, req_id)
            return True, False

        self._set_ui_status("PROCESSING", req_id, f"Understanding: {effective_text}")
        self.state_machine.transition(req_id, VoiceState.UNDERSTANDING, f"Understanding: {effective_text}")

        spoken_progress_state = {"count": 0, "last": ""}

        def _spoken_progress_handler(detail_txt: str):
            msg = str(detail_txt or "").strip()
            if not msg or msg == spoken_progress_state["last"] or self._stop_event.is_set():
                return
            spoken_progress_state["last"] = msg
            spoken_progress_state["count"] += 1
            step_lang = session_lang
            if self._active_lang_hint == "auto" and stt_res.language_code and stt_res.language_code != "unknown":
                step_lang = stt_res.language_code
            self.speak_acknowledgement(
                "progress",
                step_lang,
                f"{req_id}-step-{spoken_progress_state['count']}",
                detail=msg,
            )
            if not self._stop_event.is_set():
                self._set_ui_status("EXECUTING", req_id, msg)

        def _progress_handler(evt: dict):
            step_num = int(evt.get("step", 0))
            detail = str(evt.get("detail", "")).strip()
            if detail:
                self._emit("acknowledgement", {
                    "request_id": req_id,
                    "stage": "progress",
                    "step": step_num,
                    "language": session_lang,
                    "text": detail if detail.lower().startswith(("step ", "స్టెప్ ")) else f"Step {step_num}: {detail}",
                    "spoken": False,
                })

        def _pipeline_emit(evt_name: str, payload: dict):
            if evt_name == "stage_update" and payload.get("stage") in {"adb_execution", "artemis_execution"}:
                try:
                    if self.state_machine.state == VoiceState.UNDERSTANDING:
                        self.state_machine.transition(req_id, VoiceState.EXECUTING, "Executing command on device")
                except Exception:
                    pass
            self._emit(evt_name, payload)

        self._set_ui_status("EXECUTING", req_id, "Processing turn...")
        if self._wake_word_mode:
            self._emit_wake_state("processing", req_id, f"Processing: {effective_text}")
        effective_hint = self._active_lang_hint
        if (not effective_hint or effective_hint.lower() == "auto") and stt_res.language_code and stt_res.language_code != "unknown":
            effective_hint = stt_res.language_code
        res = self.pipeline.process_turn(
            text=effective_text,
            conversation_id=self._conversation_id,
            user_id=self._user_id,
            selected_device=self._active_device,
            language_hint=effective_hint,
            request_id=req_id,
            emit_event=_pipeline_emit,
            on_progress=_progress_handler,
            on_spoken_progress=_spoken_progress_handler,
        )
        return self._finalize_pipeline_result(req_id, res, session_lang, cap, stt_res, _preserve_failed_audio), False

    def _build_latency_report(
        self,
        req_id: str,
        cap: CaptureResult,
        stt_res: STTResult,
        pipeline_res: dict,
        tts_wall_ms: float,
    ) -> dict:
        """Compute exact per-stage monotonic durations and identify the primary latency bottleneck."""
        m = dict(self._req_mono.get(req_id, {}))
        m.update(pipeline_res.get("timings_mono") or {})

        def _delta_ms(k_start: str, k_end: str) -> float | None:
            if k_start in m and k_end in m:
                return round(max(0.0, (m[k_end] - m[k_start]) * 1000.0), 2)
            return None

        p_ms = pipeline_res.get("timings_ms") or {}
        stage_durations_ms = {
            "mic_init_ms": _delta_ms("voice_button_clicked", "mic_initialized") or _delta_ms("capture_started", "mic_initialized"),
            "first_audio_ms": _delta_ms("mic_initialized", "first_audio_received"),
            "speech_wait_ms": _delta_ms("first_audio_received", "speech_detected"),
            "speech_capture_ms": round(cap.duration_s * 1000.0, 2),
            "buffer_finalize_ms": _delta_ms("recording_ended", "audio_buffer_finalized"),
            "stt_ms": round(float(stt_res.latency_ms or _delta_ms("stt_started", "stt_completed") or 0.0), 2),
            "language_detection_ms": float(p_ms.get("language_detection", 0.0)),
            "normalization_ms": float(p_ms.get("normalization", 0.0)),
            "intent_extraction_ms": float(p_ms.get("intent_extraction", 0.0)),
            "entity_extraction_ms": _delta_ms("intent_extraction_completed", "entity_extraction_completed") or 0.0,
            "intent_validation_ms": _delta_ms("entity_extraction_completed", "intent_validation_completed") or 0.0,
            "routing_ms": _delta_ms("intent_validation_completed", "routing_completed") or 0.0,
            "execution_ms": float(p_ms.get("adb_execution", p_ms.get("artemis_execution", 0.0))),
            "verification_ms": _delta_ms("android_action_completed", "verification_completed")
            or _delta_ms("task_verification_started", "task_verification_completed")
            or 0.0,
            "artemis_init_ms": _delta_ms("artemis_init_started", "artemis_init_completed"),
            "task_plan_ms": _delta_ms("complex_task_identified", "task_plan_generated"),
            "completion_emit_delay_ms": _delta_ms("task_verification_completed", "task_completion_emitted"),
            "webui_update_delay_ms": _delta_ms("task_completion_emitted", "webui_status_updated"),
            "tts_initiation_ms": _delta_ms("task_completion_emitted", "tts_started"),
            "tts_synth_and_play_ms": round(tts_wall_ms, 2),
            "tts_synth_only_ms": _delta_ms("tts_started", "tts_audio_received"),
            "tts_playback_ms": _delta_ms("tts_audio_playback_started", "tts_playback_completed")
            or _delta_ms("tts_audio_received", "tts_playback_completed"),
            "post_speech_to_exec_done_ms": _delta_ms("recording_ended", "verification_completed")
            or _delta_ms("recording_ended", "task_verification_completed")
            or _delta_ms("recording_ended", "execution_completed"),
            "post_speech_to_tts_done_ms": _delta_ms("recording_ended", "tts_playback_completed")
            or _delta_ms("recording_ended", "execution_completed"),
        }
        art_m = pipeline_res.get("artemis_metrics") or {}
        if art_m:
            stage_durations_ms["artemis_teardown_wait_ms"] = art_m.get("teardown_wait_ms", 0.0)
            stage_durations_ms["artemis_llm_calls"] = art_m.get("llm_calls", 0)
            stage_durations_ms["artemis_screenshots"] = art_m.get("screenshots_captured", 0)
            stage_durations_ms["artemis_adb_calls"] = art_m.get("adb_calls", 0)
            stage_durations_ms["artemis_retries"] = art_m.get("retries", 0)
        numeric_stages = {
            k: v for k, v in stage_durations_ms.items()
            if isinstance(v, (int, float)) and k not in {"speech_capture_ms", "post_speech_to_exec_done_ms", "post_speech_to_tts_done_ms", "tts_synth_and_play_ms"}
        }
        bottleneck_stage = max(numeric_stages, key=lambda k: numeric_stages[k]) if numeric_stages else None
        bottleneck_ms = numeric_stages[bottleneck_stage] if bottleneck_stage else 0.0
        report = {
            "request_id": req_id,
            "timestamps_mono": {k: round(v, 4) for k, v in m.items()},
            "durations_ms": stage_durations_ms,
            "bottleneck_stage": bottleneck_stage,
            "bottleneck_ms": bottleneck_ms,
        }
        self._last_latency_report = report

        # Preserve full recognition vs NLP/execution diagnostics (B1)
        intent_obj = pipeline_res.get("intent") or {}
        st = pipeline_res.get("status", "")
        err_src = None
        if st in {"clarification_needed", "unsupported"}:
            err_src = "NLP"
        elif st in {"failed", "timed_out", "device_unavailable", "partial"}:
            err_src = "ARTEMIS" if pipeline_res.get("execution_route") == "ARTEMIS" else "ADB"
        self._last_recognition_diag = {
            "request_id": req_id,
            "audio_meta": cap.to_dict(),
            "raw_stt_transcript": stt_res.transcript,
            "stt_language": stt_res.language_code,
            "stt_status": stt_res.status,
            "recognized_language": pipeline_res.get("detected_language"),
            "normalized_transcript": pipeline_res.get("normalized_text"),
            "intent": intent_obj.get("intent"),
            "entities": intent_obj.get("entities"),
            "execution_route": pipeline_res.get("execution_route"),
            "error_source": err_src,
        }
        return report

    def _finalize_pipeline_result(
        self,
        req_id: str,
        res: dict,
        fallback_lang: str,
        cap: CaptureResult,
        stt_res: STTResult,
        preserve_err_fn=None,
    ) -> bool:
        detected = res.get("detected_language") or {}
        stt_lang_fallback = stt_res.language_code if stt_res.language_code and stt_res.language_code != "unknown" else fallback_lang
        resp_lang = (
            resolve_session_language(self._active_lang_hint, detected.get("primary_language"))
            if self._active_lang_hint != "auto"
            else resolve_session_language(res.get("response_language") or "auto", detected.get("primary_language") or stt_lang_fallback)
        )
        status = res.get("status", "failed")
        message = res.get("message", "")
        route = res.get("execution_route", "")

        timings = res.get("timings_ms", {})
        router_ms = float(timings.get("language_detection", 0.0)) + float(timings.get("normalization", 0.0)) + float(timings.get("intent_extraction", 0.0))
        exec_ms = float(timings.get("adb_execution", timings.get("artemis_execution", 0.0)))
        self._emit("telemetry_timing", {
            "request_id": req_id,
            "vad": f"{cap.duration_s:.2f}s",
            "stt": f"{stt_res.latency_ms:.0f}ms",
            "router": f"{router_ms:.1f}ms",
            "exec": f"{exec_ms:.0f}ms",
            "tts": "synthesizing",
            "total": f"{float(timings.get('total', 0.0)) + stt_res.latency_ms:.0f}ms",
        })
        mono_map = self._req_mono.setdefault(req_id, {})
        mono_map.setdefault("task_completion_emitted", time.monotonic())
        task_plan = res.get("task_plan")
        if isinstance(task_plan, dict):
            task_plan["tts_status"] = "SYNTHESIZING"
            self._emit("task_plan_update", {"request_id": req_id, "plan": task_plan})

        self._emit("command_result", res)
        mono_map["webui_status_updated"] = time.monotonic()

        t_tts_wall = time.perf_counter()

        def _sync_plan_tts(tts_state: str):
            if isinstance(task_plan, dict):
                task_plan["tts_status"] = tts_state
                self._emit("task_plan_update", {"request_id": req_id, "plan": task_plan})

        def _emit_final_timing():
            tts_wall_ms = (time.perf_counter() - t_tts_wall) * 1000.0
            report = self._build_latency_report(req_id, cap, stt_res, res, tts_wall_ms)
            self._emit("telemetry_timing", {
                "request_id": req_id,
                "vad": f"{cap.duration_s:.2f}s",
                "stt": f"{stt_res.latency_ms:.0f}ms",
                "router": f"{router_ms:.1f}ms",
                "exec": f"{exec_ms:.0f}ms",
                "tts": f"{tts_wall_ms:.0f}ms",
                "total": f"{float(timings.get('total', 0.0)) + stt_res.latency_ms + tts_wall_ms:.0f}ms",
                "latency_report": report,
            })

        if status == "chat":
            reply_txt = res.get("conversational_reply") or message
            self.speak_acknowledgement("progress", resp_lang, req_id, detail=reply_txt)
            _emit_final_timing()
            self.state_machine.force_terminal(req_id, VoiceState.COMPLETED, reply_txt)
            self._set_ui_status("IDLE", req_id, reply_txt)
            return True

        if status == "waiting_for_confirmation":
            self._awaiting_voice_reply = True
            self.state_machine.transition(req_id, VoiceState.CONFIRMATION_REQUIRED, message)
            has_maps = bool(res.get("maps_diagnostics"))
            max_confirm_len = 220 if has_maps else 180
            spoken_q = res.get("conversational_reply") or (
                message if len(message) <= max_confirm_len else message[:max_confirm_len].rsplit(" ", 1)[0]
            )
            if resp_lang.startswith("te") and "అవును" not in spoken_q:
                spoken_q = f"{spoken_q} అవును లేదా వద్దు అని చెప్పండి."
            elif not resp_lang.startswith("te") and "yes" not in spoken_q.lower():
                spoken_q = f"{spoken_q} Say Yes or No."
            _, tts_ok, _ = self.speak_acknowledgement("confirmation_required", resp_lang, req_id, question=spoken_q)
            _sync_plan_tts("COMPLETED" if tts_ok else "FAILED")
            _emit_final_timing()
            return True

        if status == "completed":
            if self.state_machine.state != VoiceState.EXECUTING:
                self.state_machine.transition(req_id, VoiceState.EXECUTING, "Executed on device")
            self._set_ui_status("VERIFYING", req_id, "Verifying execution outcome...")
            self.state_machine.transition(req_id, VoiceState.VERIFYING, "Checking device outcome")
            maps_diag = res.get("maps_diagnostics") or {}
            raw_spoken = res.get("conversational_reply") or message
            spoken_msg = re.sub(r"\s*\([a-z0-9_.]+\)", "", raw_spoken).strip()
            max_done_len = 160 if maps_diag else 120
            if len(spoken_msg) > max_done_len:
                spoken_msg = spoken_msg.split(".")[0][: max_done_len - 4].rstrip() + "..."
            _, tts_ok, tts_err = self.speak_acknowledgement("completed", resp_lang, req_id, result=spoken_msg)
            _sync_plan_tts("COMPLETED" if tts_ok else "FAILED")
            _emit_final_timing()
            if tts_ok:
                self.state_machine.transition(req_id, VoiceState.COMPLETED, message)
                self._set_ui_status("IDLE", req_id, message)
            else:
                # Android execution succeeded & was verified; record TTS failure without failing device outcome
                self.state_machine.force_terminal(req_id, VoiceState.TTS_FAILED, f"Execution succeeded, but TTS playback failed ({tts_err}).")
                self._set_ui_status("IDLE", req_id, f"{message} (Voice output unavailable)")
            return True

        failing_stage = "artemis_execution" if route == "ARTEMIS" else "adb_execution"
        if status in {"clarification_needed", "unsupported"}:
            failing_stage = "intent_extraction"
        elif status == "device_unavailable":
            failing_stage = "device_check"

        if preserve_err_fn and status not in {"cancelled", "rejected"}:
            preserve_err_fn(failing_stage, message, stt_res.transcript)
            if self._last_error_info:
                self._last_error_info["failure_class"] = "E_STT_OK_EXECUTION_FAILED"

        if status == "waiting_for_user":
            self._awaiting_voice_reply = True
            spoken_help = res.get("conversational_reply") or message
            self.speak_acknowledgement("confirmation_required", resp_lang, req_id, question=spoken_help)
            _emit_final_timing()
            self.state_machine.force_terminal(req_id, VoiceState.COMPLETED, spoken_help)
            self._set_ui_status("IDLE", req_id, spoken_help)
            return True

        if status == "partial":
            self._set_ui_status("ERROR", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.PARTIAL, message)
            self.speak_acknowledgement("partial", resp_lang, req_id, detail=message)
        elif status == "clarification_needed":
            dec = res.get("decision") or {}
            clar_txt = res.get("conversational_reply") or message
            if dec.get("decision_type") in {"CLARIFICATION_REQUIRED", "CONTEXT_UPDATE"} and clar_txt:
                self.state_machine.force_terminal(req_id, VoiceState.NOT_UNDERSTOOD, clar_txt)
                self.speak_acknowledgement("confirmation_required", resp_lang, req_id, question=clar_txt)
                self._set_ui_status("IDLE", req_id, clar_txt)
            else:
                self._set_ui_status("ERROR", req_id, message)
                self.state_machine.force_terminal(req_id, VoiceState.NOT_UNDERSTOOD, message)
                self.speak_acknowledgement("not_understood", resp_lang, req_id)
        elif status == "unsupported":
            self._set_ui_status("ERROR", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.UNSUPPORTED, message)
            self.speak_acknowledgement("unsupported", resp_lang, req_id)
        elif status == "rejected":
            self._set_ui_status("CANCELLED", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.REJECTED, message)
            self.speak_acknowledgement("rejected", resp_lang, req_id, reason=message)
        elif status == "cancelled":
            if self._session_stop_event.is_set():
                return True
            self._set_ui_status("CANCELLED", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.CANCELLED, message)
            self.speak_acknowledgement("cancelled", resp_lang, req_id)
        elif status == "timed_out":
            self._set_ui_status("ERROR", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.TIMED_OUT, message)
            self.speak_acknowledgement("timed_out", resp_lang, req_id)
        elif status == "device_unavailable":
            self._set_ui_status("ERROR", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.DEVICE_UNAVAILABLE, message)
            short_reason = "Check USB cable and ADB connection." if len(message) > 55 else message
            self.speak_acknowledgement("device_unavailable", resp_lang, req_id, reason=short_reason)
        else:
            self._set_ui_status("ERROR", req_id, message)
            self.state_machine.force_terminal(req_id, VoiceState.FAILED, message)
            short_reason = message.split(".")[0][:65] if len(message) > 65 else message
            self.speak_acknowledgement("failed", resp_lang, req_id, reason=short_reason)

        _emit_final_timing()
        return True

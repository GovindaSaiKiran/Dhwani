"""Checkpoint 9 Voice State Machine, Gnani STT/TTS, Multilingual Acknowledgements & E2E Tests."""

import subprocess
import pytest
import requests

import sarvam_bridge as gb
import web_ui
from dhwani.acknowledgements import ACKNOWLEDGEMENTS, format_acknowledgement
from dhwani.adb_service import ADBService
from dhwani.artemis_runner import ArtemisResult
from dhwani.audio_capture import CaptureResult
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_session import VoiceSessionManager
from dhwani.voice_state import InvalidStateTransition, VoiceState, VoiceStateMachine


def test_voice_state_machine_transitions_and_stale_request_guard():
    sm = VoiceStateMachine()
    sm.begin_request("r1", VoiceState.LISTENING)
    sm.transition("r1", VoiceState.SPEECH_DETECTED)
    sm.transition("r1", VoiceState.RECORDING)
    sm.transition("r1", VoiceState.ENDPOINT_DETECTED)
    sm.transition("r1", VoiceState.TRANSCRIBING)
    sm.transition("r1", VoiceState.UNDERSTANDING)
    sm.transition("r1", VoiceState.EXECUTING)
    sm.transition("r1", VoiceState.VERIFYING)
    sm.transition("r1", VoiceState.COMPLETED)

    # Duplicate transition ignored
    assert sm.transition("r1", VoiceState.COMPLETED) is None

    # Stale request cannot overwrite active r1
    assert sm.transition("stale-0", VoiceState.FAILED) is None

    sm.finish_to_idle("r1")
    assert sm.state == VoiceState.IDLE

    # Invalid transition rejected
    sm.begin_request("r2", VoiceState.LISTENING)
    with pytest.raises(InvalidStateTransition):
        sm.transition("r2", VoiceState.COMPLETED)
    sm.reset()


def test_gnani_stt_and_tts_error_distinction(tmp_path, monkeypatch):
    monkeypatch.setenv("GNANI_API_KEY", "test_key")
    wav = tmp_path / "cmd.wav"
    wav.write_bytes(b"RIFF" + b"\x00" * 1024)

    class FakeResp:
        def __init__(self, code, json_data=None, content=b"", text=""):
            self.status_code = code
            self._json = json_data
            self.content = content
            self.text = text

        def json(self):
            if isinstance(self._json, Exception):
                raise self._json
            return self._json

    # 1. Recognized
    r_ok = gb.transcribe_audio_detailed(str(wav), lang="te-IN", http_post=lambda *a, **kw: FakeResp(200, {"transcript": "వాట్సాప్ తెరువు"}))
    assert r_ok.ok and r_ok.status == "recognized"

    # 2. Empty transcript
    r_emp = gb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=lambda *a, **kw: FakeResp(200, {"transcript": ""}))
    assert not r_emp.ok and r_emp.status == "empty_transcript"

    # 3. Malformed JSON
    r_bad = gb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=lambda *a, **kw: FakeResp(200, ValueError("bad json")))
    assert not r_bad.ok and r_bad.status == "invalid_response"

    # 4. Timeout
    def _timeout(*a, **kw):
        raise requests.exceptions.Timeout("timeout")
    r_to = gb.transcribe_audio_detailed(str(wav), lang="en-IN", http_post=_timeout)
    assert not r_to.ok and r_to.status == "timeout"

    # 5. Unsupported language
    r_unsup = gb.transcribe_audio_detailed(str(wav), lang="fr-FR")
    assert not r_unsup.ok and r_unsup.status == "unsupported_language"

    # 6. TTS HTTP error never reports synthesized
    t_err = gb.synthesize_speech_detailed("Hello", output_path=str(tmp_path / "o.wav"), lang="hi-IN", http_post=lambda *a, **kw: FakeResp(503))
    assert not t_err.ok and t_err.status == "http_error"

    # 7. TTS success (Sarvam JSON base64 audio payload)
    import base64
    b64_wav = base64.b64encode(b"RIFF" + b"\x01" * 500).decode("ascii")
    t_ok = gb.synthesize_speech_detailed("Hello", output_path=str(tmp_path / "o.wav"), lang="ml-IN", http_post=lambda *a, **kw: FakeResp(200, {"audios": [b64_wav]}))
    assert t_ok.ok and t_ok.status == "synthesized" and t_ok.language_code == "ml-IN"


@pytest.mark.parametrize("lang_code", [
    "en-IN", "te-IN", "hi-IN", "ta-IN", "kn-IN",
    "ml-IN", "bn-IN", "mr-IN", "gu-IN", "pa-IN", "or-IN",
])
def test_acknowledgements_exist_for_all_languages_and_outcomes(lang_code):
    required_keys = {
        "listening", "command_received", "understood", "confirmation_required",
        "executing", "progress", "completed", "partial", "not_understood",
        "unsupported", "rejected", "cancelled", "failed", "timed_out",
        "device_unavailable", "stt_failed",
    }
    assert required_keys.issubset(set(ACKNOWLEDGEMENTS[lang_code].keys()))
    for k in required_keys:
        txt = format_acknowledgement(k, lang=lang_code, action="WhatsApp", question="Confirm?", detail="Step 1", result="Done", reason="offline")
        assert isinstance(txt, str) and len(txt.strip()) > 0


def test_voice_session_e2e_outcomes_and_language_consistency(tmp_path):
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"

    def _adb_runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        if "pm path com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/wa.apk", "")
        if "monkey -p com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Events injected: 1", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    class FakeAudio:
        def __init__(self):
            self.played = []
        def record_utterance(self, output_path, **kwargs):
            if kwargs.get("on_speech_start"):
                kwargs["on_speech_start"]()
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 1024)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=1.2, speech_detected=True)
        def play_wav(self, audio_path, **kwargs):
            self.played.append(audio_path)
            return True, None

    spoken_events = []

    def _fake_tts(text, output_path, lang="en-IN", voice="Lakshmi"):
        with open(output_path, "wb") as f:
            f.write(b"RIFF" + b"\x02" * 600)
        return gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=604, latency_ms=120.0)

    def _make_session(transcript, artemis_runner=None, tts_override=None):
        pipe = DhwaniPipeline(
            adb_service=ADBService(adb_bin="adb", runner=_adb_runner),
            artemis_runner=artemis_runner,
            memory_store=MemoryStore(tmp_path / "mem.json"),
            pending_store=PendingActionStore(tmp_path / "pending.json"),
        )
        pipe.memory.save_contact("rahul", "+919876543210")
        spoken_events.clear()
        sess = VoiceSessionManager(
            pipeline=pipe,
            audio_manager=FakeAudio(),
            stt_fn=lambda path, lang="en-IN": gb.STTResult(True, "recognized", transcript=transcript, language_code=lang, latency_ms=90.0),
            tts_fn=tts_override or _fake_tts,
            emit_event=lambda name, payload: spoken_events.append((name, payload)),
            work_dir=tmp_path,
        )
        return sess, pipe

    # 1. Telugu command -> completes & acknowledges in Telugu (te-IN), returns to IDLE
    sess1, _ = _make_session("వాట్సాప్ తెరువు")
    sess1._active_lang = "te-IN"
    sess1._active_lang_hint = "te-IN"
    sess1._active_device = "emulator-5554"
    sess1._single_shot_worker()
    assert sess1.state_machine.state == VoiceState.IDLE
    acks1 = [p for n, p in spoken_events if n == "acknowledgement"]
    assert any(a["stage"] == "completed" and a["language"] == "te-IN" for a in acks1)

    # 2. Sensitive command -> CONFIRMATION_REQUIRED, then rejected -> speaks rejected
    sess2, pipe2 = _make_session("call Rahul")
    sess2._active_lang = "hi-IN"
    sess2._active_lang_hint = "hi-IN"
    sess2._active_device = "emulator-5554"
    sess2._single_shot_worker()
    acks2 = [p for n, p in spoken_events if n == "acknowledgement"]
    assert any(a["stage"] == "confirmation_required" and a["language"] == "hi-IN" for a in acks2)
    res_rej = pipe2.confirm_pending("नहीं")
    assert res_rej["status"] == "rejected"

    # 3. Partial completion in Artemis -> PARTIAL acknowledgement
    class PartialArtemis:
        def cancel(self):
            return False
        def run_goal(self, goal, serial, request_id, on_progress=None, **kwargs):
            if on_progress:
                on_progress({"request_id": request_id, "step": 1, "status": "IN_PROGRESS", "detail": "Opened WhatsApp"})
            return ArtemisResult(False, False, 1, "Partially completed (Opened WhatsApp), then failed (exit code 1).", partial=True, completed_steps=["Opened WhatsApp"])

    sess3, _ = _make_session("Open gallery and select the first photo", artemis_runner=PartialArtemis())
    sess3._active_lang = "en-IN"
    sess3._active_lang_hint = "en-IN"
    sess3._active_device = "emulator-5554"
    sess3._single_shot_worker()
    acks3 = [p for n, p in spoken_events if n == "acknowledgement"]
    assert any(a["stage"] == "partial" for a in acks3)

    # 4. TTS failure does NOT claim spoken success
    sess4, _ = _make_session(
        "Open WhatsApp",
        tts_override=lambda *a, **kw: gb.TTSResult(False, "network_error", error="TTS offline"),
    )
    sess4._active_lang = "en-IN"
    sess4._active_lang_hint = "en-IN"
    sess4._active_device = "emulator-5554"
    sess4._single_shot_worker()
    tts_events = [p for n, p in spoken_events if n == "tts_status"]
    assert any(e["status"] == "tts_failed" for e in tts_events)
    assert all(e["status"] != "spoken" for e in tts_events)


def test_webui_voice_endpoints():
    client = web_ui.app.test_client()
    r_devs = client.get("/api/audio/devices")
    assert r_devs.status_code == 200
    assert "inputs" in r_devs.get_json() and "outputs" in r_devs.get_json()

    r_status = client.get("/api/voice/status")
    assert r_status.status_code == 200
    assert r_status.get_json()["state"] == "IDLE"

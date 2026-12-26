"""Comprehensive Tests for Configurable MEOW Wake Word Activation & Continuous Standby Lifecycle."""

from __future__ import annotations

import json
import subprocess
import time
import numpy as np
import pytest

import sarvam_bridge as gb
import web_ui
from dhwani.adb_service import ADBService
from dhwani.audio_capture import AudioManager, CaptureResult, VADConfig
from dhwani.config import WAKE_WORD_MODEL_DIR, get_wake_word
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_session import VoiceSessionManager, extract_wake_word
from dhwani.voice_state import VoiceState, VoiceStateMachine
from dhwani.wake_word import LocalWakeWordSpotter, strip_wake_word_prefix


def _make_adb_stub():
    opened = []
    fg_state = {"pkg": "com.sec.android.app.launcher/.Launcher"}

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device model:Pixel\n", "")
        if "pm list users" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Users:\n\tUserInfo{0:Owner:4c13} running\n", "")
        if "==ENABLED==" in joined:
            out = (
                "==ENABLED==\npackage:com.whatsapp\npackage:com.android.chrome\n"
                "==DISABLED==\n==SYSTEM==\n==THIRD==\npackage:com.whatsapp\npackage:com.android.chrome\n"
                "==LAUNCHER==\ncom.whatsapp/.Main\ncom.android.chrome/.Main"
            )
            return subprocess.CompletedProcess(cmd, 0, out, "")
        if "pm path " in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/base.apk", "")
        if "monkey " in joined or "am start" in joined:
            opened.append(joined)
            if "chrome" in joined.lower():
                fg_state["pkg"] = "com.android.chrome/.Main"
            elif "whatsapp" in joined.lower():
                fg_state["pkg"] = "com.whatsapp/.Main"
            return subprocess.CompletedProcess(cmd, 0, "Events injected: 1", "")
        if "dumpsys activity activities" in joined:
            return subprocess.CompletedProcess(cmd, 0, f"mResumedActivity: {fg_state['pkg']}", "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    return ADBService(adb_bin="adb", runner=_runner), opened


def test_configurable_wake_word_prefix_isolation_and_preservation(monkeypatch):
    # Default must be meow
    monkeypatch.delenv("DHWANI_WAKE_WORD", raising=False)
    assert get_wake_word() == "meow"

    # Pattern A: standalone wake word (including Telugu-script transliteration & vocative)
    assert strip_wake_word_prefix("Meow") == (True, "")
    assert strip_wake_word_prefix("Hey Meow!") == (True, "")
    assert strip_wake_word_prefix("మ్యావ్") == (True, "")

    # Pattern B: wake word + command in one utterance -> strips ONLY wake prefix
    assert strip_wake_word_prefix("Meow, open WhatsApp.") == (True, "open WhatsApp.")
    assert strip_wake_word_prefix("Meow వాట్సాప్ తెరువు") == (True, "వాట్సాప్ తెరువు")
    assert strip_wake_word_prefix("Meow play meow song") == (True, "play meow song")

    # Ordinary speech or commands mentioning word inside body -> NOT falsely stripped
    assert strip_wake_word_prefix("open YouTube and play meow song") == (False, "open YouTube and play meow song")
    assert strip_wake_word_prefix("Now open WhatsApp") == (False, "Now open WhatsApp")

    # Configurable custom wake word via DHWANI_WAKE_WORD
    monkeypatch.setenv("DHWANI_WAKE_WORD", "buddy")
    assert get_wake_word() == "buddy"
    assert extract_wake_word("Buddy, open Chrome") == (True, "open Chrome")
    assert extract_wake_word("Meow open Chrome") == (False, "Meow open Chrome")


def test_wake_word_voice_state_machine_full_lifecycle():
    sm = VoiceStateMachine()
    sm.begin_request("w1", VoiceState.WAKE_WORD_STANDBY)
    sm.transition("w1", VoiceState.WAKE_WORD_DETECTED)
    sm.transition("w1", VoiceState.LISTENING)
    sm.transition("w1", VoiceState.RECORDING)
    sm.transition("w1", VoiceState.ENDPOINT_DETECTED)
    sm.transition("w1", VoiceState.TRANSCRIBING)
    sm.transition("w1", VoiceState.UNDERSTANDING)
    sm.transition("w1", VoiceState.EXECUTING)
    sm.transition("w1", VoiceState.VERIFYING)
    sm.transition("w1", VoiceState.SPEAKING)
    sm.transition("w1", VoiceState.WAKE_WORD_STANDBY)
    sm.transition("w1", VoiceState.DISABLED)
    sm.finish_to_idle("w1")
    assert sm.state == VoiceState.IDLE


def test_local_spotter_rejects_low_confidence_and_handles_auto_flush(monkeypatch):
    class FakeRecognizer:
        def __init__(self, rate, grammar):
            self.grammar = json.loads(grammar)
            self.calls = 0

        def AcceptWaveform(self, data):
            self.calls += 1
            return self.calls == 2

        def PartialResult(self):
            return json.dumps({"partial": ""})

        def Result(self):
            # Low confidence candidate should be blocked cleanly!
            return json.dumps({"text": "meow", "result": [{"word": "meow", "conf": 0.31}]})

        def FinalResult(self):
            return json.dumps({"text": "[unk]"})

        def Reset(self):
            pass

    spot = LocalWakeWordSpotter(
        wake_word="meow",
        sensitivity=0.5,
        recognizer_factory=lambda r, g: FakeRecognizer(r, g),
    )
    assert "meow" in spot.active_grammar
    assert "[unk]" in spot.active_grammar

    speech = (np.ones(1600, dtype=np.int16) * 800)
    assert spot.feed_chunk(speech, cooldown_s=0.0) is None
    # Call 2 returns conf=0.31 < min_confidence -> rejected!
    assert spot.feed_chunk(speech, cooldown_s=0.0) is None

    # Real local Vosk smoke check when downloaded in .models/
    if WAKE_WORD_MODEL_DIR.exists():
        real_spot = LocalWakeWordSpotter(wake_word="meow", sensitivity=0.65)
        silent = np.zeros(1600, dtype=np.int16)
        assert real_spot.feed_chunk(silent, cooldown_s=0.0) is None


def test_pattern_a_and_pattern_b_handoff_tts_isolation_and_standby_loop(tmp_path):
    adb, opened = _make_adb_stub()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )

    # Scripted recognizer + stream covering:
    # Cycle 1 (Pattern A): "Meow" -> pause -> TTS prompt (mic MUST be OFF!) -> Telugu command "వాట్సాప్ తెరువు"
    # Cycle 2 (Pattern B): "Meow, open Chrome" in one continuous speech burst -> immediately processed!
    cycle = {"n": 0}
    mic_states_during_tts = []
    spoken_texts = []
    events = []

    class ScriptedAudio(AudioManager):
        def monitor_wake_word_or_command(self, spotter, command_output_path, **kwargs):
            cycle["n"] += 1
            on_mic_ready = kwargs.get("on_mic_ready")
            on_wake = kwargs.get("on_wake_detected")
            on_cmd_start = kwargs.get("on_command_speech_start")
            if on_mic_ready:
                on_mic_ready()
            if cycle["n"] == 1:
                if on_wake:
                    on_wake({"wake_word": "meow", "confidence": 0.96, "latency_ms": 18.0})
                from dhwani.audio_capture import WakeCaptureResult
                return WakeCaptureResult(True, "A", wake_event={"wake_word": "meow"}, reason="wake_only_pause")
            if cycle["n"] == 2:
                if on_wake:
                    on_wake({"wake_word": "meow", "confidence": 0.92, "latency_ms": 14.0})
                if on_cmd_start:
                    on_cmd_start()
                with open(command_output_path, "wb") as f:
                    f.write(b"RIFF" + b"\x00" * 600)
                from dhwani.audio_capture import WakeCaptureResult
                cap = CaptureResult(True, command_output_path, "endpoint_detected", duration_s=1.1, speech_detected=True)
                return WakeCaptureResult(True, "B", wake_event={"wake_word": "meow"}, capture=cap, reason="endpoint_detected")
            # Cycle 3: disable wake mode cleanly
            sess.disable_wake_word_mode(cancel_active_task=False)
            from dhwani.audio_capture import WakeCaptureResult
            return WakeCaptureResult(False, "stopped", reason="stopped_by_user")

        def record_utterance(self, output_path, **kwargs):
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 600)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=0.9, speech_detected=True)

        def play_wav(self, audio_path, **kwargs):
            mic_states_during_tts.append(sess._mic_active)
            return True, None

    stt_transcripts = iter(["వాట్సాప్ తెరువు", "Meow open Chrome"])

    def _fake_stt(path, lang="en-IN"):
        t = next(stt_transcripts)
        return gb.STTResult(True, "recognized", transcript=t, language_code=("te-IN" if "వాట్" in t else "en-IN"), latency_ms=25.0)

    def _fake_tts(text, output_path, lang="te-IN", voice="Lakshmi"):
        spoken_texts.append((lang, text))
        with open(output_path, "wb") as f:
            f.write(b"RIFF" + b"\x02" * 400)
        return gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=404, latency_ms=10.0)

    class DummySpotter:
        def reset(self):
            pass

    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=ScriptedAudio(),
        stt_fn=_fake_stt,
        tts_fn=_fake_tts,
        emit_event=lambda n, p: events.append((n, p)),
        work_dir=tmp_path,
        wake_spotter=DummySpotter(),
    )

    ok, _ = sess.start_session(lang="te-IN", selected_device="em-1", wake_word_mode=True, wake_word="meow")
    assert ok is True
    sess._worker_thread.join(timeout=8.0)

    # Verify BOTH Pattern A & Pattern B executed and returned to standby cleanly
    assert any("WhatsApp" in txt or "com.whatsapp" in txt for txt in opened)
    assert any("chrome" in txt.lower() for txt in opened)
    # Mic MUST NEVER be active during ANY TTS playback (self-trigger prevention!)
    assert len(mic_states_during_tts) >= 3
    assert all(m is False for m in mic_states_during_tts)
    # Localized Telugu prompt spoken on Pattern A
    assert any("చెప్పండి" in txt for _, txt in spoken_texts)
    assert any(n == "wake_word_state" and p.get("status") == "returned_to_standby" for n, p in events)
    assert any(n == "wake_word_state" and p.get("status") == "disabled" for n, p in events)


def test_wake_word_failure_and_webui_controls(tmp_path, monkeypatch):
    # Microphone unavailable stops cleanly and emits mic_unavailable
    adb, _ = _make_adb_stub()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    events = []

    class BrokenMicAudio(AudioManager):
        def monitor_wake_word_or_command(self, spotter, command_output_path, **kwargs):
            from dhwani.audio_capture import WakeCaptureResult
            return WakeCaptureResult(False, "error", reason="mic_unavailable", error="No default input device")

    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=BrokenMicAudio(),
        emit_event=lambda n, p: events.append((n, p)),
        work_dir=tmp_path,
        wake_spotter=type("S", (), {"reset": lambda self: None})(),
    )
    ok, _ = sess.start_session(lang="te-IN", wake_word_mode=True)
    assert ok is True
    sess._worker_thread.join(timeout=5.0)
    assert any(n == "wake_word_state" and p.get("status") == "mic_unavailable" for n, p in events)
    assert sess._wake_word_mode is False

    # WebUI controls: off at startup, renders MEOW bar, enable/disable endpoints work without killing unrelated state
    client = web_ui.app.test_client()
    st_r = client.get("/api/wake_word/status")
    assert st_r.status_code == 200
    assert st_r.get_json()["wake_word_mode"] is False

    html = client.get("/").get_data(as_text=True)
    assert "btnWakeWord" in html
    assert "MEOW" in html

    monkeypatch.setattr(web_ui.voice_session, "start_session", lambda **kw: (True, "Wake Word Mode (MEOW) enabled."))
    monkeypatch.setattr(web_ui.voice_session, "disable_wake_word_mode", lambda cancel_active_task=False: {"status": "disabled", "wake_word_mode": False, "wake_word": "meow"})
    en_r = client.post("/api/wake_word/enable", json={"lang": "te-IN"})
    assert en_r.status_code == 202
    assert en_r.get_json()["wake_word_mode"] is True

    dis_r = client.post("/api/wake_word/disable", json={"cancel_active_task": False})
    assert dis_r.status_code == 200
    assert dis_r.get_json()["wake_word_mode"] is False

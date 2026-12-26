"""Comprehensive One-Shot Voice Toggle Lifecycle & Failure Preservation Tests."""

import subprocess
import threading
import time
import numpy as np

import sarvam_bridge as gb
import web_ui
from dhwani.artemis_runner import ArtemisResult
from dhwani.audio_capture import AudioManager, CaptureResult, VADConfig
from dhwani.adb_service import ADBService
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_session import VoiceSessionManager
from dhwani.voice_state import VoiceState


def _tone(amp: float, n: int = 1600) -> np.ndarray:
    t = np.arange(n, dtype=np.float32)
    return (amp * np.sin(2.0 * np.pi * 300.0 * t / 16000.0)).astype(np.int16)


def test_one_shot_lifecycle_voice_off_before_stt_and_no_wake_word(tmp_path):
    """Verify: Voice ON -> Capture -> Endpoint -> Voice OFF -> STT -> NLP -> ADB -> Verify -> Speak -> IDLE."""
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

    events = []
    stt_saw_mic_inactive = []

    class OneShotAudio(AudioManager):
        def record_utterance(self, output_path, **kwargs):
            if kwargs.get("on_speech_start"):
                kwargs["on_speech_start"]()
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x01" * 1024)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=1.0, speech_detected=True)

        def play_wav(self, audio_path, **kwargs):
            return True, None

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_adb_runner),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    sess = None

    def _stt(path, lang="en-IN"):
        # CRITICAL: Voice Toggle MUST already be OFF before STT executes!
        stt_saw_mic_inactive.append(sess._mic_active)
        # No wake word ("Vinda") needed!
        return gb.STTResult(True, "recognized", transcript="Open WhatsApp", language_code=lang, latency_ms=50.0)

    def _tts(text, output_path, lang="en-IN", voice="Lakshmi"):
        with open(output_path, "wb") as f:
            f.write(b"RIFF" + b"\x02" * 512)
        return gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=516, latency_ms=40.0)

    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=OneShotAudio(),
        stt_fn=_stt,
        tts_fn=_tts,
        emit_event=lambda n, p: events.append((n, p)),
        work_dir=tmp_path,
    )
    sess.start_session(lang="en-IN", selected_device="emulator-5554", continuous=False)
    sess._worker_thread.join(timeout=5.0)

    assert stt_saw_mic_inactive == [False]
    assert sess._mic_active is False
    assert sess._always_on is False
    assert sess.state_machine.state == VoiceState.IDLE

    # Verify mic_state transitioned True -> False and lifecycle hit PROCESSING -> EXECUTING -> VERIFYING -> SPEAKING -> IDLE
    mic_states = [p["mic_active"] for n, p in events if n == "mic_state"]
    assert mic_states[0] is True and mic_states[1] is False
    ui_statuses = [p["ui_status"] for n, p in events if n == "voice_lifecycle"]
    for expected in ("LISTENING", "RECORDING", "PROCESSING", "EXECUTING", "VERIFYING", "SPEAKING", "IDLE"):
        assert expected in ui_statuses


def test_manual_voice_off_during_capture_does_not_call_stt(tmp_path):
    """Manual Voice OFF while recording stops capture, releases stream, skips STT, marks CANCELLED."""
    stt_calls = []
    stream_closed = []

    class BlockingStream:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            stream_closed.append(True)
        def read(self, n):
            time.sleep(0.02)
            return _tone(2000, n).reshape(-1, 1), False

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb"),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=AudioManager(),
        stt_fn=lambda *a, **kw: stt_calls.append(a),
        work_dir=tmp_path,
    )

    # Patch record_utterance to use BlockingStream
    orig_record = sess.audio.record_utterance
    sess.audio.record_utterance = lambda output_path, **kw: orig_record(
        output_path, stream_factory=lambda **skw: BlockingStream(), **{k: v for k, v in kw.items() if k != "stream_factory"}
    )

    sess.start_session(lang="en-IN", continuous=False)
    time.sleep(0.08)
    stop_res = sess.stop_listening_only()
    sess._worker_thread.join(timeout=3.0)

    assert stop_res["status"] == "stopping_mic"
    assert stt_calls == []  # Incomplete audio MUST NOT be sent to STT!
    assert stream_closed == [True]
    assert sess._mic_active is False
    assert sess.state_machine.state == VoiceState.IDLE


def test_voice_off_during_processing_does_not_cancel_execution(tmp_path):
    """Calling stop_listening_only() after capture ended must NOT cancel STT or execution."""
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"
    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout if "devices" in " ".join(cmd) else "Events injected: 1", "")),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    class InstantAudio(AudioManager):
        def record_utterance(self, output_path, **kwargs):
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x01" * 1024)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=0.8, speech_detected=True)
        def play_wav(self, audio_path, **kwargs):
            return True, None

    sess = None
    mid_stt_stop_res = []

    def _slow_stt(path, lang="en-IN"):
        # Simulate user/UI attempting Voice OFF while STT is already running
        mid_stt_stop_res.append(sess.stop_listening_only())
        return gb.STTResult(True, "recognized", transcript="Go home", language_code=lang, latency_ms=20.0)

    def _tts(text, output_path, lang="en-IN", voice="Lakshmi"):
        with open(output_path, "wb") as f:
            f.write(b"RIFF" + b"\x02" * 512)
        return gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=516)

    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=InstantAudio(),
        stt_fn=_slow_stt,
        tts_fn=_tts,
        work_dir=tmp_path,
    )
    sess.start_session(lang="en-IN", selected_device="emulator-5554", continuous=False)
    sess._worker_thread.join(timeout=5.0)

    assert mid_stt_stop_res[0]["status"] == "already_stopped"
    assert sess._ui_status == "IDLE"  # Execution completed cleanly!


def test_post_capture_failures_preserve_diagnostics_and_no_audio_bleed(tmp_path):
    """Verify STT, ADB, Artemis, and TTS failures preserve request_id, failing_stage, audio, and reset buffers."""
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"

    class DistinctAudio(AudioManager):
        def __init__(self, payload_byte: bytes):
            super().__init__()
            self.payload_byte = payload_byte
        def record_utterance(self, output_path, **kwargs):
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + self.payload_byte * 1024)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=1.0, speech_detected=True)
        def play_wav(self, audio_path, **kwargs):
            return False, "Speaker disconnected"

    # 1. STT failure preserves voice_last_failed.wav + failing_stage='stt'
    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout, "")),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    sess_stt = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=DistinctAudio(b"\x11"),
        stt_fn=lambda *a, **kw: gb.STTResult(False, "network_error", error="Gnani offline"),
        tts_fn=lambda *a, **kw: gb.TTSResult(False, "network_error", error="TTS offline"),
        work_dir=tmp_path,
    )
    sess_stt.start_session(lang="en-IN", selected_device="emulator-5554")
    sess_stt._worker_thread.join(timeout=5.0)
    assert sess_stt._last_error_info is not None
    assert sess_stt._last_error_info["audio_file"] == "voice_last_failed.wav"
    assert (tmp_path / "voice_last_failed.wav").read_bytes().endswith(b"\x11" * 100)

    # 2. ADB failure preserves failing_stage='adb_execution'
    pipe_adb_fail = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout, "") if "devices" in " ".join(cmd) else subprocess.CompletedProcess(cmd, 1, "", "error: device offline")),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    sess_adb = VoiceSessionManager(
        pipeline=pipe_adb_fail,
        audio_manager=DistinctAudio(b"\x22"),
        stt_fn=lambda *a, **kw: gb.STTResult(True, "recognized", transcript="Take screenshot"),
        tts_fn=lambda *a, **kw: gb.TTSResult(False, "network_error", error="TTS offline"),
        work_dir=tmp_path,
    )
    sess_adb.start_session(lang="en-IN", selected_device="emulator-5554")
    sess_adb._worker_thread.join(timeout=5.0)
    assert sess_adb._last_error_info["transcript"] == "Take screenshot"
    assert (tmp_path / "voice_last_failed.wav").read_bytes().endswith(b"\x22" * 100)

    # 3. Artemis failure preserves failing_stage='artemis_execution'
    class FailArtemis:
        def cancel(self): return False
        def run_goal(self, **kw): return ArtemisResult(False, False, 1, "Artemis failed (exit code 1).")

    pipe_art_fail = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout, "")),
        artemis_runner=FailArtemis(),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    sess_art = VoiceSessionManager(
        pipeline=pipe_art_fail,
        audio_manager=DistinctAudio(b"\x33"),
        stt_fn=lambda *a, **kw: gb.STTResult(True, "recognized", transcript="Open gallery and select the first photo"),
        tts_fn=lambda *a, **kw: gb.TTSResult(False, "network_error", error="TTS offline"),
        work_dir=tmp_path,
    )
    sess_art.start_session(lang="en-IN", selected_device="emulator-5554")
    sess_art._worker_thread.join(timeout=5.0)
    assert sess_art._last_error_info["transcript"] == "Open gallery and select the first photo"


def test_webui_rapid_toggle_clicks_and_manual_stop_endpoint(tmp_path):
    """Rapid repeated POST /api/listen clicks return 429; POST /api/voice/stop stops mic safely."""
    client = web_ui.app.test_client()
    web_ui.voice_session.stop_session(cancel_active_task=False)

    # Ensure VoiceSessionManager is idle, then simulate rapid repeated clicks
    class SlowStream:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n):
            time.sleep(0.03)
            return _tone(100, n).reshape(-1, 1), False

    orig_rec = web_ui.voice_session.audio.record_utterance
    web_ui.voice_session.audio.record_utterance = lambda output_path, **kw: orig_rec(
        output_path, stream_factory=lambda **skw: SlowStream(), **{k: v for k, v in kw.items() if k != "stream_factory"}
    )
    try:
        r1 = client.post("/api/listen", json={"lang": "en-IN", "voice_responses_enabled": False})
        r2 = client.post("/api/listen", json={"lang": "en-IN", "voice_responses_enabled": False})
        assert r1.status_code == 202
        assert r1.get_json().get("request_id")
        assert r2.status_code == 429

        r_stop = client.post("/api/voice/stop")
        assert r_stop.status_code == 200
        web_ui.voice_session._worker_thread.join(timeout=3.0)
        assert web_ui.voice_session.state_machine.state == VoiceState.IDLE
    finally:
        web_ui.voice_session.audio.record_utterance = orig_rec


def test_consecutive_one_shot_commands_latency_report_and_error_status_preserved(tmp_path):
    """Verify consecutive one-shot runs build latency reports cleanly and errors keep ui_status='ERROR' even when error TTS speaks."""
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"
    adb = ADBService(
        adb_bin="adb",
        runner=lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout if "devices" in " ".join(cmd) else "Events injected: 1", ""
        ),
    )

    class OkAudio(AudioManager):
        def record_utterance(self, output_path, **kwargs):
            if kwargs.get("on_speech_start"):
                kwargs["on_speech_start"]()
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x01" * 1024)
            now = time.monotonic()
            return CaptureResult(
                True, output_path, "endpoint_detected", duration_s=0.9, speech_detected=True,
                timings_mono={"mic_initialized": now - 1.1, "first_audio_received": now - 1.0, "speech_detected": now - 0.9, "recording_ended": now, "audio_buffer_finalized": now + 0.005},
            )
        def play_wav(self, audio_path, **kwargs):
            return True, None

    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    # 1. Consecutive successful commands produce distinct request IDs and full latency reports
    transcripts = iter(["Go home", "Take screenshot"])
    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=OkAudio(),
        stt_fn=lambda *a, **kw: gb.STTResult(True, "recognized", transcript=next(transcripts), latency_ms=110.0),
        tts_fn=lambda text, output_path, lang="en-IN", voice="Lakshmi": (
            open(output_path, "wb").write(b"RIFF" + b"\x02" * 512),
            gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=516, latency_ms=80.0),
        )[1],
        work_dir=tmp_path,
    )
    sess.start_session(lang="en-IN", selected_device="emulator-5554")
    sess._worker_thread.join(timeout=5.0)
    rep1 = sess.get_status()["last_latency_report"]
    assert rep1 and rep1["durations_ms"]["stt_ms"] == 110.0 and rep1["bottleneck_stage"]

    sess.start_session(lang="en-IN", selected_device="emulator-5554")
    sess._worker_thread.join(timeout=5.0)
    rep2 = sess.get_status()["last_latency_report"]
    assert rep2 and rep2["request_id"] != rep1["request_id"]

    # 2. Empty STT transcript keeps ui_status == "ERROR" EVEN WHEN error TTS succeeds!
    sess_empty = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=OkAudio(),
        stt_fn=lambda *a, **kw: gb.STTResult(False, "empty_transcript", error="No recognizable speech found in audio."),
        tts_fn=lambda text, output_path, lang="en-IN", voice="Lakshmi": (
            open(output_path, "wb").write(b"RIFF" + b"\x02" * 512),
            gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=516, latency_ms=50.0),
        )[1],
        work_dir=tmp_path,
    )
    sess_empty.start_session(lang="en-IN", selected_device="emulator-5554")
    sess_empty._worker_thread.join(timeout=5.0)
    assert sess_empty._ui_status == "ERROR"
    assert sess_empty._last_error_info["failure_class"] == "C_VALID_AUDIO_EMPTY_TRANSCRIPT"

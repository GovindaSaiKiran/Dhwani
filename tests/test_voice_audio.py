"""Checkpoint 9 Audio, Microphone, VAD, Endpointing, and Half-Duplex Tests."""

import threading
import time
import numpy as np

from dhwani.audio_capture import AudioManager, HalfDuplexGate, VADConfig, VADProcessor


def _tone(amp: float, samples: int = 1600) -> np.ndarray:
    t = np.arange(samples, dtype=np.float32)
    return (amp * np.sin(2.0 * np.pi * 300.0 * t / 16000.0)).astype(np.int16)


class FakeInputStream:
    def __init__(self, chunks, fail_at: int | None = None, fail_exc: Exception | None = None, on_read=None):
        self._chunks = list(chunks)
        self._idx = 0
        self._fail_at = fail_at
        self._fail_exc = fail_exc
        self._on_read = on_read
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.closed = True

    def read(self, n):
        if self._on_read:
            self._on_read(self._idx)
        if self._fail_at is not None and self._idx >= self._fail_at:
            raise self._fail_exc or RuntimeError("stream read error")
        if self._idx < len(self._chunks):
            c = self._chunks[self._idx]
            self._idx += 1
            return c.reshape(-1, 1), False
        return np.zeros((n, 1), dtype=np.int16), False


def test_vad_normal_speech_stops_at_endpoint():
    vad = VADProcessor(VADConfig())
    # 300ms zero warmup + 300ms 150-RMS room noise + 800ms speech + 1200ms silence
    for _ in range(3):
        assert not vad.process_chunk(np.zeros(1600, dtype=np.int16))
    for _ in range(3):
        assert not vad.process_chunk(_tone(200))
    for _ in range(8):
        assert not vad.process_chunk(_tone(2000))
    stopped = False
    for _ in range(15):
        if vad.process_chunk(_tone(200)):
            stopped = True
            break
    assert stopped
    assert vad.stop_reason == "endpoint_detected"
    assert vad.speech_started is True


def test_vad_short_pause_inside_sentence_does_not_prematurely_cut():
    vad = VADProcessor(VADConfig(silence_duration_s=1.1))
    for _ in range(6):
        vad.process_chunk(_tone(180))  # warmup + calibration
    for _ in range(5):
        vad.process_chunk(_tone(2000))  # word 1
    for _ in range(4):
        assert not vad.process_chunk(_tone(120))  # 400ms pause < 1.1s
    for _ in range(5):
        assert not vad.process_chunk(_tone(2000))  # word 2
    stopped = any(vad.process_chunk(_tone(120)) for _ in range(14))
    assert stopped and vad.stop_reason == "endpoint_detected"


def test_vad_short_and_soft_and_fast_speech_and_clipping():
    # Soft speech (still above floor)
    vad_soft = VADProcessor(VADConfig(min_start_rms=200.0))
    for _ in range(6):
        vad_soft.process_chunk(_tone(80))
    for _ in range(4):
        vad_soft.process_chunk(_tone(450))
    stopped = any(vad_soft.process_chunk(_tone(80)) for _ in range(15))
    assert stopped and vad_soft.speech_started

    # Clipping detection
    vad_clip = VADProcessor(VADConfig())
    for _ in range(6):
        vad_clip.process_chunk(_tone(100))
    vad_clip.process_chunk(np.full(1600, 32700, dtype=np.int16))
    assert vad_clip.clipped is True


def test_vad_long_speech_hits_max_timeout_and_long_silence_hits_no_speech_timeout():
    vad_long = VADProcessor(VADConfig(max_record_timeout_s=2.0))
    for _ in range(6):
        vad_long.process_chunk(_tone(100))
    stopped = any(vad_long.process_chunk(_tone(2500)) for _ in range(30))
    assert stopped and vad_long.stop_reason == "max_timeout"

    vad_quiet = VADProcessor(VADConfig(no_speech_timeout_s=1.5))
    stopped_q = any(vad_quiet.process_chunk(_tone(100)) for _ in range(25))
    assert stopped_q and vad_quiet.stop_reason == "no_speech_timeout"
    assert vad_quiet.speech_started is False


def test_audio_manager_stream_cleanup_errors_and_cancellation(tmp_path):
    am = AudioManager()

    # 1. Mic unavailable
    def _missing(**kwargs):
        raise RuntimeError("No default input device")
    res_miss = am.record_utterance(str(tmp_path / "a.wav"), stream_factory=_missing)
    assert not res_miss.ok and res_miss.reason in {"mic_unavailable", "stream_error"}

    # 2. Disconnected mid-stream still closes stream cleanly
    stream_disc = FakeInputStream([_tone(100)] * 8, fail_at=7, fail_exc=RuntimeError("Device unplugged"))
    res_disc = am.record_utterance(str(tmp_path / "b.wav"), stream_factory=lambda **kw: stream_disc)
    assert not res_disc.ok and res_disc.reason == "device_disconnected"
    assert stream_disc.closed is True

    # 3. Explicit stop_event cancels immediately and cleans up stream
    ev = threading.Event()
    chunks = [_tone(100)] * 6 + [_tone(2000)] * 30
    stream_cancel = FakeInputStream(chunks, on_read=lambda idx: ev.set() if idx == 10 else None)
    res_can = am.record_utterance(str(tmp_path / "c.wav"), stop_event=ev, stream_factory=lambda **kw: stream_cancel)
    assert not res_can.ok and res_can.reason == "cancelled"
    assert stream_cancel.closed is True

    # 4. Successful capture writes WAV and allows sequential capture right after
    good_chunks = [_tone(100)] * 6 + [_tone(2500)] * 6 + [_tone(100)] * 14
    s1 = FakeInputStream(good_chunks)
    s2 = FakeInputStream(good_chunks)
    r1 = am.record_utterance(str(tmp_path / "ok1.wav"), stream_factory=lambda **kw: s1)
    r2 = am.record_utterance(str(tmp_path / "ok2.wav"), stream_factory=lambda **kw: s2)
    assert r1.ok and r1.reason == "endpoint_detected" and s1.closed
    assert r2.ok and r2.reason == "endpoint_detected" and s2.closed


def test_half_duplex_prevents_self_listening(tmp_path):
    gate = HalfDuplexGate(post_tts_guard_s=0.25)
    am = AudioManager(half_duplex=gate)
    ev = threading.Event()

    # While speaking, gate is suppressed; wait_until_clear respects cancel
    with gate.speaking():
        assert gate.is_suppressed() is True
        ev.set()
        res = am.record_utterance(str(tmp_path / "suppressed.wav"), stop_event=ev)
        assert not res.ok and res.reason == "cancelled"


def test_vad_prompt_speech_during_calibration_is_not_swallowed(tmp_path):
    """Speech starting within 200-500ms must not poison noise_floor and drop the utterance."""
    vad = VADProcessor(VADConfig())
    # Quiet 100ms chunk, then immediate speech (peaks during calibration window), then trailing quiet
    vad.process_chunk(_tone(80))
    for _ in range(5):
        vad.process_chunk(_tone(1400))
    stopped = any(vad.process_chunk(_tone(60)) for _ in range(15))
    assert vad.speech_started is True
    assert stopped and vad.stop_reason == "endpoint_detected"
    assert vad.noise_floor < 200.0
    assert vad.speech_duration_s >= 0.5


def test_audio_buffer_stereo_downmix_resampling_and_invalid_wav(tmp_path):
    from dhwani.audio_capture import _resample_int16
    from tools.voice_diagnostics import inspect_wav_file

    # Resample 48kHz -> 16kHz preserves length and amplitude
    src = np.full(4800, 1200, dtype=np.int16)
    dst = _resample_int16(src, 48000, 16000)
    assert len(dst) == 1600 and int(np.mean(dst)) == 1200

    # Stereo FakeInputStream downmixes cleanly to mono WAV with exact duration
    class StereoStream:
        def __init__(self, chunks):
            self._chunks = list(chunks)
            self._idx = 0
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n):
            if self._idx < len(self._chunks):
                c = self._chunks[self._idx]
                self._idx += 1
                return np.column_stack([c, c]), False
            return np.zeros((n, 2), dtype=np.int16), False

    am = AudioManager()
    chunks = [_tone(60)] * 6 + [_tone(1800)] * 6 + [_tone(60)] * 12
    out_wav = str(tmp_path / "stereo_to_mono.wav")
    res = am.record_utterance(out_wav, stream_factory=lambda **kw: StereoStream(chunks))
    assert res.ok and res.channels == 1 and res.sample_rate == 16000 and res.wav_bytes > 44
    valid, meta = inspect_wav_file(out_wav)
    assert valid and meta["channels"] == 1 and meta["sample_rate"] == 16000

    # Corrupt/invalid WAV detected properly
    bad_wav = tmp_path / "corrupt.wav"
    bad_wav.write_bytes(b"NOT_A_WAV_HEADER" * 10)
    bad_valid, bad_meta = inspect_wav_file(str(bad_wav))
    assert not bad_valid and "error" in bad_meta

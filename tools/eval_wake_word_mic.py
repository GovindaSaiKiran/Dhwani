"""Live Microphone Standby, Pattern A/B Acoustic Accuracy & Resource Benchmark for MEOW Wake Word."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sarvam_bridge as gb  # noqa: E402
from dhwani.audio_capture import AudioManager, VADConfig, _resample_int16  # noqa: E402
from dhwani.wake_word import LocalWakeWordSpotter, strip_wake_word_prefix  # noqa: E402


def _get_rss_mb() -> float:
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]
        h = ctypes.windll.kernel32.GetCurrentProcess()
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if ctypes.windll.kernel32.K32GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024 * 1024), 2)
    except Exception:
        pass
    return 0.0


def main():
    td = Path(tempfile.mkdtemp())
    rss_before = _get_rss_mb()
    t_load0 = time.perf_counter()
    spot = LocalWakeWordSpotter(wake_word="meow", sensitivity=0.65)
    model_load_ms = round((time.perf_counter() - t_load0) * 1000.0, 2)
    rss_after_model = _get_rss_mb()

    # 1. Live Host Microphone Standby Test (Realtek Array on Windows, 2.0s real room audio)
    mgr = AudioManager()
    stop_ev = threading.Event()
    live_fp = []
    t_stop = threading.Timer(2.0, stop_ev.set)
    t_wall0 = time.perf_counter()
    t_cpu0 = time.process_time()
    t_stop.start()
    wres = mgr.monitor_wake_word_or_command(
        spotter=spot,
        command_output_path=str(td / "live_cmd.wav"),
        stop_event=stop_ev,
        on_wake_detected=lambda ev: live_fp.append(ev),
    )
    t_stop.join()
    wall_s = max(0.01, time.perf_counter() - t_wall0)
    cpu_pct = round(((time.process_time() - t_cpu0) / wall_s) * 100.0, 2)
    rss_after_standby = _get_rss_mb()
    mic_released = not mgr._capture_lock.locked()

    # 2. Pure Real-Time Streaming Benchmark (no manual EOF flush — tests 400ms silence auto-flush!)
    stream_cases = [
        ("pos_normal", "Meow", "en-IN", 1.0, 0.0, True),
        ("pos_quiet_dist", "Meow", "en-IN", 0.30, 0.0, True),
        ("pos_noisy_120", "Meow", "en-IN", 1.0, 120.0, True),
        ("pos_telugu_accent", "Meow", "te-IN", 1.0, 0.0, True),
        ("pos_hey_meow", "Hey Meow", "en-IN", 1.0, 0.0, True),
        ("pos_pattern_b", "Meow, open WhatsApp", "en-IN", 1.0, 0.0, True),
        ("neg_now", "Now open WhatsApp", "en-IN", 1.0, 0.0, False),
        ("neg_maya", "Maya open calendar", "en-IN", 1.0, 0.0, False),
        ("neg_casual_en", "Hello how are you doing today", "en-IN", 1.0, 0.0, False),
        ("neg_youtube", "Open YouTube and search Telugu songs", "en-IN", 1.0, 0.0, False),
        ("neg_casual_te", "నేను ఈరోజు బాగున్నాను", "te-IN", 1.0, 0.0, False),
    ]
    rng = np.random.default_rng(7)
    stream_results = []
    det_latencies = []
    pos_hits = 0
    pos_total = 0
    neg_fps = 0
    neg_total = 0

    for name, text, lang, gain, noise_rms, exp in stream_cases:
        out = str(td / f"{name}.wav")
        gb.synthesize_speech_detailed(text, out, lang=lang, voice="Lakshmi")
        data, sr = sf.read(out, dtype="int16")
        if data.ndim > 1:
            data = data[:, 0]
        pcm = _resample_int16(data, sr, 16000).astype(np.float32) * gain
        pcm = np.concatenate([np.zeros(4800, dtype=np.float32), pcm, np.zeros(16000, dtype=np.float32)])
        if noise_rms > 0:
            pcm += rng.normal(0.0, noise_rms, size=len(pcm))
        pcm_i16 = np.clip(pcm, -32768, 32767).astype(np.int16)

        spot.reset()
        spot._last_trigger_mono = 0.0
        hit = None
        last_chunk_ms = 0.0
        for i in range(0, len(pcm_i16), 1600):
            t_c0 = time.perf_counter()
            ev = spot.feed_chunk(pcm_i16[i : i + 1600], cooldown_s=0.0)
            last_chunk_ms = (time.perf_counter() - t_c0) * 1000.0
            if ev and ev.detected:
                hit = ev
                det_latencies.append(round(ev.latency_ms or last_chunk_ms, 2))
                break

        got = bool(hit)
        if exp:
            pos_total += 1
            if got:
                pos_hits += 1
        else:
            neg_total += 1
            if got:
                neg_fps += 1
        stream_results.append({
            "case": name,
            "expected": exp,
            "detected": got,
            "correct": (got == exp),
            "source": hit.source if hit else None,
            "confidence": round(hit.confidence, 3) if hit else 0.0,
        })

    # 3. End-to-End Pattern B Stream Handoff + Gnani STT Verification
    p_b_wav = str(td / "pos_pattern_b.wav")
    pb_data, pb_sr = sf.read(p_b_wav, dtype="int16")
    if pb_data.ndim > 1:
        pb_data = pb_data[:, 0]
    pb_pcm = np.concatenate([
        np.zeros(4800, dtype=np.int16),
        _resample_int16(pb_data, pb_sr, 16000),
        np.zeros(16000, dtype=np.int16),
    ])

    class ReplayStream:
        def __init__(self, samples):
            self._s = samples
            self._pos = 0
            self.active = True

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.active = False

        def read(self, n):
            if self._pos >= len(self._s):
                return np.zeros((n, 1), dtype=np.int16), False
            sl = self._s[self._pos : self._pos + n]
            self._pos += n
            if len(sl) < n:
                sl = np.pad(sl, (0, n - len(sl)))
            return sl.reshape(-1, 1), False

    spot.reset()
    spot._last_trigger_mono = 0.0
    pb_cmd_wav = str(td / "pb_handoff.wav")
    pb_res = mgr.monitor_wake_word_or_command(
        spotter=spot,
        command_output_path=pb_cmd_wav,
        config=VADConfig(min_utterance_s=0.25, silence_duration_s=0.55),
        stream_factory=lambda **kw: ReplayStream(pb_pcm),
    )
    stt_pb = None
    stripped_pb = None
    if pb_res.ok and pb_res.capture and pb_res.capture.audio_path:
        stt_r = gb.transcribe_audio_detailed(pb_res.capture.audio_path, lang="en-IN")
        stt_pb = stt_r.transcript
        _, stripped_pb = strip_wake_word_prefix(stt_r.transcript or "", "meow")

    print(json.dumps({
        "live_microphone_standby": {
            "pattern": wres.pattern,
            "reason": wres.reason,
            "mic_init_ms": round(wres.mic_init_ms, 2),
            "standby_duration_s": round(wall_s, 2),
            "ambient_false_positives": len(live_fp),
            "standby_cpu_pct": cpu_pct,
            "rss_before_mb": rss_before,
            "rss_after_model_mb": rss_after_model,
            "rss_after_standby_mb": rss_after_standby,
            "model_load_ms": model_load_ms,
            "mic_released_cleanly": mic_released,
        },
        "streaming_accuracy": {
            "positives_detected": f"{pos_hits}/{pos_total}",
            "missed_wake_rate_pct": round(((pos_total - pos_hits) / max(1, pos_total)) * 100.0, 2),
            "false_positive_rate_pct": round((neg_fps / max(1, neg_total)) * 100.0, 2),
            "chunk_detection_p50_ms": round(statistics.median(det_latencies), 2) if det_latencies else 0.0,
            "cases": stream_results,
        },
        "pattern_b_handoff": {
            "ok": pb_res.ok,
            "pattern": pb_res.pattern,
            "capture_duration_s": round(pb_res.capture.duration_s, 3) if pb_res.capture else 0.0,
            "gnani_stt_transcript": stt_pb,
            "stripped_command": stripped_pb,
        },
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

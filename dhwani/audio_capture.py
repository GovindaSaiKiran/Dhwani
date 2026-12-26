"""Reliable Microphone Capture, Adaptive VAD, Endpointing, and Half-Duplex Audio Control."""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import math
import os
import queue
import threading
import time
from typing import Any, Callable
import wave

import numpy as np
import sounddevice as sd
import soundfile as sf


@dataclass
class VADConfig:
    sample_rate: int = 16000
    channels: int = 1
    chunk_duration_ms: int = 100
    warmup_ms: int = 300
    calibration_ms: int = 250
    min_start_rms: float = 80.0
    min_end_rms: float = 50.0
    start_multiplier: float = 2.0
    end_multiplier: float = 1.35
    min_speech_frames: int = 2
    min_utterance_s: float = 0.25
    silence_duration_s: float = 0.65
    no_speech_timeout_s: float = 6.0
    max_record_timeout_s: float = 12.0
    pre_roll_chunks: int = 3
    noise_ema_alpha: float = 0.08
    clipping_threshold: int = 32500

    @property
    def chunk_samples(self) -> int:
        return max(160, int(self.sample_rate * self.chunk_duration_ms / 1000.0))

    @property
    def warmup_chunks(self) -> int:
        return max(0, int(math.ceil(self.warmup_ms / self.chunk_duration_ms)))

    @property
    def calibration_chunks(self) -> int:
        return max(1, int(math.ceil(self.calibration_ms / self.chunk_duration_ms)))


@dataclass
class CaptureResult:
    ok: bool
    audio_path: str | None
    reason: str
    duration_s: float = 0.0
    speech_detected: bool = False
    noise_floor_rms: float = 0.0
    peak_rms: float = 0.0
    clipped: bool = False
    error: str | None = None
    sample_rate: int = 16000
    channels: int = 1
    frames: int = 0
    wav_bytes: int = 0
    overflow_count: int = 0
    timings_mono: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "audio_path": self.audio_path,
            "reason": self.reason,
            "duration_s": round(self.duration_s, 3),
            "speech_detected": self.speech_detected,
            "noise_floor_rms": round(self.noise_floor_rms, 1),
            "peak_rms": round(self.peak_rms, 1),
            "clipped": self.clipped,
            "error": self.error,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "frames": self.frames,
            "wav_bytes": self.wav_bytes,
            "overflow_count": self.overflow_count,
        }


def calculate_rms(samples: np.ndarray) -> float:
    """Compute RMS energy for 16-bit PCM audio samples."""
    if samples is None or len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))


class HalfDuplexGate:
    """Synchronizes TTS playback and microphone listening so Dhwani never self-triggers."""

    def __init__(self, post_tts_guard_s: float = 0.30):
        self._playback_lock = threading.Lock()
        self._speaking_event = threading.Event()
        self._last_tts_end = 0.0
        self.post_tts_guard_s = post_tts_guard_s

    def is_suppressed(self) -> bool:
        if self._speaking_event.is_set():
            return True
        return (time.monotonic() - self._last_tts_end) < self.post_tts_guard_s

    def wait_until_clear(self, stop_event: threading.Event | None = None, poll_s: float = 0.05) -> bool:
        """Wait until TTS finishes + guard window expires. Returns False if cancelled."""
        while self.is_suppressed():
            if stop_event and stop_event.is_set():
                return False
            time.sleep(poll_s)
        return True

    @contextmanager
    def speaking(self):
        with self._playback_lock:
            self._speaking_event.set()
            try:
                yield
            finally:
                self._last_tts_end = time.monotonic()
                self._speaking_event.clear()


class VADProcessor:
    """Chunk-by-chunk adaptive Voice Activity Detector and speech endpointer."""

    def __init__(self, config: VADConfig | None = None):
        self.cfg = config or VADConfig()
        self.chunk_idx = 0
        self.cal_samples: list[float] = []
        self.noise_floor = self.cfg.min_start_rms * 0.45
        self.calibrated = False

        self.pre_roll: deque[np.ndarray] = deque(maxlen=self.cfg.pre_roll_chunks)
        self.recorded_chunks: list[np.ndarray] = []

        self.consecutive_speech = 0
        self.speech_started = False
        self.speech_duration_s = 0.0
        self.trailing_silence_s = 0.0
        self.total_elapsed_s = 0.0
        self.peak_rms = 0.0
        self.speech_rms_ema = 0.0
        self._quiet_tail_s = 0.0
        self.clipped = False

        self.done = False
        self.stop_reason = ""
        self._above_end_streak = 0

    @property
    def start_threshold(self) -> float:
        return max(self.cfg.min_start_rms, self.noise_floor * self.cfg.start_multiplier + 40.0)

    @property
    def end_threshold(self) -> float:
        return max(self.cfg.min_end_rms, min(self.start_threshold * 0.8, self.noise_floor * self.cfg.end_multiplier + 20.0))

    def process_chunk(self, samples: np.ndarray, on_speech_start: Callable[[], None] | None = None) -> bool:
        """Feed one chunk of int16 mono samples. Returns True when capture should terminate."""
        if self.done:
            return True

        arr = np.asarray(samples, dtype=np.int16)
        if arr.ndim > 1 and arr.shape[1] > 1:
            arr = np.mean(arr.astype(np.float32), axis=1).astype(np.int16)
        else:
            arr = arr.reshape(-1)
        if len(arr) == 0:
            return False

        self.chunk_idx += 1
        chunk_s = len(arr) / float(self.cfg.sample_rate)
        self.total_elapsed_s += chunk_s

        rms = calculate_rms(arr)
        # Ignore initial hardware zero/near-zero stream warmup chunks (prevents zero-RMS poisoning),
        # but do not discard real speech if it already arrived during the warmup window.
        if (self.chunk_idx <= self.cfg.warmup_chunks or (not self.calibrated and not self.cal_samples)) and rms < 3.0:
            return False

        self.peak_rms = max(self.peak_rms, rms)
        if int(np.max(np.abs(arr))) >= self.cfg.clipping_threshold:
            self.clipped = True

        # Post-warmup baseline noise floor calibration (immune to prompt speech onset)
        if not self.calibrated:
            self.pre_roll.append(arr)
            if self.cal_samples:
                min_cal = min(self.cal_samples)
                if rms >= max(self.cfg.min_start_rms * 2.0, min_cal * 2.2 + 25.0):
                    # Prompt speech started right inside calibration; lock floor from quiet samples
                    self.noise_floor = float(min_cal)
                    self.calibrated = True
                else:
                    self.cal_samples.append(rms)
            else:
                if rms >= self.cfg.min_start_rms * 2.0:
                    # User was already speaking loudly on the very first non-warmup chunk
                    self.noise_floor = min(self.cfg.min_start_rms * 0.45, 50.0)
                    self.calibrated = True
                else:
                    self.cal_samples.append(rms)

            if not self.calibrated:
                if len(self.cal_samples) >= self.cfg.calibration_chunks:
                    med = float(np.median(self.cal_samples))
                    q25 = float(np.percentile(self.cal_samples, 25))
                    if max(self.cal_samples) > max(min(self.cal_samples) * 2.5, self.cfg.min_start_rms):
                        self.noise_floor = q25
                    else:
                        self.noise_floor = med
                    self.calibrated = True
                return False

        if not self.speech_started:
            self.pre_roll.append(arr)
            if rms >= self.start_threshold:
                self.consecutive_speech += 1
                if self.consecutive_speech >= self.cfg.min_speech_frames:
                    self.speech_started = True
                    self.recorded_chunks.extend(list(self.pre_roll))
                    self.speech_duration_s = len(self.recorded_chunks) * chunk_s
                    self.trailing_silence_s = 0.0
                    self.speech_rms_ema = rms
                    if on_speech_start:
                        on_speech_start()
            else:
                self.consecutive_speech = 0
                # Slowly adapt noise floor downward/upward during quiet idle periods
                a = self.cfg.noise_ema_alpha
                self.noise_floor = (1.0 - a) * self.noise_floor + a * min(rms, self.start_threshold * 0.8)

            if not self.speech_started and self.total_elapsed_s >= self.cfg.no_speech_timeout_s:
                self.done = True
                self.stop_reason = "no_speech_timeout"
                return True
            return False

        # Active speech recording state
        self.recorded_chunks.append(arr)
        self.speech_duration_s += chunk_s
        eff_end = max(
            self.end_threshold,
            min(self.start_threshold * 0.90, self.speech_rms_ema * 0.30) if self.speech_rms_ema > 0 else 0.0,
        )

        # Bluetooth HFP mics often jump from ~25 RMS during calibration to ~190 RMS after AGC settles;
        # treat sustained low-energy tail (<40% of active speech EMA) as silence too.
        tail_cap = max(eff_end, self.speech_rms_ema * 0.38) if self.speech_rms_ema >= 450.0 else eff_end
        if rms < tail_cap and self.speech_duration_s >= 0.8:
            self._quiet_tail_s += chunk_s
        else:
            self._quiet_tail_s = 0.0

        if rms < eff_end or self._quiet_tail_s >= max(0.75, self.cfg.silence_duration_s):
            self._above_end_streak = 0
            self.trailing_silence_s += chunk_s
            if (
                self.speech_duration_s >= self.cfg.min_utterance_s
                and (
                    self.trailing_silence_s >= self.cfg.silence_duration_s
                    or self._quiet_tail_s >= max(0.75, self.cfg.silence_duration_s)
                )
            ):
                self.done = True
                self.stop_reason = "endpoint_detected"
                return True
        else:
            self._above_end_streak += 1
            if rms >= self.start_threshold:
                self.speech_rms_ema = 0.85 * self.speech_rms_ema + 0.15 * rms if self.speech_rms_ema > 0 else rms
            # Require either clear speech energy or 2 consecutive chunks above eff_end
            # so a single 100ms ambient pop doesn't indefinitely reset the silence timer.
            if rms >= self.start_threshold or self._above_end_streak >= 2:
                self.trailing_silence_s = 0.0

        if self.speech_duration_s >= self.cfg.max_record_timeout_s:
            self.done = True
            self.stop_reason = "max_timeout"
            return True

        return False

    def get_audio(self) -> np.ndarray:
        if not self.recorded_chunks:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self.recorded_chunks)


def _resample_int16(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or len(samples) == 0:
        return np.asarray(samples, dtype=np.int16).reshape(-1)
    work = samples.astype(np.float32)
    # Clean anti-aliased decimation when integer ratio (e.g., 48000 -> 16000)
    if src_rate > dst_rate and src_rate % dst_rate == 0:
        factor = src_rate // dst_rate
        usable = (len(work) // factor) * factor
        if usable > 0:
            decimated = work[:usable].reshape(-1, factor).mean(axis=1)
            return np.clip(decimated, -32768, 32767).astype(np.int16)
    # Light 3-tap low-pass pre-filter before non-integer downsampling (e.g., 44100 -> 16000)
    if dst_rate < src_rate and len(work) >= 3:
        work = np.convolve(work, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")
    duration = len(work) / float(src_rate)
    dst_len = max(1, int(round(duration * dst_rate)))
    x_old = np.linspace(0.0, 1.0, len(work), endpoint=False)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
    resampled = np.interp(x_new, x_old, work)
    return np.clip(resampled, -32768, 32767).astype(np.int16)


@dataclass
class WakeCaptureResult:
    """Outcome of one local wake-word monitoring cycle (Pattern A pause vs Pattern B combined)."""

    ok: bool
    pattern: str  # "A" (wake only) | "B" (wake + immediate command) | "stopped" | "suppressed" | "error"
    wake_event: dict | None = None
    capture: CaptureResult | None = None
    reason: str = ""
    error: str | None = None
    mic_init_ms: float = 0.0
    timings_mono: dict[str, float] = field(default_factory=dict)


class AudioManager:
    """Thread-safe microphone capture & speaker playback manager."""

    def __init__(self, half_duplex: HalfDuplexGate | None = None):
        self.half_duplex = half_duplex or HalfDuplexGate()
        self._capture_lock = threading.Lock()

    def _open_input_stream(
        self,
        desired_rate: int,
        desired_channels: int,
        chunk_duration_ms: int,
        input_device: int | str | None,
        audio_q: queue.Queue,
        overflow_box: list[int],
        stream_factory=None,
    ) -> tuple[Any, int, int, CaptureResult | None]:
        """Open sounddevice (or injected) InputStream with automatic native-rate fallback."""
        use_callback = stream_factory is None
        factory = stream_factory or sd.InputStream

        def _audio_callback(indata, frames, time_info, status):
            if status and getattr(status, "input_overflow", False):
                overflow_box[0] += 1
            try:
                audio_q.put_nowait(indata.copy())
            except queue.Full:
                overflow_box[0] += 1

        def _try_open(rate: int, ch: int):
            kwargs = {
                "samplerate": rate,
                "channels": ch,
                "dtype": "int16",
                "blocksize": max(160, int(rate * chunk_duration_ms / 1000.0)),
            }
            if input_device is not None and input_device != "":
                kwargs["device"] = int(input_device) if str(input_device).isdigit() else input_device
            if use_callback:
                kwargs["callback"] = _audio_callback
            return factory(**kwargs)

        dev_arg = None
        if input_device not in (None, ""):
            dev_arg = int(input_device) if str(input_device).isdigit() else input_device

        last_exc: Exception | None = None
        try:
            stream = _try_open(desired_rate, desired_channels)
            return stream, desired_rate, desired_channels, None
        except Exception as first_exc:
            last_exc = first_exc
            if use_callback:
                try:
                    dev_info = sd.query_devices(dev_arg, "input")
                    native_rate = int(dev_info.get("default_samplerate", 44100))
                    max_in_ch = int(dev_info.get("max_input_channels", 1))
                except Exception:
                    native_rate = 44100
                    max_in_ch = 2

                fallback_attempts: list[tuple[int, int]] = []
                if (native_rate, desired_channels) != (desired_rate, desired_channels):
                    fallback_attempts.append((native_rate, desired_channels))
                if max_in_ch >= 2:
                    fallback_attempts.append((desired_rate, 2))
                    if native_rate != desired_rate:
                        fallback_attempts.append((native_rate, 2))

                for rate_try, ch_try in fallback_attempts:
                    try:
                        stream = _try_open(rate_try, ch_try)
                        return stream, rate_try, ch_try, None
                    except Exception as exc:
                        last_exc = exc

        exc = last_exc or RuntimeError("Unable to open microphone stream.")
        msg = str(exc)
        lower = msg.lower()
        reason = "mic_unavailable" if ("no default input device" in lower or "invalid device" in lower or "not found" in lower) else "stream_error"
        err_prefix = "Microphone unavailable" if reason == "mic_unavailable" else "Failed to open microphone stream"
        return None, desired_rate, desired_channels, CaptureResult(False, None, reason, error=f"{err_prefix}: {msg}")

    @staticmethod
    def list_devices() -> dict:
        """Query available audio input and output devices."""
        inputs: list[dict] = []
        outputs: list[dict] = []
        default_in = None
        default_out = None
        try:
            defs = sd.default.device
            if defs is not None:
                in_val = defs[0]
                out_val = defs[1]
                if in_val is not None and int(in_val) >= 0:
                    default_in = int(in_val)
                if out_val is not None and int(out_val) >= 0:
                    default_out = int(out_val)
        except Exception:
            pass

        try:
            devs = sd.query_devices()
            for idx, dev in enumerate(devs):
                info = {
                    "index": idx,
                    "name": dev.get("name", f"Device {idx}"),
                    "default_samplerate": int(dev.get("default_samplerate", 16000)),
                }
                if dev.get("max_input_channels", 0) > 0:
                    inputs.append({**info, "channels": int(dev["max_input_channels"]), "is_default": idx == default_in})
                if dev.get("max_output_channels", 0) > 0:
                    outputs.append({**info, "channels": int(dev["max_output_channels"]), "is_default": idx == default_out})
        except Exception as exc:
            return {"inputs": [], "outputs": [], "error": str(exc)}
        return {"inputs": inputs, "outputs": outputs, "error": None}

    def record_utterance(
        self,
        output_path: str,
        config: VADConfig | None = None,
        input_device: int | str | None = None,
        stop_event: threading.Event | None = None,
        on_speech_start: Callable[[], None] | None = None,
        on_mic_ready: Callable[[], None] | None = None,
        stream_factory=None,
    ) -> CaptureResult:
        """Capture one utterance safely with VAD endpointing, timeout, and cancellation."""
        cfg = config or VADConfig()

        # Half-duplex: wait for any active TTS playback to finish before opening mic
        if not self.half_duplex.wait_until_clear(stop_event=stop_event):
            return CaptureResult(False, None, "cancelled", error="Cancelled before microphone capture started.")

        if not self._capture_lock.acquire(blocking=False):
            return CaptureResult(False, None, "mic_busy", error="Microphone capture is already active.")

        try:
            return self._record_locked(
                output_path=output_path,
                cfg=cfg,
                input_device=input_device,
                stop_event=stop_event,
                on_speech_start=on_speech_start,
                on_mic_ready=on_mic_ready,
                stream_factory=stream_factory,
            )
        finally:
            self._capture_lock.release()

    def _finalize_wav(
        self,
        output_path: str,
        audio: np.ndarray,
        capture_rate: int,
        cfg: VADConfig,
        vad: VADProcessor,
        overflow_count: int,
        timings: dict[str, float],
    ) -> CaptureResult:
        """Trim trailing silence safely, resample to target rate, write WAV & validate header."""
        if vad.stop_reason == "endpoint_detected" and vad.trailing_silence_s > 0.25:
            trim_s = vad.trailing_silence_s - 0.25
            trim_samples = int(trim_s * capture_rate)
            min_keep = int(vad.cfg.min_utterance_s * capture_rate)
            if trim_samples > 0 and (len(audio) - trim_samples) >= min_keep:
                audio = audio[:-trim_samples]
        if capture_rate != cfg.sample_rate:
            audio = _resample_int16(audio, capture_rate, cfg.sample_rate)

        dur = len(audio) / float(cfg.sample_rate)
        if dur < cfg.min_utterance_s:
            return CaptureResult(
                False, None, "speech_too_short",
                duration_s=dur,
                speech_detected=True,
                noise_floor_rms=vad.noise_floor,
                peak_rms=vad.peak_rms,
                overflow_count=overflow_count,
                timings_mono=timings,
                error="Captured speech was too short.",
            )

        sf.write(output_path, audio, cfg.sample_rate, subtype="PCM_16")
        if not os.path.exists(output_path) or os.path.getsize(output_path) <= 44:
            return CaptureResult(
                False, None, "buffer_error",
                duration_s=dur,
                speech_detected=True,
                timings_mono=timings,
                error="Finalized WAV file was missing or empty.",
            )

        with wave.open(output_path, "rb") as wf:
            wav_ch = wf.getnchannels()
            wav_sr = wf.getframerate()
            wav_frames = wf.getnframes()
            wav_sw = wf.getsampwidth()
        if wav_ch != 1 or wav_sr != cfg.sample_rate or wav_sw != 2 or wav_frames <= 0:
            return CaptureResult(
                False, None, "buffer_error",
                duration_s=dur,
                speech_detected=True,
                timings_mono=timings,
                error=f"Malformed WAV header (ch={wav_ch}, sr={wav_sr}, width={wav_sw}, frames={wav_frames}).",
            )

        timings["audio_buffer_finalized"] = time.monotonic()
        return CaptureResult(
            True,
            output_path,
            vad.stop_reason or "endpoint_detected",
            duration_s=dur,
            speech_detected=True,
            noise_floor_rms=vad.noise_floor,
            peak_rms=vad.peak_rms,
            clipped=vad.clipped,
            sample_rate=wav_sr,
            channels=wav_ch,
            frames=wav_frames,
            wav_bytes=os.path.getsize(output_path),
            overflow_count=overflow_count,
            timings_mono=timings,
        )

    def monitor_wake_word_or_command(
        self,
        spotter: Any,
        command_output_path: str,
        config: VADConfig | None = None,
        input_device: int | str | None = None,
        stop_event: threading.Event | None = None,
        on_mic_ready: Callable[[], None] | None = None,
        on_wake_detected: Callable[[dict], None] | None = None,
        on_command_speech_start: Callable[[], None] | None = None,
        post_wake_continuation_s: float = 0.65,
        stream_factory=None,
    ) -> WakeCaptureResult:
        """Continuously monitor locally in RAM for wake word, handing off Pattern A or B seamlessly."""
        cfg = config or VADConfig(no_speech_timeout_s=8.0)
        if not self.half_duplex.wait_until_clear(stop_event=stop_event):
            return WakeCaptureResult(False, "stopped", reason="Stopped while waiting for TTS playback.")

        if not self._capture_lock.acquire(blocking=False):
            return WakeCaptureResult(False, "error", reason="mic_busy", error="Microphone is currently busy.")

        try:
            timings: dict[str, float] = {"standby_started": time.monotonic()}
            audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
            overflow_box = [0]
            use_callback = stream_factory is None
            stream, capture_rate, _, err_cap = self._open_input_stream(
                desired_rate=16000,
                desired_channels=1,
                chunk_duration_ms=cfg.chunk_duration_ms,
                input_device=input_device,
                audio_q=audio_q,
                overflow_box=overflow_box,
                stream_factory=stream_factory,
            )
            if stream is None:
                return WakeCaptureResult(
                    False,
                    "error",
                    reason=err_cap.reason if err_cap else "stream_error",
                    error=err_cap.error if err_cap else "Microphone unavailable.",
                    timings_mono=timings,
                )

            spotter.reset()
            chunk_frames_src = max(160, int(capture_rate * cfg.chunk_duration_ms / 1000.0))
            tail_chunks_needed = max(2, int(math.ceil(post_wake_continuation_s * 1000.0 / cfg.chunk_duration_ms)))
            # Keep only transient rolling 0.4s tail in RAM; zero persistent standby buffers
            standby_ring: deque[np.ndarray] = deque(maxlen=4)
            noise_floor = 45.0

            def _read_next_chunk() -> tuple[np.ndarray | None, str | None]:
                if use_callback:
                    try:
                        raw = audio_q.get(timeout=0.10)
                    except queue.Empty:
                        if not getattr(stream, "active", True):
                            return None, "Microphone stream became inactive unexpectedly."
                        return None, ""
                else:
                    try:
                        raw, overflowed = stream.read(chunk_frames_src)
                        if overflowed:
                            overflow_box[0] += 1
                    except Exception as exc:
                        return None, f"Microphone read error: {exc}"
                arr = np.asarray(raw)
                if arr.ndim > 1 and arr.shape[1] > 1:
                    flat = np.mean(arr.astype(np.float32), axis=1).astype(np.int16)
                else:
                    flat = arr.astype(np.int16).reshape(-1)
                return flat, None

            wake_ev = None
            mic_init_ms = 0.0
            with stream:
                timings["mic_initialized"] = time.monotonic()
                mic_init_ms = (timings["mic_initialized"] - timings["standby_started"]) * 1000.0
                if on_mic_ready:
                    on_mic_ready()

                # Phase 1: Local standby wake monitoring (zero cloud streaming, discards old RAM buffers)
                while True:
                    if stop_event and stop_event.is_set():
                        return WakeCaptureResult(False, "stopped", reason="stopped_by_user", mic_init_ms=mic_init_ms, timings_mono=timings)
                    if self.half_duplex.is_suppressed():
                        return WakeCaptureResult(False, "suppressed", reason="tts_suppressed", mic_init_ms=mic_init_ms, timings_mono=timings)

                    flat_src, read_err = _read_next_chunk()
                    if read_err is not None and read_err != "":
                        return WakeCaptureResult(False, "error", reason="device_disconnected", error=read_err, mic_init_ms=mic_init_ms, timings_mono=timings)
                    if flat_src is None:
                        continue

                    flat_16k = _resample_int16(flat_src, capture_rate, 16000) if capture_rate != 16000 else flat_src
                    rms = calculate_rms(flat_16k)
                    if rms < max(80.0, noise_floor * 2.0):
                        noise_floor = 0.92 * noise_floor + 0.08 * rms
                    standby_ring.append(flat_16k)

                    ev = spotter.feed_chunk(flat_16k)
                    if ev and ev.detected:
                        wake_ev = ev
                        timings["wake_detected"] = time.monotonic()
                        if on_wake_detected:
                            on_wake_detected(ev.to_dict())
                        break

                # Phase 2: Post-wake continuation window on the SAME open stream (distinguishes Pattern A vs Pattern B!)
                tail_buf: list[np.ndarray] = []
                cont_speech_frames = 0
                cont_thresh = max(cfg.min_start_rms, noise_floor * 1.9 + 35.0)
                for _ in range(tail_chunks_needed):
                    if stop_event and stop_event.is_set():
                        return WakeCaptureResult(False, "stopped", wake_event=wake_ev.to_dict(), reason="stopped_after_wake", mic_init_ms=mic_init_ms, timings_mono=timings)
                    flat_src, read_err = _read_next_chunk()
                    if read_err:
                        return WakeCaptureResult(False, "error", wake_event=wake_ev.to_dict(), reason="device_disconnected", error=read_err, mic_init_ms=mic_init_ms, timings_mono=timings)
                    if flat_src is None:
                        continue
                    flat_16k = _resample_int16(flat_src, capture_rate, 16000) if capture_rate != 16000 else flat_src
                    tail_buf.append(flat_16k)
                    if calculate_rms(flat_16k) >= cont_thresh:
                        cont_speech_frames += 1

                # Pattern A: User paused after "Meow" -> return cleanly to speak prompt + capture command
                if cont_speech_frames < 2:
                    standby_ring.clear()
                    return WakeCaptureResult(
                        True,
                        "A",
                        wake_event=wake_ev.to_dict(),
                        capture=None,
                        reason="wake_only_pause",
                        mic_init_ms=mic_init_ms,
                        timings_mono=timings,
                    )

                # Pattern B: User kept speaking immediately ("Meow, open WhatsApp") -> continue seamlessly on SAME stream!
                if on_command_speech_start:
                    on_command_speech_start()
                vad_cfg = VADConfig(
                    sample_rate=16000,
                    channels=1,
                    chunk_duration_ms=cfg.chunk_duration_ms,
                    warmup_ms=0,
                    calibration_ms=1,
                    min_start_rms=cfg.min_start_rms,
                    min_end_rms=cfg.min_end_rms,
                    start_multiplier=cfg.start_multiplier,
                    end_multiplier=cfg.end_multiplier,
                    min_speech_frames=1,
                    min_utterance_s=cfg.min_utterance_s,
                    silence_duration_s=cfg.silence_duration_s,
                    no_speech_timeout_s=cfg.no_speech_timeout_s,
                    max_record_timeout_s=cfg.max_record_timeout_s,
                )
                vad = VADProcessor(vad_cfg)
                vad.noise_floor = noise_floor
                vad.calibrated = True
                vad.speech_started = True
                # Keep pre-roll safely WITHOUT clipping word right after "Meow"
                for ch_pre in list(standby_ring)[-2:]:
                    vad.recorded_chunks.append(ch_pre)
                    vad.speech_duration_s += len(ch_pre) / 16000.0
                for ch_t in tail_buf:
                    if vad.process_chunk(ch_t):
                        break

                while not vad.done:
                    if stop_event and stop_event.is_set():
                        return WakeCaptureResult(False, "stopped", wake_event=wake_ev.to_dict(), reason="stopped_in_pattern_b", mic_init_ms=mic_init_ms, timings_mono=timings)
                    flat_src, read_err = _read_next_chunk()
                    if read_err:
                        return WakeCaptureResult(False, "error", wake_event=wake_ev.to_dict(), reason="device_disconnected", error=read_err, mic_init_ms=mic_init_ms, timings_mono=timings)
                    if flat_src is None:
                        continue
                    flat_16k = _resample_int16(flat_src, capture_rate, 16000) if capture_rate != 16000 else flat_src
                    if vad.process_chunk(flat_16k):
                        break

                timings["recording_ended"] = time.monotonic()
                cmd_audio = vad.get_audio()
                cap_res = self._finalize_wav(command_output_path, cmd_audio, 16000, vad_cfg, vad, overflow_box[0], timings)
                return WakeCaptureResult(
                    cap_res.ok,
                    "B" if cap_res.ok else "error",
                    wake_event=wake_ev.to_dict(),
                    capture=cap_res,
                    reason=cap_res.reason,
                    error=cap_res.error,
                    mic_init_ms=mic_init_ms,
                    timings_mono=timings,
                )
        finally:
            self._capture_lock.release()

    def _record_locked(
        self,
        output_path: str,
        cfg: VADConfig,
        input_device: int | str | None,
        stop_event: threading.Event | None,
        on_speech_start: Callable[[], None] | None,
        on_mic_ready: Callable[[], None] | None,
        stream_factory,
    ) -> CaptureResult:
        timings: dict[str, float] = {"capture_started": time.monotonic()}
        use_callback = stream_factory is None
        audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
        overflow_box = [0]

        stream = None
        try:
            stream, capture_rate, capture_channels, err_cap = self._open_input_stream(
                desired_rate=cfg.sample_rate,
                desired_channels=max(1, int(cfg.channels)),
                chunk_duration_ms=cfg.chunk_duration_ms,
                input_device=input_device,
                audio_q=audio_q,
                overflow_box=overflow_box,
                stream_factory=stream_factory,
            )
            if stream is None and err_cap is not None:
                err_cap.timings_mono = timings
                return err_cap

            vad_cfg = VADConfig(
                sample_rate=capture_rate,
                channels=1,
                chunk_duration_ms=cfg.chunk_duration_ms,
                warmup_ms=cfg.warmup_ms,
                calibration_ms=cfg.calibration_ms,
                min_start_rms=cfg.min_start_rms,
                min_end_rms=cfg.min_end_rms,
                start_multiplier=cfg.start_multiplier,
                end_multiplier=cfg.end_multiplier,
                min_speech_frames=cfg.min_speech_frames,
                min_utterance_s=cfg.min_utterance_s,
                silence_duration_s=cfg.silence_duration_s,
                no_speech_timeout_s=cfg.no_speech_timeout_s,
                max_record_timeout_s=cfg.max_record_timeout_s,
                pre_roll_chunks=cfg.pre_roll_chunks,
                noise_ema_alpha=cfg.noise_ema_alpha,
                clipping_threshold=cfg.clipping_threshold,
            )
            vad = VADProcessor(vad_cfg)
            chunk_frames = vad_cfg.chunk_samples

            def _speech_hook():
                timings["speech_detected"] = time.monotonic()
                if on_speech_start:
                    on_speech_start()

            with stream:
                timings["mic_initialized"] = time.monotonic()
                if on_mic_ready:
                    on_mic_ready()

                while True:
                    if stop_event and stop_event.is_set():
                        timings["recording_ended"] = time.monotonic()
                        return CaptureResult(
                            False, None, "cancelled",
                            duration_s=vad.speech_duration_s,
                            speech_detected=vad.speech_started,
                            noise_floor_rms=vad.noise_floor,
                            peak_rms=vad.peak_rms,
                            clipped=vad.clipped,
                            overflow_count=overflow_box[0],
                            timings_mono=timings,
                            error="Listening cancelled by user.",
                        )

                    # Pause capture if TTS starts speaking concurrently
                    if self.half_duplex.is_suppressed():
                        timings["recording_ended"] = time.monotonic()
                        return CaptureResult(
                            False, None, "cancelled",
                            overflow_count=overflow_box[0],
                            timings_mono=timings,
                            error="Listening suppressed during TTS playback.",
                        )

                    if use_callback:
                        try:
                            samples = audio_q.get(timeout=0.05)
                        except queue.Empty:
                            if not getattr(stream, "active", True):
                                return CaptureResult(
                                    False, None, "device_disconnected",
                                    duration_s=vad.speech_duration_s,
                                    speech_detected=vad.speech_started,
                                    noise_floor_rms=vad.noise_floor,
                                    overflow_count=overflow_box[0],
                                    timings_mono=timings,
                                    error="Microphone stream became inactive unexpectedly.",
                                )
                            continue
                    else:
                        try:
                            samples, overflowed = stream.read(chunk_frames)
                            if overflowed:
                                overflow_box[0] += 1
                        except Exception as read_exc:
                            err_str = str(read_exc)
                            reason = "device_disconnected" if "unplugged" in err_str.lower() or "disconnect" in err_str.lower() else "stream_error"
                            return CaptureResult(
                                False, None, reason,
                                duration_s=vad.speech_duration_s,
                                speech_detected=vad.speech_started,
                                noise_floor_rms=vad.noise_floor,
                                overflow_count=overflow_box[0],
                                timings_mono=timings,
                                error=f"Microphone read error: {err_str}",
                            )

                    arr = np.asarray(samples)
                    if arr.ndim > 1 and arr.shape[1] > 1:
                        flat = np.mean(arr.astype(np.float32), axis=1).astype(np.int16)
                    else:
                        flat = arr.astype(np.int16).reshape(-1)

                    if "first_audio_received" not in timings and len(flat) > 0:
                        timings["first_audio_received"] = time.monotonic()

                    if vad.process_chunk(flat, on_speech_start=_speech_hook):
                        timings["recording_ended"] = time.monotonic()
                        break

            if "recording_ended" not in timings:
                timings["recording_ended"] = time.monotonic()

            if not vad.speech_started:
                return CaptureResult(
                    False, None, vad.stop_reason or "no_speech_timeout",
                    duration_s=0.0,
                    speech_detected=False,
                    noise_floor_rms=vad.noise_floor,
                    peak_rms=vad.peak_rms,
                    overflow_count=overflow_box[0],
                    timings_mono=timings,
                    error="No speech detected before timeout.",
                )

            return self._finalize_wav(output_path, vad.get_audio(), capture_rate, cfg, vad, overflow_box[0], timings)
        except Exception as exc:
            return CaptureResult(False, None, "stream_error", error=f"Audio capture failed: {exc}", timings_mono=timings)

    def play_wav(
        self,
        audio_path: str,
        output_device: int | str | None = None,
        stop_event: threading.Event | None = None,
    ) -> tuple[bool, str | None]:
        """Play a WAV file safely under the half-duplex lock."""
        try:
            data, fs = sf.read(audio_path, dtype="float32")
        except Exception as exc:
            return False, f"Failed to decode audio file '{audio_path}': {exc}"

        if len(data) == 0:
            return False, "Audio file is empty."

        dev_arg = None
        if output_device not in (None, ""):
            dev_arg = int(output_device) if str(output_device).isdigit() else output_device

        with self.half_duplex.speaking():
            try:
                sd.play(data, fs, device=dev_arg)
                if stop_event:
                    duration = len(data) / float(fs)
                    deadline = time.monotonic() + duration + 0.5
                    while time.monotonic() < deadline:
                        if stop_event.is_set():
                            sd.stop()
                            return False, "Playback cancelled."
                        stream = sd.get_stream()
                        if stream is not None and not stream.active:
                            break
                        time.sleep(0.05)
                sd.wait()
                return True, None
            except Exception as exc:
                try:
                    sd.stop()
                except Exception:
                    pass
                return False, f"Speaker playback error: {exc}"

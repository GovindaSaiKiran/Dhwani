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
from typing import Callable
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

        if rms < self.end_threshold:
            self._above_end_streak = 0
            self.trailing_silence_s += chunk_s
            if (
                self.speech_duration_s >= self.cfg.min_utterance_s
                and self.trailing_silence_s >= self.cfg.silence_duration_s
            ):
                self.done = True
                self.stop_reason = "endpoint_detected"
                return True
        else:
            self._above_end_streak += 1
            # Require either clear speech energy or 2 consecutive chunks above end_threshold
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


class AudioManager:
    """Thread-safe microphone capture & speaker playback manager."""

    def __init__(self, half_duplex: HalfDuplexGate | None = None):
        self.half_duplex = half_duplex or HalfDuplexGate()
        self._capture_lock = threading.Lock()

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
        capture_rate = cfg.sample_rate
        capture_channels = max(1, int(cfg.channels))
        use_callback = stream_factory is None
        factory = stream_factory or sd.InputStream

        audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
        overflow_box = [0]

        def _audio_callback(indata, frames, time_info, status):
            if status and getattr(status, "input_overflow", False):
                overflow_box[0] += 1
            try:
                audio_q.put_nowait(indata.copy())
            except queue.Full:
                overflow_box[0] += 1

        def _open_stream(rate: int, ch: int):
            kwargs = {
                "samplerate": rate,
                "channels": ch,
                "dtype": "int16",
                "blocksize": max(160, int(rate * cfg.chunk_duration_ms / 1000.0)),
            }
            if input_device is not None and input_device != "":
                kwargs["device"] = int(input_device) if str(input_device).isdigit() else input_device
            if use_callback:
                kwargs["callback"] = _audio_callback
            return factory(**kwargs)

        stream = None
        try:
            # Fast path: open preferred 16kHz/mono directly without extra query_devices latency
            dev_arg = None
            if input_device not in (None, ""):
                dev_arg = int(input_device) if str(input_device).isdigit() else input_device

            last_exc: Exception | None = None
            try:
                stream = _open_stream(capture_rate, capture_channels)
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
                    if (native_rate, capture_channels) != (capture_rate, capture_channels):
                        fallback_attempts.append((native_rate, capture_channels))
                    if max_in_ch >= 2:
                        fallback_attempts.append((capture_rate, 2))
                        if native_rate != capture_rate:
                            fallback_attempts.append((native_rate, 2))

                    for rate_try, ch_try in fallback_attempts:
                        try:
                            stream = _open_stream(rate_try, ch_try)
                            capture_rate = rate_try
                            capture_channels = ch_try
                            break
                        except Exception as exc:
                            last_exc = exc
            if stream is None:
                exc = last_exc or RuntimeError("Unable to open microphone stream.")
                msg = str(exc)
                lower = msg.lower()
                if "no default input device" in lower or "invalid device" in lower or "not found" in lower:
                    return CaptureResult(False, None, "mic_unavailable", error=f"Microphone unavailable: {msg}", timings_mono=timings)
                return CaptureResult(False, None, "stream_error", error=f"Failed to open microphone stream: {msg}", timings_mono=timings)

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
                            # Re-check driver liveness & timeouts while waiting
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

            audio = vad.get_audio()
            # Keep max ~250ms trailing silence for clean word decay (avoid uploading 650ms+ dead tail to STT)
            if vad.stop_reason == "endpoint_detected" and vad.trailing_silence_s > 0.25:
                trim_s = vad.trailing_silence_s - 0.25
                trim_samples = int(trim_s * capture_rate)
                min_keep = int(vad_cfg.min_utterance_s * capture_rate)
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
                    overflow_count=overflow_box[0],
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
            wav_bytes = os.path.getsize(output_path)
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
                wav_bytes=wav_bytes,
                overflow_count=overflow_box[0],
                timings_mono=timings,
            )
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

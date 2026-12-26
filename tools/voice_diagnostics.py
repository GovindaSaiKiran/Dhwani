"""Standalone Dhwani Microphone, Audio Buffer, VAD & Gnani Diagnostic Tool.

Safe by default: never records to disk or uploads audio to Gnani unless explicitly
requested with `--save-wav` or `--stt-test`.

Examples:
    python tools/voice_diagnostics.py --list
    python tools/voice_diagnostics.py --probe --duration 2.5
    python tools/voice_diagnostics.py --meter --duration 8
    python tools/voice_diagnostics.py --vad-live --duration 10
    python tools/voice_diagnostics.py --vad-wav sample.wav
    python tools/voice_diagnostics.py --capture-wav diag.wav --vad --stt-test --lang en-IN
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import queue
import sys
import tempfile
import time
import wave

import numpy as np
import sounddevice as sd
import soundfile as sf

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dhwani.audio_capture import VADConfig, VADProcessor, calculate_rms  # noqa: E402
from sarvam_bridge import transcribe_audio_detailed  # noqa: E402

CANDIDATE_RATES = [8000, 16000, 22050, 32000, 44100, 48000]
CANDIDATE_CHANNELS = [1, 2]


@dataclass
class AudioSampleReport:
    ok: bool
    device_index: int | None
    device_name: str
    sample_rate: int
    channels: int
    duration_s: float
    chunk_count: int
    overflow_count: int
    min_chunk_rms: float
    median_chunk_rms: float
    mean_rms: float
    max_chunk_rms: float
    peak_sample: int
    peak_pct: float
    dc_offset: float
    is_silent: bool
    zero_chunks: int
    clipped_samples: int
    clipped: bool
    malformed: bool
    malformed_reason: str | None
    first_10_chunk_rms: list[float]
    wav_verified: bool | None = None
    wav_metadata: dict | None = None
    error: str | None = None


def enumerate_recording_devices() -> tuple[list[dict], int | None]:
    """Return input devices with host API name and supported rate/channel checks."""
    default_in = None
    try:
        defs = sd.default.device
        if defs is not None and defs[0] is not None and int(defs[0]) >= 0:
            default_in = int(defs[0])
    except Exception:
        default_in = None

    hostapis = []
    try:
        hostapis = list(sd.query_hostapis())
    except Exception:
        pass

    devices: list[dict] = []
    for idx, dev in enumerate(sd.query_devices()):
        max_ch = int(dev.get("max_input_channels", 0))
        if max_ch <= 0:
            continue
        ha_idx = int(dev.get("hostapi", -1))
        ha_name = hostapis[ha_idx].get("name", f"HostAPI {ha_idx}") if 0 <= ha_idx < len(hostapis) else "Unknown"
        supported_rates = []
        for rate in CANDIDATE_RATES:
            try:
                sd.check_input_settings(device=idx, channels=1, dtype="int16", samplerate=rate)
                supported_rates.append(rate)
            except Exception:
                pass
        supported_channels = []
        for ch in CANDIDATE_CHANNELS:
            if ch <= max_ch:
                try:
                    sd.check_input_settings(
                        device=idx,
                        channels=ch,
                        dtype="int16",
                        samplerate=int(dev.get("default_samplerate", 16000)),
                    )
                    supported_channels.append(ch)
                except Exception:
                    pass
        devices.append({
            "index": idx,
            "name": dev.get("name", f"Device {idx}"),
            "hostapi": ha_name,
            "max_input_channels": max_ch,
            "default_samplerate": int(dev.get("default_samplerate", 16000)),
            "supported_rates": supported_rates,
            "supported_channels": supported_channels,
            "is_default": idx == default_in,
        })
    return devices, default_in


def resolve_input_device(device_arg: str | int | None) -> tuple[int | None, dict]:
    devices, default_in = enumerate_recording_devices()
    if not devices:
        raise RuntimeError("No audio input/recording devices detected by sounddevice.")
    if device_arg is None or str(device_arg).strip() == "":
        for d in devices:
            if d["is_default"]:
                return d["index"], d
        return devices[0]["index"], devices[0]
    if str(device_arg).strip().isdigit():
        target = int(str(device_arg).strip())
        for d in devices:
            if d["index"] == target:
                return d["index"], d
    needle = str(device_arg).strip().lower()
    for d in devices:
        if needle in d["name"].lower():
            return d["index"], d
    raise RuntimeError(f"Requested input device '{device_arg}' not found.")


def inspect_wav_file(wav_path: str) -> tuple[bool, dict]:
    """Validate WAV header metadata and read back samples safely."""
    p = Path(wav_path)
    if not p.exists():
        return False, {"error": f"File does not exist: {wav_path}"}
    size_bytes = p.stat().st_size
    if size_bytes < 44:
        return False, {"error": f"File too small ({size_bytes} bytes) for valid WAV header"}

    try:
        with wave.open(str(p), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            comptype = wf.getcomptype()
        info = sf.info(str(p))
        data, sr = sf.read(str(p), dtype="int16")
        if data.ndim > 1:
            flat = data.mean(axis=1).astype(np.int16)
        else:
            flat = data.reshape(-1)
        rms = calculate_rms(flat)
        peak = int(np.max(np.abs(flat))) if len(flat) else 0
        meta = {
            "path": str(p),
            "size_bytes": size_bytes,
            "channels": nchannels,
            "sample_width_bytes": sampwidth,
            "sample_rate": framerate,
            "frames": nframes,
            "duration_s": round(nframes / float(framerate or 1), 3),
            "compression": comptype,
            "subtype": info.subtype,
            "format": info.format,
            "rms": round(rms, 2),
            "peak_int16": peak,
        }
        valid = (
            nchannels >= 1
            and sampwidth == 2
            and framerate >= 8000
            and nframes > 0
            and comptype == "NONE"
            and sr == framerate
        )
        return valid, meta
    except Exception as exc:
        return False, {"error": str(exc)}


def run_microphone_probe(
    device_arg: str | int | None = None,
    sample_rate: int = 16000,
    channels: int = 1,
    duration_s: float = 2.5,
    chunk_ms: int = 100,
    save_wav: str | None = None,
    live_meter: bool = False,
) -> AudioSampleReport:
    """Open microphone stream via non-blocking callback queue, inspect signal health, and release cleanly."""
    dev_idx, dev_info = resolve_input_device(device_arg)
    blocksize = max(160, int(sample_rate * chunk_ms / 1000.0))
    audio_q: queue.Queue[tuple[np.ndarray, bool]] = queue.Queue(maxsize=200)
    overflows = 0
    captured_chunks: list[np.ndarray] = []
    chunk_rms_list: list[float] = []
    stream_opened = False

    def _callback(indata, frames, time_info, status):
        nonlocal overflows
        if status.input_overflow:
            overflows += 1
        try:
            audio_q.put_nowait((indata.copy(), bool(status.input_overflow)))
        except queue.Full:
            overflows += 1

    t_open_start = time.perf_counter()
    stream = None
    try:
        try:
            sd.check_input_settings(device=dev_idx, channels=channels, dtype="int16", samplerate=sample_rate)
            chosen_rate = sample_rate
        except Exception:
            chosen_rate = int(dev_info.get("default_samplerate", 44100))
            blocksize = max(160, int(chosen_rate * chunk_ms / 1000.0))
            sd.check_input_settings(device=dev_idx, channels=channels, dtype="int16", samplerate=chosen_rate)

        stream = sd.InputStream(
            device=dev_idx,
            channels=channels,
            samplerate=chosen_rate,
            dtype="int16",
            blocksize=blocksize,
            callback=_callback,
        )
        stream.start()
        stream_opened = True
        open_ms = (time.perf_counter() - t_open_start) * 1000.0
        print(f"[Mic] Initialized '{dev_info['name']}' (idx={dev_idx}) @ {chosen_rate} Hz, ch={channels}, block={blocksize} in {open_ms:.1f}ms")

        deadline = time.monotonic() + duration_s
        while time.monotonic() < deadline:
            remaining = max(0.02, min(0.25, deadline - time.monotonic()))
            try:
                chunk, _ = audio_q.get(timeout=remaining)
            except queue.Empty:
                continue
            arr = np.asarray(chunk, dtype=np.int16)
            if arr.ndim > 1 and arr.shape[1] > 1:
                mono = np.mean(arr.astype(np.float32), axis=1).astype(np.int16)
            else:
                mono = arr.reshape(-1)
            captured_chunks.append(mono)
            c_rms = calculate_rms(mono)
            chunk_rms_list.append(c_rms)
            if live_meter:
                bars = min(40, int(c_rms / 120.0))
                meter = "#" * bars + "-" * (40 - bars)
                peak = int(np.max(np.abs(mono))) if len(mono) else 0
                print(f"\r[Meter] |{meter}| RMS={c_rms:7.1f} Peak={peak:5d}", end="", flush=True)
        if live_meter:
            print()
    except Exception as exc:
        return AudioSampleReport(
            ok=False,
            device_index=dev_idx,
            device_name=dev_info.get("name", "unknown"),
            sample_rate=sample_rate,
            channels=channels,
            duration_s=0.0,
            chunk_count=0,
            overflow_count=overflows,
            min_chunk_rms=0.0,
            median_chunk_rms=0.0,
            mean_rms=0.0,
            max_chunk_rms=0.0,
            peak_sample=0,
            peak_pct=0.0,
            dc_offset=0.0,
            is_silent=True,
            zero_chunks=0,
            clipped_samples=0,
            clipped=False,
            malformed=True,
            malformed_reason=str(exc),
            first_10_chunk_rms=[],
            error=str(exc),
        )
    finally:
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if stream_opened:
            # Verify stream was released by doing a quick re-open check
            try:
                with sd.InputStream(device=dev_idx, channels=channels, samplerate=chosen_rate, dtype="int16", blocksize=blocksize):
                    pass
            except Exception as rel_exc:
                print(f"[Mic] WARNING: Stream release check raised: {rel_exc}")

    if not captured_chunks:
        return AudioSampleReport(
            ok=False,
            device_index=dev_idx,
            device_name=dev_info["name"],
            sample_rate=chosen_rate,
            channels=channels,
            duration_s=0.0,
            chunk_count=0,
            overflow_count=overflows,
            min_chunk_rms=0.0,
            median_chunk_rms=0.0,
            mean_rms=0.0,
            max_chunk_rms=0.0,
            peak_sample=0,
            peak_pct=0.0,
            dc_offset=0.0,
            is_silent=True,
            zero_chunks=0,
            clipped_samples=0,
            clipped=False,
            malformed=True,
            malformed_reason="No audio chunks arrived from callback.",
            first_10_chunk_rms=[],
            error="No audio received from microphone.",
        )

    all_samples = np.concatenate(captured_chunks)
    malformed = False
    malformed_reason = None
    if all_samples.dtype != np.int16 or all_samples.ndim != 1:
        malformed = True
        malformed_reason = f"Unexpected dtype/shape: {all_samples.dtype} {all_samples.shape}"

    abs_samples = np.abs(all_samples.astype(np.int32))
    peak = int(np.max(abs_samples)) if len(abs_samples) else 0
    clipped_samples = int(np.sum(abs_samples >= 32500))
    clipped = clipped_samples > 0
    zero_chunks = sum(1 for r in chunk_rms_list if r < 1.0)
    total_rms = calculate_rms(all_samples)
    dc_offset = float(np.mean(all_samples.astype(np.float32)))
    actual_dur = len(all_samples) / float(chosen_rate)
    is_silent = peak < 15 or total_rms < 5.0 or (zero_chunks == len(chunk_rms_list))

    wav_verified = None
    wav_meta = None
    if save_wav:
        sf.write(save_wav, all_samples, chosen_rate, subtype="PCM_16")
        wav_verified, wav_meta = inspect_wav_file(save_wav)

    return AudioSampleReport(
        ok=(not malformed and not is_silent),
        device_index=dev_idx,
        device_name=dev_info["name"],
        sample_rate=chosen_rate,
        channels=channels,
        duration_s=round(actual_dur, 3),
        chunk_count=len(captured_chunks),
        overflow_count=overflows,
        min_chunk_rms=round(float(min(chunk_rms_list)), 2),
        median_chunk_rms=round(float(np.median(chunk_rms_list)), 2),
        mean_rms=round(total_rms, 2),
        max_chunk_rms=round(float(max(chunk_rms_list)), 2),
        peak_sample=peak,
        peak_pct=round((peak / 32767.0) * 100.0, 2),
        dc_offset=round(dc_offset, 2),
        is_silent=is_silent,
        zero_chunks=zero_chunks,
        clipped_samples=clipped_samples,
        clipped=clipped,
        malformed=malformed,
        malformed_reason=malformed_reason,
        first_10_chunk_rms=[round(x, 1) for x in chunk_rms_list[:10]],
        wav_verified=wav_verified,
        wav_metadata=wav_meta,
    )


def debug_vad_on_chunks(chunks: list[np.ndarray], sample_rate: int = 16000, cfg: VADConfig | None = None, verbose: bool = True) -> dict:
    """Run VADProcessor across chunks and print per-frame telemetry."""
    vad_cfg = cfg or VADConfig(sample_rate=sample_rate)
    vad = VADProcessor(vad_cfg)
    for idx, ch in enumerate(chunks, 1):
        arr = np.asarray(ch, dtype=np.int16).reshape(-1)
        rms = calculate_rms(arr)
        done = vad.process_chunk(arr)
        if not vad.calibrated:
            state = "WARMUP" if vad.chunk_idx <= vad.cfg.warmup_chunks else "CALIBRATING"
        elif vad.done:
            state = f"DONE({vad.stop_reason})"
        elif vad.speech_started:
            state = "SPEECH" if rms >= vad.end_threshold else "TRAILING_SILENCE"
        else:
            state = "LISTENING"
        if verbose:
            print(
                f"  chunk={idx:03d} rms={rms:7.1f} floor={vad.noise_floor:6.1f} "
                f"start_thr={vad.start_threshold:6.1f} end_thr={vad.end_threshold:6.1f} "
                f"speech={str(vad.speech_started):5s} rec_s={vad.speech_duration_s:4.2f}s "
                f"sil_s={vad.trailing_silence_s:4.2f}s state={state}"
            )
        if done:
            break
    audio = vad.get_audio()
    return {
        "speech_detected": vad.speech_started,
        "done": vad.done,
        "stop_reason": vad.stop_reason,
        "noise_floor_rms": round(vad.noise_floor, 2),
        "start_threshold": round(vad.start_threshold, 2),
        "end_threshold": round(vad.end_threshold, 2),
        "speech_duration_s": round(vad.speech_duration_s, 3),
        "trailing_silence_s": round(vad.trailing_silence_s, 3),
        "peak_rms": round(vad.peak_rms, 2),
        "clipped": vad.clipped,
        "audio_samples": len(audio),
        "audio_duration_s": round(len(audio) / float(sample_rate), 3),
    }


def debug_vad_wav(wav_path: str, cfg: VADConfig | None = None, verbose: bool = True) -> dict:
    valid, meta = inspect_wav_file(wav_path)
    if not valid:
        raise RuntimeError(f"Invalid WAV '{wav_path}': {meta}")
    data, sr = sf.read(wav_path, dtype="int16")
    if data.ndim > 1:
        data = np.mean(data.astype(np.float32), axis=1).astype(np.int16)
    use_cfg = cfg or VADConfig(sample_rate=sr)
    use_cfg.sample_rate = sr
    step = use_cfg.chunk_samples
    chunks = [data[i:i + step] for i in range(0, len(data), step) if len(data[i:i + step]) > 0]
    print(f"[VAD:WAV] Testing '{wav_path}' ({sr} Hz, {len(chunks)} chunks of {use_cfg.chunk_duration_ms}ms)")
    return debug_vad_on_chunks(chunks, sample_rate=sr, cfg=use_cfg, verbose=verbose)


def debug_vad_live(device_arg: str | int | None = None, duration_s: float = 10.0, save_wav: str | None = None, cfg: VADConfig | None = None) -> dict:
    """Stream live mic chunks through VADProcessor via non-blocking callback queue."""
    dev_idx, dev_info = resolve_input_device(device_arg)
    sample_rate = 16000
    try:
        sd.check_input_settings(device=dev_idx, channels=1, dtype="int16", samplerate=sample_rate)
    except Exception:
        sample_rate = int(dev_info.get("default_samplerate", 44100))

    use_cfg = cfg or VADConfig(sample_rate=sample_rate)
    use_cfg.sample_rate = sample_rate
    blocksize = use_cfg.chunk_samples
    vad = VADProcessor(use_cfg)
    audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)

    def _cb(indata, frames, time_info, status):
        try:
            audio_q.put_nowait(indata.copy())
        except queue.Full:
            pass

    print(f"[VAD:Live] Listening on '{dev_info['name']}' ({sample_rate} Hz) for up to {duration_s:.1f}s — SPEAK NOW...")
    stream = sd.InputStream(device=dev_idx, channels=1, samplerate=sample_rate, dtype="int16", blocksize=blocksize, callback=_cb)
    t_end = time.monotonic() + duration_s
    idx = 0
    try:
        stream.start()
        while time.monotonic() < t_end:
            try:
                chunk = audio_q.get(timeout=0.2)
            except queue.Empty:
                continue
            idx += 1
            arr = np.asarray(chunk, dtype=np.int16).reshape(-1)
            rms = calculate_rms(arr)
            done = vad.process_chunk(arr)
            state = "WARMUP" if vad.chunk_idx <= vad.cfg.warmup_chunks else ("CAL" if not vad.calibrated else ("DONE" if vad.done else ("SPEECH" if vad.speech_started and rms >= vad.end_threshold else ("SIL" if vad.speech_started else "IDLE"))))
            print(
                f"  t={vad.total_elapsed_s:5.2f}s rms={rms:7.1f} floor={vad.noise_floor:6.1f} "
                f"start={vad.start_threshold:6.1f} end={vad.end_threshold:6.1f} "
                f"rec={vad.speech_duration_s:4.2f}s sil={vad.trailing_silence_s:4.2f}s [{state}]"
            )
            if done:
                break
    finally:
        try:
            stream.stop()
            stream.close()
        except Exception:
            pass

    audio = vad.get_audio()
    if save_wav and len(audio) > 0:
        sf.write(save_wav, audio, sample_rate, subtype="PCM_16")
    return {
        "speech_detected": vad.speech_started,
        "stop_reason": vad.stop_reason or "wall_timeout",
        "noise_floor_rms": round(vad.noise_floor, 2),
        "start_threshold": round(vad.start_threshold, 2),
        "end_threshold": round(vad.end_threshold, 2),
        "speech_duration_s": round(vad.speech_duration_s, 3),
        "peak_rms": round(vad.peak_rms, 2),
        "audio_duration_s": round(len(audio) / float(sample_rate), 3),
    }


def run_stt_diagnostic(wav_path: str, lang: str = "en-IN") -> dict:
    """Validate WAV file locally and submit independently to Gnani Prisma v3.0 STT."""
    valid, meta = inspect_wav_file(wav_path)
    if not valid:
        return {"classification": "B_MALFORMED_AUDIO", "wav_meta": meta, "stt": None}
    if meta.get("rms", 0.0) < 5.0 or meta.get("peak_int16", 0) < 15:
        return {"classification": "A_NO_AUDIO_OR_SILENT", "wav_meta": meta, "stt": None}

    t0 = time.perf_counter()
    res = transcribe_audio_detailed(wav_path, lang=lang)
    total_ms = (time.perf_counter() - t0) * 1000.0
    if res.ok:
        cls_name = "OK_RECOGNIZED"
    elif res.status == "empty_transcript":
        cls_name = "C_VALID_AUDIO_EMPTY_TRANSCRIPT"
    else:
        cls_name = "D_STT_REQUEST_FAILED"
    return {
        "classification": cls_name,
        "wav_meta": meta,
        "wall_latency_ms": round(total_ms, 1),
        "stt": res.to_dict(),
    }


def main():
    parser = argparse.ArgumentParser(description="Dhwani Microphone, Buffer, VAD & Gnani STT Diagnostic")
    parser.add_argument("--list", action="store_true", help="Enumerate recording devices & supported configs")
    parser.add_argument("--probe", action="store_true", help="Capture short live mic test and analyze RMS/peak/clipping")
    parser.add_argument("--meter", action="store_true", help="Show live RMS/peak meter while probing mic")
    parser.add_argument("--vad-live", action="store_true", help="Run live VAD & endpoint diagnostic from mic")
    parser.add_argument("--vad-wav", type=str, help="Run VAD & endpoint diagnostic on an existing WAV file")
    parser.add_argument("--stt-wav", type=str, help="Independently test Gnani STT on an existing WAV file")
    parser.add_argument("--save-wav", type=str, help="Explicitly save captured probe/VAD sample to WAV and verify header")
    parser.add_argument("--save-temp", action="store_true", help="Explicitly save and verify a temporary WAV (deleted after check)")
    parser.add_argument("--device", type=str, default="", help="Input device index or substring")
    parser.add_argument("--rate", type=int, default=16000, help="Target sample rate (default: 16000)")
    parser.add_argument("--channels", type=int, default=1, help="Channel count (default: 1)")
    parser.add_argument("--duration", type=float, default=2.5, help="Capture duration in seconds")
    parser.add_argument("--lang", type=str, default="en-IN", help="Language code for --stt-wav")
    args = parser.parse_args()

    if not any([args.list, args.probe, args.meter, args.vad_live, args.vad_wav, args.stt_wav]):
        args.list = True
        args.probe = True

    if args.list:
        devices, default_in = enumerate_recording_devices()
        print(f"=== RECORDING DEVICES ({len(devices)} found, default_index={default_in}) ===")
        for d in devices:
            mark = "* DEFAULT" if d["is_default"] else " "
            print(
                f"  [{d['index']:2d}] {mark} | {d['name']} ({d['hostapi']}) | "
                f"max_ch={d['max_input_channels']} default_rate={d['default_samplerate']} Hz | "
                f"rates={d['supported_rates']} ch={d['supported_channels']}"
            )
        print()

    if args.probe or args.meter:
        wav_out = args.save_wav
        temp_file = None
        if not wav_out and args.save_temp:
            fd, temp_file = tempfile.mkstemp(prefix="dhwani_diag_", suffix=".wav")
            os.close(fd)
            wav_out = temp_file
        try:
            rep = run_microphone_probe(
                device_arg=args.device or None,
                sample_rate=args.rate,
                channels=args.channels,
                duration_s=args.duration,
                save_wav=wav_out,
                live_meter=args.meter,
            )
            print("=== MICROPHONE PROBE REPORT ===")
            for k, v in rep.__dict__.items():
                print(f"  {k}: {v}")
        finally:
            if temp_file and os.path.exists(temp_file):
                os.remove(temp_file)

    if args.vad_live:
        res = debug_vad_live(device_arg=args.device or None, duration_s=args.duration, save_wav=args.save_wav)
        print("=== LIVE VAD RESULT ===", res)

    if args.vad_wav:
        res = debug_vad_wav(args.vad_wav)
        print("=== WAV VAD RESULT ===", res)

    if args.stt_wav:
        res = run_stt_diagnostic(args.stt_wav, lang=args.lang)
        print("=== GNANI STT DIAGNOSTIC ===", res)


if __name__ == "__main__":
    main()

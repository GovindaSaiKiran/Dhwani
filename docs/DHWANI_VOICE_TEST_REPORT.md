# Dhwani — Voice Pipeline Verification & Latency Test Report

**Date:** 2026-12-01  
**Target Android Device:** Samsung Galaxy A36 (`RZGL52YX8DD`)  
**Host PC Hardware:** Windows, Python 3.14.7, `sounddevice 0.5.6`, Realtek(R) Audio Microphone Array (`idx=1` MME, `idx=12` WASAPI)

---

## 1. Files Created & Modified

| File | Summary of Changes |
|---|---|
| `tools/voice_diagnostics.py` *(new)* | Standalone CLI tool for device enumeration, mic signal probe (RMS/peak/DC/silence/clipping/malformed), live level meter, WAV integrity inspection, live & offline VAD debugging, and independent Gnani STT testing (privacy-safe by default). |
| `dhwani/audio_capture.py` | Fixed `sd.default.device` `_InputOutputPair` detection; switched hardware capture to PortAudio non-blocking `callback` + `queue.Queue(maxsize=256)` while retaining `.read(n)` test-mock support; added stereo fallback & downmixing; added anti-aliased decimation (`48kHz -> 16kHz`); verified WAV headers after write; fixed VAD calibration poisoning on prompt speech; tuned defaults (`min_start_rms=110.0`, `min_end_rms=70.0`, `silence_duration_s=0.85`, `pre_roll_chunks=4`); added monotonic capture timestamps. |
| `gnani_bridge.py` | Added shared `requests.Session()` (`HTTPAdapter` pooling) for persistent TLS/TCP keep-alive on Gnani STT (`prisma-v3.0`) and TTS (`timbre-v3.0`); added JSON-vs-WAV payload check in TTS. |
| `dhwani/pipeline.py` | Added monotonic stage timestamps (`timings_mono`) across language detection, normalization, intent extraction, routing, execution, and verification. |
| `dhwani/voice_session.py` | Pre-allocated `request_id` on `start_session()`; preserved `"ERROR"`/`"CANCELLED"` `ui_status` across `speak_acknowledgement()`; ordered `UNDERSTANDING -> EXECUTING -> VERIFYING` transitions properly inside `stage_update`; added 64-entry live TTS WAV cache; built 17-stage `latency_report` with automatic bottleneck identification and final `telemetry_timing` emission. |
| `web_ui.py` | `/api/listen` records click timestamp and returns `request_id`; frontend sets `activeRequestId` immediately and enforces `isStaleEvent()` guards across all voice Socket.IO events; removed double HTML5 `<audio>` playback on voice switch and routed `/api/acknowledge` playback through `HalfDuplexGate`. |
| `tests/test_voice_audio.py`, `tests/test_one_shot_toggle.py` | Added tests for prompt speech during calibration, stereo downmixing, resampling, corrupt WAV rejection, consecutive one-shot runs, latency reporting, and error UI status preservation. |

---

## 2. Live Hardware & API Test Results

### A. Microphone Initialization & Signal Probe (Real Hardware)
| Device Tested | Rate / Channels | Init Time | First 10 Chunks RMS | Ambient Floor / Peak | Overflow / Malformed / Silent | Stream Released & Reopened |
|---|---|---|---|---|---|---|
| `[1] Microphone Array (Realtek(R) Audio)` (MME, Default) | `16000 Hz`, 1ch | `149.4ms` | `[0.5, 0.5, 0.5, 8.6, 47.0, 54.9, 19.9, 21.8, 16.9, 15.6]` | `median 17.87` / `max 54.88` / peak `204` | `0` / `False` / `False` | Passed |
| `[12] Microphone Array (Realtek(R) Audio)` (WASAPI) | `48000 Hz`, 1ch | `195.4ms` | `[0.0, 0.0, 0.0, 34.4, 68.4, 23.0, 18.7, 18.1, 15.5, 12.8]` | `median 15.71` / `max 68.4` / peak `291` | `0` / `False` / `False` | Passed |
| Real Callback Silence Capture (`AudioManager.record_utterance`, `no_speech_timeout_s=1.2`) | `16000 Hz`, 1ch | `201.1ms` *(mic init)* + `113.0ms` *(first audio)* | N/A | `floor 30.25` / `peak 41.73` | `0` overflows, exited `no_speech_timeout` cleanly | Passed |

*Honesty note:* Automated runs above verified real hardware initialization, room ambient floor, hardware warmup, callback buffering, and `no_speech_timeout` in a quiet environment. Human live voice speech into the physical mic should still be spot-checked interactively via `python tools/voice_diagnostics.py --meter --duration 8` or the WebUI Voice toggle.

### B. VAD & Endpoint Detection Results
| Input | Before Fix | After Fix |
|---|---|---|
| `voice_command.wav` (`16 kHz`, 2.7s, speech starts at `0.1s`, RMS `398.05`) | **FAILED**: `noise_floor_rms=271.26`, `start_threshold=582.51`, `speech_detected=False`, `audio_samples=0` | **PASSED**: `noise_floor_rms=70.82`, `start_threshold=181.64`, `end_threshold=115.61`, `speech_detected=True`, `stop_reason=endpoint_detected`, `audio_duration_s=2.7` (`43200` samples) |
| `ack_en-IN.wav` (`"Language set to English, ready for your command."`, 3.22s with 0.3s mid-pause) | N/A | **PASSED**: `speech_detected=True`, mid-pause tolerated cleanly, captured full `51520` samples (`3.22s`) |
| `ack_hi-IN.wav` (Hindi speech with 0.3s mid-pause, 3.78s) | N/A | **PASSED**: `speech_detected=True`, mid-pause tolerated cleanly, captured full `60480` samples (`3.78s`) |

### C. Gnani STT & TTS Before vs After Optimization (Real `api.vachana.ai`)
| Operation | Before Optimization (stateless `requests.post` / uncached) | After Optimization (persistent `requests.Session` + TTS LRU cache) |
|---|---|---|
| Gnani Prisma v3.0 STT (`en-IN`, `"Turn on flashlight"` / `"Language set to English..."`) | `2757ms` – `5360ms` | **`370ms` – `392ms`** (keep-alive) |
| Gnani Prisma v3.0 STT (`te-IN`, `"వాట్సాప్ తెరువు"` / `ack_te-IN.wav`) | `2672ms` – `4567ms` | **`386ms`** (`"వాట్సాప్ తెరువు"`) / `1179ms` (`ack_te-IN.wav`) |
| Gnani Timbre v3.0 TTS (live synthesis) | `1106ms` – `3472ms` | **`449ms` – `760ms`** (keep-alive warm), `1669ms` (cold TLS) |
| Gnani Timbre v3.0 TTS (repeated phrase cache hit) | `1106ms` – `3472ms` | **`0.5ms`** (`"Executed go home."`) |

### D. Real-Device E2E Latency Breakdown (`VoiceSessionManager` -> `RZGL52YX8DD`)
*(Acoustic capture simulated from Gnani-synthesized WAVs fed chunk-by-chunk through `VADProcessor` into real `VoiceSessionManager`, live `api.vachana.ai` STT/TTS, and live `RZGL52YX8DD` ADB; `play_wav` stubbed in automated run to avoid speaker blast).*

| Stage (Monotonic Clock) | Run 1: `"Turn on flashlight"` (`en-IN`) | Run 3: `"వాట్సాప్ తెరువు"` (`te-IN`) |
|---|---|---|
| `speech_capture_ms` *(VAD utterance + 0.85s endpoint)* | `2200.0 ms` | `2100.0 ms` |
| `buffer_finalize_ms` | `2.0 ms` | `2.0 ms` |
| `stt_ms` *(Gnani Prisma v3.0)* | `369.95 ms` | `386.39 ms` |
| `language_detection_ms` | `0.11 ms` | `0.04 ms` |
| `normalization_ms` | `15.11 ms` | `0.24 ms` |
| `intent_extraction_ms` | `0.71 ms` | `1.49 ms` |
| `execution_ms` *(ADB on `RZGL52YX8DD`)* | `5541.68 ms` *(QS UI fallback)* | `647.65 ms` *(App launch)* |
| `tts_synth_only_ms` *(Gnani Timbre v3.0)* | `461.68 ms` | `766.90 ms` |
| `post_speech_to_tts_done_ms` | `6422.89 ms` | `1828.43 ms` |
| **Identified Bottleneck** | `execution_ms` (Samsung Quick Settings dump) | `tts_synth_only_ms` (cloud TTS for dynamic text) |

---

## 3. Automated Test Suite Summary

Command: `python -m pytest tests -q` (executed after all final edits)  
Result: **121 passed, 0 failed, 0 skipped in 7.25s**

- `tests/test_adb_and_routing.py`: Device discovery, unauthorized/offline handling, ADB failure truth, fast-path idempotency, Artemis routing.
- `tests/test_intent.py`: Schema validation, app registry, clarification, safety blocks, confirmation gates.
- `tests/test_language.py`: 10-language + mixed-language command normalization and intent dataset accuracy.
- `tests/test_voice_audio.py`: VAD normal speech, intra-sentence pauses, prompt speech during calibration, clipping, max/no-speech timeouts, mic unavailability, stream disconnect, stereo downmix, resampling, corrupt WAV rejection, half-duplex TTS gate.
- `tests/test_voice_pipeline.py`: `VoiceStateMachine` transitions & stale-request guard, Gnani STT/TTS status & error classification, all 11-language localized acknowledgements, E2E outcome coverage.
- `tests/test_one_shot_toggle.py`: One-shot `Voice ON -> OFF before STT -> Execution -> Speak -> IDLE`, manual stop skips STT, Voice OFF mid-STT preserves execution, STT/ADB/Artemis/TTS failure diagnostics & audio preservation, consecutive commands + latency report + error UI status preservation, WebUI rapid toggle `429` & `/api/voice/stop`.
- `tests/test_web_ui.py`: Flask health, voice endpoints, sync command pipeline, contacts & confirmation flow, Socket.IO emissions, safe stop behavior.

---

## 4. Known Limitations & Remaining Work

1. **Interactive Human Speech Mic Check**: Automated verification proved live mic initialization, warmup, noise floor, callback streaming, stream release, and silent timeout on real hardware, and verified full audio+STT+ADB+TTS on prerecorded/synthesized WAVs; live human-spoken utterances from across the room in noisy conditions were not interactively recorded in this automated session.
2. **Gnani `auto` Language Mode**: Gnani Prisma v3.0 requires an explicit `language_code` per STT request (`gnani_bridge.py`), so leaving the WebUI language pill on `auto` sends `en-IN` to STT unless the user selects their spoken Indian language pill (e.g., `te-IN`, `hi-IN`, `ta-IN`).
3. **Samsung Flashlight UI Dump Latency**: Because `SM-A366E` lacks binder service `flash_light`, `ADBService.set_flashlight()` expands Quick Settings and runs `uiautomator dump`, taking ~3.5–5.5s on the first call, making ADB UI inspection the bottleneck specifically for Samsung flashlight toggles.

# Dhwani — Voice Pipeline Failure Investigation & Root Cause Report

**Date:** 2026-12-01  
**System:** Dhwani Multilingual Android Control System (Laptop WebUI + Gnani.ai + ADB + Artemis)  
**Target Device Tested:** Samsung Galaxy A36 (`SM-A366E`, serial `RZGL52YX8DD`)  
**Host Audio Hardware:** Realtek(R) Audio (`[1] Microphone Array` MME @ 16000 Hz, `[12] Microphone Array` WASAPI @ 48000 Hz, `[3] Headphones` output)

---

## 1. Execution Ownership Trace

```text
WebUI Toggle (web_ui.py JS toggleVoice / startListening)
  └─ POST /api/listen (allocates & returns request_id, records clicked_at monotonic clock)
       └─ VoiceSessionManager.start_session() [dhwani/voice_session.py]
            └─ AudioManager.record_utterance() [dhwani/audio_capture.py]
                 ├── PortAudio non-blocking callback -> bounded queue.Queue -> consumer thread
                 ├── VADProcessor (adaptive calibration, onset detection, endpointing)
                 ├── Anti-aliased resampling & WAV write (PCM_16, 16 kHz, mono) + header verify
                 └── Releases stream & flips WebUI Voice toggle OFF (mic_state: false) BEFORE STT
            └─ Gnani Prisma v3.0 STT via persistent requests.Session [gnani_bridge.py]
            └─ DhwaniPipeline.process_command() [dhwani/pipeline.py]
                 ├── detect_language -> normalize_command -> extract_intent
                 └── FAST_PATH (ADBService) or ARTEMIS (ArtemisRunner)
            └─ Localized acknowledgement + Gnani Timbre v3.0 TTS (with LRU cache) + HalfDuplexGate playback
            └─ VoiceStateMachine -> COMPLETED / ERROR / CANCELLED -> IDLE + 17-stage latency_report
```

---

## 2. Confirmed Root Causes & Fixes Applied

| # | Area | Confirmed Root Cause | Evidence / Reproduction | Fix Implemented | File(s) |
|---|---|---|---|---|---|
| **1** | **VAD Calibration Poisoning on Prompt Speech** | `VADProcessor` blindly discarded the first 300ms (`warmup_chunks`) regardless of energy, then computed `noise_floor = np.median(cal_samples)` over the next 300ms (`calibration_chunks`). When a user spoke promptly after clicking Voice ON, speech chunks landed inside calibration. On `voice_command.wav` (`RMS=398.05`, peak `4785`), `cal_samples` became `[1091.5, 916.4, 724.7]`, setting `noise_floor = 916.4` and `start_threshold = 1872.9`, so the entire command was dropped (`speech_detected=False`). | `python tools/voice_diagnostics.py --vad-wav voice_command.wav` produced `speech_detected=False, audio_samples=0` before fix; `speech_detected=True, 2.7s, endpoint_detected` after fix. | Only ignore true near-zero hardware warmup chunks (`rms < 3.0`); detect sharp onset jumps during calibration, lock floor from quiet samples/25th percentile (or safe cap if speech started immediately), and allow soft real speech (`min_start_rms=110.0`, `min_end_rms=70.0`, `silence_duration_s=0.85`, `pre_roll_chunks=4`). | `dhwani/audio_capture.py` |
| **2** | **Default Audio Device Detection Bug** | `AudioManager.list_devices()` checked `isinstance(sd.default.device, (list, tuple))` (and `len(defs)` fails because `sounddevice._InputOutputPair` has neither tuple inheritance nor `__len__`). As a result, `is_default` was always `False` for every mic and speaker in `/api/audio/devices`. | Direct inspection printed `type: <class 'sounddevice._InputOutputPair'> val: 1 3, has len: False`, causing `default inputs: []`. | Index `sd.default.device[0]` and `defs[1]` directly inside `try/except` in both `AudioManager.list_devices()` and `tools/voice_diagnostics.py`. | `dhwani/audio_capture.py`, `tools/voice_diagnostics.py` |
| **3** | **Blocking Stream Read, Missing Stereo Downmix & Unverified WAV** | Real hardware capture used blocking `stream.read(chunk_frames)`, lacked stereo fallback / channel downmixing (`.reshape(-1)` would interleave multi-channel frames), used unfiltered `np.interp` for `48kHz -> 16kHz`, and didn't verify WAV header integrity after write. | Live hardware check on `[12] WASAPI` only supports `48000 Hz`; `[1]`/`[12]` report `max_ch=2`. | Real streams now use a lightweight non-blocking PortAudio `callback` pushing `indata.copy()` to `queue.Queue(maxsize=256)` with 50ms consumer cancel polling (preserving `.read(n)` compatibility for `stream_factory` mocks), clean `mean(axis=1)` stereo downmixing + stereo stream fallback, boxcar/3-tap anti-alias resampling, and `wave.open` post-write verification. | `dhwani/audio_capture.py` |
| **4** | **Gnani HTTP Cold Handshakes & Uncached Repeated TTS** | Every STT and TTS request used stateless `requests.post(...)`, paying cold TCP+TLS handshake cost on `api.vachana.ai`, and identical acknowledgement phrases (`not_understood`, `timed_out`, `Flashlight turned on.`, etc.) triggered fresh ~450–3470ms cloud TTS requests every time. | Measured STT cold `2672–5360ms` vs keep-alive `370–392ms`; measured TTS cold `1106–3472ms` vs live keep-alive `449–760ms` vs LRU cached `0.5ms`. | Added shared `requests.Session()` with `HTTPAdapter` pooling in `gnani_bridge.py` (`http_post=None` default keeps test mockability); validated TTS response isn't JSON before saving `.wav`; added 64-entry in-memory TTS cache in `VoiceSessionManager` for repeated deterministic phrases (`<= 180` chars) when using live `synthesize_speech_detailed`. | `gnani_bridge.py`, `dhwani/voice_session.py` |
| **5** | **UI `"ERROR"` Clobbered to `"IDLE"` After Error TTS** | On failures (`no_speech_timeout`, `empty_transcript`, ADB/Artemis errors), `_execute_single_utterance` set `_ui_status = "ERROR"`, then called `speak_acknowledgement()`, which unconditionally called `_set_ui_status("SPEAKING", ...)`, causing `_single_shot_worker` `finally:` to overwrite `"ERROR"` with `"IDLE"`. | Traced in `dhwani/voice_session.py` and verified with regression test asserting `_ui_status == "ERROR"` after spoken empty-transcript failure. | `speak_acknowledgement()` now preserves `"ERROR"` and `"CANCELLED"` `_ui_status` instead of flipping it to `"SPEAKING" -> "IDLE"`, while still updating `tts_status` (`synthesizing -> speaking -> spoken / tts_failed`). | `dhwani/voice_session.py` |
| **6** | **Stale `request_id`, Broken `"tts": "pending"` Telemetry, & Double TTS Playback** | `/api/listen` did not return `request_id`; voice Socket.IO listeners (`mic_state`, `voice_lifecycle`, `tts_status`, `vad_capture`, `stt_result`, `tx_complete`) lacked stale `request_id` guards; `telemetry_timing` stayed stuck on `"tts": "pending"`; and `/api/acknowledge` played audio simultaneously on host speakers and HTML5 `<audio>`. | Code trace across `web_ui.py` and `dhwani/voice_session.py`. | Returned `request_id` synchronously from `/api/listen`; added `isStaleEvent()` guards in `web_ui.py`; tracked 17 monotonic timestamps and emitted finalized `tts` + `total` + `latency_report` after TTS completes; routed `/api/acknowledge` playback solely through `voice_session.audio.play_wav` under `HalfDuplexGate`. | `web_ui.py`, `dhwani/voice_session.py`, `dhwani/pipeline.py` |

---

## 3. Standalone Diagnostic & Reproduction Commands

Create/inspect diagnostics safely (zero disk saves or uploads unless explicitly requested):

```bash
# 1. Enumerate recording devices, host APIs, sample rates & channels
python tools/voice_diagnostics.py --list

# 2. Probe default mic signal (RMS, peak, silence, clipping, warmup chunks, WAV check)
python tools/voice_diagnostics.py --probe --save-temp --duration 2.5

# 3. Visual live RMS/peak meter while speaking into the mic
python tools/voice_diagnostics.py --meter --duration 8

# 4. Live VAD & endpoint detection trace while speaking (optionally save WAV for STT test)
python tools/voice_diagnostics.py --vad-live --duration 10 --save-wav scratch_test.wav

# 5. Debug VAD offline on any prerecorded WAV
python tools/voice_diagnostics.py --vad-wav voice_command.wav

# 6. Test Gnani Prisma v3.0 STT independently on a recorded WAV
python tools/voice_diagnostics.py --stt-wav ack_en-IN.wav --lang en-IN
```

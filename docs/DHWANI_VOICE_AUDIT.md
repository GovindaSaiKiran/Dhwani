# Dhwani — Voice Pipeline Audit (Checkpoint 1 & 2)

**Date:** 2026-12-01  
**Inspected Modules:** `gnani_bridge.py`, `voice_commander.py`, `web_ui.py`, `dhwani/pipeline.py`, live audio hardware (`sounddevice 0.5.6`), and live Gnani.ai APIs (`api.vachana.ai`).

---

## 1. Current Voice Execution Trace

```text
WebUI (/api/listen) ──> subprocess(voice_commander.py)
                            ├── record_audio() [sounddevice / pyaudio]
                            ├── Gnani Prisma v3.0 STT (gnani_bridge.transcribe_audio)
                            ├── Legacy voice_commander normalizer + regexes (BYPASSES dhwani/pipeline.py!)
                            ├── Legacy ADB / Artemis fallback
                            └── Gnani Timbre v3.0 TTS (gnani_bridge.synthesize_and_play)
```

---

## 2. Diagnosed Problems, Root Causes & Corrections

| Area | Symptom / Failure | Verified Root Cause | Affected Module(s) | Proposed Fix |
|---|---|---|---|---|
| **Mic Warmup & Calibration** | System fails to detect speech start or stays stuck recording until `max_timeout` (10s). | Hardware test on this laptop (`sd.InputStream` at `16000 Hz`, 100ms chunks) measured RMS `[0.5, 0.5, 0.5, 39.8, 182.6]`. The first 300ms are near-zero stream warmup! `record_audio()` calibrated `baseline_rms` from only the first 200ms (`0.5`), setting `speech_end_threshold = 160.0` while actual room ambient noise after warmup was `182.6` — so `rms < speech_end_threshold` was **never satisfied**, keeping the mic stuck until `max_timeout`. | `voice_commander.py` (`record_audio`) | Discard initial stream warmup chunks (~300ms), calibrate noise floor over stable post-warmup frames, use an adaptive EMA noise-floor + hysteresis + hangover counter, and expose configurable `VADConfig`. |
| **End-of-Speech & Hangover** | Recording does not stop reliably after speech, or cuts off mid-sentence, or sends empty/noise clips to STT. | `silence_start_time = None` resets on any single 100ms noise spike above `1.15 * baseline_rms`; `require_speech=False` in single-shot mode writes `max_timeout` seconds of silence/noise and submits it to STT anyway. | `voice_commander.py` (`record_audio`) | Separate speech-start confirmation (`min_speech_frames`), continuous silence endpointing with spike tolerance, `no_speech_timeout`, `max_record_timeout`, and never submit empty/no-speech buffers to STT. |
| **Cancellation & Stream Cleanup** | Stop/Cancel requires `taskkill` on `voice_commander.py`; no graceful stream abort or state reset. | `record_audio()` has no `stop_event` / `cancel_event` check inside its loop; `HAS_PYAUDIO=False` falls back to `sounddevice`, and exceptions in stream setup aren't classified (missing mic, unplugged mic, stream error). | `voice_commander.py`, `web_ui.py` | Build `dhwani/audio_capture.py` with context-managed stream lifecycle, explicit device selection, `stop_event` polling every chunk, and clean `try/finally` resource release. |
| **Self-Listening (TTS Loop)** | Dhwani hears its own TTS confirmation and treats it as user speech. | `run_continuous_loop()` spawns `dispatch_task_async()` in a background thread that calls `gnani_synth_play(..., play_audio=True)` while the main loop immediately re-enters `record_audio()`. | `voice_commander.py` (`run_continuous_loop`, `dispatch_task_async`), `gnani_bridge.py` | Enforce a synchronized half-duplex `AudioPlaybackCoordinator`: suppress/mute mic capture while TTS is playing + add short post-TTS guard window (250ms), and serialize speaker playback with a lock. |
| **Voice State Machine** | UI and backend get stuck in `Listening` / `Processing` / `Running`. | Frontend relies on scattered booleans (`isTransmitting`, `isAlwaysListening`) and backend relies on `execution_lock` + stdout regex scraping (`run_voice_commander_streaming`). | `web_ui.py` | Implement centralized `VoiceStateMachine` (`dhwani/voice_state.py`) with `request_id` correlation, strict valid transitions, and guaranteed timeout/recovery back to `IDLE`. |
| **Gnani STT & TTS Contract** | Missing 4 languages (`ml-IN`, `bn-IN`, `gu-IN`, `pa-IN`); silent `""` returns mask API errors vs empty speech; un-locked speaker playback. | Live probe against `api.vachana.ai` confirmed **all 10 target languages** return HTTP 200 on both TTS (`timbre-v3.0`) and STT (`prisma-v3.0`), yet `PAN_INDIAN_LANGUAGES` only listed 7! `transcribe_audio()` and `synthesize_speech()` return `""` on errors, timeouts, empty transcripts, and missing keys alike. | `gnani_bridge.py` | Add all 10 languages (+ `or-IN`) to `PAN_INDIAN_LANGUAGES`; return structured `STTResult` and `TTSResult` (preserving backward-compatible string wrappers) distinguishing `recognized`, `empty`, `network_error`, `timeout`, `http_error`, `unconfigured`, and playback errors. |
| **Split Voice vs Text Pipeline** | Voice commands bypass the upgraded 10-language `DhwaniPipeline`, intent schema, confirmation gates, and diagnostics panel. | `/api/listen` in `web_ui.py` still spawns `voice_commander.py` subprocess instead of routing transcribed text into `DhwaniPipeline`. | `web_ui.py`, `voice_commander.py` | Route voice transcripts directly into `DhwaniPipeline.process_command()`, sharing one unified language/intent/routing/ADB/Artemis core across voice and text. |
| **Multilingual Acknowledgements & Progress** | Insufficient spoken feedback; wrong language responses; silent multi-step Artemis runs; false or missing failure explanations. | `voice_commander.py` only had a few hardcoded English/partial strings and no progress announcements during Artemis tasks or distinct outcomes (`NOT_UNDERSTOOD`, `UNSUPPORTED`, `REJECTED`, `CANCELLED`, `FAILED`, `TIMED_OUT`, `DEVICE_UNAVAILABLE`, `PARTIAL`). | `voice_commander.py`, `dhwani/pipeline.py` | Create centralized `dhwani/acknowledgements.py` covering all lifecycle stages & outcomes across all 10 target languages (+ Odia), integrated with `VoiceSessionManager` and `ArtemisRunner` progress events. |

---

## 3. Baseline Hardware & API Verification Evidence
- **Audio Hardware (`sounddevice 0.5.6`)**: Default input `[1] Microphone Array (Realtek(R) Audio)`, default output `[3] Headphones (Realtek(R) Audio)`, `pyaudio` not installed (`HAS_PYAUDIO=False`).
- **Gnani Live API (`api.vachana.ai`)**: Verified HTTP 200 on both TTS (`timbre-v3.0`) and STT (`prisma-v3.0`) for `en-IN`, `te-IN`, `hi-IN`, `ta-IN`, `kn-IN`, `ml-IN`, `bn-IN`, `mr-IN`, `gu-IN`, `pa-IN`.

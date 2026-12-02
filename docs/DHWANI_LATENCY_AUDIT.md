# Dhwani — End-to-End Voice Latency Audit

**Date:** 2026-12-01  
**Target Hardware:** Samsung Galaxy A36 (`SM-A366E`, serial `RZGL52YX8DD`)  
**Cloud Provider:** Gnani.ai (`api.vachana.ai` — Prisma v3.0 STT, Timbre v3.0 TTS)

---

## 1. 19-Stage Monotonic Instrumentation

Every voice request allocates a unique `request_id` (`vreq-...`) and records `time.monotonic()` across all 19 lifecycle points in `dhwani/audio_capture.py`, `dhwani/pipeline.py`, `dhwani/voice_session.py`, and `web_ui.py`:

1. `voice_button_clicked` (`/api/listen` arrival)
2. `mic_initialized` (PortAudio stream active)
3. `first_audio_received` (first non-empty PCM chunk)
4. `speech_detected` (VAD onset confirmed)
5. `recording_ended` (endpoint/timeout/manual stop)
6. `audio_buffer_finalized` (resampled & WAV header verified)
7. `stt_started`
8. `stt_completed` (STT response received)
9. `language_detection_completed`
10. `normalization_completed`
11. `intent_extraction_completed`
12. `entity_extraction_completed`
13. `intent_validation_completed`
14. `routing_completed`
15. `execution_started`
16. `android_action_completed`
17. `verification_completed`
18. `tts_started` -> `tts_audio_received`
19. `tts_playback_completed`

---

## 2. Real Bottlenecks Found via Profiling (Not Guessed)

| Bottleneck | Measured Impact (Baseline) | Measured Impact (Optimized) | Root Cause & Fix |
|---|---|---|---|
| **Misrouted Simple Native Commands Hitting Artemis** | `15,000 – 40,000+ ms` (LLM agent subprocess) | **`0.17 ms` NLP + `~0.14–1.09 s` ADB** (`0` LLM calls) | Colloquial/polite phrasings (`Open WhatsApp please`, `Turn flashlight on`, `होम पर जाओ`, `వాట్సాప్ ఓపెన్ చేయగలవా`) failed rigid checks and fell through to `COMPLEX_TASK -> ARTEMIS`. Fixed in `language.py` + `intent.py`. |
| **Gnani Cold HTTP Connections** | `2,672 – 5,360 ms` STT / `1,106 – 3,472 ms` TTS | **`370 – 787 ms` P50 STT / `449 – 1,819 ms` TTS** | Stateless `requests.post()` paid a new TCP+TLS handshake on every STT and TTS call. Replaced with pooled `requests.Session()` (`_get_http_session()`). |
| **Repeated Uncached TTS Acknowledgments** | `1,106 – 3,472 ms` per fixed response | **`0.5 ms`** on repeat phrases (`"Executed go home."`) | Every identical completion/error/timeout phrase called cloud TTS. Added 64-entry in-memory WAV LRU cache in `VoiceSessionManager` and stripped raw package IDs (`(com.whatsapp)`) from spoken text. |
| **VAD Calibration & Silence Tail** | Missed prompt speech (`voice_command.wav` dropped 100%) + `1.1 s` tail | Captures prompt speech + **`0.85 s`** endpoint tail | Calibration swallowed prompt speech and set `start_threshold=1872.9`. Fixed warmup/calibration + tuned `min_start_rms=110.0`. |
| **Multi-Call ADB Subprocesses** | Volume `803.5ms` (3 calls), Device Status `246.2ms` (2 calls), WhatsApp `1283.6ms` (2 calls) | Volume `628.0ms` (1 call), Device Status `141.2ms` (1 call), WhatsApp `667–1096ms` | Consolidated `adjust_volume` (`input keyevent 24 24 24`), combined `get_device_status` (`getprop; dumpsys battery`), and added per-serial `_pkg_cache`. |
| **Samsung Flashlight Quick Settings UI Dump** | `6,021.5 ms` ON / FAILED (`3,925 ms`) OFF | `5,985 – 7,055 ms` ON / `3,380 – 8,633 ms` OFF (**100% reliable**, verified) | Samsung `SM-A366E` lacks binder service `flash_light`; `uiautomator dump` takes ~3.5s per panel inspection. When cached XY runs cleanly without back-to-back shade collapse contention, single-shell `expand-settings && sleep 1.0 && tap && collapse` was verified in `task-759`, while back-to-back calls still safely fall back to full XML inspection if needed. |

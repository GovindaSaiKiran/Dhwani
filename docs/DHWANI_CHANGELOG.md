# Dhwani — Changelog

### Added (Voice Pipeline Recovery)
- `dhwani/audio_capture.py`: `VADConfig`, post-warmup `VADProcessor` (300ms warmup discard, median noise-floor calibration, pre-roll buffer, hangover endpointing), `HalfDuplexGate`, and thread-safe `AudioManager`.
- `dhwani/voice_state.py`: Centralized `VoiceStateMachine` with 22 lifecycle/terminal states, valid transition enforcement, stale `request_id` isolation, and `IDLE` recovery.
- `dhwani/acknowledgements.py`: Localized 17-stage acknowledgement templates for all 10 target languages (+ Odia) and `resolve_session_language()`.
- `dhwani/voice_session.py`: `VoiceSessionManager` unifying microphone capture, Gnani STT/TTS, half-duplex playback, wake-word gating, step-by-step progress speech, and `DhwaniPipeline`.
- `tests/test_voice_audio.py`, `tests/test_voice_pipeline.py`: 21 new voice/audio/STT/TTS/E2E tests (113 total passing).
- `docs/DHWANI_VOICE_AUDIT.md`, `docs/DHWANI_VOICE_LANGUAGE_SUPPORT.md`, `docs/DHWANI_VOICE_TEST_REPORT.md`.

### Changed (Voice Pipeline Recovery)
- `gnani_bridge.py`: Added `ml-IN`, `bn-IN`, `gu-IN`, `pa-IN` to `PAN_INDIAN_LANGUAGES`; added structured `STTResult`/`TTSResult` (`transcribe_audio_detailed`, `synthesize_speech_detailed`) and playback locking.
- `dhwani/adb_service.py`: Fixed `am start` top-most task warning (`"delivered to currently running"`) so already-open apps report success instead of false error.
- `dhwani/artemis_runner.py` & `dhwani/pipeline.py`: Added structured `on_progress` milestones, `partial` completion detection, `device_unavailable`, `timed_out`, and `rejected` outcomes.
- `web_ui.py` & `voice_commander.py`: Migrated `/api/listen` from subprocess scraping to `VoiceSessionManager`, added `/api/audio/devices` and `/api/voice/status`, added mic/speaker/voice-toggle controls and live `voice_state` / `tts_status` badges, and updated `voice_commander.py` `record_audio()` to use shared `AudioManager`.

## 2026-12-01 — Phase 1 Stabilization & Multilingual Command Intelligence

### Added
- `dhwani/__init__.py`, `dhwani/config.py`: Centralized paths, `.env` loading, `APP_REGISTRY`, sensitive intent policy, and diagnostic secret redaction (`sanitize_diagnostic_text`).
- `dhwani/adb_service.py`: Safe subprocess ADB service, multi-state device discovery (`device`, `unauthorized`, `offline`), explicit multi-device conflict detection, and verified fast-path ADB actions.
- `dhwani/language.py`: 10-language + Odia + Hinglish/Tenglish/Tanglish `detect_language()` and safe `normalize_command()`.
- `dhwani/intent.py`: Validated `CommandIntent` schema, `APP_REGISTRY` resolution, `CLARIFY` / `UNSUPPORTED` handling, and sensitive-action confirmation flagging.
- `dhwani/memory.py`: Thread-safe `MemoryStore` (local `user_memory.json` lookup without blocking on ADB) and `PendingActionStore`.
- `dhwani/artemis_runner.py`: Isolated `ArtemisRunner` invoking `artemis/.venv/Scripts/python.exe -m artemis run ... --standalone` with targeted PID-tree cancellation.
- `dhwani/pipeline.py`: Unified `DhwaniPipeline` with `request_id` correlation, idempotency cache, stage-by-stage timing, and confirmation workflow.
- `tests/test_language.py`, `tests/test_intent.py`, `tests/test_adb_and_routing.py`, `tests/test_web_ui.py`: 92 automated `pytest` tests.
- Documentation: `docs/DHWANI_ARCHITECTURE_AUDIT.md`, `docs/DHWANI_IMPLEMENTATION_PLAN.md`, `docs/DHWANI_LANGUAGE_SUPPORT.md`, `docs/DHWANI_COMMAND_SCHEMA.md`, `docs/DHWANI_TEST_REPORT.md`.

### Changed
- `web_ui.py`:
  - Wired text command routes (`/api/command`, `/api/simulate`, `/api/confirm`, `/api/health`) to `DhwaniPipeline`.
  - Fixed `/api/stop` to cancel only active Dhwani/Artemis tasks (removed global `Stop-Process` on all `python` processes).
  - Updated `/api/devices`, `/api/device/set`, and `/api/contacts/sync` to report true ADB states and errors.
  - Added `request_id` correlation, HTTP error handling, duplicate-submit protection, execution state badge, 10-language selector pills, device status alert banner, and Stage-by-Stage Execution Trace & Diagnostics table.
- `gnani_bridge.py` & `artemis/gnani_bridge.py`: Removed hardcoded fallback `GNANI_API_KEY` and `GNANI_KEY_ID` literals; added graceful missing-key guards.

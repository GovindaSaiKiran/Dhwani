# Dhwani — Implementation Plan (Phase 1 Stabilization & Multilingual Intelligence)

## Guiding Constraints
- Focus strictly on **text-based multilingual control through the laptop WebUI**:
  `Laptop WebUI → Text Input → Language Processing → Intent Routing → Fast Path / Artemis → ADB → Android Device → Execution Result → WebUI`.
- Preserve existing working functionality (`gnani_bridge.py`, `voice_commander.py` CLI, `artemis/` framework).
- No Android-native migration, no new voice/mic/wake-word features, no hardcoded credentials.
- Strict phase gates: inspect → baseline → implement → verify → advance.

---

## Modular Architecture Inside Existing Application

Without splitting into microservices or breaking existing imports, introduce clean, testable modules under a `dhwani/` package (imported by `web_ui.py` and optionally reusable by `voice_commander.py`):

1. `dhwani/config.py` — Safe `.env` loading, paths, `APP_REGISTRY`, execution timeouts, sensitive intent policy.
2. `dhwani/adb_service.py` — Safe subprocess ADB wrapper (no shell injection), device discovery (`device`, `unauthorized`, `offline`), explicit multi-device handling, package verification, deterministic device actions with strict return-code/stderr checking.
3. `dhwani/language.py` — Separate **Language Detector** (10 target languages + Hinglish/Tenglish/Tanglish + mixed/uncertain) and **Text Normalizer** (Unicode NFC, spelling/transliteration variants, SOV→SVO, safe entity preservation, non-destructive original text retention).
4. `dhwani/intent.py` — Centralized `IntentRequest` / `CommandIntent` schema, validation, entity resolution against `APP_REGISTRY` & contacts, ambiguity/clarification detection, and safety classification (`requires_confirmation`).
5. `dhwani/router.py` — Deterministic Fast-Path vs Artemis routing, confirmation state manager (`PendingActionStore`), duplicate-request idempotency guard, and stage-by-stage trace builder.
6. `dhwani/artemis_runner.py` — Controlled integration with existing `artemis/` CLI (`artemis/.venv/Scripts/python.exe -m artemis run ... --standalone`), task validation, cancellation support, and accurate status/error capture.
7. `dhwani/pipeline.py` — Unified command orchestrator emitting structured stage events for the WebUI and returning full diagnostic traces.

---

## Phased Roadmap

### Phase 0 — Repository Audit & Architecture Mapping (Completed)
- Inspect codebase, entry points, dependencies, ADB, Artemis, and tests.
- Produce `docs/DHWANI_ARCHITECTURE_AUDIT.md` and `docs/DHWANI_IMPLEMENTATION_PLAN.md`.

### Baseline Check (Pre-Implementation)
- Verify Python environments, Flask startup, `adb devices`, and existing tests; record baseline failures.

### Phase 1 — WebUI, Backend & ADB Device Stabilization
- Fix `api_stop()` so it never kills unrelated Python processes.
- Remove hardcoded credential defaults in `gnani_bridge.py` (read cleanly from env).
- Fix frontend HTTP error handling (`400`, `429`, `500`), duplicate submission protection, and non-destructive input handling.
- Add `request_id` correlation across HTTP and Socket.IO events.
- Implement reliable ADB device discovery (`device`, `unauthorized`, `offline`), explicit multi-device handling (no silent selection), and readiness validation before execution.
- Add clear UI states (`Idle`, `Processing`, `Executing`, `Completed`, `Failed`, `Cancelled`, `Waiting for Confirmation`).
- Decouple laptop text command path from mandatory TTS network calls so text commands are fast and deterministic.

### Phase 2 — Unified Multilingual Language Pipeline
- Support all 10 target languages: Telugu (`te`), Hindi (`hi`), Tamil (`ta`), Kannada (`kn`), Malayalam (`ml`), Bengali (`bn`), Marathi (`mr`), Gujarati (`gu`), Punjabi (`pa`), English (`en`), plus mixed inputs (`Hinglish`, `Tenglish`, `Tanglish`).
- Implement dedicated `detect_language()` returning primary language, detected scripts, mixed flag, and confidence.
- Implement `normalize_command()` handling Unicode normalization, native verbs, transliterations, colloquialisms, SOV-to-SVO inversion, and entity preservation without unsafe over-normalization.
- Document in `docs/DHWANI_LANGUAGE_SUPPORT.md`.

### Phase 3 — Common Intent Schema & Extraction
- Implement validated structured `Intent` schema (`request_id`, `original_text`, `detected_language`, `normalized_text`, `intent`, `entities`, `confidence`, `execution_route`).
- Support deterministic intents backed by real ADB implementations: `OPEN_APP`, `CLOSE_APP`, `GO_HOME`, `GO_BACK`, `OPEN_SETTINGS`, `TAKE_SCREENSHOT`, `TURN_ON_FLASHLIGHT`, `TURN_OFF_FLASHLIGHT`, `INCREASE_VOLUME`, `DECREASE_VOLUME`, `SET_VOLUME`, `GET_DEVICE_STATUS`, `CALL_CONTACT`, `SEND_WHATSAPP`, `SEARCH_YOUTUBE`, `SEARCH_AMAZON`, `SEARCH_FLIPKART`, `SEARCH_PLAY_STORE`, `TYPE_TEXT`, plus explicit `CLARIFY` and `COMPLEX_TASK`.
- Document in `docs/DHWANI_COMMAND_SCHEMA.md`.

### Phase 4 — Reliable Deterministic Fast Path
- Centralize `APP_REGISTRY` and verify installed packages on the target device where possible.
- Ensure every ADB action inspects `returncode`, `stdout`, and `stderr` and reports accurate success/failure (never false success).

### Phase 5 — Artemis Integration & Intelligent Routing
- Route only validated complex/multi-step tasks to `artemis/` via `dhwani/artemis_runner.py`.
- Require explicit user confirmation for sensitive actions (sending messages, placing calls, payments, deleting content, sensitive settings) before execution or Artemis dispatch.
- Prevent duplicate execution on retries using `request_id` / recent idempotency tracking.

### Phase 6 — WebUI Diagnostics & Execution Transparency
- Add a structured Execution Trace & Diagnostics panel in `web_ui.py` showing `request_id`, original command, detected language, normalized text, intent, entities, route, per-stage durations, final status, and sanitized errors (never exposing keys/tokens or raw stack traces in normal mode).

### Phase 7 — Comprehensive Testing & Documentation
- Build `tests/` with `pytest`:
  - Backend Flask & Socket.IO tests
  - Multilingual dataset tests (all 10 languages + Hinglish/Tenglish/Tanglish + edge cases)
  - Intent validation & ambiguity/safety tests
  - Fast-path vs Artemis routing & retry idempotency tests
  - Mocked E2E pipeline tests
  - Safe read-only / non-sensitive real-device ADB verification on selected test device
- Produce `docs/DHWANI_TEST_REPORT.md` and `docs/DHWANI_CHANGELOG.md`.

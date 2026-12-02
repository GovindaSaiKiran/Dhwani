# Dhwani — Multitask Orchestration & Latency Regression Test Report

**Date:** 2026-12-01  
**Test Runner:** `python -m pytest tests -q`

---

## 1. Automated Test Suite Summary

- **Total Tests Passed:** `148 passed, 0 failed` (`13.12s`, `task-1169`)
- **Modules Validated:**
  - `tests/test_intent.py` (multilingual intent extraction, safety confirmation gates, routing)
  - `tests/test_language_and_nlp.py` (PAN-Indian language detection & normalization)
  - `tests/test_adb_and_routing.py` (device readiness, fast-path verification, idempotency, Artemis routing)
  - `tests/test_one_shot_toggle.py` (one-shot mic capture lifecycle & cancellation)
  - `tests/test_voice_pipeline.py` (VoiceStateMachine, Gnani STT/TTS mocking, partial outcome, WebUI endpoints)
  - `tests/test_web_ui.py` (Flask & Socket.IO routes, confirmation endpoint)
  - `tests/test_multitask.py` (**New Phase 6–10 Regression Suite — 8 comprehensive test functions**)

---

## 2. Multitask Failure, Recovery & Contract Coverage (`tests/test_multitask.py`)

| Test Case | Verified Behavior | Result |
|---|---|---|
| `test_multitask_clause_splitting_preserves_quotes_and_classifies_routes` | Quoted WhatsApp text (`"hi and bye"`) preserved intact; deterministic multi-step classified `MULTI_FAST_PATH`; hybrid classified `HYBRID_ADB_ARTEMIS`. | PASSED |
| `test_deterministic_multitask_skips_artemis_completely` | 3-step command (`"Open settings, go back, and go home"`) executes via `ADBService` with 0 Artemis calls, `<2000ms` total, emits `task_plan_update(COMPLETED)`. | PASSED |
| `test_partial_completion_and_step_failure_honesty` | Middle step failure marks Step 1 `COMPLETED`, Step 2 `FAILED`, Step 3 `SKIPPED`, overall `status="partial"` & `task_plan.state="PARTIAL_COMPLETION"`. | PASSED |
| `test_transient_adb_retry_idempotent_vs_non_idempotent` | Transient ADB timeout on safe `OPEN_SETTINGS` retries once (`retries == 1`) and recovers cleanly. | PASSED |
| `test_cancellation_mid_multitask_and_idempotency` | Cancel mid-execution stops subsequent steps (`CANCELLED`), preserves completed steps, and duplicate `request_id` replays cached result without re-executing. | PASSED |
| `test_emit_failure_and_tts_failure_preserve_verified_execution` | WebUI `emit_event` exceptions do not fail device execution; `command_result` emits **before** slow `play_wav` (<300ms); Gnani TTS failure sets `tts_status="FAILED"` and `VoiceState.TTS_FAILED` while keeping `task_plan.state="COMPLETED"`. | PASSED |
| `test_artemis_runner_bounds_post_completion_teardown_hang` | Simulated Artemis process hanging 8s after `✅ Automation '...' is success ✅` triggers early `on_task_completed` and returns cleanly in `<3.0s`. | PASSED |
| `test_webui_multitask_monitor_endpoints_and_html` | `GET /` serves `#multitaskCard`, `#mtStateBadge`, `#mtStepsBody`, `#mtTtsStatus`, `#mtVerification`, `#mtFinalOutcome`; `GET /api/multitask/status` returns 200 JSON. | PASSED |

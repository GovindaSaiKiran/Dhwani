# Dhwani Conversational Architecture Verification & Test Report

## 1. Automated Test Suite Summary
- **Command**: `python -m pytest tests -q`
- **Result**: **`160 passed in 25.72s`** (`0` failures, `0` skipped)
- **Pre-existing Regression Coverage (`154` tests)**: All existing tests in `test_intent.py`, `test_language_and_nlp.py`, `test_adb_and_routing.py`, `test_one_shot_toggle.py`, `test_voice_pipeline.py`, `test_web_ui.py`, `test_multitask.py`, and `test_universal_app_control.py` pass without regression.
- **New Conversational Suite (`6` tests in [tests/test_conversation.py](../tests/test_conversation.py))**:

| Test Case | Verified Behaviour | Result |
| :--- | :--- | :---: |
| `test_dialogue_state_isolation_expiry_stale_guard_and_privacy` | Per-`(user_id, conversation_id)` isolation, OTP/PIN redaction (`[SENSITIVE_REDACTED]`), monotonic `generation` stale-writer rejection, and `PendingTask` TTL expiry (`PendingTaskStatus.EXPIRED`) | PASS |
| `test_preference_store_requires_explicit_consent` | Rejects persistent saves when `consented=False`; persists `low_vision` + `te-IN` when `consented=True`; wipes cleanly on `clear_preferences()` | PASS |
| `test_multi_turn_slot_collection_pronoun_and_chat_isolation` | Telugu greeting (`"నమస్తే ధ్వని"`) & unrelated `"సరే"` trigger zero ADB actions; `"రాహుల్ కి వాట్సాప్ మెసేజ్ పంపాలి"` -> Telugu slot question -> `"నేను ఇంటికి వస్తున్నాను"` -> `waiting_for_confirmation` -> `"అవును"` executes WhatsApp fast path via Indic phonetic contact match; `"అతనికి కాల్ చెయ్యి"` resolves pronoun `"Rahul"` from context | PASS |
| `test_llm_backed_chat_vs_fast_path_bypass` | Confirms `ConversationalEngine.reason()` routes general chat (`"నాకు ఈరోజు కాస్త బోర్ గా అనిపిస్తోంది"`) to single LLM call, while complete fast-path command (`"open WhatsApp"`) bypasses LLM (`llm_calls == 0`) | PASS |
| `test_continuous_voice_conversation_prevents_tts_self_capture` | Confirms `VoiceSessionManager.start_session(..., conversation_mode=True)` captures multiple utterances hands-free, emits `conversation_session_state`, ensures microphone is OFF (`False`) during every TTS playback, and exits silently without error TTS when stopped cleanly | PASS |
| `test_webui_conversational_accessibility_and_preferences_endpoints` | Verifies `/`, `/api/command`, `/api/conversation/history`, `/api/conversation/reset`, `/api/preferences` (explicit consent enforcement), `/api/preferences/clear`, and WCAG/ARIA markup (`role="log"`, `aria-live="polite"`, `Skip to main content`) | PASS |

## 2. Live Runtime & Server Verification
- **Live Gemini Telugu Evaluation**: `11` unseen turns executed via [tools/eval_conversation_telugu.py](../tools/eval_conversation_telugu.py) against `gemini-flash-lite-latest` (`P50 = 1035.84 ms`, `P95 = 2024.36 ms`, `0 / 11` unintended ADB calls; detailed in [DHWANI_TELUGU_EVALUATION_REPORT.md](DHWANI_TELUGU_EVALUATION_REPORT.md)).
- **Live Localhost WebUI Verification (`http://127.0.0.1:5000`)**:
  - `GET /api/health` -> `200 OK`, `status="ok"`, `active_device="RZGL52YX8DD"`, `voice_state="IDLE"`
  - `GET /api/preferences` -> `200 OK`, default `preferred_language="te-IN"`, `consent_granted=False`
  - `GET /api/conversation/history?conversation_id=smoke` -> `200 OK`, isolated session context returned cleanly

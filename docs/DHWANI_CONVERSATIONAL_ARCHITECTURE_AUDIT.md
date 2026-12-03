# Dhwani — Phase 2 Conversational Architecture Audit (Checkpoint 1)

**Date:** 2026-12-03  
**Scope:** End-to-end inspection of text ingress, voice ingress, NLP/intent extraction, task execution, Artemis integration, dynamic app discovery, UI automation, memory stores, LLM configuration, TTS/STT, and WebUI.

---

## 1. Current Request Ingress & Flow Mapping

| Entrypoint | Source Location | Current Flow |
|---|---|---|
| **WebUI Text Input** | `web_ui.py` (`/api/command` -> `_execute_text_request_worker`) | Runs `pipeline.process_command(text, ...)` directly; emits `telemetry_timing`, `command_result`, `tx_complete`. No `conversation_id` or multi-turn dialogue state passed. |
| **Voice One-Shot / Always-On** | `dhwani/voice_session.py` (`_single_shot_worker`, `_continuous_worker` -> `_execute_single_utterance`) | Records one WAV utterance -> `gnani_bridge` STT -> checks stop/confirm -> calls `pipeline.process_command(...)` -> speaks fixed template acknowledgement via `speak_acknowledgement`. |
| **NLP & Routing** | `dhwani/language.py`, `dhwani/intent.py`, `dhwani/pipeline.py` | `detect_language` -> `normalize_command` -> `extract_intent(..., app_resolver, device_serial)` -> routes strictly into `FAST_PATH`, `ARTEMIS`, `CLARIFY`, or `UNSUPPORTED`. |
| **Execution Layers** | `dhwani/adb_service.py`, `dhwani/app_inventory.py`, `dhwani/app_resolver.py`, `dhwani/ui_engine.py`, `dhwani/multitask.py`, `dhwani/artemis_runner.py` | Executes deterministic ADB/UI operations, dynamic app discovery & launch (`554` packages / `98` launchable tested), hybrid multitask plans, or Artemis `FlashRunner` for complex UI flows. |

---

## 2. Capabilities Classification

### A. Existing & Working (MUST PRESERVE)
1. **Dynamic App Inventory & Universal Launch:** `dhwani/app_inventory.py`, `dhwani/app_resolver.py`, `dhwani/adb_service.py` (live per-serial PM cache, ambiguity disambiguation, component launch + foreground verification).
2. **Generic App-Agnostic UI Engine:** `dhwani/ui_engine.py` (`GenericUIEngine`, accessibility/UIAutomator XML inspection, element matching, security/password/CAPTCHA guard).
3. **Hybrid Multitask Orchestration & Fast Artemis Teardown:** `dhwani/multitask.py`, `dhwani/artemis_runner.py`, `artemis/` bounded memory flush (`ARTEMIS_MEMORY_FLUSH_TIMEOUT_S`).
4. **Gnani STT/TTS & One-Shot Mic Pipeline:** `gnani_bridge.py`, `dhwani/audio_capture.py`, `dhwani/voice_state.py`, `dhwani/voice_session.py` (LRU TTS cache, pooled sessions, VAD calibration).
5. **WebUI Device, Multitask & App Inventory Panels:** `web_ui.py`.

### B. Missing Functionality
1. **Centralized Conversational Intelligence Engine (`conversation_engine.py`):** No LLM-backed natural Telugu conversation/information/intent/reference understanding layer reuses the configured `google.genai` + `GEMINI_API_KEY` / OpenRouter keys present in `.env`.
2. **Dialogue State Manager (`dialogue_state.py`):** No `conversation_id`, `session_id` isolation, bounded turn history, active topic, pronoun/entity resolution across turns, pending multi-turn task slot collection (`COLLECTING_INFORMATION`, `WAITING_FOR_CLARIFICATION`, `WAITING_FOR_CONFIRMATION`, `EXPIRED`), or confirmation binding to specific request IDs.
3. **Distinction Between Ordinary Conversation, Information Requests, Clarifications & Device Actions:** Greetings, casual Telugu questions, elder accessibility guidance, or follow-ups are misclassified into `CLARIFY` (`"క్షమించండి, నాకు స్పష్టంగా అర్థం కాలేదు"`) or wrongly forwarded to Artemis (`COMPLEX_TASK`).
4. **Natural Response Generator:** `dhwani/acknowledgements.py` uses static template strings (`"పూర్తయింది: {result}"`) regardless of context or conversation flow.
5. **Short-Term & Consent-Gated Long-Term Preference Memory:** `dhwani/memory.py` (`MemoryStore`) stores contacts/profile/addresses/notes but lacks bounded short-term dialogue windows and consent-controlled preference storage (spoken language, voice, speed, response style, accessibility verbosity) with inspect/clear controls.
6. **True Continuous Voice Conversation Mode:** `VoiceSessionManager._continuous_worker` (`dhwani/voice_session.py:471`) is an older wake-word loop (`require_wake_word`) rather than explicit one-utterance-at-a-time conversational turn-taking (`listen -> STT -> dialogue -> speak -> resume listen`).
7. **WebUI Conversation View:** `web_ui.py` presents a command prompt/transcript card rather than an accessible chat history + clarification/confirmation + preference panel decoupled from developer diagnostics.

### C. Broken / Limited Current Behaviour
1. **Single-Turn Command Assumption:** Incomplete requests (e.g., *"రాహుల్ కి వాట్సాప్ మెసేజ్ పంపాలి"* without message text, or *"వాళ్ళకి కాల్ చెయ్"* after discussing *"నాన్న"*) fail immediately with `CLARIFY` or cannot merge collected slots when the user replies.
2. **No Safe Confirmation Isolation Across Turns:** If a user discusses something unrelated and says *"సరే"* or *"అవును"* during ordinary chat, there must never be cross-turn accidental confirmation of stale or unrelated sensitive tasks.
3. **Telugu Native Script Coverage Beyond Static Phrases:** Unseen natural everyday Telugu (greetings, questions, elder/low-vision help, topic shifts, polite requests) hits `_looks_gibberish_or_unrecognized()` (`dhwani/intent.py:168`).

### D. Reusable Infrastructure Confirmed
- `dhwani/config.py` already loads `.env` and `artemis/.env` (`GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `GNANI_API_KEY`).
- Python host environment already has `google.genai` and `requests` installed (zero new third-party dependencies needed).
- `MemoryStore`, `PendingActionStore`, `DhwaniPipeline`, `ADBService`, `GenericUIEngine`, `HybridTaskExecutor`, `ArtemisRunner`, `VoiceSessionManager`, `gnani_bridge` TTS/STT, and Flask/Socket.IO infrastructure are all cleanly modularized and reusable.

---

## 3. Proposed New & Updated Components

1. **`dhwani/llm_client.py`:** Lightweight, low-latency LLM wrapper reusing existing `.env` credentials (`google.genai` Gemini Flash-Lite / Flash primary + OpenRouter/HTTP fallback, strict timeout, JSON schema output, token-bounded prompts, zero shell permissions, graceful deterministic fallback when offline/quota-limited).
2. **`dhwani/dialogue_state.py`:** Per-`conversation_id` isolated `DialogueStateManager` with bounded short-term turns (`max_turns=12`), explicit pending-task states (`NONE`, `COLLECTING_INFORMATION`, `WAITING_FOR_CLARIFICATION`, `READY_FOR_CONFIRMATION`, `WAITING_FOR_CONFIRMATION`, `EXECUTING`, `VERIFYING`, `COMPLETED`, `PARTIAL_COMPLETION`, `FAILED`, `CANCELLED`, `EXPIRED`), request-bound confirmation gating, stale async write guards (monotonic generation counter), topic switch detection, and consent-gated `PreferenceMemoryStore` (`user_preferences.json`).
3. **`dhwani/conversation_engine.py`:** Centralized `ConversationalEngine` separating NLU/dialogue decision from execution (`CHAT`, `INFORMATION_REQUEST`, `CLARIFICATION_REQUIRED`, `ACTION_REQUEST`, `CONFIRMATION_REQUIRED`, `CANCELLATION`, `CONTEXT_UPDATE`), preserving deterministic ADB fast-path latency (`0` LLM calls when a clear deterministic command already extracts cleanly!) while routing ambiguous, conversational, contextual, follow-up, missing-slot, or Telugu everyday inputs through contextual LLM reasoning + Telugu natural response generation.
4. **`dhwani/pipeline.py`:** Expose `process_turn(text, conversation_id=..., user_id=..., ...)` orchestrating DialogueState + ConversationalEngine -> validated structured handoff into existing `process_command` / `HybridTaskExecutor` / `ADBService` / `GenericUIEngine` / `ArtemisRunner`, while keeping `process_command` backward-compatible!
5. **`dhwani/voice_session.py`:** Add conversational continuous session mode (`conversation_mode=True`, explicit start/stop, one-utterance-at-a-time capture, TTS self-capture prevention guard, session inactivity timeout, recovery after STT failure, spoken clarifications/confirmations, non-blocking WebUI event updates).
6. **`web_ui.py`:** Accessible Conversational Chat panel alongside existing device/app/multitask/diagnostics panels, with ARIA semantics, keyboard shortcuts, preference inspection/reset controls, conversation reset button, and continuous conversation session toggle.

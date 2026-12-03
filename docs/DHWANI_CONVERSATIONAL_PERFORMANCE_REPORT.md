# Dhwani Conversational Performance Report

## 1. Latency Measurements

### Live Gemini Conversational Benchmark (`tools/eval_conversation_telugu.py`, 11 turns)
Measured after removing eager ADB inventory scans on chat turns and restricting deterministic `app_resolver` probing to short/action-like inputs:

| Metric | Value | Notes |
| :--- | :--- | :--- |
| LLM Backend | `gemini-flash-lite-latest` | Single structured JSON call per conversational turn via `DhwaniLLMClient` |
| **P50 Total Turn Latency** | **`1035.84 ms`** (~1.04 s) | End-to-end `process_turn()` including language detection, normalization, context management, and LLM reasoning |
| **P95 Total Turn Latency** | **`2024.36 ms`** (~2.02 s) | Cold first turn (`chat_1_identity`: `2024.36 ms` total, `2001.20 ms` LLM) |
| Non-LLM Pipeline Overhead per Turn | **`1.4 ms – 23.2 ms`** | Negligible local NLU + state management overhead once `conversation.reason()` runs |
| ADB Invocations During Chat/Info Turns | **`0 / 11`** | Zero ADB shell/inventory overhead on non-action turns |

### Offline / Fast-Path Baseline Comparison
- **Deterministic Fast-Path (`OPEN_APP`, `GO_HOME`, `TURN_ON_FLASHLIGHT`, `GET_DEVICE_STATUS`, etc.)**: Bypasses LLM completely in `ConversationalEngine.reason()` whenever `active_pending_task` is absent and no anaphoric pronoun resolution is needed (`llm_used = False`, zero external LLM wait).
- **Offline Rule Fallback (`DHWANI_DISABLE_LLM=1`, `eval_conversation_telugu.py` sandboxed baseline)**: `P50 = 13.59 ms` for rule-based slot collection, cancellation, and greetings without network access.
- **Health Check Baseline (`DhwaniLLMClient.generate_json`)**: Live greeting probe measured `1647.06 ms` (`provider="gemini"`, `model="gemini-flash-lite-latest"`).

## 2. Architectural Optimizations Implemented
1. **Single-Pass Structured Reasoning**: One LLM call classifies intent/conversation type (`CHAT`, `INFORMATION_REQUEST`, `CLARIFICATION_REQUIRED`, `ACTION_REQUEST`, `CONFIRMATION_REQUIRED`, `CANCELLATION`, `CONTEXT_UPDATE`), updates entities, and generates the localized response text together, eliminating extra "translation" or "post-rewrite" LLM hops.
2. **Cache-First Inventory Lookup in `process_turn()`**: [dhwani/pipeline.py](../dhwani/pipeline.py) reads `self.adb.inventory._inventories` instead of forcing an ADB `pm list packages` scan on every conversational turn, preserving `< 5 ms` overhead on chat/question turns.
3. **Bounded Prompt Context**: [dhwani/dialogue_state.py](../dhwani/dialogue_state.py) keeps at most a small sliding window of sanitized turns (`max_turns = 10`, snippet-bounded) plus compact `PendingTask` and `recent_entities`, keeping input token counts tight and predictable (~1s latency).
4. **Non-Blocking WebUI Delivery**: In [web_ui.py](../web_ui.py), `_execute_text_request_worker` emits `conversation_update`, `command_result`, and `tx_complete` immediately upon pipeline completion, running Gnani TTS synthesis and server audio playback asynchronously in a background daemon thread (`dhwani-text-tts`) so spoken audio latency never stalls visible UI updates.
5. **Acoustic Echo Prevention in Continuous Mode**: [dhwani/voice_session.py](../dhwani/voice_session.py) ensures the microphone capture handle is closed and `_mic_active` is `False` during localized TTS acknowledgement playback, followed by a brief `0.15s` guard window before re-arming listening, preventing self-capture loops without adding noticeable conversational pause.

# Dhwani — Dialogue State & Memory Layer Design (Checkpoint 2)

**Modules:** `dhwani/dialogue_state.py`, `dhwani/llm_client.py`

---

## 1. Per-Conversation & Per-User Isolation (`DialogueStateManager`)
- Contexts are stored keyed strictly by `(user_id, conversation_id)`. Two users or tabs never share conversation history, topics, or pending confirmations.
- Each `ConversationContext` maintains a monotonic `generation` counter incremented on every commit or `reset_conversation()`. Any background/async worker finishing late with a stale `expected_generation` is rejected rather than overwriting newer state.

## 2. Explicit Pending Task State Lifecycle (`PendingTaskStatus`)
Supported explicit states:
`NONE` | `COLLECTING_INFORMATION` | `WAITING_FOR_CLARIFICATION` | `READY_FOR_CONFIRMATION` | `WAITING_FOR_CONFIRMATION` | `EXECUTING` | `VERIFYING` | `COMPLETED` | `PARTIAL_COMPLETION` | `FAILED` | `CANCELLED` | `EXPIRED`

- Pending tasks bind strictly to `request_id` with automatic TTL expiration (`180.0s`).
- If an unrelated topic begins or a conversational acknowledgement (e.g., *"సరే"* / *"అవును"* during general chat) arrives when no explicit confirmation prompt is active for that `request_id`, it is NEVER treated as approval of a sensitive task.

## 3. Two-Tier Memory Architecture

### A. Short-Term Conversational Memory
- Bounded `deque(maxlen=12)` recent turns inside `ConversationContext`.
- Tracks `current_topic`, `recent_entities` (`last_contact`, `last_app`), `pending_task`, and `last_task_result`.
- Automatically redacts OTPs, PINs, passwords, and API secrets (`sanitize_conversation_text`) and omits raw WhatsApp/SMS message bodies from persisted `recent_entities`.

### B. Long-Term User Preference Memory (`PreferenceMemoryStore`)
- Backed by `user_preferences.json`, isolated per `user_id`.
- Stores ONLY consented non-sensitive preferences: `preferred_language`, `preferred_voice`, `speech_speed`, `response_style`, `accessibility_mode`, and `consent_granted`.
- Refuses persistence if `consent_granted` is False (`Explicit user consent is required...`), and provides direct read (`get_preferences`) and erase (`clear_preferences`) operations.

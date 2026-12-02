# Dhwani — Artemis Multitask Execution & Completion Latency Audit (Phase 1)

**Date:** 2026-12-01  
**Target Device:** Samsung Galaxy A36 (`RZGL52YX8DD`, Android)  
**Primary Traces Audited (`artemis/traces/data_engine.db`):**
1. `8c919569-8800-40dd-9cca-372583481026` — `"Gallery open chesi, first image select chesi, whatsapp dwara Chinnoda ane contact ki pampoo. Okay"` (`flash` profile)
2. `dc845548-168e-4622-9ac3-7493924bf324` — `"ippudu Dhanush ani untadu, okadu whatsapp lo vadiki hi ani pettu"` (`flash` profile)
3. `764fd192-44c1-4948-8dad-f8dc88df7e78` — `"camera open karu and take a photo"` (`flash` profile)

---

## 1. Executive Root-Cause Summary

Two distinct bottlenecks cause the >30s multitask execution latency and the ~25–32s post-completion acknowledgement delay:

### A. Why Multi-Step Commands Exceed 30s (`32.8s – 72.2s` before teardown)
1. **Whole-Command Blind Delegation (`dhwani/pipeline.py`):** Multi-step commands combining deterministic actions (e.g., opening Settings/Gallery/WhatsApp, taking a screenshot, going home, querying battery/WiFi/volume) with UI-dependent actions currently route the **entire** goal string into a cold Artemis subprocess instead of executing deterministic steps via fast `ADBService` (`~0.1s–0.4s` per action).
2. **Cold Subprocess Startup Overhead (`7.67s – 12.22s` before Turn 1 LLM call):**
   - Verified in `8c919569`: first LLM call occurred at **`+12.22s`** (session start `1796149173.678` -> first LLM trace at `+12.22s`).
   - Verified in `764fd192`: first LLM call at **`+9.06s`**.
   - Verified in `dc845548`: first LLM call at **`+9.13s`**.
   - Caused by cold `python -m artemis run ... --standalone` imports, `unified_controller` / accessibility helper setup, `scrcpy` screen-recording launch, and Gemini API pre-warm calls (`count_tokens` + `"ping"`).
3. **LLM Loop Waste During Reactive Execution (`FlashRunner`):**
   - Visual home-screen navigation instead of direct ADB/package launch for known apps (e.g., Gallery/WhatsApp/Settings).
   - Repeated `wait_for_delay` waits (observed `3.904s` + `5.885s` = **`9.79s`** in `8c919569`), extra `ask_explorer` (`1.60s`), `compress_history` (`2.86s`), and 15 LLM prompt turns (`168,382` prompt tokens total in `8c919569`).
   - Background `VisualStepSummarizer` / `HistoryChunkManager` LLM calls sharing the same Gemini quota (`429 RESOURCE_EXHAUSTED` fallback retries observed in `8c919569`).

### B. Why Acknowledgement Delays ~25–32s AFTER Android Actions Finish (The Smoking Gun)
Observed directly in trace `8c919569-8800-40dd-9cca-372583481026`:

| Elapsed (s) | Trace Event | Phase |
|---|---|---|
| `0.00s` | Session started (`1796149173.678`) | Cold init |
| `12.22s` | First `FlashRunner` LLM call | Init overhead = `12.22s` |
| `69.23s` | Turn 14 started (`+69.23s` after Turn 13 text-only reply) | Extra LLM turn |
| `72.185s` | `Executing Flash tool: report_task_status(...)` | **Android actions finished** |
| `72.205s` | `Automation '8c919569-...' is success` (`end_session('completed')`) | **Session marked completed** |
| `72.239s -> 74.290s` (`+2.05s`) | `Stopping automated screen recording...` (`scrcpy` MP4 remux) | **Post-task blocking #1** |
| `74.290s -> 104.302s` (`+30.01s`) | `StepMemoryService: Flushing 1 pending summary tasks...` -> Gemini `429 RESOURCE_EXHAUSTED` at `101.915s` -> **`Cancelling 1 unfinished summary tasks after 30.0s flush timeout.`** | **Post-task blocking #2 (`flush_timeout_s = 30.0`)** |
| `104.336s` | DataEngine shutdown + trace folder compilation (`0 images, 0 steps`) -> subprocess exits | **Process finally exits (`+32.15s` late)** |

**Why Dhwani waited all `+32.15s`:**
1. `FlashRunner._finalize_task_report` (`artemis/artemis/agents/flash/runner.py:587-588`) calls `await self.summarizer.flush()` *before* returning `final_report`.
2. `ArtemisContext.__aexit__` (`artemis/artemis/context.py:215-235`) synchronously awaits `self.step_memory.flush()` and `chunker.flush()`, both configured with `flush_timeout_s = 30.0` (`artemis/config/artemis.jsonc:249`), AFTER `report_task_status` already succeeded.
3. `third_party/mobile_use/sdk/agent.py:692-725` synchronously stops and remuxes `recording.mp4` (`+1.5s to +2.1s` in both `8c919569` and `764fd192`) and `_finalize_tracing` compiles trace artifacts.
4. `dhwani/artemis_runner.py:181` blocks on `proc.wait()` before emitting `command_result` or invoking Gnani TTS (`dhwani/voice_session.py`).
5. In `dhwani/voice_session.py`, WebUI `command_result` and `VoiceState.IDLE` completion wait for synchronous Gnani TTS synthesis + WAV audio playback inside the worker path instead of decoupling event-driven UI completion from progressive/non-blocking speech synthesis.

---

## 2. 20-Point Monotonic Lifecycle Instrumentation Map

Implemented across `dhwani/voice_session.py`, `dhwani/pipeline.py`, `dhwani/multitask.py`, and `dhwani/artemis_runner.py` with a single `request_id` and `time.monotonic()` timestamps:

1. `speech_recognition_completed`
2. `intent_extraction_completed`
3. `complex_task_identified`
4. `artemis_init_started`
5. `artemis_init_completed`
6. `task_plan_generated`
7. `step_execution_started` (and per-step `started_at`)
8. `screenshot_or_ui_dump_started`
9. `screenshot_or_ui_dump_completed`
10. `llm_request_started`
11. `llm_response_received`
12. `adb_command_started`
13. `adb_command_completed`
14. `step_execution_completed` (and per-step `completed_at`, `retries`)
15. `task_verification_started`
16. `task_verification_completed`
17. `task_completion_emitted`
18. `webui_status_updated`
19. `tts_request_started`
20. `tts_audio_playback_started`

---

## 3. Target Remediation Architecture (Phases 2–8)

1. **Structured Dependency-Aware Hybrid Multitask Planner (`dhwani/multitask.py` + `dhwani/pipeline.py`):**
   - Parse compound commands (`"and"`, `"then"`, `"after that"`, `"and then"`, `,`, regional connectors `mariyu`, `tarvata`, `aur`, `phir`, `ani`, `chesi`) into explicit `TaskStep` nodes with `step_id`, `action`, `dependencies`, `route`, `status`, `verification_evidence`, `started_at`, `completed_at`, and `retries`.
   - Execute deterministic steps (`OPEN_APP`, `OPEN_SETTINGS`, `GO_HOME`, `GO_BACK`, `TAKE_SCREENSHOT`, `FLASHLIGHT_*`, `VOLUME_*`, `SEARCH_*`, `GET_DEVICE_STATUS`, `WIFI/BLUETOOTH`) directly via `ADBService` with shared device serial/snapshot caching (`0.1s–0.8s` per step).
   - Run strictly read-only independent device probes concurrently when beneficial while keeping UI/screen-mutating actions sequential.
   - Support **Hybrid Execution**: execute deterministic prefix steps (e.g., `"Open Gallery"`) in `<0.5s` via `ADBService` first, then hand ONLY the remaining UI-dependent goal (e.g., `"select the first image and send it via WhatsApp to Chinnoda"`) to Artemis — preserving the confirmation gate BEFORE sensitive steps.
2. **Eliminate Artemis Post-Completion Blocking & Extra Teardown (`artemis` + `dhwani/artemis_runner.py`):**
   - Pass `--without-video-recording-tools --disable-step-summarizer --disable-outputter --disable-planner-validation` from `ArtemisRunner` (`--profile flash`).
   - Do not block task completion return inside `FlashRunner._finalize_task_report` / `ArtemisContext.__aexit__` for 30s (`ARTEMIS_MEMORY_FLUSH_TIMEOUT_S` / non-blocking cleanup exit).
   - Detect `report_task_status` / `Automation '...' is success` live on the Artemis stdout stream so `ArtemisRunner` captures the verified result cleanly without hanging on post-task trace compilation.
3. **Event-Driven Completion + Progressive Voice & Live Multitask Monitoring Panel (`dhwani/voice_session.py`, `web_ui.py`):**
   - Emit structured `task_plan_update` events (`PLANNING`, `EXECUTING`, `WAITING_FOR_USER`, `VERIFYING`, `COMPLETED`, `PARTIAL_COMPLETION`, `FAILED`, `CANCELLED`).
   - Emit WebUI completion immediately after verification (`<300ms`), never waiting on TTS playback or post-task trace flushing, with `tts_status` tracked independently so TTS failures never fail verified executions.
   - Surface accurate, live per-step progress, dependencies/routes, verification evidence, per-step timing, total time, confirmation state, and TTS status in `web_ui.py`.

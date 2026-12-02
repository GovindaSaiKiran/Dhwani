# Dhwani — Multitask Orchestration & Post-Completion Performance Report

**Date:** 2026-12-01  
**Device Under Test:** Samsung Galaxy A36 (`RZGL52YX8DD`)  
**Benchmark Script:** `tools/bench_multitask.py`

---

## 1. Before vs. After Architecture Comparison

| Metric | Baseline (Trace `8c919569`) | After Optimization (Measured) | Improvement |
|---|---|---|---|
| **Post-Completion Teardown Wait** | **`32,150 ms`** (`72.185s -> 104.336s`: +2.05s MP4 remux + `30.01s` `StepMemoryService.flush()` timeout) | **`720.27 ms`** (`0.72s`, measured live in `task-1174` via `ArtemisRunner.run_goal`) | **`-97.8%`** (`-31.43s`) |
| **Event-Driven UI Completion Delay** | Blocked until subprocess exit + synchronous TTS/flush (`>32,000 ms`) | **`0.03 – 0.04 ms`** (`task_verification_completed -> task_completion_emitted`) | **`<0.1 ms`** (`<300 ms` target) |
| **TTS Initiation Delay** | Deferred past 32s teardown | **`0.15 – 0.25 ms`** (`task_completion_emitted -> tts_started` in `VoiceSessionManager`) | **`<1.5s` target met** |
| **2-Step Deterministic Task** | `>30,000 ms` (routed cold through Artemis) | **`319.62 ms` P50** / `322.75 ms` P95 (live `RZGL52YX8DD`, `n=2`) | **`-98.9%`** (0 LLM calls) |
| **3-Step Navigation Task** | `>30,000 ms` (routed cold through Artemis) | **`725.31 ms` P50** / `818.68 ms` P95 (live `RZGL52YX8DD`, `n=2`) | **`-97.6%`** (0 LLM calls) |
| **Multi-Step Read-Only Info Retrieval** | `>30,000 ms` (routed cold through Artemis) | **`328.49 ms` P50** / `375.67 ms` P95 (live `RZGL52YX8DD`, `n=2`) | **`-98.9%`** (parallel read-only ADB probes) |
| **Multi-Step UI Action Sequence** | `>30,000 ms` (routed cold through Artemis) | **`2,130.30 ms` P50** / `2,340.40 ms` P95 (live `RZGL52YX8DD`, `n=2`) | **`-92.9%`** (0 LLM calls) |

---

## 2. 5-Category Live & Simulated Benchmark Results

### A. Live Android Device (`RZGL52YX8DD`, `n=2` iterations per category)
*(Note: Categories 1–4 executed end-to-end on real Samsung Galaxy A36 ADB; Category 5 measured ADB prefix launch + mocked Artemis step with real confirmation gate.)*

| Category | Command | Exec P50 (ms) | Exec P95 (ms) | Exec Max (ms) | Emit Delay P50 (ms) | TTS Init P50 (ms) | Avg LLM Calls | Avg Screenshots | Avg ADB Calls | Retries |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1. 2-step simple | `"Open settings and go home"` | 319.62 | 322.75 | 322.75 | 0.03 | 0.25 | 0.0 | 0.0 | 2.0 | 0 |
| 2. 3-step nav | `"Open settings, go back, and go home"` | 725.31 | 818.68 | 818.68 | 0.03 | 0.18 | 0.0 | 0.0 | 3.0 | 0 |
| 3. Multi info | `"Open settings, check battery, and check device status"` | 328.49 | 375.67 | 375.67 | 0.04 | 0.17 | 0.0 | 0.0 | 3.0 | 0 |
| 4. Multi UI | `"Take screenshot, increase volume, and go home"` | 2130.30 | 2340.40 | 2340.40 | 0.03 | 0.15 | 0.0 | 0.0 | 3.0 | 0 |
| 5. Sensitive confirm | `"Open WhatsApp and send Rahul a message saying I am on the way"` | 737.88 | 911.54 | 911.54 | 0.03 | 0.20 | 2.0 (mock) | 2.0 (mock) | 3.0 | 0 |

### B. Simulated Harness Benchmark (`n=5` iterations per category)

| Category | Exec P50 (ms) | Exec P95 (ms) | Exec Max (ms) | Emit Delay P50 (ms) | TTS Init P50 (ms) |
|---|---:|---:|---:|---:|---:|
| 1. 2-step simple | 2.87 | 23.73 | 23.73 | 0.02 | 0.16 |
| 2. 3-step nav | 2.98 | 3.71 | 3.71 | 0.03 | 0.14 |
| 3. Multi info | 3.88 | 4.96 | 4.96 | 0.04 | 0.15 |
| 4. Multi UI | 2.53 | 2.76 | 2.76 | 0.03 | 0.14 |
| 5. Sensitive confirm | 2.27 | 2.49 | 2.49 | 0.02 | 0.13 |

### C. Live Optimized Artemis Standalone Run (`RZGL52YX8DD`)
- Command: `ArtemisRunner().run_goal('Open Settings', serial='RZGL52YX8DD', request_id='live-art-test')` (`task-1174`)
- Flags active: `--profile flash --standalone --disable-step-summarizer --disable-outputter --disable-planner-validation --without-video-recording-tools`, `ARTEMIS_MEMORY_FLUSH_TIMEOUT_S=0.5`, `ARTEMIS_SKIP_TRACE_GIF=1`.
- Outcome: `ok=True`, `msg="The Settings app has been successfully opened and is displayed on the screen."`
- Total wall time: `25.94s` (including `8.78s` init, `15.34s` LLM response across 15 internal API retries under Gemini quota load, and **`0.720s` teardown wait** — down from `32.15s` post-completion hang).

---

## 3. Summary of Optimizations Applied

1. **`artemis/artemis/context.py`, `artemis/artemis/agents/flash/runner.py`, `artemis/third_party/mobile_use/sdk/agent.py`:**
   - Added bounded teardown flush timeout via `ARTEMIS_MEMORY_FLUSH_TIMEOUT_S` and optional GIF skip via `ARTEMIS_SKIP_TRACE_GIF=1`, preventing post-`report_task_status` background summarizer/chunker 429 retry loops from blocking process exit for `30s`.
2. **`dhwani/artemis_runner.py`:**
   - Enforced `--without-video-recording-tools --disable-step-summarizer --disable-outputter --disable-planner-validation`.
   - Added live stdout milestone/completion detection (`on_task_completed`), 20-point monotonic telemetry counters (`metrics`), and a bounded `3.0s` post-success exit grace guard.
3. **`dhwani/multitask.py` & `dhwani/pipeline.py`:**
   - Added `build_multitask_plan` & `HybridTaskExecutor`: deterministic sub-steps execute directly via `ADBService` (`MULTI_FAST_PATH`), safe read-only probes parallelize, UI-dependent steps coalesce into single Artemis calls (`HYBRID_ADB_ARTEMIS`), and `requires_confirmation` gates remain enforced before sensitive steps.
4. **`dhwani/intent.py`:**
   - Fixed unanchored volume regexes bypassing `_is_multi_step_command(clean)` so multi-step commands including volume changes (`"Take screenshot, increase volume, and go home"`) execute every step cleanly.
5. **`dhwani/voice_session.py` & `web_ui.py`:**
   - Removed blocking synchronous progress TTS from `ArtemisRunner._reader`, emitted `task_plan_update` + `command_result` prior to TTS synthesis/playback, preserved verified `COMPLETED` status even when TTS fails, and added the Live Multitask Execution Monitor card + `/api/multitask/status` endpoint to `web_ui.py`.

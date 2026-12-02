# Dhwani — Architecture Audit (Phase 0)

**Date:** 2026-12-01  
**Scope:** Laptop WebUI (`web_ui.py`), Command & Language Layer (`voice_commander.py`), Gnani Bridge (`gnani_bridge.py`), Artemis Agent Integration (`artemis/`), ADB Execution, and Testing Baseline.

---

## 1. Repository Structure & Entry Points

### Root Workspace (`c:\Users\Asus\Downloads\Artemis`)
- `web_ui.py` (2,637 lines): Flask + Flask-SocketIO server on `0.0.0.0:5000` serving an embedded single-page Neo-Humanist HTML/CSS/JS console (`HTML_TEMPLATE`) and REST/Socket.IO endpoints.
- `voice_commander.py` (1,870 lines): CLI and command-execution engine containing ADB helpers, `UserMemoryManager`, `DeviceContactsManager`, `PendingConfirmationManager`, `APP_CATALOG`, `normalize_indian_command`, `match_dynamic_intent`, `match_static_instant_action`, `dispatch_artemis_fallback`, and `execute_on_device`.
- `gnani_bridge.py` (307 lines): HTTP client wrapper for Gnani Prisma v3.0 STT (`https://api.vachana.ai/stt/v3`) and Gnani Timbre v3.0 TTS (`https://api.vachana.ai/api/v1/tts/inference`).
- `verify_voice_os.py` (94 lines): Manual hardware verification script targeting a live Samsung device.
- `user_memory.json`: Local contacts, profile, addresses, and notes JSON store.
- `requirements.txt`: Core dependencies (`requests`, `flask`, `flask-socketio`, `python-dotenv`, `numpy`, `sounddevice`, `soundfile`, `pyaudio`).
- `.env` / `.env.example`: Environment variable configuration.

### Artemis Subtree (`artemis/`)
- `artemis/artemis/`: Full autonomous multimodal Android agent platform (`interfaces/cli/main.py`, `interfaces/cli/commands/run.py`, `agents`, `controllers`, `drivers`, `graph`, `llm`, `mcp`, `runtime`, etc.).
- `artemis/config/artemis.jsonc`: LLM provider, presets, and agent node configurations.
- `artemis/.venv/`: Isolated Python 3.14.9 virtual environment for Artemis (`langgraph`, `langchain_core`, `typer`, `rich`, `pytest`, etc.; does **not** contain `flask` or `flask-socketio`).
- `artemis/tests/`: Unit, integration, tool, and E2E tests for the Artemis framework itself.
- **Duplicate Files Observed:** `artemis/web_ui.py`, `artemis/voice_commander.py`, and `artemis/gnani_bridge.py` are byte-for-byte identical copies (verified via SHA256) of the root files.

---

## 2. Current Execution Trace (Laptop WebUI → Android Device)

1. **Frontend (`web_ui.py` HTML/JS)**:
   - User types a prompt in `#promptInput` or clicks a quick-action pill and triggers `executePrompt(promptText)`.
   - JS sends `POST /api/simulate?prompt=<text>&lang=<lang>&voice=<voice>` (without a `request_id` or JSON error status check).
2. **Backend (`web_ui.py` `api_simulate`)**:
   - Checks `execution_lock.locked()` (returns HTTP 429 if busy).
   - Spawns a daemon thread running `run_voice_commander_streaming(["--lang", lang, "--voice", voice, "--text-only", prompt], ...)`.
   - `run_voice_commander_streaming` launches `python -u voice_commander.py --device <serial> ...` as a fresh subprocess and parses stdout lines via regex to emit Socket.IO events (`tx_start`, `log_event`, `speech_decoded`, `routing_state`, `tts_event`, `ask_user_confirmation`, `telemetry_timing`, `tx_complete`).
3. **Language & Intent Layer (`voice_commander.py`)**:
   - `execute_on_device()` checks emergency stop (`is_stop_command`), pending confirmations (`pending_mgr`), wake word (`extract_wake_word`), and then calls `normalize_indian_command(raw_input, lang_code)`.
   - `normalize_indian_command()` applies 4 regex/fuzzy stages (`INDIC_ACTION_DICTIONARY`, `INDIAN_COLLOQUIALISMS`, contact fuzzy matching, SOV-to-SVO inversion).
   - There is **no automatic language detection** and **no centralized validated intent schema**.
4. **Routing & Execution (`voice_commander.py`)**:
   - `match_dynamic_intent()` checks regexes for WhatsApp, Call, App Launch (`APP_CATALOG`), Play Store, YouTube, Amazon/Flipkart, and Typing.
   - `match_static_instant_action()` checks volume, battery, flashlight, and `STATIC_FAST_ACTIONS`.
   - Unmatched commands fall through to `dispatch_artemis_fallback()`, which spawns `sys.executable -m artemis run "<goal>" -s <serial> --profile flash --standalone` inside `artemis/`.
   - After every action, `execute_on_device()` calls `gnani_synth_play(..., play_audio=True)` (which makes synchronous network TTS requests + local speaker playback even for laptop text commands unless `--no-audio-output` is passed).
5. **ADB Integration**:
   - `run_adb()` executes `[ADB_BIN, "-s", serial] + args` with `ANDROID_USER_HOME` set to `WORKSPACE_DIR/.android`.
   - Almost all callers discard `CompletedProcess.returncode` and `stderr`, returning `True` unconditionally.

---

## 3. Component Audit Matrix

| Component | Existing implementation | Observed problems | Required improvement |
|---|---|---|---|
| **WebUI** | Single-file Flask `render_template_string` UI in `web_ui.py` with language/voice bars, PTT/Always-On buttons, prompt bar, quick pills, contact vault, and terminal log panel. | 1. `fetch('/api/simulate')` ignores HTTP `400`/`429` errors (no `!r.ok` check), leaving UI stuck in `isTransmitting = true`.<br>2. `#promptInput` clears before verifying acceptance.<br>3. No request ID correlation or per-stage diagnostic breakdown panel (only raw logs + latency numbers).<br>4. No clear state badge for Processing / Executing / Completed / Failed / Cancelled / Waiting for Confirmation.<br>5. Device dropdown starts with hardcoded options and becomes empty when no `device`-state devices are attached, hiding `unauthorized`/`offline` states.<br>6. No explicit confirmation flow for high-impact actions like sending messages or calls when contact matches cleanly. | Add request ID tracking, full HTTP error handling, duplicate-submit guard without losing input, explicit execution state machine, rich stage-by-stage diagnostics panel, device state visibility (`device`, `unauthorized`, `offline`), and safe confirmation support while preserving the existing Neo-Humanist UI aesthetic. |
| **Backend** | Flask + Flask-SocketIO (`threading` mode) in `web_ui.py`; spawns `voice_commander.py` subprocess per command under `execution_lock`. | 1. **Critical bug in `api_stop()` (lines 2560–2568):** runs `Get-Process -Name python | Where-Object { $_.Id -ne $current_pid } | Stop-Process -Force`, killing **all** unrelated Python processes on the PC (including Artemis server on port 8000 or test runners).<br>2. Spawning a subprocess for every text command adds Python startup overhead and makes structured telemetry rely on fragile stdout regex scraping.<br>3. `web_ui.py` has hardcoded `WORKSPACE_DIR` (`C:\Users\Asus\Downloads\Artemis`) and Flask `SECRET_KEY`, and `gnani_bridge.py` has hardcoded fallback `GNANI_API_KEY` & `GNANI_KEY_ID`.<br>4. Duplicate copies of `web_ui.py`, `voice_commander.py`, `gnani_bridge.py` exist inside `artemis/`.<br>5. `api_simulate` triggers TTS synthesis + PC audio playback on text commands, wasting latency and failing on offline/keyless setups. | Replace global `Stop-Process` with targeted process-tree termination (only the active worker/Artemis PID); execute laptop text commands via a unified in-process service (or structured pipeline) with proper request IDs, optional/off TTS in text mode, relative path resolution, and clean secret handling from `.env`. |
| **Socket.IO** | `SocketIO(app, cors_allowed_origins="*", async_mode="threading")` emitting `tx_start`, `log_event`, `speech_decoded`, `routing_state`, `tts_event`, `ask_user_confirmation`, `telemetry_timing`, `tx_complete`, `memory_updated`. | 1. Events lack `request_id`, causing race/ambiguity across runs.<br>2. No structured `command_trace` or `execution_result` event.<br>3. On reconnect, client lacks current state/active execution status.<br>4. `api_simulate` does not support synchronous or structured status correlation cleanly. | Include `request_id` in all command lifecycle events, emit structured stage-by-stage trace and final outcome events, and expose clean reconnect/status sync. |
| **Language processing** | `normalize_indian_command()` in `voice_commander.py` with regex dictionaries for 7 languages (`en-IN`, `te-IN`, `ta-IN`, `kn-IN`, `hi-IN`, `mr-IN`, `or-IN`), `INDIAN_COLLOQUIALISMS`, contact fuzzy match, and simple suffix SOV swap. | 1. **No language detector** (relies strictly on UI dropdown `lang_code`; cannot detect script, Romanized Indian languages, or mixed-language like Hinglish/Tenglish/Tanglish).<br>2. **Missing 4 required target languages:** Malayalam (`ml`), Bengali (`bn`), Gujarati (`gu`), Punjabi (`pa`).<br>3. **Normalization bugs:** e.g. `"व्हाट्सऐप खोलो"` fails to match `"वाट्सएप"`, `"torchlight"` always rewrites to `"turn on flashlight"` even inside `"turn off torchlight"`, `"go to home"` fails static `"home"`, `"pause"` is rewritten to `"stop"`, and Stage C `re.sub(r"[^\w]", "", w)` strips Indic vowel matras.<br>4. Overwrites/loses structured distinction between `original_text` and `normalized_text` downstream.<br>5. No ambiguity/unknown handling—unrecognized gibberish or vague commands fall straight through to Artemis LLM. | Separate **Language Detector** (script + Romanized/mixed-language heuristics + confidence) from **Text Normalizer** (Unicode NFC, safe 10-language + Hinglish/Tenglish/Tanglish dictionaries, non-destructive entity preservation, no unsafe over-normalization). |
| **Intent extraction** | Regex matching inside `match_dynamic_intent()` and `match_static_instant_action()`, plus raw string fallback to `dispatch_artemis_fallback()`. | 1. No centralized `Intent` schema or validation.<br>2. App regex `[a-zA-Z0-9\s]+` rejects non-ASCII app names if normalization misses them.<br>3. Supported intents are scattered across two functions and `APP_CATALOG` with inconsistent naming.<br>4. No `SET_VOLUME`, `CLOSE_APP` (safe), `GET_DEVICE_STATUS` structured intents.<br>5. Ambiguous commands are not explicitly flagged for clarification; sensitive actions (e.g. WhatsApp/Call) auto-execute without confirmation when contact matches. | Create a centralized validated `Intent` schema (`request_id`, `original_text`, `detected_language`, `normalized_text`, `intent`, `entities`, `confidence`, `execution_route`, `requires_confirmation`), centralized `APP_REGISTRY`, explicit `CLARIFY`/`UNSUPPORTED` states, and confirmation gating for sensitive actions. |
| **ADB** | `run_adb()` in `voice_commander.py` and `get_connected_devices()` in `web_ui.py`. | 1. Callers ignore `returncode` and `stderr`, reporting **false success** even when device is offline/unauthorized/disconnected or `am start`/`monkey` fails.<br>2. `get_connected_devices()` hides `unauthorized` and `offline` devices.<br>3. `_detect_default_device()` and `get_default_device()` can silently pick an emulator or stale `TARGET_DEVICE_SERIAL` env var even when multiple devices are attached.<br>4. `toggle_torch_samsung()` uses hardcoded screen coordinates (`651 480`) and shell pipes (`&&`, `|`).<br>5. `api_sync_contacts()` runs without checking device readiness and discards errors silently. | Centralize ADB device service: discover all devices with states (`device`, `unauthorized`, `offline`), refuse silent selection on ambiguity, verify device readiness before execution, inspect `returncode`/`stdout`/`stderr` on every command, use safe argument lists (no shell injection), and never fabricate success. |
| **Artemis** | `dispatch_artemis_fallback()` spawns `[sys.executable, "-m", "artemis", "run", enriched_goal, "-s", serial, "--profile", profile, "--standalone"]` with `artemis/.venv/Lib/site-packages` on `PYTHONPATH`. | 1. Uses `sys.executable` (system Python 3.14.7) instead of `artemis/.venv/Scripts/python.exe` (Python 3.14.9) when available.<br>2. Does not capture/stream Artemis stdout/stderr clearly when invoked in-process or validate the goal before delegation.<br>3. Simple commands (e.g. `"व्हाट्सऐप खोलो"`, `"go to home screen"`) fall through to Artemis unnecessarily.<br>4. No confirmation gate before delegating sensitive multi-step tasks (e.g., `"Open WhatsApp and send Rahul a message..."`).<br>5. No duplicate-execution guard on retries. | Validate tasks and enforce confirmation on sensitive goals before delegation; route only genuinely complex multi-step UI tasks to Artemis via its actual CLI/interface (`artemis/.venv/Scripts/python.exe -m artemis run ... --standalone`), preserving `request_id` and capturing actual exit status & sanitized errors. |
| **Testing** | Root has only `verify_voice_os.py` (live-device script that prints PASSED even without asserting ADB return codes). `artemis/tests/` tests Artemis internals only. | 1. Zero automated unit/integration tests for `web_ui.py`, language detection, normalization, intent schema, routing, or ADB error handling.<br>2. No multilingual test dataset covering all 10 languages + Hinglish/Tenglish/Tanglish. | Build comprehensive `pytest` suite covering backend API/Socket.IO, 10-language + mixed-language dataset, intent validation, fast-path vs Artemis routing, confirmation gating, mocked ADB/Artemis E2E, and optional live-device verification. |

---

## 4. Gnani.ai Integration Status
- `gnani_bridge.py` implements `transcribe_audio` (Prisma v3.0) and `synthesize_speech` (Timbre v3.0).
- `.env` and `artemis/.env` contain `GNANI_API_KEY` (and `GNANI_KEY_ID` in `artemis/.env`).
- Per Phase 1 scope, **voice capture, wake-word activation, and TTS playback are out of scope** for the laptop text WebUI path and must not be expanded or required for text command execution. Existing `gnani_bridge.py` and `voice_commander.py` voice interfaces must remain intact and compatible.

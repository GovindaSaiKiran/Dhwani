# Dhwani Full Regression & Autonomous Verification Report

## 1. Automated Pytest Suite Summary
- **Command**: `python -m pytest tests -q`
- **Post-Final-Edit Result**: **`165 passed in 14.06s`** (`0` failures, `0` skipped)

### Breakdown Across Modules
| Test File | Focus Area | Status |
| :--- | :--- | :---: |
| `tests/test_intent.py` | Intent extraction, schema validation, ambiguity/safety rules | PASS |
| `tests/test_language.py` | Multilingual Indic language detection, normalization, transliteration | PASS |
| `tests/test_adb_and_routing.py` | ADB service error classification, device selection, deterministic routing | PASS |
| `tests/test_one_shot_toggle.py` | One-shot voice button ON -> capture -> OFF lifecycle | PASS |
| `tests/test_voice_audio.py` | Real-time microphone VAD, endpointing, audio capture diagnostics | PASS |
| `tests/test_voice_pipeline.py` | End-to-end voice session state machine, Gnani STT/TTS & cancel | PASS |
| `tests/test_web_ui.py` | Flask + Socket.IO routes, device status, confirmation/cancellation | PASS |
| `tests/test_multitask.py` | Hybrid ADB + Artemis orchestration, parallel probes, bounded teardown | PASS |
| `tests/test_universal_app_control.py` | Dynamic inventory discovery, per-device isolation, unregistered app launch | PASS |
| `tests/test_conversation.py` | Dialogue isolation, consent prefs, multi-turn Telugu slot fill & continuous voice | PASS |
| `tests/test_universal_autonomous_engine.py` | Multi-framework UI classification, live `wm size` scaling, `UIStateCache` invalidation, visual fallback, closed-loop popup/scroll recovery, OTP/Pay security gates, WebUI `/api/ui/observe` | PASS |

## 2. Live Hardware & Server Checks
- **Live Device (`RZGL52YX8DD`, Samsung `SM_A366E`)**: Verified `554` discovered packages (`98` launchable), dynamic launch & UI perception across `Calculator`, `Calendar`, `Files by Google`, `Canva` (including live Gemini multimodal visual fallback), `BigBasket`, and `Chess`.
- **Live WebUI Server (`http://127.0.0.1:5000`)**: Verified active server returning `200 OK` on `/api/health` and `/api/ui/observe?force=1`.

## 3. Remaining Known Limitations
- Multi-step authenticated purchases, banking/OTP flows, and CAPTCHA screens intentionally pause (`waiting_for_user` / `waiting_for_confirmation`) for human completion and cannot be claimed as zero-supervision workflows.
- UIAutomator XML extraction on heavily populated or custom-drawn apps introduces `2.4–7.2s` platform latency per fresh uncached observation (`~10.8s` when invoking Gemini visual grounding on sparse screens).
- Evaluation covered 6 unseen launchable applications on one physical Android device (`RZGL52YX8DD`) without automated real-money or destructive write transactions.

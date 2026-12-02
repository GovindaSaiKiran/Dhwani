# Dhwani — Verification & Test Report (Phase 7)

**Date:** 2026-12-01  
**Environment:** Windows 11, Python 3.14.7 (WebUI/Dhwani) & Python 3.14.9 (`artemis/.venv`), `pytest 9.1.1`.

---

## 1. Automated Test Suite Summary (`python -m pytest tests -v`)

- **Total automated tests collected:** 92
- **Passed:** 92
- **Failed:** 0
- **Skipped:** 0
- **Execution time:** 7.02s

### Dataset Composition (`tests/test_language.py`)
- **Multilingual acceptance cases:** 13 (`te`, `hi`, `ta`, `kn`, `ml`, `bn`, `mr`, `gu`, `pa`, `en`, Hinglish, Tenglish, Tanglish) — **13/13 passed (100% on hand-crafted acceptance set)**.
- **Multi-intent multilingual dataset:** 60 commands across all 10 languages + mixed-language variants (`OPEN_APP`, `OPEN_SETTINGS`, `TURN_ON_FLASHLIGHT`, `TURN_OFF_FLASHLIGHT`, `TAKE_SCREENSHOT`, `INCREASE_VOLUME`, `DECREASE_VOLUME`, `SET_VOLUME`, `GO_HOME`, `GO_BACK`, `GET_DEVICE_STATUS`) — **60/60 passed (100% on dataset)**.
- **Edge-case tests:** mixed-language labels, Unicode zero-width chars/NFC, message-entity preservation, and unknown/gibberish `CLARIFY` fallback — **3/3 passed**.

> [!NOTE]
> These metrics reflect the curated 76-case multilingual test dataset (`tests/test_language.py`) and mocked ADB/Artemis runs (`tests/test_adb_and_routing.py`, `tests/test_intent.py`, `tests/test_web_ui.py`), **not** general open-domain accuracy across arbitrary dialects.

### Selected Automated Test Cases

| Case ID | Input Command | Expected Intent | Actual Intent | Expected Route | Actual Route | Result | Evidence |
|---|---|---|---|---|---|---|---|
| `L-TE-01` | `వాట్సాప్ తెరువు` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-HI-01` | `व्हाट्सऐप खोलो` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-TA-01` | `வாட்ஸ்அப்பை திற` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-KN-01` | `ವಾಟ್ಸಾಪ್ ತೆರೆಯಿರಿ` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-ML-01` | `വാട്ട്സ്ആപ്പ് തുറക്കൂ` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-BN-01` | `হোয়াটসঅ্যাপ খোলো` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-MR-01` | `व्हॉट्सअॅप उघडा` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-GU-01` | `વોટ્સએપ ખોલો` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-PA-01` | `ਵਟਸਐਪ ਖੋਲ੍ਹੋ` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-EN-01` | `Open WhatsApp` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-MX-01` | `WhatsApp kholo` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `L-MX-02` | `WhatsApp open cheyyi` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `tests/test_language.py` |
| `I-UNSAFE` | `factory reset phone` | `UNSUPPORTED` | `UNSUPPORTED` | `UNSUPPORTED` | `UNSUPPORTED` | PASS | `tests/test_intent.py` |
| `I-CLARIFY` | `open quantumxyz` | `CLARIFY` | `CLARIFY` | `CLARIFY` | `CLARIFY` | PASS | `tests/test_intent.py` |
| `R-ART-01` | `Open WhatsApp and send Rahul a message saying I will reach in 10 minutes.` | `COMPLEX_TASK` | `COMPLEX_TASK` | `ARTEMIS` | `ARTEMIS` | PASS | `tests/test_adb_and_routing.py` (gated by confirmation) |
| `A-ERR-01` | `take screenshot` (offline device) | `TAKE_SCREENSHOT` | `TAKE_SCREENSHOT` | `FAST_PATH` | `FAST_PATH` | PASS | Returned `status="failed"` honestly |
| `W-SIO-01` | `Open WhatsApp` via `/api/command` | `OPEN_APP` | `OPEN_APP` | `FAST_PATH` | `FAST_PATH` | PASS | `stage_update`, `routing_state`, `command_result` emitted |

---

## 2. Live Physical Device Verification (`SM-A366E` / `RZGL52YX8DD`)

Executed through `web_ui.app.test_client()` (`POST /api/command` with `sync=True`) targeting `RZGL52YX8DD` (safe, non-sensitive actions only):

| Case ID | Input Command | Intent | Route | Result | Measured Latency | Observed Outcome / Evidence |
|---|---|---|---|---|---|---|
| `LIVE-01` | `Check battery status` | `GET_DEVICE_STATUS` | `FAST_PATH` | PASS | `239.41 ms` (`lang: 0.07ms`, `norm: 15.08ms`, `intent: 1.04ms`, `dev: 27.90ms`, `adb: 195.06ms`) | `Device: SM-A366E \| Battery: 100% (charging)` |
| `LIVE-02` | `సెట్టింగ్స్ తెరువు` | `OPEN_SETTINGS` | `FAST_PATH` | PASS | `177.77 ms` (`adb: 148.40ms`) | `Opened Settings.` |
| `LIVE-03` | `Take a screenshot` | `TAKE_SCREENSHOT` | `FAST_PATH` | PASS | `1029.46 ms` (`adb: 1000.74ms`) | `Screenshot saved to /sdcard/dhwani_screenshot.png.` |
| `LIVE-04` | `Go to home screen` | `GO_HOME` | `FAST_PATH` | PASS | `223.90 ms` (`adb: 195.48ms`) | `Executed go home.` |
| `LIVE-05` | `ఫ్లాష్లైట్ ఆన్ చేయి` | `TURN_ON_FLASHLIGHT` | `FAST_PATH` | FAIL (Device Limitation Reported Accurately) | `132.23 ms` (`adb: 88.80ms`) | `Device rejected ADB flashlight service (cmd: Can't find service: flash_light).` |

### Unverified Live Cases
- **Live Artemis LLM execution (`COMPLEX_TASK`)** on the physical phone was **not** run in this test pass to avoid mutating user apps or consuming external LLM credits during automated validation; Artemis CLI invocation was verified via `artemis/.venv/Scripts/python.exe -m artemis run --help` and mocked E2E tests in `tests/test_adb_and_routing.py`.
- **Live `CALL_CONTACT` and `SEND_WHATSAPP`** were verified through mocked ADB + live confirmation flow (`tests/test_web_ui.py`), not executed on a personal phone to prevent unintended calls/messages.

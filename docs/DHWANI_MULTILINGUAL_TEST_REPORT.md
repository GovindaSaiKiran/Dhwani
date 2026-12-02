# Dhwani — Multilingual Evaluation & End-to-End Test Report

**Date:** 2026-12-01  
**Evaluator:** `python tools/eval_multilingual.py --bench-adb RZGL52YX8DD --bench-voice`  
**Automated Suite:** `python -m pytest tests -q` -> **137 passed, 0 failed, 0 skipped in 7.41s**

---

## 1. Per-Language NLP Accuracy Breakdown (Baseline vs Optimized)

Evaluated across `EVAL_DATASET` covering native script, polite, colloquial, SOV/SVO variations, Romanized mixed-language (Hinglish/Tenglish/Tanglish/etc.), ASR phonetic variants, and clarification/Artemis edge cases (`0` LLM calls):

| Language | Cases | Baseline Intent / Route Accuracy | Final Intent / Route Accuracy | Entity Accuracy | Language ID Accuracy | NLP Latency |
|---|---|---|---|---|---|---|
| **Bengali (`bn`)** | 12 | `9/12` (75.0%) | **`12/12` (100%)** | `12/12` | `12/12` | `< 1 ms` |
| **English (`en`)** | 13 | `7/13` (53.8%) | **`13/13` (100%)** | `13/13` | `13/13` | `< 1 ms` |
| **Gujarati (`gu`)** | 11 | `10/11` (90.9%) | **`11/11` (100%)** | `11/11` | `11/11` | `< 1 ms` |
| **Hindi (`hi`) & Hinglish** | 18 | `10/18` (55.6%) | **`18/18` (100%)** | `18/18` | `18/18` | `< 1 ms` |
| **Kannada (`kn`)** | 12 | `10/12` (83.3%) | **`12/12` (100%)** | `12/12` | `12/12` | `< 1 ms` |
| **Malayalam (`ml`)** | 12 | `10/12` (83.3%) | **`12/12` (100%)** | `12/12` | `12/12` | `< 1 ms` |
| **Marathi (`mr`)** | 12 | `8/12` (66.7%) | **`12/12` (100%)** | `12/12` | `10/12 -> 12/12` | `< 1 ms` |
| **Punjabi (`pa`)** | 12 | `10/11` (90.9%) | **`12/12` (100%)** | `12/12` | `12/12` | `< 1 ms` |
| **Tamil (`ta`) & Tanglish** | 15 | `9/14` (64.3%) | **`15/15` (100%)** | `15/15` | `15/15` | `< 1 ms` |
| **Telugu (`te`) & Tenglish** | 18 | `10/18` (55.6%) | **`18/18` (100%)** | `18/18` | `15/18 -> 18/18` | `< 1 ms` |
| **Total** | **135** *(133 baseline + 2 live ASR variants)* | `93/133` (69.9%) | **`135/135` (100%)** | **`135/135`** | **`135/135`** | **P50 `0.166 ms`, Max `19.50 ms`** |

---

## 2. Live 10-Language E2E Voice Test (`Gnani STT -> NLP -> Live ADB RZGL52YX8DD -> Gnani TTS`)

Tested via `VoiceSessionManager` using Gnani-synthesized `"Open settings"` prompts across all 10 languages (`task-793`):

| Language | Spoken Prompt | Live Gnani STT Output | Intent | STT Latency | Exec Latency | Post-Speech -> Exec Done | Full TTS Total | Outcome |
|---|---|---|---|---:|---:|---:|---:|---|
| `en-IN` | `Open settings` | `Open settings` | `OPEN_SETTINGS` | `786.6 ms` | `100.3 ms` | `916.3 ms` | `2188.8 ms` | **PASS** |
| `te-IN` | `సెట్టింగ్స్ తెరువు` | `సెట్టింగ్స్ తెరువు` | `OPEN_SETTINGS` | `691.8 ms` | `97.0 ms` | `822.7 ms` | `2390.6 ms` | **PASS** |
| `hi-IN` | `सेटिंग्स खोलो` | `सेटिंग्स खोलो` | `OPEN_SETTINGS` | `613.2 ms` | `81.9 ms` | `725.6 ms` | `2545.0 ms` | **PASS** |
| `ta-IN` | `செட்டிங்ஸ் திற` | `செட்டிங்ஸ் தர` *(ASR homophone substitution)* | `CLARIFY` *(Tamil localized)* | `650.2 ms` | `0.0 ms` | `—` | `3178.8 ms` | **ASR Gap Detected Safely (Clarified)** |
| `kn-IN` | `ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆ` | `ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆಯಿ` *(ASR final syllable hallucinated/truncated)* | `CLARIFY` *(Kannada localized)* | `566.7 ms` | `0.0 ms` | `—` | `2989.8 ms` | **ASR Gap Detected Safely (Clarified)** |
| `ml-IN` | `സെറ്റിംഗ്സ് തുറക്കൂ` | `സെറ്റിംഗ്സ് തുറക്കൂ` | `OPEN_SETTINGS` | `588.6 ms` | `86.0 ms` | `702.6 ms` | `6351.8 ms` | **PASS** *(slow cloud TTS spike `5649ms`)* |
| `bn-IN` | `সেটিংস খোলো` | `সেটিংস খোলো` | `OPEN_SETTINGS` | `612.7 ms` | `83.9 ms` | `727.0 ms` | `2640.8 ms` | **PASS** |
| `mr-IN` | `सेटिंग्ज उघडा` | `सेटिंग्स उघडा` | `OPEN_SETTINGS` | `674.0 ms` | `81.2 ms` | `783.6 ms` | `2601.1 ms` | **PASS** |
| `gu-IN` | `સેટિંગ્સ ખોલો` | `સેટિંગ્સ ખોલો` | `OPEN_SETTINGS` | `662.4 ms` | `83.6 ms` | `781.3 ms` | `2521.2 ms` | **PASS** |
| `pa-IN` | `ਸੈਟਿੰਗਜ਼ ਖੋਲ੍ਹੋ` | `ਸੈਟਿੰਗਸ ਖੋਲ੍ਹੋ` | `OPEN_SETTINGS` | `1443.5 ms` | `82.2 ms` | `1550.8 ms` | `3320.9 ms` | **PASS** |

- **8 / 10 passed end-to-end execution** on live `api.vachana.ai` + `RZGL52YX8DD`; the remaining 2 (`ta-IN`, `kn-IN`) had upstream Gnani ASR consonant/syllable variations (`தர`, `ತೆರೆಯಿ`) where Dhwani correctly avoided unsafe guesses and replied with localized clarification prompts rather than triggering wrong actions or Artemis timeouts.
- Earlier live run (`task-775`) executed `kn-IN` cleanly (`ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆ` -> `OPEN_SETTINGS`, `894–1246ms` post-exec).

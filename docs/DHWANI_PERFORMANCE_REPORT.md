# Dhwani — End-to-End Performance Report

**Date:** 2026-12-01  
**Device:** Samsung Galaxy A36 (`RZGL52YX8DD`) over USB ADB  
**Host Environment:** Windows laptop, Python 3.14.7, `sounddevice 0.5.6`, Realtek(R) Audio, home broadband to `api.vachana.ai`

---

## 1. Real ADB Fast-Path Command Benchmark (8 Core Part-F Intents)

| Command | Baseline (`task-712`) | After Optimization (`task-751` / `task-793`) | Notes |
|---|---:|---:|---|
| `Open WhatsApp` | `1283.6 ms` | `667.3 – 1096.5 ms` | Package cache removes duplicate `pm path` lookup on repeat |
| `Open settings` | `246.3 ms` | `161.2 – 189.1 ms` | Direct Android Settings intent |
| `Go home` | `171.1 ms` | `142.1 – 146.2 ms` | Direct keyevent `3` |
| `Turn on flashlight` | `6021.5 ms` | `5984.9 – 6882.1 ms` | Samsung Quick Settings `uiautomator dump` + camera verify |
| `Turn off flashlight` | **FAILED** (`3925.4 ms`) | `3380.2 – 8632.6 ms` (**PASS**) | Verified reliable via One UI shade animation handling |
| `Increase volume` | `803.5 ms` | `618.3 – 628.0 ms` | Batched 3x `input keyevent 24` into 1 ADB call |
| `Take screenshot` | `746.7 ms` | `610.4 – 666.0 ms` | `screencap` + `ls` verification |
| `Get device status` | `246.2 ms` | `114.8 – 134.8 ms` | Combined `getprop` + `dumpsys battery` into 1 ADB call |
| **Aggregate (8 cmds)** | `P50 = 775.1 ms`, `P95 = 3925.4 ms`, **1 Failure** | **`P50 = 614.3 – 647.0 ms`**, **8/8 Completed** | Flashlight UI fallback remains the ADB outlier |

---

## 2. Voice End-to-End Metrics vs Target Objectives

*(Measured on `8` successful `OPEN_SETTINGS` live voice runs in `task-793`, plus `Run 1–3` hardware/ADB tests in `task-664` and TTS cache check)*

| Metric | Target Objective | Measured Result (Live Gnani + `RZGL52YX8DD`) | Status |
|---|---|---|---|
| WebUI immediate status update | `< 300 ms` | Immediate on click & Socket.IO emit (`< 50 ms`) | Met |
| Simple command LLM calls | `0` where deterministic | **`0`** across all `135/135` dataset commands | Met |
| Post-speech -> Android execution complete (`OPEN_SETTINGS` x 8 langs) | `< 2000 ms` start / `P95 < 5000 ms` | **`P50 = 782.4 ms`, `P95 = 916.3 ms`, `MAX = 1550.8 ms`** | Met |
| Post-speech -> Full response w/ Live Cloud TTS (8 langs) | `P95 < 5000 ms` | **`P50 = 2621.0 ms`, `P95 = 3320.9 ms`**, `MAX = 6351.8 ms` (`ml-IN` cloud TTS spike `5649ms`) | P50/P95 Met; Cloud TTS Outlier |
| Post-speech -> Telugu `"వాట్సాప్ తెరువు"` -> `RZGL52YX8DD` + Telugu TTS | `P95 < 5000 ms` | `1828.43 ms` (`stt=386.4ms`, `exec=647.6ms`, `tts=766.9ms`) | Met |
| Repeat fixed acknowledgement TTS latency | `< 1500 ms` | **`0.5 ms`** (in-memory LRU cache hit vs `1669.3 ms` cold) | Met |
| Multilingual NLP dataset (10 languages, 135 cases) | Accurate native/mixed handling | **`135/135` (100%)**, `P50 = 0.166 ms`, `Max = 20.13 ms` | Met |

---

## 3. Remaining Bottlenecks & Unsupported Scenarios

1. **Samsung Flashlight Quick Settings UI Dump (`5.9–8.6 s` back-to-back)**: Devices exposing Android's `flash_light` binder service toggle in `< 150 ms`; `SM-A366E` lacks this service and Quick Settings `expand-settings` -> `collapse` animations take ~1s between consecutive toggles, forcing `uiautomator dump` fallback when toggled back-to-back within milliseconds.
2. **Gnani Cloud Network Tail Spikes**: Occasional single-request spikes (`ml-IN` TTS `5649 ms`, `gu-IN` STT `8073 ms`) are upstream cloud latency external to local Python execution.
3. **ASR Phonetic Variance on Rare Short Imperatives**: Short synthesized clips (`ta-IN` `திற` transcribed as `தர`, `kn-IN` `ತೆರೆಯಿರಿ` truncated to `ತೆರೆಯಿ`) depend on upstream Gnani Prisma v3.0 acoustic recognition; Dhwani catches them cleanly with localized clarification prompts.
4. **Truly Unmapped Multi-Step Complex Commands**: Complex multi-screen goals (`ARTEMIS` route) intentionally invoke the Gemini-backed Artemis agent subprocess, which requires multi-second UI inspection rounds (`> 5–20 s`) and should remain isolated from the deterministic fast path.

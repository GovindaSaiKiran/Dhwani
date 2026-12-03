# Dhwani MEOW Wake Word Verification & Performance Report

## 1. Automated Pytest Suite Summary
- **Full Regression Suite (`python -m pytest tests -q`)**: **`170 passed in 28.32s`** (`0` failures, `0` skipped — preserves all `165` prior tests + adds `5` comprehensive wake-word suite tests in [tests/test_wake_word.py](../tests/test_wake_word.py)).

| Test Function | Verified Scenarios | Result |
| :--- | :--- | :---: |
| `test_configurable_wake_word_prefix_isolation_and_preservation` | Default `meow`, custom `DHWANI_WAKE_WORD=buddy`, Telugu/vocative Pattern A (`"మ్యావ్"`, `"Hey Meow!"`), Pattern B (`"Meow, open WhatsApp."`, `"Meow వాట్సాప్ తెరువు"`), and command body preservation (`"open YouTube and play meow song"` untouched). | PASS |
| `test_wake_word_voice_state_machine_full_lifecycle` | Full transition graph `WAKE_WORD_STANDBY -> WAKE_WORD_DETECTED -> LISTENING -> RECORDING -> ENDPOINT_DETECTED -> TRANSCRIBING -> UNDERSTANDING -> EXECUTING -> VERIFYING -> SPEAKING -> WAKE_WORD_STANDBY -> DISABLED -> IDLE`. | PASS |
| `test_local_spotter_rejects_low_confidence_and_handles_auto_flush` | Low-confidence (`0.31`) suppression, grammar validation (`meow`, `[unk]`), and real Vosk model silent non-triggering. | PASS |
| `test_pattern_a_and_pattern_b_handoff_tts_isolation_and_standby_loop` | E2E Pattern A (`"Meow"` -> `"చెప్పండి, వింటున్నాను."` -> `"వాట్సాప్ తెరువు"`), Pattern B (`"Meow open Chrome"` -> opens Chrome), mic OFF (`False`) during all TTS playbacks, clean return to standby, and clean disable shutdown. | PASS |
| `test_wake_word_failure_and_webui_controls` | `mic_unavailable` safe exit without busy-looping, `/api/wake_word/status` (`wake_word_mode=False` at startup), HTML `#btnWakeWord` + `MEOW` badge, `/api/wake_word/enable`, and `/api/wake_word/disable` (`cancel_active_task=False`). | PASS |

## 2. Real Microphone Standby & Streaming Benchmark ([tools/eval_wake_word_mic.py](../tools/eval_wake_word_mic.py))

### Host Hardware Standby Telemetry (`Realtek Microphone Array`, Windows 11, Python 3.14.7)
- **Model Load Time** (`vosk-model-small-en-in-0.4`): **`318.36 – 463.68 ms`**
- **Memory Footprint (RSS)**: `32.32 MB` baseline -> `127.72 MB` loaded (`+95.41 MB` delta)
- **Microphone Initialization Latency**: **`141.23 – 186.67 ms`**
- **Standby CPU Usage (2.19s live ambient capture)**: **`2.14% – 2.15%`**
- **Live Room Ambient False Positives**: **`0`**
- **Resource Recovery on Disable**: `mic_released_cleanly = True` (`_capture_lock` released)

### Streaming Accuracy & Pattern B Audio Handoff
Evaluated without manual EOF flushing across synthesized Indian-English & Telugu utterances (with quiet `0.3x` volume, moderate `RMS=120` background noise, and phonetic/casual distractors):
- **Positives Detected**: **`6 / 6`** (`0.0%` missed rate: normal `"Meow"`, quiet `0.3x`, noisy `RMS=120`, Telugu-accented `"Meow"`, `"Hey Meow"`, `"Meow, open WhatsApp"`).
- **False Positives on Negatives**: **`0 / 5`** (`0.0%` false-positive rate across `"Now open WhatsApp"`, `"Maya open calendar"`, `"Hello how are you doing today"`, `"Open YouTube and search Telugu songs"`, Telugu `"నేను ఈరోజు బాగున్నాను"`).
- **Streaming Chunk Inference Latency (P50)**: **`10.51 – 10.92 ms`** per 100ms frame.
- **Pattern B E2E Audio Handoff (`pos_pattern_b.wav` -> `AudioManager.monitor_wake_word_or_command` -> Gnani Prisma v3.0 STT)**:
  - Captured seamlessly in `pattern="B"` (`1.25s` WAV) when `"open WhatsApp"` followed cleanly without extended pause -> Gnani STT decoded **`"Open WhatsApp"`** cleanly (`2493 ms`, zero word clipping).

## 3. Known Honest Limitations
- **Pattern A vs Pattern B Timing Boundary**: On synthetic TTS where an artificial `>450ms` comma pause follows `"Meow"`, Vosk finalizes `"Meow"` via the 400ms trailing-silence flush (entering Pattern A `"చెప్పండి, వింటున్నాను."` prompt) rather than Pattern B; when post-wake words begin within the continuation window, Pattern B captures the combined utterance seamlessly without interrupting speech.
- **Out-of-Vocabulary Custom Wake Words**: Custom words via `DHWANI_WAKE_WORD` that exist inside `vosk-model-small-en-in-0.4` receive full Kaldi phoneme paths; rare non-English custom wake words absent from the small English-India acoustic lexicon (`find_word == -1`) require adding an ONNX/Vosk acoustic model carrying those phonemes for reliable hardware standby spotting.
- **Standby Live Testing Scope**: Live laptop microphone capture verified hardware init (`141–187 ms`), CPU (`2.1%`), clean release, and `0` quiet-room ambient triggers; spoken multi-variant accuracy matrix used Gnani TTS Indian-English & Telugu waveforms injected chunk-by-chunk into the recognizer/stream harness.

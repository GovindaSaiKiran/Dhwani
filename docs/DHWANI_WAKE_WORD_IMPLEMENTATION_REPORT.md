# Dhwani MEOW Wake Word Implementation Report

## 1. Architecture Summary
Dhwani now supports explicit **Meow Wake Word Mode** built cleanly onto existing audio/voice infrastructure without duplicating microphone streams or creating a separate NLP/conversation engine:

| Component | File | Changes Implemented |
| :--- | :--- | :--- |
| **Configuration** | [dhwani/config.py](../dhwani/config.py) | Added `WAKE_WORD` (`DHWANI_WAKE_WORD`, default `"meow"`), `WAKE_WORD_SENSITIVITY` (`DHWANI_WAKE_WORD_SENSITIVITY`, default `0.65`), `WAKE_WORD_MODEL_DIR` (`.models/vosk-model-small-en-in-0.4`), `get_wake_word()`, and `get_wake_word_sensitivity()`. |
| **Offline Wake Detector & Prefix Isolator** | [dhwani/wake_word.py](../dhwani/wake_word.py) | Created `LocalWakeWordSpotter` using `vosk` (`KaldiRecognizer` grammar mode with dynamic `vosk_model_find_word` vocabulary check + 55 conversational distractor tokens + `"[unk]"`, adaptive RMS pre-gate, streaming `PartialResult` + 400ms trailing-silence `flush()`, and cooldown) plus `strip_wake_word_prefix()` (isolates Pattern A/B prefixes in English/Telugu/Hindi without altering legitimate body words). |
| **Audio Standby & Pattern A/B Handoff** | [dhwani/audio_capture.py](../dhwani/audio_capture.py) | Extracted shared `_open_input_stream()` and `_finalize_wav()`, added `WakeCaptureResult` and `AudioManager.monitor_wake_word_or_command()` keeping standby audio in an ephemeral 0.4s RAM ring buffer, seamlessly distinguishing Pattern A (`"Meow"` + pause) from Pattern B (`"Meow, open WhatsApp"`) on the SAME open microphone stream without clipping post-wake words. |
| **Voice State Machine** | [dhwani/voice_state.py](../dhwani/voice_state.py) | Added `VoiceState.DISABLED`, `VoiceState.WAKE_WORD_STANDBY`, and `VoiceState.RECOVERING` with full bidirectional transitions across standby -> detected -> listening -> recording -> transcribing -> understanding -> executing -> verifying -> speaking -> standby. |
| **Voice Session Lifecycle & TTS Suppression** | [dhwani/voice_session.py](../dhwani/voice_session.py) | Replaced hardcoded `"Vinda"` regexes with configurable `strip_wake_word_prefix`; implemented `_wake_word_worker()`, `disable_wake_word_mode(cancel_active_task=False)`, and shared `_process_captured_audio()`; enforces half-duplex `HalfDuplexGate` so TTS never triggers standby recognition; returns cleanly to `WAKE_WORD_STANDBY` after speaking. |
| **Localized Wake Prompts** | [dhwani/acknowledgements.py](../dhwani/acknowledgements.py) | Refined `wake_prompt` (`te-IN`: `"చెప్పండి, వింటున్నాను."`, `en-IN`: `"Yes, I'm listening."`). |
| **WebUI Wake Word Controls & Events** | [web_ui.py](../web_ui.py) | Added `#wakeWordBar`, `#btnWakeWord`, `#wakeMicDot`, `#wakeWordStatusText`, `wake_word_state` Socket.IO live status updates, `/api/wake_word/enable`, `/api/wake_word/disable`, `/api/wake_word/status`, and `wake_word_mode` on `/api/listen`. Never enables microphone automatically at startup. |
| **Pipeline Registry Key Priority Fix** | [dhwani/pipeline.py](../dhwani/pipeline.py) | Fixed `_execute_fast_path` `OPEN_APP` lookup to prefer `app_key` before display label (`app_name`) when resolved via `APP_REGISTRY`. |

## 2. Dependencies Added & Verified
- Installed `vosk==0.3.45` (`srt==3.5.3`, `tqdm==4.70.1`) on Windows Python `3.14.7`.
- Downloaded & verified local offline Indian-English model `vosk-model-small-en-in-0.4` into `.models/vosk-model-small-en-in-0.4` (no network/cloud STT used during standby listening).

## 3. Setup & Configuration Instructions
1. Default configuration requires no extra setup (uses `DHWANI_WAKE_WORD=meow` and `.models/vosk-model-small-en-in-0.4`).
2. To customize wake word or sensitivity in `.env` or environment:
   ```env
   DHWANI_WAKE_WORD=meow
   DHWANI_WAKE_WORD_SENSITIVITY=0.65
   ```
3. Start WebUI (`python web_ui.py`), click **`🐱 Wake Word (MEOW): OFF`** to engage local standby, say `"Meow"` -> pause -> command (Pattern A) or `"Meow, open WhatsApp"` (Pattern B), and click **`Disable`** at any time to release microphone resources cleanly.

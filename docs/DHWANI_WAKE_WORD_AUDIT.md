# Dhwani Wake Word Architecture Audit (Checkpoint 1)

## 1. Existing Implementation Inspected
Inspected [voice_commander.py](../voice_commander.py), [gnani_bridge.py](../gnani_bridge.py), [dhwani/voice_session.py](../dhwani/voice_session.py), [dhwani/audio_capture.py](../dhwani/audio_capture.py), [dhwani/voice_state.py](../dhwani/voice_state.py), [dhwani/config.py](../dhwani/config.py), [dhwani/pipeline.py](../dhwani/pipeline.py), and [web_ui.py](../web_ui.py).

### Findings on Previous "Vinda" Wake-Word Code
1. **Stale Legacy Name (`Vinda`)**:
   - `voice_commander.py` lines 889–925, 1498–1780 define `WAKE_WORD_PATTERN` and `extract_wake_word(text, wake_word="vinda")` hardcoded to `"vinda"` + variants (`winda`, `binda`, `govinda`, `window`, etc.).
   - `dhwani/voice_session.py` lines 27–63 duplicate a separate regex `_WAKE_WORD_RE` / `_WAKE_EMBEDDED_RE` hardcoded to `"vinda"` / Telugu `"విందా"`, and `_continuous_worker` logs `"Say 'Vinda' + command"` and `"Wake word 'Vinda' detected"`.
   - `web_ui.py` retains orphaned CSS `.vinda-icon` (lines 1032–1065), inline stop regexes matching `(?:vinda|winda|binda)` (lines 2751, 3638), and `[WakeWord]` log filtering (line 256).
2. **Not Connected to WebUI & Privacy/Cloud Issue**:
   - `/api/listen` in [web_ui.py](../web_ui.py) passes `continuous=False` (or `conversation_mode=True` without wake word). **Wake Word Mode is NOT exposed anywhere in the WebUI.**
   - Even inside `_continuous_worker` (`voice_session.py:491-522`), there is **no local wake-word detector**: it opens a `no_speech_timeout_s=3.0` VAD recording loop, records EVERY spoken ambient phrase to WAV, uploads EVERY ambient sentence to **Gnani Cloud STT (`transcribe_audio_detailed`)**, and only THEN runs `extract_wake_word(transcript)` in Python text! That continuously sends background room audio to cloud STT, wastes API calls/latency, and clips continuous speech if a 3.0s boundary splits an utterance.
3. **Voice State Machine Gaps ([dhwani/voice_state.py](../dhwani/voice_state.py))**:
   - Missing explicit `DISABLED`, `WAKE_WORD_STANDBY`, and `RECOVERING` states requested for full wake-word lifecycle transitions (`DISABLED -> WAKE_WORD_STANDBY -> WAKE_WORD_DETECTED -> LISTENING -> RECORDING -> ENDPOINT_DETECTED -> TRANSCRIBING -> UNDERSTANDING -> EXECUTING -> SPEAKING -> WAKE_WORD_STANDBY`).
4. **Audio Capture & Pattern B Gaps ([dhwani/audio_capture.py](../dhwani/audio_capture.py))**:
   - `AudioManager.record_utterance()` starts an independent `sd.InputStream` from silence/pre-roll, with no rolling handoff buffer to preserve post-wake words (`"Meow, open WhatsApp"`) without clipping.
   - `HalfDuplexGate` and `_capture_lock` already provide thread-safe single-mic ownership and post-TTS suppression (`post_tts_guard_s=0.30s`), which should be reused cleanly rather than creating a second microphone listener.
5. **Runtime Environment Compatibility Check (`Python 3.14.7`, Windows 11)**:
   - Verified installed: `sounddevice 0.5.6`, `soundfile 0.14.0`, `numpy 2.5.2`, Realtek Microphone Array (`44100/48000 Hz`).
   - Checked Windows `System.Speech`: `0` installed desktop SAPI recognizers (`SAPI_RECS=0`).
   - Checked `openwakeword`, `pocketsphinx`, `vosk`, `webrtcvad`, `pvporcupine`: none currently installed; `vosk 0.3.45` is verified wheel-compatible on Windows Python 3.14 (`--dry-run` resolved cleanly) and supports local CPU offline grammar-constrained keyword spotting (`KaldiRecognizer` with JSON grammar for configurable `DHWANI_WAKE_WORD` such as `"meow"`).

## 2. Target Architecture
- Replace scattered hardcoded `"Vinda"` regexes with centralized `DHWANI_WAKE_WORD` (`default="meow"`) + sensitivity settings in [dhwani/config.py](../dhwani/config.py).
- Create reusable [dhwani/wake_word.py](../dhwani/wake_word.py) implementing:
  - Local offline **Vosk grammar-constrained wake-word recognizer** (using Indian English small acoustic model `vosk-model-small-en-in-0.4`, keeping all standby audio 100% local in RAM and discarding standby buffers cleanly after detection decisions).
  - Real-time rolling ring-buffer handoff so **Pattern A** (`"Meow"` -> pause -> ack -> command) and **Pattern B** (`"Meow, open WhatsApp"`) work without clipping words right after `"Meow"`.
  - Clean prefix stripper (`strip_wake_word_prefix`) separate from NLP/intent extraction so `"Meow"` never turns into an Android action.
- Integrate into [dhwani/voice_state.py](../dhwani/voice_state.py), [dhwani/audio_capture.py](../dhwani/audio_capture.py), [dhwani/voice_session.py](../dhwani/voice_session.py), and [web_ui.py](../web_ui.py) with explicit Wake Word Mode UI controls, active mic indicator, half-duplex TTS self-trigger suppression, and separate task cancellation control.

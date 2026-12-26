"""Local, configurable Wake-Word Spotter and Prefix Isolator for Dhwani (default: 'meow')."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import threading
import time
from typing import Any

import numpy as np

from dhwani.config import WAKE_WORD_MODEL_DIR, get_wake_word, get_wake_word_sensitivity


_INDIC_WAKE_VARIANTS: dict[str, list[str]] = {
    "meow": [
        "meow", "mew", "miaow", "miao", "miyaw", "meaw", "mayow", "myao",
        "మ్యావ్", "మియావ్", "మీయావ్", "మ్యావు", "మియావు",
        "म्याऊ", "म्याव", "म्याऊं", "मियाऊ",
        "மியாவ்", "மியாவு",
        "ಮಿಯಾವ್", "ಮ್ಯಾವ್",
        "മ്യാവു", "മ്യാവ്",
        "মিউ", "ম্যাও",
        "મ્યાઉં", "મ્યાવ",
        "ਮਿਆਊਂ", "ਮਿਆਊ",
    ],
    "chinna": [
        "chinna", "china", "chinnu", "cheena", "chenna",
        "చిన్న", "చిన్నా", "చిన్ను",
        "चिन्ना", "चिन्न", "चिन्नू",
        "சின்னா", "சின்ன",
        "ಚಿನ್ನಾ", "ಚಿನ್ನ",
        "ചിന്ന",
        "চিন্না",
        "ચિન્ના",
        "ਚਿੰਨਾ",
    ],
}

_ACOUSTIC_PHONETIC_COUSINS: dict[str, list[str]] = {
    "meow": ["meow", "mew"],
    "chinna": [
        "chinna", "china", "chinnu", "cheena", "chenna",
    ],
}

# Common conversational & phonetic-neighbor distractors in Vosk English-India lexicon
# so ambient speech decodes into distractors/[unk] instead of being forced onto 'meow'.
_GRAMMAR_DISTRACTORS: tuple[str, ...] = (
    "now", "how", "maya", "mayo", "me", "my", "no", "know", "new", "you", "your",
    "hello", "hi", "hey", "ok", "okay", "are", "is", "was", "doing", "today", "good",
    "morning", "evening", "what", "when", "where", "why", "who", "please", "thank",
    "thanks", "sorry", "yes", "stop", "cancel", "wait", "open", "close", "call",
    "send", "check", "show", "play", "search", "battery", "phone", "settings",
    "youtube", "whatsapp", "calendar", "time", "the", "a", "an", "in", "on", "to", "and",
)

_VOCATIVE_PREFIX = r"(?:hey|hi|ok|okay|hello|oye|హే|అరే|अरे|सुनो)\s+"


def get_wake_word_variants(wake_word: str | None = None) -> list[str]:
    """Return lowercase canonical + speaking variants for the configured wake word."""
    ww = get_wake_word(wake_word)
    out = [ww]
    if ww in _INDIC_WAKE_VARIANTS:
        for v in _INDIC_WAKE_VARIANTS[ww]:
            low = v.strip().lower()
            if low and low not in out:
                out.append(low)
    return out


def strip_wake_word_prefix(transcript: str, wake_word: str | None = None) -> tuple[bool, str]:
    """Check whether transcript begins with the configured wake word and strip ONLY the trigger prefix.

    - Supports Pattern A ('Meow' -> (True, '')) and Pattern B ('Meow, open WhatsApp' -> (True, 'open WhatsApp')).
    - Preserves legitimate command tokens containing wake-word words AFTER the prefix
      (e.g. 'open YouTube and play meow song' -> (False, 'open YouTube and play meow song');
      'Meow play meow song' -> (True, 'play meow song')).
    """
    if not transcript or not transcript.strip():
        return False, ""

    clean = transcript.strip()
    variants = get_wake_word_variants(wake_word)
    alt = "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))

    # Leading match (optionally preceded by polite vocative like 'hey'/'ok')
    lead_re = re.compile(
        rf"^\s*(?:{_VOCATIVE_PREFIX})?(?:{alt})(?=$|[\s,.:;!?'\-\u200c\u200d])[\s,.:;!?'\-]*",
        re.IGNORECASE | re.UNICODE,
    )
    m = lead_re.match(clean)
    if m:
        rest = re.sub(r"^[\s,.:;!?'\-]+", "", clean[m.end():]).strip()
        return True, rest

    return False, clean


@dataclass
class WakeDetectionEvent:
    """Structured wake-word activation event."""

    detected: bool
    wake_word: str
    matched_text: str = ""
    confidence: float = 0.0
    latency_ms: float = 0.0
    source: str = "vosk_local"
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected": self.detected,
            "wake_word": self.wake_word,
            "matched_text": self.matched_text,
            "confidence": round(float(self.confidence), 3),
            "latency_ms": round(float(self.latency_ms), 2),
            "source": self.source,
            "reason": self.reason,
        }


_MODEL_LOCK = threading.Lock()
_CACHED_MODELS: dict[str, Any] = {}


def load_vosk_model(model_dir: Path | str = WAKE_WORD_MODEL_DIR) -> Any:
    """Load cached local Vosk acoustic model (never makes network requests)."""
    key = str(Path(model_dir).resolve())
    with _MODEL_LOCK:
        if key in _CACHED_MODELS:
            return _CACHED_MODELS[key]
        import vosk
        vosk.SetLogLevel(-1)
        if not Path(model_dir).exists():
            raise FileNotFoundError(
                f"Local wake-word acoustic model directory not found: {model_dir}. "
                "Download 'vosk-model-small-en-in-0.4' into .models/ to enable local offline detection."
            )
        model = vosk.Model(str(model_dir))
        _CACHED_MODELS[key] = model
        return model


class LocalWakeWordSpotter:
    """Lightweight offline CPU grammar-constrained wake-word spotter.

    Privacy & Accuracy Guarantees:
    - Audio chunks stay strictly in local RAM and are never persisted or streamed to cloud STT.
    - Uses Kaldi grammar mode constrained tightly to the configured wake word + '[unk]' so casual
      ambient speech decodes to '[unk]' rather than false-triggering.
    - Supports dynamic configurable DHWANI_WAKE_WORD and sensitivity [0.1, 1.0].
    """

    def __init__(
        self,
        wake_word: str | None = None,
        sensitivity: float | None = None,
        sample_rate: int = 16000,
        model_dir: Path | str = WAKE_WORD_MODEL_DIR,
        recognizer_factory: Any = None,
    ):
        self.wake_word = get_wake_word(wake_word)
        self.sensitivity = get_wake_word_sensitivity(sensitivity)
        self.sample_rate = int(sample_rate)
        self.model_dir = Path(model_dir)
        self._recognizer_factory = recognizer_factory

        # Threshold tuned by sensitivity: sensitivity=0.65 -> min_conf=0.58; higher sens -> lower threshold
        self.min_confidence = max(0.35, min(0.92, 0.94 - 0.55 * self.sensitivity))
        self.min_rms = max(20.0, 75.0 - 55.0 * self.sensitivity)

        self._model = None
        self._recognizer = None
        self._active_vocab: list[str] = []
        self._partial_hits = 0
        self._speech_chunk_streak = 0
        self._quiet_after_speech = 0
        self._bg_rms = self.min_rms
        self._cal_rms: list[float] = []
        self._bg_calibrated = False
        self._prev_rms = 0.0
        self._last_trigger_mono = 0.0
        self._lock = threading.Lock()

        self._init_recognizer()

    def _build_grammar_vocab(self, model: Any | None) -> list[str]:
        candidates = list(_ACOUSTIC_PHONETIC_COUSINS.get(self.wake_word, [self.wake_word]))
        # Split multi-word custom wake words safely or keep individual tokens if in vocab
        vocab: list[str] = []
        find_word = getattr(model, "vosk_model_find_word", None) if model is not None else None
        for item in candidates:
            toks = [t.strip().lower() for t in item.split() if t.strip()]
            if find_word is not None:
                if all(find_word(t) != -1 for t in toks):
                    vocab.append(" ".join(toks))
            else:
                vocab.append(" ".join(toks))
        if not vocab and find_word is None:
            vocab.append(self.wake_word)
        if not vocab:
            # Fallback to raw word if user configured a custom word not in Indian English small lexicon
            vocab.append(self.wake_word)

        # Include polite greetings joined ONLY with the wake word (never standalone 'hey'/'ok'!)
        base_items = list(vocab)
        for prefix in ("hey", "ok", "okay"):
            if find_word is None or find_word(prefix) != -1:
                for bw in base_items:
                    if find_word is None or all(find_word(t) != -1 for t in bw.split()):
                        vocab.append(f"{prefix} {bw}")

        # Add competing conversational & phonetic-neighbor distractors so casual speech rejects safely
        for d in _GRAMMAR_DISTRACTORS:
            if d == self.wake_word:
                continue
            if find_word is None or find_word(d) != -1:
                vocab.append(d)

        vocab.append("[unk]")
        return list(dict.fromkeys(vocab))

    def _init_recognizer(self) -> None:
        if self._recognizer_factory is not None:
            self._active_vocab = self._build_grammar_vocab(None)
            self._recognizer = self._recognizer_factory(self.sample_rate, json.dumps(self._active_vocab))
            return

        import vosk
        self._model = load_vosk_model(self.model_dir)
        self._active_vocab = self._build_grammar_vocab(self._model)
        self._recognizer = vosk.KaldiRecognizer(self._model, float(self.sample_rate), json.dumps(self._active_vocab))
        if hasattr(self._recognizer, "SetWords"):
            self._recognizer.SetWords(True)
        if hasattr(self._recognizer, "SetPartialWords"):
            self._recognizer.SetPartialWords(True)

    @property
    def active_grammar(self) -> list[str]:
        return list(self._active_vocab)

    def reset(self) -> None:
        with self._lock:
            self._partial_hits = 0
            self._speech_chunk_streak = 0
            self._quiet_after_speech = 0
            if self._recognizer is not None and hasattr(self._recognizer, "Reset"):
                self._recognizer.Reset()

    def feed_chunk(self, pcm_int16: np.ndarray, cooldown_s: float = 1.2) -> WakeDetectionEvent | None:
        """Process one local 16kHz mono int16 audio chunk. Discards standby state after decision."""
        t0 = time.perf_counter()
        if pcm_int16 is None or len(pcm_int16) == 0:
            return None

        now_mono = time.monotonic()
        if (now_mono - self._last_trigger_mono) < cooldown_s:
            return None

        arr = np.asarray(pcm_int16, dtype=np.int16).reshape(-1)
        rms = float(np.sqrt(np.mean(arr.astype(np.float32) ** 2)))

        with self._lock:
            # Initial 3-chunk ambient floor calibration so Bluetooth/room hiss (e.g. 115 RMS) doesn't lock speech open
            if not self._bg_calibrated and rms > 0.0:
                if rms < max(self.min_rms * 4.0, 260.0):
                    self._cal_rms.append(rms)
                    if len(self._cal_rms) >= 3:
                        self._bg_rms = float(np.median(self._cal_rms))
                        self._bg_calibrated = True
                else:
                    self._bg_calibrated = True

            # Update background EMA on steady low-level room/Bluetooth AGC noise (even after initial warmup!)
            is_steady_noise = rms > 0.0 and rms < 280.0 and (self._prev_rms == 0.0 or abs(rms - self._prev_rms) < 85.0)
            self._prev_rms = rms
            if (rms > 0.0 and rms < max(self.min_rms * 2.5, self._bg_rms * 1.55 + 20.0, 220.0) and self._speech_chunk_streak < 8) or (
                is_steady_noise and self._partial_hits == 0
            ):
                self._bg_rms = 0.85 * self._bg_rms + 0.15 * rms

            quiet_gate = max(self.min_rms, self._bg_rms * 1.65 + 25.0)
            if rms < quiet_gate:
                if self._speech_chunk_streak > 0:
                    self._quiet_after_speech += 1
                    # Feed quiet tail into recognizer and auto-flush after ~300ms silence
                    self._recognizer.AcceptWaveform(arr.tobytes())
                    if self._quiet_after_speech >= 3:
                        ev = self._flush_unlocked(cooldown_s=cooldown_s)
                        if ev is not None:
                            return ev
                        self._speech_chunk_streak = 0
                        self._quiet_after_speech = 0
                return None

            self._speech_chunk_streak += 1
            self._quiet_after_speech = 0
            # Prevent perpetual buffer growth under noisy mics: flush every ~3.5s if no trigger yet
            if self._speech_chunk_streak >= 35:
                ev = self._flush_unlocked(cooldown_s=cooldown_s)
                if ev is not None:
                    return ev
                self._speech_chunk_streak = 0

            raw_bytes = arr.tobytes()
            is_final = bool(self._recognizer.AcceptWaveform(raw_bytes))

            if is_final:
                payload = json.loads(self._recognizer.Result() or "{}")
                self._partial_hits = 0
                txt = str(payload.get("text") or "").strip().lower()
                if not txt or txt == "[unk]":
                    return None
                has_wake, _ = strip_wake_word_prefix(txt, wake_word=self.wake_word)
                if not has_wake:
                    # Also allow direct match against acoustic cousins in grammar (e.g. 'mew')
                    words_in_txt = [w for w in txt.split() if w != "[unk]"]
                    cousins = set(_ACOUSTIC_PHONETIC_COUSINS.get(self.wake_word, [self.wake_word]))
                    has_wake = any(w in cousins for w in words_in_txt)
                if not has_wake:
                    return None

                words_meta = payload.get("result") or []
                confs = [float(w.get("conf", 1.0)) for w in words_meta if str(w.get("word", "")).lower() != "[unk]"]
                eff_conf = max(confs) if confs else 0.78
                req_conf = min(self.min_confidence, 0.45) if any(p in txt for p in ("hey ", "ok ", "okay ")) else self.min_confidence
                if eff_conf < req_conf:
                    return None

                print(f"[WakeWord] Detected '{txt}' (conf={eff_conf:.2f}, target={self.wake_word})")

                self._last_trigger_mono = time.monotonic()
                if hasattr(self._recognizer, "Reset"):
                    self._recognizer.Reset()
                return WakeDetectionEvent(
                    detected=True,
                    wake_word=self.wake_word,
                    matched_text=txt,
                    confidence=eff_conf,
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    source="vosk_final",
                    reason=f"Detected '{txt}' (conf={eff_conf:.2f} >= {self.min_confidence:.2f})",
                )

            # Check fast PartialResult to catch Pattern A & Pattern B ("Meow, open WhatsApp") mid-stream
            # Strip trailing [unk] tokens first so "meow [unk]" still triggers right away!
            part_payload = json.loads(self._recognizer.PartialResult() or "{}")
            p_txt = str(part_payload.get("partial") or "").strip().lower()
            p_clean_toks = [t for t in p_txt.split() if t != "[unk]"]
            p_clean = " ".join(p_clean_toks)
            if p_clean:
                has_p_wake, _ = strip_wake_word_prefix(p_clean, wake_word=self.wake_word)
                p_tokens = [t for t in p_clean_toks if t not in {"hey", "ok", "okay"}]
                cousins = set(_ACOUSTIC_PHONETIC_COUSINS.get(self.wake_word, [self.wake_word]))
                if has_p_wake or (p_tokens and p_tokens[0] in cousins):
                    self._partial_hits += 1
                    has_voc_prefix = p_clean_toks[0] in {"hey", "ok", "okay"} and len(p_clean_toks) >= 2
                    if self._partial_hits >= (1 if has_voc_prefix else 2):
                        print(f"[WakeWord] Partial hit '{p_clean}' (target={self.wake_word})")
                        self._last_trigger_mono = time.monotonic()
                        self._partial_hits = 0
                        if hasattr(self._recognizer, "Reset"):
                            self._recognizer.Reset()
                        return WakeDetectionEvent(
                            detected=True,
                            wake_word=self.wake_word,
                            matched_text=p_clean,
                            confidence=0.84,
                            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                            source="vosk_partial",
                            reason=f"Streaming partial hit '{p_clean}'",
                        )
                else:
                    self._partial_hits = 0
            else:
                self._partial_hits = 0

        return None

    def _flush_unlocked(self, cooldown_s: float = 1.2) -> WakeDetectionEvent | None:
        now_mono = time.monotonic()
        if (now_mono - self._last_trigger_mono) < cooldown_s:
            return None
        if self._recognizer is None or not hasattr(self._recognizer, "FinalResult"):
            return None
        payload = json.loads(self._recognizer.FinalResult() or "{}")
        self._partial_hits = 0
        txt = str(payload.get("text") or "").strip().lower()
        if not txt or txt == "[unk]":
            return None
        has_wake, _ = strip_wake_word_prefix(txt, wake_word=self.wake_word)
        cousins = set(_ACOUSTIC_PHONETIC_COUSINS.get(self.wake_word, [self.wake_word]))
        if not has_wake:
            words_in_txt = [w for w in txt.split() if w != "[unk]"]
            has_wake = bool(words_in_txt and words_in_txt[0] in cousins)
        if not has_wake:
            return None
        words_meta = payload.get("result") or []
        confs = [float(w.get("conf", 1.0)) for w in words_meta if str(w.get("word", "")).lower() in cousins]
        eff_conf = max(confs) if confs else 0.78
        if eff_conf < self.min_confidence:
            return None
        self._last_trigger_mono = time.monotonic()
        if hasattr(self._recognizer, "Reset"):
            self._recognizer.Reset()
        return WakeDetectionEvent(
            detected=True,
            wake_word=self.wake_word,
            matched_text=txt,
            confidence=eff_conf,
            latency_ms=0.0,
            source="vosk_flush",
            reason=f"Flushed '{txt}' (conf={eff_conf:.2f})",
        )

    def flush(self, cooldown_s: float = 1.2) -> WakeDetectionEvent | None:
        """Finalize any buffered recognizer tail when an utterance ends without trailing silence."""
        with self._lock:
            return self._flush_unlocked(cooldown_s=cooldown_s)

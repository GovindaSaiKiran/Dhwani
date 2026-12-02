# Dhwani — Native Indian Language Intelligence Audit

**Date:** 2026-12-01  
**Target Languages:** Telugu (`te`), Hindi (`hi`), Tamil (`ta`), Kannada (`kn`), Malayalam (`ml`), Bengali (`bn`), Marathi (`mr`), Gujarati (`gu`), Punjabi (`pa`), English (`en`), plus code-mixed Hinglish, Tenglish, Tanglish, Kanglish, Manglish, Banglish, Minglish.

---

## 1. Root Causes Identified in Baseline Language Pipeline

Running `python tools/eval_multilingual.py` across a 133-case natural & colloquial evaluation set exposed the baseline intent accuracy at **93/133 (69.9%)**, with severe gaps in everyday spoken phrasings:

| Language | Baseline Score | Confirmed Root Causes |
|---|---|---|
| **English (`en`)** | `7/13` (53.8%) | Rigid `lower in {...}` checks failed on `"Open WhatsApp please"`, `"Go home please"`, `"Take screenshot please"`, `"Could you open settings please"`, and alternate word order (`"Turn flashlight on"`, `"Turn flashlight off"`). `resolve_app_from_registry("whatsapp please")` failed because `"please"` stayed in the extracted app token. |
| **Hindi (`hi`) & Hinglish** | `10/18` (55.6%) | False `SEND_WHATSAPP` trigger: `^whatsapp <word> <rest>` matched `"WhatsApp kholo bhai"` (`whatsapp open bhai`) as sending a WhatsApp message `"bhai"` to contact `"open"`. Missing colloquial verbs (`खोलिए`, `जला दो`, `कम कर दो`, `जाओ`, `होम पर`), fillers (`जरा`, `bhai`, `please`), and Romanized markers (`kitni`, `hai`, `jao`). |
| **Telugu (`te`) & Tenglish** | `10/18` (55.6%) | False `SEND_WHATSAPP` trigger on `"వాట్సాప్ ఓపెన్ చేయగలవా"` (`whatsapp open చేయగలవా`). Missing polite/colloquial forms (`చేయగలవా`, `వెలిగించండి`, `తీయండి`, `వెళ్ళండి`, `వెళ్ళు`, `దయచేసి`, `vellu`, `entha undi`), and leftover Romanized postposition `ki` (`go home ki`). |
| **Tamil (`ta`) & Tanglish** | `9/14` (64.3%) | Prefix ordering bug: `ஆஃப் பண்ணு` matched inside `ஆஃப் பண்ணுங்க` leaving `ங்க`; missing `ஓபன் பண்ணுங்க`, `திறங்க`, `போ`, `கூட்டு`, plus real Gnani ASR phonetic substitutions (`தெர` / `தர` for `திற`). |
| **Marathi (`mr`)** | `8/12` (66.7%) | Devanagari tie-breaker misclassified `होमवर जा` and `बॅटरी किती आहे` as Hindi (`hi`). Missing `फ्लॅशलाइट`, `व्हॉल्यूम`, `सुरू करा`, `कमी करा`, `होमवर`. |
| **Bengali (`bn`)** | `9/12` (75.0%) | Root match on `হোম` left inflectional `ে` in `হোমে যাও`; missing `ওপেন করুন`, `যাও`. |
| **Kannada (`kn`), Malayalam (`ml`), Gujarati (`gu`), Punjabi (`pa`)** | `10/12`, `10/12`, `10/11`, `10/11` | Missing colloquial navigation verbs (`ಹೋಗು`, `ಜಾಸ್ತಿ ಮಾಡು`, `ഓപ്പൺ ആക്കൂ`, `ഹോമിൽ പോകൂ`, `હોમ પર જાઓ`, `ਹੋਮ ਤੇ ਜਾਓ`) and live Punjabi ASR variant (`ਸੈਟਿੰਗਸ` vs `ਸੈਟਿੰਗਜ਼`). |
| **Ambiguous / Fallback Routing** | Routed to `ARTEMIS` | Unrecognized 3+-word native utterances (`"హలో ఎలా ఉన్నావు"`, `"कुछ भी कर दो यार"`, plus all unmapped polite commands) fell through to `COMPLEX_TASK -> ARTEMIS`, triggering 15–40s LLM subprocess runs. |

---

## 2. Layered NLP Architecture Implemented

1. **Script & Language Identification (`dhwani/language.py`)**: Character-range script detection with expanded Marathi Devanagari disambiguation (`किती`, `होमवर`, `व्हॉल्यूम`, `फ्लॅशलाइट`, `बॅटरी`, `सेटिंग्ज`, `सुरू करा`) and expanded Hinglish/Tenglish/Tanglish/Kannada/Malayalam/Bengali/Marathi Romanized markers.
2. **Preserve Original Text + Unicode NFC**: Zero-width chars (`\u200c`, `\u200d`, `\ufeff`) and outer punctuation stripped cleanly while `original_text` is never mutated.
3. **Deterministic Normalization**: Maps app names (with real ASR spelling variants such as Punjabi `ਸੈਟਿੰਗਸ`), device nouns (`ফ্ল্যাশলাইট`, `फ्लॅशलाइट`, `व्हॉल्यूम`), inflected locatives (`হোমে`, `होमवर`, `ഹോമിൽ`), and colloquial verbs longest-match-first, safely cleaning polite particles (`please`, `bhai`, `దయచేసి`, `जरा`, `zara`) outside message/search payloads, and converting SOV -> SVO.
4. **Intent Extraction & Validation (`dhwani/intent.py`)**:
   - Guards `SEND_WHATSAPP` shorthand against action verbs (`open`, `kholo`, `please`, etc.).
   - Flexible word-order patterns for fast-path intents (`Turn flashlight on/off`, `Open settings please`, `Go home please`).
   - Actionable-UI gate before `COMPLEX_TASK` so conversational/ambiguous inputs return localized `CLARIFY` in the user's detected language via `dhwani/acknowledgements.py` instead of misrouting to `ARTEMIS`.
5. **Recognition vs NLP Diagnostics (`dhwani/voice_session.py`)**: Stores `last_recognition_diag` with `audio_meta`, `raw_stt_transcript`, `stt_language`, `stt_status`, `recognized_language`, `normalized_transcript`, `intent`, `entities`, `execution_route`, and `error_source` (`ASR`, `NLP`, `ADB`, `ARTEMIS`).

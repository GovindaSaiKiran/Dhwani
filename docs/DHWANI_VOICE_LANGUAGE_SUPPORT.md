# Dhwani — Voice Language Support (`gnani_bridge.py` & `dhwani/acknowledgements.py`)

## Verified Gnani.ai STT (`prisma-v3.0`) & TTS (`timbre-v3.0`) Matrix

Live roundtrip verification executed against `https://api.vachana.ai` (TTS synthesis → WAV → STT transcription):

| Language | Code | TTS (`timbre-v3.0`) | STT (`prisma-v3.0`) | Acknowledgement Bundle | Verified Roundtrip Sample |
|---|---|---|---|---|---|
| English | `en-IN` | HTTP 200 (43,564 B) | HTTP 200 | Full (17 stages) | `"Opening WhatsApp"` → `'Opening WhatsApp'` |
| Telugu | `te-IN` | HTTP 200 (61,484 B) | HTTP 200 | Full (17 stages) | `"వాట్సాప్ తెరుస్తున్నాను"` → `'వాట్సాప్ తెరుస్తున్నాను'` |
| Hindi | `hi-IN` | HTTP 200 (48,684 B) | HTTP 200 | Full (17 stages) | `"व्हाट्सऐप खोल रहा हूँ"` → `'व्हाट्सऐप खोल रहा हूँ'` |
| Tamil | `ta-IN` | HTTP 200 (35,884 B) | HTTP 200 | Full (17 stages) | `"வாட்ஸ்அப் திறக்கிறேன்"` → `'வாட்ஸ்அப் திறக்கிறேன்.'` |
| Kannada | `kn-IN` | HTTP 200 (53,804 B) | HTTP 200 | Full (17 stages) | `"ವಾಟ್ಸ್ಆ್ಯಪ್ ತೆರೆಯುತ್ತಿದ್ದೇನೆ"` → `'ವಾಟ್ಸ್ಆ್ಯಪ್ ತೆರೆಯುತ್ತಿದ್ದೇನೆ.'` |
| Malayalam | `ml-IN` | HTTP 200 (61,484 B) | HTTP 200 | Full (17 stages) | `"വാട്ട്സ്ആപ്പ് തുറക്കുന്നു"` → `'വാട്ട്സ്ആപ്പ് തുറക്കുന്നു.'` |
| Bengali | `bn-IN` | HTTP 200 (53,804 B) | HTTP 200 | Full (17 stages) | `"হোয়াটসঅ্যাপ খুলছি"` → `'হোয়াটসঅ্যাপ খুলছি।'` |
| Marathi | `mr-IN` | HTTP 200 (43,564 B) | HTTP 200 | Full (17 stages) | `"व्हॉट्सअॅप उघडत आहे"` → `'व्हॉट्सॲप उघडत आहे।'` |
| Gujarati | `gu-IN` | HTTP 200 (56,364 B) | HTTP 200 | Full (17 stages) | `"વોટ્સએપ ખોલું છું"` → `'વોટ્સએપ ખોલું છું।'` |
| Punjabi | `pa-IN` | HTTP 200 (56,364 B) | HTTP 200 | Full (17 stages) | `"ਵਟਸਐਪ ਖੋਲ੍ਹ ਰਿਹਾ ਹਾਂ"` → `'ਵਟਸਐਪ ਖੋਲ੍ਹ ਰਿਹਾ ਹਾਂ।'` |
| Odia | `or-IN` | Configured | Configured | Full (17 stages) | Preserved from initial `gnani_bridge.py` (not included in 10-lang probe) |

## Language Consistency Behavior
- `resolve_session_language()` keeps the user's selected language (or detected language when set to `Auto Detect`) active from `LISTENING` through `COMPLETED` / `FAILED` / `REJECTED` / `CANCELLED`.
- Proper English application names (e.g. `WhatsApp`, `Settings`) are preserved inside localized responses.
- Routine stage acknowledgements use deterministic templates (`dhwani/acknowledgements.py`) without calling an LLM.

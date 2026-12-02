# Dhwani — Multilingual Language Support (`dhwani/language.py`)

## Supported Languages (10 Primary + Odia)

| Code | Language | Native Script Support | Romanized / Mixed Support |
|---|---|---|---|
| `te` | Telugu | తెలుగు (`0C00–0C7F`) | Tenglish (`WhatsApp open cheyyi`, `Torch on cheyyi`) |
| `hi` | Hindi | देवनागरी (`0900–097F`) | Hinglish (`WhatsApp kholo`, `Settings on karo`) |
| `ta` | Tamil | தமிழ் (`0B80–0BFF`) | Tanglish (`YouTube open pannu`) |
| `kn` | Kannada | ಕನ್ನಡ (`0C80–0CFF`) | Romanized Kannada (`open madu`, `call madu`) |
| `ml` | Malayalam | മലയാളം (`0D00–0D7F`) | Romanized Malayalam (`thurakku`, `on akku`) |
| `bn` | Bengali | বাংলা (`0980–09FF`) | Romanized Bengali (`open koro`, `bondho koro`) |
| `mr` | Marathi | देवनागरी (`0900–097F`, lexical markers) | Romanized Marathi (`ughada`, `kara`) |
| `gu` | Gujarati | ગુજરાતી (`0A80–0AFF`) | Romanized Gujarati (`moklo`, `vadharo`) |
| `pa` | Punjabi | ਗੁਰਮੁਖੀ (`0A00–0A7F`) | Romanized Punjabi (`vadhao`, `nu`) |
| `en` | English | Latin (`A-Z`, `a-z`) | Standard & Indian English variants |
| `or` | Odia | ଓଡ଼ିଆ (`0B00–0B7F`) | Preserved from existing dictionary |

## Detection & Normalization Pipeline

1. **Language Detection (`detect_language`)**:
   - Performs Unicode script-block analysis across all Indic blocks and Latin characters.
   - Disambiguates Devanagari Hindi (`hi`) vs Marathi (`mr`) via Marathi lexical markers.
   - Identifies Romanized Indic markers (`cheyyi`, `kholo`, `pannu`, `madu`, `thurakku`, `koro`, `ughada`, etc.) even when written in the Latin alphabet, reporting mixed-language labels such as `Hinglish (hi+en)`, `Tenglish (te+en)`, and `Tanglish (ta+en)`.
   - Flags uncertain/empty/too-short inputs (`uncertain = True`) instead of fabricating certainty.

2. **Text Normalization (`normalize_command`)**:
   - Applies Unicode `NFC` normalization and strips zero-width characters (`\u200c`, `\u200d`, `\ufeff`) without corrupting Indic vowel matras.
   - Canonicalizes native-script and colloquial app names (including Tamil/Telugu case-suffixed forms like `வாட்ஸ்அப்பை`).
   - Canonicalizes device nouns (`flashlight`, `screenshot`, `volume`, `battery`, `home`, `back`) and action verbs (`open`, `close`, `turn on`, `turn off`, `increase`, `decrease`, `take`, `call`, `send message`) using token-boundary-safe patterns (`(?<!\S)...(?!\S)`).
   - Performs safe SOV-to-SVO inversion (`<object> <verb>` → `<verb> <object>`) while preserving `original_text` untouched and avoiding over-normalization of unknown words, contact names, phone numbers, and message bodies.

## Known Limitations
- Romanized variants without unique regional lexical markers (for example, shared `kholo`/`karo` in Hinglish vs Romanized Gujarati/Bengali) default to `hi` unless a language hint is provided or language-specific markers appear.
- Complex open-ended vernacular sentences outside the deterministic verb/noun dictionaries are forwarded as-is to `COMPLEX_TASK` (`ARTEMIS`) only when they are multi-word goals, or flagged as `CLARIFY` if unmapped single-token non-Latin text remains.

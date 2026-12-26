# 🎙️ Dhwani (ध्वनि / ధ్వని / ಧ್ವನಿ / த்வனி / മലയാളം / বাংলা / ଓଡ଼ିଆ)
### Autonomous Pan-Indian Voice Operating System for Android
**100% Hands-Free & Eyes-Free Smartphone Control for the Blind, Elderly, Rural Citizens, and Vernacular Speakers**

[![Sarvam AI](https://img.shields.io/badge/Powered%20By-Sarvam%20AI%20Saaras%20v4%20%26%20Bulbul%20v3-orange.svg?style=for-the-badge)](https://www.sarvam.ai)
[![Sarvam Hackathon](https://img.shields.io/badge/Built%20For-Sarvam%20AI%20Hackathon%202026-blueviolet.svg?style=for-the-badge)](https://www.sarvam.ai)
[![Languages](https://img.shields.io/badge/Languages-11%20Pan--Indian%20%2B%20Code--Mix-green.svg?style=for-the-badge)]()
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg?style=for-the-badge)](LICENSE)

---

## 🏆 Built for the Sarvam AI Year-End Hackathon 2026

**Dhwani** transforms any Android smartphone into a **100% voice-driven, eyes-free companion** powered by **Sarvam AI**:
- **STT:** `saaras:v4` (`POST https://api.sarvam.ai/speech-to-text`, defaulting to `mode=codemix` for natural Tenglish/Hinglish/Tanglish speech)
- **TTS:** `bulbul:v3` (`POST https://api.sarvam.ai/text-to-speech`, warm Pan-Indian speakers: `priya`, `simran`, `aditya`, `ishita`, `shubh`)
- **Conversational Reasoning:** `sarvam-105b-conversations` (`POST https://api.sarvam.ai/v2/chat/completions`) for multi-turn Indic dialogue
- **Optional Legacy Fallback:** Seamless provider switch (`DHWANI_VOICE_PROVIDER=auto|sarvam|gnani`) keeps backward compatibility with `gnani_bridge.py`.

---

## 🏗️ Architecture

```
            Natural Vernacular / Code-Mixed Speech
        ("meow, నాన్న కి WhatsApp message పెట్టు...")
                            │
                            ▼
  ┌──────────────────────────────────────────────────────┐
  │  SARVAM AI SAARAS v4 STT (mode=codemix, auto-detect) │
  │  en-IN | te-IN | hi-IN | ta-IN | kn-IN | ml-IN |     │
  │  bn-IN | mr-IN | gu-IN | pa-IN | or-IN (od-IN)       │
  └─────────────────────────┬────────────────────────────┘
                            │
                            ▼
  ┌──────────────────────────────────────────────────────┐
  │  DHWANI MODULAR CORE (dhwani/)                       │
  │  • Configurable wake-word spotter (default: "meow")  │
  │  • Semantic NLU & 11-language normalizer             │
  │  • Multi-turn dialogue state & consent-gated memory  │
  │  • Hybrid Fast-Path ADB + Artemis Vision Agent       │
  │  • Daily-Life Workflows & API-Free Google Maps       │
  │  • Dynamic App Discovery & Closed-Loop UI Perception │
  │  • Safety Gates (OTP / Payments / Contacts Confirm)  │
  └─────────────────────────┬────────────────────────────┘
                            │
                            ▼
  ┌──────────────────────────────────────────────────────┐
  │  SARVAM AI BULBUL v3 TTS + LIVE WEBUI TELEMETRY      │
  │  Voices: priya | simran | aditya | ishita | shubh    │
  └──────────────────────────────────────────────────────┘
```

---

## ✨ Key Capabilities

1. **11 Pan-Indian Languages + Code-Mixing:** English (India), Telugu, Hindi, Tamil, Kannada, Malayalam, Bengali, Marathi, Gujarati, Punjabi, and Odia (`or-IN`, automatically mapped to Sarvam's `od-IN`), plus Tenglish/Hinglish/Tanglish.
2. **Sarvam-First Provider Router (`dhwani/voice_provider.py`):** Automatically selects Sarvam AI when `SARVAM_API_KEY` is configured (or forces it via `DHWANI_VOICE_PROVIDER=sarvam`), with clean fallback to Gnani AI when only `GNANI_API_KEY` is present.
3. **Sarvam V2 Chat Reasoning (`dhwani/llm_client.py`):** Uses `sarvam-105b-conversations` for text-only conversational slot filling and reasoning; falls back cleanly to Gemini / OpenRouter (and uses Gemini/OpenRouter for multimodal screenshot grounding).
4. **Daily-Life & API-Free Maps Workflows:** Call history/disambiguated calling, verified WhatsApp send flow, MediaStore file & PDF readback, YouTube search/play, Clock alarms, Play Store checks, and UI-based Google Maps navigation.
5. **Universal Android Automation:** Dynamic installed-app discovery, multi-framework UI perception, live `wm size` scaling, popup/scroll recovery, and embedded **Artemis** multimodal agent fallback.
6. **Configurable Wake Word & Half-Duplex Audio:** Post-warmup VAD, half-duplex playback lock (zero TTS self-capture), configurable wake word (`DHWANI_WAKE_WORD`, default `meow`), and emergency stop cancellation.
7. **Safety & Privacy by Design:** Local contact memory in `user_memory.json`, explicit confirmation gates for calls/messages/installs, and hard pauses on OTP, banking, UPI, and CAPTCHA screens.

---

## 🌐 Supported Languages

| Language | Dhwani Code | Sarvam Code | Native Script |
| :--- | :---: | :---: | :--- |
| Indian English | `en-IN` | `en-IN` | English |
| Telugu | `te-IN` | `te-IN` | తెలుగు |
| Hindi | `hi-IN` | `hi-IN` | हिन्दी |
| Tamil | `ta-IN` | `ta-IN` | தமிழ் |
| Kannada | `kn-IN` | `kn-IN` | ಕನ್ನಡ |
| Malayalam | `ml-IN` | `ml-IN` | മലയാളം |
| Bengali | `bn-IN` | `bn-IN` | বাংলা |
| Marathi | `mr-IN` | `mr-IN` | मराठी |
| Gujarati | `gu-IN` | `gu-IN` | ગુજરાતી |
| Punjabi | `pa-IN` | `pa-IN` | ਪੰਜਾਬੀ |
| Odia | `or-IN` | `od-IN` | ଓଡ଼ିଆ |

---

## 🚀 Quick Start

### 1. Install Dependencies
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure Environment
Copy `.env.example` to `.env` and add your **Sarvam AI API subscription key**:
```env
DHWANI_VOICE_PROVIDER=auto
SARVAM_API_KEY=your_sarvam_api_key_here
SARVAM_STT_MODEL=saaras:v4
SARVAM_STT_MODE=codemix
SARVAM_TTS_MODEL=bulbul:v3
SARVAM_TTS_SPEAKER=priya
SARVAM_CHAT_MODEL=sarvam-105b-conversations
```
*(Optional: add `GEMINI_API_KEY` or `OPENROUTER_API_KEY` for multimodal screenshot grounding in the Artemis autonomous agent.)*

### 3. Connect an Android Device & Launch
```bash
adb devices
python web_ui.py
```
Open **`http://127.0.0.1:5000`**.

You can inspect active voice provider status and speakers at `GET /api/voice/provider` and `GET /api/health`.

### 4. CLI Usage
```bash
# Continuous listening in Telugu with default wake word
python voice_commander.py --continuous --lang te-IN

# Single-shot English command
python voice_commander.py --lang en-IN

# Text-only simulation
python voice_commander.py --text-only "open whatsapp"
```

### 5. Run Automated Tests
```bash
python -m pytest tests -q
```

---

## 📁 Repository Layout

```
Dhwani/
├── sarvam_bridge.py       # Sarvam AI Saaras v4 STT & Bulbul v3 TTS bridge
├── gnani_bridge.py        # Legacy Gnani AI STT/TTS bridge (optional fallback)
├── web_ui.py              # Flask + Socket.IO Web Console & REST API
├── voice_commander.py     # CLI & continuous voice runner
├── verify_voice_os.py     # Manual live-device verification script
├── dhwani/
│   ├── voice_provider.py  # Provider router (Sarvam preferred, Gnani fallback)
│   ├── llm_client.py      # Sarvam V2 chat + Gemini/OpenRouter multimodal LLM
│   ├── voice_session.py   # Unified VoiceSessionManager & state machine
│   ├── audio_capture.py   # VAD, half-duplex gate & AudioManager
│   ├── wake_word.py       # Configurable local wake-word spotter
│   ├── language.py        # 11-language detection & safe normalization
│   ├── intent.py          # Validated intent schema & safety policy
│   ├── semantic_understanding.py
│   ├── conversation_engine.py
│   ├── daily_workflows.py # Daily-Life workflows (calls, WhatsApp, media, alarms)
│   ├── maps_navigation.py # API-free Google Maps inspection & guidance
│   ├── pipeline.py        # End-to-end orchestration pipeline
│   └── ...
├── artemis/               # Embedded autonomous multimodal Android agent
├── tests/                 # Automated pytest suite (incl. test_sarvam_bridge.py)
├── tools/                 # Evaluation, benchmark & diagnostic utilities
└── docs/                  # Architecture audits & verification reports
```

---

## 📄 License
Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for details.

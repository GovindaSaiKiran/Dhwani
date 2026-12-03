# DHWANI — Application Automation & Daily-Life Capabilities

---

## 1. Entertainment, Files, Travel, Apps & Device Controls

| Domain | Capability | Classification | Notes |
|---|---|---|---|
| **YouTube (Module C)** | Launch, search, auto-select top non-ad card, pause/resume, playback check | Implemented and verified on `RZGL52YX8DD` | Verified live YouTube search + `Annamayya` video tap + `dumpsys media_session` (`PLAYING`/`PAUSED`/`STOPPED`); skippable ads remain under YouTube control |
| **Files & Docs (Module D)** | Scoped MediaStore discovery (`pdf`, `image`, `video`, `docx`), open via `content://`, PDF/DOCX text readback | Implemented and verified on `RZGL52YX8DD` | Live verified `3,165` MediaStore items, password-protected eAadhaar honest refusal (`encrypted=True`), and `252U1R8092-Term-I-Transcript.pdf` 900-char Telugu readback (`pypdf`); temp files unlinked in `finally` |
| **Travel (Module E)** | Dynamic train/bus app discovery & guided workflow with payment/OTP barrier | Implemented and verified on `RZGL52YX8DD` | Dynamically discovered `ixigo Trains`, `Where is my Train`, `IRCTC Rail Connect`, `redBus` on `RZGL52YX8DD`; launched `ixigo Trains` cleanly; OTP/CAPTCHA/UPI strictly user-controlled |
| **Maps (Module F)** | API-free `geo:` / `google.navigation:` + screen inspection + disambiguation | Implemented and verified on `RZGL52YX8DD` | See `DHWANI_MAPS_TEST_REPORT.md` |
| **General Info & Q&A (Module G)** | Conversational Q&A, translation, how-to steps, repeat last reply | Implemented and verified | `ConversationalEngine` + `REPEAT_LAST_RESPONSE` tested end-to-end |
| **App Check & Play Store (Module H)** | Live inventory availability check + Play Store guided search | Implemented and verified on `RZGL52YX8DD` | Live verified `YouTube=True`, `IRCTC=True` (`cris.org.in.prs.ima`); missing apps prompt Play Store confirmation without sideloading |
| **Basic Controls (Module I)** | Flashlight, volume, Bluetooth, Wi-Fi settings, brightness, alarms, camera | Implemented; Alarm live verified on `RZGL52YX8DD` | Clock `SET_ALARM` `06:30` UI opened & verified on `RZGL52YX8DD`; protected Wi-Fi/security panels use guided Android Settings screens |

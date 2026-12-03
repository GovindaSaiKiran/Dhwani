# DHWANI — Accessible & Telugu Voice Navigation Report

---

## 1. Elderly, Rural Telugu & Low-Vision Support

Dhwani's Maps integration honors user accessibility profiles (`accessibility_mode`: `standard`, `elderly`, `low_vision` in `PreferenceMemoryStore`) and live Android accessibility state detected by `MapsNavigator.inspect_environment()`:

- `settings get secure accessibility_enabled`
- `settings get secure enabled_accessibility_services` (flags `talkback_active = True` when `com.google.android.marvin.talkback` is enabled; observed `com.artemis.helper/.ArtemisAccessibilityService` on `RZGL52YX8DD`).

---

## 2. Spoken Telugu Guidance & Audio Coexistence

1. **Candidate Narration Without Raw Technical Noise**:
   When multiple places appear on screen, `search_places()` formats up to 3 real visible options cleanly in natural Telugu (`1. <Name> (<Distance>)`) and asks which one to open (`SELECT_MAPS_CANDIDATE`).
2. **Walking & Low-Vision Safety Notice (`build_accessible_safety_note`)**:
   For `walking`, `low_vision`, `elderly`, or `talkback_active` sessions, Dhwani appends an honest pedestrian caution reminding the user to listen to Maps walking directions while staying attentive to road traffic and physical surroundings.
3. **Zero Competing TTS During Turn-by-Turn Handoff**:
   - In [`dhwani/voice_session.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/voice_session.py), Maps disambiguation prompts preserve up to 220 characters cleanly (avoiding truncation of candidate options), while completed active navigation sets `suppress_extra_tts_after = True` and keeps Dhwani's final handoff confirmation concise so phone Google Maps audio guidance takes priority without colliding speech.

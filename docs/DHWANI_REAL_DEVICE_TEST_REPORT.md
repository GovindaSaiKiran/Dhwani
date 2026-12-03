# DHWANI — Real-Device & Automated Test Report (Modules A–I)

---

## 1. Automated Suite Verification (`pytest`)

- **Command**: `python -m pytest tests -q`
- **Result**: **`182 passed in 37.94s`** (`0 failed`, `0 skipped`) across all 14 test suites:
  - 170 existing regression tests (NLP, intent, ADB, one-shot toggle, voice audio/pipeline, WebUI, multitask, universal app control, conversation, universal autonomous engine, wake word `MEOW`)
  - 7 Google Maps API-free tests ([`tests/test_maps_navigation.py`](file:///c:/Users/Asus/Downloads/Artemis/tests/test_maps_navigation.py))
  - 5 Daily-Life Essentials tests ([`tests/test_daily_life.py`](file:///c:/Users/Asus/Downloads/Artemis/tests/test_daily_life.py))

*(Note: Automated unit/integration tests use stubbed ADB/UI transports; real hardware checks below were executed separately on `RZGL52YX8DD`.)*

---

## 2. Live Device Verification (`RZGL52YX8DD` / Samsung Galaxy A36 5G)

| Workflow Tested Live | Real Hardware Outcome | Notes |
|---|---|---|
| Contacts & Call Log (`get_call_history`) | **Passed** | Read `content://call_log/calls`; masked tails (`***4242`, `***1563`) cleanly |
| MediaStore File Discovery (`find_files`) | **Passed** | Indexed `3,165` MediaStore entries; found `EAadhaar_...pdf`, `252U1R8092-Term-I-Transcript.pdf` |
| Password-Protected PDF Refusal (`read_document_aloud`) | **Passed** | Detected `is_encrypted=True` on `EAadhaar_...pdf`; refused password bypass cleanly in Telugu |
| Readable PDF Extraction (`read_document_aloud`) | **Passed** | Pulled `252U1R8092-Term-I-Transcript.pdf`, extracted `900` sanitized chars, unlinked temp file |
| YouTube Search + Top Card Selection (`search_and_play_youtube`) | **Passed** | Opened `"Annamayya"` video and checked `dumpsys media_session` (`STOPPED` state reported honestly) |
| Dynamic Travel Discovery & Launch (`inspect_travel_apps` / `start_travel_assistance`) | **Passed** | Discovered `ixigo Trains`, `Where is my Train`, `IRCTC Rail Connect`, `redBus`; launched `ixigo Trains` cleanly |
| App Availability Check (`check_or_guide_install`) | **Passed** | Verified `YouTube=True`, `IRCTC=True` via live `AppInventoryService` |
| Clock Alarm Intent (`set_alarm`) | **Passed** | Opened Samsung Clock `AlarmCTSHandleActivity` for `06:30` (`Morning Walk`) |
| Google Maps Search & Visual Extraction (`search_places`) | **Passed** | Skipped Sponsored Ad card; extracted `Apollo Hospitals, Jubilee Hills Hyderabad` (`4.8`, `Open 24 hours`) in `9385.3 ms` (`ui_inspection_ms: 6812.5 ms`); `LOCATION_DISABLED` cleanly guarded nearby queries |
| Live WebUI REST APIs (`http://127.0.0.1:5000`) | **Passed** | `/api/health`, `/api/maps/status`, and `/api/capabilities` (`15` specs) returned HTTP 200 |

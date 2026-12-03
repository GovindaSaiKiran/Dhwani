# DHWANI — Real-Device Semantic Routing & UI Verification (`RZGL52YX8DD`)

---

## 1. End-to-End Live Test: Natural Multi-Clause Railway Search

- **Connected Phone**: `RZGL52YX8DD` (Samsung Galaxy A36 5G)
- **Utterance Submitted to `DhwaniPipeline.process_turn()`**:
  `"Open Where Is My Train and search trains from Cherlapally, Telangana to Palakollu, Andhra Pradesh."`

### Observed Live Outcome (`task-2365`)
- **Resolved Intent**: `TRAVEL_ASSISTANCE` (`target_application`: `Where is my Train`, `package_name`: `com.whereismytrain.android`) — **did NOT hijack to Google Maps**
- **Extracted Origin → Destination**: `Cherlapally, Telangana` → `Palakollu, Andhra Pradesh`
- **Live UI Actions Verified (`GenericUIEngine` + ADB)**:
  1. Launched `com.whereismytrain.android` cleanly
  2. Detected wrapper accessibility labels (`From Station`, `To Station`) containing child Compose `editable=True` inputs
  3. Entered `Cherlapally` → tapped autocomplete `Charlapalli`
  4. Entered `Palakollu` → tapped autocomplete `Palakollu`
  5. Tapped `Find trains`
  6. Observed updated screen nodes: `['From Station', 'Charlapalli', 'Swap Stations', 'To Station', 'Palakollu', 'Find trains']`
- **Booking State**: `TRAIN_RESULTS_OBSERVED` (`ok: True`)
- **Stage Timings**: `language_detection: 0.06 ms`, `normalization: 0.47 ms`, `intent_extraction: 1.24 ms`, `conversation_reasoning: 16.16 ms`, `device_check: 35.02 ms`, `adb_execution: 25677.42 ms`, `total: 25740.43 ms`

---

## 2. Live WebUI & Device Server Verification

- **Server**: `http://127.0.0.1:5000` (`task-2379`) live serving with `384` loaded contacts synced cleanly in `user_memory.json`.
- **Previous Daily-Life Live Verifications**: Confirmed live YouTube search/card tap + `media_session` check, MediaStore encrypted vs open PDF handling (`pypdf`), Samsung Clock `SET_ALARM`, and API-free Google Maps inspection on `RZGL52YX8DD`.

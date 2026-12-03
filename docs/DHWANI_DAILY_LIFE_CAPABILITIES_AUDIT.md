# DHWANI — Daily-Life Capabilities System Audit (Checkpoint 0)

Generated after live inspection of the Dhwani repository, regression tests (`177 passed`), and the connected Android target (`RZGL52YX8DD` / Samsung Galaxy A36 5G) prior to implementing Checkpoints 1–5.

---

## 1. Existing Architecture & Verified Foundations

| Component | Module(s) | Current Status |
|---|---|---|
| Multilingual NLU & Normalization | [`dhwani/language.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/language.py) | Implemented & verified across Telugu, Hindi, Tamil, Kannada, Malayalam, Bengali, Marathi, Gujarati, Punjabi, Odia, Tenglish, English |
| Deterministic Intent Extraction | [`dhwani/intent.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/intent.py) | Implemented (`OPEN_APP`, `CLOSE_APP`, `CALL_CONTACT`, `SEND_WHATSAPP`, `SEARCH_YOUTUBE`, `SEARCH_MAPS_*`, hardware shortcuts) |
| Conversational Intelligence & Memory | [`dhwani/conversation_engine.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/conversation_engine.py), [`dhwani/dialogue_state.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/dialogue_state.py), [`dhwani/memory.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/memory.py) | Implemented (`ConversationalEngine`, `DialogueStateManager`, `PendingTask`, `PreferenceMemoryStore`, `MemoryStore`) |
| Dynamic App Discovery & Resolution | [`dhwani/app_inventory.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/app_inventory.py), [`dhwani/app_resolver.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/app_resolver.py) | Implemented (`AppInventoryService` with `--user 0` Samsung Secure Folder safety, `DynamicAppResolver`, `UserAliasStore`) |
| Generic UI Perception & Execution | [`dhwani/ui_engine.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/ui_engine.py), [`dhwani/ui_perception.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/ui_perception.py), [`dhwani/goal_planner.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/goal_planner.py), [`dhwani/autonomous_executor.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/autonomous_executor.py) | Implemented (`GenericUIEngine`, `visual_ground_target`, `UniversalGoalPlanner`, `AutonomousUIExecutor`) |
| Google Maps Integration (API-Free) | [`dhwani/maps_navigation.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py) | Implemented & verified on `RZGL52YX8DD` |
| Hybrid Multitask & Artemis | [`dhwani/multitask.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/multitask.py), [`dhwani/artemis_runner.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/artemis_runner.py) | Implemented |
| Voice, Wake Word & WebUI | [`dhwani/voice_session.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/voice_session.py), [`dhwani/wake_word.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/wake_word.py), [`web_ui.py`](file:///c:/Users/Asus/Downloads/Artemis/web_ui.py) | Implemented & running cleanly (`MEOW` wake word + Gnani STT/TTS + Socket.IO WebUI) |

---

## 2. Live Device Hardware & App Inventory Audit (`RZGL52YX8DD`)

- **Communication**:
  - `com.samsung.android.dialer`, `com.samsung.android.app.contacts`, `com.android.server.telecom`
  - `content://com.android.contacts/data/phones` → **537 contacts** readable
  - `content://call_log/calls` → **2,000 call log rows** readable
  - `com.whatsapp` installed
- **Entertainment & Files**:
  - `com.google.android.youtube` installed; `dumpsys media_session` exposes live `PlaybackState` (`PLAYING`, `PAUSED`, `STOPPED`)
  - `com.google.android.apps.nbu.files` (Files by Google), `com.sec.android.app.myfiles` (My Files), `com.sec.android.gallery3d`, `com.microsoft.skydrive` installed
  - `content://media/external/file` → **3,165 files** indexed cleanly (`.pdf`, `.docx`, `.png`, etc. in `/sdcard/Download`); Python runtime has `pypdf` and `docx` libraries available for safe local reading of explicit user-selected documents pulled to temporary local memory without permanent storage
- **Travel & Payments**:
  - `com.ixigo.train.ixitrain` (ixigo Trains), `com.app.abhibus` (AbhiBus), `in.redbus.android` (redBus), `com.google.android.apps.maps` (Maps) installed
  - IRCTC Rail Connect (`cris.org.in.prs.ima`) is **NOT installed** on `RZGL52YX8DD`
  - `com.phonepe.app`, `com.google.android.apps.nbu.paisa.user` (Google Pay) installed (protected financial apps)
- **System Controls & Play Store**:
  - `com.android.vending` (Google Play Store) installed
  - `com.sec.android.app.clockpackage` resolves `android.intent.action.SET_ALARM`
  - `com.sec.android.app.camera` resolves `android.media.action.IMAGE_CAPTURE`
  - `svc bluetooth [enable|disable]`, `svc wifi [enable|disable]`, `android.settings.BLUETOOTH_SETTINGS`, `android.settings.WIFI_SETTINGS` supported (`cmd bluetooth_manager` unsupported on Samsung Android 15/16)

---

## 3. Gaps & Failure Risks Identified (To Address in Checkpoints 1–4)

1. **Module A (Phone Calls & Contacts)**:
   - `MemoryStore.resolve_contact()` currently returns only a single `candidate_or_None` (`disambiguation_candidate`), NOT full multi-match candidate lists (`"Suresh Kumar"` vs `"Suresh Reddy"`), does not sync automatically when contacts are empty/stale, lacks call-history/redial support, incoming call answer/reject helpers, and new-contact save (`ContactsContract.Intents.Insert.ACTION` / memory + confirmation).
   - Multi-step phrases like `"Nenu amma tho matladali"` ("I want to talk to Amma") or `"Na contacts lo Suresh number kanukko"` need robust natural Telugu/Tenglish call/lookup extraction.
2. **Module B (WhatsApp Communication)**:
   - `adb_service.send_whatsapp()` currently dispatches `api.whatsapp.com/send?phone=...&text=...` and blindly presses `KEYCODE_ENTER` (`keyevent 66`) after `2.0s`, without checking whether the WhatsApp chat opened cleanly, whether Send actually exists/succeeded vs remained drafted, whether status ticks/sent state is visible, or reading selected visible incoming messages aloud with privacy redaction.
   - Missing file/photo/PDF sharing workflow via WhatsApp (`ACTION_SEND` + `EXTRA_STREAM` or UI share sheet + recipient confirmation).
3. **Module C (YouTube & Entertainment)**:
   - `adb_service.search_youtube()` opens YouTube search ONLY; does not open/play top video result, handle ambiguous video results, pause/resume verified playback, or confirm `PLAYING` state via `dumpsys media_session` + UI observation.
4. **Module D (File Management & Sharing)**:
   - No MediaStore/scoped-safe file search (`PDF`, `photo`, `video`, `docx`, latest download, Aadhaar/name fuzzy match), no file open (`ACTION_VIEW` with MIME), no accessible PDF/DOCX text reader aloud in Telugu, and no confirmation-gated share sheet / WhatsApp media sharing.
5. **Module E (Train, Bus & Travel Assistance)**:
   - No travel capability orchestrator distinguishing installed travel apps (`ixigo Trains`, `AbhiBus`, `redBus`, or Play Store prompt if `IRCTC` missing), no PNR/train/bus guidance workflow, and no strict Travel/Booking Safety Summary State Machine separating search -> booking-in-progress -> payment-pending (user-controlled) -> confirmed booking.
6. **Module G, H, I (General Info, Play Store & Controls)**:
   - Need `repeat_last_response` voice/text support, translation/explanation routing, Play Store app-check ("Phone lo X undha?", "IRCTC app install cheyyali" with publisher/safety warning), Alarms/Reminders (`SET_ALARM`), Camera launch/shutter on explicit instruction, Bluetooth, Wi-Fi guided connection, Screen Brightness, and Notification/Quick Settings controls.
   - Need a centralized **Capability Registry (`dhwani/capabilities.py`)** documenting risk level, permissions, confirmation rules, execution path, verification method, and platform limits across all modules A–I!

---

## 4. Platform Restrictions & Honest Boundaries

- **WhatsApp inbox bulk reading / background auto-send**: No private WhatsApp API exists on Android; Dhwani can only inspect currently visible/selected accessibility elements with explicit user request and never exposes private chat logs in telemetry.
- **Scoped Storage & Financial Apps**: Protected `/data/data` directories and OTP/PIN/CAPTCHA/UPI screens cannot and must not be automated or bypassed.
- **Google Maps**: Already implemented strictly API-free via `MapsNavigator`; requires device GPS (`location_mode > 0`) for live turn-by-turn progression.

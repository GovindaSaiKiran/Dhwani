# DHWANI — Google Maps Integration Phase Zero Audit

Generated after live inspection of the Dhwani codebase and the connected Android target (`RZGL52YX8DD` / Samsung Galaxy A36 `SM_A366E`) prior to modifying any production Maps code.

---

## Executive Summary

Google Maps (`com.google.android.apps.maps`) is installed and enabled for primary User `0` on `RZGL52YX8DD`, with location runtime permissions granted. However, device-wide Android location (`settings get secure location_mode`) is currently `0` (OFF), multiple rides/food apps also handle `geo:` intents (`ResolverActivity` trap without `-p com.google.android.apps.maps`), and the codebase currently lacks Maps intent builders, location/Maps preflight diagnostics, Telugu location intent parsing, Maps UI screen/result extraction, destination disambiguation, navigation verification, TalkBack coordination, and WebUI location diagnostics.

---

## Audit Findings (Questions 1–10)

### 1. Google Maps Installation, Enabled State & Launchability
- **Device probed**: `RZGL52YX8DD`
- **Package**: `com.google.android.apps.maps`
- **Version observed**: `26.47.00.1022347503`
- **User 0 state (`dumpsys package`)**: `installed=true`, `enabled=1`, `hidden=false`, `suspended=false`
- **Launcher activity**: `com.google.android.apps.maps/com.google.android.maps.MapsActivity`
- **Edge case discovered**: Samsung Dual Messenger / Secure Folder creates secondary Android User `150`. Running `pm list packages -d` without `--user 0` raises `SecurityException: Shell does not have permission to access user 150`. Dynamic resolution and diagnostics MUST target `--user 0` (or the active foreground user).

### 2. Maps Runtime Location Permissions
- Observed via `dumpsys package com.google.android.apps.maps`:
  - `android.permission.ACCESS_FINE_LOCATION`: `granted=true` (`SELECTED_LOCATION_ACCURACY`, User 0)
  - `android.permission.ACCESS_COARSE_LOCATION`: `granted=true` (User 0)
  - `android.permission.POST_NOTIFICATIONS`: `granted=false` (User 0)

### 3. Device Location / GPS State
- `adb -s RZGL52YX8DD shell settings get secure location_mode` returned **`0`** (Device Location / GPS currently OFF).
- `dumpsys location` reports `network`, `fused`, and `gps` providers (`GPS GLONASS QZSS BEIDOU GALILEO`) present on hardware.
- **Implication**: Dhwani MUST check `location_mode` before/during nearby discovery and report `LOCATION_DISABLED` clearly rather than silently failing or inventing distances/coordinates.

### 4. How `adb_service.py` Currently Launches Apps & Intents
- `dhwani/adb_service.py` resolves apps dynamically via `AppInventoryService` (`dhwani/app_inventory.py`) + `DynamicAppResolver` (`dhwani/app_resolver.py`), launches via `am start -n <pkg>/<activity>` (with `monkey` fallback), and checks `get_foreground_package()`.
- URI intents (`send_whatsapp`, `search_ecommerce`, `search_play_store`) use `self.run(["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url], serial=serial)`.
- **Critical ADB Transport Findings**:
  1. **App Chooser Conflict (`ResolverActivity`)**: On `RZGL52YX8DD`, 4 apps match `geo:0,0?q=hospital` (`com.google.android.apps.maps`, `com.application.zomato`, `com.rapido.passenger`, `com.ubercab`). Unscoped `geo:` resolves to `android/com.android.internal.app.ResolverActivity`. Maps intents MUST specify `-p com.google.android.apps.maps`.
  2. **Shell `&` Splitting Bug**: `adb shell` evaluates tokens through `/system/bin/sh -c`. Unquoted `&` in `https://www.google.com/maps/search/?api=1&query=...` or `google.navigation:q=...&mode=d` splits the shell command. All Maps URIs passed via `adb shell` MUST be quoted with `shlex.quote(uri)`.

### 5. How `intent.py` and `language.py` Handle Location & Navigation Today
- `dhwani/language.py` currently normalizes Maps app names (`మ్యాప్స్`, `मैप्स` → `maps`) only so `"మ్యాప్స్ తెరువు"` maps to `OPEN_APP`.
- `dhwani/intent.py` (`SUPPORTED_INTENTS`) has **no** intents for location search, nearby discovery, directions/navigation, travel mode changes, or destination selection/disambiguation.

### 6. How `conversation_engine.py` Handles Clarification, Selection & Confirmation
- `dhwani/conversation_engine.py` + `dhwani/dialogue_state.py` (`PendingTask`, `PendingTaskStatus`) support multi-turn clarification (`WAITING_FOR_CLARIFICATION`), slot updates (`CONTEXT_UPDATE`), and confirmation (`WAITING_FOR_CONFIRMATION`) via `DhwaniLLMClient.generate_json()` with deterministic fallback.
- **Gap**: No structured candidate-list binding (e.g., user saying `"మొదటిది"`, `"రెండోది"`, `"first"`, `"second"`, `"అపోలో"`) or navigation confirmation flow exists yet.

### 7. How `ui_engine.py`, `ui_perception.py` & `artemis_runner.py` Inspect UI Trees & Screenshots
- `GenericUIEngine.observe_ui()` captures `uiautomator dump` XML, scales bounds via `wm size`, evaluates accessibility quality, and invokes `visual_ground_target()` (Gemini multimodal screenshot analysis) when accessibility is `poor` or `none`.
- **Gap**: `ui_perception.py` does not yet classify Google Maps screen states (search results list vs place card vs route preview vs active turn-by-turn navigation vs permission/location modal vs empty/no-results) or extract visible Maps destination candidates cleanly.

### 8. TalkBack & Accessibility Services on Device
- `settings get secure accessibility_enabled` = `1`
- `settings get secure enabled_accessibility_services` = `com.artemis.helper/.ArtemisAccessibilityService`
- TalkBack (`com.google.android.marvin.talkback`) is NOT currently enabled on `RZGL52YX8DD`, though `accessibility_enabled = 1`.
- Dhwani preferences (`user_preferences.json`) already track `accessibility_mode` (`standard`, `elderly`, `low_vision`), which can coordinate spoken navigation detail and safety disclaimers alongside live TalkBack detection.

### 9. Dhwani TTS Playback & Audio Interaction
- `VoiceSessionManager` (`dhwani/voice_session.py`) synthesizes speech with Gnani TTS (`_synth_with_cache`) and plays audio on the laptop via `AudioManager.play_wav()` guarded by `HalfDuplexGate.speaking()`, transitioning `VoiceState` (`SPEAKING` → `RECOVERING` → `IDLE`/`WAKE_WORD_STANDBY`).
- Google Maps turn-by-turn voice guidance speaks from the Android device. Dhwani should complete concise spoken confirmation before navigation handoff (or avoid prolonged overlapping TTS while Maps navigation starts) and adjust media volume cleanly on request without colliding with Wake Word standby.

### 10. Key Architectural Gaps Blocking Reliable API-Free Maps Navigation
1. No Maps preflight checker (`MAPS_NOT_INSTALLED`, `MAPS_DISABLED`, `LOCATION_DISABLED`, `LOCATION_PERMISSION_DENIED`, `DEVICE_OFFLINE`).
2. No API-free Maps URI engine (`geo:0,0?q=...`, `google.navigation:q=...&mode=...`, `https://www.google.com/maps/...&api=1`) with `-p com.google.android.apps.maps` scoping and `shlex.quote` escaping.
3. No general multilingual Telugu location parser covering arbitrary places/categories/travel modes/follow-ups.
4. No Maps UI screen parser or spoken disambiguation flow (risk of blind #1 navigation mismatch).
5. No verified navigation-vs-route-preview transition check or `Start` button handling.
6. No TalkBack / detailed walking voice guidance integration or WebUI location/navigation diagnostics panel.

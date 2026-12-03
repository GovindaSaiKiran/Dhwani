# DHWANI — API-Free Google Maps Intent Integration

---

## 1. Architecture Overview

Dhwani integrates directly with the installed Google Maps Android application (`com.google.android.apps.maps`) on the connected phone via ADB, avoiding all Google Maps Platform APIs, API keys, SDKs, or external billing endpoints.

Module: [`dhwani/maps_navigation.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py)

---

## 2. Documented Android URI Patterns & Shell Escaping

| Operation | Primary Android Intent URI | Fallback Universal URI | Notes |
|---|---|---|---|
| Place / Nearby Search | `geo:0,0?q=<URL-encoded query>` | `https://www.google.com/maps/search/?api=1&query=<URL-encoded>` | Uses phone's own GPS/network location inside Maps; zero laptop/IP location injection |
| Turn-by-Turn Navigation | `google.navigation:q=<URL-encoded>&mode=<d\|w\|b\|l>` | `https://www.google.com/maps/dir/?api=1&destination=<URL-encoded>&travelmode=<mode>&dir_action=navigate` | Transit mode (`r`) automatically uses the HTTPS universal link |
| Route Preview Only | `https://www.google.com/maps/dir/?api=1&destination=<URL-encoded>&travelmode=<mode>` | — | Supports inspection before tapping `Start` |

### Critical ADB Safeguards Verified on Live Device (`RZGL52YX8DD`)
1. **Explicit Package Scoping (`-p com.google.android.apps.maps`)**:
   On `RZGL52YX8DD`, four installed apps (`com.google.android.apps.maps`, `com.application.zomato`, `com.rapido.passenger`, `com.ubercab`) handle `geo:` URIs, causing unscoped intents to open `ResolverActivity`. Adding `-p com.google.android.apps.maps` targets Google Maps directly.
2. **POSIX `shlex.quote(uri)` Shell Escaping**:
   Because `adb shell` runs tokens through `/system/bin/sh -c`, `&` in `google.navigation:q=...&mode=w` and `https://...?api=1&query=...` splits the shell command unless wrapped with `shlex.quote(uri)`.
3. **Android Multi-User Targeting (`--user 0`)**:
   Samsung Secure Folder / Dual Messenger adds User `150`. Package inspection targets the foreground Android user (`--user 0`).

---

## 3. Preflight & Error Taxonomy (`MapsErrorCode`)

Before dispatching any Maps intent, `MapsNavigator.inspect_environment()` batches ADB inspection into one shell probe and checks `AppInventoryService`:
- `MAPS_NOT_INSTALLED`
- `MAPS_DISABLED`
- `LOCATION_DISABLED` (`settings get secure location_mode == 0`)
- `LOCATION_PERMISSION_DENIED` (`ACCESS_FINE_LOCATION` & `ACCESS_COARSE_LOCATION` denied)
- `DEVICE_OFFLINE`, `DEVICE_LOCKED`
- `SEARCH_NO_RESULTS`, `SEARCH_AMBIGUOUS`, `USER_DISAMBIGUATION_REQUIRED`
- `UI_EXTRACTION_FAILED`, `NAVIGATION_START_BUTTON_NOT_FOUND`, `ROUTE_PREVIEW_ONLY`, `NAVIGATION_HANDOFF_FAILED`
- `NAVIGATION_CANCELLED_BY_USER`, `TALKBACK_AUDIO_CONFLICT_RISK`

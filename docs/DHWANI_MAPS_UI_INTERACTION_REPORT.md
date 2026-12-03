# DHWANI — Google Maps UI Inspection & Disambiguation Report

---

## 1. Real Screen Inspection Pipeline

Instead of launching blind navigation or assuming candidate #1 is correct, `MapsNavigator.search_places()` invokes [`GenericUIEngine.observe_ui`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/ui_engine.py) (`uiautomator` XML hierarchy + multimodal visual fallback when accessibility trees are sparse) and passes elements into [`classify_maps_screen_from_elements`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py).

### Screen States Detected (`MapsScreenState.screen_type`)
- `PERMISSION_DIALOG` → maps to `LOCATION_PERMISSION_DENIED`
- `LOCATION_OFF_DIALOG` → maps to `LOCATION_DISABLED`
- `APP_CHOOSER` (`ResolverActivity` detection)
- `NO_RESULTS` → maps to `SEARCH_NO_RESULTS` or `DEVICE_OFFLINE`
- `SEARCH_RESULTS` → extracts real visible [`MapsCandidate`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py) cards
- `PLACE_DETAILS` → single venue page with `Directions` action
- `ROUTE_PREVIEW` → route summary (`Steps`, `Start` button bounds, ETA, distance)
- `ACTIVE_NAVIGATION` → live turn instruction, ETA, distance, `Re-center`, `Exit`
- `LOADING` / `UNKNOWN`

---

## 2. Anti-Hallucination & Disambiguation Guarantees

1. **Zero Invented Metadata**: Candidate `name`, `rating`, `distance_text`, `travel_time_text`, and `open_status` are populated strictly when regex matches text/content-desc visible inside the inspected UI element.
2. **Ambiguity Protection (`USER_DISAMBIGUATION_REQUIRED`)**: When 2 or more candidates appear on screen (e.g., multiple nearby hospitals or pharmacies), `search_places()` halts before issuing `google.navigation:`, lists top visible candidates in natural Telugu/English, and awaits user choice (`SELECT_MAPS_CANDIDATE`).
3. **Rural / Alternate Category Fallback**: When `NO_RESULTS` occurs on narrow queries (e.g., `government hospital`), Dhwani falls back cleanly to broader category queries (`clinic`, `hospital near me`).

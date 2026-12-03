# DHWANI — API-Free Google Maps Test & Performance Report

---

## 1. Automated Regression & Integration Suite (`pytest`)

- **Command**: `python -m pytest tests -q`
- **Result**: **`177 passed in 32.51s`** (`0 failed`, `0 skipped`)
  - 170 pre-existing unit/integration tests across voice, wake word, multilingual NLP, conversational AI, dynamic app control, and universal UI automation
  - 7 new Maps tests in [`tests/test_maps_navigation.py`](file:///c:/Users/Asus/Downloads/Artemis/tests/test_maps_navigation.py):
    1. `test_uri_builders_are_api_free_and_safe` (`geo:`, `google.navigation:`, universal HTTPS `dir/?api=1`)
    2. `test_multilingual_telugu_location_understanding_and_open_app_separation`
    3. `test_environment_preflight_distinguishes_all_blockers` (`MAPS_NOT_INSTALLED`, `MAPS_DISABLED`, `LOCATION_PERMISSION_DENIED`, `LOCATION_DISABLED`, `talkback_active`)
    4. `test_search_disambiguates_multiple_candidates_instead_of_blind_navigation`
    5. `test_navigation_verifies_route_preview_vs_active_navigation` (`ACTIVE_NAVIGATION` vs `ROUTE_PREVIEW_ONLY`)
    6. `test_multiturn_pipeline_disambiguation_and_confirmation`
    7. `test_webui_maps_status_endpoint_and_card_markup`

*(Tests in `tests/test_maps_navigation.py` use `_FakeMapsADB` and `_FakeUIEngine` mocks for CI determinism; live hardware checks are reported separately below.)*

---

## 2. Live Android Device Verification (`RZGL52YX8DD` / Samsung Galaxy A36)

| Scenario | Observed Result | Latency Breakdown |
|---|---|---|
| Environment Preflight (`inspect_environment`) | `maps_installed=True`, `maps_enabled=True`, `fine_location_granted=True`, `coarse_location_granted=True`, `location_mode=0` (`blocker_code=LOCATION_DISABLED`), `talkback_active=False` | `235.0–532.2 ms` |
| Telugu Nearby Search With GPS OFF (`"దగ్గరలో ఉన్న ఆసుపత్రి చూపించు"`) | Safely stopped with `status=failed`, `error_code=LOCATION_DISABLED` and Telugu prompt (`"ఫోన్‌లో లొకేషన్ (GPS) ఆఫ్ చేసి ఉంది..."`) | `< 1.0 s` |
| Explicit Place Search (`"Charminar Hyderabad ఎక్కడ ఉంది"`) | Opened `com.google.android.apps.maps` directly via `-p com.google.android.apps.maps`; skipped `Tickets` pill and extracted `[(1, 'Charminar', 4.5), (2, 'CHARMINAR MARKET', 4.2)]` via `visual_screenshot` for `clarify` disambiguation | `preflight 235.0 ms`, `dispatch 115.8 ms`, `ui 12030.3 ms` *(before visual single-pass opt)* |
| Explicit Venue Search (`"Apollo Hospital Hyderabad దారి చూపించు"`) | Skipped Maps Sponsored Ad card (`Digital Reports From Tenet`) cleanly and extracted `Apollo Hospitals, Jubilee Hills Hyderabad` (`4.8`, `Open 24 hours`) | **Optimized**: `preflight 477.6 ms`, `dispatch 94.3 ms`, `ui 6812.5 ms`, `total 9385.3 ms` |
| Live WebUI Endpoints (`http://127.0.0.1:5000`) | `/api/health` (`ready_devices=1`, `voice_state=IDLE`) & `/api/maps/status` returned live Maps & GPS state | Live verified |

---

## 3. Known Hardware Scope Notes

- On `RZGL52YX8DD`, device Location (`location_mode`) remained `0` (OFF) during automated verification to avoid mutating the user's phone settings; live turn-by-turn GPS lock progression requires device Location switched ON (`location_mode > 0`).
- Google Maps v26 renders organic place card titles on custom-drawn Compose/Canvas views (`uiautomator` omits organic card titles while exposing `Directions`, `Start`, `Open now`, and `Sponsored` nodes), so live candidate extraction uses Dhwani's single-pass Gemini Vision screenshot reader (`_merge_visual_maps_state`) when XML lacks organic cards.

# DHWANI — Google Maps Navigation Handoff & Verification Report

---

## 1. Two-Stage Verified Navigation Launch

`MapsNavigator.start_navigation()` in [`dhwani/maps_navigation.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py) refuses to assume navigation started simply because an ADB command returned exit code `0`.

### Execution Flow
1. **Preflight Environment Check**: Calls `inspect_environment()` to verify `com.google.android.apps.maps` installed/enabled, `ACCESS_FINE_LOCATION`/`ACCESS_COARSE_LOCATION` permissions, and `location_mode > 0` (GPS active).
2. **Intent Handoff**: Launches `google.navigation:q=<destination>&mode=<d|w|b|l>` (or universal HTTPS `dir/?api=1&destination=...&travelmode=transit&dir_action=navigate` when transit mode is selected), targeted with `-p com.google.android.apps.maps` and POSIX-escaped via `shlex.quote`.
3. **Post-Launch Screen Verification**: Inspects live UI hierarchy via `inspect_maps_screen()` (`GenericUIEngine.observe_ui`):
   - If Maps stops on `ROUTE_PREVIEW` and `start_button_bounds` is visible (`tap_start_if_preview=True`), taps `Start` once and re-inspects the live screen.
   - **Verified Active Navigation (`active_navigation`)**: Reported ONLY when UI confirms active navigation markers (`Exit`, `Re-center`, live turn instruction banner).
   - **Route Preview Only (`ROUTE_PREVIEW_ONLY`)**: Reported honestly when UI remains on route overview without transitioning to live guidance.
   - **Failed Foreground Handoff (`NAVIGATION_HANDOFF_FAILED`)**: Reported cleanly if foreground shifted to another app, dialog, or error screen.

# Dhwani — Universal Android App Discovery & Launch Architecture Audit (Phase 1)

**Date:** 2026-12-02  
**Live Target Device Audited:** Samsung Galaxy A36 (`RZGL52YX8DD`, `SM-A366E`)  

---

## 1. Exact Root Cause of `Application not recognized in the app registry`

Every app launch and close request currently fails for unregistered apps because resolution is gated on a static dictionary (`APP_REGISTRY` in `dhwani/config.py`, 57 manual entries):

1. **`dhwani/intent.py:420-426` (`extract_intent`):**
   - Matches `open|launch|start|run <app>` and calls `resolve_app_from_registry(raw_app)` (`lines 135-155`), which checks ONLY `APP_ALIAS_INDEX` derived from `APP_REGISTRY`.
   - When missing, immediately returns `CLARIFY` with:
     `Application '{raw_app}' was not recognized in the app registry. Please specify a supported app name or describe a full task.`
2. **`dhwani/intent.py:440-447` (`close <app>`):**
   - Rejects any unregistered app with: `Cannot safely close '{raw_app}' (not a registered package).`
3. **`dhwani/intent.py:92-95` (`CommandIntent.validate()`):**
   - Hard-fails validation unless `self.entities.get("app_key") in APP_REGISTRY`.
4. **`dhwani/intent.py:177-180` (`_looks_gibberish_or_unrecognized()`):**
   - Single-word app commands fail if not found in static `APP_ALIAS_INDEX`.
5. **`dhwani/intent.py:449-453` (bare app name handler):**
   - Matches bare app names only against static `APP_ALIAS_INDEX`.
6. **`dhwani/adb_service.py:278-360` (`resolve_installed_package`, `open_app`, `close_app`):**
   - Requires `app_key in APP_REGISTRY`.
   - Launches via `adb shell monkey -p <pkg> -c android.intent.category.LAUNCHER 1` without resolving exact `package/activity` components, without checking disabled/suspended/appLock state, and without verifying that `<pkg>` actually reached the Android foreground.

---

## 2. Live ADB Diagnostic Findings on Samsung Galaxy A36 (`RZGL52YX8DD`)

Direct ADB queries against `RZGL52YX8DD` revealed critical OS behaviors that a static registry misses:

1. **Multi-User / Secure Folder (`User 0` vs `User 150`):**
   - `pm list users` returns both `UserInfo{0:Owner:4c13} running` and `UserInfo{150:Secure Folder:61090}`.
   - Running `pm list packages` without `--user 0` triggers `java.lang.SecurityException: Shell does not have permission to access user 150`. Scoping queries to the active user (`--user 0`) resolves this cleanly.
2. **Actual Package Counts vs Static Registry:**
   - Enabled packages (`pm list packages --user 0 -e`): **`541`**
   - Disabled packages (`pm list packages --user 0 -d`): **`13`**
   - System packages (`pm list packages --user 0 -s`): **`458`**
   - Third-party packages (`pm list packages --user 0 -3`): **`96`**
   - Launchable `MAIN/LAUNCHER` components (`cmd package query-activities --components --user 0`): **`108`** (including Canva, Notion, GitHub, Pinterest, Microsoft Word, Samsung Notes, Proton VPN, Bixby, irctc/ixigo/abhibus, etc. absent from `APP_REGISTRY`).
3. **Single-Shot Inventory Query Latency:**
   - Combining `pm list users`, `pm list packages --user 0 -e/-d/-s/-3`, and `cmd package query-activities --components --user 0` executes over ADB in **`243.8 ms`** (`1,225` output lines).
   - Extracting per-package metadata (`versionName`, `pkgFlags`, `User 0` state: `installed`, `hidden`, `suspended`, `appLockEnabled`, `nonLocalizedLabel`) via filtered `dumpsys package packages` completes in **`3.09s`** for full cache enrichment.
4. **Display Label Resolution Reality:**
   - `cmd package query-activities` returns `labelRes=0x... nonLocalizedLabel=null` because Android compiles app labels into binary `resources.arsc`.
   - Native Android shell lacks `aapt`/`aapt2` on the device (`/system/bin/app_process` exists, no `aapt`). Therefore display names should combine:
     - On-host `aapt`/`aapt2` manifest extraction when available (or `nonLocalizedLabel` from `dumpsys`).
     - Semantic tokenization of package IDs + launcher activity class names (e.g. `com.canva.editor` -> `Canva`, `com.samsung.android.app.notes` -> `Samsung Notes`).
     - Optional supplemental/multilingual alias store (`dhwani_app_aliases.json`) kept separate from discovered device metadata, plus UI drawer/Artemis fallback when labels remain ambiguous.

---

## 3. Existing Artemis & Dhwani UI Primitives Reused

- `dhwani/adb_service.py`: ADB subprocess execution, device discovery, `dumpsys media.camera`, UIAutomator XML dump (`uiautomator dump` + `ET.fromstring`).
- `artemis/artemis/mcp/action_names.py` & `action_executor.py`: Generic vocabulary (`click`, `long_press`, `input_text`, `focus_and_clear_text`, `swipe`, `press_key`, `manage_app`, `wait_for_delay`).
- `artemis/artemis/clients/accessibility_client.py`: Helper `/snapshot` / `/dump_xml` / `/action` contract (with `UIAutomatorClient` fallback when helper is not running).

---

## 4. Target Remediation Plan

1. **Phase 2 (`dhwani/app_inventory.py`):** Per-serial cached `AppInventoryService` distinguishing installed, enabled, disabled, launchable, non-launchable system, third-party, hidden/suspended/appLocked, and active user profiles.
2. **Phase 3 (`dhwani/app_resolver.py` & `dhwani/intent.py`):** Remove static-registry rejection; resolve exact/case-insensitive/Unicode/native/package-ID/alias/fuzzy matches with confidence & ambiguity disambiguation.
3. **Phase 4 (`dhwani/adb_service.py`):** Safe universal launch via explicit resolved `package/activity` (`am start -W -n <component>` / fallback `monkey`) + foreground verification (`dumpsys activity` / `dumpsys window`).
4. **Phase 5–8 (`dhwani/ui_engine.py`, `dhwani/multitask.py`, `dhwani/pipeline.py`):** Reusable UIAutomator/screenshot observation & interaction primitives with sensitive/auth screen safety guard and generalized operation planning.
5. **Phase 9 (`web_ui.py`):** Dynamic App Inventory Explorer & resolution/launch diagnostics panel + `/api/apps` endpoints.

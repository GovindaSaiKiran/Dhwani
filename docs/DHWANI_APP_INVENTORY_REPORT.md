# Dhwani — Live Android Application Inventory Report

**Date:** 2026-12-02  
**Device Under Test:** Samsung Galaxy A36 (`RZGL52YX8DD`, `SM-A366E`)  
**Service Implemented:** `dhwani/app_inventory.py` (`AppInventoryService`) & `dhwani/app_resolver.py` (`DynamicAppResolver`, `UserAliasStore`)

---

## 1. Live Discovery Summary (`RZGL52YX8DD`)

Measured via `tools/validate_universal_device.py` (`adb_pm_batched` scoped to active `User 0`):

| Metric | Live Measured Count / Value |
|---|---:|
| **Active User Profile** | `User 0 (Owner)` (`running=True`) |
| **Secondary Profile Detected** | `User 150 (Secure Folder)` (`running=False`, isolated safely) |
| **Total Installed Packages Discovered** | **`554`** |
| **Enabled Packages** | **`541`** |
| **Disabled Packages** | **`13`** (includes `com.microsoft.office.word`) |
| **System Packages** | **`458`** |
| **Third-Party Packages** | **`96`** |
| **Enabled Launchable Applications (`MAIN`/`LAUNCHER`)** | **`98`** (of 108 total registered launcher activities incl. disabled/secondary) |
| **Non-Launchable Packages/Components** | **`446`** |
| **Batched PM Discovery Time (without full `dumpsys`)** | **`291.86 ms`** |
| **Enriched Discovery Time (with `dumpsys package` metadata)** | **`3,596.54 ms`** |
| **Cached Inventory Lookup Time** | **`0.01 ms`** |

---

## 2. Classification & Resolution Behavior Verified on Device

1. **Duplicate / Related Label Disambiguation:**
   - Earlier probe caught `com.google.android.apps.nbu.files` and `com.sec.android.app.myfiles` colliding on `"files"`, resolved into distinct display names (`Files by Google` vs `My Files`) while triggering user disambiguation when `"open Files"` matches multiple launchable candidates closely (`ambiguous`).
2. **Disabled Applications:**
   - Querying `"open Microsoft Word"` (`com.microsoft.office.word`) returned `status="disabled"` with explicit explanation (`Microsoft Word (com.microsoft.office.word) is installed but disabled on this device.`), never falsely claiming `"not in app registry"` or launching silently.
3. **Non-Launchable System Components:**
   - Querying `"open com.android.systemui"` returned `status="not_launchable"` (`System component has no launcher activity`).
4. **Separate User Alias Store (`user_app_aliases.json`):**
   - Custom aliases remain isolated from device-discovered metadata (`AppRecord`) and resolve dynamically per device serial (`UserAliasStore`).
5. **Per-Device Cache Isolation:**
   - Inventories are keyed strictly by `device_serial` (`_inventories[serial]`), ensuring multi-device environments never leak package records across connected devices.

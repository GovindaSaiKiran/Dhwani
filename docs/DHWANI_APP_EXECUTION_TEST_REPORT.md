# Dhwani — Universal Application Control Test & Evaluation Report

**Date:** 2026-12-02  
**Automated Test Suite:** `python -m pytest tests -q`  
**Live Validation Script:** `tools/validate_universal_device.py` (target: `RZGL52YX8DD`)

---

## 1. Automated Regression Test Results

- **Total Automated Tests:** **`154 passed, 0 failed`** (`22.53s` runtime, `task-1377`)
- **Includes New Foundation Suite (`tests/test_universal_app_control.py` — 6 test modules):**
  1. `test_dynamic_discovery_per_device_isolation_and_cache_refresh`: Verifies per-serial isolation (`dev-A` vs `dev-B`), ADB call caching, and explicit cache invalidation.
  2. `test_unregistered_apps_launch_verify_and_disabled_non_launchable_rejected`: Launches `Canva` (`com.canva.editor`) dynamically without `APP_REGISTRY`, confirms disabled/non-launchable rejections, and ensures unknown apps explain live inventory absence without stale `"app registry"` errors.
  3. `test_ambiguous_app_disambiguation_and_user_aliases`: Confirms `"open Files"` triggers `waiting_for_confirmation` across `Files by Google` and `My Files`, resolves user reply `"My Files"` to `com.sec.android.app.myfiles`, and validates separate `UserAliasStore` mappings.
  4. `test_wrong_foreground_fails_launch_verification`: Confirms `ADBService.open_app` refuses to claim success if Android foreground remains on another package.
  5. `test_generic_ui_engine_inspection_interaction_and_security_guard`: Validates UIAutomator XML parsing, dynamic coordinate tapping, available operations inference, and `password="true"` security blocking.
  6. `test_webui_inventory_and_ui_observe_endpoints`: Validates `#appInventoryCard`, `/api/apps`, and `/api/ui/observe`.

---

## 2. Live Device Performance & Natural-Language Resolution Metrics (`RZGL52YX8DD`)

| Measurement | Observed Value |
|---|---|
| Total packages discovered (`User 0`) | `554` (`98` launchable enabled, `446` non-launchable, `13` disabled) |
| Enriched inventory discovery time | `3,596.54 ms` (un-enriched batched PM scan: `291.86 ms`) |
| Inventory cache lookup time | `0.01 ms` |
| Live launch sample (`15 / 15` unregistered & system apps) | `15 / 15` succeeded (`100%`) with verified foreground component |
| App launch latency (`P50` / `P95`) | `1,187.35 ms` P50 / `2,242.76 ms` P95 |
| Generic UI observation latency across 6 apps | `2,419.63 ms` – `3,934.92 ms` (UIAutomator dump) |
| NL Evaluation Set (`14` unseen/varied prompts) | `11 / 14` resolved directly (`1` disabled `Microsoft Word` correctly blocked -> `CLARIFY`, `1` non-existent `xyz` correctly rejected -> `CLARIFY`, `2` unseen native-script loanwords queued for next conversational upgrade) |
| NL resolution latency (`P50` / `P95`) | `35.67 ms` P50 / `417.92 ms` P95 |
| LLM / Artemis calls required for all app discovery & 15 launches | `0` LLM calls (pure ADB + `GenericUIEngine`) |

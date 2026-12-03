# Dhwani — Generic App-Agnostic UI Automation Report

**Date:** 2026-12-02  
**Device Under Test:** Samsung Galaxy A36 (`RZGL52YX8DD`)  
**Engine Implemented:** `dhwani/ui_engine.py` (`GenericUIEngine`, `UIElement`, `UIStateSnapshot`, `parse_uiautomator_xml`)

---

## 1. Generic UI Primitives & Safety Architecture

`GenericUIEngine` replaces static per-app workflows with live observation-first control across arbitrary UI hierarchies:

- **Observation Priority:**
  1. Live Android UIAutomator hierarchy inspection (`uiautomator dump` -> structured `UIElement` nodes with `text`, `content-desc`, `resource-id`, `class`, `clickable`, `scrollable`, `editable`, `password`, `bounds`, `center`).
  2. Live foreground package & activity check (`dumpsys activity activities` -> `topResumedActivity` / `mCurrentFocus`).
  3. Screenshot capture fallback (`/sdcard/dhwani_ui_shot.png`) + escalation to Artemis Vision Agent when accessibility metadata is absent (`accessibility_available=False` or `hierarchy_available=False`).
- **Reusable Primitives Implemented:**
  - `observe_ui`, `find_elements`, `infer_available_operations`
  - `tap_element`, `long_press_element`, `enter_text`, `clear_text_field`, `scroll`, `wait_for_ui_change`, `capture_screenshot`
- **Verification & Safety Guarantees:**
  - Every UI-mutating action computes pre-action `hierarchy_hash` and re-observes post-action screen state (`verified_ui_change`) instead of assuming ADB exit `0` succeeded.
  - Refuses blind clicks when multiple interactive elements tie (`ambiguous`).
  - Sensitive Screen Gate (`_detect_sensitive_ui`): flags `password="true"`, PIN/OTP/biometric/CAPTCHA prompts, and protected financial/security packages (`blocked_by_security=True`) instead of attempting automated bypasses.

---

## 2. Live Samsung Galaxy A36 (`RZGL52YX8DD`) UI Inspection Results

Observed directly via `tools/validate_universal_device.py` across 6 distinct applications with heterogeneous UI toolkits:

| Application | Package | Hierarchy Available | Accessibility Metadata | Elements Extracted | Interactive Controls | Capabilities Inferred | Scroll Verified | Observe Latency (ms) |
|---|---|---:|---:|---:|---:|---|---:|---:|
| **Settings** | `com.android.settings` | Yes | Yes | 31 | 17 | Tap, Scroll | Run 1: True / Run 2: False | 3,934.92 |
| **Pinterest** | `com.pinterest` | Yes | Yes | 15 | 13 | Tap, Scroll | True (UI hash changed) | 3,678.41 |
| **Calculator** | `com.sec.android.app.popupcalculator` | Yes | Yes | 24 | 24 | Tap, Text Entry | N/A (not scrollable) | 2,800.71 |
| **Samsung Internet** | `com.sec.android.app.sbrowser` | Yes | Yes | 4 | 2 | Tap | N/A | 2,419.63 |
| **Samsung Notes** | `com.samsung.android.app.notes` | Yes (minimal) | Yes | 1 | 0 | None (requires visual/Artemis fallback) | N/A | 2,763.59 |
| **Canva** | `com.canva.editor` | Yes (splash/canvas) | **No** | 0 | 0 | None (**requires visual grounding**) | N/A | 3,266.94 |

*(Key finding: Apps such as `Pinterest`, `Settings`, and `Calculator` expose full structured accessibility trees and operate directly via `GenericUIEngine`, whereas `Canva` splash/canvas and custom overlays expose `0` interactive accessibility nodes and properly trigger `needs_visual_fallback=True` for Artemis visual grounding.)*

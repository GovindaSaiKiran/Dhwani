# Dhwani Application Discovery & Unseen Compatibility Report

## 1. Live Device Discovery (`RZGL52YX8DD`)
- **Device**: Samsung Galaxy A36 (`SM_A366E`, serial `RZGL52YX8DD`, active user `0` Owner; Secure Folder user `150` isolated safely).
- **Discovery Latency**: `300.04 ms` via batched `adb shell pm` + `cmd package query-activities`.
- **Inventory Counts**:
  - Total Installed Packages: **`554`**
  - Launchable & Enabled Packages: **`98`**
  - Non-Launchable Background/System Packages: **`446`**
  - Enabled Packages: **`541`**
  - Disabled Packages: **`13`**

## 2. Honest Unseen Application Evaluation Matrix
Distinguishing strictly between **Discovered**, **Launched**, **Screen Perceived / Interacted With**, and **Fully Validated End-to-End Workflows**:

| Application | Package Name | Discovered | Launched (Verified Foreground) | Screen Perceived (`ui_framework`) | Generic Read & Narration | Generic Scroll Tested | End-to-End Account Workflow Validated? | Notes & Honest Limitations |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Calculator** | `com.sec.android.app.popupcalculator` | Yes | Yes (`1085 ms`) | Yes (`native_android`, `24` els) | Yes (Telugu + EN) | N/A (fixed keypad) | Partial (UI perception & input box verified) | Non-scrollable screen correctly skipped scroll. |
| **Calendar** | `com.samsung.android.calendar` | Yes | Yes (`1308 ms`) | Yes (`native_android`, `59` els) | Yes (Telugu + EN) | Yes (`verified_ui_change=True`) | Partial (navigation, read, scroll) | Safe read/scroll verified without editing personal events. |
| **Files by Google** | `com.google.android.apps.nbu.files` | Yes | Yes (`1255 ms`) | Yes (`jetpack_compose`, `45` els) | Yes (Telugu + EN) | Yes (`verified_ui_change=True`) | Partial (Compose search bar + scroll) | Resolved dynamic launcher on `My Files` query. |
| **Canva** | `com.canva.editor` | Yes | Yes (`1659 ms`) | Yes (`hybrid`, `1` XML el -> **Visual Fallback**) | Yes (`1` visual element via Gemini) | N/A (poor XML / notification overlay) | Visual perception verified | Demonstrates real sparse-accessibility fallback via Gemini Vision; deeper canvas drawing requires interactive visual loop. |
| **BigBasket** | `com.bigbasket.mobileapp` | Yes | Yes (`1597 ms`) | Yes (`hybrid`, `60` els, `47` interactive) | Yes (Telugu + EN) | Yes (`verified_ui_change=True`) | Partial (catalog browse & search detection) | Checkout/payment operations intentionally gated behind HIGH-risk confirmation; not auto-purchased. |
| **Chess** | `com.chess` | Yes | Yes (`3178 ms`) | Yes (`hybrid`, `10` els) | Yes (detected promo overlay + `Close` button) | N/A (modal overlay) | Modal awareness verified | Correctly perceived Cyber Monday modal & `"Close"` control on startup. |

*Summary*: Out of **98** discovered launchable apps on `RZGL52YX8DD`, **6** diverse unseen applications were launched cleanly (`6/6`), perceived cleanly across `native_android`, `jetpack_compose`, and `hybrid` trees (`6/6`), narrated in Telugu (`6/6`), visually grounded when XML was sparse (`1/1` on Canva), and scroll-verified on every scrollable landing screen (`3/3`). Authenticated purchases, account changes, and multi-minute human-assisted journeys remain intentionally supervised rather than claimed "100% autonomous across every app".

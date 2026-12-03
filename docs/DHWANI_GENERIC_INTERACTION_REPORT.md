# Dhwani Generic UI Interaction Primitives Report

## 1. Reusable App-Agnostic Primitives ([dhwani/ui_engine.py](../dhwani/ui_engine.py))
All UI interactions operate exclusively on `UIStateSnapshot`, live display geometry (`wm size`), and semantic/visual grounding — zero per-application automation scripts exist.

| Category | Primitive | Capability & Verification Mechanism |
| :--- | :--- | :--- |
| **Observation** | `observe_ui(serial)` | Live `fg_pkg`, `fg_act`, `wm size`, XML tree + framework classification + `UIUnderstanding` + conditional visual fallback. |
| **Observation** | `read_visible_content(serial)` | Extracts visible text labels & interactive options, returning localized Telugu/English accessibility summary (`0.01–0.02 ms` post-observation). |
| **Observation** | `wait_for_ui_change(serial)` | Condition-based bounded polling (`poll_interval_s=0.35–0.45s`, `timeout_s=1.2–2.5s`) comparing `hierarchy_hash` and `foreground_package`. |
| **Interaction** | `tap_element(serial, query)` | Fuzzy/token-scored accessible target selection (`label`, `text`, `content-desc`, `hint`, `resource-id`), ambiguity tie protection, HIGH-risk control gate (`allow_high_risk`), cache invalidation, and post-tap UI transition check. |
| **Interaction** | `tap_visual_fallback(serial, query)` | Captures PNG screenshot -> Gemini multimodal `0..1000` coordinate grounding -> scales to real `wm size` pixels -> safety/confidence check (`>= 0.65`) -> taps & verifies UI change. |
| **Interaction** | `long_press_element(serial, query)` | Duration swipe gesture (`>= 450ms`) at live element center with cache invalidation & hash check. |
| **Interaction** | `enter_text(serial, text, field_query)` | Locates accessible editable field (`EditText`, `AutoCompleteTextView`, Compose/WebView hint or input-id field), blocks password fields, optionally clears, types via `ADBService`, and verifies inserted text or UI hash change. |
| **Interaction** | `clear_text_field(serial, query)` | Focuses editable field, moves to end (`KEYCODE_MOVE_END = 123`), deletes bounded character count (`KEYCODE_DEL = 67`), and invalidates cache. |
| **Interaction** | `toggle_control(serial, query, desired_state)` | Checks `checkable`/`checked` BEFORE tapping (avoids flipping already-desired state), taps, invalidates cache, and re-observes to verify update. |
| **Interaction** | `select_option(serial, option_query)` | Selects visible menu items, tabs, list entries, and dialog buttons generically via verified tap. |
| **Navigation** | `scroll(serial, direction)` | Resolution-independent swipe computed proportionally from live `wm size` (`0.50*W, 0.72*H -> 0.50*W, 0.25*H` for `down`; `up`/`left`/`right` supported) + post-scroll content load check. |

## 2. Live Generic Scroll & Read Verification (`RZGL52YX8DD`)
- **Calendar** (`com.samsung.android.calendar`): `read_visible_content` succeeded + `scroll("down")` verified UI hierarchy update (`scroll_ok=True, scroll_verified_ui_change=True`).
- **Files by Google** (`com.google.android.apps.nbu.files`): `read_visible_content` succeeded + `scroll("down")` verified UI hierarchy update (`scroll_ok=True, scroll_verified_ui_change=True`).
- **BigBasket** (`com.bigbasket.mobileapp`): `read_visible_content` succeeded + `scroll("down")` verified UI hierarchy update (`scroll_ok=True, scroll_verified_ui_change=True`).
- **Calculator**, **Canva**, **Chess**: `read_visible_content` succeeded cleanly (including Gemini multimodal fallback on Canva's sparse 1-node tree); non-scrollable initial landing screens accurately reported `scroll_tested=False` without fabricating a scroll action.

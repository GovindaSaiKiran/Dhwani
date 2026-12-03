# Dhwani Universal UI Perception Report

## 1. Architecture Implemented
- **Module**: [dhwani/ui_perception.py](../dhwani/ui_perception.py) paired with [dhwani/ui_engine.py](../dhwani/ui_engine.py) (`GenericUIEngine`) and multimodal Gemini support in [dhwani/llm_client.py](../dhwani/llm_client.py) (`DhwaniLLMClient.generate_multimodal_json`).
- **Dual-Channel Perception Pipeline**:
  1. **Preferred Structured Channel (`uiautomator dump`)**: Extracts normalized `UIElement` records preserving text, content-desc, hint, resource-id, class name, package, parent-child `parent_index` and `depth`, clickable/long-clickable/scrollable/checkable/checked/focused/selected/editable/password flags, screen bounds, and region classification (`top_bar`, `middle_content`, `bottom_bar`, `center_card_or_dialog`).
  2. **UI Framework Classifier (`detect_ui_framework_from_xml`)**: Classifies `native_android`, `jetpack_compose`, `webview`, `react_native`, `flutter`, `custom_drawn`, `hybrid`, and `unknown` dynamically per screen without app-specific rules.
  3. **Multimodal Visual Grounding Fallback (`visual_ground_target`)**: Triggered automatically when hierarchy is absent or `accessibility_quality` is `none`/`poor` (e.g., Flutter/canvas apps). Captures screenshot PNG, scales >220 KB images cleanly via Pillow (`1080px` max edge JPEG `q=78`), requests `0..1000` normalized coordinates from Gemini (`gemini-flash-lite-latest` / fallback), converts to live `wm size` pixels, checks visual `sensitive_gate` + `risk_level`, and immediately unlinks local temp screenshots for privacy.
  4. **Stale-Observation Guard (`UIStateCache`)**: Caches per-device `UIStateSnapshot` up to `2.0s` TTL ONLY when no mutation occurred; invalidated immediately (`invalidate_observation`) on tap, long-press, enter text, clear text, scroll, or toggle, and bypassed (`force_refresh=True, use_cache=False`) at the start of every autonomous goal cycle.

## 2. Live Multi-Framework Device Observations (`RZGL52YX8DD`)
Measured on connected Samsung Galaxy A36 (`SM_A366E`, serial `RZGL52YX8DD`) via [tools/eval_universal_android.py](../tools/eval_universal_android.py):

| Application | Framework Detected | Accessibility Quality | Elements (Interactive) | Visual Fallback Invoked? | Observe Latency (ms) | Cache Hit (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Calculator (`com.sec.android.app.popupcalculator`) | `native_android` | `high` | 24 (24) | No | `3189.86` | `0.00` |
| Calendar (`com.samsung.android.calendar`) | `native_android` | `high` | 59 (11) | No | `2364.09` | `0.01` |
| Files by Google (`com.google.android.apps.nbu.files`) | `jetpack_compose` | `high` | 45 (23) | No | `3633.08` | `0.02` |
| Canva (`com.canva.editor`) | `hybrid` | `poor` | 1 (1) | **Yes** (`1` visual element detected) | `10761.60` | `0.02` |
| BigBasket (`com.bigbasket.mobileapp`) | `hybrid` | `high` | 60 (47) | No | `7173.34` | `0.01` |
| Chess (`com.chess`) | `hybrid` | `high` | 10 (3) | No | `3945.00` | `0.01` |

## 3. Unit Coverage Across Interface Technologies
Verified in [tests/test_universal_autonomous_engine.py](../tests/test_universal_autonomous_engine.py):
- Jetpack Compose (`androidx.compose.ui.platform.ComposeView` + focused `android.view.View` hint inputs) -> `jetpack_compose`.
- Flutter (`io.flutter.embedding.android.FlutterView`, 0 accessible children) -> `flutter`, triggers `visual_fallback_recommended=True` + Gemini coordinate grounding `norm(750, 250)` scaled on `1200x2000` to `(900, 500)`.
- WebView (`android.webkit.WebView`) -> `webview`/`hybrid`.
- React Native (`com.facebook.react.ReactRootView`) -> `react_native`.

# Dhwani Safety, Privacy & Accessibility Report

## 1. Risk Classification & Zero-Bypass Security Controls
Implemented across [dhwani/ui_perception.py](../dhwani/ui_perception.py), [dhwani/goal_planner.py](../dhwani/goal_planner.py), [dhwani/autonomous_executor.py](../dhwani/autonomous_executor.py), and [dhwani/ui_engine.py](../dhwani/ui_engine.py):

- **Dynamic Control Risk Classifier (`classify_control_risk`)**:
  - `LOW`: Navigation, reading screen content, scrolling, opening menus/settings, dismiss dialogs. Executed directly after user request.
  - `MEDIUM`: Non-destructive download/save/toggle/share selection.
  - `HIGH`: Controls matching `pay`, `pay now`, `checkout`, `place order`, `buy now`, `confirm booking`, `transfer`, `send money`, `delete`, `remove account`, `uninstall`, `factory reset`, `send`, `submit`. Never auto-tapped (`allow_high_risk=False` enforces `waiting_for_confirmation`), verified by `test_high_risk_control_never_auto_executes_without_confirmation`.
- **Protected Screen & Anti-Bypass Enforcement**:
  - `_detect_sensitive_ui()` and visual fallback `sensitive_gate` immediately pause execution (`status="waiting_for_user"`) whenever password inputs, PIN prompts, OTP entry, biometrics, CAPTCHAs, or financial/keyguard apps (`gpay`, `phonepe`, `paytm`, `keyguard`, `authenticator`) are detected.
  - Verified by `test_closed_loop_popup_recovery_scroll_search_and_security_gates`: zero taps occur once OTP screen is visible.

## 2. Privacy Safeguards
- Ephemeral local screenshots pulled for visual grounding (`.tmp_shots/shot_<serial>.png`) are deleted (`local_path.unlink(missing_ok=True)`) in a `finally` block immediately after reading bytes into memory inside `capture_and_pull_screenshot()`.
- Visual grounding skips screenshot LLM transmission completely whenever `sensitive_screen` is `True`.
- Short-term conversation memory keeps OTP/PIN/secret values redacted (`[SENSITIVE_REDACTED]`), and preference memory enforces explicit user consent.

## 3. Elderly, Rural & Low-Vision Accessibility Design
- **Semantic Preference over Blind Coordinates**: Always resolves controls via Accessibility `text`, `content-desc`, `hint`, and `resource-id` first; visual coordinates run only as a grounded fallback.
- **Natural Telugu Screen Narration (`spoken_summary_te`)**: Every live screen observation produces simple, jargon-free Telugu summaries (`"ఇప్పుడు ... స్క్రీన్ లో ఉన్నారు. కనిపిస్తున్నవి: ..."`), validated across all 6 real apps on `RZGL52YX8DD`.
- **Non-Blaming Pause & Error Communication**: Security pauses (`waiting_for_user`) and confirmations explain plainly in Telugu why user assistance is needed without internal stack traces or ADB errors.
- **WebUI Accessibility ([web_ui.py](../web_ui.py))**: Live `#uiPerceptionCard` includes `role="region"`, `aria-label`, accessible inspect button, and safety pause banner integrated with existing screen-reader live regions (`aria-live="polite"`) and Stop/Cancel controls.

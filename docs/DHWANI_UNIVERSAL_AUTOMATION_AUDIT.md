# Dhwani Universal Android Automation & Perception Audit (Phase Zero)

## 1. Executive Summary
This audit inspects Dhwani's complete discovery, resolution, UI inspection, planning, hybrid execution, Artemis runner, conversational routing, and WebUI layers prior to implementing the **Universal Android Application Understanding & Autonomous Task Execution Engine**.

All 10 audit questions from Section 3 were verified directly against source files and live device state (`ADB` attached device `RZGL52YX8DD`, Samsung `SM_A366E`).

---

## 2. Inspection Matrix (Existing Capabilities vs. Confirmed Deficiencies)

| Audit Question | Existing Implementation Inspected | Confirmed Status & Root-Cause Deficiencies |
| :--- | :--- | :--- |
| **1. Are all eligible launchable apps discovered?** | [dhwani/app_inventory.py](../dhwani/app_inventory.py): `AppInventoryService.refresh()` runs batched `pm list packages -e/-d/-s/-3`, `cmd package query-activities -a MAIN -c LAUNCHER`, and `_enrich_package_metadata()`. | **Partially working / Gaps**: `pm list users` defaults `user_id = 0` instead of querying active foreground user (`am get-current-user`). Compiled resource app labels often show `nonLocalizedLabel=null`, causing generic package-segment fallbacks for obscure/regional apps. |
| **2. Are display names resolved cleanly?** | [dhwani/app_resolver.py](../dhwani/app_resolver.py): `DynamicAppResolver.resolve()` ranks `user_alias`, `package_id`, `exact_label`, `alias`, `token_match`, `fuzzy/_phonetic_norm`, plus `_transliterate_indic_to_latin()` and `allow_refresh=True` on `not_found`. [dhwani/adb_service.py](../dhwani/adb_service.py): `open_app()` checks inventory first. | **Mostly working / Gaps**: No multilingual synonym/category resolution for goal descriptions (e.g., *"my notes app"* or *"browser"*) when the exact name isn't spoken. `open_app()` still falls back to static `CATEGORY_FALLBACKS` (`APP_REGISTRY`) for alternative suggestions rather than discovered inventory neighbors. |
| **3. Do unknown apps trigger an inventory refresh?** | `DynamicAppResolver.resolve()` refreshes `get_inventory(serial, force_refresh=True)` once when initial lookup returns `not_found` and cache wasn't just built. | **Working** (preserve as-is; add explicit refresh hook after package/install failures). |
| **4. Do generic UI tools operate independently of app names?** | [dhwani/ui_engine.py](../dhwani/ui_engine.py): `GenericUIEngine` uses XML `uiautomator dump`, `find_elements()`, `tap_element()`, `long_press_element()`, `enter_text()`, `clear_text_field()`, `scroll()`, `wait_for_ui_change()`, and `infer_available_operations()`. | **Critical Gaps**: (a) `scroll()` hardcodes `1080x2400` coordinates `(540,1650)->(540,550)`; (b) `parse_uiautomator_xml()` discards hierarchy depth/parent-child tree, `focused`, `selected`, `checkable`, `hint`, and Compose/WebView/Flutter containers; (c) visual screenshot fallback only captures `/sdcard/dhwani_ui_shot.png` without pulling or grounding controls via multimodal vision/OCR. |
| **5. Can the agent understand a screen it has never encountered?** | `GenericUIEngine.observe_ui()` + `infer_available_operations()` returns flat `clickable`/`editable` lists without semantic grouping, framework type, screen summary, or multimodal visual fallback. | **Missing**: No semantic screen interpreter (`UIScreenUnderstanding`), no Android UI framework detector (`Native` vs `Compose` vs `WebView` vs `ReactNative` vs `Flutter` vs `Custom`), no spoken accessibility description generator, and no vision-grounded element localization fallback. |
| **6. Does task planning depend on predefined app-specific instructions?** | [dhwani/multitask.py](../dhwani/multitask.py): `build_multitask_plan()` splits clauses on conjunctions (`and`/`then`/`,`) and maps deterministic verbs via [dhwani/intent.py](../dhwani/intent.py). | **Critical Deficiency**: Planning is purely string-clause decomposition. There is **no goal-based planner** receiving `(user_goal, live_ui_snapshot, device_inventory, available_primitives, permissions)` and producing structured adaptive steps with semantic targets, risk levels, and verification conditions. Moreover, `intent.py:511` `_ACTIONABLE_UI_TOKENS` rejects unfamiliar general UI goals <3 words (`"read screen"`, `"open downloads"`). |
| **7. Can the executor recover when application layout changes?** | `HybridTaskExecutor.execute_plan()` (`multitask.py:377`) runs single-step regex match (`_try_generic_ui_step`) or cold-launches `ArtemisRunner`. If a generic UI tap/type fails or layout shifts, there is no closed-loop re-observe -> re-plan -> alternative search cycle. | **Missing**: No closed-loop `OBSERVE -> UNDERSTAND -> PLAN -> VALIDATE -> ACT -> OBSERVE AGAIN -> VERIFY` controller (`AutonomousUIExecutor`) inside Dhwani with bounded action/reasoning budgets, alternative scroll/search recovery, and loop detection. |
| **8. Do different Android UI frameworks expose usable accessibility metadata?** | `ui_engine.py:166` treats `editable = ("EditText" in cls) or ("AutoCompleteTextView" in cls)` and skips nodes lacking `text`/`content-desc`/`clickable`/`scrollable`. | **Deficiency**: Jetpack Compose (`androidx.compose` / empty `clickable` wrappers with focused children), WebView (`android.webkit.WebView` with web hint/text), React Native (`com.facebook.react`), and Flutter (`io.flutter` / `SemanticsNode` / canvas Views with zero XML accessibility text) either miss `editable` classification or require visual screenshot grounding (`capture_screenshot` + VLM analysis). |
| **9. Does execution reuse stale screen information?** | `UIStateSnapshot` records `captured_at` and `hierarchy_hash`, but has no freshness/invalidation manager or automatic invalidation on ADB/UI mutations. | **Partial / Gap**: `GenericUIEngine` re-dumps XML per call (slow when unchanged) yet lacks an explicit `UIStateManager` with `invalidate(serial)` after every tap/type/scroll/launch and freshness verification before acting. |
| **10. Are failures, safety gates & partial progress reported accurately?** | `_detect_sensitive_ui()` checks `password`, PIN/OTP/CAPTCHA patterns, and sensitive packages; `HybridTaskExecutor` handles `partial` and `waiting_for_confirmation`; `ArtemisRunner` has bounded teardown (`3.0s` grace) and diagnostic sanitization. | **Partial / Gap**: Confirmation is gated statically on `SENSITIVE_INTENTS` / keyword strings (`SENSITIVE_GOAL_KEYWORDS`) rather than dynamic UI-level risk inspection (distinguishing `"Tap Pay ₹500"` = HIGH from `"Tap Settings"` = LOW), and CAPTCHA/OTP/biometric recovery pauses cleanly rather than letting users resume in-place. |

---

## 3. Components Preserved & Reused (No Rewrite Needed)
1. [dhwani/adb_service.py](../dhwani/adb_service.py): Multi-device discovery, shell error classifier, deterministic fast paths, `open_app()` / `close_app()` dynamic resolution & foreground verification.
2. [dhwani/app_inventory.py](../dhwani/app_inventory.py) & [dhwani/app_resolver.py](../dhwani/app_resolver.py): Batched PM discovery, Indic transliteration, ambiguity detection, `UserAliasStore`.
3. [dhwani/multitask.py](../dhwani/multitask.py) & [dhwani/artemis_runner.py](../dhwani/artemis_runner.py): Hybrid ADB + Artemis orchestration, parallel read-only probes, fast event-driven teardown.
4. [dhwani/language.py](../dhwani/language.py), [dhwani/conversation_engine.py](../dhwani/conversation_engine.py), [dhwani/llm_client.py](../dhwani/llm_client.py), [dhwani/dialogue_state.py](../dhwani/dialogue_state.py): Multilingual Telugu-first NLU, structured Gemini Flash-Lite / OpenRouter client (also extensible to multimodal screenshot visual grounding!), dialogue state isolation, preference consent store.
5. [dhwani/voice_session.py](../dhwani/voice_session.py) & [web_ui.py](../web_ui.py): One-shot + continuous voice capture, non-blocking TTS, accessible ARIA WebUI.

---

## 4. Target Architecture for Universal Autonomous Execution

```
User Goal (Voice / Text in Telugu/Indic/English)
   │
   ▼
ConversationalEngine + Language/Intent Gate
   ├─ CHAT / INFO / CLARIFY ─────────────────────────► Natural Localized Response (0 ADB)
   ├─ DETERMINISTIC FAST PATH (open app, vol, torch) ► ADBService (ms-level) + Verification
   └─ IN-APP / MULTI-STEP / UNFAMILIAR UI GOAL
         │
         ▼
   UniversalGoalPlanner (dhwani/goal_planner.py)
   ├─ Inputs: Goal, Intent, DialogueContext, DeviceInventory, Live UIStateSnapshot, Permissions
   ├─ Outputs: Ordered GoalSteps with risk_level (LOW|MEDIUM|HIGH), method, verification_condition
         │
         ▼
   Closed-Loop AutonomousExecutor (dhwani/autonomous_executor.py)
   ├─ Loop: OBSERVE (Accessibility XML + Visual Fallback) -> UNDERSTAND (Framework/Region/Sensitive)
   │        -> PLAN/ADAPT -> VALIDATE RISK/SAFETY -> ACT (GenericUIPrimitives) -> OBSERVE -> VERIFY
   ├─ Recoveries: Scroll-search, UI refresh, alternative accessible label, VLM screenshot grounding
   ├─ Pause Gates: HIGH risk confirmation ("Pay", "Send", "Delete"), OTP/PIN/CAPTCHA/Biometric
   └─ Escalation: Falls back cleanly to existing ArtemisRunner ONLY for deep unfamiliar visual workflows
```

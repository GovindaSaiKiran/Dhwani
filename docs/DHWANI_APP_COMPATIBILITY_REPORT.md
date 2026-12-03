# Dhwani — Universal Android Application Compatibility Report

**Date:** 2026-12-02  
**Device Under Test:** Samsung Galaxy A36 (`RZGL52YX8DD`)  

---

## 1. Live Application Launch Validation (`15 / 15` Validated with Foreground Confirmation)

All 15 sampled installed applications (13 third-party / unregistered in static `APP_REGISTRY` + 2 Samsung/Android core apps) launched cleanly via explicit component `am start -W -n <package/activity>` and passed `dumpsys activity activities` foreground verification (`100%` launch success rate, `P50 = 1,187.35 ms`, `P95 = 2,242.76 ms`):

| Application | Package Identifier | Launch Method | Verified Foreground Component | Latency (ms) | Notes / User Intervention |
|---|---|---|---|---:|---|
| **Canva** | `com.canva.editor` | `am_start_component` | `com.canva.editor/...SplashActivity` | 1,187.35 | Accessibility nodes empty on canvas splash -> Artemis visual fallback |
| **Notion** | `notion.id` | `am_start_component` | `notion.id/notion.local.id.MainActivity` | 2,094.76 | Standard launch verified |
| **GitHub** | `com.github.android` | `am_start_component` | `com.github.android/.main.MainActivity` | 1,475.31 | Standard launch verified |
| **Pinterest** | `com.pinterest` | `am_start_component` | `com.pinterest/...MainActivity` | 1,789.75 | Full interactive UI + scroll verified |
| **Samsung Notes** | `com.samsung.android.app.notes` | `am_start_component` | `com.samsung.android.app.notes/.memolist.MemoListActivity` | 553.13 | Minimal hierarchy on initial state -> visual fallback available |
| **Calculator** | `com.sec.android.app.popupcalculator` | `am_start_component` | `com.sec.android.app.popupcalculator/.Calculator` | 983.19 | Full accessible keypad controls (`24` interactive) |
| **Samsung Internet** | `com.sec.android.app.sbrowser` | `am_start_component` | `com.sec.android.app.sbrowser/.SBrowserMainActivity` | 1,410.71 | Accessible controls observed |
| **Google Tasks** | `com.google.android.apps.tasks` | `am_start_component` | `com.google.android.apps.tasks/.ui.TaskListsActivity` | 650.75 | Unregistered 3P Google app launched via inventory |
| **OneDrive** | `com.microsoft.skydrive` | `am_start_component` | `com.microsoft.skydrive/...StartSignInActivity` | 1,125.45 | **Requires user sign-in** (auth preserved, not bypassed) |
| **ixigo Trains** | `com.ixigo.train.ixitrain` | `am_start_component` | `com.ixigo.train.ixitrain/.TrainActivity` | 2,242.76 | Unregistered travel app launched via inventory |
| **Voice Recorder** | `com.sec.android.app.voicenote` | `am_start_component` | `com.sec.android.app.voicenote/.main.VNMainActivity` | 960.75 | Verified foreground launch |
| **Proton VPN** | `ch.protonvpn.android` | `am_start_component` | `ch.protonvpn.android/.RoutingActivity` | 2,003.02 | Security/VPN app launched; VPN consent requires user action |
| **Cricfy Tv** | `app.cricfy.tv` | `am_start_component` | `app.cricfy.tv/.activities.SplashActivity` | 909.63 | Third-party streaming app discovered & verified |
| **Netmirror** | `app.netmirror.netmirrornew` | `am_start_component` | `app.netmirror.netmirrornew/.MainActivity` | 835.44 | Third-party app discovered & verified |
| **Google Chrome** | `com.android.chrome` | `am_start_component` | `com.android.chrome/com.google.android.apps.chrome.Main` | 1,668.39 | Verified foreground launch |

---

## 2. Unsupported, Restricted, and Compatibility Boundaries (Honest Scope)

1. **Apps Requiring User Sign-In / Auth / OS Consent:** `OneDrive` landed on `StartSignInActivity`; `Proton VPN` / banking / UPI / password screens trigger Dhwani's `sensitive_screen` gate and require manual user action.
2. **Disabled Applications (`13` on `RZGL52YX8DD`):** e.g., `Microsoft Word` (`com.microsoft.office.word`) — accurately rejected as `disabled`.
3. **Non-Launchable System Packages (`446` on `RZGL52YX8DD`):** e.g., `com.android.systemui` — rejected cleanly as `not_launchable`.
4. **Canvas / WebView Apps Without Accessibility Trees:** `Canva` splash/editor (`0` accessible elements) requires Artemis vision-based grounding rather than direct `uiautomator` node selection.
5. **Secondary Encrypted Profiles (`User 150 Secure Folder`):** Isolated from standard ADB shell (`SecurityException` by Android OS); Dhwani intentionally operates only within accessible `User 0` without attempting privilege escalation.
6. **Localized Non-Latin App Names Without Prior Transliteration Rules:** As measured in the independent NL evaluation (`NL: 'కాన్వా ఓపెన్ చెయ్యి' -> CLARIFY`), Telugu/native-script unseen loanwords where script normalization partially strips suffixes need improved conversational phrase normalization (scheduled cleanly under the upcoming Conversational Intelligence milestone), while Kannada/Hindi/mapped Telugu commands (`'గూగుల్ మ్యాప్స్ ఓపెన్ చెయ్యి' -> com.google.android.apps.maps`, `'ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆಯಿರಿ' -> Settings`, `'सेटिंग्स खोलो' -> Settings`) resolved cleanly (`NL P50 = 35.67 ms`, `NL P95 = 417.92 ms`).

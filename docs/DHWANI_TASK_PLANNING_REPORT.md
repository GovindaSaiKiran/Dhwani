# DHWANI — Capability-Aware Task Planning & Execution Report

---

## 1. Safe Compound Multi-Clause Decomposition

- **Comma-Preserving Splitting ([`split_multitask_clauses`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/multitask.py#L165))**:
  Preserves geographic/list commas such as `"Cherlapally, Telangana"` and `"Palakollu, Andhra Pradesh"`, while splitting only on explicit separators (`;`, `and`/`then` + verb, Telugu `chesi`/`చేసి`/`tarvatha`).
- **Ordered Sub-Tasks in `RequestUnderstanding`**:
  - `"Open Where Is My Train and search trains from Cherlapally, Telangana to Palakollu, Andhra Pradesh."` → `[{"step": 1, "action": "OPEN_APP", "target_application": "Where is my Train"}, {"step": 2, "action": "TRAIN_SEARCH", "origin": "Cherlapally, Telangana", "destination": "Palakollu, Andhra Pradesh"}]`.
  - `"YouTube open chesi devotional songs play cheyyi."` → `[{"step": 1, "action": "OPEN_APP", "target_application": "YouTube"}, {"step": 2, "action": "YOUTUBE_PLAY_SEARCH", "query": "devotional songs"}]`.

---

## 2. Generic UI Automation & Validated Capabilities Only

[`DailyWorkflowCoordinator.start_travel_assistance`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/daily_workflows.py#L806) selects the installed railway app dynamically (`Where is my Train` / `ixigo Trains` / `IRCTC`), inspects live hierarchy nodes via [`GenericUIEngine`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/ui_engine.py) (`only_interactive=False` for Compose wrapper labels like `"From Station"` / `"To Station"`), fills station inputs cleanly, taps `"Find trains"`, and reads back only verified visible screen text. Any OTP/CAPTCHA/UPI payment screen stops automatically for user control.

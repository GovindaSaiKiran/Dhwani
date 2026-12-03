# Dhwani Performance Optimization & Telemetry Report

## 1. Empirical Component Latency Breakdown (`RZGL52YX8DD`)
Measured live via ADB on Samsung Galaxy A36 (`SM_A366E`, serial `RZGL52YX8DD`):

| Component / Stage | Measured Latency | Optimization Implemented |
| :--- | :---: | :--- |
| Full Device App Inventory Discovery (`554` pkgs, `98` launchable) | **`300.04 – 338.25 ms`** | Batched single shell call (`pm list -e/-d/-s/-3` + launcher query) with 5-minute TTL cache |
| Foreground Package Probe (`dumpsys activity activities`) | **`99.7 ms`** | Lightweight fast-path check cached within active cycle |
| Foreground Window Probe (`dumpsys window windows`) | **`103.6 ms`** | Used as secondary fallback only if activity probe misses |
| Live App Launch (`open_app` P50 / P95 across 6 apps) | **`1452.38 ms` / `3178.06 ms`** | Explicit `am start -W -n <component>` avoids cold Artemis launch |
| Fresh UI Hierarchy Observation (`uiautomator dump && cat`) | **`3570.5 ms`** (raw dump) / **`3789.04 ms`** (P50 `observe_ui`) | `UIStateCache` avoids duplicate dumps inside unchanged read/understand checks (`0.00–0.02 ms` cache hit), automatically invalidated on every mutating UI action |
| Sparse UI Multimodal Visual Fallback (Canva: `uiautomator` + PNG pull + Gemini Vision) | **`10761.60 ms`** | Invoked ONLY when `accessibility_quality` is `none`/`poor`; Pillow downscales screenshots >220 KB to max `1080px` JPEG (`q=78`) before upload |
| Spoken Content Extraction (`read_visible_content`) | **`0.01 – 0.02 ms`** | Zero extra ADB calls when supplied fresh `UIStateSnapshot` |
| Closed-Loop UI Automation (`AUTONOMOUS_UI_ENGINE`) vs Cold Artemis Subprocess | **`< 0.1s` (mock) / `~1–4s` per accessible step** vs **>15–30s** cold Artemis startup | `HybridTaskExecutor` resolves 1–8 step accessible UI tasks in-process via `AutonomousUIExecutor`, spawning `ArtemisRunner` only on `requires_artemis=True` |

## 2. Bottlenecks Confirmed & Remaining Latency Drivers
- Android's platform `uiautomator dump` daemon waiting for view-hierarchy idle (~`2.3–3.6s` on Samsung One UI) is the primary latency contributor during fresh UI observation; caching unchanged frames yields a >100,000x speedup for read-only inspection while forced post-action invalidation guarantees zero stale screen reuse.
- High-content hybrid apps (e.g., BigBasket with 60 rich nodes) incur higher UIAutomator serialization time (`7173.34 ms` end-to-end observation).
- Visual grounding adds ~`6–7s` (`screencap + pull + Gemini VLM`), so keeping accessibility XML as the default primary path saves ~`6s+` per turn on native and Compose screens.

# Dhwani Universal Goal Planning & Closed-Loop Task Execution Report

## 1. Universal Goal Planner ([dhwani/goal_planner.py](../dhwani/goal_planner.py))
`UniversalGoalPlanner` plans next actions dynamically from `(user_goal, normalized_text, dialogue_context, live UIStateSnapshot, launchable DeviceInventory, recent_action_history, permissions)` without per-app command templates or scripts:
- Produces `GoalActionStep` objects with explicit `action_id`, `intended_outcome`, `required_application`, `target_control`, `dependencies`, `parameters`, `execution_method`, `verification_condition`, `risk_level` (`LOW | MEDIUM | HIGH`), and `status`.
- Resolves target apps dynamically against `AppInventoryService.get_launchable_catalog()` (`match_goal_to_inventory_app`) or operates directly on the current foreground app.
- Automatically handles safe permission/dismiss modals (`Allow`, `While using the app`, `Dismiss`, `Skip`) prior to main steps.

## 2. Closed-Loop Execution Architecture ([dhwani/autonomous_executor.py](../dhwani/autonomous_executor.py))
Implements a bounded `OBSERVE -> UNDERSTAND -> PLAN -> VALIDATE -> ACT -> OBSERVE AGAIN -> VERIFY` control loop:
- **Stale Screen Elimination**: Calls `observe_ui(serial, force_refresh=True, use_cache=False)` at every autonomous step and invalidates `UIStateCache` upon every ADB UI mutation.
- **Recovery Behaviour**:
  1. Unexpected permission/onboarding dialog -> safe dismiss tap + re-observe.
  2. Missing control -> scroll down cleanly (`UI_SCROLL`) when scrollable container exists + re-observe.
  3. Poor/sparse XML -> switches transparently to visual multimodal grounding (`tap_visual_fallback`).
  4. Unrecoverable / complex visual flows -> escalates cleanly to existing `ArtemisRunner` ONLY when generic primitives cannot suffice.
- **Loop Prevention & Budgets**: Enforces `max_steps=8`, `max_consecutive_noops=2`, and `seen_state_actions` keyed by `(hierarchy_hash, execution_method, target_control)` so failing steps never loop endlessly.
- **Partial-Completion Honesty**: Tracks completed steps individually and reports exact partial progress if a later step hits an error or requires user intervention.

## 3. Unified Integration ([dhwani/multitask.py](../dhwani/multitask.py), [dhwani/pipeline.py](../dhwani/pipeline.py))
- Preserves fast-path deterministic ADB for system/hardware intents (`OPEN_APP`, `OPEN_SETTINGS`, `GO_HOME`, `TURN_ON_FLASHLIGHT`, `GET_DEVICE_STATUS`) with zero Artemis overhead.
- Routes `ARTEMIS_UI` steps inside `HybridTaskExecutor` through `GenericUIEngine` -> `AutonomousUIExecutor` first, falling back to `ArtemisRunner` ONLY when `requires_artemis=True`.
- Shares unified `request_id`, `device_serial`, `task_plan`, `autonomous_trace`, and cancellation state cleanly.

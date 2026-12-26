"""Closed-Loop Autonomous UI Execution Engine: OBSERVE -> UNDERSTAND -> PLAN -> VALIDATE -> ACT -> VERIFY."""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Callable

from dhwani.goal_planner import GoalActionStep, UniversalGoalPlanner


@dataclass
class AutonomousTrace:
    """Complete verification, timing, and safety record of a closed-loop execution."""

    request_id: str
    device_serial: str
    goal: str
    status: str  # completed | partial | waiting_for_confirmation | waiting_for_user | failed | cancelled
    message: str
    steps_executed: list[dict[str, Any]] = field(default_factory=list)
    completed_outcomes: list[str] = field(default_factory=list)
    last_snapshot: dict[str, Any] = field(default_factory=dict)
    pending_confirmation: dict[str, Any] | None = None
    requires_artemis: bool = False
    artemis_goal: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "device_serial": self.device_serial,
            "goal": self.goal,
            "status": self.status,
            "message": self.message,
            "steps_executed": list(self.steps_executed),
            "completed_outcomes": list(self.completed_outcomes),
            "last_snapshot": dict(self.last_snapshot),
            "pending_confirmation": self.pending_confirmation,
            "requires_artemis": self.requires_artemis,
            "artemis_goal": self.artemis_goal,
            "metrics": dict(self.metrics),
        }


class AutonomousUIExecutor:
    """Executes general Android UI goals cleanly in a bounded observe-plan-act-verify loop."""

    def __init__(
        self,
        adb_service: Any,
        ui_engine: Any,
        planner: UniversalGoalPlanner | None = None,
        max_steps: int = 8,
        max_consecutive_noops: int = 2,
    ):
        self.adb = adb_service
        self.ui = ui_engine
        self.planner = planner or UniversalGoalPlanner(llm_client=getattr(ui_engine, "llm", None))
        self.max_steps = max(1, int(max_steps if max_steps != 8 else 12))
        self.max_consecutive_noops = max(1, int(max_consecutive_noops if max_consecutive_noops != 2 else 3))

    def run_goal(
        self,
        request_id: str,
        serial: str,
        goal_text: str,
        normalized_text: str,
        confirmed: bool = False,
        lang: str = "te-IN",
        dialogue_context: dict[str, Any] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        on_spoken_progress: Callable[[str], None] | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> AutonomousTrace:
        t_start = time.perf_counter()
        is_te = (lang or "").startswith("te")
        history: list[dict[str, Any]] = []
        completed_outcomes: list[str] = []
        seen_state_actions: set[tuple[str, str, str]] = set()
        consecutive_noops = 0

        metrics = {
            "observe_ms_total": 0.0,
            "plan_ms_total": 0.0,
            "act_ms_total": 0.0,
            "verify_ms_total": 0.0,
            "llm_calls": 0,
            "screenshot_calls": 0,
            "retries": 0,
            "loop_steps": 0,
        }

        def _emit(name: str, payload: dict[str, Any]) -> None:
            if on_event:
                try:
                    on_event(name, {"request_id": request_id, "device_serial": serial, **payload})
                except Exception:
                    pass

        catalog = self.adb.inventory.get_launchable_catalog(serial, limit=80)
        last_snap_summary: dict[str, Any] = {}

        for step_idx in range(1, self.max_steps + 1):
            if is_cancelled and is_cancelled():
                return self._finish(
                    request_id, serial, goal_text,
                    status="cancelled",
                    message=("సరే అండీ, ఈ పని ఆపేశాను." if is_te else "Task cancelled by user."),
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            metrics["loop_steps"] = step_idx

            # 1. OBSERVE (always capture fresh live UI on every autonomous turn)
            t_obs = time.perf_counter()
            snap = self.ui.observe_ui(serial, force_refresh=True, use_cache=False)
            metrics["observe_ms_total"] += (time.perf_counter() - t_obs) * 1000.0
            if is_cancelled and is_cancelled():
                return self._finish(
                    request_id, serial, goal_text,
                    status="cancelled",
                    message=("సరే అండీ, ఈ పని ఆపేశాను." if is_te else "Task cancelled by user."),
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )
            if snap.screenshot_path:
                metrics["screenshot_calls"] += 1
            last_snap_summary = snap.summary_dict()
            _emit("ui_observation", {"step": step_idx, "snapshot": last_snap_summary})

            # 2. UNDERSTAND & PLAN next step
            step: GoalActionStep = self.planner.plan_next_step(
                step_index=step_idx,
                goal_text=goal_text,
                normalized_text=normalized_text,
                ui_snapshot=snap,
                inventory_catalog=catalog,
                action_history=history,
                dialogue_context=dialogue_context,
                lang=lang,
            )
            metrics["plan_ms_total"] += step.latency_ms
            if step.llm_used:
                metrics["llm_calls"] += 1
            if is_cancelled and is_cancelled():
                return self._finish(
                    request_id, serial, goal_text,
                    status="cancelled",
                    message=("సరే అండీ, ఈ పని ఆపేశాను." if is_te else "Task cancelled by user."),
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            # 3. VALIDATE terminal/pause/safety gates BEFORE acting
            if step.execution_method == "COMPLETE":
                spoken = step.parameters.get("spoken_prompt") or (
                    f"మీరు చెప్పిన పని పూర్తయింది: {', '.join(completed_outcomes) or goal_text}"
                    if is_te
                    else f"Completed: {', '.join(completed_outcomes) or goal_text}"
                )
                return self._finish(
                    request_id, serial, goal_text,
                    status="completed",
                    message=spoken,
                    history=history,
                    completed=completed_outcomes or [step.intended_outcome],
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            if step.execution_method == "PAUSE_FOR_SECURITY":
                spoken = step.parameters.get("spoken_prompt") or step.reason
                _emit("safety_pause", {"reason": step.reason, "message": spoken})
                return self._finish(
                    request_id, serial, goal_text,
                    status="waiting_for_user",
                    message=spoken,
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            if step.execution_method == "ASK_USER":
                spoken = step.parameters.get("spoken_prompt") or (
                    "దయచేసి తర్వాతి ఆప్షన్ ఏదో స్పష్టంగా చెప్పండి." if is_te else "Please clarify what option you want to choose."
                )
                st = "partial" if completed_outcomes else "failed"
                return self._finish(
                    request_id, serial, goal_text,
                    status=st,
                    message=spoken,
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            if step.execution_method == "ARTEMIS_DELEGATE":
                return self._finish(
                    request_id, serial, goal_text,
                    status="partial" if completed_outcomes else "failed",
                    message="Handing off to Artemis deep visual execution.",
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    requires_artemis=True,
                    artemis_goal=goal_text,
                    metrics=metrics,
                    t_start=t_start,
                )

            # High-risk human confirmation gate (never auto-approve Pay/Send/Purchase/Delete)
            if step.risk_level == "HIGH" and not confirmed:
                tgt_lbl = step.target_control or step.intended_outcome
                q = (
                    f"ఇది ముఖ్యమైన చర్య: '{tgt_lbl}'. దయచేసి ముందుకు వెళ్లాలా? అవును లేదా వద్దు అని చెప్పండి."
                    if is_te
                    else f"High-impact action '{tgt_lbl}' requires your approval. Confirm proceeding?"
                )
                _emit("safety_pause", {"reason": "high_risk_confirmation", "action": tgt_lbl, "message": q})
                return self._finish(
                    request_id, serial, goal_text,
                    status="waiting_for_confirmation",
                    message=q,
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    pending_confirmation={
                        "request_id": request_id,
                        "type": "autonomous_high_risk",
                        "original_text": goal_text,
                        "selected_device": serial,
                        "language_hint": lang,
                        "action": step.to_dict(),
                        "question": q,
                    },
                    metrics=metrics,
                    t_start=t_start,
                )

            # Duplicate (state_hash, method, target) loop prevention
            sig = (snap.hierarchy_hash or "", step.execution_method, (step.target_control or "").lower())
            if sig in seen_state_actions:
                break
            seen_state_actions.add(sig)

            # 4. ACT
            if on_progress:
                try:
                    on_progress({"request_id": request_id, "step": step_idx, "status": "IN_PROGRESS", "detail": step.intended_outcome})
                except Exception:
                    pass

            t_act = time.perf_counter()
            act_res = self._execute_single_step(serial, step, snap, lang=lang, allow_high_risk=confirmed)
            metrics["act_ms_total"] += (time.perf_counter() - t_act) * 1000.0
            if is_cancelled and is_cancelled():
                return self._finish(
                    request_id, serial, goal_text,
                    status="cancelled",
                    message=("సరే అండీ, ఈ పని ఆపేశాను." if is_te else "Task cancelled by user."),
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            # 5. VERIFY & RECORD
            rec = {
                **step.to_dict(),
                "ok": bool(act_res.get("ok")),
                "verified_ui_change": bool(act_res.get("verified_ui_change", False)),
                "result_message": str(act_res.get("message") or ""),
                "visual_grounded": bool(act_res.get("visual_grounded", False)),
            }

            if act_res.get("blocked_by_security"):
                history.append(rec)
                _emit("autonomous_step", {"step": step_idx, "trace": rec})
                return self._finish(
                    request_id, serial, goal_text,
                    status="waiting_for_user",
                    message=act_res.get("message", "Protected screen active."),
                    history=history,
                    completed=completed_outcomes,
                    last_snap=act_res.get("post_snapshot") or last_snap_summary,
                    metrics=metrics,
                    t_start=t_start,
                )

            if act_res.get("requires_confirmation"):
                q = act_res.get("message") or "Please confirm before continuing."
                history.append(rec)
                _emit("autonomous_step", {"step": step_idx, "trace": rec})
                return self._finish(
                    request_id, serial, goal_text,
                    status="waiting_for_confirmation",
                    message=q,
                    history=history,
                    completed=completed_outcomes,
                    last_snap=last_snap_summary,
                    pending_confirmation={
                        "request_id": request_id,
                        "type": "autonomous_high_risk",
                        "original_text": goal_text,
                        "selected_device": serial,
                        "language_hint": lang,
                        "action": step.to_dict(),
                        "question": q,
                    },
                    metrics=metrics,
                    t_start=t_start,
                )

            # Visual fallback recovery if hierarchy tap missed a target
            if (
                not act_res.get("ok")
                and act_res.get("needs_visual_fallback")
                and step.execution_method == "UI_TAP"
                and step.target_control
                and self.ui.llm is not None
                and self.ui.llm.is_configured()
            ):
                metrics["retries"] += 1
                vis_res = self.ui.tap_visual_fallback(serial, step.target_control)
                if vis_res.get("ok"):
                    act_res = vis_res
                    rec["ok"] = True
                    rec["visual_grounded"] = True
                    rec["verified_ui_change"] = bool(vis_res.get("verified_ui_change", False))
                    rec["result_message"] = vis_res.get("message", "")

            history.append(rec)
            _emit("autonomous_step", {"step": step_idx, "trace": rec})

            if act_res.get("ok"):
                completed_outcomes.append(step.intended_outcome)
                # Read-only or explicit UI_READ / UI_TAP_SEQUENCE with read_after succeed cleanly
                if step.execution_method == "UI_READ" or (step.execution_method == "UI_TAP_SEQUENCE" and (step.parameters or {}).get("read_after")):
                    return self._finish(
                        request_id, serial, goal_text,
                        status="completed",
                        message=act_res.get("message", "Completed UI action."),
                        history=history,
                        completed=completed_outcomes,
                        last_snap=act_res.get("snapshot") or act_res.get("post_snapshot") or last_snap_summary,
                        metrics=metrics,
                        t_start=t_start,
                    )
                step_ack = (
                    f"స్టెప్ {step_idx}: {step.intended_outcome}."
                    if is_te
                    else f"Step {step_idx}: {step.intended_outcome}."
                )[:95]
                if on_progress:
                    try:
                        on_progress({"request_id": request_id, "step": step_idx, "status": "COMPLETED", "detail": step_ack})
                    except Exception:
                        pass
                if on_spoken_progress:
                    try:
                        on_spoken_progress(step_ack)
                    except Exception:
                        pass
                if act_res.get("verified_ui_change") or step.execution_method in {"ADB_OPEN_APP", "UI_ENTER_TEXT", "UI_TOGGLE"}:
                    consecutive_noops = 0
                else:
                    consecutive_noops += 1
            else:
                consecutive_noops += 1

            if consecutive_noops >= self.max_consecutive_noops:
                break

        if completed_outcomes and all(h.get("ok") for h in history):
            return self._finish(
                request_id, serial, goal_text,
                status="completed",
                message=("పూర్తయింది: " + ", ".join(completed_outcomes)) if is_te else f"Completed: {', '.join(completed_outcomes)}.",
                history=history,
                completed=completed_outcomes,
                last_snap=last_snap_summary,
                metrics=metrics,
                t_start=t_start,
            )

        if completed_outcomes:
            fail_reason = next((h.get("result_message") for h in reversed(history) if not h.get("ok")), "next UI step could not be verified")
            msg = (
                f"కొంత పూర్తయింది ({', '.join(completed_outcomes)}), కానీ తర్వాత ఆగిపోయింది: {fail_reason}"
                if is_te
                else f"Partially completed ({', '.join(completed_outcomes)}), stopped because: {fail_reason}"
            )
            return self._finish(
                request_id, serial, goal_text,
                status="partial",
                message=msg,
                history=history,
                completed=completed_outcomes,
                last_snap=last_snap_summary,
                metrics=metrics,
                t_start=t_start,
            )

        last_err = history[-1].get("result_message") if history else "Screen could not be operated reliably."
        return self._finish(
            request_id, serial, goal_text,
            status="failed",
            message=(f"క్షమించండి, ఆ పని పూర్తి కాలేదు: {last_err}" if is_te else f"Could not complete task reliably: {last_err}"),
            history=history,
            completed=completed_outcomes,
            last_snap=last_snap_summary,
            metrics=metrics,
            t_start=t_start,
        )

    def _execute_single_step(
        self,
        serial: str,
        step: GoalActionStep,
        snap: Any,
        lang: str,
        allow_high_risk: bool,
    ) -> dict[str, Any]:
        m = step.execution_method
        tgt = step.target_control or ""
        params = step.parameters or {}

        if m == "ADB_OPEN_APP":
            pkg = step.required_application if (step.required_application and "." in step.required_application) else None
            return self.adb.open_app(tgt or (pkg or ""), serial, explicit_package=pkg)
        if m == "ADB_KEYEVENT":
            kc = int(params.get("keycode", 4))
            return self.adb.send_keyevent(kc, str(params.get("description", f"keyevent {kc}")), serial)
        if m == "UI_TAP":
            return self.ui.tap_element(serial, query=tgt, snapshot=snap, verify=True, allow_high_risk=allow_high_risk)
        if m == "UI_TAP_SEQUENCE":
            labels = [str(x) for x in (params.get("sequence") or params.get("labels") or []) if str(x).strip()]
            if not labels:
                return {"ok": False, "message": "No button sequence provided."}
            tapped: list[str] = []
            cur_snap = snap
            for lbl in labels:
                matches = self.ui.find_elements(cur_snap, query=lbl, only_interactive=False)
                if not matches:
                    # Handle operator aliases on different Android Calculator apps (Samsung / Google)
                    alt_map = {
                        "+": ["plus", "add", "+"],
                        "-": ["minus", "subtract", "−", "-"],
                        "*": ["multiply", "times", "×", "x", "*"],
                        "/": ["divide", "÷", "/"],
                        "=": ["equals", "equal", "="],
                    }
                    for alt in alt_map.get(lbl, []):
                        matches = self.ui.find_elements(cur_snap, query=alt, only_interactive=False)
                        if matches:
                            break
                if not matches:
                    return {"ok": False, "message": f"Button '{lbl}' not visible on current screen."}
                cx, cy = matches[0][1].center
                res = self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
                if not res.ok:
                    return {"ok": False, "message": f"Tap failed on '{lbl}'."}
                tapped.append(lbl)
                time.sleep(0.12)
            self.ui.invalidate_observation(serial, reason="tap_sequence")
            if params.get("read_after"):
                time.sleep(0.35)
                post = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
                texts = [t for t in (post.understanding.visible_text_blocks if post.understanding else []) if t]
                summary = ", ".join(texts[:4]) if texts else f"Entered {''.join(tapped)}"
                return {
                    "ok": True,
                    "verified_ui_change": True,
                    "post_snapshot": post.summary_dict(),
                    "message": f"Calculated on screen: {summary}",
                }
            return {"ok": True, "verified_ui_change": True, "message": f"Tapped sequence: {' '.join(tapped)}."}
        if m == "UI_LONG_PRESS":
            return self.ui.long_press_element(serial, query=tgt, snapshot=snap)
        if m == "UI_ENTER_TEXT":
            val = str(params.get("text") or "")
            res = self.ui.enter_text(serial, text_value=val, field_query=tgt, snapshot=snap)
            if res.get("ok") and params.get("submit"):
                self.adb.send_keyevent(66, "submit search", serial)
            return res
        if m == "UI_TOGGLE":
            return self.ui.toggle_control(serial, query=tgt, desired_state=params.get("desired_state"), snapshot=snap)
        if m == "UI_SCROLL":
            return self.ui.scroll(serial, direction=str(params.get("direction", "down")), snapshot=snap)
        if m == "UI_READ":
            return self.ui.read_visible_content(serial, query=tgt, lang=lang, snapshot=snap)
        if m == "UI_VISUAL_TAP":
            return self.ui.tap_visual_fallback(serial, target_query=tgt)
        return {"ok": False, "message": f"Unsupported execution method '{m}'."}

    @staticmethod
    def _finish(
        request_id: str,
        serial: str,
        goal: str,
        status: str,
        message: str,
        history: list[dict[str, Any]],
        completed: list[str],
        last_snap: dict[str, Any],
        metrics: dict[str, Any],
        t_start: float,
        pending_confirmation: dict[str, Any] | None = None,
        requires_artemis: bool = False,
        artemis_goal: str | None = None,
    ) -> AutonomousTrace:
        metrics = dict(metrics)
        metrics["total_ms"] = round((time.perf_counter() - t_start) * 1000.0, 2)
        for k in ("observe_ms_total", "plan_ms_total", "act_ms_total", "verify_ms_total"):
            metrics[k] = round(float(metrics.get(k, 0.0)), 2)
        return AutonomousTrace(
            request_id=request_id,
            device_serial=serial,
            goal=goal,
            status=status,
            message=message,
            steps_executed=history,
            completed_outcomes=completed,
            last_snapshot=last_snap,
            pending_confirmation=pending_confirmation,
            requires_artemis=requires_artemis,
            artemis_goal=artemis_goal,
            metrics=metrics,
        )

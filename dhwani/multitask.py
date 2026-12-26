"""Dependency-aware hybrid multitask planner & executor for Dhwani."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import re
import time
from typing import Any, Callable
import uuid

from dhwani.intent import CommandIntent, extract_intent
from dhwani.language import detect_language, normalize_command


DETERMINISTIC_FAST_INTENTS = {
    "OPEN_APP",
    "OPEN_SETTINGS",
    "CLOSE_APP",
    "GO_HOME",
    "GO_BACK",
    "RECENT_APPS",
    "TAKE_SCREENSHOT",
    "TURN_ON_FLASHLIGHT",
    "TURN_OFF_FLASHLIGHT",
    "INCREASE_VOLUME",
    "DECREASE_VOLUME",
    "SET_VOLUME",
    "GET_DEVICE_STATUS",
    "OPEN_NOTIFICATIONS",
    "QUICK_SETTINGS",
    "MEDIA_MUTE",
    "MEDIA_PLAY_PAUSE",
    "SCROLL_DOWN",
    "SCROLL_UP",
    "SEARCH_YOUTUBE",
    "SEARCH_AMAZON",
    "SEARCH_FLIPKART",
    "SEARCH_PLAY_STORE",
}

READ_ONLY_INTENTS = {"GET_DEVICE_STATUS"}
NON_IDEMPOTENT_INTENTS = {"CALL_CONTACT", "SEND_WHATSAPP", "CLOSE_APP", "ARTEMIS_GOAL"}

_CLAUSE_VERB_HINTS = (
    r"open|launch|start|close|kill|exit|go|back|home|take|capture|grab|check|show|get|"
    r"turn|switch|increase|raise|decrease|lower|reduce|set|mute|play|pause|scroll|"
    r"send|call|dial|message|whatsapp|search|find|select|tap|click|type|write|enable|disable|"
    r"చూడు|చూపించు|పెట్టు|వెతుకు|పంపు|తెరువు"
)

_SPLIT_PATTERNS = re.compile(
    rf"\s*(?:;|,\s*(?:and|then)\s+|,\s*(?=(?:{_CLAUSE_VERB_HINTS})\b)|\band\s+then\b|\bafter\s+that\b|\bthen\b|"
    rf"\bchesi\b|\bcheshaaka\b|\bchesaka\b|\btarvatha\b|\btarvata\b|\bkarke\b|చేసి|తరువాత|తర్వాత|करके|"
    rf"\band(?=\s+(?:{_CLAUSE_VERB_HINTS})\b))\s*",
    re.IGNORECASE,
)


@dataclass
class TaskStep:
    """Single executable unit in a multitask plan."""

    step_id: int
    title: str
    raw_clause: str
    action: str
    route: str  # FAST_PATH_ADB | ARTEMIS_UI
    dependencies: list[int] = field(default_factory=list)
    parallel_group: str | None = None
    intent_obj: CommandIntent | None = None
    requires_confirmation: bool = False
    status: str = "PENDING"  # PENDING | RUNNING | WAITING_FOR_USER | COMPLETED | FAILED | SKIPPED | CANCELLED
    started_at: float | None = None
    completed_at: float | None = None
    duration_ms: float = 0.0
    result: str = ""
    verification_evidence: str = ""
    retries: int = 0
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "raw_clause": self.raw_clause,
            "action": self.action,
            "route": self.route,
            "dependencies": list(self.dependencies),
            "parallel_group": self.parallel_group,
            "requires_confirmation": self.requires_confirmation,
            "status": self.status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "duration_ms": round(self.duration_ms, 2),
            "result": self.result,
            "verification_evidence": self.verification_evidence,
            "retries": self.retries,
            "metrics": dict(self.metrics),
        }


@dataclass
class TaskPlan:
    """Live state of a structured multitask execution."""

    task_id: str
    original_command: str
    normalized_command: str
    execution_route: str  # MULTI_FAST_PATH | HYBRID_ADB_ARTEMIS | ARTEMIS_ONLY
    state: str = "PLANNING"  # PLANNING | EXECUTING | WAITING_FOR_USER | VERIFYING | COMPLETED | PARTIAL_COMPLETION | FAILED | CANCELLED
    steps: list[TaskStep] = field(default_factory=list)
    current_step_id: int | None = None
    waiting_for_confirmation: bool = False
    confirmation_question: str = ""
    verification_result: str = ""
    final_outcome: str = ""
    tts_status: str = "PENDING"
    created_mono: float = field(default_factory=time.monotonic)
    completed_mono: float | None = None
    total_duration_ms: float = 0.0

    @property
    def total_planned_steps(self) -> int:
        return len(self.steps)

    @property
    def completed_steps(self) -> list[str]:
        return [s.title for s in self.steps if s.status == "COMPLETED"]

    @property
    def failed_steps(self) -> list[str]:
        return [s.title for s in self.steps if s.status == "FAILED"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "original_command": self.original_command,
            "normalized_command": self.normalized_command,
            "execution_route": self.execution_route,
            "state": self.state,
            "total_planned_steps": self.total_planned_steps,
            "current_step_id": self.current_step_id,
            "completed_steps": self.completed_steps,
            "failed_steps": self.failed_steps,
            "waiting_for_confirmation": self.waiting_for_confirmation,
            "confirmation_question": self.confirmation_question,
            "verification_result": self.verification_result,
            "final_outcome": self.final_outcome,
            "tts_status": self.tts_status,
            "total_duration_ms": round(self.total_duration_ms, 2),
            "per_step_timings": [
                {
                    "step_id": s.step_id,
                    "title": s.title,
                    "route": s.route,
                    "status": s.status,
                    "duration_ms": round(s.duration_ms, 2),
                    "retries": s.retries,
                }
                for s in self.steps
            ],
            "steps": [s.to_dict() for s in self.steps],
        }


def split_multitask_clauses(normalized_text: str) -> list[str]:
    """Split a normalized compound command into ordered sub-clauses safely."""
    text = (normalized_text or "").strip()
    if not text:
        return []
    placeholders: dict[str, str] = {}

    def _mask_quote(m: re.Match) -> str:
        tok = f"__Q{len(placeholders)}__"
        placeholders[tok] = m.group(0)
        return tok

    masked = re.sub(r'"[^"]*"|\'[^\']*\'', _mask_quote, text)
    raw_parts = _SPLIT_PATTERNS.split(masked)
    clauses: list[str] = []
    for part in raw_parts:
        for tok, orig in placeholders.items():
            part = part.replace(tok, orig)
        clean = part.strip(" .,;:")
        if clean:
            clauses.append(clean)
    return clauses


def _summarize_clause_title(clause: str, intent_obj: CommandIntent) -> str:
    if intent_obj.intent in {"OPEN_APP", "OPEN_SETTINGS"}:
        app_name = intent_obj.entities.get("app_name") or intent_obj.entities.get("app_key") or "App"
        return f"Open {app_name}"
    if intent_obj.intent == "CLOSE_APP":
        app_name = intent_obj.entities.get("app_name") or intent_obj.entities.get("app_key") or "App"
        return f"Close {app_name}"
    mapping = {
        "GO_HOME": "Go Home",
        "GO_BACK": "Go Back",
        "RECENT_APPS": "Open Recent Apps",
        "TAKE_SCREENSHOT": "Take Screenshot",
        "TURN_ON_FLASHLIGHT": "Turn On Flashlight",
        "TURN_OFF_FLASHLIGHT": "Turn Off Flashlight",
        "INCREASE_VOLUME": "Increase Volume",
        "DECREASE_VOLUME": "Decrease Volume",
        "GET_DEVICE_STATUS": "Check Device Status",
        "OPEN_NOTIFICATIONS": "Open Notifications",
        "QUICK_SETTINGS": "Open Quick Settings",
        "MEDIA_MUTE": "Mute Audio",
        "MEDIA_PLAY_PAUSE": "Toggle Media Playback",
        "SCROLL_DOWN": "Scroll Down",
        "SCROLL_UP": "Scroll Up",
    }
    if intent_obj.intent in mapping:
        return mapping[intent_obj.intent]
    clean = clause.strip()
    return (clean[:56] + "...") if len(clean) > 59 else clean.capitalize()


def build_multitask_plan(
    task_id: str,
    original_text: str,
    normalized_text: str,
    parent_intent: CommandIntent,
    app_resolver=None,
    device_serial: str | None = None,
) -> TaskPlan:
    """Decompose a complex/multi-step command into a dependency-aware hybrid execution plan."""
    clauses = split_multitask_clauses(normalized_text)
    if len(clauses) <= 1:
        step = TaskStep(
            step_id=1,
            title=normalized_text[:64] if normalized_text else "Execute multi-step UI goal",
            raw_clause=normalized_text,
            action="ARTEMIS_GOAL",
            route="ARTEMIS_UI",
            dependencies=[],
            intent_obj=parent_intent,
            requires_confirmation=parent_intent.requires_confirmation,
        )
        return TaskPlan(
            task_id=task_id,
            original_command=original_text,
            normalized_command=normalized_text,
            execution_route="ARTEMIS_ONLY",
            steps=[step],
        )

    parsed_steps: list[TaskStep] = []
    # Buffer contiguous dynamic UI clauses so we launch Artemis at most once per contiguous UI segment.
    ui_buffer: list[str] = []
    ui_buffer_requires_confirm = False

    def _flush_ui_buffer():
        if not ui_buffer:
            return
        combined = ", ".join(ui_buffer)
        sid = len(parsed_steps) + 1
        deps = [parsed_steps[-1].step_id] if parsed_steps else []
        parsed_steps.append(
            TaskStep(
                step_id=sid,
                title=combined if len(combined) <= 64 else combined[:61] + "...",
                raw_clause=combined,
                action="ARTEMIS_GOAL",
                route="ARTEMIS_UI",
                dependencies=deps,
                requires_confirmation=ui_buffer_requires_confirm or parent_intent.requires_confirmation,
            )
        )
        ui_buffer.clear()

    det_lang = detect_language(normalized_text)
    for clause in clauses:
        sub_norm = normalize_command(clause)
        sub_intent = extract_intent(
            f"{task_id}-sub",
            det_lang,
            sub_norm,
            contacts_lookup=None,
            app_resolver=app_resolver,
            device_serial=device_serial,
        )

        # Preserve full Artemis handling if clause has pronouns referencing prior screen ("him", "first", "send it")
        has_context_ref = bool(re.search(r"\b(it|that|this|first|second|them|him|her)\b", clause.lower()))
        if (
            sub_intent.execution_route == "FAST_PATH"
            and sub_intent.intent in DETERMINISTIC_FAST_INTENTS
            and not has_context_ref
        ):
            _flush_ui_buffer()
            sid = len(parsed_steps) + 1
            deps = [parsed_steps[-1].step_id] if parsed_steps else []
            # Read-only status probes that share zero conflict can reuse the same parent dependency
            pgroup = None
            if sub_intent.intent in READ_ONLY_INTENTS:
                pgroup = "readonly_status"
                if parsed_steps and parsed_steps[-1].action in READ_ONLY_INTENTS:
                    deps = list(parsed_steps[-1].dependencies)
            parsed_steps.append(
                TaskStep(
                    step_id=sid,
                    title=_summarize_clause_title(clause, sub_intent),
                    raw_clause=clause,
                    action=sub_intent.intent,
                    route="FAST_PATH_ADB",
                    dependencies=deps,
                    parallel_group=pgroup,
                    intent_obj=sub_intent,
                    requires_confirmation=sub_intent.requires_confirmation,
                )
            )
        else:
            ui_buffer.append(clause)
            if sub_intent.requires_confirmation:
                ui_buffer_requires_confirm = True

    _flush_ui_buffer()

    adb_count = sum(1 for s in parsed_steps if s.route == "FAST_PATH_ADB")
    ui_count = sum(1 for s in parsed_steps if s.route == "ARTEMIS_UI")
    if ui_count == 0 and adb_count > 0:
        exec_route = "MULTI_FAST_PATH"
    elif adb_count > 0 and ui_count > 0:
        exec_route = "HYBRID_ADB_ARTEMIS"
    else:
        exec_route = "ARTEMIS_ONLY"

    return TaskPlan(
        task_id=task_id,
        original_command=original_text,
        normalized_command=normalized_text,
        execution_route=exec_route,
        steps=parsed_steps,
    )


class HybridTaskExecutor:
    """Executes a TaskPlan deterministically via ADBService / GenericUIEngine / AutonomousUIExecutor / Artemis."""

    def __init__(
        self,
        fast_step_executor: Callable[[CommandIntent, str], dict],
        artemis_runner: Any,
        adb_service: Any,
        ui_engine: Any = None,
        autonomous_executor: Any = None,
    ):
        self.fast_step_executor = fast_step_executor
        self.artemis = artemis_runner
        self.adb = adb_service
        self.ui = ui_engine
        self.autonomous = autonomous_executor

    def _try_generic_ui_step(self, clause: str, serial: str) -> dict[str, Any] | None:
        """Attempt app-agnostic UI observation & interaction before invoking Artemis."""
        if self.ui is None or not clause:
            return None
        low = clause.strip().lower()
        tap_m = re.match(r"^(?:tap|click|press|select|open)\s+(?:on\s+)?(?P<target>.+)$", low)
        long_m = re.match(r"^long\s*press\s+(?:on\s+)?(?P<target>.+)$", low)
        type_m = re.match(r"^(?:type|enter|input)\s+(?P<val>.+?)\s+(?:in|into|on)\s+(?P<field>.+)$", low)
        scroll_m = re.match(r"^(?:scroll|swipe)\s+(?P<dir>up|down|left|right)$", low)

        if not (tap_m or long_m or type_m or scroll_m):
            return None
        if scroll_m:
            return self.ui.scroll(serial, direction=scroll_m.group("dir"))
        if long_m:
            return self.ui.long_press_element(serial, query=long_m.group("target").strip())
        if type_m:
            return self.ui.enter_text(serial, text_value=type_m.group("val").strip(), field_query=type_m.group("field").strip())
        # Tap generic control (only succeed deterministically if hierarchy found unambiguous target)
        target_q = tap_m.group("target").strip()
        if any(pron in target_q for pron in ("first", "second", "third", "it", "this", "that")):
            return None
        return self.ui.tap_element(serial, query=target_q)

    def execute_plan(
        self,
        plan: TaskPlan,
        serial: str,
        full_goal: str,
        timings_mono: dict[str, float],
        is_cancelled: Callable[[], bool] | None = None,
        on_plan_update: Callable[[dict[str, Any]], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        on_artemis_progress: Callable[[dict[str, Any]], None] | None = None,
        confirmed: bool = False,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        on_spoken_progress: Callable[[str], None] | None = None,
        lang: str = "te-IN",
    ) -> dict[str, Any]:
        """Run planned steps in topological/dependency order with verification and partial safety."""
        plan.state = "EXECUTING"
        if on_plan_update:
            on_plan_update(plan.to_dict())

        idx = 0
        total_steps = len(plan.steps)
        aborted_by_user = False
        timed_out = False
        waiting_user_pause = False
        waiting_user_msg = ""
        pending_fallback: dict[str, Any] | None = None
        artemis_metrics: dict[str, Any] = {}
        autonomous_trace: dict[str, Any] | None = None
        artemis_excerpt = ""
        deferred_clauses: list[str] = []

        while idx < total_steps:
            if is_cancelled and is_cancelled():
                aborted_by_user = True
                for rem in plan.steps[idx:]:
                    rem.status = "CANCELLED"
                break

            step = plan.steps[idx]

            # Check if a contiguous batch of independent READ_ONLY steps can run in parallel
            if (
                step.route == "FAST_PATH_ADB"
                and step.parallel_group == "readonly_status"
                and idx + 1 < total_steps
                and plan.steps[idx + 1].parallel_group == "readonly_status"
                and plan.steps[idx + 1].dependencies == step.dependencies
            ):
                batch: list[TaskStep] = []
                while (
                    idx < total_steps
                    and plan.steps[idx].route == "FAST_PATH_ADB"
                    and plan.steps[idx].parallel_group == "readonly_status"
                    and plan.steps[idx].dependencies == step.dependencies
                ):
                    s = plan.steps[idx]
                    s.status = "RUNNING"
                    s.started_at = time.monotonic()
                    batch.append(s)
                    idx += 1

                plan.current_step_id = batch[0].step_id
                if on_plan_update:
                    on_plan_update(plan.to_dict())

                with ThreadPoolExecutor(max_workers=min(4, len(batch))) as pool:
                    futures = [
                        (s, pool.submit(self.fast_step_executor, s.intent_obj, serial))
                        for s in batch
                        if s.intent_obj is not None
                    ]
                    for s, fut in futures:
                        try:
                            res = fut.result(timeout=10.0)
                        except Exception as exc:
                            res = {"ok": False, "message": str(exc)}
                        s.completed_at = time.monotonic()
                        s.duration_ms = ((s.completed_at - (s.started_at or s.completed_at)) * 1000.0)
                        if res.get("ok"):
                            s.status = "COMPLETED"
                            s.result = res.get("message", "Completed")
                            s.verification_evidence = f"Read-only ADB probe succeeded ({round(s.duration_ms, 1)}ms)"
                        else:
                            s.status = "FAILED"
                            s.result = res.get("message", "Read-only probe failed")
                if on_plan_update:
                    on_plan_update(plan.to_dict())
                continue

            step.status = "RUNNING"
            step.started_at = time.monotonic()
            plan.current_step_id = step.step_id
            timings_mono.setdefault("step_execution_started", step.started_at)
            if on_plan_update:
                on_plan_update(plan.to_dict())

            if step.route == "FAST_PATH_ADB" and step.intent_obj is not None:
                timings_mono.setdefault("adb_command_started", step.started_at)
                exec_res = self.fast_step_executor(step.intent_obj, serial)
                # One transient retry ONLY for safe idempotent steps
                if (
                    not exec_res.get("ok")
                    and not exec_res.get("fallback")
                    and step.action not in NON_IDEMPOTENT_INTENTS
                    and "timed out" in str(exec_res.get("message", "")).lower()
                ):
                    step.retries += 1
                    exec_res = self.fast_step_executor(step.intent_obj, serial)

                step.completed_at = time.monotonic()
                timings_mono["adb_command_completed"] = step.completed_at
                step.duration_ms = (step.completed_at - step.started_at) * 1000.0

                if exec_res.get("ok"):
                    step.status = "COMPLETED"
                    step.result = exec_res.get("message", "Completed")
                    step.verification_evidence = (
                        f"ADB deterministic action verified in {step.duration_ms:.1f}ms"
                    )
                    ack_txt = (
                        f"స్టెప్ {step.step_id}: {step.title} పూర్తయింది."
                        if str(lang).startswith("te")
                        else f"Step {step.step_id} completed: {step.title}."
                    )[:95]
                    if on_artemis_progress:
                        try:
                            on_artemis_progress({"request_id": plan.task_id, "step": step.step_id, "status": "COMPLETED", "detail": ack_txt})
                        except Exception:
                            pass
                    if on_spoken_progress and (idx + 1) < total_steps:
                        try:
                            on_spoken_progress(ack_txt)
                        except Exception:
                            pass
                    idx += 1
                    if on_plan_update:
                        on_plan_update(plan.to_dict())
                    continue

                # If an ARTEMIS_UI step follows and ADB fast-launch cannot launch via
                # hardcoded package names, defer cleanly to Artemis UI explorer instead of aborting.
                has_later_artemis = any(s.route == "ARTEMIS_UI" for s in plan.steps[idx + 1 :])
                if has_later_artemis and step.action in {"OPEN_APP", "OPEN_SETTINGS"}:
                    step.status = "SKIPPED"
                    step.result = "Deferred app launch to Artemis UI explorer."
                    step.verification_evidence = "Deferred to dynamic UI launcher"
                    deferred_clauses.append(step.raw_clause)
                    idx += 1
                    if on_plan_update:
                        on_plan_update(plan.to_dict())
                    continue

                if exec_res.get("fallback"):
                    pending_fallback = exec_res["fallback"]
                    step.status = "WAITING_FOR_USER"
                    step.result = pending_fallback.get("prompt", "Waiting for confirmation.")
                    plan.state = "WAITING_FOR_USER"
                    plan.waiting_for_confirmation = True
                    plan.confirmation_question = step.result
                    if on_plan_update:
                        on_plan_update(plan.to_dict())
                    return {
                        "status": "waiting_for_confirmation",
                        "message": step.result,
                        "pending_fallback": pending_fallback,
                        "plan": plan,
                        "artemis_metrics": artemis_metrics,
                    }

                step.status = "FAILED"
                step.result = exec_res.get("message", "Deterministic step failed.")
                step.verification_evidence = f"Failed at step {step.step_id}: {step.result}"
                for rem in plan.steps[idx + 1 :]:
                    rem.status = "SKIPPED"
                break

            # Build contextual goal from deferred clauses or prior completed steps
            if deferred_clauses:
                effective_goal = ", ".join(deferred_clauses + [step.raw_clause])
                deferred_clauses.clear()
            elif plan.execution_route == "ARTEMIS_ONLY" and len(plan.steps) == 1:
                effective_goal = full_goal
            else:
                prior_done = [s.title for s in plan.steps[:idx] if s.status == "COMPLETED"]
                if prior_done:
                    effective_goal = (
                        f"Completed earlier: {', '.join(prior_done)}. "
                        f"Now on the current screen, complete: {step.raw_clause}"
                    )
                else:
                    effective_goal = step.raw_clause

            # ARTEMIS_UI step: first try single-step GenericUIEngine if explicit low-level control
            if len(plan.steps) > 1 or re.match(r"^(?:tap|click|long\s*press|type|enter|scroll|swipe)\b", step.raw_clause.lower()):
                ui_try = self._try_generic_ui_step(step.raw_clause, serial)
                if ui_try is not None:
                    if ui_try.get("blocked_by_security") or ui_try.get("ambiguous"):
                        step.completed_at = time.monotonic()
                        step.duration_ms = (step.completed_at - step.started_at) * 1000.0
                        step.status = "FAILED" if ui_try.get("blocked_by_security") else "WAITING_FOR_USER"
                        step.result = ui_try.get("message", "")
                        step.verification_evidence = step.result
                        for rem in plan.steps[idx + 1 :]:
                            rem.status = "SKIPPED"
                        break
                    if ui_try.get("ok"):
                        step.completed_at = time.monotonic()
                        step.duration_ms = (step.completed_at - step.started_at) * 1000.0
                        step.status = "COMPLETED"
                        step.route = "GENERIC_UI_ENGINE"
                        step.result = ui_try.get("message", "UI action completed.")
                        step.verification_evidence = step.result
                        ack_ui = (
                            f"స్టెప్ {step.step_id}: {step.title} పూర్తయింది."
                            if str(lang).startswith("te")
                            else f"Step {step.step_id} completed: {step.title}."
                        )[:95]
                        if on_artemis_progress:
                            try:
                                on_artemis_progress({"request_id": plan.task_id, "step": step.step_id, "status": "COMPLETED", "detail": ack_ui})
                            except Exception:
                                pass
                        if on_spoken_progress and (idx + 1) < total_steps:
                            try:
                                on_spoken_progress(ack_ui)
                            except Exception:
                                pass
                        idx += 1
                        if on_plan_update:
                            on_plan_update(plan.to_dict())
                        continue

            # Closed-Loop Universal Autonomous UI Engine BEFORE cold Artemis subprocess
            if self.autonomous is not None:
                auto_kwargs: dict[str, Any] = {
                    "request_id": f"{plan.task_id}-s{step.step_id}",
                    "serial": serial,
                    "goal_text": effective_goal,
                    "normalized_text": step.raw_clause or effective_goal,
                    "confirmed": confirmed,
                    "lang": lang,
                    "is_cancelled": is_cancelled,
                    "on_event": on_event,
                }
                try:
                    import inspect
                    asig = inspect.signature(self.autonomous.run_goal)
                    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in asig.parameters.values())
                    if has_varkw or "on_spoken_progress" in asig.parameters:
                        auto_kwargs["on_spoken_progress"] = on_spoken_progress
                    if has_varkw or "on_progress" in asig.parameters:
                        auto_kwargs["on_progress"] = on_artemis_progress
                except Exception:
                    pass
                auto_trace = self.autonomous.run_goal(**auto_kwargs)
                autonomous_trace = auto_trace.to_dict()
                if auto_trace.status == "waiting_for_confirmation":
                    step.status = "WAITING_FOR_USER"
                    step.result = auto_trace.message
                    plan.state = "WAITING_FOR_USER"
                    plan.waiting_for_confirmation = True
                    plan.confirmation_question = auto_trace.message
                    if on_plan_update:
                        on_plan_update(plan.to_dict())
                    return {
                        "status": "waiting_for_confirmation",
                        "message": auto_trace.message,
                        "pending_fallback": auto_trace.pending_confirmation,
                        "plan": plan,
                        "artemis_metrics": artemis_metrics,
                        "autonomous_trace": autonomous_trace,
                    }
                if auto_trace.status == "waiting_for_user":
                    waiting_user_pause = True
                    waiting_user_msg = auto_trace.message
                    step.status = "WAITING_FOR_USER"
                    step.result = auto_trace.message
                    step.verification_evidence = auto_trace.message
                    for rem in plan.steps[idx + 1 :]:
                        rem.status = "SKIPPED"
                    break
                if auto_trace.status == "completed":
                    step.completed_at = time.monotonic()
                    step.duration_ms = (step.completed_at - step.started_at) * 1000.0
                    step.status = "COMPLETED"
                    step.route = "AUTONOMOUS_UI_ENGINE"
                    step.result = auto_trace.message
                    step.verification_evidence = f"Verified in {auto_trace.metrics.get('loop_steps', 1)} closed-loop UI cycle(s)"
                    idx += 1
                    if on_plan_update:
                        on_plan_update(plan.to_dict())
                    continue
                if auto_trace.status == "partial" and not auto_trace.requires_artemis:
                    step.completed_at = time.monotonic()
                    step.duration_ms = (step.completed_at - step.started_at) * 1000.0
                    step.status = "FAILED"
                    step.result = auto_trace.message
                    step.verification_evidence = f"Partial progress ({len(auto_trace.completed_outcomes)} substeps) before failure"
                    for rem in plan.steps[idx + 1 :]:
                        rem.status = "SKIPPED"
                    break

            timings_mono.setdefault("artemis_init_started", step.started_at)

            def _progress_cb(evt: dict):
                detail = evt.get("detail", "")
                if detail:
                    step.result = detail
                if on_artemis_progress:
                    try:
                        on_artemis_progress(evt)
                    except Exception:
                        pass
                if on_plan_update:
                    try:
                        on_plan_update(plan.to_dict())
                    except Exception:
                        pass

            def _early_complete_cb(evt: dict):
                timings_mono["task_completion_emitted"] = evt.get("timestamp", time.monotonic())
                step.verification_evidence = evt.get("explanation") or "Verified by Artemis report_task_status"
                if on_plan_update:
                    try:
                        on_plan_update(plan.to_dict())
                    except Exception:
                        pass

            # Honor optional on_task_completed safely (older test fakes may not accept it)
            run_kwargs: dict[str, Any] = {
                "goal": effective_goal,
                "serial": serial,
                "request_id": f"{plan.task_id}-s{step.step_id}",
                "on_output": on_log,
                "on_progress": _progress_cb,
            }
            try:
                import inspect
                sig = inspect.signature(self.artemis.run_goal)
                if "on_task_completed" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    run_kwargs["on_task_completed"] = _early_complete_cb
            except Exception:
                pass

            art_res = self.artemis.run_goal(**run_kwargs)
            step.completed_at = time.monotonic()
            step.duration_ms = (step.completed_at - step.started_at) * 1000.0
            art_metrics = getattr(art_res, "metrics", None) or {}
            artemis_metrics.update(art_metrics)
            step.metrics = dict(art_metrics)
            artemis_excerpt = getattr(art_res, "output_excerpt", "") or ""
            for k in (
                "artemis_init_started",
                "artemis_init_completed",
                "first_llm_request_started",
                "first_llm_response_received",
                "task_verification_started",
                "task_verification_completed",
            ):
                if art_metrics.get(k) is not None:
                    timings_mono[k] = art_metrics[k]

            if art_res.cancelled or (is_cancelled and is_cancelled()):
                step.status = "CANCELLED"
                step.result = art_res.message
                aborted_by_user = True
                for rem in plan.steps[idx + 1 :]:
                    rem.status = "CANCELLED"
                break

            if art_res.ok:
                step.status = "COMPLETED"
                step.result = art_res.message
                step.verification_evidence = getattr(art_res, "explanation", "") or art_res.message
                idx += 1
                if on_plan_update:
                    on_plan_update(plan.to_dict())
                continue

            if "timed out" in str(art_res.message).lower():
                timed_out = True
            step.status = "FAILED"
            step.result = art_res.message
            if getattr(art_res, "partial", False):
                completed_sub = getattr(art_res, "completed_steps", None) or []
                step.verification_evidence = f"Partial progress ({len(completed_sub)} substeps) before failure"
            for rem in plan.steps[idx + 1 :]:
                rem.status = "SKIPPED"
            break

        # Finalize plan verification & outcome accurately
        plan.state = "VERIFYING"
        plan.current_step_id = None
        timings_mono["task_verification_started"] = timings_mono.get("task_verification_started") or time.monotonic()

        done_steps = [s for s in plan.steps if s.status == "COMPLETED"]
        fail_steps = [s for s in plan.steps if s.status == "FAILED"]
        partial_substeps = any(
            s.status == "FAILED" and "Partial progress" in (s.verification_evidence or "")
            for s in plan.steps
        )

        if aborted_by_user:
            plan.state = "CANCELLED"
            status_str = "cancelled"
            msg = (
                f"Task cancelled after completing {len(done_steps)} of {total_steps} step(s): "
                + ", ".join(s.title for s in done_steps)
                if done_steps
                else "Artemis task was cancelled by user."
            )
        elif waiting_user_pause:
            plan.state = "WAITING_FOR_USER"
            status_str = "waiting_for_user"
            msg = waiting_user_msg or "User action or security verification required to proceed."
        elif not fail_steps and len(done_steps) > 0:
            plan.state = "COMPLETED"
            status_str = "completed"
            if len(done_steps) == 1 and done_steps[0].result:
                msg = done_steps[0].result
            else:
                msg = f"Completed all {len(done_steps)} step(s): " + "; ".join(
                    f"{s.title} ({s.result or 'done'})" for s in done_steps
                )
        elif (done_steps and fail_steps) or partial_substeps:
            plan.state = "PARTIAL_COMPLETION"
            status_str = "partial"
            done_txt = ", ".join(s.title for s in done_steps)
            fail_txt = "; ".join(f"{s.title}: {s.result}" for s in fail_steps)
            if done_steps:
                msg = f"Partially completed ({done_txt}), then failed at {fail_txt}"
            else:
                msg = fail_steps[0].result if fail_steps else "Partially completed before failing."
        elif timed_out:
            plan.state = "FAILED"
            status_str = "timed_out"
            msg = fail_steps[0].result if fail_steps else "Multitask timed out."
        else:
            plan.state = "FAILED"
            status_str = "failed"
            msg = fail_steps[0].result if fail_steps else "Multitask execution failed."

        now = time.monotonic()
        plan.completed_mono = now
        plan.total_duration_ms = (now - plan.created_mono) * 1000.0
        plan.verification_result = (
            f"Verified {len(done_steps)}/{total_steps} steps"
            + (f" ({len(fail_steps)} failed)" if fail_steps else "")
        )
        plan.final_outcome = msg
        timings_mono["task_verification_completed"] = now
        timings_mono["execution_completed"] = now

        if on_plan_update:
            on_plan_update(plan.to_dict())

        return {
            "status": status_str,
            "message": msg,
            "plan": plan,
            "artemis_metrics": artemis_metrics,
            "artemis_excerpt": artemis_excerpt,
            "autonomous_trace": autonomous_trace,
        }

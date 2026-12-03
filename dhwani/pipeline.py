"""Unified Dhwani Command Processing Pipeline (WebUI -> ADB / Artemis)."""

from __future__ import annotations

from collections import OrderedDict
import threading
import time
import uuid

from dhwani.adb_service import ADBService
from dhwani.artemis_runner import ArtemisRunner
from dhwani.autonomous_executor import AutonomousUIExecutor
from dhwani.config import sanitize_diagnostic_text
from dhwani.conversation_engine import ConversationalEngine, format_natural_outcome_response
from dhwani.daily_workflows import DailyWorkflowCoordinator
from dhwani.dialogue_state import (
    DialogueStateManager,
    PendingTask,
    PendingTaskStatus,
    PreferenceMemoryStore,
)
from dhwani.goal_planner import UniversalGoalPlanner
from dhwani.intent import CommandIntent, IntentValidationError, extract_intent
from dhwani.language import detect_language, normalize_command
from dhwani.llm_client import DhwaniLLMClient
from dhwani.maps_navigation import (
    LocationRequest,
    MapsNavigator,
    parse_location_request,
)
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.multitask import HybridTaskExecutor, TaskPlan, build_multitask_plan
from dhwani.ui_engine import GenericUIEngine


class DhwaniPipeline:
    """Coordinates language detection, normalization, intent validation, routing, and execution."""

    def __init__(
        self,
        adb_service: ADBService | None = None,
        artemis_runner: ArtemisRunner | None = None,
        memory_store: MemoryStore | None = None,
        pending_store: PendingActionStore | None = None,
        llm_client: DhwaniLLMClient | None = None,
        dialogue_manager: DialogueStateManager | None = None,
        preference_store: PreferenceMemoryStore | None = None,
    ):
        self.adb = adb_service or ADBService()
        self.artemis = artemis_runner or ArtemisRunner()
        self.memory = memory_store or MemoryStore()
        self.pending = pending_store or PendingActionStore()
        self.dialogue = dialogue_manager or DialogueStateManager()
        self.preferences = preference_store or PreferenceMemoryStore()
        self.llm = llm_client or DhwaniLLMClient()
        self.ui = GenericUIEngine(self.adb, llm_client=self.llm)
        self.planner = UniversalGoalPlanner(llm_client=self.llm)
        self.autonomous = AutonomousUIExecutor(self.adb, self.ui, planner=self.planner)
        self.maps = MapsNavigator(self.adb, ui_engine=self.ui)
        self.daily = DailyWorkflowCoordinator(self.adb, self.ui, self.memory)
        self._last_maps_diagnostics: dict = {}
        self._maps_state: dict = {"candidates": [], "active_destination": "", "travel_mode": "driving"}
        self.conversation = ConversationalEngine(
            llm_client=self.llm,
            state_manager=self.dialogue,
            preference_store=self.preferences,
        )
        self._exec_lock = threading.Lock()
        self._recent_requests: OrderedDict[str, dict] = OrderedDict()
        self._cancelled_requests: set[str] = set()

    def is_busy(self) -> bool:
        return self._exec_lock.locked()

    def _remember_request(self, request_id: str, result: dict) -> None:
        self._recent_requests[request_id] = result
        while len(self._recent_requests) > 100:
            self._recent_requests.popitem(last=False)

    def get_cached_result(self, request_id: str) -> dict | None:
        return self._recent_requests.get(request_id)

    def cancel_active(self, serial: str | None = None, request_id: str | None = None) -> dict:
        """Cancel active Artemis task cleanly without killing unrelated system processes."""
        if request_id:
            self._cancelled_requests.add(request_id)
        artemis_stopped = self.artemis.cancel()
        self.pending.clear()
        if serial:
            ok, target, _ = self.adb.resolve_target_device(serial)
            if ok and target:
                self.adb.send_keyevent(4, "back", target)
                self.adb.send_keyevent(3, "home", target)
        return {
            "status": "cancelled",
            "artemis_stopped": artemis_stopped,
            "message": "Active task cancelled." if artemis_stopped else "Standby: no active Artemis task was running.",
        }

    def process_turn(
        self,
        text: str,
        conversation_id: str = "default-conv",
        user_id: str = "default",
        selected_device: str | None = None,
        language_hint: str | None = None,
        request_id: str | None = None,
        emit_event=None,
        on_progress=None,
    ) -> dict:
        """Unified conversational entry point: Conversation -> DialogueDecision -> Safe Action Handoff."""
        req_id = request_id or str(uuid.uuid4())[:12]
        t_turn_start = time.perf_counter()
        ctx = self.dialogue.get_context(
            conversation_id=conversation_id,
            user_id=user_id,
            default_language=(language_hint if language_hint and language_hint != "auto" else "te-IN"),
        )
        start_gen = ctx.generation

        detection = detect_language(text, hint=language_hint)
        norm = normalize_command(text, detection=detection)

        eager_ok, eager_serial, _ = self.adb.resolve_target_device(selected_device)
        if not eager_ok:
            eager_serial = None

        contact_names = list((self.memory.load().get("contacts") or {}).keys())
        app_names: list[str] = []
        if eager_serial:
            try:
                cached_inv = getattr(self.adb.inventory, "_inventories", {}).get(eager_serial)
                if cached_inv is not None:
                    app_names = [r.display_name for r in cached_inv.packages.values() if r.launchable and r.enabled]
            except Exception:
                app_names = []

        def _lookup_contact(q: str):
            c, _, _ = self.memory.resolve_contact(q)
            return c

        t_conv0 = time.perf_counter()
        decision = self.conversation.reason(
            raw_text=text,
            ctx=ctx,
            detection=detection,
            norm=norm,
            language_hint=language_hint,
            contacts_lookup=_lookup_contact,
            contact_names=contact_names,
            installed_apps_sample=app_names,
            app_resolver=self.adb.resolver,
            device_serial=eager_serial,
            active_pending_confirmation=self.pending.get(),
        )
        conv_ms = round((time.perf_counter() - t_conv0) * 1000.0, 2)

        def _emit(evt_name: str, payload: dict):
            if emit_event:
                try:
                    emit_event(evt_name, {"request_id": req_id, "conversation_id": ctx.conversation_id, **payload})
                except Exception:
                    pass

        # Branch 1: Ordinary Chat / Information Request (NEVER triggers ADB or Artemis)
        if decision.decision_type in {"CHAT", "INFORMATION_REQUEST"}:
            self.dialogue.record_turn_pair(
                ctx,
                user_text=text,
                assistant_text=decision.response_text,
                language=decision.language,
                decision_type=decision.decision_type,
                topic=decision.topic,
                entities=decision.entities,
                expected_generation=start_gen,
            )
            total_ms = round((time.perf_counter() - t_turn_start) * 1000.0, 2)
            out = {
                "request_id": req_id,
                "conversation_id": ctx.conversation_id,
                "user_id": ctx.user_id,
                "status": "chat",
                "execution_route": "CONVERSATION",
                "original_text": text,
                "normalized_text": norm.normalized_text,
                "detected_language": detection.to_dict(),
                "response_language": decision.language,
                "message": decision.response_text,
                "conversational_reply": decision.response_text,
                "decision": decision.to_dict(),
                "dialogue_context": ctx.to_prompt_summary(),
                "stages": [{"stage": "conversation_reasoning", "status": "success", "detail": decision.decision_type, "duration_ms": conv_ms}],
                "timings_ms": {"conversation_reasoning": conv_ms, "total": total_ms},
            }
            _emit("dialogue_turn", {"user_text": text, "assistant_text": decision.response_text, "decision_type": decision.decision_type, "language": decision.language})
            return out

        # Branch 2: Clarification / Context Update (multi-turn slot collection)
        if decision.decision_type in {"CLARIFICATION_REQUIRED", "CONTEXT_UPDATE"}:
            pt = PendingTask(
                request_id=req_id,
                intent=decision.intent_name or "COMPLEX_TASK",
                action_summary=decision.action_command or text,
                original_goal=text,
                collected_entities=dict(decision.entities),
                missing_entities=list(decision.missing_entities),
                pending_question=decision.response_text,
                status=PendingTaskStatus.COLLECTING_INFORMATION if decision.missing_entities else PendingTaskStatus.WAITING_FOR_CLARIFICATION,
            )
            self.dialogue.update_pending_task(ctx, pt, expected_generation=start_gen)
            self.dialogue.record_turn_pair(
                ctx,
                user_text=text,
                assistant_text=decision.response_text,
                language=decision.language,
                decision_type=decision.decision_type,
                intent=decision.intent_name,
                entities=decision.entities,
                topic=decision.topic,
            )
            total_ms = round((time.perf_counter() - t_turn_start) * 1000.0, 2)
            out = {
                "request_id": req_id,
                "conversation_id": ctx.conversation_id,
                "user_id": ctx.user_id,
                "status": "clarification_needed",
                "execution_route": "CLARIFY",
                "original_text": text,
                "normalized_text": norm.normalized_text,
                "detected_language": detection.to_dict(),
                "response_language": decision.language,
                "message": decision.response_text,
                "conversational_reply": decision.response_text,
                "decision": decision.to_dict(),
                "dialogue_context": ctx.to_prompt_summary(),
                "stages": [{"stage": "dialogue_clarification", "status": "clarification_needed", "detail": decision.response_text, "duration_ms": conv_ms}],
                "timings_ms": {"conversation_reasoning": conv_ms, "total": total_ms},
            }
            _emit("dialogue_turn", {"user_text": text, "assistant_text": decision.response_text, "decision_type": decision.decision_type, "language": decision.language})
            return out

        # Branch 3: Explicit Cancellation
        if decision.decision_type == "CANCELLATION":
            if decision.intent_name == "CONFIRM_NO":
                res = self.confirm_pending("No", emit_event=emit_event)
            else:
                res = {"request_id": req_id, "status": "cancelled", "message": decision.response_text, "execution_route": "CONVERSATION", "stages": [], "timings_ms": {"total": conv_ms}}
            if ctx.pending_task is not None:
                ctx.pending_task.status = PendingTaskStatus.CANCELLED
                self.dialogue.update_pending_task(ctx, None)
            reply = decision.response_text or format_natural_outcome_response(res.get("status", "cancelled"), res.get("message", ""), decision.language)
            self.dialogue.record_turn_pair(ctx, text, reply, decision.language, "CANCELLATION", topic=decision.topic)
            res["conversation_id"] = ctx.conversation_id
            res["response_language"] = decision.language
            res["conversational_reply"] = reply
            res["decision"] = decision.to_dict()
            res["dialogue_context"] = ctx.to_prompt_summary()
            _emit("dialogue_turn", {"user_text": text, "assistant_text": reply, "decision_type": "CANCELLATION", "language": decision.language})
            return res

        # Branch 4: Confirmation Reply OR New Validated Action Request -> Existing Execution Pipeline
        active_pending_now = self.pending.get()
        if decision.intent_name in {"CONFIRM_YES", "CONFIRM_SELECT_APP", "CONFIRM_SELECT_CONTACT"} or (
            decision.intent_name == "SELECT_MAPS_CANDIDATE"
            and active_pending_now
            and active_pending_now.get("type") == "select_maps_candidate"
        ):
            res = self.confirm_pending(decision.entities.get("answer", text), emit_event=emit_event)
        else:
            # Clear stale slot collection once action is ready to execute/confirm
            if ctx.pending_task is not None:
                ctx.pending_task.status = PendingTaskStatus.EXECUTING
            action_cmd = decision.action_command or text
            # Keep pending task clean after slot collection promotes into execution
            self.dialogue.update_pending_task(ctx, None, expected_generation=start_gen)
            res = self.process_command(
                text=action_cmd,
                selected_device=selected_device,
                language_hint=decision.language,
                request_id=req_id,
                confirmed=False,
                emit_event=emit_event,
                on_progress=on_progress,
            )

        st = res.get("status", "failed")
        intent_dict = res.get("intent") or {}
        eff_intent = intent_dict.get("intent") or decision.intent_name
        eff_entities = dict(intent_dict.get("entities") or decision.entities)
        if res.get("maps_diagnostics"):
            md = res["maps_diagnostics"]
            if md.get("spoken_te"):
                eff_entities["spoken_te"] = md["spoken_te"]
            if md.get("spoken_en"):
                eff_entities["spoken_en"] = md["spoken_en"]
            if md.get("candidates"):
                ctx.recent_entities["maps_candidates"] = list(md["candidates"])
            if md.get("destination") or md.get("selected_place"):
                ctx.recent_entities["maps_active_destination"] = md.get("destination") or md.get("selected_place")
            if md.get("travel_mode"):
                ctx.recent_entities["maps_travel_mode"] = md["travel_mode"]
        if res.get("spoken_te") and not eff_entities.get("spoken_te"):
            eff_entities["spoken_te"] = res["spoken_te"]
        if (res.get("pending") or {}).get("type") == "select_contact" and decision.language.startswith("te"):
            eff_entities["spoken_te"] = res.get("message", "")
        prefs = self.preferences.get_preferences(ctx.user_id)
        natural_reply = format_natural_outcome_response(
            status=st,
            raw_message=res.get("message", ""),
            lang=decision.language,
            accessibility_mode=prefs.get("accessibility_mode", "standard"),
            intent_name=eff_intent,
            entities=eff_entities,
        )
        if st == "waiting_for_confirmation":
            res["message"] = natural_reply
            self.dialogue.update_pending_task(
                ctx,
                PendingTask(
                    request_id=res.get("request_id", req_id),
                    intent=str(eff_intent or "ACTION"),
                    action_summary=decision.action_command or text,
                    original_goal=text,
                    collected_entities=eff_entities,
                    pending_question=natural_reply,
                    status=PendingTaskStatus.WAITING_FOR_CONFIRMATION,
                    requires_confirmation=True,
                ),
            )
        ctx.last_task_result = {"request_id": req_id, "status": st, "intent": eff_intent, "summary": res.get("message", "")[:140]}
        self.dialogue.record_turn_pair(
            ctx,
            user_text=text,
            assistant_text=natural_reply,
            language=decision.language,
            decision_type=decision.decision_type,
            intent=eff_intent,
            entities=eff_entities,
            topic=decision.topic,
        )
        res["conversation_id"] = ctx.conversation_id
        res["user_id"] = ctx.user_id
        res["response_language"] = decision.language
        res["conversational_reply"] = natural_reply
        res["decision"] = decision.to_dict()
        res["dialogue_context"] = ctx.to_prompt_summary()
        if isinstance(res.get("timings_ms"), dict):
            res["timings_ms"]["conversation_reasoning"] = conv_ms
        _emit("dialogue_turn", {"user_text": text, "assistant_text": natural_reply, "decision_type": decision.decision_type, "language": decision.language, "status": st})
        return res

    def process_command(
        self,
        text: str,
        selected_device: str | None = None,
        language_hint: str | None = None,
        request_id: str | None = None,
        confirmed: bool = False,
        emit_event=None,
        on_progress=None,
    ) -> dict:
        """Run the full command pipeline and return a structured ExecutionTrace dict."""
        req_id = request_id or str(uuid.uuid4())[:12]

        # Idempotency guard: prevent duplicate execution of identical request_id
        existing = self.get_cached_result(req_id)
        if existing is not None:
            return existing

        def _emit(event_name: str, payload: dict):
            if emit_event:
                try:
                    emit_event(event_name, {"request_id": req_id, **payload})
                except Exception:
                    pass

        stages: list[dict] = []
        timings_ms: dict[str, float] = {}
        timings_mono: dict[str, float] = {}
        t_total_start = time.perf_counter()

        def _record_stage(name: str, status: str, detail: str, duration_ms: float | None = None):
            entry = {"stage": name, "status": status, "detail": sanitize_diagnostic_text(detail)}
            if duration_ms is not None:
                entry["duration_ms"] = round(duration_ms, 2)
                timings_ms[name] = round(duration_ms, 2)
            stages.append(entry)
            _emit("stage_update", entry)

        _record_stage("input_received", "success", f"Command received ({len((text or '').strip())} chars)")

        # 1. Language Detection
        t0 = time.perf_counter()
        detection = detect_language(text, hint=language_hint)
        timings_mono["language_detection_completed"] = time.monotonic()
        lang_ms = (time.perf_counter() - t0) * 1000.0
        _record_stage(
            "language_detection",
            "uncertain" if detection.uncertain else "success",
            f"{detection.mixture_label} (conf={detection.confidence:.2f})",
            lang_ms,
        )

        # 2. Text Normalization (original_text preserved!)
        t0 = time.perf_counter()
        norm = normalize_command(text, detection=detection)
        timings_mono["normalization_completed"] = time.monotonic()
        norm_ms = (time.perf_counter() - t0) * 1000.0
        _record_stage(
            "normalization",
            "success",
            f"\"{norm.normalized_text}\" ({', '.join(norm.steps_applied) or 'no changes'})",
            norm_ms,
        )

        # Resolve ready device hint early so dynamic app inventory lookup works during intent extraction
        eager_ok, eager_serial, _ = self.adb.resolve_target_device(selected_device)
        if not eager_ok:
            eager_serial = None

        inv_cat = None
        if eager_serial:
            try:
                inv_obj = getattr(getattr(self.adb, "inventory", None), "_inventories", {}).get(eager_serial)
                if inv_obj is not None:
                    inv_cat = [
                        {"display_name": r.display_name, "package_name": r.package_name, "aliases": r.aliases}
                        for r in inv_obj.packages.values()
                        if r.launchable and r.enabled
                    ]
            except Exception:
                inv_cat = None

        # 3. Intent Extraction & Validation
        t0 = time.perf_counter()
        try:
            def _lookup_contact(q: str):
                c, _, _ = self.memory.resolve_contact(q)
                return c

            intent_obj = extract_intent(
                req_id,
                detection,
                norm,
                contacts_lookup=_lookup_contact,
                app_resolver=self.adb.resolver,
                device_serial=eager_serial,
                inventory_catalog=inv_cat,
            )
        except IntentValidationError as exc:
            timings_mono["intent_extraction_completed"] = time.monotonic()
            intent_ms = (time.perf_counter() - t0) * 1000.0
            _record_stage("intent_extraction", "failed", str(exc), intent_ms)
            total_ms = (time.perf_counter() - t_total_start) * 1000.0
            timings_ms["total"] = round(total_ms, 2)
            res = {
                "request_id": req_id,
                "status": "failed",
                "original_text": text,
                "detected_language": detection.to_dict(),
                "normalized_text": norm.normalized_text,
                "intent": None,
                "execution_route": "UNSUPPORTED",
                "message": f"Intent validation error: {exc}",
                "stages": stages,
                "timings_ms": timings_ms,
                "timings_mono": timings_mono,
            }
            self._remember_request(req_id, res)
            return res

        timings_mono["intent_extraction_completed"] = time.monotonic()
        timings_mono["entity_extraction_completed"] = timings_mono["intent_extraction_completed"]
        timings_mono["intent_validation_completed"] = timings_mono["intent_extraction_completed"]
        intent_ms = (time.perf_counter() - t0) * 1000.0
        _record_stage(
            "intent_extraction",
            "success",
            f"{intent_obj.intent} | entities={intent_obj.entities}",
            intent_ms,
        )
        timings_mono["routing_completed"] = time.monotonic()
        timings_mono["router_selected"] = timings_mono["routing_completed"]
        _record_stage("routing", "success", intent_obj.execution_route)
        _emit("routing_state", {
            "mode": "FAST" if intent_obj.execution_route == "FAST_PATH" else intent_obj.execution_route,
            "intent": intent_obj.intent,
            "route": intent_obj.execution_route,
        })

        # 4. Handle CLARIFY / UNSUPPORTED immediately (no ADB or Artemis call)
        if intent_obj.execution_route in {"CLARIFY", "UNSUPPORTED"}:
            status = "clarification_needed" if intent_obj.execution_route == "CLARIFY" else "unsupported"
            msg = intent_obj.clarification_prompt or intent_obj.entities.get("reason") or "Command not supported."
            _record_stage("execution", status, msg, 0.0)
            timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
            res = self._build_response(req_id, status, intent_obj, detection, norm, msg, stages, timings_ms)
            self._remember_request(req_id, res)
            return res

        # 5. Contact disambiguation / missing phone check for CALL_CONTACT / SEND_WHATSAPP / SHARE_FILE_WHATSAPP
        if intent_obj.intent in {"CALL_CONTACT", "SEND_WHATSAPP", "SHARE_FILE_WHATSAPP"} and not intent_obj.entities.get("phone"):
            target_q = intent_obj.entities.get("target", "")
            c_res = self.daily.resolve_contact_candidates(target_q, serial=eager_serial, sync_if_missing=bool(eager_serial))
            if c_res["status"] == "ambiguous" and not confirmed:
                cands = c_res["candidates"]
                pending_payload = {
                    "request_id": req_id,
                    "type": "select_contact",
                    "original_text": text,
                    "selected_device": selected_device,
                    "language_hint": language_hint,
                    "intent_override": intent_obj.intent,
                    "candidates": cands,
                    "message_override": intent_obj.entities.get("message", ""),
                    "file_query_override": intent_obj.entities.get("file_query", ""),
                    "file_type_override": intent_obj.entities.get("file_type", ""),
                    "question": c_res["spoken_te"] if str(detection.primary_language).startswith("te") else c_res["message"],
                }
                self.pending.set(pending_payload)
                _record_stage("confirmation", "waiting_for_confirmation", pending_payload["question"], 0.0)
                _emit("ask_user_confirmation", {"question": pending_payload["question"], "pending": pending_payload})
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                return self._build_response(
                    req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                    pending_payload["question"], stages, timings_ms, pending=pending_payload,
                )
            if c_res["status"] == "unique":
                matched = c_res["contact"]
                intent_obj.entities["contact_name"] = matched["name"]
                intent_obj.entities["phone"] = matched.get("phone", "")
            else:
                matched, score, candidate = self.memory.resolve_contact(target_q)
                if not matched and candidate and not confirmed:
                    pending_payload = {
                        "request_id": req_id,
                        "original_text": text,
                        "selected_device": selected_device,
                        "language_hint": language_hint,
                        "intent_override": intent_obj.intent,
                        "target_override": candidate,
                        "message_override": intent_obj.entities.get("message", ""),
                        "question": f"Contact '{target_q}' not found. Did you mean '{candidate}'?",
                    }
                    self.pending.set(pending_payload)
                    _record_stage("confirmation", "waiting_for_confirmation", pending_payload["question"], 0.0)
                    _emit("ask_user_confirmation", {"question": pending_payload["question"], "pending": pending_payload})
                    timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                    return self._build_response(
                        req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                        pending_payload["question"], stages, timings_ms, pending=pending_payload,
                    )
                if not matched:
                    if intent_obj.intent == "SHARE_FILE_WHATSAPP":
                        intent_obj.entities["contact_name"] = target_q or "recipient"
                    else:
                        msg = f"Contact '{target_q}' not found in saved contacts. Add or sync contacts first."
                        _record_stage("execution", "failed", msg, 0.0)
                        timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                        res = self._build_response(req_id, "failed", intent_obj, detection, norm, msg, stages, timings_ms)
                        self._remember_request(req_id, res)
                        return res
                else:
                    intent_obj.entities["contact_name"] = matched["name"]
                    intent_obj.entities["phone"] = matched.get("phone", "")

        # 6. Sensitive-Action Confirmation Gate
        multitask_plan: TaskPlan | None = None
        if intent_obj.execution_route == "ARTEMIS":
            timings_mono["complex_task_identified"] = time.monotonic()
            multitask_plan = build_multitask_plan(
                task_id=req_id,
                original_text=text,
                normalized_text=norm.normalized_text,
                parent_intent=intent_obj,
                app_resolver=self.adb.resolver,
                device_serial=eager_serial,
            )
            timings_mono["task_plan_generated"] = time.monotonic()
            _record_stage(
                "task_planning",
                "success",
                f"{multitask_plan.execution_route}: {multitask_plan.total_planned_steps} step(s)",
            )
            _emit("task_plan_update", {"plan": multitask_plan.to_dict()})

        if intent_obj.requires_confirmation and not confirmed:
            question = intent_obj.confirmation_prompt or f"Confirm executing {intent_obj.intent}?"
            pending_payload = {
                "request_id": req_id,
                "original_text": text,
                "selected_device": selected_device,
                "language_hint": language_hint,
                "question": question,
                "intent": intent_obj.intent,
            }
            if multitask_plan is not None:
                multitask_plan.state = "WAITING_FOR_USER"
                multitask_plan.waiting_for_confirmation = True
                multitask_plan.confirmation_question = question
                pending_payload["task_plan"] = multitask_plan.to_dict()
                _emit("task_plan_update", {"plan": multitask_plan.to_dict()})
            self.pending.set(pending_payload)
            _record_stage("confirmation", "waiting_for_confirmation", question, 0.0)
            _emit("ask_user_confirmation", {"question": question, "pending": pending_payload})
            timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
            extra_wait = {"timings_mono": timings_mono}
            if multitask_plan is not None:
                extra_wait["task_plan"] = multitask_plan.to_dict()
                extra_wait["hybrid_route"] = multitask_plan.execution_route
            return self._build_response(
                req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                question, stages, timings_ms, pending=pending_payload, extra=extra_wait,
            )

        # 7. Resolve and verify ADB device readiness BEFORE execution
        t0 = time.perf_counter()
        dev_ok, target_serial, dev_msg = self.adb.resolve_target_device(selected_device)
        dev_ms = (time.perf_counter() - t0) * 1000.0
        if not dev_ok or not target_serial:
            _record_stage("device_check", "device_unavailable", dev_msg, dev_ms)
            timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
            res = self._build_response(req_id, "device_unavailable", intent_obj, detection, norm, dev_msg, stages, timings_ms)
            self._remember_request(req_id, res)
            return res
        _record_stage("device_check", "success", dev_msg, dev_ms)

        # 8. Execute under pipeline lock
        if not self._exec_lock.acquire(blocking=False):
            msg = "Another command is currently executing. Wait for completion or click Stop."
            _record_stage("execution", "failed", msg, 0.0)
            timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
            return self._build_response(req_id, "failed", intent_obj, detection, norm, msg, stages, timings_ms)

        try:
            t_exec = time.perf_counter()
            timings_mono["execution_started"] = time.monotonic()
            if req_id in self._cancelled_requests:
                _record_stage("execution", "cancelled", "Cancelled before execution.", 0.0)
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                return self._build_response(
                    req_id, "cancelled", intent_obj, detection, norm, "Command cancelled.", stages, timings_ms,
                    extra={"timings_mono": timings_mono},
                )

            if intent_obj.execution_route == "FAST_PATH":
                exec_res = self._execute_fast_path(intent_obj, target_serial)
                timings_mono["android_action_completed"] = time.monotonic()
                timings_mono["execution_completed"] = timings_mono["android_action_completed"]
                timings_mono["verification_completed"] = time.monotonic()
                exec_ms = (time.perf_counter() - t_exec) * 1000.0

                # Handle uninstalled app fallback or ambiguous app/Maps selection confirmation
                if not exec_res["ok"] and exec_res.get("fallback"):
                    fb = exec_res["fallback"]
                    if fb.get("type") == "select_app":
                        pending_payload = {
                            "request_id": req_id,
                            "type": "select_app",
                            "candidates": fb.get("candidates", []),
                            "selected_device": target_serial,
                            "question": fb["prompt"],
                        }
                    elif fb.get("type") == "select_maps_candidate":
                        pending_payload = {
                            "request_id": req_id,
                            "type": "select_maps_candidate",
                            "candidates": fb.get("candidates", []),
                            "travel_mode": fb.get("travel_mode", "driving"),
                            "selected_device": target_serial,
                            "language_hint": language_hint or detection.primary_language,
                            "question": fb["prompt"],
                        }
                    elif fb.get("type") == "confirm_maps_navigation":
                        pending_payload = {
                            "request_id": req_id,
                            "type": "confirm_maps_navigation",
                            "destination": fb.get("destination", ""),
                            "travel_mode": fb.get("travel_mode", "driving"),
                            "selected_device": target_serial,
                            "language_hint": language_hint or detection.primary_language,
                            "question": fb["prompt"],
                        }
                    elif fb.get("type") == "confirm_play_store_install":
                        pending_payload = {
                            "request_id": req_id,
                            "type": "confirm_play_store_install",
                            "app_query": fb.get("app_query", ""),
                            "selected_device": target_serial,
                            "language_hint": language_hint or detection.primary_language,
                            "question": fb["prompt"],
                        }
                    else:
                        pending_payload = {
                            "request_id": req_id,
                            "type": "open_app",
                            "app_key": fb.get("app_key", fb.get("package", "")),
                            "name": fb["name"],
                            "package": fb.get("package"),
                            "selected_device": target_serial,
                            "question": fb["prompt"],
                        }
                    self.pending.set(pending_payload)
                    _record_stage("adb_execution", "waiting_for_confirmation", fb["prompt"], exec_ms)
                    _emit("ask_user_confirmation", {"question": fb["prompt"], "pending": pending_payload})
                    if exec_res.get("maps_diagnostics"):
                        self._last_maps_diagnostics = exec_res["maps_diagnostics"]
                        _emit("maps_diagnostics", exec_res["maps_diagnostics"])
                    timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                    return self._build_response(
                        req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                        fb["prompt"], stages, timings_ms, pending=pending_payload,
                        extra={
                            "timings_mono": timings_mono,
                            "maps_diagnostics": exec_res.get("maps_diagnostics"),
                        },
                    )

                if exec_res.get("maps_diagnostics"):
                    self._last_maps_diagnostics = exec_res["maps_diagnostics"]
                    _emit("maps_diagnostics", exec_res["maps_diagnostics"])
                final_status = "completed" if exec_res["ok"] else "failed"
                _record_stage("adb_execution", final_status, exec_res["message"], exec_ms)
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                app_op = None
                if intent_obj.intent in {"OPEN_APP", "OPEN_SETTINGS", "CLOSE_APP"}:
                    app_op = {
                        "request_id": req_id,
                        "package_name": exec_res.get("package") or intent_obj.entities.get("package_name"),
                        "display_name": exec_res.get("display_name") or intent_obj.entities.get("app_name"),
                        "launcher_activity": exec_res.get("launcher_activity") or intent_obj.entities.get("launcher_activity"),
                        "device_serial": target_serial,
                        "execution_method": exec_res.get("launch_method", "adb"),
                        "foreground": exec_res.get("foreground"),
                        "verification_evidence": exec_res.get("verification_evidence", exec_res.get("message")),
                        "failure_reason": None if exec_res["ok"] else exec_res["message"],
                    }
                res = self._build_response(
                    req_id, final_status, intent_obj, detection, norm, exec_res["message"], stages, timings_ms,
                    extra={
                        "device_serial": target_serial,
                        "device_data": exec_res.get("status"),
                        "app_operation": app_op,
                        "maps_diagnostics": exec_res.get("maps_diagnostics"),
                        "spoken_te": exec_res.get("spoken_te"),
                        "daily_diagnostics": exec_res.get("daily_diagnostics"),
                        "request_understanding": intent_obj.entities.get("request_understanding"),
                        "timings_mono": timings_mono,
                    },
                )
                self._remember_request(req_id, res)
                return res

            # HYBRID / ARTEMIS complex multi-step path
            goal = intent_obj.entities.get("goal", norm.normalized_text)
            if multitask_plan is None:
                timings_mono["complex_task_identified"] = time.monotonic()
                multitask_plan = build_multitask_plan(
                    task_id=req_id,
                    original_text=text,
                    normalized_text=norm.normalized_text,
                    parent_intent=intent_obj,
                    app_resolver=self.adb.resolver,
                    device_serial=target_serial,
                )
                timings_mono["task_plan_generated"] = time.monotonic()

            def _progress_cb(evt: dict):
                _emit("task_progress", evt)
                if on_progress:
                    try:
                        on_progress(evt)
                    except Exception:
                        pass

            def _plan_update_cb(plan_dict: dict):
                _emit("task_plan_update", {"plan": plan_dict})

            hybrid = HybridTaskExecutor(
                fast_step_executor=self._execute_fast_path,
                artemis_runner=self.artemis,
                adb_service=self.adb,
                ui_engine=self.ui,
                autonomous_executor=self.autonomous,
            )
            hybrid_res = hybrid.execute_plan(
                plan=multitask_plan,
                serial=target_serial,
                full_goal=goal,
                timings_mono=timings_mono,
                is_cancelled=lambda: req_id in self._cancelled_requests,
                on_plan_update=_plan_update_cb,
                on_log=lambda ln: _emit("log_event", {"type": "ARTEMIS", "line": ln, "timestamp": time.strftime("%H:%M:%S")}),
                on_artemis_progress=_progress_cb,
                confirmed=confirmed,
                on_event=emit_event,
                lang=language_hint or detection.primary_language,
            )
            exec_ms = (time.perf_counter() - t_exec) * 1000.0
            final_status = hybrid_res["status"]

            if final_status == "waiting_for_confirmation" and hybrid_res.get("pending_fallback"):
                fb = hybrid_res["pending_fallback"]
                fb_type = fb.get("type", "open_app")
                if fb_type == "autonomous_high_risk":
                    pending_payload = {
                        "request_id": req_id,
                        "type": "autonomous_high_risk",
                        "original_text": fb.get("original_text", text),
                        "selected_device": target_serial,
                        "language_hint": language_hint or detection.primary_language,
                        "question": fb.get("question", hybrid_res["message"]),
                        "task_plan": multitask_plan.to_dict(),
                    }
                    prompt_q = pending_payload["question"]
                else:
                    pending_payload = {
                        "request_id": req_id,
                        "type": "open_app",
                        "app_key": fb["app_key"],
                        "name": fb["name"],
                        "selected_device": target_serial,
                        "question": fb["prompt"],
                        "task_plan": multitask_plan.to_dict(),
                    }
                    prompt_q = fb["prompt"]
                self.pending.set(pending_payload)
                _record_stage("adb_execution", "waiting_for_confirmation", prompt_q, exec_ms)
                _emit("ask_user_confirmation", {"question": prompt_q, "pending": pending_payload})
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                return self._build_response(
                    req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                    prompt_q, stages, timings_ms, pending=pending_payload,
                    extra={
                        "timings_mono": timings_mono,
                        "task_plan": multitask_plan.to_dict(),
                        "hybrid_route": multitask_plan.execution_route,
                        "autonomous_trace": hybrid_res.get("autonomous_trace"),
                    },
                )

            _record_stage("artemis_execution", final_status, hybrid_res["message"], exec_ms)
            timings_mono["task_completion_emitted"] = time.monotonic()
            plan_snapshot = multitask_plan.to_dict()
            _emit("task_plan_update", {"plan": plan_snapshot})
            timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
            res = self._build_response(
                req_id, final_status, intent_obj, detection, norm, hybrid_res["message"], stages, timings_ms,
                extra={
                    "device_serial": target_serial,
                    "artemis_excerpt": hybrid_res.get("artemis_excerpt", ""),
                    "artemis_metrics": hybrid_res.get("artemis_metrics", {}),
                    "autonomous_trace": hybrid_res.get("autonomous_trace"),
                    "completed_steps": multitask_plan.completed_steps,
                    "hybrid_route": multitask_plan.execution_route,
                    "task_plan": plan_snapshot,
                    "timings_mono": timings_mono,
                },
            )
            self._remember_request(req_id, res)
            return res
        finally:
            self._exec_lock.release()

    def confirm_pending(self, answer: str, emit_event=None) -> dict:
        """Handle user confirmation ('yes'/'no') for a waiting pending action."""
        pending = self.pending.get()
        if not pending:
            return {"status": "failed", "message": "No pending confirmation found (or it expired)."}

        norm = normalize_command(answer)
        ans_lower = norm.normalized_text.strip().lower()
        is_yes = ans_lower in {"yes", "y", "ok", "okay", "confirm", "proceed", "sure", "haan", "avunu", "aama", "haudu", "ho"}
        is_no = ans_lower in {"no", "n", "cancel", "stop", "abort", "nahi", "vaddu", "illai", "beda", "nako"}

        if not is_yes and not is_no:
            # Handle ambiguous app disambiguation reply (name or candidate number '1', '2', ...)
            if pending.get("type") == "select_app" and pending.get("candidates"):
                cands = pending["candidates"]
                chosen = None
                if ans_lower.isdigit():
                    idx_pick = int(ans_lower) - 1
                    if 0 <= idx_pick < len(cands):
                        chosen = cands[idx_pick]
                raw_ans_low = (answer or "").strip().lower()
                if chosen is None:
                    for c in cands:
                        lbl = c["display_name"].lower()
                        pkg_l = c["package_name"].lower()
                        if raw_ans_low in lbl or raw_ans_low in pkg_l or ans_lower in lbl or ans_lower in pkg_l:
                            chosen = c
                            break
                if chosen is not None:
                    self.pending.clear()
                    serial = pending.get("selected_device")
                    dev_ok, target_serial, dev_msg = self.adb.resolve_target_device(serial)
                    if not dev_ok or not target_serial:
                        return {"request_id": pending.get("request_id"), "status": "failed", "message": dev_msg}
                    exec_res = self.adb.open_app(
                        chosen["display_name"],
                        target_serial,
                        explicit_package=chosen["package_name"],
                        launcher_activity=chosen.get("launcher_activity"),
                    )
                    return {
                        "request_id": pending.get("request_id"),
                        "status": "completed" if exec_res["ok"] else "failed",
                        "message": exec_res["message"],
                        "execution_route": "FAST_PATH",
                    }
            # Handle Google Maps disambiguation selection ("1", "మొదటిది", "Apollo", ...)
            if pending.get("type") == "select_maps_candidate" and pending.get("candidates"):
                cands = pending["candidates"]
                req_pick = parse_location_request(answer, normalized_text=norm.normalized_text, has_pending_candidates=True)
                chosen = None
                if req_pick.candidate_index is not None:
                    idx_pick = req_pick.candidate_index - 1
                    if 0 <= idx_pick < len(cands):
                        chosen = cands[idx_pick]
                elif ans_lower.isdigit():
                    idx_pick = int(ans_lower) - 1
                    if 0 <= idx_pick < len(cands):
                        chosen = cands[idx_pick]
                if chosen is None:
                    raw_ans_low = (answer or "").strip().lower()
                    for c in cands:
                        cname = str(c.get("name", "")).lower()
                        if raw_ans_low in cname or any(w in cname for w in raw_ans_low.split() if len(w) >= 3):
                            chosen = c
                            break
                if chosen is not None:
                    self.pending.clear()
                    serial = pending.get("selected_device")
                    dev_ok, target_serial, dev_msg = self.adb.resolve_target_device(serial)
                    if not dev_ok or not target_serial:
                        return {"request_id": pending.get("request_id"), "status": "failed", "message": dev_msg}
                    dest_name = chosen["name"]
                    mode = req_pick.travel_mode if req_pick.travel_mode_explicit else pending.get("travel_mode", "driving")
                    prefs = self.preferences.get_preferences("default")
                    nav_out = self.maps.start_navigation(
                        target_serial,
                        dest_name,
                        travel_mode=mode,
                        accessibility_mode=prefs.get("accessibility_mode", "standard"),
                    )
                    self._last_maps_diagnostics = nav_out
                    self._maps_state["active_destination"] = dest_name
                    self._maps_state["travel_mode"] = mode
                    if emit_event:
                        emit_event("maps_diagnostics", nav_out)
                    is_te = str(pending.get("language_hint", "")).startswith("te")
                    return {
                        "request_id": pending.get("request_id"),
                        "status": "completed" if nav_out.get("ok") else "failed",
                        "message": nav_out.get("spoken_te") if is_te and nav_out.get("spoken_te") else nav_out.get("message", ""),
                        "execution_route": "FAST_PATH",
                        "maps_diagnostics": nav_out,
                    }
            # Handle ambiguous contact selection ("1", "2", "Reddy", ...)
            if pending.get("type") == "select_contact" and pending.get("candidates"):
                cands = pending["candidates"]
                chosen = None
                if ans_lower.isdigit():
                    idx_pick = int(ans_lower) - 1
                    if 0 <= idx_pick < len(cands):
                        chosen = cands[idx_pick]
                elif ans_lower in {"first", "మొదటిది"} and len(cands) >= 1:
                    chosen = cands[0]
                elif ans_lower in {"second", "రెండోది"} and len(cands) >= 2:
                    chosen = cands[1]
                if chosen is None:
                    raw_ans_low = (answer or "").strip().lower()
                    for c in cands:
                        cname = str(c.get("name", "")).lower()
                        if raw_ans_low in cname or any(w in cname for w in raw_ans_low.split() if len(w) >= 2):
                            chosen = c
                            break
                if chosen is not None:
                    self.pending.clear()
                    override = pending.get("intent_override") or "CALL_CONTACT"
                    if override == "CALL_CONTACT":
                        orig_text = f"call {chosen['name']}"
                    elif override == "SEND_WHATSAPP":
                        orig_text = f"send whatsapp to {chosen['name']} saying {pending.get('message_override', '')}"
                    else:
                        orig_text = pending.get("original_text", "")
                    return self.process_command(
                        text=orig_text,
                        selected_device=pending.get("selected_device"),
                        language_hint=pending.get("language_hint"),
                        request_id=f"{pending.get('request_id', str(uuid.uuid4())[:8])}-csel",
                        confirmed=False,
                        emit_event=emit_event,
                    )
            return {"status": "waiting_for_confirmation", "message": "Please reply Yes or No to confirm.", "pending": pending}

        self.pending.clear()
        if is_no:
            return {
                "request_id": pending.get("request_id"),
                "status": "rejected",
                "message": "Action was not performed because it was declined by the user.",
            }

        # Execute confirmed Maps navigation directly
        if pending.get("type") == "confirm_maps_navigation" and pending.get("destination"):
            serial = pending.get("selected_device")
            dev_ok, target_serial, dev_msg = self.adb.resolve_target_device(serial)
            if not dev_ok or not target_serial:
                return {"request_id": pending.get("request_id"), "status": "failed", "message": dev_msg}
            dest_name = pending["destination"]
            mode = pending.get("travel_mode", "driving")
            prefs = self.preferences.get_preferences("default")
            nav_out = self.maps.start_navigation(
                target_serial,
                dest_name,
                travel_mode=mode,
                accessibility_mode=prefs.get("accessibility_mode", "standard"),
            )
            self._last_maps_diagnostics = nav_out
            self._maps_state["active_destination"] = dest_name
            self._maps_state["travel_mode"] = mode
            if emit_event:
                emit_event("maps_diagnostics", nav_out)
            is_te = str(pending.get("language_hint", "")).startswith("te")
            return {
                "request_id": pending.get("request_id"),
                "status": "completed" if nav_out.get("ok") else "failed",
                "message": nav_out.get("spoken_te") if is_te and nav_out.get("spoken_te") else nav_out.get("message", ""),
                "execution_route": "FAST_PATH",
                "maps_diagnostics": nav_out,
            }

        # Execute confirmed Play Store install search directly
        if pending.get("type") == "confirm_play_store_install" and pending.get("app_query"):
            serial = pending.get("selected_device")
            dev_ok, target_serial, dev_msg = self.adb.resolve_target_device(serial)
            if not dev_ok or not target_serial:
                return {"request_id": pending.get("request_id"), "status": "failed", "message": dev_msg}
            out = self.daily.open_play_store_guided(pending["app_query"], target_serial)
            return {
                "request_id": pending.get("request_id"),
                "status": "completed" if out["ok"] else "failed",
                "message": out.get("spoken_te") if str(pending.get("language_hint", "")).startswith("te") else out["message"],
                "execution_route": "FAST_PATH",
                "spoken_te": out.get("spoken_te"),
            }

        # Execute confirmed fallback open_app directly
        if pending.get("type") == "open_app" and pending.get("app_key"):
            serial = pending.get("selected_device")
            dev_ok, target_serial, dev_msg = self.adb.resolve_target_device(serial)
            if not dev_ok or not target_serial:
                return {"request_id": pending.get("request_id"), "status": "failed", "message": dev_msg}
            exec_res = self.adb.open_app(pending["app_key"], target_serial)
            return {
                "request_id": pending.get("request_id"),
                "status": "completed" if exec_res["ok"] else "failed",
                "message": exec_res["message"],
                "execution_route": "FAST_PATH",
            }

        # Re-run confirmed command with confirmed=True and a fresh confirmation suffix ID
        orig_text = pending.get("original_text", "")
        if pending.get("target_override"):
            if pending.get("intent_override") == "CALL_CONTACT":
                orig_text = f"call {pending['target_override']}"
            elif pending.get("intent_override") == "SEND_WHATSAPP" and pending.get("message_override"):
                orig_text = f"send whatsapp to {pending['target_override']} saying {pending['message_override']}"
        confirm_req_id = f"{pending.get('request_id', str(uuid.uuid4())[:8])}-confirmed"
        return self.process_command(
            text=orig_text,
            selected_device=pending.get("selected_device"),
            language_hint=pending.get("language_hint"),
            request_id=confirm_req_id,
            confirmed=True,
            emit_event=emit_event,
        )

    def _execute_fast_path(self, intent: CommandIntent, serial: str) -> dict:
        name = intent.intent
        ent = intent.entities

        if name in {"OPEN_APP", "OPEN_SETTINGS"}:
            query_name = ent.get("raw_app") or ent.get("app_key") or ent.get("app_name") or "settings"
            return self.adb.open_app(
                query_name,
                serial,
                explicit_package=ent.get("package_name"),
                launcher_activity=ent.get("launcher_activity"),
            )
        if name == "CLOSE_APP":
            query_name = ent.get("raw_app") or ent.get("app_name") or ent.get("app_key", "")
            return self.adb.close_app(
                query_name,
                serial,
                explicit_package=ent.get("package_name"),
            )
        if name == "GO_HOME":
            return self.adb.send_keyevent(3, "go home", serial)
        if name == "GO_BACK":
            return self.adb.send_keyevent(4, "go back", serial)
        if name == "RECENT_APPS":
            return self.adb.send_keyevent(187, "open recent apps", serial)
        if name == "TAKE_SCREENSHOT":
            return self.adb.take_screenshot(serial)
        if name == "TURN_ON_FLASHLIGHT":
            return self.adb.set_flashlight(True, serial)
        if name == "TURN_OFF_FLASHLIGHT":
            return self.adb.set_flashlight(False, serial)
        if name == "INCREASE_VOLUME":
            return self.adb.adjust_volume("up", serial)
        if name == "DECREASE_VOLUME":
            return self.adb.adjust_volume("down", serial)
        if name == "SET_VOLUME":
            return self.adb.set_volume(int(ent["level"]), serial)
        if name == "GET_DEVICE_STATUS":
            return self.adb.get_device_status(serial)
        if name == "CALL_CONTACT":
            return self.adb.call_contact(ent.get("contact_name") or ent["target"], ent.get("phone", ""), serial)
        if name == "SEND_WHATSAPP":
            tgt = ent.get("contact_name") or ent["target"]
            ph = ent.get("phone", "")
            msg = ent["message"]
            if type(self.adb).send_whatsapp is ADBService.send_whatsapp:
                return self.daily.send_whatsapp_verified(tgt, ph, msg, serial)
            return self.adb.send_whatsapp(tgt, ph, msg, serial)
        if name == "SEARCH_YOUTUBE":
            return self.adb.search_youtube(ent["query"], serial)
        if name == "SEARCH_AMAZON":
            return self.adb.search_ecommerce("amazon", ent["query"], serial)
        if name == "SEARCH_FLIPKART":
            return self.adb.search_ecommerce("flipkart", ent["query"], serial)
        if name == "SEARCH_PLAY_STORE":
            return self.adb.search_play_store(ent["query"], serial)
        if name == "TYPE_TEXT":
            return self.adb.type_text(ent["text"], serial)
        if name == "OPEN_NOTIFICATIONS":
            res = self.adb.run(["shell", "cmd", "statusbar", "expand-notifications"], serial)
            return {"ok": res.ok, "message": "Opened notifications." if res.ok else res.message}
        if name == "QUICK_SETTINGS":
            res = self.adb.run(["shell", "cmd", "statusbar", "expand-settings"], serial)
            return {"ok": res.ok, "message": "Opened quick settings." if res.ok else res.message}
        if name == "MEDIA_MUTE":
            return self.adb.send_keyevent(164, "mute audio", serial)
        if name == "MEDIA_PLAY_PAUSE":
            return self.adb.send_keyevent(85, "play/pause media", serial)
        if name == "SCROLL_DOWN":
            res = self.adb.run(["shell", "input", "swipe", "540", "1600", "540", "600", "300"], serial)
            return {"ok": res.ok, "message": "Scrolled down." if res.ok else res.message}
        if name == "SCROLL_UP":
            res = self.adb.run(["shell", "input", "swipe", "540", "600", "540", "1600", "300"], serial)
            return {"ok": res.ok, "message": "Scrolled up." if res.ok else res.message}

        if name in {
            "SEARCH_MAPS_NEARBY",
            "SEARCH_MAPS_PLACE",
            "START_MAPS_NAVIGATION",
            "SELECT_MAPS_CANDIDATE",
            "MAPS_CHANGE_MODE",
            "MAPS_NAVIGATION_CONTROL",
        }:
            return self._execute_maps_intent(intent, serial)

        if name in {
            "LOOKUP_CONTACT",
            "ADD_CONTACT",
            "CALL_HISTORY_REDIAL",
            "CALL_ANSWER_REJECT",
            "READ_WHATSAPP_MESSAGES",
            "SHARE_FILE_WHATSAPP",
            "YOUTUBE_CONTROL",
            "FIND_AND_OPEN_FILE",
            "TRAVEL_ASSISTANCE",
            "CHECK_APP_INSTALLED",
            "CONTROL_BLUETOOTH",
            "OPEN_WIFI_SETTINGS",
            "SET_BRIGHTNESS",
            "SET_ALARM",
            "CAMERA_CAPTURE",
        }:
            return self._execute_daily_intent(intent, serial)

        return {"ok": False, "message": f"No fast-path executor registered for intent '{name}'."}

    def _execute_daily_intent(self, intent: CommandIntent, serial: str) -> dict:
        """Execute Modules A, B, C, D, E, H, I workflows cleanly using DailyWorkflowCoordinator."""
        name = intent.intent
        ent = intent.entities
        is_te = str(intent.detected_language).startswith("te")

        if name == "LOOKUP_CONTACT":
            res = self.daily.resolve_contact_candidates(ent.get("target", ""), serial=serial)
            return {"ok": res["status"] in {"unique", "ambiguous"}, "message": res.get("spoken_te") if is_te else res.get("message", ""), "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "ADD_CONTACT":
            res = self.daily.add_contact_confirmed(ent.get("target", ""), ent.get("phone", ""), serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "CALL_HISTORY_REDIAL":
            res = self.daily.get_call_history(serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "CALL_ANSWER_REJECT":
            res = self.daily.handle_incoming_call(ent.get("action", "answer"), serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        if name == "READ_WHATSAPP_MESSAGES":
            res = self.daily.read_visible_whatsapp_messages(serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        if name == "SHARE_FILE_WHATSAPP":
            files_out = self.daily.find_files(ent.get("file_query", ""), serial, file_type=ent.get("file_type", ""), limit=3)
            if not files_out["ok"] or not files_out.get("files"):
                return {"ok": False, "message": files_out.get("spoken_te") if is_te else files_out["message"], "spoken_te": files_out.get("spoken_te")}
            res = self.daily.share_file_confirmed(files_out["files"][0], ent.get("contact_name") or ent.get("target", ""), serial, via_whatsapp=bool(ent.get("via_whatsapp", True)))
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "YOUTUBE_CONTROL":
            act = ent.get("action", "play_search")
            if act in {"pause", "resume"}:
                res = self.daily.control_youtube_playback(act, serial)
            else:
                res = self.daily.search_and_play_youtube(ent.get("query", ""), serial, autoplay=bool(ent.get("autoplay", True)))
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "FIND_AND_OPEN_FILE":
            files_out = self.daily.find_files(ent.get("file_query", ""), serial, file_type=ent.get("file_type", ""), limit=5)
            if not files_out["ok"] or not files_out.get("files"):
                return {"ok": False, "message": files_out.get("spoken_te") if is_te else files_out["message"], "spoken_te": files_out.get("spoken_te")}
            mode = ent.get("mode", "find")
            top_file = files_out["files"][0]
            if mode == "read":
                res = self.daily.read_document_aloud(top_file, serial)
                return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
            if mode == "open":
                res = self.daily.open_file(top_file, serial)
                return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
            return {"ok": True, "message": files_out.get("spoken_te") if is_te else files_out["message"], "spoken_te": files_out.get("spoken_te"), "daily_diagnostics": files_out}
        if name == "TRAVEL_ASSISTANCE":
            res = self.daily.start_travel_assistance(
                ent.get("travel_kind", "train"),
                serial,
                origin=ent.get("origin", ""),
                destination=ent.get("destination", ""),
                pnr=ent.get("pnr", ""),
                target_app=ent.get("target_application") or "",
                user_goal=ent.get("user_goal") or "",
                train_number=ent.get("train_number") or "",
            )
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "CHECK_APP_INSTALLED":
            app_q = ent.get("app_query", "")
            res = self.daily.check_or_guide_install(app_q, serial, launch_if_installed=bool(ent.get("install_requested", False)))
            if res.get("needs_install_confirmation"):
                prompt = res["spoken_te"] if is_te else res["message"]
                return {
                    "ok": False,
                    "message": prompt,
                    "spoken_te": res["spoken_te"],
                    "fallback": {"type": "confirm_play_store_install", "app_query": app_q, "prompt": prompt},
                }
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te"), "daily_diagnostics": res}
        if name == "CONTROL_BLUETOOTH":
            res = self.daily.control_bluetooth(bool(ent.get("turn_on", True)), serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        if name == "OPEN_WIFI_SETTINGS":
            res = self.daily.open_wifi_settings(serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        if name == "SET_BRIGHTNESS":
            res = self.daily.adjust_brightness(ent.get("direction", "up"), serial, level_pct=ent.get("level_pct"))
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        if name == "SET_ALARM":
            res = self.daily.set_alarm(int(ent.get("hour", 6)), int(ent.get("minute", 0)), ent.get("label", "Dhwani Alarm"), serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        if name == "CAMERA_CAPTURE":
            res = self.daily.open_camera_and_capture(bool(ent.get("take_photo", False)), serial)
            return {"ok": bool(res["ok"]), "message": res.get("spoken_te") if is_te else res["message"], "spoken_te": res.get("spoken_te")}
        return {"ok": False, "message": f"Unhandled daily-life intent '{name}'."}

    def _execute_maps_intent(self, intent: CommandIntent, serial: str) -> dict:
        """Execute API-free Google Maps search, disambiguation, verified navigation, and controls."""
        name = intent.intent
        ent = intent.entities
        is_te = str(intent.detected_language).startswith("te")
        prefs = self.preferences.get_preferences("default")
        acc_mode = prefs.get("accessibility_mode", "standard")
        mode = str(ent.get("travel_mode") or self._maps_state.get("travel_mode") or "driving")

        if name == "MAPS_NAVIGATION_CONTROL":
            action = ent.get("control_action", "status")
            if action == "cancel":
                out = self.maps.cancel_navigation(serial)
                self._maps_state["active_destination"] = ""
            elif action == "alternate" and self._maps_state.get("candidates"):
                cands = self._maps_state["candidates"]
                top = cands[1] if len(cands) > 1 else cands[0]
                out = self.maps.start_navigation(serial, top["name"], travel_mode=mode, accessibility_mode=acc_mode)
                self._maps_state["active_destination"] = top["name"]
            else:
                out = self.maps.read_navigation_status(serial)
            return {
                "ok": bool(out.get("ok")),
                "message": (out.get("spoken_te") if is_te and out.get("spoken_te") else out.get("message", "")),
                "maps_diagnostics": out,
            }

        if name == "MAPS_CHANGE_MODE":
            dest = str(self._maps_state.get("active_destination") or ent.get("destination_query") or "").strip()
            if not dest:
                msg_te = "ముందుగా ఏ ప్రాంతానికి వెళ్ళాలో చెప్పండి అండీ."
                msg_en = "Please tell me your destination first."
                return {"ok": False, "message": msg_te if is_te else msg_en}
            nav_out = self.maps.start_navigation(serial, dest, travel_mode=mode, accessibility_mode=acc_mode)
            self._maps_state["travel_mode"] = mode
            return {
                "ok": bool(nav_out.get("ok")),
                "message": (nav_out.get("spoken_te") if is_te and nav_out.get("spoken_te") else nav_out.get("message", "")),
                "maps_diagnostics": nav_out,
            }

        if name == "SELECT_MAPS_CANDIDATE":
            cands = self._maps_state.get("candidates") or []
            idx = ent.get("candidate_index")
            chosen = None
            if isinstance(idx, int) and 1 <= idx <= len(cands):
                chosen = cands[idx - 1]
            if chosen is None and ent.get("answer"):
                ans_low = str(ent["answer"]).lower()
                for c in cands:
                    if ans_low in str(c.get("name", "")).lower():
                        chosen = c
                        break
            if chosen is None:
                return {
                    "ok": False,
                    "message": "సరైన ఎంపిక దొరకలేదు. దయచేసి మొదటిది లేదా రెండోది అని చెప్పండి." if is_te else "Could not match that option. Please say first, second, or the place name.",
                }
            nav_out = self.maps.start_navigation(serial, chosen["name"], travel_mode=mode, accessibility_mode=acc_mode)
            self._maps_state["active_destination"] = chosen["name"]
            self._maps_state["travel_mode"] = mode
            return {
                "ok": bool(nav_out.get("ok")),
                "message": (nav_out.get("spoken_te") if is_te and nav_out.get("spoken_te") else nav_out.get("message", "")),
                "maps_diagnostics": nav_out,
            }

        # Search or Navigation workflow: inspect real UI results before blind navigation whenever needed
        req = LocationRequest(
            matched=True,
            intent_name=name,
            request_kind=str(ent.get("request_kind") or "nearby_category"),
            raw_text=intent.original_text,
            destination_query=str(ent.get("destination_query") or ent.get("target") or ""),
            search_query=str(ent.get("search_query") or ent.get("destination_query") or ent.get("target") or ""),
            category=str(ent.get("category") or ""),
            category_te=str(ent.get("category_te") or ""),
            nearby=bool(ent.get("nearby", False)),
            travel_mode=mode,
            travel_mode_explicit=bool(ent.get("travel_mode_explicit", False)),
            open_now_filter=bool(ent.get("open_now_filter", False)),
        )

        # Generic nearby categories MUST search & inspect results first (never auto-navigate result #1)
        if name in {"SEARCH_MAPS_NEARBY", "SEARCH_MAPS_PLACE"} or req.request_kind in {"nearby_category", "nearby_named"}:
            out = self.maps.search_places(serial, req)
            if not out.get("ok"):
                return {
                    "ok": False,
                    "message": (out.get("spoken_te") if is_te and out.get("spoken_te") else out.get("message", "")),
                    "maps_diagnostics": out,
                }
            if out.get("disambiguation_required"):
                self._maps_state["candidates"] = list(out.get("candidates") or [])
                self._maps_state["travel_mode"] = mode
                prompt = out.get("spoken_te") if is_te else out.get("spoken_en", out["message"])
                return {
                    "ok": False,
                    "message": prompt,
                    "maps_diagnostics": out,
                    "fallback": {
                        "type": "select_maps_candidate",
                        "candidates": out.get("candidates", []),
                        "travel_mode": mode,
                        "prompt": prompt,
                    },
                }
            chosen = out.get("selected_place") or req.destination_query
            self._maps_state["active_destination"] = chosen
            self._maps_state["travel_mode"] = mode
            prompt = out.get("spoken_te") if is_te else out.get("spoken_en", out["message"])
            return {
                "ok": False,
                "message": prompt,
                "maps_diagnostics": out,
                "fallback": {
                    "type": "confirm_maps_navigation",
                    "destination": chosen,
                    "travel_mode": mode,
                    "prompt": prompt,
                },
            }

        # START_MAPS_NAVIGATION for explicit destination: verify live Maps search unless already unambiguous
        search_out = self.maps.search_places(serial, req)
        if not search_out.get("ok"):
            return {
                "ok": False,
                "message": (search_out.get("spoken_te") if is_te and search_out.get("spoken_te") else search_out.get("message", "")),
                "maps_diagnostics": search_out,
            }
        if search_out.get("disambiguation_required"):
            self._maps_state["candidates"] = list(search_out.get("candidates") or [])
            self._maps_state["travel_mode"] = mode
            prompt = search_out.get("spoken_te") if is_te else search_out.get("spoken_en", search_out["message"])
            return {
                "ok": False,
                "message": prompt,
                "maps_diagnostics": search_out,
                "fallback": {
                    "type": "select_maps_candidate",
                    "candidates": search_out.get("candidates", []),
                    "travel_mode": mode,
                    "prompt": prompt,
                },
            }

        dest_final = search_out.get("selected_place") or req.destination_query
        nav_out = self.maps.start_navigation(serial, dest_final, travel_mode=mode, accessibility_mode=acc_mode)
        self._maps_state["active_destination"] = dest_final
        self._maps_state["travel_mode"] = mode
        return {
            "ok": bool(nav_out.get("ok")),
            "message": (nav_out.get("spoken_te") if is_te and nav_out.get("spoken_te") else nav_out.get("message", "")),
            "maps_diagnostics": nav_out,
        }

    @staticmethod
    def _build_response(
        request_id: str,
        status: str,
        intent_obj: CommandIntent,
        detection,
        norm,
        message: str,
        stages: list[dict],
        timings_ms: dict[str, float],
        pending: dict | None = None,
        extra: dict | None = None,
    ) -> dict:
        resp = {
            "request_id": request_id,
            "status": status,
            "original_text": norm.original_text,
            "detected_language": detection.to_dict(),
            "normalized_text": norm.normalized_text,
            "intent": intent_obj.to_dict(),
            "execution_route": intent_obj.execution_route,
            "message": sanitize_diagnostic_text(message),
            "stages": stages,
            "timings_ms": timings_ms,
        }
        if pending:
            resp["pending"] = pending
        if extra:
            resp.update(extra)
        return resp

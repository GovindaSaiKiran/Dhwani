"""Unified Dhwani Command Processing Pipeline (WebUI -> ADB / Artemis)."""

from __future__ import annotations

from collections import OrderedDict
import threading
import time
import uuid

from dhwani.adb_service import ADBService
from dhwani.artemis_runner import ArtemisRunner
from dhwani.config import sanitize_diagnostic_text
from dhwani.intent import CommandIntent, IntentValidationError, extract_intent
from dhwani.language import detect_language, normalize_command
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.multitask import HybridTaskExecutor, TaskPlan, build_multitask_plan


class DhwaniPipeline:
    """Coordinates language detection, normalization, intent validation, routing, and execution."""

    def __init__(
        self,
        adb_service: ADBService | None = None,
        artemis_runner: ArtemisRunner | None = None,
        memory_store: MemoryStore | None = None,
        pending_store: PendingActionStore | None = None,
    ):
        self.adb = adb_service or ADBService()
        self.artemis = artemis_runner or ArtemisRunner()
        self.memory = memory_store or MemoryStore()
        self.pending = pending_store or PendingActionStore()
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

        # 3. Intent Extraction & Validation
        t0 = time.perf_counter()
        try:
            def _lookup_contact(q: str):
                c, _, _ = self.memory.resolve_contact(q)
                return c

            intent_obj = extract_intent(req_id, detection, norm, contacts_lookup=_lookup_contact)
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

        # 5. Contact disambiguation / missing phone check for CALL_CONTACT / SEND_WHATSAPP
        if intent_obj.intent in {"CALL_CONTACT", "SEND_WHATSAPP"}:
            target_q = intent_obj.entities.get("target", "")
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
                msg = f"Contact '{target_q}' not found in saved contacts. Add or sync contacts first."
                _record_stage("execution", "failed", msg, 0.0)
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                res = self._build_response(req_id, "failed", intent_obj, detection, norm, msg, stages, timings_ms)
                self._remember_request(req_id, res)
                return res
            intent_obj.entities["contact_name"] = matched["name"]
            intent_obj.entities["phone"] = matched["phone"]

        # 6. Sensitive-Action Confirmation Gate
        multitask_plan: TaskPlan | None = None
        if intent_obj.execution_route == "ARTEMIS":
            timings_mono["complex_task_identified"] = time.monotonic()
            multitask_plan = build_multitask_plan(
                task_id=req_id,
                original_text=text,
                normalized_text=norm.normalized_text,
                parent_intent=intent_obj,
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

                # Handle uninstalled app fallback confirmation
                if not exec_res["ok"] and exec_res.get("fallback"):
                    fb = exec_res["fallback"]
                    pending_payload = {
                        "request_id": req_id,
                        "type": "open_app",
                        "app_key": fb["app_key"],
                        "name": fb["name"],
                        "selected_device": target_serial,
                        "question": fb["prompt"],
                    }
                    self.pending.set(pending_payload)
                    _record_stage("adb_execution", "waiting_for_confirmation", fb["prompt"], exec_ms)
                    _emit("ask_user_confirmation", {"question": fb["prompt"], "pending": pending_payload})
                    timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                    return self._build_response(
                        req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                        fb["prompt"], stages, timings_ms, pending=pending_payload,
                        extra={"timings_mono": timings_mono},
                    )

                final_status = "completed" if exec_res["ok"] else "failed"
                _record_stage("adb_execution", final_status, exec_res["message"], exec_ms)
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                res = self._build_response(
                    req_id, final_status, intent_obj, detection, norm, exec_res["message"], stages, timings_ms,
                    extra={
                        "device_serial": target_serial,
                        "device_data": exec_res.get("status"),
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
            )
            exec_ms = (time.perf_counter() - t_exec) * 1000.0
            final_status = hybrid_res["status"]

            if final_status == "waiting_for_confirmation" and hybrid_res.get("pending_fallback"):
                fb = hybrid_res["pending_fallback"]
                pending_payload = {
                    "request_id": req_id,
                    "type": "open_app",
                    "app_key": fb["app_key"],
                    "name": fb["name"],
                    "selected_device": target_serial,
                    "question": fb["prompt"],
                    "task_plan": multitask_plan.to_dict(),
                }
                self.pending.set(pending_payload)
                _record_stage("adb_execution", "waiting_for_confirmation", fb["prompt"], exec_ms)
                _emit("ask_user_confirmation", {"question": fb["prompt"], "pending": pending_payload})
                timings_ms["total"] = round((time.perf_counter() - t_total_start) * 1000.0, 2)
                return self._build_response(
                    req_id, "waiting_for_confirmation", intent_obj, detection, norm,
                    fb["prompt"], stages, timings_ms, pending=pending_payload,
                    extra={
                        "timings_mono": timings_mono,
                        "task_plan": multitask_plan.to_dict(),
                        "hybrid_route": multitask_plan.execution_route,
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
            return {"status": "waiting_for_confirmation", "message": "Please reply Yes or No to confirm.", "pending": pending}

        self.pending.clear()
        if is_no:
            return {
                "request_id": pending.get("request_id"),
                "status": "rejected",
                "message": "Action was not performed because it was declined by the user.",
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
            return self.adb.open_app(ent.get("app_key", "settings"), serial)
        if name == "CLOSE_APP":
            return self.adb.close_app(ent["app_key"], serial)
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
            return self.adb.send_whatsapp(ent.get("contact_name") or ent["target"], ent.get("phone", ""), ent["message"], serial)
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

        return {"ok": False, "message": f"No fast-path executor registered for intent '{name}'."}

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

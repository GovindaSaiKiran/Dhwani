"""Universal Goal-Based Adaptive Task Planner (device-inventory & live-UI driven)."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import time
from typing import Any

from dhwani.ui_perception import classify_control_risk


EXECUTION_METHODS = {
    "ADB_OPEN_APP",
    "ADB_KEYEVENT",
    "UI_TAP",
    "UI_TAP_SEQUENCE",
    "UI_LONG_PRESS",
    "UI_ENTER_TEXT",
    "UI_TOGGLE",
    "UI_SCROLL",
    "UI_READ",
    "UI_VISUAL_TAP",
    "ARTEMIS_DELEGATE",
    "COMPLETE",
    "ASK_USER",
    "PAUSE_FOR_SECURITY",
}


@dataclass
class GoalActionStep:
    """Structured planned step bound to live screen semantics and verification rules."""

    action_id: str
    intended_outcome: str
    required_application: str | None = None
    target_control: str | None = None
    dependencies: list[str] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)
    execution_method: str = "UI_TAP"
    verification_condition: str = "ui_changed"
    risk_level: str = "LOW"  # LOW | MEDIUM | HIGH
    status: str = "PENDING"  # PENDING | RUNNING | COMPLETED | FAILED | WAITING_FOR_USER | BLOCKED
    reason: str = ""
    latency_ms: float = 0.0
    llm_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "intended_outcome": self.intended_outcome,
            "required_application": self.required_application,
            "target_control": self.target_control,
            "dependencies": list(self.dependencies),
            "parameters": dict(self.parameters),
            "execution_method": self.execution_method,
            "verification_condition": self.verification_condition,
            "risk_level": self.risk_level,
            "status": self.status,
            "reason": self.reason,
            "latency_ms": round(self.latency_ms, 2),
            "llm_used": self.llm_used,
        }


_SYSTEM_PLANNER_PROMPT = """You are Dhwani's Universal Android Goal Planner.
You operate ANY installed Android application using ONLY the live observed screen and generic Android UI primitives — NEVER assume hardcoded coordinates or memorized app menus.

Available execution_method values:
- "ADB_OPEN_APP": launch an installed app (target_control = exact display_name or package_name from inventory_catalog)
- "UI_TAP": tap a visible clickable control matching target_control from interactive_labels
- "UI_TAP_SEQUENCE": tap a short sequence of visible buttons/digits in one step (parameters.sequence=["1","0","0","+","2","0","0","="], optional parameters.read_after=true to read the screen right after — ideal for calculators, keypads, or dialers)
- "UI_LONG_PRESS": long-press an element matching target_control
- "UI_ENTER_TEXT": focus editable field (target_control) and enter parameters.text (set parameters.submit=true if search/submit)
- "UI_TOGGLE": toggle a switch/checkbox (target_control, parameters.desired_state=true|false|null)
- "UI_SCROLL": scroll screen to find off-screen content (parameters.direction="down"|"up"|"left"|"right")
- "UI_READ": read & summarize visible screen information for the user
- "UI_VISUAL_TAP": ONLY when accessibility_quality is "poor" or "none" and hierarchy lacks the control
- "ADB_KEYEVENT": send navigation key (parameters.keycode=4 for back, 3 for home, 66 for enter)
- "COMPLETE": the user's goal has ALREADY been visibly achieved based on foreground_package & visible_text (include the exact visible answer/result in parameters.spoken_prompt)
- "ASK_USER": genuine ambiguity or missing user parameter; ask one short question in spoken_prompt
- "PAUSE_FOR_SECURITY": login, OTP, PIN, biometric, payment authorization, or CAPTCHA must be done by the user
- "ARTEMIS_DELEGATE": ONLY if screen requires deep visual reasoning that generic primitives repeatedly failed on

Rules:
1. Follow translated_goal_en strictly. NEVER substitute or perform an unrelated task or tap an unrelated home-feed video, ad, or random contact that does not match the user's target.
2. Dismiss benign popups/permission prompts ("Allow", "While using the app", "Skip", "Dismiss") before main task if they block the screen.
3. Mark risk_level="HIGH" for any Pay, Purchase, Checkout, Book, Confirm Order, Send Message/Money, Delete, or Uninstall step.
4. NEVER invent app packages not present in inventory_catalog.
5. If a required target button/contact/item cannot be found after searching/scrolling, return ASK_USER or COMPLETE explaining what is visible instead of tapping a wrong item.
6. Keep response strictly JSON:
{
  "execution_method": "...",
  "intended_outcome": "short goal for this step",
  "required_application": "pkg or null",
  "target_control": "exact label from visible UI or app name, else null",
  "parameters": {},
  "verification_condition": "ui_changed|foreground_changed|text_present|toggle_changed|content_extracted|none",
  "risk_level": "LOW|MEDIUM|HIGH",
  "reason": "1-sentence justification",
  "spoken_prompt": "concise natural Telugu feedback if COMPLETE/ASK_USER/PAUSE_FOR_SECURITY"
}
"""


def _goal_risk_level(goal_text: str, target_control: str | None = None) -> str:
    ctrl_risk = classify_control_risk(target_control or "")
    if ctrl_risk == "HIGH":
        return "HIGH"
    low = f" {(goal_text or '').lower()} "
    if any(k in low for k in (
        " pay ", " payment ", " checkout ", " purchase ", " buy ", " order ", " book ",
        " delete ", " uninstall ", " remove ", " send money ", " transfer ", " reset ",
        " చెల్లించు ", " కొను ", " పంపు ", " డిలీట్ ",
    )):
        return "HIGH"
    if ctrl_risk == "MEDIUM":
        return "MEDIUM"
    return "LOW"


def match_goal_to_inventory_app(goal_text: str, inventory_catalog: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Match a natural goal to an actually installed launchable app without hardcoding."""
    if not goal_text or not inventory_catalog:
        return None
    low = goal_text.lower()
    best: tuple[float, dict[str, Any]] | None = None
    tokens = set(re.findall(r"[a-z0-9]{2,}", low))
    for item in inventory_catalog:
        disp = (item.get("display_name") or "").lower()
        pkg = (item.get("package_name") or "").lower()
        aliases = [str(a).lower() for a in (item.get("aliases") or [])]

        score = 0.0
        if disp and len(disp) >= 3 and re.search(rf"\b{re.escape(disp)}\b", low):
            score = max(score, 0.98)
        for al in aliases:
            if al and len(al) >= 3 and re.search(rf"\b{re.escape(al)}\b", low):
                score = max(score, 0.92)
        if not score:
            app_tokens = set(re.findall(r"[a-z0-9]{3,}", disp + " " + " ".join(aliases) + " " + pkg))
            overlap = tokens & app_tokens - {"app", "open", "android", "mobile", "com", "org", "use", "find", "check"}
            if overlap:
                score = 0.72 + 0.08 * min(3, len(overlap))

        if score > 0 and (best is None or score > best[0]):
            best = (score, item)

    return best[1] if best and best[0] >= 0.78 else None


class UniversalGoalPlanner:
    """Plans and adapts generic execution steps from user goals, device inventory, and live UI."""

    def __init__(self, llm_client: Any = None):
        self.llm = llm_client
        self._goal_brief_cache: dict[str, dict[str, str]] = {}

    def _get_goal_brief(self, goal_text: str, normalized_text: str) -> dict[str, str]:
        """Translate mixed Telugu/Tenglish/Hindi multi-step requests into crisp English intent once per goal."""
        key = f"{goal_text}||{normalized_text}"
        if key in self._goal_brief_cache:
            return self._goal_brief_cache[key]
        brief: dict[str, str] = {"translated_goal_en": normalized_text or goal_text}
        if self.llm is None or not self.llm.is_configured():
            return brief
        text_probe = f"{goal_text} {normalized_text}"
        has_indic_or_romanized = any(ord(c) > 127 for c in text_probe) or bool(
            re.search(
                r"\b(?:chesi|cheyyi|chey|pettu|pampu|choosi|chudu|vetuku|vethuku|lopu|ane|akkada|ikkada|athaniki|karo|bhejo|kholo)\b",
                text_probe,
                re.IGNORECASE,
            )
        )
        if not has_indic_or_romanized:
            self._goal_brief_cache[key] = brief
            return brief
        resp = self.llm.generate_json(
            system_prompt=(
                "Translate the user's Telugu/Tenglish/Hindi Android phone command into a precise JSON execution brief. "
                "Preserve EVERY step, exact app name, exact contact name, exact message text, and exact search query. "
                "Return ONLY JSON with keys: translated_goal_en, target_app, target_contact_or_item, text_to_enter."
            ),
            user_prompt=json.dumps({"raw": goal_text, "normalized": normalized_text}, ensure_ascii=False),
            max_output_tokens=160,
            temperature=0.05,
        )
        if resp.ok and isinstance(resp.parsed_json, dict):
            for k in ("translated_goal_en", "target_app", "target_contact_or_item", "text_to_enter"):
                val = str(resp.parsed_json.get(k) or "").strip()
                if val:
                    brief[k] = val
        self._goal_brief_cache[key] = brief
        return brief

    def plan_next_step(
        self,
        step_index: int,
        goal_text: str,
        normalized_text: str,
        ui_snapshot: Any,
        inventory_catalog: list[dict[str, Any]],
        action_history: list[dict[str, Any]] | None = None,
        dialogue_context: dict[str, Any] | None = None,
        lang: str = "te-IN",
    ) -> GoalActionStep:
        """Produce the next adaptive GoalActionStep given current UI reality."""
        t0 = time.perf_counter()
        action_id = f"act-{step_index}"
        history = action_history or []
        u = getattr(ui_snapshot, "understanding", None)
        fg_pkg = getattr(ui_snapshot, "foreground_package", None)

        # 0. Security / auth gate always takes priority over planning taps
        if getattr(ui_snapshot, "sensitive_screen", False):
            reason = getattr(ui_snapshot, "sensitive_reason", "Sensitive verification active")
            return GoalActionStep(
                action_id=action_id,
                intended_outcome="Pause for user authentication or protected confirmation",
                required_application=fg_pkg,
                execution_method="PAUSE_FOR_SECURITY",
                verification_condition="none",
                risk_level="HIGH",
                status="WAITING_FOR_USER",
                reason=reason,
                parameters={"spoken_prompt": (
                    f"భద్రతా కారణాల వల్ల ({reason}) మీరు ఫోన్ లో స్వయంగా పూర్తి చేయాలి. పూర్తయ్యాక చెప్పండి."
                    if lang.startswith("te")
                    else f"Please complete the protected step on your phone ({reason}), then tell me to continue."
                )},
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # 1. Modal / Permission popup safe handling (unless popup dismissal was already tried)
        if u and u.modal_detected and u.modal_dismiss_options:
            already_dismissed = any(h.get("intended_outcome", "").startswith("Dismiss popup") for h in history[-2:])
            if not already_dismissed:
                # Prefer safe non-destructive Allow/While using/Dismiss/Skip option
                preferred = None
                for opt in u.modal_dismiss_options:
                    olow = opt.lower()
                    if any(w in olow for w in ("while using", "allow", "dismiss", "skip", "got it", "not now", "later", "ok", "accept")):
                        preferred = opt
                        break
                if preferred and classify_control_risk(preferred) != "HIGH":
                    return GoalActionStep(
                        action_id=action_id,
                        intended_outcome=f"Dismiss popup using '{preferred}'",
                        required_application=fg_pkg,
                        target_control=preferred,
                        execution_method="UI_TAP",
                        verification_condition="ui_changed",
                        risk_level="LOW",
                        reason="Clear obstructing modal/permission dialog before continuing goal.",
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    )

        # 1b. Fast-path batched calculator/keypad sequence (Sanna-inspired multi-tap batching)
        if "calculator" in (fg_pkg or "").lower() and not any(
            h.get("execution_method") == "UI_TAP_SEQUENCE" and h.get("ok") for h in history
        ):
            calc_seq = self._extract_calculator_sequence(goal_text, normalized_text)
            if calc_seq:
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Calculate {''.join(calc_seq)} in Calculator",
                    required_application=fg_pkg,
                    target_control=calc_seq[0],
                    execution_method="UI_TAP_SEQUENCE",
                    parameters={"sequence": calc_seq, "read_after": True},
                    verification_condition="ui_changed",
                    risk_level="LOW",
                    reason="Batch calculator keypad taps and read result aloud.",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )

        # 2. LLM adaptive planning when configured
        if self.llm is not None and self.llm.is_configured():
            step = self._plan_with_llm(
                action_id=action_id,
                goal_text=goal_text,
                normalized_text=normalized_text,
                ui_snapshot=ui_snapshot,
                inventory_catalog=inventory_catalog,
                history=history,
                dialogue_context=dialogue_context,
            )
            if step is not None:
                step.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                return step

        # 3. Deterministic adaptive fallback planner (zero hardcoded app scripts)
        step = self._plan_deterministic(
            action_id=action_id,
            goal_text=goal_text,
            normalized_text=normalized_text,
            ui_snapshot=ui_snapshot,
            inventory_catalog=inventory_catalog,
            history=history,
            lang=lang,
        )
        step.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return step

    def _plan_with_llm(
        self,
        action_id: str,
        goal_text: str,
        normalized_text: str,
        ui_snapshot: Any,
        inventory_catalog: list[dict[str, Any]],
        history: list[dict[str, Any]],
        dialogue_context: dict[str, Any] | None,
    ) -> GoalActionStep | None:
        u = getattr(ui_snapshot, "understanding", None)
        fg_pkg = getattr(ui_snapshot, "foreground_package", None)
        goal_brief = self._get_goal_brief(goal_text, normalized_text)
        payload = {
            "translated_goal_en": goal_brief.get("translated_goal_en", normalized_text or goal_text),
            "target_app": goal_brief.get("target_app", ""),
            "target_contact_or_item": goal_brief.get("target_contact_or_item", ""),
            "text_to_enter": goal_brief.get("text_to_enter", ""),
            "user_goal_raw": goal_text,
            "user_goal_normalized": normalized_text,
            "dialogue_context": dialogue_context or {},
            "current_screen": {
                "foreground_package": fg_pkg,
                "ui_framework": getattr(ui_snapshot, "ui_framework", "unknown"),
                "accessibility_quality": u.accessibility_quality if u else "none",
                "visible_text": (u.visible_text_blocks[:18] if u else []),
                "interactive_controls": (u.interactive_labels[:24] if u else []),
                "editable_fields": (u.editable_fields[:8] if u else []),
                "visual_controls": getattr(ui_snapshot, "visual_elements", [])[:12],
            },
            "installed_apps_sample": [
                {"name": a.get("display_name"), "pkg": a.get("package_name")}
                for a in inventory_catalog[:45]
            ],
            "recent_actions": history[-5:],
        }
        resp = self.llm.generate_json(
            system_prompt=_SYSTEM_PLANNER_PROMPT,
            user_prompt=json.dumps(payload, ensure_ascii=False),
            max_output_tokens=300,
            temperature=0.15,
        )
        if not resp.ok or not isinstance(resp.parsed_json, dict):
            return None

        d = resp.parsed_json
        method = str(d.get("execution_method") or "").strip().upper()
        if method not in EXECUTION_METHODS:
            return None

        target = d.get("target_control")
        if target is not None:
            target = str(target).strip() or None
        params = dict(d.get("parameters") or {})
        if d.get("spoken_prompt"):
            params.setdefault("spoken_prompt", str(d["spoken_prompt"]))

        req_risk = str(d.get("risk_level") or "LOW").upper()
        comp_risk = _goal_risk_level(f"{goal_text} {d.get('intended_outcome', '')}", target)
        # Never allow LLM to downgrade a HIGH-risk control/goal
        eff_risk = "HIGH" if ("HIGH" in (req_risk, comp_risk)) else ("MEDIUM" if "MEDIUM" in (req_risk, comp_risk) else "LOW")

        return GoalActionStep(
            action_id=action_id,
            intended_outcome=str(d.get("intended_outcome") or goal_text[:80]),
            required_application=d.get("required_application") or fg_pkg,
            target_control=target,
            parameters=params,
            execution_method=method,
            verification_condition=str(d.get("verification_condition") or "ui_changed"),
            risk_level=eff_risk,
            reason=str(d.get("reason") or "LLM screen-grounded step"),
            llm_used=True,
        )

    def _plan_deterministic(
        self,
        action_id: str,
        goal_text: str,
        normalized_text: str,
        ui_snapshot: Any,
        inventory_catalog: list[dict[str, Any]],
        history: list[dict[str, Any]],
        lang: str,
    ) -> GoalActionStep:
        """Universal rule-based planner grounded strictly in live UI + inventory."""
        low = (normalized_text or goal_text or "").strip().lower()
        raw_low = (goal_text or "").strip().lower()
        fg_pkg = getattr(ui_snapshot, "foreground_package", None)
        u = getattr(ui_snapshot, "understanding", None)
        is_te = lang.startswith("te")

        # Read / describe visible screen goal
        if any(p in low or p in raw_low for p in (
            "read screen", "read this", "what is on screen", "describe screen", "what's on screen",
            "options on screen", "what options", "స్క్రీన్ చదువు", "స్క్రీన్ లో ఏముంది", "ఏముంది చెప్పు",
        )):
            return GoalActionStep(
                action_id=action_id,
                intended_outcome="Read visible screen content aloud",
                required_application=fg_pkg,
                execution_method="UI_READ",
                verification_condition="content_extracted",
                risk_level="LOW",
                reason="User requested reading visible screen content.",
            )

        # Navigation back/home
        if low in {"back", "go back", "previous screen"} or "వెనక్కి" in raw_low:
            return GoalActionStep(
                action_id=action_id,
                intended_outcome="Navigate back one screen",
                required_application=fg_pkg,
                execution_method="ADB_KEYEVENT",
                parameters={"keycode": 4, "description": "go back"},
                verification_condition="ui_changed",
                risk_level="LOW",
            )

        # If goal mentions an installed app NOT yet in foreground and not already launched in step 1 -> launch it first
        app_candidate = match_goal_to_inventory_app(normalized_text or goal_text, inventory_catalog)
        if app_candidate:
            cand_pkg = app_candidate.get("package_name")
            launched_before = any(h.get("execution_method") == "ADB_OPEN_APP" and h.get("ok") for h in history)
            if cand_pkg and cand_pkg != fg_pkg and not launched_before:
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Open {app_candidate['display_name']}",
                    required_application=cand_pkg,
                    target_control=app_candidate["display_name"],
                    execution_method="ADB_OPEN_APP",
                    verification_condition="foreground_changed",
                    risk_level="LOW",
                    reason=f"Target application {app_candidate['display_name']} is in device inventory.",
                )

        # If user wanted ONLY to open/check the app and it is now foreground
        if app_candidate and fg_pkg == app_candidate.get("package_name") and history and history[-1].get("execution_method") == "ADB_OPEN_APP":
            # Check if there is still an in-app subgoal like search/toggle/tap
            has_in_app_verb = any(v in low for v in ("search", "find", "tap", "click", "enable", "disable", "toggle", "read", "scroll", "enter", "type"))
            if not has_in_app_verb:
                summary = u.spoken_summary_te if (u and is_te) else (u.spoken_summary_en if u else f"Opened {app_candidate['display_name']}.")
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome="Goal complete",
                    required_application=fg_pkg,
                    execution_method="COMPLETE",
                    verification_condition="none",
                    parameters={"spoken_prompt": summary},
                )

        # Scroll goals
        scroll_m = re.search(r"\b(?:scroll|swipe)\s+(up|down|left|right)\b", low)
        if scroll_m:
            direction = scroll_m.group(1)
            return GoalActionStep(
                action_id=action_id,
                intended_outcome=f"Scroll {direction}",
                required_application=fg_pkg,
                execution_method="UI_SCROLL",
                parameters={"direction": direction},
                verification_condition="ui_changed",
                risk_level="LOW",
            )

        # Search goal when an editable field is visible on screen
        search_m = re.search(r"(?:search(?:\s+for)?|find)\s+(?P<q>.+)$", low)
        if search_m and u and u.editable_fields:
            q_val = search_m.group("q").strip(" .,?!")
            # Avoid repeating identical text entry if already typed
            if not any(h.get("execution_method") == "UI_ENTER_TEXT" and h.get("ok") for h in history):
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Enter search query '{q_val}'",
                    required_application=fg_pkg,
                    target_control=u.editable_fields[0],
                    execution_method="UI_ENTER_TEXT",
                    parameters={"text": q_val, "submit": True},
                    verification_condition="text_present",
                    risk_level="LOW",
                    reason=f"Editable search field '{u.editable_fields[0]}' is visible.",
                )

        # Explicit tap/toggle match against currently visible accessible controls
        toggle_m = re.search(r"(?:turn\s+(on|off)|enable|disable|toggle)\s+(?P<ctrl>.+)$", low)
        if toggle_m and u and u.interactive_labels:
            ctrl_q = toggle_m.group("ctrl").strip()
            desired = True if (toggle_m.group(1) == "on" or "enable" in low) else (False if (toggle_m.group(1) == "off" or "disable" in low) else None)
            if not any(h.get("execution_method") == "UI_TOGGLE" and h.get("ok") for h in history):
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Toggle '{ctrl_q}'",
                    required_application=fg_pkg,
                    target_control=ctrl_q,
                    execution_method="UI_TOGGLE",
                    parameters={"desired_state": desired},
                    verification_condition="toggle_changed",
                    risk_level=_goal_risk_level(goal_text, ctrl_q),
                )

        tap_m = re.search(r"(?:tap|click|press|select|open)\s+(?:on\s+)?(?P<ctrl>.+)$", low)
        if tap_m:
            ctrl_q = tap_m.group("ctrl").strip()
            # If hierarchy has a clear matching label OR accessibility is poor -> act
            matched_lbl = None
            if u:
                for lbl in u.interactive_labels:
                    if ctrl_q in lbl.lower() or lbl.lower() in ctrl_q:
                        matched_lbl = lbl
                        break
            if matched_lbl:
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Tap '{matched_lbl}'",
                    required_application=fg_pkg,
                    target_control=matched_lbl,
                    execution_method="UI_TAP",
                    verification_condition="ui_changed",
                    risk_level=_goal_risk_level(goal_text, matched_lbl),
                )
            if u and u.visual_fallback_recommended:
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Locate '{ctrl_q}' via visual fallback",
                    required_application=fg_pkg,
                    target_control=ctrl_q,
                    execution_method="UI_VISUAL_TAP",
                    verification_condition="ui_changed",
                    risk_level=_goal_risk_level(goal_text, ctrl_q),
                )
            # Scroll down once to search if scrollable controls exist
            scroll_tries = sum(1 for h in history if h.get("execution_method") == "UI_SCROLL")
            if scroll_tries < 2 and any(getattr(e, "scrollable", False) for e in getattr(ui_snapshot, "elements", [])):
                return GoalActionStep(
                    action_id=action_id,
                    intended_outcome=f"Scroll down to locate '{ctrl_q}'",
                    required_application=fg_pkg,
                    execution_method="UI_SCROLL",
                    parameters={"direction": "down"},
                    verification_condition="ui_changed",
                    risk_level="LOW",
                )

        # If steps already ran and last one succeeded, check completion vs Artemis escalation
        if history and history[-1].get("ok"):
            return GoalActionStep(
                action_id=action_id,
                intended_outcome="Summarize completed UI interaction",
                required_application=fg_pkg,
                execution_method="COMPLETE",
                verification_condition="none",
                parameters={"spoken_prompt": (u.spoken_summary_te if (u and is_te) else (u.spoken_summary_en if u else "Completed."))},
            )

        # Complex multi-step/unfamiliar workflow -> delegate cleanly to Artemis
        if self.llm is not None and not self.llm.is_configured():
            # Offline unit tests without LLM delegate multi-step unknown UI goals to Artemis
            return GoalActionStep(
                action_id=action_id,
                intended_outcome=goal_text[:90],
                required_application=fg_pkg,
                execution_method="ARTEMIS_DELEGATE",
                verification_condition="ui_changed",
                risk_level=_goal_risk_level(goal_text),
                reason="Complex workflow requires Artemis agent execution.",
            )

        return GoalActionStep(
            action_id=action_id,
            intended_outcome="Request clarification for ambiguous on-screen goal",
            required_application=fg_pkg,
            execution_method="ASK_USER",
            verification_condition="none",
            parameters={"spoken_prompt": (
                "ఈ స్క్రీన్ లో ఏం చేయాలో ఒక్కసారి స్పష్టంగా చెప్పగలరా?"
                if is_te
                else "Could you clarify which option or action you'd like me to take on this screen?"
            )},
        )

    @staticmethod
    def _extract_calculator_sequence(goal_text: str, normalized_text: str) -> list[str]:
        """Parse simple arithmetic expressions into keypad button taps ending with '='."""
        op_map = {
            "+": "+",
            "plus": "+",
            "add": "+",
            "added": "+",
            "-": "-",
            "minus": "-",
            "subtract": "-",
            "*": "*",
            "x": "*",
            "into": "*",
            "times": "*",
            "multiply": "*",
            "multiplied": "*",
            "/": "/",
            "÷": "/",
            "divide": "/",
            "divided": "/",
            "by": "/",
            "over": "/",
        }
        pattern = re.compile(
            r"(\d+(?:\.\d+)?)\s*(plus|add(?:ed)?(?:\s+to)?|minus|subtract|times|multipl(?:y|ied)(?:\s+by)?|into|divided(?:\s+by)?|divide(?:\s+by)?|over|by|[+\-*x/÷])\s*(\d+(?:\.\d+)?)",
            re.IGNORECASE,
        )
        for candidate in (normalized_text, goal_text):
            if not candidate:
                continue
            m = pattern.search(candidate)
            if not m:
                continue
            left, raw_op, right = m.group(1), m.group(2).lower().split()[0], m.group(3)
            op = op_map.get(raw_op)
            if op:
                return [*list(left), op, *list(right), "="]
        return []

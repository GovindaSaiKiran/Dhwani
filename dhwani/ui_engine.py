"""Generic, app-agnostic UI observation, element resolution, and interaction primitives."""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import hashlib
from pathlib import Path
import re
import time
from typing import Any
import xml.etree.ElementTree as ET

from dhwani.config import WORKSPACE_DIR
from dhwani.ui_perception import (
    UIStateCache,
    UIUnderstanding,
    classify_control_risk,
    classify_region,
    detect_ui_framework_from_xml,
    interpret_screen,
    visual_ground_target,
)


_SENSITIVE_SCREEN_PATTERNS = (
    r"\benter\s+pin\b",
    r"\benter\s+password\b",
    r"\bbiometric\b",
    r"\bfingerprint\b",
    r"\bface\s+unlock\b",
    r"\bverify\s+you\s+are\s+human\b",
    r"\bcaptcha\b",
    r"\bnot\s+a\s+robot\b",
    r"\benter\s+otp\b",
    r"\bverification\s+code\b",
    r"\bupi\s+pin\b",
)

_SENSITIVE_PKG_HINTS = (
    "keyguard",
    "biometric",
    "applock",
    "authenticator",
    "gpay",
    "nbu.paisa",
    "phonepe",
    "paytm",
)


@dataclass
class UIElement:
    """Normalized UI control extracted from Android Accessibility / UIAutomator XML."""

    index: int
    text: str
    content_desc: str
    resource_id: str
    class_name: str
    package_name: str
    clickable: bool
    long_clickable: bool
    scrollable: bool
    editable: bool
    enabled: bool
    checked: bool
    password: bool
    bounds: tuple[int, int, int, int]
    center: tuple[int, int]
    focused: bool = False
    selected: bool = False
    checkable: bool = False
    hint: str = ""
    depth: int = 0
    parent_index: int | None = None
    region: str = "middle_content"

    @property
    def label(self) -> str:
        if self.text:
            return self.text
        if self.content_desc:
            return self.content_desc
        if self.hint:
            return self.hint
        if self.resource_id and "/" in self.resource_id:
            return self.resource_id.split("/", 1)[1].replace("_", " ")
        return self.resource_id or self.class_name.rsplit(".", 1)[-1]

    @property
    def is_interactive(self) -> bool:
        return self.enabled and (self.clickable or self.long_clickable or self.editable or self.scrollable or self.checkable)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "label": self.label,
            "text": self.text,
            "content_desc": self.content_desc,
            "hint": self.hint,
            "resource_id": self.resource_id,
            "class_name": self.class_name,
            "package_name": self.package_name,
            "clickable": self.clickable,
            "long_clickable": self.long_clickable,
            "scrollable": self.scrollable,
            "editable": self.editable,
            "enabled": self.enabled,
            "checked": self.checked,
            "checkable": self.checkable,
            "focused": self.focused,
            "selected": self.selected,
            "password": self.password,
            "bounds": list(self.bounds),
            "center": list(self.center),
            "depth": self.depth,
            "parent_index": self.parent_index,
            "region": self.region,
            "risk_level": classify_control_risk(self.label),
        }


@dataclass
class UIStateSnapshot:
    """Point-in-time live observation of the current Android UI."""

    device_serial: str
    foreground_package: str | None = None
    foreground_activity: str | None = None
    elements: list[UIElement] = field(default_factory=list)
    hierarchy_hash: str = ""
    hierarchy_available: bool = False
    accessibility_available: bool = False
    sensitive_screen: bool = False
    sensitive_reason: str = ""
    screenshot_path: str | None = None
    local_screenshot_path: str | None = None
    screen_size: tuple[int, int] = (1080, 2400)
    ui_framework: str = "unknown"
    understanding: UIUnderstanding | None = None
    visual_elements: list[dict[str, Any]] = field(default_factory=list)
    captured_at: float = field(default_factory=time.time)
    latency_ms: float = 0.0
    source: str = "uiautomator"
    error: str | None = None

    @property
    def interactive_elements(self) -> list[UIElement]:
        return [e for e in self.elements if e.is_interactive]

    def summary_dict(self) -> dict[str, Any]:
        u = self.understanding
        return {
            "device_serial": self.device_serial,
            "foreground_package": self.foreground_package,
            "foreground_activity": self.foreground_activity,
            "screen_size": list(self.screen_size),
            "ui_framework": self.ui_framework,
            "total_elements": len(self.elements),
            "interactive_count": len(self.interactive_elements),
            "hierarchy_hash": self.hierarchy_hash,
            "hierarchy_available": self.hierarchy_available,
            "accessibility_available": self.accessibility_available,
            "sensitive_screen": self.sensitive_screen,
            "sensitive_reason": self.sensitive_reason,
            "modal_detected": u.modal_detected if u else False,
            "accessibility_quality": u.accessibility_quality if u else ("high" if self.accessibility_available else "none"),
            "visual_fallback_recommended": u.visual_fallback_recommended if u else (not self.hierarchy_available),
            "spoken_summary_te": u.spoken_summary_te if u else "",
            "spoken_summary_en": u.spoken_summary_en if u else "",
            "high_risk_controls": list(u.high_risk_controls) if u else [],
            "screenshot_path": self.screenshot_path,
            "captured_at": round(self.captured_at, 3),
            "latency_ms": round(self.latency_ms, 2),
            "source": self.source,
            "error": self.error,
        }


def parse_uiautomator_xml(
    xml_text: str,
    screen_size: tuple[int, int] = (1080, 2400),
) -> tuple[list[UIElement], str]:
    """Parse Android UIAutomator hierarchy XML (Native, Compose, WebView, Flutter) into UIElement objects."""
    start_idx = xml_text.find("<hierarchy")
    clean_xml = xml_text[start_idx:] if start_idx >= 0 else xml_text
    root = ET.fromstring(clean_xml)
    elements: list[UIElement] = []
    sig_parts: list[str] = []
    sw, sh = screen_size

    def _walk(node: ET.Element, depth: int, parent_el_idx: int | None) -> None:
        cur_parent = parent_el_idx
        if node.tag == "node":
            bounds_str = node.attrib.get("bounds", "")
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds_str)
            if m:
                x1, y1, x2, y2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                if x2 > x1 and y2 > y1:
                    txt = (node.attrib.get("text") or "").strip()
                    desc = (node.attrib.get("content-desc") or "").strip()
                    hint = (node.attrib.get("hint") or "").strip()
                    rid = (node.attrib.get("resource-id") or "").strip()
                    cls = (node.attrib.get("class") or "").strip()
                    pkg = (node.attrib.get("package") or "").strip()

                    clickable = node.attrib.get("clickable", "false").lower() == "true"
                    long_clickable = node.attrib.get("long-clickable", "false").lower() == "true"
                    scrollable = node.attrib.get("scrollable", "false").lower() == "true"
                    enabled = node.attrib.get("enabled", "true").lower() == "true"
                    checked = node.attrib.get("checked", "false").lower() == "true"
                    checkable = node.attrib.get("checkable", "false").lower() == "true"
                    focused = node.attrib.get("focused", "false").lower() == "true"
                    selected = node.attrib.get("selected", "false").lower() == "true"
                    password = node.attrib.get("password", "false").lower() == "true"

                    cls_low = cls.lower()
                    rid_low = rid.lower()
                    editable = (
                        ("edittext" in cls_low)
                        or ("autocompletetextview" in cls_low)
                        or bool(hint)
                        or (("input" in rid_low or "search_src" in rid_low) and (clickable or focused))
                    )

                    if txt or desc or hint or clickable or long_clickable or scrollable or editable or checkable or password or selected:
                        idx = len(elements)
                        elements.append(
                            UIElement(
                                index=idx,
                                text=txt,
                                content_desc=desc,
                                resource_id=rid,
                                class_name=cls,
                                package_name=pkg,
                                clickable=clickable,
                                long_clickable=long_clickable,
                                scrollable=scrollable,
                                editable=editable,
                                enabled=enabled,
                                checked=checked,
                                password=password,
                                bounds=(x1, y1, x2, y2),
                                center=((x1 + x2) // 2, (y1 + y2) // 2),
                                focused=focused,
                                selected=selected,
                                checkable=checkable,
                                hint=hint,
                                depth=depth,
                                parent_index=parent_el_idx,
                                region=classify_region((x1, y1, x2, y2), sw, sh),
                            )
                        )
                        sig_parts.append(f"{pkg}:{cls}:{txt}:{desc}:{rid}:{bounds_str}:{checked}:{selected}:{focused}")
                        cur_parent = idx

        for child in node:
            _walk(child, depth + 1, cur_parent)

    _walk(root, 0, None)
    h = hashlib.sha1("\n".join(sig_parts).encode("utf-8", errors="ignore")).hexdigest()[:16]
    return elements, h


def _detect_sensitive_ui(elements: list[UIElement], fg_pkg: str | None) -> tuple[bool, str]:
    """Detect password/OTP/biometric/CAPTCHA/security gates so Dhwani never bypasses protections."""
    if any(e.password for e in elements):
        return True, "Password/PIN input field is active on screen."
    combined_labels = " | ".join(
        f"{e.text} {e.content_desc}".strip().lower() for e in elements if (e.text or e.content_desc)
    )
    for pat in _SENSITIVE_SCREEN_PATTERNS:
        if re.search(pat, combined_labels, re.IGNORECASE):
            return True, f"Sensitive authentication/verification prompt detected ({pat.strip(r'\\b')})."
    if fg_pkg:
        low_pkg = fg_pkg.lower()
        for tok in _SENSITIVE_PKG_HINTS:
            if tok in low_pkg:
                return True, f"Security/financial app interface active ({fg_pkg})."
    return False, ""


class GenericUIEngine:
    """Reusable UIAutomator + ADB + Multimodal Visual interaction engine supporting arbitrary Android apps."""

    def __init__(self, adb_service: Any, llm_client: Any = None, cache_ttl_s: float = 2.0):
        self.adb = adb_service
        self.llm = llm_client
        self.state_cache = UIStateCache(ttl_s=cache_ttl_s)
        self._screen_sizes: dict[str, tuple[int, int]] = {}

    def get_screen_size(self, serial: str) -> tuple[int, int]:
        """Inspect live device physical/override display dimensions via `wm size`."""
        if serial in self._screen_sizes:
            return self._screen_sizes[serial]
        res = self.adb.run(["shell", "wm", "size"], serial=serial, timeout=4.0)
        if res.ok and res.stdout:
            matches = re.findall(r"(\d+)\s*x\s*(\d+)", res.stdout)
            if matches:
                w, h = int(matches[-1][0]), int(matches[-1][1])
                if w >= 240 and h >= 320:
                    self._screen_sizes[serial] = (w, h)
                    return (w, h)
        return (1080, 2400)

    def invalidate_observation(self, serial: str, reason: str = "action_executed") -> None:
        self.state_cache.invalidate(serial, reason=reason)

    def capture_screenshot(self, serial: str, remote_path: str = "/sdcard/dhwani_ui_shot.png") -> str | None:
        res = self.adb.run(["shell", "screencap", "-p", remote_path], serial=serial, timeout=8.0)
        if not res.ok:
            return None
        return remote_path

    def capture_and_pull_screenshot(self, serial: str) -> tuple[str | None, bytes | None]:
        """Capture current screenshot cleanly to ephemeral workspace path & return PNG bytes."""
        remote_path = "/sdcard/dhwani_ui_shot.png"
        remote_ok = self.capture_screenshot(serial, remote_path=remote_path)
        if not remote_ok:
            return None, None
        local_dir = WORKSPACE_DIR / ".tmp_shots"
        try:
            local_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return remote_ok, None
        safe_serial = re.sub(r"[^A-Za-z0-9_.-]", "_", serial or "dev")
        local_path = local_dir / f"shot_{safe_serial}.png"
        pull_res = self.adb.run(["pull", remote_ok, str(local_path)], serial=serial, timeout=8.0)
        if not pull_res.ok or not local_path.exists():
            return remote_ok, None
        try:
            data = local_path.read_bytes()
            return str(local_path), data
        except OSError:
            return remote_ok, None
        finally:
            try:
                local_path.unlink(missing_ok=True)
            except OSError:
                pass

    def observe_ui(
        self,
        serial: str,
        capture_screenshot: bool = False,
        force_refresh: bool = False,
        use_cache: bool = True,
    ) -> UIStateSnapshot:
        """Capture fresh live UI hierarchy, framework metadata, visual fallback, and spoken summary."""
        if use_cache and not force_refresh and not capture_screenshot:
            cached = self.state_cache.get_fresh(serial)
            if cached is not None:
                return cached

        t0 = time.perf_counter()
        screen_size = self.get_screen_size(serial)
        fg_pkg, fg_act = self.adb.get_foreground_package(serial)

        dump_path = "/sdcard/dhwani_ui_dump.xml"
        dump_res = self.adb.run(["shell", f"uiautomator dump {dump_path} && cat {dump_path}"], serial=serial, timeout=9.0)
        xml_text = dump_res.stdout if (dump_res.ok and "<hierarchy" in dump_res.stdout) else ""
        if not xml_text:
            d1 = self.adb.run(["shell", "uiautomator", "dump", dump_path], serial=serial, timeout=8.0)
            if d1.ok:
                c1 = self.adb.run(["shell", "cat", dump_path], serial=serial, timeout=5.0)
                if c1.ok and "<hierarchy" in c1.stdout:
                    xml_text = c1.stdout

        elements: list[UIElement] = []
        h_hash = ""
        hier_ok = False
        acc_ok = False
        ui_fw = "unknown"
        err_msg = None if xml_text else (dump_res.message or "UI hierarchy unavailable on current screen.")

        if xml_text:
            ui_fw = detect_ui_framework_from_xml(xml_text)
            try:
                elements, h_hash = parse_uiautomator_xml(xml_text, screen_size=screen_size)
                hier_ok = True
                acc_ok = any(bool(e.text or e.content_desc or e.hint) for e in elements)
            except ET.ParseError as exc:
                err_msg = f"Failed to parse UI XML: {exc}"

        if not fg_pkg and elements:
            fg_pkg = elements[0].package_name or None

        sens, sens_reason = _detect_sensitive_ui(elements, fg_pkg)
        understanding = interpret_screen(
            elements=elements,
            fg_pkg=fg_pkg,
            ui_framework=ui_fw,
            hierarchy_available=hier_ok,
            accessibility_available=acc_ok,
            sensitive_screen=sens,
            sensitive_reason=sens_reason,
            screen_size=screen_size,
        )

        shot_path = None
        local_shot_path = None
        visual_elements: list[dict[str, Any]] = []
        should_shoot = capture_screenshot or not hier_ok or understanding.visual_fallback_recommended
        if should_shoot:
            if capture_screenshot and not (self.llm and self.llm.is_configured()):
                shot_path = self.capture_screenshot(serial)
            elif self.llm and self.llm.is_configured() and not sens:
                local_shot, img_bytes = self.capture_and_pull_screenshot(serial)
                if local_shot and img_bytes:
                    local_shot_path = local_shot
                    shot_path = "/sdcard/dhwani_ui_shot.png"
                    vg = visual_ground_target(self.llm, img_bytes, target_query="", screen_size=screen_size)
                    if vg.get("ok"):
                        if vg.get("sensitive_gate"):
                            sens = True
                            sens_reason = vg.get("sensitive_reason") or "Visual security prompt detected"
                            understanding.spoken_summary_te = f"భద్రతా స్క్రీన్ ({sens_reason}) కనిపిస్తోంది. దయచేసి మీరే పూర్తి చేయండి."
                        if vg.get("screen_summary_te"):
                            understanding.spoken_summary_te = vg["screen_summary_te"]
                        if vg.get("screen_summary_en"):
                            understanding.spoken_summary_en = vg["screen_summary_en"]
                        visual_elements = list(vg.get("visible_controls") or [])
                else:
                    shot_path = self.capture_screenshot(serial)
            else:
                shot_path = self.capture_screenshot(serial)

        snap = UIStateSnapshot(
            device_serial=serial,
            foreground_package=fg_pkg,
            foreground_activity=fg_act,
            elements=elements,
            hierarchy_hash=h_hash,
            hierarchy_available=hier_ok,
            accessibility_available=acc_ok,
            sensitive_screen=sens,
            sensitive_reason=sens_reason,
            screenshot_path=shot_path,
            local_screenshot_path=local_shot_path,
            screen_size=screen_size,
            ui_framework=ui_fw,
            understanding=understanding,
            visual_elements=visual_elements,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            source="uiautomator+visual" if visual_elements else ("uiautomator" if hier_ok else ("screenshot_only" if shot_path else "unavailable")),
            error=err_msg,
        )
        self.state_cache.put(serial, snap)
        return snap

    @staticmethod
    def find_elements(
        snapshot: UIStateSnapshot,
        query: str = "",
        role: str | None = None,
        only_interactive: bool = False,
    ) -> list[tuple[float, UIElement]]:
        """Score visible UI elements against text, accessibility label, resource-id, or role."""
        q = (query or "").strip().lower()
        scored: list[tuple[float, UIElement]] = []

        for el in snapshot.elements:
            if only_interactive and not el.is_interactive:
                continue
            if role == "editable" and not el.editable:
                continue
            if role == "scrollable" and not el.scrollable:
                continue
            if role == "clickable" and not (el.clickable or el.long_clickable):
                continue

            if not q:
                if role:
                    scored.append((1.0 if el.enabled else 0.5, el))
                continue

            candidates = [el.text.lower(), el.content_desc.lower(), el.label.lower()]
            rid_short = el.resource_id.split("/", 1)[-1].replace("_", " ").lower() if el.resource_id else ""
            if rid_short:
                candidates.append(rid_short)

            best = 0.0
            for c in candidates:
                if not c:
                    continue
                if c == q:
                    best = max(best, 1.0)
                elif q in c:
                    best = max(best, 0.88 + 0.08 * (len(q) / max(1, len(c))))
                elif len(q) >= 3 and len(c) >= 3:
                    sim = difflib.SequenceMatcher(None, q, c).ratio()
                    if sim >= 0.85:
                        best = max(best, sim * 0.85)
            if best > 0.0:
                # Slight boost for clickable interactive elements
                if el.clickable or el.editable:
                    best = min(1.0, best + 0.03)
                scored.append((round(best, 3), el))

        scored.sort(key=lambda item: (item[0], 1 if item[1].is_interactive else 0), reverse=True)
        return scored

    def infer_available_operations(self, snapshot: UIStateSnapshot) -> dict[str, Any]:
        """Determine genuinely available operations from the observed live UI state."""
        editables = [e.label for e in snapshot.elements if e.editable and e.enabled]
        clickables = [e.label for e in snapshot.elements if e.clickable and e.enabled and e.label][:25]
        scrollables = sum(1 for e in snapshot.elements if e.scrollable and e.enabled)
        return {
            "foreground_package": snapshot.foreground_package,
            "hierarchy_available": snapshot.hierarchy_available,
            "accessibility_available": snapshot.accessibility_available,
            "sensitive_screen": snapshot.sensitive_screen,
            "sensitive_reason": snapshot.sensitive_reason,
            "can_tap_controls": len(clickables) > 0,
            "can_enter_text": len(editables) > 0,
            "can_scroll": scrollables > 0,
            "editable_fields": editables[:10],
            "visible_actions": clickables,
        }

    def wait_for_ui_change(
        self,
        serial: str,
        previous_hash: str,
        previous_pkg: str | None = None,
        timeout_s: float = 2.5,
        poll_interval_s: float = 0.45,
    ) -> tuple[bool, UIStateSnapshot]:
        """Poll briefly until the UI hierarchy or foreground app visibly changes."""
        deadline = time.monotonic() + max(0.3, timeout_s)
        last_snap = self.observe_ui(serial)
        while time.monotonic() < deadline:
            if (last_snap.hierarchy_available and last_snap.hierarchy_hash != previous_hash) or (
                previous_pkg and last_snap.foreground_package and last_snap.foreground_package != previous_pkg
            ):
                return True, last_snap
            time.sleep(poll_interval_s)
            last_snap = self.observe_ui(serial)
        changed = (last_snap.hierarchy_hash != previous_hash) or (
            bool(previous_pkg) and last_snap.foreground_package != previous_pkg
        )
        return changed, last_snap

    def tap_element(
        self,
        serial: str,
        query: str,
        snapshot: UIStateSnapshot | None = None,
        verify: bool = True,
        allow_high_risk: bool = False,
    ) -> dict[str, Any]:
        """Locate an accessible UI element dynamically and tap its live coordinates."""
        snap = snapshot or self.observe_ui(serial)
        if not snap.hierarchy_available:
            return {
                "ok": False,
                "needs_visual_fallback": True,
                "snapshot": snap.summary_dict(),
                "message": snap.error or "UI hierarchy is not exposed by this app; visual grounding required.",
            }
        if snap.sensitive_screen:
            return {
                "ok": False,
                "blocked_by_security": True,
                "snapshot": snap.summary_dict(),
                "message": f"User intervention required: {snap.sensitive_reason}",
            }

        matches = self.find_elements(snap, query=query, only_interactive=False)
        if not matches:
            return {
                "ok": False,
                "needs_visual_fallback": True,
                "snapshot": snap.summary_dict(),
                "message": f"No visible element matching '{query}' in current {snap.foreground_package or 'screen'} UI.",
            }

        top_score, top_el = matches[0]
        tied = [el for sc, el in matches[1:] if (top_score - sc) <= 0.03 and el.is_interactive]
        if tied and top_score < 0.99:
            options = [top_el.label] + [t.label for t in tied[:3]]
            return {
                "ok": False,
                "ambiguous": True,
                "candidates": [el.to_dict() for _, el in matches[:4]],
                "message": f"Multiple controls match '{query}': {', '.join(options)}. Please clarify which one to tap.",
            }

        if not allow_high_risk and classify_control_risk(top_el.label) == "HIGH":
            return {
                "ok": False,
                "requires_confirmation": True,
                "element": top_el.to_dict(),
                "message": f"Control '{top_el.label}' performs a consequential action. Please confirm before tapping.",
            }

        cx, cy = top_el.center
        res = self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
        self.invalidate_observation(serial, reason="tap")
        if not res.ok:
            return {"ok": False, "message": f"Tap failed on '{top_el.label}': {res.message}"}

        if not verify:
            return {"ok": True, "element": top_el.to_dict(), "message": f"Tapped '{top_el.label}'."}

        changed, post = self.wait_for_ui_change(serial, snap.hierarchy_hash, snap.foreground_package, timeout_s=1.2, poll_interval_s=0.35)
        return {
            "ok": True,
            "verified_ui_change": changed,
            "element": top_el.to_dict(),
            "post_snapshot": post.summary_dict(),
            "message": f"Tapped '{top_el.label}' at ({cx}, {cy})" + (" and verified screen update." if changed else " (screen hash unchanged)."),
        }

    def tap_visual_fallback(
        self,
        serial: str,
        target_query: str,
        min_confidence: float = 0.65,
        verify: bool = True,
    ) -> dict[str, Any]:
        """Ground and tap an inaccessible control via live screenshot multimodal perception."""
        pre = self.observe_ui(serial, force_refresh=True, use_cache=False)
        if pre.sensitive_screen:
            return {"ok": False, "blocked_by_security": True, "message": f"User intervention required: {pre.sensitive_reason}"}

        screen_size = pre.screen_size or self.get_screen_size(serial)
        _, img_bytes = self.capture_and_pull_screenshot(serial)
        if not img_bytes:
            return {"ok": False, "needs_user_help": True, "message": "Could not capture live screenshot for visual fallback."}

        vg = visual_ground_target(self.llm, img_bytes, target_query=target_query, screen_size=screen_size)
        if not vg.get("ok"):
            return {"ok": False, "needs_user_help": True, "message": vg.get("message", "Visual perception failed.")}
        if vg.get("sensitive_gate"):
            return {"ok": False, "blocked_by_security": True, "message": vg.get("sensitive_reason") or "Sensitive authentication prompt visible."}
        if not vg.get("target_found") or float(vg.get("confidence", 0.0)) < min_confidence:
            return {
                "ok": False,
                "needs_user_help": True,
                "visual_grounding": vg,
                "message": f"Visual perception could not reliably locate '{target_query}' (conf={vg.get('confidence', 0):.2f}).",
            }
        if str(vg.get("risk_level", "LOW")).upper() == "HIGH":
            return {
                "ok": False,
                "requires_confirmation": True,
                "visual_grounding": vg,
                "message": f"Visual control '{vg.get('target_label', target_query)}' appears consequential; confirmation required before tapping.",
            }

        px, py = vg["pixel_coords"]
        res = self.adb.run(["shell", "input", "tap", str(px), str(py)], serial=serial)
        self.invalidate_observation(serial, reason="visual_tap")
        if not res.ok:
            return {"ok": False, "message": f"Visual tap failed: {res.message}"}

        if not verify:
            return {"ok": True, "visual_grounded": True, "coords": [px, py], "message": f"Visually tapped '{vg.get('target_label')}' at ({px}, {py})."}

        changed, post = self.wait_for_ui_change(serial, pre.hierarchy_hash, pre.foreground_package, timeout_s=1.4, poll_interval_s=0.4)
        return {
            "ok": True,
            "visual_grounded": True,
            "verified_ui_change": changed,
            "coords": [px, py],
            "post_snapshot": post.summary_dict(),
            "message": f"Visually tapped '{vg.get('target_label')}' at ({px}, {py}).",
        }

    def read_visible_content(self, serial: str, query: str = "", lang: str = "te-IN", snapshot: UIStateSnapshot | None = None) -> dict[str, Any]:
        """Extract readable visible content and generate accessible spoken summary for any screen."""
        snap = snapshot or self.observe_ui(serial, use_cache=False)
        u = snap.understanding
        texts = u.visible_text_blocks if u else [e.label for e in snap.elements if e.label][:20]
        if query:
            qlow = query.strip().lower()
            matched = [t for t in texts if qlow in t.lower()]
        else:
            matched = texts
        spoken = u.spoken_summary_te if (u and (lang or "").startswith("te")) else (u.spoken_summary_en if u else ", ".join(matched[:6]))
        return {
            "ok": True,
            "foreground_package": snap.foreground_package,
            "ui_framework": snap.ui_framework,
            "visible_texts": matched[:20],
            "interactive_options": (u.interactive_labels[:12] if u else []),
            "spoken_summary": spoken,
            "message": spoken or (", ".join(matched[:5]) if matched else "No readable text found on current screen."),
            "snapshot": snap.summary_dict(),
        }

    def toggle_control(self, serial: str, query: str, desired_state: bool | None = None, snapshot: UIStateSnapshot | None = None) -> dict[str, Any]:
        """Toggle a switch/checkbox generically and verify its checked state when exposed."""
        snap = snapshot or self.observe_ui(serial)
        if snap.sensitive_screen:
            return {"ok": False, "blocked_by_security": True, "message": snap.sensitive_reason}
        matches = self.find_elements(snap, query=query, only_interactive=False)
        if not matches:
            return {"ok": False, "needs_visual_fallback": True, "message": f"Toggle control '{query}' not found."}
        el = matches[0][1]
        if desired_state is not None and el.checkable and el.checked == desired_state:
            return {"ok": True, "verified_state_match": True, "element": el.to_dict(), "message": f"'{el.label}' is already {'enabled' if desired_state else 'disabled'}."}
        cx, cy = el.center
        res = self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
        self.invalidate_observation(serial, reason="toggle")
        if not res.ok:
            return {"ok": False, "message": f"Failed to toggle '{el.label}': {res.message}"}
        post = self.observe_ui(serial, force_refresh=True, use_cache=False)
        changed = post.hierarchy_hash != snap.hierarchy_hash
        return {
            "ok": True,
            "verified_ui_change": changed,
            "element": el.to_dict(),
            "post_snapshot": post.summary_dict(),
            "message": f"Toggled '{el.label}'" + (" and verified state update." if changed else "."),
        }

    def select_option(self, serial: str, option_query: str, snapshot: UIStateSnapshot | None = None) -> dict[str, Any]:
        """Select a visible menu item, tab, list option, or dialog button dynamically."""
        return self.tap_element(serial, query=option_query, snapshot=snapshot, verify=True)

    def long_press_element(
        self,
        serial: str,
        query: str,
        duration_ms: int = 650,
        snapshot: UIStateSnapshot | None = None,
    ) -> dict[str, Any]:
        snap = snapshot or self.observe_ui(serial)
        if not snap.hierarchy_available:
            return {"ok": False, "needs_visual_fallback": True, "message": snap.error or "UI hierarchy unavailable."}
        matches = self.find_elements(snap, query=query)
        if not matches:
            return {"ok": False, "needs_visual_fallback": True, "message": f"No visible element matching '{query}'."}
        el = matches[0][1]
        cx, cy = el.center
        res = self.adb.run(
            ["shell", "input", "swipe", str(cx), str(cy), str(cx), str(cy), str(max(450, duration_ms))],
            serial=serial,
        )
        self.invalidate_observation(serial, reason="long_press")
        if not res.ok:
            return {"ok": False, "message": f"Long-press failed on '{el.label}': {res.message}"}
        post = self.observe_ui(serial, force_refresh=True, use_cache=False)
        changed = post.hierarchy_hash != snap.hierarchy_hash
        return {
            "ok": True,
            "verified_ui_change": changed,
            "element": el.to_dict(),
            "message": f"Long-pressed '{el.label}' ({duration_ms}ms).",
        }

    def clear_text_field(
        self,
        serial: str,
        query: str = "",
        snapshot: UIStateSnapshot | None = None,
    ) -> dict[str, Any]:
        snap = snapshot or self.observe_ui(serial)
        if snap.sensitive_screen:
            return {"ok": False, "blocked_by_security": True, "message": snap.sensitive_reason}
        matches = self.find_elements(snap, query=query, role="editable")
        if not matches:
            return {"ok": False, "message": "No visible editable text field found to clear."}
        el = matches[0][1]
        cx, cy = el.center
        self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
        self.adb.run(["shell", "input", "keyevent", "123"], serial=serial)
        del_count = max(1, min(len(el.text) + 4, 60)) if el.text else 20
        self.adb.run(["shell", "input", "keyevent"] + ["67"] * del_count, serial=serial)
        self.invalidate_observation(serial, reason="clear_text")
        return {"ok": True, "element": el.to_dict(), "message": f"Cleared text field '{el.label}'."}

    def enter_text(
        self,
        serial: str,
        text_value: str,
        field_query: str = "",
        clear_first: bool = True,
        snapshot: UIStateSnapshot | None = None,
    ) -> dict[str, Any]:
        snap = snapshot or self.observe_ui(serial)
        if snap.sensitive_screen:
            return {"ok": False, "blocked_by_security": True, "message": snap.sensitive_reason}
        if not snap.hierarchy_available:
            return {"ok": False, "needs_visual_fallback": True, "message": snap.error or "UI hierarchy unavailable."}

        matches = self.find_elements(snap, query=field_query, role="editable")
        if not matches and field_query:
            matches = self.find_elements(snap, query=field_query, only_interactive=True)
        if not matches:
            return {"ok": False, "needs_visual_fallback": True, "message": "No editable input field located on screen."}

        el = matches[0][1]
        if el.password:
            return {"ok": False, "blocked_by_security": True, "message": "Password field detected; manual user entry required."}

        cx, cy = el.center
        self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
        if clear_first and el.text:
            self.clear_text_field(serial, query=field_query, snapshot=snap)

        type_res = self.adb.type_text(text_value, serial)
        self.invalidate_observation(serial, reason="enter_text")
        if not type_res.get("ok"):
            return type_res

        post = self.observe_ui(serial, force_refresh=True, use_cache=False)
        changed = (post.hierarchy_hash != snap.hierarchy_hash) or any(
            text_value.lower() in (e.text or "").lower() for e in post.elements
        )
        return {
            "ok": True,
            "verified_ui_change": changed,
            "element": el.to_dict(),
            "post_snapshot": post.summary_dict(),
            "message": f"Entered text into '{el.label}'.",
        }

    def scroll(self, serial: str, direction: str = "down", snapshot: UIStateSnapshot | None = None) -> dict[str, Any]:
        snap = snapshot or self.observe_ui(serial)
        w, h = snap.screen_size if (snap and snap.screen_size) else self.get_screen_size(serial)
        dir_low = (direction or "down").strip().lower()
        coords = {
            "down": (str(int(w * 0.50)), str(int(h * 0.72)), str(int(w * 0.50)), str(int(h * 0.25))),
            "up": (str(int(w * 0.50)), str(int(h * 0.25)), str(int(w * 0.50)), str(int(h * 0.72))),
            "left": (str(int(w * 0.82)), str(int(h * 0.50)), str(int(w * 0.16)), str(int(h * 0.50))),
            "right": (str(int(w * 0.16)), str(int(h * 0.50)), str(int(w * 0.82)), str(int(h * 0.50))),
        }.get(dir_low, (str(int(w * 0.50)), str(int(h * 0.72)), str(int(w * 0.50)), str(int(h * 0.25))))

        res = self.adb.run(["shell", "input", "swipe", *coords, "320"], serial=serial)
        self.invalidate_observation(serial, reason="scroll")
        if not res.ok:
            return {"ok": False, "message": f"Scroll {dir_low} failed: {res.message}"}
        post = self.observe_ui(serial, force_refresh=True, use_cache=False) if snap.hierarchy_available else None
        changed = bool(post and post.hierarchy_hash != snap.hierarchy_hash)
        return {
            "ok": True,
            "verified_ui_change": changed,
            "post_snapshot": post.summary_dict() if post else None,
            "message": f"Scrolled {dir_low}" + (" (new UI content loaded)." if changed else "."),
        }

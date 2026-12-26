"""Universal Android UI Perception Engine (Accessibility Tree + Framework Classifier + Visual Grounding)."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import threading
import time
from typing import Any
import xml.etree.ElementTree as ET


# Android UI Framework identifiers detected cleanly from hierarchy structure
UI_FRAMEWORKS = {
    "native_android",
    "jetpack_compose",
    "webview",
    "react_native",
    "flutter",
    "custom_drawn",
    "hybrid",
    "unknown",
}

_MODAL_HINTS = (
    "permission", "allow", "while using the app", "only this time",
    "don't allow", "deny", "accept", "agree", "got it", "dismiss",
    "skip", "not now", "later", "cancel", "update available",
)

_HIGH_RISK_CONTROL_HINTS = (
    r"\bpay\b", r"\bpay\s+now\b", r"\bproceed\s+to\s+pay\b", r"\bcheckout\b",
    r"\bplace\s+order\b", r"\bbuy\s+now\b", r"\bconfirm\s+booking\b",
    r"\btransfer\b", r"\bsend\s+money\b", r"\bdelete\b", r"\bremove\s+account\b",
    r"\buninstall\b", r"\bfactory\s+reset\b", r"\bsend\b", r"\bsubmit\b",
)


@dataclass
class UIUnderstanding:
    """Semantic interpretation of an unfamiliar Android screen."""

    ui_framework: str = "unknown"
    screen_regions: dict[str, list[str]] = field(default_factory=dict)
    visible_text_blocks: list[str] = field(default_factory=list)
    interactive_labels: list[str] = field(default_factory=list)
    editable_fields: list[str] = field(default_factory=list)
    navigation_controls: list[str] = field(default_factory=list)
    high_risk_controls: list[str] = field(default_factory=list)
    modal_detected: bool = False
    modal_dismiss_options: list[str] = field(default_factory=list)
    accessibility_quality: str = "high"  # high | partial | poor | none
    visual_fallback_recommended: bool = False
    confidence: float = 0.9
    spoken_summary_te: str = ""
    spoken_summary_en: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ui_framework": self.ui_framework,
            "screen_regions": dict(self.screen_regions),
            "visible_text_blocks": list(self.visible_text_blocks),
            "interactive_labels": list(self.interactive_labels),
            "editable_fields": list(self.editable_fields),
            "navigation_controls": list(self.navigation_controls),
            "high_risk_controls": list(self.high_risk_controls),
            "modal_detected": self.modal_detected,
            "modal_dismiss_options": list(self.modal_dismiss_options),
            "accessibility_quality": self.accessibility_quality,
            "visual_fallback_recommended": self.visual_fallback_recommended,
            "confidence": round(self.confidence, 3),
            "spoken_summary_te": self.spoken_summary_te,
            "spoken_summary_en": self.spoken_summary_en,
        }


def classify_control_risk(label_text: str) -> str:
    """Classify a UI control's consequential risk dynamically from its visible/semantic label."""
    low = (label_text or "").strip().lower()
    if not low:
        return "LOW"
    for pat in _HIGH_RISK_CONTROL_HINTS:
        if re.search(pat, low, re.IGNORECASE):
            return "HIGH"
    if any(w in low for w in ("download", "install", "save", "share", "post", "upload", "toggle", "disable")):
        return "MEDIUM"
    return "LOW"


def classify_region(bounds: tuple[int, int, int, int], screen_w: int, screen_h: int) -> str:
    """Determine normalized vertical/structural region of a UI element."""
    x1, y1, x2, y2 = bounds
    cy = (y1 + y2) / 2.0
    w = max(1, screen_w)
    h = max(1, screen_h)
    width_ratio = (x2 - x1) / w
    height_ratio = (y2 - y1) / h
    # Centered card / popup check
    if 0.20 * h <= cy <= 0.80 * h and 0.55 <= width_ratio <= 0.94 and 0.18 <= height_ratio <= 0.55:
        if x1 > 0.04 * w and x2 < 0.96 * w:
            return "center_card_or_dialog"
    if cy < 0.14 * h:
        return "top_bar"
    if cy > 0.86 * h:
        return "bottom_bar"
    return "middle_content"


def detect_ui_framework_from_xml(xml_text: str) -> str:
    """Classify Native Android, Jetpack Compose, WebView, React Native, Flutter, Custom, or Hybrid."""
    if not xml_text or "<hierarchy" not in xml_text:
        return "unknown"
    try:
        start_idx = xml_text.find("<hierarchy")
        root = ET.fromstring(xml_text[start_idx:])
    except ET.ParseError:
        return "unknown"

    classes: list[str] = []
    rids: list[str] = []
    labeled_count = 0
    total_nodes = 0
    generic_view_count = 0

    for node in root.iter("node"):
        total_nodes += 1
        cls = (node.attrib.get("class") or "").strip()
        rid = (node.attrib.get("resource-id") or "").strip()
        txt = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        if cls:
            classes.append(cls)
        if rid:
            rids.append(rid)
        if txt or desc:
            labeled_count += 1
        if cls in {"android.view.View", "android.view.ViewGroup"}:
            generic_view_count += 1

    joined_cls = " ".join(classes).lower()
    joined_rid = " ".join(rids).lower()

    has_flutter = ("io.flutter" in joined_cls) or ("flutter" in joined_rid)
    has_rn = ("com.facebook.react" in joined_cls) or ("reactrootview" in joined_cls)
    has_web = ("android.webkit.webview" in joined_cls) or ("webview" in joined_rid)
    has_compose = ("androidx.compose" in joined_cls) or ("compose" in joined_rid) or (
        generic_view_count > 6 and "android.widget." not in joined_cls
    )
    has_custom = any(t in joined_cls for t in ("surfaceview", "textureview", "glsurfaceview"))
    has_native = "android.widget." in joined_cls

    detected = []
    if has_flutter:
        detected.append("flutter")
    if has_rn:
        detected.append("react_native")
    if has_web:
        detected.append("webview")
    if has_compose:
        detected.append("jetpack_compose")
    if has_custom:
        detected.append("custom_drawn")

    if len(detected) >= 2 or (len(detected) == 1 and has_native and detected[0] in {"webview", "flutter", "custom_drawn"}):
        return "hybrid"
    if detected:
        return detected[0]
    if total_nodes > 0 and labeled_count == 0 and generic_view_count <= 3:
        return "custom_drawn"
    return "native_android" if has_native or total_nodes > 0 else "unknown"


def interpret_screen(
    elements: list[Any],
    fg_pkg: str | None,
    ui_framework: str,
    hierarchy_available: bool,
    accessibility_available: bool,
    sensitive_screen: bool,
    sensitive_reason: str,
    screen_size: tuple[int, int] = (1080, 2400),
) -> UIUnderstanding:
    """Build a structured, accessible understanding of any unfamiliar screen."""
    w, h = screen_size
    regions: dict[str, list[str]] = {"top_bar": [], "middle_content": [], "bottom_bar": [], "center_card_or_dialog": []}
    visible_texts: list[str] = []
    interactive_labels: list[str] = []
    editables: list[str] = []
    nav_controls: list[str] = []
    risky_controls: list[str] = []
    dismiss_opts: list[str] = []
    modal = False

    for el in elements:
        lbl = getattr(el, "label", "") or ""
        txt = getattr(el, "text", "") or ""
        desc = getattr(el, "content_desc", "") or ""
        bounds = getattr(el, "bounds", (0, 0, 0, 0))
        reg = getattr(el, "region", "") or classify_region(bounds, w, h)

        human_txt = txt or desc
        if human_txt and human_txt not in visible_texts and len(visible_texts) < 25:
            visible_texts.append(human_txt)

        if lbl:
            if len(regions.get(reg, [])) < 8 and lbl not in regions.get(reg, []):
                regions.setdefault(reg, []).append(lbl)
            low = lbl.lower()
            if any(mh in low for mh in _MODAL_HINTS) and getattr(el, "clickable", False):
                modal = True
                if lbl not in dismiss_opts:
                    dismiss_opts.append(lbl)
            if getattr(el, "editable", False) and lbl not in editables:
                editables.append(lbl)
            if getattr(el, "is_interactive", False):
                if lbl not in interactive_labels and len(interactive_labels) < 30:
                    interactive_labels.append(lbl)
                if reg == "bottom_bar" or any(nw in low for nw in ("back", "home", "menu", "search", "settings", "profile")):
                    if lbl not in nav_controls:
                        nav_controls.append(lbl)
                if classify_control_risk(lbl) == "HIGH" and lbl not in risky_controls:
                    risky_controls.append(lbl)

    if not hierarchy_available:
        acc_quality = "none"
        vis_needed = True
        conf = 0.15
    elif not accessibility_available or (len(interactive_labels) <= 1 and ui_framework in {"flutter", "custom_drawn"}):
        acc_quality = "poor"
        vis_needed = True
        conf = 0.40
    elif len(interactive_labels) <= 3 and len(visible_texts) <= 3:
        acc_quality = "partial"
        vis_needed = ui_framework in {"custom_drawn", "flutter", "webview"}
        conf = 0.65
    else:
        acc_quality = "high"
        vis_needed = False
        conf = 0.92

    app_short = (fg_pkg or "").rsplit(".", 1)[-1] or "ఈ యాప్"
    top_preview = ", ".join(visible_texts[:5])
    if sensitive_screen:
        te_sum = f"ఇక్కడ భద్రతా స్క్రీన్ ({sensitive_reason}) కనిపిస్తోంది. దయచేసి మీరే పూర్తి చేయండి."
        en_sum = f"Security verification screen active ({sensitive_reason}). User intervention required."
    elif not hierarchy_available or acc_quality in {"none", "poor"}:
        te_sum = f"{app_short} స్క్రీన్ తెరిచి ఉంది కానీ అంశాలు సరిగా చదవలేకపోతున్నాను. స్క్రీన్ చూసి గుర్తించడానికి ప్రయత్నిస్తాను."
        en_sum = f"{app_short} screen is open with limited accessibility metadata; visual perception fallback recommended."
    else:
        opts = ", ".join(interactive_labels[:4]) or "కొన్ని ఆప్షన్లు"
        te_sum = f"ఇప్పుడు {app_short} స్క్రీన్ లో ఉన్నారు. కనిపిస్తున్నవి: {top_preview or opts}."
        if editables:
            te_sum += f" ఇక్కడ టైప్ చేసే బాక్స్ ({editables[0]}) కూడా ఉంది."
        en_sum = f"On {app_short} ({ui_framework}). Visible: {top_preview or opts}."

    return UIUnderstanding(
        ui_framework=ui_framework,
        screen_regions=regions,
        visible_text_blocks=visible_texts,
        interactive_labels=interactive_labels,
        editable_fields=editables,
        navigation_controls=nav_controls,
        high_risk_controls=risky_controls,
        modal_detected=modal,
        modal_dismiss_options=dismiss_opts,
        accessibility_quality=acc_quality,
        visual_fallback_recommended=vis_needed,
        confidence=conf,
        spoken_summary_te=te_sum,
        spoken_summary_en=en_sum,
    )


class UIStateCache:
    """Thread-safe per-device UI state cache preventing reuse of stale screen snapshots."""

    def __init__(self, ttl_s: float = 2.0):
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._entries: dict[str, dict[str, Any]] = {}

    def get_fresh(self, serial: str) -> Any | None:
        with self._lock:
            entry = self._entries.get(serial)
            if not entry:
                return None
            if entry.get("stale", False):
                return None
            if (time.monotonic() - entry.get("mono", 0.0)) > self.ttl_s:
                return None
            return entry.get("snapshot")

    def put(self, serial: str, snapshot: Any) -> int:
        with self._lock:
            prev_gen = int((self._entries.get(serial) or {}).get("generation", 0))
            gen = prev_gen + 1
            self._entries[serial] = {
                "snapshot": snapshot,
                "mono": time.monotonic(),
                "stale": False,
                "generation": gen,
            }
            return gen

    def invalidate(self, serial: str, reason: str = "ui_mutated") -> None:
        with self._lock:
            entry = self._entries.get(serial)
            if entry:
                entry["stale"] = True
                entry["reason"] = reason


def visual_ground_target(
    llm_client: Any,
    image_bytes: bytes,
    target_query: str,
    screen_size: tuple[int, int] = (1080, 2400),
) -> dict[str, Any]:
    """Use multimodal vision LLM on live screenshot bytes to ground an inaccessible UI target."""
    if not image_bytes:
        return {"ok": False, "message": "Empty screenshot bytes for visual grounding."}
    if llm_client is None or not llm_client.is_configured():
        return {"ok": False, "message": "Visual perception fallback unavailable (no multimodal LLM configured)."}

    sys_prompt = (
        "You are an Android UI visual perception engine. Inspect the screenshot carefully and return STRICT JSON.\n"
        "NEVER fabricate elements you cannot see. NEVER assist with bypassing OTP, PIN, password, biometric, or CAPTCHA.\n"
        "Coordinates use normalized 0..1000 grid where (0,0) is top-left and (1000,1000) is bottom-right.\n"
        "JSON schema:\n"
        "{\n"
        '  "screen_summary_te": "concise natural Telugu description of the visible screen",\n'
        '  "screen_summary_en": "concise English description",\n'
        '  "sensitive_gate": false,\n'
        '  "sensitive_reason": "",\n'
        '  "target_found": true|false,\n'
        '  "target_label": "exact label seen on screenshot",\n'
        '  "norm_x": 0-1000,\n'
        '  "norm_y": 0-1000,\n'
        '  "risk_level": "LOW|MEDIUM|HIGH",\n'
        '  "confidence": 0.0-1.0,\n'
        '  "visible_controls": [{"label": "...", "norm_x": 0, "norm_y": 0, "role": "button|input|tab|text"}] (max 5 key controls)\n'
        "}"
    )
    user_prompt = (
        f"Screen resolution: {screen_size[0]}x{screen_size[1]}.\n"
        f"Locate or describe target: '{target_query or 'summarize visible screen controls'}'."
    )
    mime_type = "image/png"
    send_bytes = image_bytes
    if len(image_bytes) > 220_000:
        try:
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(image_bytes)) as im:
                im.thumbnail((1080, 1080))
                buf = BytesIO()
                im.convert("RGB").save(buf, format="JPEG", quality=78, optimize=True)
                send_bytes = buf.getvalue()
                mime_type = "image/jpeg"
        except Exception:
            send_bytes = image_bytes

    resp = llm_client.generate_multimodal_json(
        system_prompt=sys_prompt,
        user_prompt=user_prompt,
        image_bytes=send_bytes,
        mime_type=mime_type,
        max_output_tokens=900,
        temperature=0.1,
    )
    if not resp.ok or not isinstance(resp.parsed_json, dict):
        return {"ok": False, "message": resp.error or "Visual model did not return valid JSON."}

    data = resp.parsed_json
    w, h = max(1, screen_size[0]), max(1, screen_size[1])
    nx = max(0, min(1000, int(float(data.get("norm_x", 500) or 500))))
    ny = max(0, min(1000, int(float(data.get("norm_y", 500) or 500))))
    px = int(round((nx / 1000.0) * w))
    py = int(round((ny / 1000.0) * h))

    return {
        "ok": True,
        "sensitive_gate": bool(data.get("sensitive_gate", False)),
        "sensitive_reason": str(data.get("sensitive_reason") or ""),
        "target_found": bool(data.get("target_found", False)),
        "target_label": str(data.get("target_label") or target_query),
        "norm_coords": [nx, ny],
        "pixel_coords": [px, py],
        "risk_level": str(data.get("risk_level") or classify_control_risk(str(data.get("target_label") or target_query))),
        "confidence": float(data.get("confidence", 0.0) or 0.0),
        "screen_summary_te": str(data.get("screen_summary_te") or ""),
        "screen_summary_en": str(data.get("screen_summary_en") or ""),
        "visible_controls": list(data.get("visible_controls") or []),
        "latency_ms": resp.latency_ms,
        "model": resp.model,
    }

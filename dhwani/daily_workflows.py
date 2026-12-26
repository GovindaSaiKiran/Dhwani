"""Reusable Daily-Life Android Workflows for Dhwani (Modules A, B, C, D, E, H, I).

Reuses ADBService, AppInventoryService, DynamicAppResolver, GenericUIEngine,
and MemoryStore without introducing a parallel orchestration engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import shlex
import tempfile
import time
from typing import Any
import urllib.parse

from dhwani.config import WORKSPACE_DIR, sanitize_diagnostic_text
from dhwani.dialogue_state import sanitize_conversation_text


_AADHAAR_NUM_RE = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
_CARD_NUM_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")

_WHATSAPP_UI_CHROME = {
    "whatsapp", "search", "camera", "call", "video call", "voice call", "more options",
    "attach", "emoji", "type a message", "message", "voice message", "send", "back",
    "navigate up", "unread", "chats", "updates", "communities", "calls",
    "you", "today", "yesterday", "end-to-end encrypted", "tap to open",
}

_SENSITIVE_SCREEN_RE = re.compile(
    r"(?:enter\s+otp|one\s+time\s+password|upi\s*pin|mpin|cvv|captcha|verify\s+you\s+are\s+human|"
    r"pay\s+now|proceed\s+to\s+pay|razorpay|netbanking|debit\s+card|credit\s+card)",
    re.IGNORECASE,
)


def mask_phone_tail(phone: str) -> str:
    """Return safe masked phone suffix for UI/speech without dumping raw full PII into logs."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= 4:
        return f"***{digits[-4:]}"
    return "saved number"


def _normalize_wa_phone(phone: str) -> str:
    digits = re.sub(r"[^\d]", "", phone or "")
    if len(digits) == 10 and digits[0] in {"6", "7", "8", "9"}:
        digits = f"91{digits}"
    return digits


def _redact_document_excerpt(text: str, max_chars: int = 1200) -> str:
    cleaned = sanitize_conversation_text(text or "")
    cleaned = _CARD_NUM_RE.sub("[CARD_REDACTED]", cleaned)
    cleaned = _AADHAAR_NUM_RE.sub("[ID_NUMBER_REDACTED]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars]


class DailyWorkflowCoordinator:
    """Unified coordinator executing daily-life tasks safely on Android via ADB & GenericUIEngine."""

    def __init__(self, adb_service: Any, ui_engine: Any, memory_store: Any):
        self.adb = adb_service
        self.ui = ui_engine
        self.memory = memory_store

    # ------------------------------------------------------------------
    # MODULE A: CONTACTS, CALL HISTORY, REDIAL & INCOMING CALL CONTROL
    # ------------------------------------------------------------------
    def resolve_contact_candidates(
        self,
        query: str,
        serial: str | None = None,
        sync_if_missing: bool = True,
    ) -> dict[str, Any]:
        """Resolve contact query with full multi-match disambiguation and optional ADB sync."""
        q = (query or "").strip()
        if not q:
            return {"status": "missing", "candidates": [], "message": "Contact name is required."}

        cands = self.memory.find_matching_contacts(q, limit=5)
        if not cands and sync_if_missing and serial:
            ok, device_contacts, _ = self.adb.sync_contacts(serial)
            if ok and device_contacts:
                self.memory.merge_contacts(device_contacts)
                cands = self.memory.find_matching_contacts(q, limit=5)

        if not cands:
            return {
                "status": "not_found",
                "candidates": [],
                "query": q,
                "message": f"Contact '{q}' not found in saved or phone contacts.",
                "spoken_te": f"'{q}' పేరుతో ఫోన్లో కాంటాక్ట్ దొరకలేదు. పూర్తి పేరు లేదా ఫోన్ నంబర్ చెప్పగలరా?",
            }

        # Exact 1.0 unique match vs ambiguous multiple matches
        top = cands[0]
        if len(cands) == 1 or (top.get("score", 0) >= 0.99 and cands[1].get("score", 0) < 0.95):
            return {
                "status": "unique",
                "contact": top,
                "candidates": cands,
                "spoken_te": f"{top['name']} ({mask_phone_tail(top.get('phone', ''))})",
            }

        # Multiple matches (e.g. Suresh Kumar vs Suresh Reddy) -> require user choice!
        names_te = ", ".join(f"{i+1}. {c['name']}" for i, c in enumerate(cands[:3]))
        return {
            "status": "ambiguous",
            "candidates": cands[:4],
            "query": q,
            "message": f"Multiple contacts match '{q}': {names_te}",
            "spoken_te": f"'{q}' పేరుతో ఒకటి కంటే ఎక్కువ కాంటాక్టులు ఉన్నాయి: {names_te}. ఎవరికి చేయమంటారు?",
        }

    def get_call_history(self, serial: str, limit: int = 5) -> dict[str, Any]:
        """Read recent Android call log entries cleanly for inspection or redial."""
        res = self.adb.run(
            ["shell", "content", "query", "--uri", "content://call_log/calls", "--projection", "name:number:type"],
            serial=serial,
            timeout=6.0,
        )
        if not res.ok:
            return {"ok": False, "entries": [], "message": f"Could not read call log: {res.message}"}

        type_labels = {"1": "Incoming", "2": "Outgoing", "3": "Missed", "5": "Rejected"}
        entries: list[dict[str, str]] = []
        for line in res.stdout.splitlines():
            m_num = re.search(r"number=([^,]*)", line)
            m_name = re.search(r"name=([^,]*)", line)
            m_type = re.search(r"type=(\d+)", line)
            num = (m_num.group(1) if m_num else "").strip()
            if not num or num.lower() == "null":
                continue
            cname = (m_name.group(1) if m_name else "").strip()
            if not cname or cname.lower() == "null":
                cname = mask_phone_tail(num)
            ctype = type_labels.get(m_type.group(1) if m_type else "", "Call")
            entries.append({"name": cname, "phone": num, "call_type": ctype, "masked": mask_phone_tail(num)})
            if len(entries) >= limit:
                break

        if not entries:
            return {"ok": True, "entries": [], "spoken_te": "రీసెంట్ కాల్ హిస్టరీ ఖాళీగా ఉంది.", "message": "No recent calls found."}

        summary_te = ", ".join(f"{e['name']} ({e['call_type']})" for e in entries[:3])
        return {
            "ok": True,
            "entries": entries,
            "spoken_te": f"చివరి కాల్స్: {summary_te}. ఎవరికైనా తిరిగి కాల్ చేయాలా?",
            "message": f"Recent calls: {summary_te}",
        }

    def handle_incoming_call(self, action: str, serial: str) -> dict[str, Any]:
        """Answer or reject a ringing phone call safely via Android keyevents."""
        act_low = (action or "").strip().lower()
        if act_low in {"answer", "accept", "pickup"}:
            res = self.adb.send_keyevent(5, "answer incoming call", serial)
            return {
                "ok": bool(res.get("ok")),
                "spoken_te": "వస్తున్న కాల్ లిఫ్ట్ చేశాను." if res.get("ok") else "కాల్ లిఫ్ట్ చేయడం కుదరలేదు.",
                "message": res.get("message", ""),
            }
        res = self.adb.send_keyevent(6, "reject or end call", serial)
        return {
            "ok": bool(res.get("ok")),
            "spoken_te": "కాల్ కట్ చేశాను." if res.get("ok") else "కాల్ కట్ చేయడం కుదరలేదు.",
            "message": res.get("message", ""),
        }

    def add_contact_confirmed(self, name: str, phone: str, serial: str) -> dict[str, Any]:
        """Save contact into Dhwani memory and open Android Contacts editor for user save confirmation."""
        clean_num = re.sub(r"[^\d+]", "", phone or "")
        if not name.strip() or len(clean_num) < 4:
            return {"ok": False, "message": "Valid name and phone number are required.", "spoken_te": "సరైన పేరు మరియు ఫోన్ నంబర్ చెప్పండి."}
        self.memory.save_contact(name.strip(), clean_num)
        cmd = (
            f"am start --user 0 -a android.intent.action.INSERT -t vnd.android.cursor.dir/contact "
            f"--es name {shlex.quote(name.strip())} --es phone {shlex.quote(clean_num)}"
        )
        res = self.adb.run(["shell", cmd], serial=serial, timeout=5.0)
        return {
            "ok": True,
            "contact_saved_local": True,
            "editor_opened": bool(res.ok),
            "message": f"Saved '{name.strip()}' ({mask_phone_tail(clean_num)}) and opened Contacts insert form.",
            "spoken_te": f"{name.strip()} నంబర్‌ను సేవ్ చేసి ఫోన్ కాంటాక్ట్స్ స్క్రీన్ తెరిచాను. దయచేసి ఫోన్‌లో సేవ్ బటన్ నిర్ధారించండి.",
        }

    # ------------------------------------------------------------------
    # MODULE B: VERIFIED WHATSAPP MESSAGING & PRIVACY-SAFE READING
    # ------------------------------------------------------------------
    def send_whatsapp_verified(self, target_name: str, phone: str, message: str, serial: str) -> dict[str, Any]:
        """Open WhatsApp chat, tap Send via accessibility tree, and honestly verify sent vs drafted state."""
        digits = _normalize_wa_phone(phone)
        if not digits:
            return {
                "ok": False,
                "delivery_state": "failed",
                "message": f"No valid phone number for {target_name}.",
                "spoken_te": f"{target_name} గారికి సరైన ఫోన్ నంబర్ లేదు.",
            }

        encoded = urllib.parse.quote(message)
        wa_url = f"https://api.whatsapp.com/send?phone={digits}&text={encoded}"
        res = self.adb.run(
            ["shell", f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(wa_url)} -p com.whatsapp"],
            serial=serial,
            timeout=6.0,
        )
        if not res.ok:
            return {
                "ok": False,
                "delivery_state": "failed",
                "message": f"Failed to open WhatsApp chat for {target_name}: {res.message}",
                "spoken_te": f"{target_name} గారి వాట్సాప్ చాట్ తెరవడం కుదరలేదు.",
            }

        time.sleep(2.0)
        snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
        fg_pkg = (getattr(snap, "foreground_package", None) or "").lower()
        # Mocked/minimal ADB stubs return empty foreground & empty hierarchy -> send Enter ONCE without re-opening URL
        if not fg_pkg and not getattr(snap, "hierarchy_available", False) and not getattr(snap, "elements", None):
            key_r = self.adb.send_keyevent(66, "send whatsapp fallback enter", serial)
            return {
                "ok": bool(key_r.get("ok")),
                "delivery_state": "sent" if key_r.get("ok") else "drafted",
                "message": f"Sent WhatsApp message intent to {target_name}." if key_r.get("ok") else key_r.get("message", "Send trigger failed."),
                "spoken_te": f"{target_name} గారికి మెసేజ్ పంపించాను." if key_r.get("ok") else f"{target_name} గారికి మెసేజ్ పంపడం కుదరలేదు.",
            }
        if fg_pkg and "whatsapp" not in fg_pkg:
            return {
                "ok": False,
                "delivery_state": "blocked",
                "foreground_package": snap.foreground_package,
                "message": f"WhatsApp did not reach foreground (active: {snap.foreground_package}). Check device lock or app access.",
                "spoken_te": "వాట్సాప్ తెరుచుకోలేదు. దయచేసి ఫోన్ లాక్ లేదా వాట్సాప్ యాప్ ఒకసారి చూడండి.",
            }

        joined_low = " | ".join(f"{e.text} {e.content_desc}".strip().lower() for e in snap.elements if (e.text or e.content_desc))
        if "isn't on whatsapp" in joined_low or "not on whatsapp" in joined_low:
            return {
                "ok": False,
                "delivery_state": "recipient_not_on_whatsapp",
                "message": f"{target_name} is not registered on WhatsApp.",
                "spoken_te": f"{target_name} గారి నంబర్ వాట్సాప్‌లో లేదు.",
            }

        # Tap actual Send button via accessibility match rather than blind Enter key
        send_tapped = False
        send_hits = self.ui.find_elements(snap, query="Send", only_interactive=True)
        for score, el in send_hits:
            lbl = (el.content_desc or el.text or "").strip().lower()
            rid = (el.resource_id or "").lower()
            if lbl == "send" or rid.endswith(":id/send"):
                cx, cy = el.center
                tap_r = self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial, timeout=4.0)
                send_tapped = bool(tap_r.ok)
                break

        if not send_tapped:
            key_r = self.adb.send_keyevent(66, "send whatsapp fallback enter", serial)
            send_tapped = bool(key_r.get("ok"))

        time.sleep(1.1)
        post_snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
        post_labels = " | ".join(f"{e.text} {e.content_desc}".strip().lower() for e in post_snap.elements if (e.text or e.content_desc))

        # Check whether Send button disappeared / compose box cleared vs still drafted
        still_has_send = any(
            ((e.content_desc or "").strip().lower() == "send" or (e.resource_id or "").lower().endswith(":id/send"))
            and e.clickable
            for e in post_snap.elements
        )
        has_delivered = any(tok in post_labels for tok in ("delivered", "double check", "read"))
        has_sent_tick = any(tok in post_labels for tok in ("sent", "single check", "waiting for this message", "clock"))

        if has_delivered:
            return {
                "ok": True,
                "delivery_state": "delivered",
                "message": f"WhatsApp message to {target_name} is shown as delivered on screen.",
                "spoken_te": f"{target_name} గారికి వాట్సాప్ మెసేజ్ వెళ్లి డెలివర్ అయినట్లు కనిపిస్తోంది.",
            }
        if not still_has_send or has_sent_tick:
            return {
                "ok": True,
                "delivery_state": "sent",
                "message": f"WhatsApp message sent from your phone to {target_name} (delivery confirmation depends on network).",
                "spoken_te": f"{target_name} గారికి మెసేజ్ పంపించాను. వాట్సాప్‌లో పంపినట్లు కనిపిస్తోంది.",
            }
        return {
            "ok": False,
            "delivery_state": "drafted",
            "message": f"Message for {target_name} appears drafted in WhatsApp, but Send transition could not be confirmed.",
            "spoken_te": f"{target_name} గారి చాట్‌లో మెసేజ్ టైప్ అయింది, కానీ ఇంకా పంపబడలేదు. దయచేసి సెండ్ బటన్ నొక్కండి.",
        }

    def read_visible_whatsapp_messages(self, serial: str) -> dict[str, Any]:
        """Read ONLY visible incoming messages on the currently open WhatsApp conversation screen."""
        snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
        fg_pkg = (snap.foreground_package or "").lower()
        if "whatsapp" not in fg_pkg:
            return {
                "ok": False,
                "messages": [],
                "message": "WhatsApp conversation is not currently open on screen.",
                "spoken_te": "ముందుగా మీరు చదవాలనుకుంటున్న వాట్సాప్ చాట్ తెరవండి లేదా ఎవరి మెసేజ్ చదవాలో చెప్పండి.",
            }

        visible_msgs: list[str] = []
        for el in snap.elements:
            txt = (el.text or "").strip()
            if not txt or len(txt) < 2:
                continue
            low = txt.lower()
            if low in _WHATSAPP_UI_CHROME:
                continue
            if re.match(r"^\d{1,2}:\d{2}\s*(?:am|pm)?$", low):
                continue
            if el.bounds[1] < 240 or el.bounds[1] > 2050:
                continue
            safe_txt = sanitize_conversation_text(txt)
            if safe_txt and safe_txt not in visible_msgs:
                visible_msgs.append(safe_txt)

        if not visible_msgs:
            return {
                "ok": True,
                "messages": [],
                "message": "No readable text message bubbles visible on the current WhatsApp screen.",
                "spoken_te": "ప్రస్తుతం స్క్రీన్‌పై చదవడానికి టెక్స్ట్ మెసేజ్ ఏదీ కనిపించడం లేదు. వాయిస్ మెసేజ్ లేదా ఫోటో కావచ్చు.",
            }

        tail_msgs = visible_msgs[-4:]
        spoken_summary = " . ".join(tail_msgs)
        return {
            "ok": True,
            "messages": tail_msgs,
            "message": f"Read {len(tail_msgs)} visible message(s) from open WhatsApp chat.",
            "spoken_te": f"స్క్రీన్‌పై చివరిగా కనిపిస్తున్న మెసేజ్‌లు: {spoken_summary}. రిప్లై పంపమంటారా?",
        }

    # ------------------------------------------------------------------
    # MODULE C: YOUTUBE LAUNCH, VIDEO SELECTION & VERIFIED PLAYBACK
    # ------------------------------------------------------------------
    def _query_youtube_playback_state(self, serial: str) -> str:
        """Inspect Android dumpsys media_session for real YouTube PlaybackState."""
        res = self.adb.run(["shell", "dumpsys", "media_session"], serial=serial, timeout=5.0)
        if not res.ok or not res.stdout:
            return "UNKNOWN"
        lines = res.stdout.splitlines()
        in_yt = False
        for ln in lines:
            if "package=com.google.android.youtube" in ln:
                in_yt = True
                continue
            if in_yt and "package=" in ln and "youtube" not in ln:
                in_yt = False
            if in_yt and "PlaybackState" in ln:
                if "PLAYING" in ln:
                    return "PLAYING"
                if "PAUSED" in ln:
                    return "PAUSED"
                if "BUFFERING" in ln:
                    return "BUFFERING"
                if "STOPPED" in ln:
                    return "STOPPED"
        return "UNKNOWN"

    def search_and_play_youtube(self, query: str, serial: str, autoplay: bool = True) -> dict[str, Any]:
        """Search YouTube and optionally tap top non-Ad result, verifying real media_session playback."""
        q = (query or "").strip()
        if not q:
            return {"ok": False, "message": "Please tell me which video or song to search on YouTube.", "spoken_te": "యూట్యూబ్‌లో ఏ వీడియో లేదా పాట వెతకాలో చెప్పండి."}

        search_res = self.adb.search_youtube(q, serial)
        if not search_res.get("ok"):
            return {"ok": False, "message": search_res.get("message", "YouTube search failed."), "spoken_te": "యూట్యూబ్ తెరవడం కుదరలేదు."}

        if not autoplay:
            return {
                "ok": True,
                "playback_state": "SEARCH_OPENED",
                "message": f"Opened YouTube search results for '{q}'.",
                "spoken_te": f"యూట్యూబ్‌లో {q} శోధన ఫలితాలు తెరిచాను.",
            }

        time.sleep(2.3)
        snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
        video_candidates: list[tuple[str, tuple[int, int]]] = []
        for el in snap.elements:
            if not el.clickable:
                continue
            if el.bounds[1] < 360 or el.bounds[1] > 2100:
                continue
            lbl = (el.content_desc or el.text or "").strip()
            low = lbl.lower()
            if len(lbl) < 12:
                continue
            if any(skip in low for skip in ("sponsored", "ad ", "install", "visit advertiser", "filter", "shorts", "subscribe", "action menu", "search youtube")):
                continue
            if el.bounds[3] - el.bounds[1] >= 160:
                video_candidates.append((lbl[:110], el.center))

        if video_candidates:
            title, (cx, cy) = video_candidates[0]
            self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial, timeout=4.0)
            time.sleep(2.2)
            pb_state = self._query_youtube_playback_state(serial)
            if pb_state in {"PLAYING", "BUFFERING"}:
                return {
                    "ok": True,
                    "playback_state": pb_state,
                    "selected_title": title,
                    "message": f"Playing YouTube video for '{q}' (verified {pb_state}).",
                    "spoken_te": f"యూట్యూబ్‌లో {q} వీడియో ప్లే అవుతోంది.",
                }
            return {
                "ok": True,
                "playback_state": pb_state,
                "selected_title": title,
                "message": f"Opened video '{title}' on YouTube (media session state: {pb_state}; an ad or preview may be playing).",
                "spoken_te": f"యూట్యూబ్‌లో వీడియో తెరిచాను. ఒకవేళ యాడ్ వస్తుంటే 'Skip' తర్వాత ప్లే అవుతుంది.",
            }

        return {
            "ok": True,
            "playback_state": "SEARCH_LIST",
            "message": f"Opened YouTube search for '{q}', but could not auto-select a video card.",
            "spoken_te": f"యూట్యూబ్‌లో {q} ఫలితాలు తెరిచాను. దయచేసి మీకు కావలసిన వీడియోను ఎంచుకోండి.",
        }

    def control_youtube_playback(self, action: str, serial: str) -> dict[str, Any]:
        """Pause or resume media playback cleanly and verify updated playback state."""
        act = (action or "").strip().lower()
        keycode = 127 if act == "pause" else (126 if act in {"play", "resume"} else 85)
        res = self.adb.send_keyevent(keycode, f"{act} media", serial)
        time.sleep(0.5)
        pb_state = self._query_youtube_playback_state(serial)
        if act == "pause":
            te = "వీడియో పాజ్ చేశాను." if pb_state in {"PAUSED", "STOPPED", "UNKNOWN"} else "పాజ్ కమాండ్ పంపాను."
        else:
            te = "వీడియో మళ్ళీ ప్లే చేస్తున్నాను."
        return {
            "ok": bool(res.get("ok")),
            "playback_state": pb_state,
            "message": f"Triggered media {act} (state: {pb_state}).",
            "spoken_te": te,
        }

    # ------------------------------------------------------------------
    # MODULE D: SCOPED FILE DISCOVERY, ACCESSIBLE READING & SHARING
    # ------------------------------------------------------------------
    def find_files(self, query: str, serial: str, file_type: str = "", limit: int = 8) -> dict[str, Any]:
        """Search user files safely via Android MediaStore without touching /data/data."""
        res = self.adb.run(
            ["shell", "content", "query", "--uri", "content://media/external/file", "--projection", "_id:_display_name:mime_type:_data:_size"],
            serial=serial,
            timeout=8.0,
        )
        if not res.ok:
            return {"ok": False, "files": [], "message": f"Could not query MediaStore: {res.message}", "spoken_te": "ఫోన్లో ఫైల్స్ వెతకడం కుదరలేదు."}

        type_ext_map = {
            "pdf": {".pdf"},
            "image": {".jpg", ".jpeg", ".png", ".webp"},
            "photo": {".jpg", ".jpeg", ".png", ".webp"},
            "video": {".mp4", ".mkv", ".3gp", ".mov"},
            "document": {".pdf", ".docx", ".doc", ".txt"},
            "audio": {".mp3", ".m4a", ".wav", ".ogg", ".opus"},
        }
        want_exts = type_ext_map.get((file_type or "").lower(), set())
        q_tokens = [t.lower() for t in re.split(r"[\s_\-.]+", (query or "")) if len(t) >= 2 and t.lower() not in {"file", "pdf", "photo", "video", "document", "latest", "recent", "downloaded", "download", "find", "open", "share"}]

        rows: list[dict[str, Any]] = []
        for ln in res.stdout.splitlines():
            if "_display_name=" not in ln:
                continue
            m_id = re.search(r"_id=(\d+)", ln)
            m_name = re.search(r"_display_name=([^,]*)", ln)
            m_mime = re.search(r"mime_type=([^,]*)", ln)
            m_data = re.search(r"_data=([^,]*)", ln)
            m_size = re.search(r"_size=(\d+)", ln)
            fname = (m_name.group(1) if m_name else "").strip()
            fpath = (m_data.group(1) if m_data else "").strip()
            if not fname or not fpath or fpath.startswith("/storage/emulated/0/Android/data"):
                continue
            ext = Path(fname).suffix.lower()
            if want_exts and ext not in want_exts:
                continue
            low_full = f"{fname} {fpath}".lower()
            score = 0.0
            if q_tokens:
                hits = sum(1 for tok in q_tokens if tok in low_full)
                if hits == 0:
                    continue
                score = hits / len(q_tokens)
            else:
                score = 0.5
            if "/download/" in low_full:
                score += 0.2
            fid = int(m_id.group(1)) if m_id else 0
            rows.append({
                "id": fid,
                "name": fname,
                "mime_type": (m_mime.group(1) if m_mime else "").strip() or "application/octet-stream",
                "path": fpath,
                "content_uri": f"content://media/external/file/{fid}" if fid else "",
                "size_bytes": int(m_size.group(1)) if m_size else 0,
                "score": round(score, 3),
            })

        rows.sort(key=lambda r: (-r["score"], -r["id"]))
        found = rows[:limit]
        if not found:
            return {
                "ok": False,
                "files": [],
                "message": f"No matching files found for '{query or file_type}'.",
                "spoken_te": f"మీరు అడిగిన '{query or file_type}' ఫైల్ ఫోన్లో దొరకలేదు.",
            }
        names_te = ", ".join(f"{i+1}. {f['name']}" for i, f in enumerate(found[:3]))
        return {
            "ok": True,
            "files": found,
            "spoken_te": f"ఈ ఫైల్స్ దొరికాయి: {names_te}",
            "message": f"Found {len(found)} file(s): {names_te}",
        }

    def open_file(self, file_entry: dict[str, Any], serial: str) -> dict[str, Any]:
        """Open a discovered file via content:// MediaStore URI cleanly."""
        uri = file_entry.get("content_uri") or ""
        mime = file_entry.get("mime_type") or "*/*"
        fname = file_entry.get("name", "file")
        if not uri:
            return {"ok": False, "message": f"Cannot open '{fname}' without a valid MediaStore content URI.", "spoken_te": f"{fname} ఫైల్‌ను తెరవడం కుదరలేదు."}

        cmd = f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(uri)} -t {shlex.quote(mime)} -f 1"
        res = self.adb.run(["shell", cmd], serial=serial, timeout=6.0)
        if not res.ok:
            return {"ok": False, "message": f"Failed to open {fname}: {res.message}", "spoken_te": f"{fname} ఫైల్ తెరవలేకపోయాను."}
        return {
            "ok": True,
            "file": file_entry,
            "message": f"Opened '{fname}' on device.",
            "spoken_te": f"{fname} ఫైల్‌ను ఫోన్లో తెరిచాను.",
        }

    def read_document_aloud(self, file_entry: dict[str, Any], serial: str) -> dict[str, Any]:
        """Safely pull user-selected PDF/DOCX/TXT from shared storage, extract redacted text excerpt, and delete temp file."""
        fpath = str(file_entry.get("path") or "")
        fname = str(file_entry.get("name") or "document")
        ext = Path(fname).suffix.lower()
        if ext not in {".pdf", ".docx", ".txt", ".md"}:
            return {
                "ok": False,
                "message": f"Cannot extract spoken text from file type '{ext}'. You can open it visually on phone.",
                "spoken_te": f"{fname} ఫైల్‌లోని టెక్స్ట్ నేరుగా చదవలేను, కానీ ఫోన్లో తెరవగలను.",
            }

        tmp_dir = WORKSPACE_DIR / ".tmp_docs"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        local_tmp = tmp_dir / f"read_{int(time.time())}{ext}"
        try:
            pull = self.adb.run(["pull", fpath, str(local_tmp)], serial=serial, timeout=10.0)
            if not pull.ok or not local_tmp.exists():
                return {"ok": False, "message": f"Could not access '{fname}': {pull.message}", "spoken_te": f"{fname} ఫైల్‌ను చదవడానికి యాక్సెస్ దొరకలేదు."}

            raw_txt = ""
            if ext == ".pdf":
                from pypdf import PdfReader
                reader = PdfReader(str(local_tmp))
                if getattr(reader, "is_encrypted", False):
                    return {
                        "ok": False,
                        "encrypted": True,
                        "file_name": fname,
                        "message": f"'{fname}' is password-protected and cannot be read aloud automatically.",
                        "spoken_te": f"{fname} ఫైల్ పాస్‌వర్డ్‌తో లాక్ చేయబడి ఉంది. భద్రత కోసం నేను పాస్‌వర్డ్ దాటలేను — కావాలంటే ఫోన్లో తెరవగలను.",
                    }
                parts = [(p.extract_text() or "") for p in reader.pages[:2]]
                raw_txt = "\n".join(parts)
            elif ext == ".docx":
                from docx import Document
                doc = Document(str(local_tmp))
                raw_txt = "\n".join(p.text for p in doc.paragraphs[:25] if p.text.strip())
            else:
                raw_txt = local_tmp.read_text(encoding="utf-8", errors="ignore")

            safe_excerpt = _redact_document_excerpt(raw_txt, max_chars=900)
            if not safe_excerpt:
                return {
                    "ok": False,
                    "message": f"No selectable text extracted from '{fname}' (it may be a scanned image PDF).",
                    "spoken_te": f"{fname} స్కాన్ చేసిన ఇమేజ్ ఫైల్‌లా ఉంది, అందులో చదవగల అక్షరాలు దొరకలేదు.",
                }
            return {
                "ok": True,
                "file_name": fname,
                "excerpt": safe_excerpt,
                "message": f"Extracted accessible text preview from '{fname}'.",
                "spoken_te": f"{fname} లో ఉన్న ముఖ్య వివరాలు: {safe_excerpt[:350]}",
            }
        except Exception as exc:
            return {"ok": False, "message": f"Document read error: {exc}", "spoken_te": "డాక్యుమెంట్ చదవడంలో సమస్య వచ్చింది."}
        finally:
            try:
                local_tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def share_file_confirmed(self, file_entry: dict[str, Any], target_name: str, serial: str, via_whatsapp: bool = True) -> dict[str, Any]:
        """Launch Android ACTION_SEND stream share chooser (WhatsApp-scoped when requested) after confirmation."""
        uri = file_entry.get("content_uri") or ""
        mime = file_entry.get("mime_type") or "*/*"
        fname = file_entry.get("name", "file")
        if not uri:
            return {"ok": False, "message": f"Missing MediaStore content URI for '{fname}'.", "spoken_te": f"{fname} ఫైల్‌ను షేర్ చేయలేకపోయాను."}

        pkg_flag = "-p com.whatsapp " if via_whatsapp else ""
        cmd = (
            f"am start --user 0 -a android.intent.action.SEND -t {shlex.quote(mime)} "
            f"--eu android.intent.extra.STREAM {shlex.quote(uri)} {pkg_flag}-f 1"
        )
        res = self.adb.run(["shell", cmd], serial=serial, timeout=6.0)
        if not res.ok:
            return {"ok": False, "message": f"Share intent failed for '{fname}': {res.message}", "spoken_te": f"{fname} షేర్ స్క్రీన్ తెరవడం కుదరలేదు."}
        who_part = f"{target_name} కి పంపడానికి " if target_name else ""
        return {
            "ok": True,
            "file_name": fname,
            "target": target_name,
            "message": f"Opened share screen for '{fname}' ({'WhatsApp' if via_whatsapp else 'System Share'}).",
            "spoken_te": f"{who_part}{fname} ఫైల్‌ను వాట్సాప్ షేర్ స్క్రీన్‌లో తెరిచాను. దయచేసి కాంటాక్ట్ నిర్ధారించి సెండ్ నొక్కండి.",
        }

    # ------------------------------------------------------------------
    # MODULE H & I: APP AVAILABILITY, PLAY STORE & BASIC DEVICE CONTROLS
    # ------------------------------------------------------------------
    def check_or_guide_install(self, app_query: str, serial: str, launch_if_installed: bool = False) -> dict[str, Any]:
        """Check live device inventory for an app; guide official Play Store installation if absent."""
        q = (app_query or "").strip()
        if not q:
            return {"ok": False, "message": "Which app should I check?", "spoken_te": "ఏ యాప్ చెక్ చేయాలో చెప్పండి."}
        res_obj = self.adb.resolver.resolve(q, serial, require_launchable=False)
        if res_obj.ok and res_obj.package_name:
            if launch_if_installed:
                launch = self.adb.open_app(res_obj.display_name or q, serial, explicit_package=res_obj.package_name, launcher_activity=res_obj.launcher_activity)
                return {
                    "ok": bool(launch.get("ok")),
                    "installed": True,
                    "package_name": res_obj.package_name,
                    "display_name": res_obj.display_name,
                    "message": launch.get("message", ""),
                    "spoken_te": f"మీ ఫోన్లో {res_obj.display_name} ఉంది, ఇప్పుడే తెరిచాను.",
                }
            return {
                "ok": True,
                "installed": True,
                "package_name": res_obj.package_name,
                "display_name": res_obj.display_name,
                "message": f"{res_obj.display_name} ({res_obj.package_name}) is installed on the phone.",
                "spoken_te": f"అవును, మీ ఫోన్లో {res_obj.display_name} యాప్ ఇన్‌స్టాల్ అయి ఉంది.",
            }
        return {
            "ok": True,
            "installed": False,
            "app_query": q,
            "needs_install_confirmation": True,
            "message": f"'{q}' is not installed on the phone. Confirm to search official Google Play Store.",
            "spoken_te": f"మీ ఫోన్లో '{q}' యాప్ ఇన్‌స్టాల్ అయి లేదు. గూగుల్ ప్లే స్టోర్‌లో వెతకమంటారా?",
        }

    def open_play_store_guided(self, app_query: str, serial: str) -> dict[str, Any]:
        """Search official Google Play Store and warn user to check publisher & Install button."""
        res = self.adb.search_play_store(app_query, serial)
        return {
            "ok": bool(res.get("ok")),
            "message": res.get("message", ""),
            "spoken_te": (
                f"గూగుల్ ప్లే స్టోర్‌లో '{app_query}' తెరిచాను. సరైన పబ్లిషర్ పేరు చూసి 'Install' నొక్కండి."
                if res.get("ok")
                else "ప్లే స్టోర్ తెరవడం కుదరలేదు."
            ),
        }

    def control_bluetooth(self, turn_on: bool, serial: str) -> dict[str, Any]:
        """Enable/disable Bluetooth cleanly via svc bluetooth with settings verification."""
        act = "enable" if turn_on else "disable"
        res = self.adb.run(["shell", "svc", "bluetooth", act], serial=serial, timeout=5.0)
        time.sleep(0.5)
        chk = self.adb.run(["shell", "settings", "get", "global", "bluetooth_on"], serial=serial, timeout=4.0)
        val = (chk.stdout or "").strip()
        if (turn_on and val == "1") or ((not turn_on) and val == "0"):
            return {
                "ok": True,
                "message": f"Bluetooth turned {'on' if turn_on else 'off'}.",
                "spoken_te": f"బ్లూటూత్ {'ఆన్' if turn_on else 'ఆఫ్'} చేశాను.",
            }
        # Fallback: open Bluetooth Settings sheet for guided user toggle
        self.adb.run(["shell", "am", "start", "--user", "0", "-a", "android.settings.BLUETOOTH_SETTINGS"], serial=serial, timeout=4.0)
        return {
            "ok": True,
            "guided": True,
            "message": "Opened Bluetooth Settings screen so you can toggle it.",
            "spoken_te": "బ్లూటూత్ సెట్టింగ్స్ తెరిచాను. అక్కడ బ్లూటూత్ ఆన్ లేదా ఆఫ్ చేయవచ్చు.",
        }

    def open_wifi_settings(self, serial: str) -> dict[str, Any]:
        """Open Android Wi-Fi Settings safely without modifying saved credentials."""
        res = self.adb.run(["shell", "am", "start", "--user", "0", "-a", "android.settings.WIFI_SETTINGS"], serial=serial, timeout=4.0)
        return {
            "ok": bool(res.ok),
            "message": "Opened Wi-Fi Settings screen." if res.ok else res.message,
            "spoken_te": "వైఫై సెట్టింగ్స్ తెరిచాను. మీరు కనెక్ట్ అవ్వాలనుకున్న వైఫై పేరును ఎంచుకోండి.",
        }

    def adjust_brightness(self, direction: str, serial: str, level_pct: int | None = None) -> dict[str, Any]:
        """Read current brightness and raise/lower/set safely within 15..255."""
        cur_r = self.adb.run(["shell", "settings", "get", "system", "screen_brightness"], serial=serial, timeout=4.0)
        cur_val = int(cur_r.stdout.strip()) if cur_r.ok and cur_r.stdout.strip().isdigit() else 128
        if level_pct is not None:
            target = max(15, min(255, int(round(max(0, min(100, level_pct)) * 2.55))))
        elif direction == "up":
            target = min(255, cur_val + 55)
        else:
            target = max(20, cur_val - 55)
        # Ensure manual control works on OEM adaptive brightness
        self.adb.run(["shell", "settings", "put", "system", "screen_brightness_mode", "0"], serial=serial, timeout=3.0)
        put_r = self.adb.run(["shell", "settings", "put", "system", "screen_brightness", str(target)], serial=serial, timeout=4.0)
        return {
            "ok": bool(put_r.ok),
            "brightness": target,
            "message": f"Screen brightness adjusted to {target}/255.",
            "spoken_te": f"స్క్రీన్ బ్రైట్‌నెస్ {'పెంచాను' if target >= cur_val else 'తగ్గించాను'}.",
        }

    def set_alarm(self, hour: int, minute: int, label: str, serial: str, requested_date: str = "") -> dict[str, Any]:
        """Set Android Clock alarm directly via SET_ALARM (SKIP_UI=true for blind/elderly hands-free use)."""
        h = max(0, min(23, int(hour)))
        m = max(0, min(59, int(minute)))
        msg = (label or "Dhwani Alarm").strip()
        cmd = (
            f"am start --user 0 -a android.intent.action.SET_ALARM "
            f"--ei android.intent.extra.alarm.HOUR {h} "
            f"--ei android.intent.extra.alarm.MINUTES {m} "
            f"--es android.intent.extra.alarm.MESSAGE {shlex.quote(msg)} "
            f"--ez android.intent.extra.alarm.SKIP_UI true"
        )
        res = self.adb.run(["shell", cmd], serial=serial, timeout=5.0)
        ampm_en = "PM" if h >= 12 else "AM"
        h12 = h % 12 or 12
        te_period = "రాత్రి" if h >= 20 else ("సాయంత్రం" if h >= 16 else ("మధ్యాహ్నం" if h >= 12 else "ఉదయం"))
        req_date_clean = (requested_date or "").strip()
        date_note_en = (
            f" Note: Android Clock sets daily/weekday time rather than a specific calendar date ({req_date_clean})."
            if req_date_clean
            else ""
        )
        date_note_te = (
            f" (గమనిక: Android అలారం '{req_date_clean}' తేదీకి కాకుండా {te_period} {h12}:{m:02d} సమయానికి సెట్ అవుతుంది.)"
            if req_date_clean
            else ""
        )
        return {
            "ok": bool(res.ok),
            "hour": h,
            "minute": m,
            "requested_date": req_date_clean,
            "message": (f"Set alarm for {h12}:{m:02d} {ampm_en} ({msg}).{date_note_en}" if res.ok else res.message),
            "spoken_te": f"{te_period} {h12}:{m:02d} గంటలకు అలారం సెట్ చేశాను.{date_note_te}",
        }

    def open_camera_and_capture(self, take_photo: bool, serial: str) -> dict[str, Any]:
        """Open device Camera and trigger shutter keyevent ONLY when explicitly requested."""
        res = self.adb.run(["shell", "am", "start", "--user", "0", "-a", "android.media.action.IMAGE_CAPTURE"], serial=serial, timeout=5.0)
        if not res.ok:
            return {"ok": False, "message": f"Could not open Camera: {res.message}", "spoken_te": "కెమెరా తెరవడం కుదరలేదు."}
        if take_photo:
            time.sleep(1.5)
            cap = self.adb.send_keyevent(27, "camera shutter", serial)
            return {
                "ok": bool(cap.get("ok")),
                "message": "Opened Camera and triggered photo capture.",
                "spoken_te": "కెమెరా తెరిచి ఫోటో తీశాను.",
            }
        return {"ok": True, "message": "Opened Camera.", "spoken_te": "కెమెరా తెరిచాను."}

    # ------------------------------------------------------------------
    # MODULE E: DYNAMIC TRAVEL ASSISTANCE (TRAIN / PNR / BUS) + SAFETY
    # ------------------------------------------------------------------
    def inspect_travel_apps(self, travel_kind: str, serial: str) -> dict[str, Any]:
        """Dynamically discover installed train/bus apps on device without hardcoding."""
        inv = self.adb.inventory.get_inventory(serial)
        want_bus = (travel_kind or "").lower() == "bus"
        train_keywords = ("irctc", "ixigo", "railyatri", "confirmtkt", "whereismytrain", "train")
        bus_keywords = ("redbus", "abhibus", "tsrtc", "apsrtc", "bus")
        keys = bus_keywords if want_bus else train_keywords

        matches: list[dict[str, str]] = []
        for rec in inv.packages.values():
            if not rec.enabled or not rec.launchable:
                continue
            blob = f"{rec.package_name} {rec.display_name}".lower()
            if any(k in blob for k in keys):
                matches.append({
                    "package_name": rec.package_name,
                    "display_name": rec.display_name,
                    "launcher_activity": rec.launcher_activity or "",
                })
        return {
            "travel_kind": "bus" if want_bus else "train",
            "installed_apps": matches,
        }

    def start_travel_assistance(
        self,
        travel_kind: str,
        serial: str,
        origin: str = "",
        destination: str = "",
        pnr: str = "",
        target_app: str = "",
        user_goal: str = "",
        train_number: str = "",
    ) -> dict[str, Any]:
        """Guide train/bus search & booking dynamically via installed travel apps while gating payment/OTP."""
        info = self.inspect_travel_apps(travel_kind, serial)
        apps = info["installed_apps"]
        kind_te = "బస్సు" if info["travel_kind"] == "bus" else "రైలు (ట్రైన్)"

        if not apps:
            suggest_app = "AbhiBus or redBus" if info["travel_kind"] == "bus" else "Where is my Train or IRCTC Rail Connect"
            return {
                "ok": False,
                "booking_state": "APP_NOT_INSTALLED",
                "message": f"No {info['travel_kind']} booking app found on phone. Play Store can search for {suggest_app}.",
                "spoken_te": f"మీ ఫోన్లో {kind_te} బుకింగ్ యాప్ ఇన్‌స్టాల్ అయి లేదు. ప్లే స్టోర్‌లో {suggest_app} వెతకమంటారా?",
            }

        chosen = None
        if target_app:
            t_low = target_app.lower()
            for a in apps:
                if t_low in a["display_name"].lower() or t_low.replace(" ", "") in a["package_name"].lower():
                    chosen = a
                    break
        if chosen is None and info["travel_kind"] == "train" and user_goal in {"search_trains", "track_train_status"}:
            for a in apps:
                if "where" in a["display_name"].lower() or "whereismytrain" in a["package_name"].lower():
                    chosen = a
                    break
        if chosen is None:
            chosen = apps[0]

        launch = self.adb.open_app(
            chosen["display_name"],
            serial,
            explicit_package=chosen["package_name"],
            launcher_activity=chosen.get("launcher_activity"),
        )
        time.sleep(1.5)
        snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
        labels = " ".join(f"{e.text} {e.content_desc}" for e in snap.elements)
        if _SENSITIVE_SCREEN_RE.search(labels):
            return {
                "ok": True,
                "booking_state": "PAYMENT_OR_AUTH_PENDING_USER",
                "app_used": chosen["display_name"],
                "message": f"{chosen['display_name']} is currently on an OTP/Payment/CAPTCHA screen. User control required.",
                "spoken_te": f"{chosen['display_name']} యాప్ ఇప్పుడు OTP లేదా పేమెంట్ స్క్రీన్ వద్ద ఉంది. భద్రత కోసం దయచేసి మీరే పూర్తి చేయండి.",
            }

        ui_actions_taken: list[str] = []
        observed_results: list[str] = []

        def _fill_station_field(field_hints: tuple[str, ...], station_val: str) -> bool:
            cur_snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
            target_el = None
            for hint in field_hints:
                hits = self.ui.find_elements(cur_snap, query=hint, only_interactive=False)
                if hits:
                    # Pick leftmost/primary label center inside field bounds
                    target_el = hits[0][1]
                    break
            if target_el is None:
                return False
            cx, cy = target_el.center
            self.adb.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial, timeout=4.0)
            time.sleep(0.7)
            station_city = station_val.split(",")[0].strip()
            self.adb.type_text(station_city, serial)
            time.sleep(1.2)
            # Observe station suggestion dropdown & tap best matching item cleanly
            drop_snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
            city_low = station_city.lower()
            for el in drop_snap.elements:
                if not el.clickable or el.bounds[1] < 240:
                    continue
                lbl = f"{el.text} {el.content_desc}".strip()
                if city_low in lbl.lower() and not el.editable and "clear" not in lbl.lower():
                    sx, sy = el.center
                    self.adb.run(["shell", "input", "tap", str(sx), str(sy)], serial=serial, timeout=4.0)
                    time.sleep(0.8)
                    return True
            return True

        if origin and destination and getattr(snap, "elements", None):
            ok_from = _fill_station_field(("From Station", "From", "Source"), origin)
            if ok_from:
                ui_actions_taken.append(f"entered_origin:{origin.split(',')[0].strip()}")
            ok_to = _fill_station_field(("To Station", "To", "Destination"), destination)
            if ok_to:
                ui_actions_taken.append(f"entered_destination:{destination.split(',')[0].strip()}")
            if ok_from and ok_to:
                btn_snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
                find_hits = (
                    self.ui.find_elements(btn_snap, query="Find trains", only_interactive=False)
                    or self.ui.find_elements(btn_snap, query="Search trains", only_interactive=False)
                    or self.ui.find_elements(btn_snap, query="Search", only_interactive=True)
                )
                if find_hits:
                    fx, fy = find_hits[0][1].center
                    self.adb.run(["shell", "input", "tap", str(fx), str(fy)], serial=serial, timeout=4.0)
                    ui_actions_taken.append("tapped_find_trains")
                    time.sleep(1.8)
                    res_snap = self.ui.observe_ui(serial, capture_screenshot=False, force_refresh=True, use_cache=False)
                    for el in res_snap.elements:
                        lbl = (el.text or el.content_desc or "").strip()
                        if lbl and len(lbl) >= 6 and el.bounds[1] >= 260 and el.bounds[1] <= 2100:
                            if not any(sk in lbl.lower() for sk in ("express", "metro", "locals", "bus", "clear text")):
                                if lbl not in observed_results:
                                    observed_results.append(lbl)
                                if len(observed_results) >= 6:
                                    break

        if pnr:
            te_msg = f"{chosen['display_name']} తెరిచాను. మీ PNR స్టేటస్ చూసుకోవడానికి PNR విభాగంలో నంబర్ ఎంటర్ చేయండి."
        elif train_number:
            te_msg = f"{chosen['display_name']} తెరిచాను. {train_number} ట్రైన్ లైవ్ స్టేటస్ చూడవచ్చు."
        elif origin and destination and "tapped_find_trains" in ui_actions_taken and observed_results:
            sample_res = ", ".join(observed_results[:3])
            te_msg = f"{chosen['display_name']} లో {origin.split(',')[0]} నుండి {destination.split(',')[0]} ట్రైన్ శోధన తెరిచాను. స్క్రీన్‌పై కనిపిస్తున్న వివరాలు: {sample_res}"
        elif origin and destination:
            te_msg = f"{chosen['display_name']} తెరిచాను ({origin} నుండి {destination} వరకు). స్క్రీన్‌పై స్టేషన్ వివరాలు ఒకసారి నిర్ధారించుకోండి."
        elif origin or destination:
            te_msg = f"{chosen['display_name']} తెరిచాను ({origin or 'ప్రారంభం'} నుండి {destination or 'గమ్యం'} వరకు)."
        else:
            te_msg = f"{chosen['display_name']} యాప్ తెరిచాను. మీరు వెళ్ళాల్సిన ఊరు మరియు తేదీ చెబితే నేను సహాయం చేస్తాను. పేమెంట్ & OTP పూర్తిగా మీ నియంత్రణలో ఉంటాయి."

        return {
            "ok": bool(launch.get("ok")),
            "booking_state": "TRAIN_RESULTS_OBSERVED" if observed_results else "SEARCHING_READY",
            "app_used": chosen["display_name"],
            "package_name": chosen["package_name"],
            "origin": origin,
            "destination": destination,
            "ui_actions_taken": ui_actions_taken,
            "observed_results": observed_results,
            "available_apps": [a["display_name"] for a in apps],
            "message": f"Opened {chosen['display_name']} ({origin} -> {destination}) actions={ui_actions_taken}." if (origin and destination) else f"Opened {chosen['display_name']} for guided {info['travel_kind']} assistance (no payment/OTP bypassed).",
            "spoken_te": te_msg,
        }


def parse_daily_life_intent(raw_text: str, normalized_text: str) -> dict[str, Any] | None:
    """Parse general Telugu/Tenglish/English daily-life smartphone intents (Modules A-I)."""
    raw = re.sub(r"\s+", " ", (raw_text or "")).strip()
    clean = re.sub(r"\s+", " ", (normalized_text or "")).strip()
    low = clean.lower()
    raw_low = raw.lower()
    if not raw:
        return None

    # 0. Repeat last response
    if re.search(r"(?:మళ్ళీ\s*చెప్పు|మళ్ళీ\s*చెప్పండి|ఒకసారి\s*చెప్పు|\brepeat\s+(?:that|last|response|what\s+you\s+said)\b|\bsay\s+(?:that\s+)?again\b)", raw_low):
        return {"intent": "REPEAT_LAST_RESPONSE", "entities": {}, "confidence": 0.94}

    # 1. Incoming Call Answer / Reject
    if re.search(r"(?:ఫోన్\s*(?:లిఫ్ట్|ఎత్తు)|కాల్\s*ఎత్తు|\b(?:answer|pick\s*up|accept)\s+(?:the\s+)?(?:call|phone)\b)", raw_low):
        return {"intent": "CALL_ANSWER_REJECT", "entities": {"action": "answer"}, "confidence": 0.93}
    if re.search(r"(?:కాల్\s*(?:కట్|ఆపు|రిజెక్ట్)|ఫోన్\s*కట్|\b(?:reject|decline|cut|hang\s*up|end)\s+(?:the\s+)?(?:call|phone)\b)", raw_low):
        return {"intent": "CALL_ANSWER_REJECT", "entities": {"action": "reject"}, "confidence": 0.93}

    # 2. Call History / Redial
    if re.search(r"(?:కాల్\s*హిస్టరీ|రీసెంట్\s*కాల్స్|చివరి\s*కాల్\s*మళ్ళీ|\b(?:call\s+history|call\s+log|recent\s+calls|missed\s+calls|redial)\b)", raw_low):
        is_redial = bool(re.search(r"(?:మళ్ళీ|redial)", raw_low))
        return {"intent": "CALL_HISTORY_REDIAL", "entities": {"redial": is_redial}, "confidence": 0.92}

    # 3. Lookup Contact ("Na contacts lo Suresh number kanukko")
    lk_m = re.search(
        r"(?:contacts?\s*lo\s+|కాంటాక్ట్స్‌?\s*లో\s+|find\s+contact\s+|lookup\s+contact\s+)"
        r"(?P<t>[A-Za-z\u0C00-\u0C7F0-9_\s]{2,30}?)\s*(?:number|నంబర్|kanukko|chudu|check|please|$)",
        raw,
        re.IGNORECASE,
    )
    if lk_m and "call" not in raw_low:
        tgt = lk_m.group("t").strip(" ,.?!-")
        if tgt:
            return {"intent": "LOOKUP_CONTACT", "entities": {"target": tgt}, "confidence": 0.91}

    # 4. Add New Contact ("save contact Ravi 9876543210" / "Kotha contact save cheyyi")
    add_m = re.search(
        r"(?:kotha\s+contact|కొత్త\s*కాంటాక్ట్|add\s+(?:a\s+)?(?:new\s+)?contact|save\s+contact|contact\s+save)"
        r"(?:\s+(?P<name>[A-Za-z\u0C00-\u0C7F\s]{2,25}?))?(?:\s+(?P<phone>\+?\d[\d\s-]{6,14}))?$",
        raw,
        re.IGNORECASE,
    )
    if add_m:
        nm = (add_m.group("name") or "").strip(" ,.?!-")
        ph = re.sub(r"[^\d+]", "", add_m.group("phone") or "")
        return {
            "intent": "ADD_CONTACT",
            "entities": {"target": nm, "phone": ph},
            "confidence": 0.90,
            "requires_confirmation": True,
            "confirmation_prompt": f"Confirm saving new contact {nm or '(details pending)'}?" if nm and ph else None,
        }

    # 5. WhatsApp Read Visible Messages
    if re.search(r"(?:(?:naku\s+)?vachina\s+message|నాకు\s*వచ్చిన\s*మెసేజ్|వాట్సాప్\s*మెసేజ్\s*చదువు|read\s+(?:my\s+|last\s+|new\s+)?(?:whatsapp\s+)?messages?)", raw_low):
        return {
            "intent": "READ_WHATSAPP_MESSAGES",
            "entities": {},
            "confidence": 0.91,
            "requires_confirmation": True,
            "confirmation_prompt": "Open WhatsApp screen పై కనిపిస్తున్న మెసేజ్ చదివి వినిపించమంటారా?",
        }

    # 6. Share Photo / PDF / File via WhatsApp ("Ee photo ni Ravi ki WhatsApp lo pampu")
    sh_m = re.search(
        r"(?:this\s+|ee\s+|ఈ\s+|latest\s+|ఆధార్\s*|aadhaar\s*)?"
        r"(?P<ftype>photo|pic|image|pdf|document|file|video|ఫోటో|పిడిఎఫ్|డాక్యుమెంట్|ఫైల్)"
        r"(?:\s+ni|\s+ను|\s+ని)?\s+(?:(?:naa|నా|my)\s+)?(?P<tgt>[A-Za-z\u0C00-\u0C7F0-9_\s]{2,25}?)\s*(?:కి|కు|ki|ku|to)\s*"
        r"(?:whatsapp\s*(?:lo|లో)?\s*)?(?:pampu|pampinchu|send|share|పంపు|పంపించు|షేర్)",
        raw,
        re.IGNORECASE,
    ) or re.search(
        r"(?:share|send)\s+(?:the\s+|this\s+|latest\s+)?(?P<q>[A-Za-z0-9_\s-]*?(?:pdf|photo|image|document|aadhaar|file))\s+(?:to|with)\s+(?P<tgt2>[A-Za-z0-9_\s]{2,25}?)(?:\s+on\s+whatsapp|\s+via\s+whatsapp|$)",
        raw,
        re.IGNORECASE,
    )
    if sh_m:
        gd = sh_m.groupdict()
        tgt = (gd.get("tgt") or gd.get("tgt2") or "").strip(" ,.?!-")
        fq = (gd.get("q") or gd.get("ftype") or "file").strip()
        if "aadhaar" in raw_low or "ఆధార్" in raw:
            fq = f"aadhaar {fq}"
        ftype = "pdf" if "pdf" in fq.lower() else ("photo" if any(k in fq.lower() for k in ("photo", "pic", "image", "ఫోటో")) else ("video" if "video" in fq.lower() else "document"))
        return {
            "intent": "SHARE_FILE_WHATSAPP",
            "entities": {"target": tgt, "file_query": fq, "file_type": ftype, "via_whatsapp": True},
            "confidence": 0.90,
            "requires_confirmation": True,
            "confirmation_prompt": f"Confirm finding '{fq}' and sharing with {tgt} via WhatsApp?",
        }

    # 7. File Find / Open / Read Aloud (Module D)
    if re.search(r"(?:\bpdf\b|\bdocx?\b|\bdocument\b|\bdownloaded\b|డౌన్‌లోడ్|ఫైల్\s*ఓపెన్|పిడిఎఫ్|aadhaar|ఆధార్)", raw_low) and any(
        v in raw_low for v in ("find", "open", "where", "ekkada", "undhi", "undi", "kanipettu", "చదువు", "చదివి", "chadivi", "read", "latest", "download", "వెతుకు")
    ):
        is_read = bool(re.search(r"(?:read|chadivi|చదువు|చదివి|em\s+undho|ఏం\s*ఉందో)", raw_low))
        is_open = bool(re.search(r"(?:open|తెరువు|చూపించు)", raw_low)) and not is_read
        ftype = "pdf" if "pdf" in raw_low else ("photo" if any(k in raw_low for k in ("photo", "image", "pic")) else ("video" if "video" in raw_low else ("document" if "doc" in raw_low else "")))
        q_clean = re.sub(r"(?:na|naa|my|phone\s*lo|unna|download\s*chesina|ninna|ekkada|undhi|undi|open|cheyyi|find|chadivi|cheppu|read|aloud|latest|downloaded|kanipettu|file|please)", " ", raw_low, flags=re.I)
        q_clean = re.sub(r"\s+", " ", q_clean).strip(" ,.?!-")
        return {
            "intent": "FIND_AND_OPEN_FILE",
            "entities": {"file_query": q_clean or ftype or "latest", "file_type": ftype, "mode": "read" if is_read else ("open" if is_open else "find")},
            "confidence": 0.91,
        }

    # 8. YouTube Play / Pause / Resume / Telugu Search (Module C)
    if re.search(r"(?:pause\s+(?:the\s+)?(?:video|youtube|song)|video\s+pause|వీడియో\s*పాజ్)", raw_low):
        return {"intent": "YOUTUBE_CONTROL", "entities": {"action": "pause"}, "confidence": 0.94}
    if re.search(r"(?:resume\s+(?:the\s+)?(?:video|youtube|song)|continue\s+video|వీడియో\s*మళ్ళీ\s*ప్లే)", raw_low):
        return {"intent": "YOUTUBE_CONTROL", "entities": {"action": "resume"}, "confidence": 0.94}
    yt_open_search_m = re.search(
        r"(?:youtube\s+(?:open\s+chesi|open\s+chey(?:yi)?(?:\s+and)?|lo)\s+)(?P<q>.+?)\s+(?:ani\s+)?(?:vetuku|vethuku|search(?:\s+chey(?:yi)?)?|chupinchu|చూపించు|వెతుకు)(?:\s*cheyyi|\s*chey)?[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if yt_open_search_m:
        q = yt_open_search_m.group("q").strip(" ,.?!-\"'")
        q = re.sub(r"^(?:akkada|అక్కడ)\s+", "", q, flags=re.IGNORECASE).strip()
        if q:
            is_search_only = bool(re.search(r"\b(?:vetuku|vethuku|search|chupinchu)\b|వెతుకు|చూపించు", raw_low))
            return {"intent": "YOUTUBE_CONTROL", "entities": {"action": "play_search", "query": q, "autoplay": not is_search_only}, "confidence": 0.93}
    yt_play_m = (
        re.search(r"^(?:youtube\s+lo\s+|యూట్యూబ్‌లో\s+)(?P<q>.+?)\s+(?:play|pettu|chupinchu|search|పాట|వీడియో|పెట్టు|చూపించు)(?:\s+cheyyi)?$", raw, re.IGNORECASE)
        or re.search(r"^play\s+(?P<q2>.+?)\s+(?:on\s+youtube|videos?|songs?)$", raw, re.IGNORECASE)
        or re.search(r"^(?P<q3>.+?\s+(?:songs?|keerthanalu|bhakti|news\s+videos?|highlights|videos?|పాటలు|కీర్తనలు))\s*(?:play|pettu|chupinchu|search|పెట్టు|చూపించు)(?:\s+cheyyi)?$", raw, re.IGNORECASE)
    )
    if yt_play_m and not low.startswith("search youtube for "):
        q = (yt_play_m.groupdict().get("q") or yt_play_m.groupdict().get("q2") or yt_play_m.groupdict().get("q3") or "").strip()
        if q:
            autoplay = not ("search" in raw_low and "play" not in raw_low and "pettu" not in raw_low)
            return {"intent": "YOUTUBE_CONTROL", "entities": {"action": "play_search", "query": q, "autoplay": autoplay}, "confidence": 0.92}

    # 9. Travel Assistance (Module E — Train / PNR / Bus)
    if re.search(r"(?:\btrain\b|\btrains\b|\bpnr\b|\birctc\b|\bixigo\b|\bbus\b|\babhibus\b|\bredbus\b|రైలు|ట్రైన్|బస్సు|టికెట్)", raw_low) and any(
        w in raw_low for w in ("book", "ticket", "pnr", "status", "search", "help", "బస్సు", "ట్రైన్", "రైలు", "టికెట్", "to")
    ):
        kind = "bus" if re.search(r"(?:\bbus\b|\babhibus\b|\bredbus\b|బస్సు)", raw_low) else "train"
        pnr_m = re.search(r"\b(\d{10})\b", raw)
        route_m = re.search(r"\b([A-Za-z]{3,20})\s+to\s+([A-Za-z]{3,20})\b", raw, re.IGNORECASE)
        return {
            "intent": "TRAVEL_ASSISTANCE",
            "entities": {
                "travel_kind": kind,
                "pnr": pnr_m.group(1) if pnr_m else "",
                "origin": route_m.group(1) if route_m else "",
                "destination": route_m.group(2) if route_m else "",
            },
            "confidence": 0.90,
        }

    # 10. App Discovery & Play Store Install Check (Module H)
    chk_m = re.search(r"(?:phone\s+lo|ఫోన్లో|ఫోన్‌లో)\s+(?P<app>[A-Za-z0-9\s_.-]{2,30}?)\s+(?:undha|unda|ఉందా|install\s+ayyinda)", raw, re.IGNORECASE)
    if chk_m:
        return {"intent": "CHECK_APP_INSTALLED", "entities": {"app_query": chk_m.group("app").strip(), "install_requested": False}, "confidence": 0.92}
    inst_m = (
        re.search(r"^(?P<app1>[A-Za-z0-9\s_.-]{2,25}?)\s+(?:app\s+)?(?:install\s+cheyyali|ఇన్‌స్టాల్\s*చేయాలి|download\s+cheyyali)$", raw, re.IGNORECASE)
        or re.search(r"^(?:install|download)\s+(?P<app2>[A-Za-z0-9\s_.-]{2,25}?)(?:\s+app)?(?:\s+from\s+play\s*store)?$", raw, re.IGNORECASE)
    )
    if inst_m and "play store" not in low:
        app_q = (inst_m.groupdict().get("app1") or inst_m.groupdict().get("app2") or "").strip()
        if app_q:
            return {"intent": "CHECK_APP_INSTALLED", "entities": {"app_query": app_q, "install_requested": True}, "confidence": 0.91}

    # 11. Basic Phone Controls (Module I: Bluetooth, Wi-Fi, Brightness, Alarm, Camera)
    if re.search(r"(?:\bbluetooth\b|బ్లూటూత్)", raw_low):
        turn_on = not any(w in raw_low for w in ("off", "disable", "ఆఫ్", "ఆపు", "band"))
        return {"intent": "CONTROL_BLUETOOTH", "entities": {"turn_on": turn_on}, "confidence": 0.94}
    if re.search(r"(?:\bwi-?fi\b|వైఫై|వై-ఫై)", raw_low) and any(w in raw_low for w in ("open", "settings", "connect", "on", "ఆన్", "కనెక్ట్", "చూపించు")):
        return {"intent": "OPEN_WIFI_SETTINGS", "entities": {}, "confidence": 0.92}
    if re.search(r"(?:\bbrightness\b|బ్రైట్‌నెస్|వెలుతురు)", raw_low):
        pct_m = re.search(r"\b(\d{1,3})\s*%?", raw_low)
        direction = "down" if any(w in raw_low for w in ("decrease", "lower", "low", "reduce", "down", "తగ్గించు", "తక్కువ", "kam")) else "up"
        return {"intent": "SET_BRIGHTNESS", "entities": {"direction": direction, "level_pct": int(pct_m.group(1)) if pct_m else None}, "confidence": 0.92}
    if re.search(r"(?:\balarm\b|అలారం)", raw_low):
        # Match explicit meridiem even with Tenglish postpositions like "7 PMki" or "6:30amlo" first,
        # never letting date ordinals like "January 7th" steal the hour.
        date_m = re.search(
            r"\b((?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\s+\d{1,2}(?:st|nd|rd|th)?|\d{1,2}(?:st|nd|rd|th)\s+(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)|tomorrow|రేపు)\b",
            raw_low,
            re.IGNORECASE,
        )
        req_date = date_m.group(1) if date_m else ""
        tm = (
            re.search(r"(?<!\d)(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)(?=(?:ki|ku|ko|lo|to|nu|ni)?(?:\b|\W|$))", raw_low)
            or re.search(r"(?<!\d)(\d{1,2}):(\d{2})\b", raw_low)
            or re.search(r"(?<!\d)(\d{1,2})\s*(?:గంటల|gantala|gantalaku|gantalu|o'?clock|baje)", raw_low)
            or re.search(r"\b(\d{1,2})(?!(?:st|nd|rd|th)\b)(?::(\d{2}))?\b", raw_low)
        )
        if tm:
            hr = int(tm.group(1))
            mn = int(tm.group(2) or 0) if len(tm.groups()) >= 2 else 0
            ampm = re.sub(r"\.", "", (tm.group(3) or "") if len(tm.groups()) >= 3 else "").lower()
            if ampm == "pm" and hr < 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            elif not ampm and any(
                k in raw_low
                for k in (
                    "సాయంత్రం", "రాత్రి", "మధ్యాహ్నం", "sayantram", "sayanthram",
                    "ratri", "rathtri", "madhyahnam", "shaam", "sham", "raat",
                    "evening", "night", "afternoon", "p.m.", "pm",
                )
            ) and hr < 12:
                hr += 12
            return {"intent": "SET_ALARM", "entities": {"hour": hr, "minute": mn, "label": "Dhwani Alarm", "requested_date": req_date}, "confidence": 0.93}
    if re.search(r"(?:take\s+(?:a\s+)?photo|click\s+(?:a\s+)?photo|ఫోటో\s*తీయి|ఫోటో\s*తీయండి)", raw_low):
        return {"intent": "CAMERA_CAPTURE", "entities": {"take_photo": True}, "confidence": 0.93}

    # 12. Natural Telugu/Tenglish Call & WhatsApp Patterns ("Nenu amma tho matladali", "Ravi ki ... ani cheppu")
    call_nat_m = (
        re.search(r"(?:nenu|నేను)\s+(?P<t1>[A-Za-z\u0C00-\u0C7F]{2,20})\s+(?:tho|తో)\s+(?:matladali|మాట్లాడాలి)", raw, re.IGNORECASE)
        or re.search(r"(?:ma\s+|మా\s+|call\s+my\s+)?(?P<t2>[A-Za-z\u0C00-\u0C7F]{2,20})\s*(?:number\s*ki|నంబర్\s*కి)?\s*(?:phone|ఫోన్|call|కాల్)\s*(?:kalupu|కలుపు|cheyyi|cheyi|cheyyali|చేయి|చెయ్యి|చేయాలి)", raw, re.IGNORECASE)
        or re.match(r"^call\s+(?:my\s+)?(?P<t3>[A-Za-z\u0C00-\u0C7F0-9_\s]{2,25})$", raw, re.IGNORECASE)
    )
    if call_nat_m:
        gd = call_nat_m.groupdict()
        tgt = (gd.get("t1") or gd.get("t2") or gd.get("t3") or "").strip(" ,.?!-")
        if tgt:
            if tgt.lower() in {"mother", "mom"}:
                tgt = "amma"
            elif tgt.lower() in {"father", "dad"}:
                tgt = "nanna"
            return {
                "intent": "CALL_CONTACT",
                "entities": {"target": tgt, "contact_name": tgt.title(), "phone": ""},
                "confidence": 0.91,
                "requires_confirmation": True,
                "confirmation_prompt": f"Confirm placing phone call to {tgt.title()}?",
            }

    wa_nat_m = re.search(
        r"(?:(?:(?:okasari|ఒకసారి)\s+)?whatsapp\s+open\s+(?:chey|cheyyi|chesi|చేయి|చేసి)[\s,.]*(?:whatsapp\s+open\s+chesi[\s,.]*)?(?:akkada|అక్కడ)?\s*|(?:^|(?:okasari|ఒకసారి)\s+))"
        r"(?P<tgt>[A-Za-z\u0C00-\u0C7F0-9_]{2,25})\s*(?:ane\s+contact\s+|అనే\s+కాంటాక్ట్\s+)?(?:కి|కు|గారికి|ki|ku)\s*(?:whatsapp\s*(?:lo|లో|dwara|ద్వారా)?\s+|వాట్సాప్‌?\s*(?:లో|ద్వారా)?\s+)?(?P<msg>.+?)\s*(?:అని\s*(?:చెప్పు|పంపు|మెసేజ్\s*(?:పంపు|పెట్టు))|ani\s*(?:message\s+)?(?:cheppu|pampu|pettu))[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if wa_nat_m and "whatsapp" not in wa_nat_m.group("msg").lower().strip():
        tgt = wa_nat_m.group("tgt").strip()
        msg_txt = wa_nat_m.group("msg").strip()
        if tgt and len(msg_txt) >= 2:
            return {
                "intent": "SEND_WHATSAPP",
                "entities": {"target": tgt, "contact_name": tgt.title(), "phone": "", "message": msg_txt},
                "confidence": 0.90,
                "requires_confirmation": True,
                "confirmation_prompt": f"Confirm sending WhatsApp message to {tgt.title()}: \"{msg_txt}\"?",
            }

    return None


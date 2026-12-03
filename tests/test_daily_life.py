"""Comprehensive tests for Dhwani Daily-Life Real-World Essentials (Modules A-I)."""

from __future__ import annotations

from types import SimpleNamespace
import pytest

from dhwani.adb_service import ADBResult, ADBService
from dhwani.capabilities import CAPABILITY_REGISTRY, get_capability_matrix
from dhwani.daily_workflows import DailyWorkflowCoordinator, parse_daily_life_intent
from dhwani.dialogue_state import DialogueStateManager, PreferenceMemoryStore
from dhwani.intent import extract_intent
from dhwani.language import detect_language, normalize_command
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.ui_engine import UIElement
import web_ui


class _FakeDailyADB(ADBService):
    """Fake ADBService preserving ADBService type inheritance for WhatsApp verified flow."""

    def __init__(self):
        super().__init__(adb_bin="adb")
        self.calls: list[list[str]] = []

    def resolve_target_device(self, serial=None):
        return True, (serial or "RZGL52YX8DD"), "Ready"

    def run(self, args, serial=None, timeout=4.0):
        self.calls.append(list(args))
        cmd = " ".join(args)
        if "content://call_log/calls" in cmd:
            return ADBResult(True, 0, "Row: 0 name=Amma, number=+919876543210, type=2", "", None, "OK", args)
        if "content://media/external/file" in cmd:
            return ADBResult(
                True,
                0,
                "Row: 0 _id=101, _display_name=Aadhaar_Card.pdf, mime_type=application/pdf, _data=/sdcard/Download/Aadhaar_Card.pdf, _size=102400",
                "",
                None,
                "OK",
                args,
            )
        if "dumpsys media_session" in cmd:
            return ADBResult(
                True,
                0,
                "package=com.google.android.youtube\nstate=PlaybackState {state=PLAYING(3)}",
                "",
                None,
                "OK",
                args,
            )
        if "bluetooth_on" in cmd:
            return ADBResult(True, 0, "1", "", None, "OK", args)
        if "screen_brightness" in cmd and "get" in cmd:
            return ADBResult(True, 0, "120", "", None, "OK", args)
        return ADBResult(True, 0, "Starting: Intent", "", None, "OK", args)

    def send_keyevent(self, keycode, label, serial):
        self.calls.append(["shell", "input", "keyevent", str(keycode)])
        return {"ok": True, "message": f"Keyevent {label}"}

    def call_contact(self, target_name, phone, serial):
        return {"ok": True, "message": f"Initiated call to {target_name}."}


def test_capability_registry_covers_all_modules():
    matrix = get_capability_matrix()
    ids = {c["capability_id"] for c in matrix}
    assert {
        "CALL_CONTACT",
        "SEND_WHATSAPP",
        "READ_WHATSAPP_MESSAGES",
        "SHARE_FILE_WHATSAPP",
        "YOUTUBE_CONTROL",
        "FIND_AND_OPEN_FILE",
        "TRAVEL_ASSISTANCE",
        "MAPS_NAVIGATION",
        "GENERAL_QA_AND_TRANSLATION",
        "APP_DISCOVERY_AND_PLAY_STORE",
        "DEVICE_CONTROLS_AND_ALARMS",
    }.issubset(ids)
    assert CAPABILITY_REGISTRY["TRAVEL_ASSISTANCE"].requires_confirmation is True
    assert CAPABILITY_REGISTRY["TRAVEL_ASSISTANCE"].risk_level == "HIGH"


def test_natural_telugu_intent_variations_across_modules():
    # Module A: 4 natural variations of phone calling
    for phrase in [
        "Amma ki phone cheyyi",
        "Nenu amma tho matladali",
        "Ma amma phone kalupu",
        "Call my mother",
    ]:
        det = detect_language(phrase)
        norm = normalize_command(phrase, det)
        intent = extract_intent("t1", det, norm)
        assert intent.intent == "CALL_CONTACT", f"Failed for: {phrase}"

    # Module A: lookup / history / answer
    assert parse_daily_life_intent("Na contacts lo Suresh number kanukko", "")["intent"] == "LOOKUP_CONTACT"
    assert parse_daily_life_intent("చివరి కాల్ మళ్ళీ చేయి", "")["intent"] == "CALL_HISTORY_REDIAL"
    assert parse_daily_life_intent("ఫోన్ లిఫ్ట్ చేయి", "")["entities"]["action"] == "answer"

    # Module B: WhatsApp read & colloquial Telugu send
    assert parse_daily_life_intent("Naku vachina message chadivi vinipinchu", "")["intent"] == "READ_WHATSAPP_MESSAGES"
    wa_col = parse_daily_life_intent("Ravi ki nenu college ki vastunnanu ani cheppu", "")
    assert wa_col["intent"] == "SEND_WHATSAPP"
    assert wa_col["entities"]["target"].lower() == "ravi"

    # Module C: YouTube songs / devotional / pause / resume
    yt1 = parse_daily_life_intent("Annamayya keerthanalu play cheyyi", "")
    assert yt1["intent"] == "YOUTUBE_CONTROL"
    assert yt1["entities"]["autoplay"] is True
    assert parse_daily_life_intent("Ee video pause cheyyi", "")["entities"]["action"] == "pause"

    # Module D: Find & share PDF/photo
    f1 = parse_daily_life_intent("Na Aadhaar PDF ekkada undhi?", "")
    assert f1["intent"] == "FIND_AND_OPEN_FILE"
    assert f1["entities"]["file_type"] == "pdf"
    sh1 = parse_daily_life_intent("Ee photo ni Ravi ki WhatsApp lo pampu", "")
    assert sh1["intent"] == "SHARE_FILE_WHATSAPP"
    assert sh1["entities"]["target"].lower() == "ravi"

    # Module E: Train / Bus travel
    tr1 = parse_daily_life_intent("Train ticket book cheyyadaniki help cheyyi", "")
    assert tr1["intent"] == "TRAVEL_ASSISTANCE"
    assert tr1["entities"]["travel_kind"] == "train"

    # Module H: App availability & install
    chk1 = parse_daily_life_intent("Phone lo YouTube undha?", "")
    assert chk1["intent"] == "CHECK_APP_INSTALLED"
    assert chk1["entities"]["install_requested"] is False
    inst1 = parse_daily_life_intent("IRCTC app install cheyyali", "")
    assert inst1["intent"] == "CHECK_APP_INSTALLED"
    assert inst1["entities"]["install_requested"] is True

    # Module I: Controls
    assert parse_daily_life_intent("Bluetooth on cheyyi", "")["intent"] == "CONTROL_BLUETOOTH"
    assert parse_daily_life_intent("Set alarm 6:30 am", "")["intent"] == "SET_ALARM"
    assert parse_daily_life_intent("Brightness తగ్గించు", "")["entities"]["direction"] == "down"
    assert parse_daily_life_intent("మళ్ళీ చెప్పు", "")["intent"] == "REPEAT_LAST_RESPONSE"


def test_ambiguous_contact_disambiguation_and_whatsapp_verification(tmp_path):
    fake_adb = _FakeDailyADB()
    mem = MemoryStore(filepath=tmp_path / "mem.json")
    mem.save_contact("Suresh Kumar", "+919876543211")
    mem.save_contact("Suresh Reddy", "+919876543222")

    pipeline = DhwaniPipeline(
        adb_service=fake_adb,
        memory_store=mem,
        pending_store=PendingActionStore(filepath=tmp_path / "pend.json"),
        dialogue_manager=DialogueStateManager(),
        preference_store=PreferenceMemoryStore(),
    )

    # Ambiguous Suresh call -> asks user which Suresh!
    r1 = pipeline.process_turn("Suresh ki call cheyyi", conversation_id="dl-1")
    assert r1["status"] == "waiting_for_confirmation"
    assert "Suresh Kumar" in r1["message"] and "Suresh Reddy" in r1["message"]

    # User picks "Reddy" -> narrows to Suresh Reddy -> asks final call confirmation!
    r2 = pipeline.process_turn("Reddy", conversation_id="dl-1")
    assert r2["status"] == "waiting_for_confirmation"
    assert "Suresh Reddy" in r2["message"]

    # Confirm Yes -> dials Suresh Reddy!
    r3 = pipeline.process_turn("అవును", conversation_id="dl-1")
    assert r3["status"] == "completed"
    assert "Suresh Reddy" in r3["message"]


def test_whatsapp_verified_distinguishes_drafted_vs_sent_vs_delivered(tmp_path):
    fake_adb = _FakeDailyADB()
    mem = MemoryStore(filepath=tmp_path / "mem.json")

    def _el(txt="", desc="", rid="", click=False, bounds=(100, 1200, 900, 1300)):
        return UIElement(0, txt, desc, rid, "android.view.View", "com.whatsapp", bounds, click, False, False, False, True, False, False, (500, 1250))

    # Simulate Send button visible pre-tap, then "Delivered" post-tap
    snaps = [
        [_el(desc="Send", rid="com.whatsapp:id/send", click=True)],
        [_el(txt="Hello Amma", desc="Hello Amma Delivered", click=False)],
    ]
    idx = {"i": 0}

    class _FakeUI:
        def observe_ui(self, serial, capture_screenshot=False, force_refresh=True, use_cache=False):
            els = snaps[min(idx["i"], len(snaps) - 1)]
            idx["i"] += 1
            return SimpleNamespace(foreground_package="com.whatsapp", elements=els, hierarchy_available=True)

        @staticmethod
        def find_elements(snap, query="", only_interactive=False):
            return [(1.0, e) for e in snap.elements if "send" in (e.content_desc or "").lower()]

    coord = DailyWorkflowCoordinator(fake_adb, _FakeUI(), mem)
    res_deliv = coord.send_whatsapp_verified("Amma", "9876543210", "Hello Amma", "RZGL52YX8DD")
    assert res_deliv["ok"] is True
    assert res_deliv["delivery_state"] == "delivered"

    # Simulate drafted only (Send button still active post-tap!)
    idx["i"] = 0
    snaps[1] = [_el(desc="Send", rid="com.whatsapp:id/send", click=True)]
    res_draft = coord.send_whatsapp_verified("Amma", "9876543210", "Hello Amma", "RZGL52YX8DD")
    assert res_draft["ok"] is False
    assert res_draft["delivery_state"] == "drafted"


def test_repeat_last_response_and_capabilities_endpoint(tmp_path):
    fake_adb = _FakeDailyADB()
    pipeline = DhwaniPipeline(
        adb_service=fake_adb,
        memory_store=MemoryStore(filepath=tmp_path / "mem.json"),
        pending_store=PendingActionStore(filepath=tmp_path / "pend.json"),
        dialogue_manager=DialogueStateManager(),
        preference_store=PreferenceMemoryStore(),
    )
    t1 = pipeline.process_turn("Bluetooth on cheyyi", conversation_id="rep-1")
    assert t1["status"] == "completed"
    t2 = pipeline.process_turn("మళ్ళీ చెప్పు", conversation_id="rep-1")
    assert t2["status"] == "chat"
    assert t1["conversational_reply"] == t2["conversational_reply"]

    client = web_ui.app.test_client()
    resp = client.get("/api/capabilities")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["count"] >= 11

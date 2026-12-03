"""Semantic Generalization, Context Retention & Routing Evaluation Tests for Dhwani."""

from __future__ import annotations

import pytest

from dhwani.adb_service import ADBResult, ADBService
from dhwani.dialogue_state import DialogueStateManager, PreferenceMemoryStore
from dhwani.intent import extract_intent
from dhwani.language import detect_language, normalize_command
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.semantic_understanding import (
    extract_app_mentions,
    extract_route_endpoints,
    understand_request,
)


_SAMPLE_INVENTORY = [
    {"display_name": "Where is my Train", "package_name": "com.whereismytrain.android", "aliases": ["Where is my Train"]},
    {"display_name": "IRCTC Rail Connect", "package_name": "cris.org.in.prs.ima", "aliases": ["IRCTC Rail Connect", "IRCTC"]},
    {"display_name": "ixigo Trains", "package_name": "com.ixigo.train.ixitrain", "aliases": ["ixigo"]},
    {"display_name": "redBus", "package_name": "in.redbus.android", "aliases": ["redBus"]},
    {"display_name": "YouTube", "package_name": "com.google.android.youtube", "aliases": ["YouTube"]},
    {"display_name": "WhatsApp", "package_name": "com.whatsapp", "aliases": ["WhatsApp"]},
    {"display_name": "Maps", "package_name": "com.google.android.apps.maps", "aliases": ["Google Maps", "Maps"]},
]


class _FakeSemanticADB(ADBService):
    def __init__(self):
        super().__init__(adb_bin="adb")
        self.launched_packages: list[str] = []

    def resolve_target_device(self, serial=None):
        return True, (serial or "RZGL52YX8DD"), "Ready"

    def run(self, args, serial=None, timeout=4.0):
        cmd = " ".join(args)
        if "==ENABLED==" in cmd:
            out = "\n".join([
                "==ENABLED==",
                "package:com.whereismytrain.android",
                "package:com.google.android.youtube",
                "package:com.google.android.apps.maps",
                "package:com.whatsapp",
                "package:in.redbus.android",
                "==DISABLED==",
                "==SYSTEM==",
                "==THIRD==",
                "package:com.whereismytrain.android",
                "==LAUNCHER==",
                "com.whereismytrain.android/com.whereismytrain.activity.MainActivity",
                "com.google.android.youtube/com.google.android.youtube.HomeActivity",
                "com.google.android.apps.maps/com.google.android.maps.MapsActivity",
            ])
            return ADBResult(True, 0, out, "", None, "OK", args)
        if "am start" in cmd:
            self.launched_packages.append(cmd)
            return ADBResult(True, 0, "Starting: Intent", "", None, "OK", args)
        if "dumpsys activity activities" in cmd:
            return ADBResult(True, 0, "topResumedActivity=ActivityRecord{u0 com.whereismytrain.android/.MainActivity}", "", None, "OK", args)
        if "content://media/external/file" in cmd:
            return ADBResult(True, 0, "Row: 0 _id=55, _display_name=Degree_Certificate.pdf, mime_type=application/pdf, _data=/sdcard/Download/Degree_Certificate.pdf, _size=95000", "", None, "OK", args)
        return ADBResult(True, 0, "OK", "", None, "OK", args)


def test_app_span_prevents_google_maps_keyword_hijack():
    cases = [
        ("Open Where Is My Train and search trains from Cherlapally, Telangana to Palakollu, Andhra Pradesh.", "TRAVEL_ASSISTANCE", "Cherlapally, Telangana", "Palakollu, Andhra Pradesh"),
        ("Where Is My Train open chesi Cherlapally nunchi Palakollu ki trains choodu.", "TRAVEL_ASSISTANCE", "Cherlapally", "Palakollu"),
    ]
    for txt, exp_intent, exp_orig, exp_dest in cases:
        det = detect_language(txt)
        norm = normalize_command(txt, det)
        intent = extract_intent("s1", det, norm, inventory_catalog=_SAMPLE_INVENTORY)
        assert intent.intent == exp_intent, f"{txt} -> {intent.intent}"
        assert intent.intent != "SEARCH_MAPS_PLACE"
        assert intent.entities["target_application"] == "Where is my Train"
        assert intent.entities["origin"] == exp_orig
        assert intent.entities["destination"] == exp_dest
        assert len(intent.entities["sub_tasks"]) == 2

    # App-only launch
    det2 = detect_language("Where Is My Train open cheyyi.")
    norm2 = normalize_command("Where Is My Train open cheyyi.", det2)
    int2 = extract_intent("s2", det2, norm2, inventory_catalog=_SAMPLE_INVENTORY)
    assert int2.intent == "OPEN_APP"
    assert int2.entities["app_name"] == "Where is my Train"


def test_word_where_disambiguates_across_five_domains():
    # 1. App name with "Where"
    u1 = understand_request("Where Is My Train open cheyyi.", inventory_catalog=_SAMPLE_INVENTORY)
    assert u1.user_goal == "open_application" and u1.target_application == "Where is my Train"

    # 2. Live train running status (clarifies missing train number/name cleanly!)
    u2 = understand_request("Train ekkada undho telusukovali.", inventory_catalog=_SAMPLE_INVENTORY)
    assert u2.domain == "railway" and u2.operation == "track"
    assert u2.requires_clarification is True
    assert "train_number_or_name" in u2.missing_information

    # 3. Physical station navigation -> Maps!
    u3 = understand_request("Railway station ki route chupinchu.", inventory_catalog=_SAMPLE_INVENTORY)
    assert u3.domain == "navigation" and u3.target_application == "Maps"

    # 4. File location ("Where did I download..." / "Na certificate ekkada undo choodu.")
    u4 = understand_request("Na certificate ekkada undo choodu.", inventory_catalog=_SAMPLE_INVENTORY)
    assert u4.domain == "files" and u4.suggested_intent == "FIND_AND_OPEN_FILE"

    # 5. Missing file-share recipient
    u5 = understand_request("Ee document share cheyyali.", inventory_catalog=_SAMPLE_INVENTORY)
    assert u5.domain == "files" and u5.operation == "share" and u5.requires_clarification is True
    assert "recipient" in u5.missing_information


def test_multiturn_travel_slots_and_entity_correction(tmp_path, monkeypatch):
    monkeypatch.setenv("DHWANI_DISABLE_LLM", "1")
    adb = _FakeSemanticADB()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(filepath=tmp_path / "m.json"),
        pending_store=PendingActionStore(filepath=tmp_path / "p.json"),
        dialogue_manager=DialogueStateManager(),
        preference_store=PreferenceMemoryStore(),
    )

    # Turn 1: Incomplete travel goal
    t1 = pipe.process_turn("Naaku Palakollu vellali.", conversation_id="sem-conv-1")
    assert t1["status"] == "clarification_needed"
    assert "Palakollu" in t1["conversational_reply"]

    # Turn 2: Confirm train travel -> asks origin!
    t2 = pipe.process_turn("Avunu", conversation_id="sem-conv-1")
    assert t2["status"] == "clarification_needed"

    # Turn 3: Correction before finishing ("Palakollu kaadu, Vijayawada") -> preserves slot state!
    t3 = pipe.process_turn("Destination Palakollu kaadu, Vijayawada", conversation_id="sem-conv-1")
    assert t3["status"] == "clarification_needed"
    assert "Vijayawada" in t3["conversational_reply"]

    # Turn 4: Provide origin -> executes train search for Cherlapally -> Vijayawada!
    t4 = pipe.process_turn("Cherlapally", conversation_id="sem-conv-1")
    assert t4["intent"]["intent"] == "TRAVEL_ASSISTANCE"
    assert t4["intent"]["entities"]["origin"] == "Cherlapally"
    assert t4["intent"]["entities"]["destination"] == "Vijayawada"


def test_unseen_paraphrase_generalization():
    # Unseen paraphrases not listed verbatim during rule writing
    unseen_cases = [
        ("Please find trains between Secunderabad and Visakhapatnam using Where is my Train", "TRAVEL_ASSISTANCE"),
        ("Which train goes to Tirupati?", "TRAVEL_ASSISTANCE"),
        ("Tell me live status of 12728 train", "TRAVEL_ASSISTANCE"),
        ("YouTube open chesi devotional songs play cheyyi.", "YOUTUBE_CONTROL"),
        ("Check if my marksheet document is in downloads", "FIND_AND_OPEN_FILE"),
    ]
    for txt, expected_intent in unseen_cases:
        det = detect_language(txt)
        norm = normalize_command(txt, det)
        it = extract_intent("gen", det, norm, inventory_catalog=_SAMPLE_INVENTORY)
        assert it.intent == expected_intent, f"Paraphrase mismatch for '{txt}': got {it.intent}"

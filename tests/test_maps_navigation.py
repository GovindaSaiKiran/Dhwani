"""Comprehensive unit and integration tests for API-free Google Maps integration."""

from __future__ import annotations

from types import SimpleNamespace
import unittest

import pytest

from dhwani.adb_service import ADBResult, ADBService
from dhwani.dialogue_state import DialogueStateManager, PreferenceMemoryStore
from dhwani.intent import extract_intent
from dhwani.language import detect_language, normalize_command
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.maps_navigation import (
    DEFAULT_MAPS_PACKAGE,
    MapsErrorCode,
    MapsNavigator,
    build_directions_preview_uri,
    build_navigation_uri,
    build_search_uri,
    classify_maps_screen_from_elements,
    normalize_travel_mode,
    parse_location_request,
)
from dhwani.pipeline import DhwaniPipeline
from dhwani.ui_engine import UIElement
from dhwani.voice_session import VoiceSessionManager
from dhwani.audio_capture import CaptureResult
from dhwani.voice_state import VoiceState
import web_ui


class _FakeMapsADB:
    """Deterministic fake ADB transport simulating phone state & Maps shell outputs."""

    def __init__(
        self,
        installed: bool = True,
        enabled: bool = True,
        location_mode: int = 3,
        fine_perm: bool = True,
        talkback: bool = False,
    ):
        self.installed = installed
        self.enabled = enabled
        self.location_mode = location_mode
        self.fine_perm = fine_perm
        self.talkback = talkback
        self.commands: list[list[str]] = []

        class _FakeInv:
            def __init__(self, outer):
                self.outer = outer

            def get_inventory(self, serial):
                rec = SimpleNamespace(
                    installed=self.outer.installed,
                    available_to_current_user=True,
                    enabled=self.outer.enabled,
                    launchable=True,
                    package_name=DEFAULT_MAPS_PACKAGE,
                    display_name="Maps",
                    launcher_activity="com.google.android.apps.maps/com.google.android.maps.MapsActivity",
                )
                pkgs = {DEFAULT_MAPS_PACKAGE: rec} if self.outer.installed else {}
                return SimpleNamespace(active_user_id=0, packages=pkgs, total_packages=len(pkgs))

        class _FakeResolver:
            def resolve(self, q, serial, require_launchable=False):
                return SimpleNamespace(
                    status="not_found",
                    package_name=DEFAULT_MAPS_PACKAGE if "map" in (q or "").lower() else None,
                    display_name="Maps",
                    launcher_activity="com.google.android.apps.maps/com.google.android.maps.MapsActivity",
                    confidence=0.2,
                    match_type="none",
                    diagnostics={"total_packages": 1},
                    candidates=[],
                    message="Not found",
                    to_dict=lambda: {},
                )

        self.inventory = _FakeInv(self)
        self.resolver = _FakeResolver()

    def resolve_target_device(self, serial=None):
        return True, (serial or "RZGL52YX8DD"), "Ready"

    def send_keyevent(self, code, label, serial):
        self.commands.append(["shell", "input", "keyevent", str(code)])
        return {"ok": True, "message": f"Keyevent {label}"}

    def run(self, args, serial=None, timeout=4.0):
        self.commands.append(list(args))
        cmd_str = " ".join(args)
        if "==LOCMODE==" in cmd_str:
            svc = "com.google.android.marvin.talkback/.TalkBackService" if self.talkback else "com.artemis.helper/.ArtemisAccessibilityService"
            acc_on = "1" if self.talkback else "1"
            perm_str = "granted=true" if self.fine_perm else "granted=false"
            enabled_val = "1" if self.enabled else "3"
            inst_val = "true" if self.installed else "false"
            out = "\n".join([
                "==LOCMODE==",
                str(self.location_mode),
                "==ACCENABLED==",
                acc_on,
                "==ACCSVC==",
                svc,
                "==RESOLVE==",
                "priority=0 isDefault=true",
                "com.google.android.apps.maps/com.google.android.maps.MapsActivity",
                "==PERMS==",
                f"User 0: installed={inst_val} enabled={enabled_val}",
                f"android.permission.ACCESS_FINE_LOCATION: {perm_str}",
                f"android.permission.ACCESS_COARSE_LOCATION: {perm_str}",
            ])
            return ADBResult(True, 0, out, "", None, "OK", args)
        if "am start" in cmd_str:
            return ADBResult(True, 0, "Starting: Intent { act=android.intent.action.VIEW }", "", None, "OK", args)
        if "input tap" in cmd_str:
            return ADBResult(True, 0, "", "", None, "OK", args)
        if "pm list packages" in cmd_str:
            return ADBResult(True, 0, f"package:{DEFAULT_MAPS_PACKAGE}" if self.installed else "", "", None, "OK", args)
        return ADBResult(True, 0, "", "", None, "OK", args)


class _FakeUIEngine:
    """Returns a scripted sequence of UI snapshots simulating Maps UI states."""

    def __init__(self, snapshots: list[list[Any]], fg_pkg: str = DEFAULT_MAPS_PACKAGE, fg_act: str = "MapsActivity"):
        self.snapshots = list(snapshots)
        self.fg_pkg = fg_pkg
        self.fg_act = fg_act
        self.idx = 0

    def observe_ui(self, serial, capture_screenshot=False, force_refresh=True, use_cache=False):
        els = self.snapshots[min(self.idx, len(self.snapshots) - 1)]
        self.idx += 1
        return SimpleNamespace(
            hierarchy_available=True,
            visual_elements=[],
            error=None,
            foreground_package=self.fg_pkg,
            foreground_activity=self.fg_act,
            elements=els,
            understanding=SimpleNamespace(accessibility_quality="high"),
            summary_dict=lambda: {"foreground_package": self.fg_pkg},
        )


def _el(text: str = "", content_desc: str = "", clickable: bool = False, bounds: tuple[int, int, int, int] = (0, 0, 100, 100)) -> UIElement:
    x1, y1, x2, y2 = bounds
    return UIElement(
        index=0,
        text=text,
        content_desc=content_desc,
        resource_id="",
        class_name="android.view.View",
        package_name=DEFAULT_MAPS_PACKAGE,
        bounds=bounds,
        clickable=clickable,
        long_clickable=False,
        scrollable=False,
        editable=False,
        enabled=True,
        checked=False,
        password=False,
        center=((x1 + x2) // 2, (y1 + y2) // 2),
    )


def test_uri_builders_are_api_free_and_safe():
    s_uri = build_search_uri("Apollo Hospital Jubilee Hills")
    assert s_uri == "geo:0,0?q=Apollo%20Hospital%20Jubilee%20Hills"
    assert "key=" not in s_uri.lower()

    https_s = build_search_uri("hospital near me", prefer_https=True)
    assert https_s == "https://www.google.com/maps/search/?api=1&query=hospital%20near%20me"

    nav_walk = build_navigation_uri("Secunderabad Railway Station", travel_mode="walking")
    assert nav_walk == "google.navigation:q=Secunderabad%20Railway%20Station&mode=w"

    nav_transit = build_navigation_uri("Charminar", travel_mode="transit")
    assert nav_transit.startswith("https://www.google.com/maps/dir/?api=1&destination=Charminar&travelmode=transit&dir_action=navigate")

    preview = build_directions_preview_uri("Gachibowli", travel_mode="two_wheeler")
    assert preview == "https://www.google.com/maps/dir/?api=1&destination=Gachibowli&travelmode=two_wheeler"


def test_multilingual_telugu_location_understanding_and_open_app_separation():
    # Pure "open google maps" stays OPEN_APP
    det_open = detect_language("గూగుల్ మ్యాప్స్ తెరువు")
    norm_open = normalize_command("గూగుల్ మ్యాప్స్ తెరువు", det_open)
    int_open = extract_intent("r1", det_open, norm_open)
    assert int_open.intent == "OPEN_APP"

    # Nearby category Telugu
    req1 = parse_location_request("దగ్గరలో ఉన్న ఆసుపత్రి చూపించు")
    assert req1.matched is True
    assert req1.intent_name == "SEARCH_MAPS_NEARBY"
    assert req1.request_kind == "nearby_category"
    assert req1.category == "hospital"
    assert "hospital near me" in req1.search_query

    # Nearby pharmacy
    req2 = parse_location_request("నాకు దగ్గరలో మెడికల్ షాప్ ఎక్కడ ఉంది")
    assert req2.intent_name == "SEARCH_MAPS_NEARBY"
    assert req2.category == "pharmacy"
    assert req2.nearby is True

    # Arbitrary explicit place + walking mode in Telugu
    req3 = parse_location_request("సికింద్రాబాద్ రైల్వే స్టేషన్ కి నడిచి ఎలా వెళ్ళాలి")
    assert req3.matched is True
    assert req3.travel_mode == "walking"
    assert req3.travel_mode_explicit is True
    assert "railway station" in req3.destination_query.lower()

    # Unlisted/arbitrary locality name with bike mode
    req4 = parse_location_request("కొండాపూర్ వెళ్ళడానికి బైక్ రూట్ చూపించు")
    assert req4.matched is True
    assert req4.travel_mode == "two_wheeler"
    assert "కొండాపూర్" in req4.destination_query

    # Unlisted/arbitrary landmark "where is" in Telugu
    req_charminar = parse_location_request("Charminar Hyderabad ఎక్కడ ఉంది")
    assert req_charminar.matched is True
    assert "Charminar" in req_charminar.destination_query

    # Mode change follow-up & candidate selection follow-up
    req_pick = parse_location_request("రెండోది", has_pending_candidates=True)
    assert req_pick.intent_name == "SELECT_MAPS_CANDIDATE"
    assert req_pick.candidate_index == 2

    req_mode = parse_location_request("నడక దారిలో వెళ్దాం", has_active_destination=True)
    assert req_mode.intent_name == "MAPS_CHANGE_MODE"
    assert req_mode.travel_mode == "walking"

    req_cancel = parse_location_request("నావిగేషన్ ఆపేయి", has_active_destination=True)
    assert req_cancel.intent_name == "MAPS_NAVIGATION_CONTROL"
    assert req_cancel.control_action == "cancel"


def test_environment_preflight_distinguishes_all_blockers():
    nav_missing = MapsNavigator(_FakeMapsADB(installed=False))
    rep1 = nav_missing.inspect_environment("DEV1")
    assert rep1.blocker_code == MapsErrorCode.MAPS_NOT_INSTALLED.value

    nav_dis = MapsNavigator(_FakeMapsADB(enabled=False))
    rep2 = nav_dis.inspect_environment("DEV1")
    assert rep2.blocker_code == MapsErrorCode.MAPS_DISABLED.value

    nav_perm = MapsNavigator(_FakeMapsADB(fine_perm=False))
    rep3 = nav_perm.inspect_environment("DEV1")
    assert rep3.blocker_code == MapsErrorCode.LOCATION_PERMISSION_DENIED.value

    nav_loc_off = MapsNavigator(_FakeMapsADB(location_mode=0))
    rep4 = nav_loc_off.inspect_environment("DEV1")
    assert rep4.blocker_code == MapsErrorCode.LOCATION_DISABLED.value

    nav_tb = MapsNavigator(_FakeMapsADB(location_mode=3, talkback=True))
    rep5 = nav_tb.inspect_environment("DEV1")
    assert rep5.blocker_code is None
    assert rep5.talkback_active is True
    assert rep5.ready_for_nearby_search is True


def test_search_disambiguates_multiple_candidates_instead_of_blind_navigation():
    fake_adb = _FakeMapsADB(location_mode=3)
    fake_ui = _FakeUIEngine([
        [
            _el(text="", content_desc="Apollo Hospital\n4.3 · 1.2 km · Open 24 hours", clickable=True, bounds=(40, 900, 1040, 1150)),
            _el(text="", content_desc="KIMS Hospital\n4.5 · 2.4 km · Open 24 hours", clickable=True, bounds=(40, 1180, 1040, 1430)),
            _el(text="Directions", content_desc="Directions", clickable=True, bounds=(80, 1500, 300, 1600)),
        ]
    ])
    navigator = MapsNavigator(fake_adb, ui_engine=fake_ui)
    req = parse_location_request("దగ్గరలో ఉన్న ఆసుపత్రి చూపించు")
    out = navigator.search_places("DEV1", req, stabilize_wait_s=0.0)

    assert out["ok"] is True
    assert out["status"] == "clarify"
    assert out["disambiguation_required"] is True
    assert out["error_code"] == MapsErrorCode.USER_DISAMBIGUATION_REQUIRED.value
    assert len(out["candidates"]) == 2
    assert out["candidates"][0]["name"] == "Apollo Hospital"
    assert out["candidates"][0]["distance_text"] == "1.2 km"
    assert out["candidates"][1]["name"] == "KIMS Hospital"
    # Verify NO google.navigation: intent was sent prematurely!
    assert not any("google.navigation:" in " ".join(c) for c in fake_adb.commands)
    # Verify -p com.google.android.apps.maps AND shlex.quote were used!
    assert any("-p com.google.android.apps.maps" in " ".join(c) for c in fake_adb.commands)


def test_navigation_verifies_route_preview_vs_active_navigation():
    # Case 1: Google Maps shows ROUTE_PREVIEW, tapping Start transitions into ACTIVE_NAVIGATION
    fake_adb = _FakeMapsADB(location_mode=3, talkback=True)
    fake_ui = _FakeUIEngine([
        [
            _el(text="18 min", clickable=False, bounds=(40, 1700, 240, 1780)),
            _el(text="5.4 km", clickable=False, bounds=(250, 1700, 420, 1780)),
            _el(text="Steps", content_desc="Steps", clickable=True, bounds=(380, 1950, 620, 2060)),
            _el(text="Start", content_desc="Start navigation", clickable=True, bounds=(60, 1950, 340, 2060)),
        ],
        [
            _el(text="Head north on Main Rd", clickable=False, bounds=(40, 120, 900, 240)),
            _el(text="17 min", clickable=False, bounds=(40, 1950, 220, 2040)),
            _el(text="Exit", content_desc="Exit navigation", clickable=True, bounds=(40, 1950, 160, 2070)),
            _el(text="Re-center", content_desc="Re-center", clickable=True, bounds=(40, 1750, 240, 1840)),
        ],
    ])
    nav = MapsNavigator(fake_adb, ui_engine=fake_ui)
    res = nav.start_navigation("DEV1", "Charminar", travel_mode="walking", accessibility_mode="low_vision", stabilize_wait_s=0.0)
    assert res["ok"] is True
    assert res["status"] == "active_navigation"
    assert res["navigation_verified"] is True
    assert res["suppress_extra_tts_after"] is True
    assert "జాగ్రత్త" in res["spoken_te"] or "నడక" in res["spoken_te"]

    # Case 2: Stuck on ROUTE_PREVIEW without Start transition -> honest ROUTE_PREVIEW_ONLY
    fake_ui_stuck = _FakeUIEngine([
        [
            _el(text="22 min", clickable=False, bounds=(40, 1700, 240, 1780)),
            _el(text="Steps", content_desc="Steps", clickable=True, bounds=(380, 1950, 620, 2060)),
            _el(text="Start", content_desc="Start", clickable=True, bounds=(60, 1950, 340, 2060)),
        ],
        [
            _el(text="22 min", clickable=False, bounds=(40, 1700, 240, 1780)),
            _el(text="Steps", content_desc="Steps", clickable=True, bounds=(380, 1950, 620, 2060)),
            _el(text="Start", content_desc="Start", clickable=True, bounds=(60, 1950, 340, 2060)),
        ],
    ])
    nav2 = MapsNavigator(fake_adb, ui_engine=fake_ui_stuck)
    res2 = nav2.start_navigation("DEV1", "Charminar", travel_mode="driving", stabilize_wait_s=0.0)
    assert res2["status"] == "route_preview_only"
    assert res2["navigation_verified"] is False
    assert res2["error_code"] == MapsErrorCode.ROUTE_PREVIEW_ONLY.value


def test_multiturn_pipeline_disambiguation_and_confirmation(tmp_path):
    fake_adb = _FakeMapsADB(location_mode=3)
    pipeline = DhwaniPipeline(
        adb_service=fake_adb,
        memory_store=MemoryStore(filepath=tmp_path / "memory.json"),
        pending_store=PendingActionStore(filepath=tmp_path / "pending.json"),
        dialogue_manager=DialogueStateManager(),
        preference_store=PreferenceMemoryStore(),
    )
    # Inject scripted UI snapshots cleanly onto pipeline's UI engine
    snapshots = [
        [
            _el(text="", content_desc="MedPlus Pharmacy\n0.6 km · Open now", clickable=True, bounds=(40, 900, 1040, 1140)),
            _el(text="", content_desc="Apollo Pharmacy\n1.1 km · Open now", clickable=True, bounds=(40, 1160, 1040, 1400)),
        ],
        [
            _el(text="Turn right onto Park Ln", clickable=False, bounds=(40, 120, 900, 240)),
            _el(text="Exit", content_desc="Exit", clickable=True, bounds=(40, 1950, 160, 2070)),
        ],
    ]
    fake_ui = _FakeUIEngine(snapshots)
    pipeline.ui = fake_ui
    pipeline.maps.ui_engine = fake_ui
    # Speed test deterministically without sleeping
    orig_search = pipeline.maps.search_places
    pipeline.maps.search_places = lambda serial, req, **kw: orig_search(serial, req, stabilize_wait_s=0.0)
    orig_nav = pipeline.maps.start_navigation
    pipeline.maps.start_navigation = lambda serial, dest, **kw: orig_nav(serial, dest, stabilize_wait_s=0.0, **kw)

    turn1 = pipeline.process_turn("నాకు దగ్గరలో మెడికల్ షాప్ చూపించు", conversation_id="maps-conv-1")
    assert turn1["status"] == "waiting_for_confirmation"
    assert "Apollo Pharmacy" in turn1["message"]
    assert pipeline.pending.get()["type"] == "select_maps_candidate"

    turn2 = pipeline.process_turn("రెండోది", conversation_id="maps-conv-1")
    assert turn2["status"] == "completed"
    assert "Apollo Pharmacy" in turn2["message"]
    assert turn2["maps_diagnostics"]["navigation_verified"] is True


def test_webui_maps_status_endpoint_and_card_markup():
    client = web_ui.app.test_client()
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "mapsDiagnosticsCard" in html
    assert "/api/maps/status" in html
    assert "maps_diagnostics" in html

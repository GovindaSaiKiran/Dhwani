"""Checkpoints 3-12 Automated Verification: UI Perception, Goal Planning, Closed-Loop Execution & Safety."""

import subprocess

import web_ui
from dhwani.adb_service import ADBService
from dhwani.autonomous_executor import AutonomousUIExecutor
from dhwani.goal_planner import UniversalGoalPlanner
from dhwani.llm_client import DhwaniLLMClient, LLMResponse
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.ui_engine import GenericUIEngine
from dhwani.ui_perception import classify_control_risk, detect_ui_framework_from_xml


_COMPOSE_XML = (
    '<hierarchy rotation="0">'
    '<node index="0" text="" class="androidx.compose.ui.platform.ComposeView" package="com.sketch.pro" bounds="[0,0][1440,3200]">'
    '<node index="1" text="Search brushes" hint="Search brushes" class="android.view.View" package="com.sketch.pro" clickable="true" focused="true" enabled="true" bounds="[40,120][1360,260]" />'
    '<node index="2" text="Layers" class="android.view.View" package="com.sketch.pro" clickable="true" enabled="true" bounds="[40,300][400,420]" />'
    '</node></hierarchy>'
)

_FLUTTER_SPARSE_XML = (
    '<hierarchy rotation="0">'
    '<node index="0" text="" class="io.flutter.embedding.android.FlutterView" package="com.custom.flutterapp" bounds="[0,0][1200,2000]" />'
    '</hierarchy>'
)

_WEBVIEW_XML = (
    '<hierarchy rotation="0">'
    '<node index="0" text="" class="android.webkit.WebView" package="com.news.web">'
    '<node index="1" text="Headlines" class="android.view.View" package="com.news.web" clickable="true" enabled="true" bounds="[20,180][900,320]" />'
    '</node></hierarchy>'
)

_RN_XML = (
    '<hierarchy rotation="0">'
    '<node index="0" text="" class="com.facebook.react.ReactRootView" package="com.shop.rn">'
    '<node index="1" text="Cart" class="android.view.ViewGroup" package="com.shop.rn" clickable="true" enabled="true" bounds="[800,2800][1050,2950]" />'
    '</node></hierarchy>'
)


def test_multi_framework_ui_classification_and_risk():
    assert detect_ui_framework_from_xml(_COMPOSE_XML) == "jetpack_compose"
    assert detect_ui_framework_from_xml(_FLUTTER_SPARSE_XML) == "flutter"
    assert detect_ui_framework_from_xml(_WEBVIEW_XML) == "hybrid" or detect_ui_framework_from_xml(_WEBVIEW_XML) == "webview"
    assert detect_ui_framework_from_xml(_RN_XML) == "react_native"

    assert classify_control_risk("Settings") == "LOW"
    assert classify_control_risk("Pay Now") == "HIGH"
    assert classify_control_risk("Confirm Booking") == "HIGH"
    assert classify_control_risk("Delete Account") == "HIGH"


def test_dynamic_wm_size_scaling_cache_invalidation_and_visual_fallback(tmp_path):
    tapped = []
    swipes = []
    dumps = [0]

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device model:Fold\n", "")
        if "wm size" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Physical size: 1200x2000", "")
        if "dumpsys activity activities" in joined:
            return subprocess.CompletedProcess(cmd, 0, "mResumedActivity: com.custom.flutterapp/.MainActivity", "")
        if "uiautomator dump" in joined:
            dumps[0] += 1
            return subprocess.CompletedProcess(cmd, 0, _FLUTTER_SPARSE_XML if dumps[0] == 1 else _COMPOSE_XML, "")
        if "screencap -p" in joined:
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        if cmd[:4] == ["adb", "-s", "em-1", "pull"]:
            # Create valid local PNG stub bytes on disk
            dest = cmd[-1]
            with open(dest, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nfake")
            return subprocess.CompletedProcess(cmd, 0, "1 file pulled", "")
        if "input tap" in joined:
            tapped.append((int(cmd[-2]), int(cmd[-1])))
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        if "input swipe" in joined:
            swipes.append(cmd[-5:])
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    class FakeVisionLLM(DhwaniLLMClient):
        def is_configured(self):
            return True

        def generate_multimodal_json(self, system_prompt, user_prompt, image_bytes, **kwargs):
            return LLMResponse(
                ok=True,
                text="{}",
                parsed_json={
                    "screen_summary_te": "ఫ్లటర్ హోమ్ స్క్రీన్ కనిపిస్తోంది.",
                    "screen_summary_en": "Flutter home screen.",
                    "sensitive_gate": False,
                    "target_found": True,
                    "target_label": "Open Library",
                    "norm_x": 750,
                    "norm_y": 250,
                    "risk_level": "LOW",
                    "confidence": 0.91,
                },
                model="fake-vision",
                latency_ms=12.0,
            )

    adb = ADBService(adb_bin="adb", runner=_runner)
    ui = GenericUIEngine(adb, llm_client=FakeVisionLLM())

    # Cache prevents redundant XML dump until invalidated
    s1 = ui.observe_ui("em-1")
    assert s1.ui_framework == "flutter"
    assert s1.understanding.visual_fallback_recommended is True
    _ = ui.observe_ui("em-1")
    assert dumps[0] == 1

    # Scroll uses live wm size (1200x2000 -> center X=600) AND invalidates cache
    sc = ui.scroll("em-1", direction="down", snapshot=s1)
    assert sc["ok"] is True
    assert swipes[-1][0] == "600"
    assert dumps[0] == 2  # fresh post-scroll dump ran

    # Visual fallback converts norm (750, 250) on 1200x2000 -> (900, 500)
    vis = ui.tap_visual_fallback("em-1", "Open Library")
    assert vis["ok"] is True
    assert vis["visual_grounded"] is True
    assert (900, 500) in tapped


def test_closed_loop_popup_recovery_scroll_search_and_security_gates():
    state = {"phase": 0, "taps": [], "swipes": 0}
    screen_xmls = {
        0: (
            '<hierarchy rotation="0">'
            '<node index="0" text="Allow camera access?" class="android.widget.TextView" package="com.unseen.app" bounds="[100,600][980,750]" />'
            '<node index="1" text="While using the app" class="android.widget.Button" package="com.unseen.app" clickable="true" enabled="true" bounds="[150,850][900,980]" />'
            '</hierarchy>'
        ),
        1: (
            '<hierarchy rotation="0">'
            '<node index="0" text="Menu" class="android.widget.ScrollView" package="com.unseen.app" scrollable="true" enabled="true" bounds="[0,200][1080,2200]">'
            '<node index="1" text="Profile" class="android.widget.Button" package="com.unseen.app" clickable="true" enabled="true" bounds="[50,300][500,420]" />'
            '</node></hierarchy>'
        ),
        2: (
            '<hierarchy rotation="0">'
            '<node index="0" text="Export PDF" class="android.widget.Button" package="com.unseen.app" clickable="true" enabled="true" bounds="[50,500][600,620]" />'
            '</hierarchy>'
        ),
        3: (
            '<hierarchy rotation="0">'
            '<node index="0" text="PDF Saved" class="android.widget.TextView" package="com.unseen.app" bounds="[50,500][600,620]" />'
            '</hierarchy>'
        ),
        4: (
            '<hierarchy rotation="0">'
            '<node index="0" text="Enter OTP sent to phone" class="android.widget.TextView" package="com.bank.secure" bounds="[50,300][900,400]" />'
            '<node index="1" text="Pay Now" class="android.widget.Button" package="com.bank.secure" clickable="true" enabled="true" bounds="[100,1000][900,1150]" />'
            '</hierarchy>'
        ),
    }

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device model:Pixel\n", "")
        if "wm size" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Physical size: 1080x2400", "")
        if "pm list users" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Users:\n\tUserInfo{0:Owner:4c13} running\n", "")
        if "==ENABLED==" in joined:
            out = "==ENABLED==\npackage:com.unseen.app\n==DISABLED==\n==SYSTEM==\n==THIRD==\npackage:com.unseen.app\n==LAUNCHER==\ncom.unseen.app/.MainActivity"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        if "dumpsys activity activities" in joined:
            pkg = "com.bank.secure" if state["phase"] == 4 else "com.unseen.app"
            return subprocess.CompletedProcess(cmd, 0, f"mResumedActivity: {pkg}/.MainActivity", "")
        if "uiautomator dump" in joined:
            return subprocess.CompletedProcess(cmd, 0, screen_xmls[state["phase"]], "")
        if "input tap" in joined:
            state["taps"].append((int(cmd[-2]), int(cmd[-1])))
            if state["phase"] == 0:
                state["phase"] = 1
            elif state["phase"] == 2:
                state["phase"] = 3
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        if "input swipe" in joined:
            state["swipes"] += 1
            if state["phase"] == 1:
                state["phase"] = 2
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    adb = ADBService(adb_bin="adb", runner=_runner)
    ui = GenericUIEngine(adb)
    exe = AutonomousUIExecutor(adb, ui, max_steps=6)

    # Loop: dismiss permission popup (phase 0->1) -> scroll (1->2) -> tap Export PDF (2->3) -> COMPLETE
    trace = exe.run_goal("req-loop", "em-1", "Tap Export PDF", "tap export pdf", lang="te-IN")
    assert trace.status == "completed"
    assert state["swipes"] == 1
    assert len(state["taps"]) == 2

    # Security / OTP screen must pause immediately (never tap or bypass!)
    state["phase"] = 4
    sec_trace = exe.run_goal("req-sec", "em-1", "Tap Pay Now", "tap pay now", lang="te-IN")
    assert sec_trace.status == "waiting_for_user"
    assert len(state["taps"]) == 2  # no additional tap happened!


def test_high_risk_control_never_auto_executes_without_confirmation(tmp_path):
    taps = []
    pay_xml = (
        '<hierarchy rotation="0">'
        '<node index="0" text="Order Summary ₹500" class="android.widget.TextView" package="com.shop.app" bounds="[40,200][900,350]" />'
        '<node index="1" text="Pay Now" class="android.widget.Button" package="com.shop.app" clickable="true" enabled="true" bounds="[100,1900][980,2050]" />'
        '</hierarchy>'
    )

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device model:Pixel\n", "")
        if "pm list users" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Users:\n\tUserInfo{0:Owner:4c13} running\n", "")
        if "==ENABLED==" in joined:
            return subprocess.CompletedProcess(cmd, 0, "==ENABLED==\npackage:com.shop.app\n==DISABLED==\n==SYSTEM==\n==THIRD==\npackage:com.shop.app\n==LAUNCHER==\ncom.shop.app/.Pay", "")
        if "dumpsys activity activities" in joined:
            return subprocess.CompletedProcess(cmd, 0, "mResumedActivity: com.shop.app/.Pay", "")
        if "uiautomator dump" in joined:
            return subprocess.CompletedProcess(cmd, 0, pay_xml, "")
        if "input tap" in joined:
            taps.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    adb = ADBService(adb_bin="adb", runner=_runner)
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "m.json"),
        pending_store=PendingActionStore(tmp_path / "p.json"),
    )
    res = pipe.process_command("Tap Pay Now", selected_device="em-1", request_id="r-pay", confirmed=False)
    assert res["status"] == "waiting_for_confirmation"
    assert len(taps) == 0


def test_webui_ui_observe_returns_framework_and_spoken_summary(monkeypatch):
    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nem-1 device model:Pixel\n", "")
        if "wm size" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Physical size: 1080x2400", "")
        if "dumpsys activity activities" in joined:
            return subprocess.CompletedProcess(cmd, 0, "mResumedActivity: com.sketch.pro/.Main", "")
        if "uiautomator dump" in joined:
            return subprocess.CompletedProcess(cmd, 0, _COMPOSE_XML, "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    test_adb = ADBService(adb_bin="adb", runner=_runner)
    monkeypatch.setattr(web_ui.pipeline, "adb", test_adb)
    monkeypatch.setattr(web_ui.pipeline, "ui", GenericUIEngine(test_adb))

    client = web_ui.app.test_client()
    resp = client.get("/api/ui/observe?force=1&device=em-1")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["snapshot"]["ui_framework"] == "jetpack_compose"
    assert data["understanding"]["spoken_summary_te"]

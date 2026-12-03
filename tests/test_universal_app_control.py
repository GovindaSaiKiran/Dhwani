"""Phase 12 Automated Regression Suite: Dynamic App Discovery, Universal Launch & Generic UI Engine."""

import subprocess

import web_ui
from dhwani.adb_service import ADBService
from dhwani.app_inventory import AppInventoryService
from dhwani.app_resolver import DynamicAppResolver, UserAliasStore
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline
from dhwani.ui_engine import GenericUIEngine, parse_uiautomator_xml


def _batched_pm_output(extra_launchers=None, disabled_pkgs=None):
    launchers = [
        "com.canva.editor/com.canva.app.editor.splash.SplashActivity",
        "notion.id/notion.local.id.MainActivity",
        "com.whatsapp/.Main",
        "com.sec.android.app.myfiles/.ui.MainActivity",
        "com.google.android.apps.nbu.files/.home.HomeActivity",
    ] + (extra_launchers or [])
    disabled = ["com.example.disabledapp"] + (disabled_pkgs or [])
    third = ["com.canva.editor", "notion.id", "com.whatsapp", "com.example.disabledapp"]
    system = ["com.android.systemui", "com.sec.android.app.myfiles"]
    enabled = [c.split("/")[0] for c in launchers] + system
    lines = ["==ENABLED=="] + [f"package:{p}" for p in enabled]
    lines += ["==DISABLED=="] + [f"package:{p}" for p in disabled]
    lines += ["==SYSTEM=="] + [f"package:{p}" for p in system]
    lines += ["==THIRD=="] + [f"package:{p}" for p in third]
    lines += ["==LAUNCHER=="] + launchers
    return "\n".join(lines)


def _mock_adb(fg_pkg="com.canva.editor", fg_act="com.canva.editor/com.canva.app.editor.splash.SplashActivity", xml_override=None):
    call_log = []

    def _runner(cmd, capture_output=True, text=True, check=False, env=None, timeout=5.0):
        joined = " ".join(cmd)
        call_log.append(joined)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(
                cmd,
                0,
                "List of devices attached\ndev-A device model:Galaxy_A\ndev-B device model:Pixel_B\n",
                "",
            )
        if "pm list users" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Users:\n\tUserInfo{0:Owner:4c13} running\n", "")
        if "==ENABLED==" in joined:
            if "dev-B" in joined:
                out = "\n".join([
                    "==ENABLED==", "package:org.telegram.messenger",
                    "==DISABLED==",
                    "==SYSTEM==",
                    "==THIRD==", "package:org.telegram.messenger",
                    "==LAUNCHER==", "org.telegram.messenger/.DefaultIcon",
                ])
                return subprocess.CompletedProcess(cmd, 0, out, "")
            return subprocess.CompletedProcess(cmd, 0, _batched_pm_output(), "")
        if "pm path " in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/base.apk", "")
        if "am start" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Status: ok", "")
        if "dumpsys window windows" in joined:
            return subprocess.CompletedProcess(cmd, 0, f"mCurrentFocus=Window{{abc u0 {fg_act}}}", "")
        if "uiautomator dump" in joined:
            default_xml = xml_override or (
                '<hierarchy rotation="0">'
                '<node index="0" text="Search settings" resource-id="com.canva.editor:id/search" '
                'class="android.widget.EditText" package="com.canva.editor" clickable="true" enabled="true" '
                'bounds="[40,100][900,200]" />'
                '<node index="1" text="Templates" resource-id="com.canva.editor:id/tab_templates" '
                'class="android.widget.Button" package="com.canva.editor" clickable="true" enabled="true" '
                'bounds="[50,300][350,400]" />'
                '</hierarchy>'
            )
            return subprocess.CompletedProcess(cmd, 0, default_xml, "")
        if "screencap -p" in joined:
            return subprocess.CompletedProcess(cmd, 0, "OK", "")
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    return ADBService(adb_bin="adb", runner=_runner), call_log


def test_dynamic_discovery_per_device_isolation_and_cache_refresh(tmp_path):
    adb, logs = _mock_adb()
    inv_svc = AppInventoryService(adb, cache_ttl_s=60.0)

    inv_a = inv_svc.get_inventory("dev-A")
    inv_b = inv_svc.get_inventory("dev-B")
    assert "com.canva.editor" in inv_a.packages
    assert "com.canva.editor" not in inv_b.packages
    assert "org.telegram.messenger" in inv_b.packages

    # Cached second call must not re-query ADB
    pm_calls_before = sum(1 for c in logs if "==ENABLED==" in c)
    _ = inv_svc.get_inventory("dev-A")
    pm_calls_after = sum(1 for c in logs if "==ENABLED==" in c)
    assert pm_calls_after == pm_calls_before

    # Explicit invalidation forces fresh discovery
    inv_svc.invalidate("dev-A")
    _ = inv_svc.get_inventory("dev-A")
    assert sum(1 for c in logs if "==ENABLED==" in c) == pm_calls_before + 1


def test_unregistered_apps_launch_verify_and_disabled_non_launchable_rejected(tmp_path):
    adb, _ = _mock_adb(fg_pkg="com.canva.editor", fg_act="com.canva.editor/com.canva.app.editor.splash.SplashActivity")
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    # 1. Canva is NOT in APP_REGISTRY -> discovers & launches via am start -W -n!
    res = pipe.process_command("open Canva", selected_device="dev-A", request_id="r-canva")
    assert res["status"] == "completed"
    assert res["app_operation"]["package_name"] == "com.canva.editor"
    assert "Foreground verified" in res["app_operation"]["verification_evidence"]

    # 2. Disabled app -> clear disabled explanation
    r_dis = pipe.process_command("open disabledapp", selected_device="dev-A", request_id="r-dis")
    assert r_dis["status"] == "clarification_needed"
    assert "disabled" in r_dis["message"].lower()

    # 3. Non-launchable system component -> clear non-launchable explanation
    r_nl = pipe.process_command("open com.android.systemui", selected_device="dev-A", request_id="r-nl")
    assert r_nl["status"] == "clarification_needed"
    assert "no launcher activity" in r_nl["message"].lower()

    # 4. Truly absent app -> clear inventory-backed not found message (NOT old "app registry" error)
    r_miss = pipe.process_command("open TotallyFakeApp999", selected_device="dev-A", request_id="r-miss")
    assert r_miss["status"] == "clarification_needed"
    assert "app registry" not in r_miss["message"].lower()
    assert "not found" in r_miss["message"].lower() or "no application matching" in r_miss["message"].lower()


def test_ambiguous_app_disambiguation_and_user_aliases(tmp_path):
    # Inject two apps sharing similar label "Files"
    adb, _ = _mock_adb(fg_pkg="com.sec.android.app.myfiles", fg_act="com.sec.android.app.myfiles/.ui.MainActivity")
    adb.resolver = DynamicAppResolver(adb.inventory, alias_store=UserAliasStore(tmp_path / "aliases.json"))
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    # Ambiguous query "open Files" asks user instead of launching arbitrary match
    r_amb = pipe.process_command("open Files", selected_device="dev-A", request_id="r-files")
    assert r_amb["status"] == "waiting_for_confirmation"
    assert "multiple installed applications match" in r_amb["message"].lower()

    # User picks "My Files" -> launches verified selection
    r_pick = pipe.confirm_pending("My Files")
    assert r_pick["status"] == "completed"
    assert "com.sec.android.app.myfiles" in r_pick["message"]

    # Separate user alias works without modifying APP_REGISTRY
    adb.resolver.aliases.set_alias("my workspace app", "notion.id")
    r_alias = adb.resolver.resolve("my workspace app", "dev-A")
    assert r_alias.ok and r_alias.package_name == "notion.id" and r_alias.match_type == "user_alias"


def test_wrong_foreground_fails_launch_verification():
    adb, _ = _mock_adb(fg_pkg="com.other.launcher", fg_act="com.other.launcher/.Home")
    res = adb.open_app("Canva", "dev-A")
    assert res["ok"] is False
    assert "foreground remained" in res["message"].lower()


def test_generic_ui_engine_inspection_interaction_and_security_guard():
    adb, _ = _mock_adb()
    ui = GenericUIEngine(adb)

    snap = ui.observe_ui("dev-A")
    assert snap.hierarchy_available is True
    assert snap.sensitive_screen is False
    ops = ui.infer_available_operations(snap)
    assert ops["can_tap_controls"] and ops["can_enter_text"]

    # Generic tap dynamically uses observed element bounds [50,300][350,400] -> (200, 350)
    tap_res = ui.tap_element("dev-A", "Templates", snapshot=snap, verify=False)
    assert tap_res["ok"] is True
    assert tap_res["element"]["center"] == [200, 350]

    # Sensitive password screen must refuse blind interaction
    pw_xml = (
        '<hierarchy rotation="0">'
        '<node index="0" text="" password="true" class="android.widget.EditText" '
        'package="com.bank.app" clickable="true" enabled="true" bounds="[40,100][900,200]" />'
        '</hierarchy>'
    )
    adb_pw, _ = _mock_adb(fg_pkg="com.bank.app", fg_act="com.bank.app/.PinActivity", xml_override=pw_xml)
    ui_pw = GenericUIEngine(adb_pw)
    snap_pw = ui_pw.observe_ui("dev-A")
    assert snap_pw.sensitive_screen is True
    blocked = ui_pw.enter_text("dev-A", "1234", snapshot=snap_pw)
    assert blocked["ok"] is False and blocked.get("blocked_by_security") is True


def test_webui_inventory_and_ui_observe_endpoints(tmp_path):
    adb, _ = _mock_adb()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    web_ui.pipeline = pipe
    web_ui.TARGET_DEVICE_SERIAL = "dev-A"
    client = web_ui.app.test_client()

    r_html = client.get("/")
    assert r_html.status_code == 200
    assert b"appInventoryCard" in r_html.data

    r_apps = client.get("/api/apps?q=canva")
    assert r_apps.status_code == 200
    data = r_apps.get_json()
    assert data["total_packages"] > 0
    assert any(a["package_name"] == "com.canva.editor" for a in data["apps"])

    r_ui = client.get("/api/ui/observe")
    assert r_ui.status_code == 200
    assert r_ui.get_json()["snapshot"]["hierarchy_available"] is True

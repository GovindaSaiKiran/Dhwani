"""Phase 4 & 5 ADB Device Service, Routing, Confirmation, and Artemis Integration Tests."""

import subprocess

from dhwani.adb_service import ADBService
from dhwani.artemis_runner import ArtemisResult
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline


def _make_runner(mapping):
    def _runner(cmd, capture_output=True, text=True, check=False, env=None, timeout=5.0):
        joined = " ".join(cmd)
        for pattern, res in mapping:
            if pattern in joined:
                if isinstance(res, Exception):
                    raise res
                return res
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return _runner


def test_device_discovery_handles_unauthorized_and_offline():
    stdout = (
        "List of devices attached\n"
        "RZGL52YX8DD            device product:a36 model:SM_A366E\n"
        "ABC12345               unauthorized\n"
        "emulator-5554          offline\n"
    )
    svc = ADBService(adb_bin="adb", runner=_make_runner([
        ("devices -l", subprocess.CompletedProcess(["adb", "devices", "-l"], 0, stdout, "")),
    ]))
    disc = svc.discover_devices()
    assert disc.adb_available is True
    assert len(disc.devices) == 3
    assert len(disc.ready_devices) == 1

    ok_u, _, msg_u = svc.resolve_target_device("ABC12345")
    assert not ok_u and "unauthorized" in msg_u.lower()

    ok_o, _, msg_o = svc.resolve_target_device("emulator-5554")
    assert not ok_o and "offline" in msg_o.lower()

    ok_r, serial_r, _ = svc.resolve_target_device("RZGL52YX8DD")
    assert ok_r and serial_r == "RZGL52YX8DD"


def test_multiple_ready_devices_never_silently_selected():
    stdout = (
        "List of devices attached\n"
        "dev-1                  device model:Pixel\n"
        "dev-2                  device model:Galaxy\n"
    )
    svc = ADBService(adb_bin="adb", runner=_make_runner([
        ("devices -l", subprocess.CompletedProcess(["adb", "devices", "-l"], 0, stdout, "")),
    ]))
    ok, serial, msg = svc.resolve_target_device(None)
    assert not ok
    assert serial is None
    assert "multiple android devices" in msg.lower()


def test_adb_failure_never_reports_false_success(tmp_path):
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"
    svc = ADBService(adb_bin="adb", runner=_make_runner([
        ("devices -l", subprocess.CompletedProcess(["adb", "devices", "-l"], 0, stdout, "")),
        ("screencap", subprocess.CompletedProcess(["adb"], 1, "", "error: device offline")),
        ("pm path com.whatsapp", subprocess.CompletedProcess(["adb"], 0, "package:/data/app/wa.apk", "")),
        ("monkey -p com.whatsapp", subprocess.CompletedProcess(["adb"], 0, "** Monkey aborted.", "")),
    ]))

    pipe = DhwaniPipeline(
        adb_service=svc,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    res_shot = pipe.process_command("take screenshot", selected_device="emulator-5554", request_id="r-shot")
    assert res_shot["status"] == "failed"
    assert "offline" in res_shot["message"].lower()

    res_wa = pipe.process_command("వాట్సాప్ తెరువు", selected_device="emulator-5554", request_id="r-wa")
    assert res_wa["status"] == "failed"
    assert "failed to launch" in res_wa["message"].lower()


def test_fast_path_success_and_idempotency(tmp_path):
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"
    call_count = {"monkey": 0}

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        if "pm path com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/wa.apk", "")
        if "monkey -p com.whatsapp" in joined:
            call_count["monkey"] += 1
            return subprocess.CompletedProcess(cmd, 0, "Events injected: 1", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_runner),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    r1 = pipe.process_command("WhatsApp kholo", selected_device="emulator-5554", request_id="req-same")
    r2 = pipe.process_command("WhatsApp kholo", selected_device="emulator-5554", request_id="req-same")

    assert r1["status"] == "completed"
    assert r1["execution_route"] == "FAST_PATH"
    assert r2["request_id"] == "req-same"
    assert call_count["monkey"] == 1  # Retry with same request_id did not execute twice!


def test_sensitive_action_confirmation_and_artemis_routing(tmp_path):
    stdout = "List of devices attached\nemulator-5554 device model:Pixel\n"
    svc = ADBService(adb_bin="adb", runner=_make_runner([
        ("devices -l", subprocess.CompletedProcess(["adb", "devices", "-l"], 0, stdout, "")),
    ]))

    class FakeArtemis:
        def __init__(self):
            self.goals = []
        def cancel(self):
            return False
        def run_goal(self, goal, serial, request_id, **kwargs):
            self.goals.append((goal, serial, request_id))
            return ArtemisResult(True, False, 0, "Artemis completed the multi-step task.")

    fake_artemis = FakeArtemis()
    pipe = DhwaniPipeline(
        adb_service=svc,
        artemis_runner=fake_artemis,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )

    # Step 1: Sensitive multi-step task waits for confirmation first
    r1 = pipe.process_command(
        "Open WhatsApp and send Rahul a message saying I will reach in 10 minutes.",
        selected_device="emulator-5554",
        request_id="req-art-1",
    )
    assert r1["status"] == "waiting_for_confirmation"
    assert len(fake_artemis.goals) == 0

    # Step 2: Confirm Yes -> delegates to Artemis
    r2 = pipe.confirm_pending("Yes")
    assert r2["status"] == "completed"
    assert len(fake_artemis.goals) == 1
    assert fake_artemis.goals[0][1] == "emulator-5554"

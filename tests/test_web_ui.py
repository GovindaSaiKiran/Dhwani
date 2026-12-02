"""Phase 1 & 6 WebUI Flask, Socket.IO, Diagnostics, and API Tests."""

import subprocess

import web_ui
from dhwani.adb_service import ADBService
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.pipeline import DhwaniPipeline


def _setup_mocked_pipeline(tmp_path):
    stdout = "List of devices attached\nemulator-5554 device model:Pixel_Test\n"

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        if "pm path com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "package:/data/app/wa.apk", "")
        if "monkey -p com.whatsapp" in joined:
            return subprocess.CompletedProcess(cmd, 0, "Events injected: 1", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    mock_pipe = DhwaniPipeline(
        adb_service=ADBService(adb_bin="adb", runner=_runner),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    web_ui.pipeline = mock_pipe
    web_ui.TARGET_DEVICE_SERIAL = "emulator-5554"
    return mock_pipe


def test_webui_index_and_health(tmp_path):
    _setup_mocked_pipeline(tmp_path)
    client = web_ui.app.test_client()

    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert b"Dhwani" in r_idx.data
    assert b"diagStagesBody" in r_idx.data

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    data = r_health.get_json()
    assert data["status"] == "ok"
    assert data["adb_available"] is True
    assert data["ready_devices"] == 1


def test_webui_command_validation_and_e2e_sync(tmp_path):
    _setup_mocked_pipeline(tmp_path)
    client = web_ui.app.test_client()

    # Empty prompt returns 400
    r_empty = client.post("/api/command", json={"prompt": "   "})
    assert r_empty.status_code == 400

    # Valid multilingual command (sync mode) returns full diagnostic trace
    r_ok = client.post("/api/command", json={
        "prompt": "వాట్సాప్ తెరువు",
        "device": "emulator-5554",
        "request_id": "ui-test-1",
        "sync": True,
    })
    assert r_ok.status_code == 200
    body = r_ok.get_json()
    assert body["request_id"] == "ui-test-1"
    assert body["status"] == "completed"
    assert body["original_text"] == "వాట్సాప్ తెరువు"
    assert body["detected_language"]["primary_language"] == "te"
    assert body["intent"]["intent"] == "OPEN_APP"
    assert body["execution_route"] == "FAST_PATH"
    assert len(body["stages"]) >= 5


def test_webui_contacts_and_confirmation_flow(tmp_path):
    _setup_mocked_pipeline(tmp_path)
    client = web_ui.app.test_client()

    r_add = client.post("/api/contacts/add", json={"name": "Rahul", "phone": "+919876543210"})
    assert r_add.status_code == 200
    assert "rahul" in r_add.get_json()["contacts"]

    # Calling Rahul triggers confirmation first (does not auto-dial)
    r_call = client.post("/api/command", json={
        "prompt": "call Rahul",
        "device": "emulator-5554",
        "request_id": "ui-call-1",
        "sync": True,
    })
    assert r_call.status_code == 200
    assert r_call.get_json()["status"] == "waiting_for_confirmation"

    # Confirming executes the call
    r_confirm = client.post("/api/confirm", json={"answer": "Yes"})
    assert r_confirm.status_code == 200
    assert r_confirm.get_json()["status"] == "completed"


def test_webui_socketio_events(tmp_path):
    _setup_mocked_pipeline(tmp_path)
    sio_client = web_ui.socketio.test_client(web_ui.app)
    assert sio_client.is_connected()

    client = web_ui.app.test_client()
    r = client.post("/api/command", json={
        "prompt": "Open WhatsApp",
        "device": "emulator-5554",
        "request_id": "sio-1",
        "sync": True,
    })
    assert r.status_code == 200

    received = sio_client.get_received()
    event_names = [evt["name"] for evt in received]
    assert "stage_update" in event_names
    assert "routing_state" in event_names
    assert "command_result" in event_names


def test_webui_stop_does_not_kill_unrelated_processes(tmp_path, monkeypatch):
    _setup_mocked_pipeline(tmp_path)
    called_cmds = []

    def _spy_run(cmd, *args, **kwargs):
        called_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(web_ui.subprocess, "run", _spy_run)
    client = web_ui.app.test_client()
    r = client.post("/api/stop")
    assert r.status_code == 200
    assert r.get_json()["status"] == "stopped"
    # Ensure no global Stop-Process on python.exe was ever invoked
    for c in called_cmds:
        assert "Stop-Process" not in str(c)

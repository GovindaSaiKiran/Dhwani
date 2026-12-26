"""Phase 6-10 Multitask Orchestration, Event-Driven Completion, Failure & UI Tests."""

import subprocess
import sys
import time

import sarvam_bridge as gb
import web_ui
from dhwani.adb_service import ADBService
from dhwani.artemis_runner import ArtemisResult, ArtemisRunner
from dhwani.audio_capture import CaptureResult
from dhwani.intent import extract_intent
from dhwani.language import detect_language, normalize_command
from dhwani.memory import MemoryStore, PendingActionStore
from dhwani.multitask import build_multitask_plan, split_multitask_clauses
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_state import VoiceState
from dhwani.voice_session import VoiceSessionManager


def _make_adb_runner(rules=None):
    rules = rules or []

    def _runner(cmd, capture_output=True, text=True, check=False, env=None, timeout=5.0):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(
                cmd, 0, "List of devices attached\nemulator-5554 device model:Pixel\n", ""
            )
        for pattern, handler in rules:
            if pattern in joined:
                res = handler(cmd) if callable(handler) else handler
                if isinstance(res, Exception):
                    raise res
                return res
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    return _runner


def test_multitask_clause_splitting_preserves_quotes_and_classifies_routes():
    norm = 'open settings, send whatsapp to Rahul saying "hi and bye" and go home'
    clauses = split_multitask_clauses(norm)
    assert clauses == [
        "open settings",
        'send whatsapp to Rahul saying "hi and bye"',
        "go home",
    ]

    det = detect_language("Open settings, take a screenshot, and go home")
    n2 = normalize_command("Open settings, take a screenshot, and go home", det)
    intent2 = extract_intent("r-multi-fast", det, n2)
    plan2 = build_multitask_plan("r-multi-fast", n2.original_text, n2.normalized_text, intent2)
    assert plan2.execution_route == "MULTI_FAST_PATH"
    assert plan2.total_planned_steps == 3
    assert all(s.route == "FAST_PATH_ADB" for s in plan2.steps)

    n3 = normalize_command("Open gallery and select the first photo")
    intent3 = extract_intent("r-hybrid", detect_language("Open gallery"), n3)
    plan3 = build_multitask_plan("r-hybrid", n3.original_text, n3.normalized_text, intent3)
    assert plan3.execution_route == "HYBRID_ADB_ARTEMIS"
    assert [s.route for s in plan3.steps] == ["FAST_PATH_ADB", "ARTEMIS_UI"]


def test_deterministic_multitask_skips_artemis_completely(tmp_path):
    class NeverCalledArtemis:
        def cancel(self):
            return False

        def run_goal(self, *a, **kw):
            raise AssertionError("Artemis must not be spawned for all-deterministic multi-step tasks!")

    svc = ADBService(
        adb_bin="adb",
        runner=_make_adb_runner([
            ("screencap", subprocess.CompletedProcess(["adb"], 0, "ok", "")),
        ]),
    )
    pipe = DhwaniPipeline(
        adb_service=svc,
        artemis_runner=NeverCalledArtemis(),
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    updates = []
    res = pipe.process_command(
        "Open settings, go back, and go home",
        selected_device="emulator-5554",
        request_id="req-3fast",
        emit_event=lambda name, p: updates.append((name, p)),
    )
    assert res["status"] == "completed"
    assert res["hybrid_route"] == "MULTI_FAST_PATH"
    assert len(res["completed_steps"]) == 3
    assert res["task_plan"]["state"] == "COMPLETED"
    assert res["task_plan"]["total_duration_ms"] < 2000.0
    assert any(n == "task_plan_update" and p["plan"]["state"] == "COMPLETED" for n, p in updates)


def test_partial_completion_and_step_failure_honesty(tmp_path):
    svc = ADBService(
        adb_bin="adb",
        runner=_make_adb_runner([
            ("screencap", subprocess.CompletedProcess(["adb"], 1, "", "permission denied")),
        ]),
    )
    pipe = DhwaniPipeline(
        adb_service=svc,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    res = pipe.process_command(
        "Open settings, take a screenshot, and go home",
        selected_device="emulator-5554",
        request_id="req-partial",
    )
    assert res["status"] == "partial"
    assert res["task_plan"]["state"] == "PARTIAL_COMPLETION"
    steps = res["task_plan"]["steps"]
    assert steps[0]["status"] == "COMPLETED"
    assert steps[1]["status"] == "FAILED"
    assert steps[2]["status"] == "SKIPPED"


def test_transient_adb_retry_idempotent_vs_non_idempotent(tmp_path):
    attempts = {"monkey": 0}

    def _flaky_battery(cmd):
        attempts["monkey"] += 1
        if attempts["monkey"] == 1:
            return subprocess.CompletedProcess(cmd, 1, "", "ADB command timed out after 4.0s.")
        return subprocess.CompletedProcess(cmd, 0, "package:/app.apk", "")

    # Wait: test retry on a single ADB step that fails with 'timed out' once
    calls = {"settings": 0}

    def _flaky_settings(cmd):
        calls["settings"] += 1
        if calls["settings"] == 1:
            raise subprocess.TimeoutExpired(cmd, 4.0)
        return subprocess.CompletedProcess(cmd, 0, "Starting: Intent", "")

    svc = ADBService(
        adb_bin="adb",
        runner=_make_adb_runner([("android.settings.SETTINGS", _flaky_settings)]),
    )
    pipe = DhwaniPipeline(
        adb_service=svc,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    res = pipe.process_command(
        "Open settings and go home",
        selected_device="emulator-5554",
        request_id="req-retry",
    )
    assert res["status"] == "completed"
    assert calls["settings"] == 2
    assert res["task_plan"]["steps"][0]["retries"] == 1


def test_cancellation_mid_multitask_and_idempotency(tmp_path):
    step1_ran = {"count": 0}
    pipe = None

    def _cancel_after_first(cmd):
        step1_ran["count"] += 1
        pipe.cancel_active(request_id="req-cancel")
        return subprocess.CompletedProcess(cmd, 0, "Starting", "")

    svc = ADBService(
        adb_bin="adb",
        runner=_make_adb_runner([("android.settings.SETTINGS", _cancel_after_first)]),
    )
    pipe = DhwaniPipeline(
        adb_service=svc,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    res = pipe.process_command(
        "Open settings and go home",
        selected_device="emulator-5554",
        request_id="req-cancel",
    )
    assert res["status"] == "cancelled"
    assert res["task_plan"]["state"] == "CANCELLED"
    assert res["task_plan"]["steps"][0]["status"] == "COMPLETED"
    assert res["task_plan"]["steps"][1]["status"] == "CANCELLED"

    # Idempotency check: same request_id returns cached response without executing again
    res_dup = pipe.process_command(
        "Open settings and go home",
        selected_device="emulator-5554",
        request_id="req-cancel",
    )
    assert res_dup == res
    assert step1_ran["count"] == 1


def test_emit_failure_and_tts_failure_preserve_verified_execution(tmp_path):
    def _bad_emit(name, payload):
        raise RuntimeError("SocketIO disconnected!")

    svc = ADBService(adb_bin="adb", runner=_make_adb_runner())
    pipe = DhwaniPipeline(
        adb_service=svc,
        memory_store=MemoryStore(tmp_path / "mem.json"),
        pending_store=PendingActionStore(tmp_path / "pending.json"),
    )
    # Must NOT raise even if WebUI emit throws on every event
    res = pipe.process_command(
        "Open settings and go home",
        selected_device="emulator-5554",
        request_id="req-bad-emit",
        emit_event=_bad_emit,
    )
    assert res["status"] == "completed"

    # Event-driven timing + TTS failure preservation
    events = []
    event_ts = {}

    def _rec_emit(name, payload):
        events.append((name, payload))
        if name == "command_result":
            event_ts["command_result"] = time.monotonic()

    class SlowAudio:
        def record_utterance(self, output_path, **kwargs):
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 800)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=0.4, speech_detected=True)

        def play_wav(self, audio_path, **kwargs):
            event_ts["play_started"] = time.monotonic()
            time.sleep(0.25)
            return True, None

    # 1. Slow TTS playback must NOT delay command_result or completion WebUI emission (<300ms)
    sess_ok = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=SlowAudio(),
        stt_fn=lambda path, lang="en-IN": gb.STTResult(True, "recognized", transcript="Open settings and go home", language_code="en-IN", latency_ms=25.0),
        tts_fn=lambda text, output_path, lang="en-IN", voice="Lakshmi": (
            open(output_path, "wb").write(b"RIFF" + b"\x00" * 200),
            time.sleep(0.15),
            gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=204, latency_ms=150.0),
        )[2],
        emit_event=_rec_emit,
        work_dir=tmp_path,
    )
    sess_ok._active_lang = "en-IN"
    sess_ok._active_lang_hint = "en-IN"
    sess_ok._active_device = "emulator-5554"
    sess_ok._single_shot_worker()
    assert "command_result" in event_ts and "play_started" in event_ts
    assert event_ts["command_result"] < event_ts["play_started"]
    # Verify pipeline returned/emitted completion well under 300ms after verification
    rep = sess_ok._last_latency_report or {}
    emit_delay = (rep.get("durations_ms") or {}).get("completion_emit_delay_ms")
    if emit_delay is not None:
        assert emit_delay < 300.0

    # 2. TTS failure preserves verified device execution COMPLETED and marks tts_status FAILED
    events.clear()
    event_ts.clear()
    sess = VoiceSessionManager(
        pipeline=pipe,
        audio_manager=SlowAudio(),
        stt_fn=lambda path, lang="en-IN": gb.STTResult(True, "recognized", transcript="Open settings and go home", language_code="en-IN", latency_ms=25.0),
        tts_fn=lambda *a, **kw: gb.TTSResult(False, "tts_offline", error="Gnani TTS offline"),
        emit_event=_rec_emit,
        work_dir=tmp_path,
    )
    sess._active_lang = "en-IN"
    sess._active_lang_hint = "en-IN"
    sess._active_device = "emulator-5554"
    sess._single_shot_worker()

    cmd_results = [p for n, p in events if n == "command_result"]
    assert cmd_results and cmd_results[0]["status"] == "completed"
    plan_updates = [p["plan"] for n, p in events if n == "task_plan_update"]
    assert any(p["state"] == "COMPLETED" and p["tts_status"] == "FAILED" for p in plan_updates)
    vs_states = [p["state"] for n, p in events if n == "voice_state"]
    assert "TTS_FAILED" in vs_states
    assert sess.state_machine.state == VoiceState.IDLE


def test_artemis_runner_bounds_post_completion_teardown_hang(tmp_path):
    # Create a tiny fake 'artemis' module that prints success banner then sleeps 8s in teardown
    pkg_dir = tmp_path / "artemis"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__main__.py").write_text(
        "import time, sys\n"
        "print('Device environment is ready', flush=True)\n"
        "print('--- Artemis Flash Turn 1 ---', flush=True)\n"
        "print(\"Executing Flash tool: report_task_status({'explanation': 'Done cleanly'})\", flush=True)\n"
        "print(\"✅ Automation 'sid-1' is success ✅\", flush=True)\n"
        "time.sleep(8.0)\n",
        encoding="utf-8",
    )
    runner = ArtemisRunner(artemis_dir=tmp_path, python_bin=sys.executable)
    t0 = time.monotonic()
    completed_cb_at = []
    res = runner.run_goal(
        "open app",
        serial="emulator-5554",
        request_id="req-fast-exit",
        post_completion_grace_s=0.4,
        on_task_completed=lambda evt: completed_cb_at.append(time.monotonic()),
    )
    elapsed = time.monotonic() - t0
    assert res.ok is True
    assert "Done cleanly" in res.message
    assert completed_cb_at, "Early completion callback must fire right on success banner"
    assert elapsed < 3.0, f"Post-completion teardown should be bounded (<3s), took {elapsed:.2f}s"


def test_webui_multitask_monitor_endpoints_and_html():
    client = web_ui.app.test_client()
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    html = r_idx.get_data(as_text=True)
    for elem_id in ("multitaskCard", "mtStateBadge", "mtStepsBody", "mtTtsStatus", "mtVerification", "mtFinalOutcome"):
        assert elem_id in html

    r_mt = client.get("/api/multitask/status")
    assert r_mt.status_code == 200
    assert "plan" in r_mt.get_json()

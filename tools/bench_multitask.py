"""5-Category Benchmark Harness for Dhwani Multitask Latency & Post-Completion Overhead."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sarvam_bridge as gb  # noqa: E402
from dhwani.adb_service import ADBService  # noqa: E402
from dhwani.artemis_runner import ArtemisResult  # noqa: E402
from dhwani.audio_capture import CaptureResult  # noqa: E402
from dhwani.memory import MemoryStore, PendingActionStore  # noqa: E402
from dhwani.pipeline import DhwaniPipeline  # noqa: E402
from dhwani.voice_state import VoiceState  # noqa: E402
from dhwani.voice_session import VoiceSessionManager  # noqa: E402


BENCH_SCENARIOS = [
    ("1_two_step_simple", "Open settings and go home", False),
    ("2_three_step_nav", "Open settings, go back, and go home", False),
    ("3_multi_info_retrieval", "Open settings, check battery, and check device status", False),
    ("4_multi_ui_interaction", "Take screenshot, increase volume, and go home", False),
    ("5_sensitive_confirm", "Open WhatsApp and send Rahul a message saying I am on the way", True),
]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _mock_runner(cmd, **kwargs):
    joined = " ".join(cmd)
    if "devices -l" in joined:
        return subprocess.CompletedProcess(
            cmd, 0, "List of devices attached\nemulator-5554 device model:Pixel\n", ""
        )
    if "dumpsys battery" in joined:
        return subprocess.CompletedProcess(cmd, 0, "level: 85\nstatus: 2\n", "")
    if "dumpsys window" in joined or "wm size" in joined:
        return subprocess.CompletedProcess(cmd, 0, "Physical size: 1080x2340", "")
    return subprocess.CompletedProcess(cmd, 0, "OK", "")


def run_benchmark(iterations: int = 3, live_device: str | None = None, live_artemis: bool = False) -> dict:
    if live_device:
        adb_svc = ADBService()
    else:
        adb_svc = ADBService(adb_bin="adb", runner=_mock_runner)

    class BenchMockArtemis:
        def cancel(self):
            return False

        def run_goal(self, goal, serial, request_id, **kwargs):
            cb = kwargs.get("on_task_completed")
            if cb:
                cb({"request_id": request_id, "ok": True, "explanation": "Mocked Artemis complete"})
            return ArtemisResult(
                True,
                False,
                0,
                "Completed WhatsApp message.",
                metrics={"llm_calls": 2, "screenshots_captured": 2, "adb_calls": 2, "retries": 0, "teardown_wait_ms": 12.0},
            )

    pipe = DhwaniPipeline(
        adb_service=adb_svc,
        artemis_runner=None if (live_device and live_artemis) else BenchMockArtemis(),
        memory_store=MemoryStore(ROOT / "logs" / "_bench_mem.json"),
        pending_store=PendingActionStore(ROOT / "logs" / "_bench_pending.json"),
    )
    pipe.memory.save_contact("rahul", "+919876543210")

    class FakeAudio:
        def record_utterance(self, output_path, **kwargs):
            with open(output_path, "wb") as f:
                f.write(b"RIFF" + b"\x00" * 512)
            return CaptureResult(True, output_path, "endpoint_detected", duration_s=0.5, speech_detected=True)

        def play_wav(self, audio_path, **kwargs):
            return True, None

    summary = {"mode": "LIVE_DEVICE" if live_device else "SIMULATED_HARNESS", "iterations": iterations, "categories": {}}

    for cat_name, command, is_sensitive in BENCH_SCENARIOS:
        exec_times_ms = []
        emit_delays_ms = []
        tts_init_ms = []
        llm_calls = []
        screenshots = []
        adb_calls = []
        retries = []

        for it in range(iterations):
            req_id = f"bench-{cat_name}-{it}-{int(time.time() * 1000)}"
            pipe.pending.clear()
            events = []
            t_start = time.perf_counter()

            res = pipe.process_command(
                text=command,
                selected_device=live_device or "emulator-5554",
                request_id=req_id,
                confirmed=True if is_sensitive else False,
                emit_event=lambda n, p: events.append((n, p, time.monotonic())),
            )
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            exec_times_ms.append(elapsed_ms)

            mono = res.get("timings_mono") or {}
            ver_done = mono.get("task_verification_completed")
            emit_done = mono.get("task_completion_emitted")
            if ver_done and emit_done:
                emit_delays_ms.append(max(0.0, (emit_done - ver_done) * 1000.0))

            # Measure TTS initiation via VoiceSessionManager._finalize_pipeline_result
            sess = VoiceSessionManager(
                pipeline=pipe,
                audio_manager=FakeAudio(),
                stt_fn=lambda p, lang="en-IN": gb.STTResult(True, "recognized", transcript=command, language_code="en-IN", latency_ms=50.0),
                tts_fn=lambda text, output_path, lang="en-IN", voice="Lakshmi": (
                    Path(output_path).write_bytes(b"RIFF" + b"\x00" * 200),
                    gb.TTSResult(True, "synthesized", audio_path=output_path, language_code=lang, voice=voice, bytes_len=204, latency_ms=20.0),
                )[1],
                emit_event=lambda *_: None,
                work_dir=ROOT / "logs",
            )
            cap = CaptureResult(True, None, "endpoint_detected", duration_s=0.5, speech_detected=True)
            stt = gb.STTResult(True, "recognized", transcript=command, language_code="en-IN", latency_ms=50.0)
            sess._req_mono[req_id] = dict(mono)
            sess.state_machine.begin_request(req_id, VoiceState.LISTENING)
            for st_val in (
                VoiceState.SPEECH_DETECTED,
                VoiceState.RECORDING,
                VoiceState.ENDPOINT_DETECTED,
                VoiceState.PROCESSING,
                VoiceState.TRANSCRIBING,
                VoiceState.UNDERSTANDING,
                VoiceState.EXECUTING,
            ):
                sess.state_machine.transition(req_id, st_val)
            sess._finalize_pipeline_result(req_id, res, "en-IN", cap, stt)
            rep = sess._last_latency_report or {}
            ti = (rep.get("durations_ms") or {}).get("tts_initiation_ms")
            if ti is not None:
                tts_init_ms.append(ti)

            art_m = res.get("artemis_metrics") or {}
            plan_steps = (res.get("task_plan") or {}).get("steps") or []
            llm_calls.append(int(art_m.get("llm_calls", 0)))
            screenshots.append(int(art_m.get("screenshots_captured", 0)))
            adb_step_cnt = sum(1 for s in plan_steps if s.get("route") == "FAST_PATH_ADB")
            adb_calls.append(int(art_m.get("adb_calls", 0)) + adb_step_cnt)
            retries.append(sum(int(s.get("retries", 0)) for s in plan_steps))

        summary["categories"][cat_name] = {
            "command": command,
            "samples": iterations,
            "exec_p50_ms": round(statistics.median(exec_times_ms), 2),
            "exec_p95_ms": _percentile(exec_times_ms, 95),
            "exec_max_ms": round(max(exec_times_ms), 2),
            "completion_emit_delay_p50_ms": round(statistics.median(emit_delays_ms), 2) if emit_delays_ms else 0.0,
            "tts_initiation_p50_ms": round(statistics.median(tts_init_ms), 2) if tts_init_ms else 0.0,
            "avg_llm_calls": round(sum(llm_calls) / len(llm_calls), 2),
            "avg_screenshots": round(sum(screenshots) / len(screenshots), 2),
            "avg_adb_calls": round(sum(adb_calls) / len(adb_calls), 2),
            "total_retries": sum(retries),
        }

    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--iterations", type=int, default=3)
    ap.add_argument("--live-device", type=str, default=None)
    ap.add_argument("--live-artemis", action="store_true")
    args = ap.parse_args()
    out = run_benchmark(args.iterations, args.live_device, args.live_artemis)
    print(json.dumps(out, indent=2))

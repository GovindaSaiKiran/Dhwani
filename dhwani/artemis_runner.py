"""Controlled integration with the existing Artemis agent framework."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import subprocess
import sys
import threading
import time

from dhwani.config import (
    ARTEMIS_DIR,
    ARTEMIS_TIMEOUT_SEC,
    find_artemis_python,
    sanitize_diagnostic_text,
)


@dataclass
class ArtemisResult:
    ok: bool
    cancelled: bool
    returncode: int
    message: str
    output_excerpt: str = ""
    partial: bool = False
    completed_steps: list[str] | None = None
    explanation: str = ""
    metrics: dict = field(default_factory=dict)


class ArtemisRunner:
    """Runs complex multi-step UI goals via `python -m artemis run ... --standalone`."""

    def __init__(self, artemis_dir=ARTEMIS_DIR, python_bin: str | None = None):
        self.artemis_dir = artemis_dir
        self.python_bin = python_bin or find_artemis_python()
        self._lock = threading.Lock()
        self._active_proc: subprocess.Popen | None = None
        self._aborted = False

    def is_running(self) -> bool:
        with self._lock:
            return self._active_proc is not None and self._active_proc.poll() is None

    def cancel(self) -> bool:
        """Terminate ONLY the active Artemis subprocess tree if running."""
        with self._lock:
            proc = self._active_proc
            if proc is None:
                return False
            self._aborted = True
            pid = proc.pid
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False, timeout=5)
            else:
                proc.terminate()
                proc.wait(timeout=3)
            return True
        except Exception:
            try:
                proc.kill()
                return True
            except Exception:
                return False

    def run_goal(
        self,
        goal: str,
        serial: str,
        request_id: str,
        profile: str | None = None,
        timeout: float = ARTEMIS_TIMEOUT_SEC,
        on_output=None,
        on_progress=None,
        on_task_completed=None,
        enable_video: bool = False,
        post_completion_grace_s: float = 3.0,
    ) -> ArtemisResult:
        """Execute a validated complex goal via Artemis standalone CLI with fast-teardown flags."""
        if not goal or not goal.strip():
            return ArtemisResult(False, False, -1, "Empty goal cannot be sent to Artemis.")
        if not serial:
            return ArtemisResult(False, False, -1, "Target device serial is required for Artemis.")
        if not (self.artemis_dir / "artemis").exists():
            return ArtemisResult(False, False, -1, "Artemis framework directory not found.")

        t_init_start = time.monotonic()
        chosen_profile = profile or os.getenv("ARTEMIS_DEFAULT_PROFILE", "flash")
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["ARTEMIS_STANDALONE"] = "1"
        env["ARTEMIS_MEMORY_FLUSH_TIMEOUT_S"] = env.get("ARTEMIS_MEMORY_FLUSH_TIMEOUT_S", "0.5")
        env["ARTEMIS_SKIP_TRACE_GIF"] = env.get("ARTEMIS_SKIP_TRACE_GIF", "1")
        env["DHWANI_REQUEST_ID"] = request_id

        venv_site = str(self.artemis_dir / ".venv" / "Lib" / "site-packages")
        client_src = str(self.artemis_dir / "packages" / "artemis-client" / "src")
        extra = [str(self.artemis_dir), venv_site, client_src]
        if env.get("PYTHONPATH"):
            extra.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(extra)

        cmd = [
            self.python_bin,
            "-u",
            "-m",
            "artemis",
            "run",
            goal.strip(),
            "-s",
            serial,
            "--profile",
            chosen_profile,
            "--standalone",
            "--disable-step-summarizer",
            "--disable-outputter",
            "--disable-planner-validation",
        ]
        if not enable_video:
            cmd.append("--without-video-recording-tools")

        output_lines: list[str] = []
        completed_steps: list[str] = []
        step_counter = 0
        metrics: dict = {
            "artemis_init_started": t_init_start,
            "artemis_init_completed": None,
            "first_llm_request_started": None,
            "first_llm_response_received": None,
            "task_verification_started": None,
            "task_verification_completed": None,
            "task_completion_detected": None,
            "llm_calls": 0,
            "screenshots_captured": 0,
            "adb_calls": 0,
            "retries": 0,
            "teardown_wait_ms": 0.0,
        }
        completion_event = threading.Event()
        completion_state = {"succeeded": False, "explanation": ""}

        def _parse_milestone(line: str) -> str | None:
            m = re.search(
                r"(?:Step\s+\d+|Turn\s+\d+|Executing\s+Flash\s+tool:|\[(?:Operator|Planner|Progress)\]|Completed:|Executing:|Opened\s+[^\.]+)(.*)",
                line,
                re.IGNORECASE,
            )
            if m:
                clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
                if len(clean) > 8 and "traceback" not in clean.lower():
                    return clean[:160]
            return None

        with self._lock:
            self._aborted = False
            try:
                self._active_proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.artemis_dir),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
            except Exception as exc:
                self._active_proc = None
                return ArtemisResult(
                    False,
                    False,
                    -1,
                    f"Failed to start Artemis: {sanitize_diagnostic_text(str(exc))}",
                    metrics=metrics,
                )

        proc = self._active_proc

        def _reader():
            nonlocal step_counter
            if not proc.stdout:
                return
            for line in iter(proc.stdout.readline, ""):
                now = time.monotonic()
                clean_line = sanitize_diagnostic_text(line.rstrip())
                if not clean_line:
                    continue
                output_lines.append(clean_line)
                low = clean_line.lower()

                if metrics["artemis_init_completed"] is None and (
                    "invoking flashrunner" in low
                    or "device environment is ready" in low
                    or "invoking graph" in low
                ):
                    metrics["artemis_init_completed"] = now

                if "artemis flash turn" in low or ("step " in low and "---" in low):
                    metrics["llm_calls"] += 1
                    if metrics["first_llm_request_started"] is None:
                        metrics["first_llm_request_started"] = now
                if "flashrunner received response" in low or "llm usage" in low:
                    if metrics["first_llm_response_received"] is None:
                        metrics["first_llm_response_received"] = now
                if "[adb]" in low or "adb_driver" in low:
                    metrics["adb_calls"] += 1
                if "screenshot" in low and ("captur" in low or "post_image_name" in low):
                    metrics["screenshots_captured"] += 1
                if "retrying" in low or "rate_limit" in low or "429" in low:
                    metrics["retries"] += 1

                if "executing flash tool: report_task_status" in low:
                    if metrics["task_verification_started"] is None:
                        metrics["task_verification_started"] = now
                    m_exp = re.search(r"['\"]explanation['\"]\s*:\s*(['\"])(.*?)\1", clean_line)
                    if m_exp:
                        completion_state["explanation"] = m_exp.group(2)

                if ("automation '" in low and "is success" in low) or "task completed successfully" in low:
                    if metrics["task_verification_started"] is None:
                        metrics["task_verification_started"] = now
                    metrics["task_verification_completed"] = now
                    metrics["task_completion_detected"] = now
                    completion_state["succeeded"] = True
                    completion_event.set()
                    if on_task_completed:
                        try:
                            on_task_completed({
                                "request_id": request_id,
                                "ok": True,
                                "explanation": completion_state["explanation"],
                                "completed_steps": list(completed_steps),
                                "timestamp": now,
                            })
                        except Exception:
                            pass

                milestone = _parse_milestone(clean_line)
                if milestone:
                    step_counter += 1
                    completed_steps.append(milestone)
                    if on_progress:
                        try:
                            on_progress({
                                "request_id": request_id,
                                "step": step_counter,
                                "status": "IN_PROGRESS",
                                "detail": milestone,
                                "timestamp": now,
                            })
                        except Exception:
                            pass
                if on_output:
                    try:
                        on_output(clean_line)
                    except Exception:
                        pass
            try:
                proc.stdout.close()
            except Exception:
                pass

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        timed_out = False
        early_teardown_terminated = False
        start_wait = time.monotonic()
        deadline = start_wait + max(1.0, float(timeout))
        while True:
            rc_poll = proc.poll()
            if rc_poll is not None:
                break
            now = time.monotonic()
            if completion_event.is_set() and completion_state["succeeded"]:
                t_done = metrics["task_completion_detected"] or now
                if now - t_done >= max(0.3, float(post_completion_grace_s)):
                    # Android work + DataEngine session completion ALREADY finished;
                    # do not stall 25s+ on post-task trace/summarizer cleanup.
                    early_teardown_terminated = True
                    try:
                        if sys.platform == "win32":
                            subprocess.run(
                                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                capture_output=True,
                                check=False,
                                timeout=3,
                            )
                        else:
                            proc.terminate()
                            proc.wait(timeout=1.5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    break
            if now >= deadline:
                timed_out = True
                self.cancel()
                break
            time.sleep(0.05)

        if metrics["task_completion_detected"] is not None:
            metrics["teardown_wait_ms"] = round((time.monotonic() - metrics["task_completion_detected"]) * 1000.0, 2)

        reader_thread.join(timeout=1.5)

        with self._lock:
            was_aborted = self._aborted and not early_teardown_terminated
            rc = proc.returncode if proc.returncode is not None else (0 if early_teardown_terminated else -1)
            self._active_proc = None

        excerpt = "\n".join(output_lines[-15:])
        if timed_out:
            is_partial = len(completed_steps) > 0
            msg = (
                f"Partially completed ({completed_steps[-1]}), but timed out after {timeout:.0f}s."
                if is_partial
                else f"Artemis task timed out after {timeout:.0f}s."
            )
            return ArtemisResult(False, False, rc, msg, excerpt, partial=is_partial, completed_steps=completed_steps, metrics=metrics)
        if was_aborted:
            return ArtemisResult(False, True, rc, "Artemis task was cancelled by user.", excerpt, completed_steps=completed_steps, metrics=metrics)
        if rc == 0 or completion_state["succeeded"]:
            expl = completion_state["explanation"]
            msg = expl if expl else "Artemis completed the multi-step task."
            return ArtemisResult(True, False, 0, sanitize_diagnostic_text(msg), excerpt, completed_steps=completed_steps, explanation=expl, metrics=metrics)

        # Extract meaningful error line if present
        err_hint = ""
        for ln in reversed(output_lines):
            if any(tok in ln.lower() for tok in ("error", "failed", "missing api key", "exception", "authentication")):
                err_hint = ln
                break
        is_partial = len(completed_steps) > 0
        if is_partial:
            msg = f"Partially completed ({completed_steps[-1]}), then failed (exit code {rc})" + (f": {err_hint}" if err_hint else ".")
        else:
            msg = f"Artemis failed (exit code {rc})" + (f": {err_hint}" if err_hint else ".")
        return ArtemisResult(False, False, rc, sanitize_diagnostic_text(msg), excerpt, partial=is_partial, completed_steps=completed_steps, metrics=metrics)

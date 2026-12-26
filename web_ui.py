# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Playful Neo-Humanist Minimalist Web Console for Artemis Voice OS.

Inspired by modern design software (Figma, Notion, Craft):
- Pure white backdrop (#FFFFFF), ultra-light borders (#F1F3F5, #E2E8F0)
- Tight ultra-bold display typography (Plus Jakarta Sans)
- Tactile candy-colored interactive components & tokens
- Pan-Indian Multilingual Support (Telugu, Tamil, Kannada, Hindi, Marathi, Odia, English)
- Interactive Confirmation & Disambiguation Banner with [Yes, Proceed] & [No, Cancel]
- Non-blocking real-time streaming subprocess of voice_commander.py
- Live synchronization with user_memory.json & device contacts
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from flask import Flask, jsonify, render_template_string, request, send_file
from flask_socketio import SocketIO, emit
import requests

from dhwani.audio_capture import AudioManager
from dhwani.config import (
    MEMORY_FILE as DHWANI_MEMORY_FILE,
    WORKSPACE_DIR as DHWANI_WORKSPACE_DIR,
    find_adb_binary,
    get_flask_secret_key,
    sanitize_diagnostic_text,
)
from dhwani.pipeline import DhwaniPipeline
from dhwani.voice_session import VoiceSessionManager
from dhwani.voice_state import VoiceState
from dhwani.voice_provider import (
    PAN_INDIAN_LANGUAGES,
    get_available_voices,
    get_provider_status,
    play_audio_file,
    resolve_language,
    synthesize_speech,
)

# ==============================================================================
# Configuration & Paths
# ==============================================================================
WORKSPACE_DIR = DHWANI_WORKSPACE_DIR
PYTHON_BIN = sys.executable
VOICE_COMMANDER_SCRIPT = WORKSPACE_DIR / "voice_commander.py"
MEMORY_FILE = DHWANI_MEMORY_FILE
ADB_BIN = find_adb_binary()

def _emit_pipeline_event(event_name: str, payload: dict):
    """Emit structured Socket.IO events safely."""
    socketio.emit(event_name, payload)
    ts = time.strftime("%H:%M:%S")
    req_id = payload.get("request_id")
    if event_name == "stage_update":
        st = payload.get("stage", "")
        status = payload.get("status", "")
        detail = payload.get("detail", "")
        badge = "SYS"
        if st == "routing":
            badge = "FAST" if "FAST_PATH" in detail else ("ARTEMIS" if "ARTEMIS" in detail else "SYS")
        elif st in {"adb_execution", "artemis_execution"}:
            badge = "ERROR" if status in {"failed", "device_unavailable", "timed_out"} else ("FAST" if st == "adb_execution" else "ARTEMIS")
        elif st == "confirmation":
            badge = "CONFIRM"
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": badge,
            "line": f"[{st}] ({status}) {detail}",
            "timestamp": ts,
        })
    elif event_name == "voice_state":
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "STT" if payload.get("state") in {"LISTENING", "SPEECH_DETECTED", "RECORDING", "ENDPOINT_DETECTED", "TRANSCRIBING"} else "SYS",
            "line": f"[VoiceState] {payload.get('from_state')} -> {payload.get('state')} ({payload.get('detail', '')})",
            "timestamp": ts,
        })
    elif event_name == "wake_word_state":
        socketio.emit("wake_word_state", payload)
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "ERROR" if payload.get("status") in {"mic_unavailable", "recognition_failed"} else "WAKE",
            "line": f"[WakeWord:{payload.get('wake_word', 'meow').upper()}] {payload.get('status')} — {payload.get('detail', '')}",
            "timestamp": ts,
        })
    elif event_name == "tts_status":
        st = payload.get("status", "")
        if st in {"speaking", "tts_failed"}:
            socketio.emit("log_event", {
                "request_id": req_id,
                "type": "ERROR" if st == "tts_failed" else "TTS",
                "line": f"[TTS:{st}] {payload.get('error') or payload.get('text', '')}",
                "timestamp": ts,
            })
    elif event_name == "task_progress":
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "ARTEMIS",
            "line": f"[Progress Step {payload.get('step')}] {payload.get('detail', '')}",
            "timestamp": ts,
        })
    elif event_name == "task_plan_update":
        plan = payload.get("plan") or payload
        if isinstance(plan, dict) and plan.get("task_id"):
            global _last_multitask_plan
            _last_multitask_plan = plan
            st = plan.get("state", "")
            if st in {"PLANNING", "WAITING_FOR_USER", "COMPLETED", "PARTIAL_COMPLETION", "FAILED", "CANCELLED"}:
                socketio.emit("log_event", {
                    "request_id": req_id or plan.get("task_id"),
                    "type": "SYS" if st in {"PLANNING", "COMPLETED"} else ("CONFIRM" if st == "WAITING_FOR_USER" else "ERROR"),
                    "line": f"[Multitask:{st}] {plan.get('execution_route')} | {len(plan.get('completed_steps') or [])}/{plan.get('total_planned_steps', 0)} steps | TTS={plan.get('tts_status', 'PENDING')}",
                    "timestamp": ts,
                })
    elif event_name == "ui_observation":
        snap = payload.get("snapshot") or {}
        socketio.emit("ui_diagnostics", {"kind": "observation", "request_id": req_id, "step": payload.get("step"), "snapshot": snap})
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "SYS",
            "line": f"[UI:{snap.get('ui_framework', 'unknown')}] pkg={snap.get('foreground_package')} | elements={snap.get('total_elements', 0)} | quality={snap.get('accessibility_quality', 'unknown')}",
            "timestamp": ts,
        })
    elif event_name == "autonomous_step":
        tr = payload.get("trace") or {}
        socketio.emit("ui_diagnostics", {"kind": "step", "request_id": req_id, "step": payload.get("step"), "trace": tr})
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "ARTEMIS" if tr.get("ok") else "ERROR",
            "line": f"[Auto:{tr.get('risk_level', 'LOW')}] {tr.get('execution_method')} '{tr.get('target_control') or tr.get('intended_outcome')}' -> {tr.get('result_message', '')}",
            "timestamp": ts,
        })
    elif event_name == "safety_pause":
        socketio.emit("ui_diagnostics", {"kind": "safety_pause", "request_id": req_id, **payload})
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "CONFIRM",
            "line": f"[SafetyPause] {payload.get('reason', 'verification')}: {payload.get('message', '')}",
            "timestamp": ts,
        })
    elif event_name == "maps_diagnostics":
        socketio.emit("maps_diagnostics", {"request_id": req_id, **payload})
        env = payload.get("environment") or {}
        scr = payload.get("screen") or {}
        socketio.emit("log_event", {
            "request_id": req_id,
            "type": "ADB" if payload.get("ok") else "ERROR",
            "line": f"[Maps:{payload.get('status', 'unknown')}] pkg={env.get('maps_package', 'maps')} loc={env.get('location_mode')} scr={scr.get('screen_type', '--')} uri={payload.get('intent_uri', '')}",
            "timestamp": ts,
        })


_last_multitask_plan: dict | None = None


pipeline = DhwaniPipeline()
voice_session = VoiceSessionManager(pipeline=pipeline, emit_event=_emit_pipeline_event)


def get_connected_devices() -> list:
    """Discover all connected ADB devices and emulators (all states)."""
    return pipeline.adb.discover_devices().devices


def get_default_device() -> str:
    env_target = (os.getenv("TARGET_DEVICE_SERIAL") or "").strip()
    if env_target:
        return env_target
    disc = pipeline.adb.discover_devices()
    if len(disc.ready_devices) == 1:
        return disc.ready_devices[0]["serial"]
    return ""


TARGET_DEVICE_SERIAL = get_default_device()

app = Flask(__name__)
app.config["SECRET_KEY"] = get_flask_secret_key()
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

execution_lock = threading.Lock()
current_process = None


# ==============================================================================
# Memory Vault Helper Functions
# ==============================================================================
def load_memory_vault() -> dict:
    """Read structured user contacts and profile from user_memory.json."""
    return pipeline.memory.load()


# ==============================================================================
# Subprocess Runner with Unbuffered Line-by-Line Streaming
# ==============================================================================
def run_voice_commander_streaming(cmd_args: list, mode_name: str = "LIVE"):
    """Execute voice_commander.py in a background thread and stream outputs via SocketIO."""
    global current_process
    with execution_lock:
        socketio.emit("tx_start", {"mode": mode_name})
        socketio.emit("log_event", {
            "type": "SYS",
            "line": f"Broadcast engaged [{mode_name}] // Device: {TARGET_DEVICE_SERIAL}",
            "timestamp": time.strftime("%H:%M:%S")
        })

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["ANDROID_USER_HOME"] = str(WORKSPACE_DIR / ".android")
        env["ARTEMIS_STANDALONE"] = "1"
        if "--voice" in cmd_args:
            v_idx = cmd_args.index("--voice")
            if v_idx + 1 < len(cmd_args):
                env["ACTIVE_VOICE"] = cmd_args[v_idx + 1]
        artemis_dir = WORKSPACE_DIR / "artemis"
        venv_site = str(artemis_dir / ".venv" / "Lib" / "site-packages")
        client_src = str(artemis_dir / "packages" / "artemis-client" / "src")
        extra_paths = [str(WORKSPACE_DIR), str(artemis_dir), venv_site, client_src]
        existing_pp = env.get("PYTHONPATH", "")
        if existing_pp:
            extra_paths.append(existing_pp)
        env["PYTHONPATH"] = os.pathsep.join(extra_paths)

        actual_args = list(cmd_args)
        if "--device" not in actual_args and "-d" not in actual_args:
            actual_args = ["--device", TARGET_DEVICE_SERIAL] + actual_args
        full_cmd = [PYTHON_BIN, "-u", str(VOICE_COMMANDER_SCRIPT)] + actual_args

        try:
            current_process = subprocess.Popen(
                full_cmd,
                cwd=str(WORKSPACE_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                universal_newlines=True,
                env=env,
                encoding="utf-8",
                errors="replace"
            )

            for raw_line in iter(current_process.stdout.readline, ""):
                if not raw_line:
                    break
                line = raw_line.strip()
                if not line:
                    continue

                ts = time.strftime("%H:%M:%S")
                log_type = "STREAM"

                # 0. Wake-Word Detection & Filtered Ambient Speech
                if "[WakeWord]" in line:
                    if "Trigger detected" in line or "Trigger + Command" in line or "Command received during active window" in line:
                        log_type = "WAKE"
                        socketio.emit("wake_activated", {"line": line})
                    elif "Ambient conversation filtered" in line:
                        log_type = "FILTER"
                        socketio.emit("wake_filtered", {"line": line})
                    else:
                        log_type = "WAKE"

                # 1. Emergency Stop Intent
                elif "[Router:Emergency]" in line:
                    log_type = "SYS"
                    socketio.emit("task_stopped", {"line": line})

                # 2. Interactive Disambiguation / User Confirmation Check
                elif "[Ask-User]" in line:
                    log_type = "CONFIRM"
                    q_match = re.search(r"\[Ask-User\]\s*(.+)", line)
                    question = q_match.group(1).strip() if q_match else line
                    socketio.emit("ask_user_confirmation", {"question": question})

                # 3. STT Speech Decoded
                elif "Transcribed:" in line or "Transcribed (" in line:
                    log_type = "STT"
                    match = re.search(r'Transcribed(?:\s*\([^\)]*\))?:\s*["\']?([^"\']+)["\']?', line)
                    if match:
                        decoded_speech = match.group(1).strip()
                        socketio.emit("speech_decoded", {"text": decoded_speech})
                elif "[Microphone:VAD]" in line or "[Recording]" in line or "Listening with auto-silence" in line:
                    log_type = "STT"
                    socketio.emit("recording_active", {"vad": True})
                elif "Auto-silence cutoff" in line or "Recording finished" in line or "Max timeout reached" in line:
                    log_type = "STT"
                    socketio.emit("recording_finished", {})

                # 4. Fast-Path ADB Action
                elif "Fast-Path" in line or "⚡" in line or "Instant" in line or "[Fast-Path]" in line or "[Router:Fast]" in line or "[Router:Call]" in line or "[Router:WhatsApp]" in line:
                    log_type = "FAST"
                    socketio.emit("routing_state", {
                        "mode": "FAST",
                        "label": "⚡ 12ms Fast ADB Intent",
                        "color": "#22C55E",
                        "badge": "FAST ADB"
                    })

                # 5. Artemis Vision Fallback
                elif "Artemis" in line or "Autonomous" in line or "Dispatching" in line or "Flash Turn" in line:
                    log_type = "ARTEMIS"
                    socketio.emit("routing_state", {
                        "mode": "ARTEMIS",
                        "label": "🤖 Artemis Flash Vision",
                        "color": "#F59E0B",
                        "badge": "VISION AGENT"
                    })

                # 6. TTS Feedback
                elif "Synthesizing:" in line or "Synthesizing (" in line or "[TTS]" in line:
                    log_type = "TTS"
                    match = re.search(r'Synthesizing(?:\s*\([^\)]*\))?:\s*["\']?([^"\']+)["\']?', line)
                    if match:
                        tts_text = match.group(1).strip()
                        socketio.emit("tts_event", {"text": tts_text})

                # 7. Memory updates
                elif "[Memory]" in line:
                    log_type = "MEMORY"
                    updated_mem = load_memory_vault()
                    socketio.emit("memory_updated", updated_mem)

                # 8. Real-time Telemetry & Latency Breakdown
                elif "[Telemetry]" in line and "TIMING BREAKDOWN:" in line:
                    log_type = "STREAM"
                    match = re.search(r"VAD=([\d\.]+)s\s*\|\s*STT=([\d\.]+)ms\s*\|\s*Router=([\d\.]+)ms\s*\|\s*Exec=([\d\.]+)ms\s*\|\s*TTS=([\d\.]+)ms\s*\|\s*Total=([\d\.]+)ms", line)
                    if match:
                        socketio.emit("telemetry_timing", {
                            "vad": f"{match.group(1)}s",
                            "stt": f"{match.group(2)}ms",
                            "router": f"{match.group(3)}ms",
                            "exec": f"{match.group(4)}ms",
                            "tts": f"{match.group(5)}ms",
                            "total": f"{match.group(6)}ms",
                        })

                # Mirror to server terminal
                print(f"[{ts}] [{log_type}] {line}", flush=True)

                # Emit to connected browser client
                socketio.emit("log_event", {
                    "type": log_type,
                    "line": line,
                    "timestamp": ts
                })

            current_process.stdout.close()
            ret_code = current_process.wait()

            status_str = "Completed cleanly" if ret_code == 0 else f"Exit code {ret_code}"
            socketio.emit("log_event", {
                "type": "SYS",
                "line": f"Execution finished ({status_str})",
                "timestamp": time.strftime("%H:%M:%S")
            })

        except Exception as e:
            socketio.emit("log_event", {
                "type": "ERROR",
                "line": f"Subprocess fault: {str(e)}",
                "timestamp": time.strftime("%H:%M:%S")
            })
        finally:
            current_process = None
            socketio.emit("tx_complete", {})
            socketio.emit("memory_updated", load_memory_vault())


# ==============================================================================
# HTML Template: Neo-Humanist Modern Design Console
# ==============================================================================
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Dhwani // Sarvam AI Voice OS for Android</title>
  
  <!-- Modern Clean Typography: Plus Jakarta Sans & JetBrains Mono -->
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Plus+Jakarta+Sans:wght@500;600;700;800;900&display=swap" rel="stylesheet">
  <script src="https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.5/socket.io.min.js"></script>

  <style>
    /* ==========================================================================
       NEO-HUMANIST MINIMALIST PLAYFUL DESIGN SYSTEM
       Pure White Canvas | Tight Bold Headlines | Tactile Candy Tokens
       ========================================================================== */
    :root {
      --bg-canvas: #FFFFFF;
      --bg-surface: #F8FAFC;
      --bg-subtle: #F1F5F9;
      --border-subtle: #F1F3F5;
      --border-strong: #E2E8F0;
      
      --ink-primary: #0F172A;
      --ink-secondary: #475569;
      --ink-tertiary: #94A3B8;

      /* Playful Candy Accent Tokens */
      --blue-500: #3B82F6;
      --blue-100: #EFF6FF;
      --blue-600: #2563EB;

      --lime-500: #22C55E;
      --lime-100: #F0FDF4;
      --lime-600: #16A34A;

      --amber-500: #F59E0B;
      --amber-100: #FEF3C7;
      --amber-600: #D97706;

      --rose-500: #EC4899;
      --rose-100: #FDF2F8;
      
      --purple-500: #8B5CF6;
      --purple-100: #F5F3FF;

      --shadow-sm: 0 1px 2px 0 rgba(15, 23, 42, 0.05);
      --shadow-md: 0 4px 16px -2px rgba(15, 23, 42, 0.06), 0 2px 4px -2px rgba(15, 23, 42, 0.04);
      --shadow-lg: 0 12px 32px -4px rgba(15, 23, 42, 0.08), 0 4px 12px -2px rgba(15, 23, 42, 0.03);
      --shadow-candy: 0 6px 20px -3px rgba(59, 130, 246, 0.25);
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      -webkit-font-smoothing: antialiased;
      -moz-osx-font-smoothing: grayscale;
    }

    body {
      background-color: var(--bg-canvas);
      background-image: radial-gradient(#E2E8F0 1.2px, transparent 1.2px);
      background-size: 28px 28px;
      color: var(--ink-primary);
      font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif;
      min-height: 100vh;
      overflow-x: hidden;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 24px 20px;
    }

    /* Main Responsive Container */
    .app-shell {
      width: 100%;
      max-width: 1080px;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }

    /* ==========================================================================
       TOP BAR & HEADER NAVIGATION
       ========================================================================== */
    .top-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 8px 0;
      flex-wrap: wrap;
      gap: 12px;
    }

    .brand-mark {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 800;
      font-size: 19px;
      letter-spacing: -0.03em;
      color: var(--ink-primary);
    }

    .brand-logo-disc {
      width: 32px;
      height: 32px;
      border-radius: 10px;
      background: linear-gradient(135deg, #3B82F6 0%, #8B5CF6 100%);
      display: flex;
      align-items: center;
      justify-content: center;
      color: white;
      font-size: 16px;
      box-shadow: 0 3px 10px rgba(59, 130, 246, 0.3);
    }

    .device-badge {
      display: flex;
      align-items: center;
      gap: 6px;
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      padding: 4px 12px;
      border-radius: 9999px;
      font-size: 12px;
      font-weight: 600;
      color: var(--ink-secondary);
    }

    .device-badge .pulse-dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--lime-500);
      box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.2);
      animation: pulse-ring 2s infinite;
    }

    @keyframes pulse-ring {
      0% { box-shadow: 0 0 0 0 rgba(34, 197, 94, 0.5); }
      70% { box-shadow: 0 0 0 6px rgba(34, 197, 94, 0); }
      100% { box-shadow: 0 0 0 0 rgba(34, 197, 94, 0); }
    }

    .header-pills {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }

    .status-pill {
      font-size: 11px;
      font-weight: 700;
      padding: 5px 12px;
      border-radius: 9999px;
      display: flex;
      align-items: center;
      gap: 5px;
      letter-spacing: -0.01em;
    }
    .status-pill.blue { background: var(--blue-100); color: var(--blue-600); }
    .status-pill.amber { background: var(--amber-100); color: var(--amber-600); }
    .status-pill.green { background: #DCFCE7; color: #15803D; border: 1px solid #86EFAC; }

    /* ==========================================================================
       PAN-INDIAN LANGUAGE & TIMBRE VOICE SELECTORS
       ========================================================================== */
    .selectors-wrapper {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }

    .lang-bar, .voice-bar {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      padding: 6px 12px;
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      border-radius: 9999px;
      width: fit-content;
      box-shadow: var(--shadow-sm);
    }

    .lang-label, .voice-label {
      font-size: 11px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--ink-tertiary);
      margin-right: 4px;
    }

    .lang-pill, .voice-pill {
      padding: 5px 12px;
      border-radius: 9999px;
      font-size: 12px;
      font-weight: 700;
      color: var(--ink-secondary);
      background: transparent;
      border: 1px solid transparent;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      transition: all 0.15s cubic-bezier(0.34, 1.56, 0.64, 1);
    }

    .lang-pill:hover, .voice-pill:hover {
      color: var(--ink-primary);
      background: #FFFFFF;
      border-color: var(--border-strong);
      transform: translateY(-1px);
    }

    .lang-pill.active {
      color: #FFFFFF;
      background: linear-gradient(135deg, #3B82F6 0%, #2563EB 100%);
      border-color: transparent;
      box-shadow: 0 2px 8px rgba(59, 130, 246, 0.35);
    }

    .voice-pill.active {
      color: #FFFFFF;
      background: linear-gradient(135deg, #10B981 0%, #059669 100%);
      border-color: transparent;
      box-shadow: 0 2px 8px rgba(16, 185, 129, 0.35);
    }

    .voice-sub {
      font-size: 10px;
      font-weight: 700;
      opacity: 0.85;
      background: rgba(0, 0, 0, 0.06);
      padding: 1px 6px;
      border-radius: 9999px;
    }

    .voice-pill.active .voice-sub {
      background: rgba(255, 255, 255, 0.25);
      color: #FFFFFF;
    }

    .voice-ack-badge {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 4px 10px;
      border-radius: 9999px;
      font-size: 11px;
      font-weight: 700;
      color: var(--ink-secondary);
      background: #F1F5F9;
      border: 1px solid var(--border-light);
      margin-left: 6px;
    }

    .pulse-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: #10B981;
      display: inline-block;
      box-shadow: 0 0 6px rgba(16, 185, 129, 0.6);
      animation: pulseAnim 1.8s infinite;
    }

    @keyframes pulseAnim {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.4; transform: scale(0.85); }
    }

    /* ==========================================================================
       HERO COMMAND & SPEECH UNIT
       ========================================================================== */
    .hero-card {
      background: var(--bg-canvas);
      border: 1px solid var(--border-strong);
      border-radius: 28px;
      padding: 32px 36px;
      box-shadow: var(--shadow-md);
      display: flex;
      flex-direction: column;
      gap: 20px;
      position: relative;
      overflow: hidden;
    }

    .hero-headline {
      font-size: 34px;
      font-weight: 800;
      letter-spacing: -0.04em;
      line-height: 1.2;
      color: var(--ink-primary);
    }

    .token-pill {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      vertical-align: middle;
      padding: 2px 14px;
      border-radius: 9999px;
      font-size: 20px;
      font-weight: 700;
      letter-spacing: -0.02em;
      box-shadow: var(--shadow-sm);
    }
    .token-pill.mic {
      background: linear-gradient(135deg, #3B82F6 0%, #60A5FA 100%);
      color: white;
    }
    .token-pill.device {
      background: linear-gradient(135deg, #22C55E 0%, #4ADE80 100%);
      color: white;
    }

    /* Live Transcript Bubble */
    .transcript-box {
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      border-radius: 20px;
      padding: 20px 24px;
      display: flex;
      flex-direction: column;
      gap: 12px;
      transition: all 0.25s ease;
    }
    .transcript-box.active {
      border-color: #93C5FD;
      background: #F8FAFF;
      box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.12);
    }

    .transcript-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
    }

    .transcript-tag {
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--ink-tertiary);
    }

    .route-candy-tag {
      font-size: 12px;
      font-weight: 700;
      padding: 4px 12px;
      border-radius: 9999px;
      background: var(--bg-subtle);
      color: var(--ink-secondary);
      display: flex;
      align-items: center;
      gap: 5px;
      transition: all 0.2s ease;
    }
    .route-candy-tag.fast {
      background: #DCFCE7;
      color: #15803D;
      border: 1px solid #86EFAC;
    }
    .route-candy-tag.artemis {
      background: #FEF3C7;
      color: #B45309;
      border: 1px solid #FCD34D;
    }

    .transcript-content {
      font-size: 26px;
      font-weight: 700;
      letter-spacing: -0.03em;
      color: var(--ink-primary);
      min-height: 40px;
      word-break: break-word;
    }
    .transcript-content.placeholder {
      color: #94A3B8;
      font-weight: 500;
    }

    /* ==========================================================================
       LATENCY TELEMETRY CANDY STRIP
       ========================================================================== */
    .latency-strip {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 14px;
      padding: 6px 12px;
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      border-radius: 12px;
      width: fit-content;
      box-shadow: var(--shadow-sm);
      transition: border-color 0.3s ease;
    }

    .latency-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 3px 10px;
      border-radius: 9999px;
      background: #FFFFFF;
      border: 1px solid var(--border-strong);
      font-size: 11px;
      font-weight: 600;
      color: var(--ink-secondary);
      transition: all 0.2s ease;
    }

    .latency-chip .chip-label {
      font-size: 10px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--ink-tertiary);
    }

    .latency-chip .chip-val {
      font-family: 'JetBrains Mono', monospace;
      font-weight: 700;
      font-size: 11px;
      color: var(--ink-primary);
    }

    .latency-chip.vad .chip-val { color: #0284C7; }
    .latency-chip.stt .chip-val { color: #2563EB; }
    .latency-chip.router .chip-val { color: #7C3AED; }
    .latency-chip.exec .chip-val { color: #16A34A; }
    .latency-chip.tts .chip-val { color: #D97706; }
    .latency-chip.total {
      background: #EFF6FF;
      border-color: #BFDBFE;
    }
    .latency-chip.total .chip-val {
      color: #1D4ED8;
      font-weight: 800;
    }

    /* ==========================================================================
       INTERACTIVE DISAMBIGUATION / CONFIRMATION BANNER
       ========================================================================== */
    .confirmation-banner {
      background: #FFFBEB;
      border: 1.5px solid #F59E0B;
      border-radius: 18px;
      padding: 16px 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      box-shadow: 0 6px 20px rgba(245, 158, 11, 0.15);
      animation: banner-pop 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
    }

    @keyframes banner-pop {
      0% { opacity: 0; transform: translateY(-8px) scale(0.98); }
      100% { opacity: 1; transform: translateY(0) scale(1); }
    }

    .confirm-content {
      display: flex;
      align-items: center;
      gap: 14px;
    }
    .confirm-icon {
      font-size: 26px;
      line-height: 1;
    }
    .confirm-title {
      font-size: 11px;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: #B45309;
    }
    .confirm-question {
      font-size: 15px;
      font-weight: 700;
      color: #78350F;
      margin-top: 2px;
    }

    .confirm-actions {
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .btn-confirm-yes {
      background: linear-gradient(135deg, #22C55E 0%, #16A34A 100%);
      color: white;
      border: none;
      border-radius: 9999px;
      padding: 8px 18px;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      box-shadow: 0 2px 8px rgba(34, 197, 94, 0.35);
      transition: all 0.15s ease;
    }
    .btn-confirm-yes:hover {
      transform: translateY(-1px);
      box-shadow: 0 4px 12px rgba(34, 197, 94, 0.45);
    }
    .btn-confirm-no {
      background: #FFFFFF;
      border: 1px solid #CBD5E1;
      color: #475569;
      border-radius: 9999px;
      padding: 8px 18px;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      transition: all 0.15s ease;
    }
    .btn-confirm-no:hover {
      background: #FEE2E2;
      border-color: #FECDD3;
      color: #DC2626;
      transform: translateY(-1px);
    }

    /* ==========================================================================
       TACTILE TRANSMITTER & CONTROLS ROW
       ========================================================================== */
    .transmitter-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 16px;
      padding-top: 4px;
    }

    .tactile-toggle-wrap {
      display: flex;
      align-items: center;
      gap: 16px;
    }

    .pill-transmitter {
      width: 230px;
      height: 56px;
      background: var(--bg-subtle);
      border: 2px solid var(--border-strong);
      border-radius: 9999px;
      padding: 3px;
      display: flex;
      align-items: center;
      cursor: pointer;
      position: relative;
      transition: all 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
      user-select: none;
    }
    .pill-transmitter:hover {
      border-color: #CBD5E1;
      transform: translateY(-1px);
    }
    .pill-transmitter:active {
      transform: translateY(1px);
    }

    .pill-thumb {
      width: 48px;
      height: 48px;
      border-radius: 50%;
      background: linear-gradient(135deg, #3B82F6 0%, #2563EB 100%);
      display: flex;
      align-items: center;
      justify-content: center;
      color: white;
      font-size: 20px;
      box-shadow: 0 4px 12px rgba(59, 130, 246, 0.35);
      transition: transform 0.35s cubic-bezier(0.34, 1.56, 0.64, 1), background 0.3s ease;
    }

    .pill-label {
      flex: 1;
      text-align: center;
      font-size: 14px;
      font-weight: 700;
      letter-spacing: -0.01em;
      color: var(--ink-secondary);
      padding-right: 12px;
      transition: color 0.2s ease;
    }

    /* Active Listening State for Pill Transmitter */
    .pill-transmitter.transmitting {
      background: #DCFCE7;
      border-color: #86EFAC;
      box-shadow: 0 0 24px rgba(34, 197, 94, 0.25);
    }
    .pill-transmitter.transmitting .pill-thumb {
      transform: translateX(170px);
      background: linear-gradient(135deg, #22C55E 0%, #16A34A 100%);
      box-shadow: 0 0 16px rgba(34, 197, 94, 0.6);
    }
    .pill-transmitter.transmitting .pill-label {
      color: #15803D;
      padding-left: 14px;
      padding-right: 0;
    }

    /* Tactile Stop / Cancel Button */
    .btn-stop-task {
      display: none;
      align-items: center;
      gap: 6px;
      background: #FEE2E2;
      border: 1px solid #FECDD3;
      border-radius: 9999px;
      padding: 10px 18px;
      font-size: 13px;
      font-weight: 700;
      color: #DC2626;
      cursor: pointer;
      box-shadow: 0 2px 8px rgba(220, 38, 38, 0.15);
      transition: all 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
      user-select: none;
    }
    .btn-stop-task.active {
      display: inline-flex;
      animation: stop-pop 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    .btn-stop-task:hover {
      background: #FCA5A5;
      color: #991B1B;
      transform: translateY(-2px) scale(1.03);
      box-shadow: 0 4px 12px rgba(220, 38, 38, 0.25);
    }
    .btn-stop-task:active {
      transform: translateY(1px);
    }
    .stop-icon {
      font-size: 13px;
    }

    /* Always-On Vinda Mode Toggle */
    .btn-always-listen {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      background: #F8FAFC;
      border: 1px solid #E2E8F0;
      border-radius: 9999px;
      padding: 10px 18px;
      font-size: 13px;
      font-weight: 700;
      color: #475569;
      cursor: pointer;
      box-shadow: 0 2px 6px rgba(0, 0, 0, 0.04);
      transition: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
      user-select: none;
    }
    .btn-always-listen:hover {
      background: #F1F5F9;
      color: #0F172A;
      transform: translateY(-1px);
    }
    .btn-always-listen.active {
      background: #ECFDF5;
      color: #059669;
      border-color: #10B981;
      box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.2), 0 2px 10px rgba(16, 185, 129, 0.25);
      animation: pulse-always-on 2s infinite ease-in-out;
    }
    @keyframes pulse-always-on {
      0%, 100% { box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.2), 0 2px 10px rgba(16, 185, 129, 0.25); }
      50% { box-shadow: 0 0 0 6px rgba(16, 185, 129, 0.1), 0 4px 14px rgba(16, 185, 129, 0.35); }
    }
    .vinda-icon {
      font-size: 14px;
    }

    @keyframes stop-pop {
      0% { opacity: 0; transform: scale(0.85); }
      100% { opacity: 1; transform: scale(1); }
    }

    /* Soundwave Equalizer Dots */
    .soundwave-cluster {
      display: flex;
      align-items: center;
      gap: 4px;
      height: 28px;
    }
    .wave-bar {
      width: 4px;
      height: 6px;
      border-radius: 9999px;
      background: #CBD5E1;
      transition: height 0.15s ease, background 0.2s ease;
    }
    .soundwave-cluster.active .wave-bar {
      background: #22C55E;
      animation: wave-bounce 0.8s infinite ease-in-out alternate;
    }
    .soundwave-cluster.active .wave-bar:nth-child(1) { animation-delay: 0.1s; }
    .soundwave-cluster.active .wave-bar:nth-child(2) { animation-delay: 0.3s; }
    .soundwave-cluster.active .wave-bar:nth-child(3) { animation-delay: 0.15s; }
    .soundwave-cluster.active .wave-bar:nth-child(4) { animation-delay: 0.4s; }
    .soundwave-cluster.active .wave-bar:nth-child(5) { animation-delay: 0.25s; }

    @keyframes wave-bounce {
      0% { height: 6px; }
      100% { height: 26px; }
    }

    /* Sleek Manual Prompt Bar */
    .prompt-input-bar {
      flex: 1;
      min-width: 280px;
      display: flex;
      align-items: center;
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      border-radius: 9999px;
      padding: 4px 6px 4px 18px;
      box-shadow: var(--shadow-sm);
      transition: all 0.2s ease;
    }
    .prompt-input-bar:focus-within {
      border-color: #3B82F6;
      box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.15);
      background: #FFFFFF;
    }
    .prompt-input-bar input {
      flex: 1;
      border: none;
      background: transparent;
      outline: none;
      font-size: 14px;
      font-family: inherit;
      color: var(--ink-primary);
    }
    .prompt-input-bar input::placeholder {
      color: var(--ink-tertiary);
    }
    .btn-run {
      background: linear-gradient(135deg, #3B82F6 0%, #2563EB 100%);
      color: white;
      border: none;
      border-radius: 9999px;
      padding: 8px 18px;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 5px;
      transition: all 0.15s ease;
      box-shadow: 0 2px 8px rgba(59, 130, 246, 0.3);
    }
    .btn-run:hover {
      transform: translateY(-1px);
      box-shadow: 0 4px 12px rgba(59, 130, 246, 0.4);
    }
    .btn-run:active {
      transform: translateY(1px);
    }

    /* ==========================================================================
       PLAYFUL QUICK-ACTION CANDY TOYS
       ========================================================================== */
    .quick-actions-bar {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      padding-top: 6px;
    }

    .action-pill {
      font-size: 13px;
      font-weight: 700;
      padding: 8px 16px;
      border-radius: 9999px;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 6px;
      box-shadow: var(--shadow-sm);
      transition: all 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
      user-select: none;
      border: 1px solid transparent;
    }
    .action-pill:hover {
      transform: translateY(-2px);
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
    }
    .action-pill:active {
      transform: translateY(1px);
    }

    .pill-blue   { background: #EFF6FF; color: #2563EB; border-color: #DBEAFE; }
    .pill-green  { background: #F0FDF4; color: #16A34A; border-color: #DCFCE7; }
    .pill-amber  { background: #FEF3C7; color: #D97706; border-color: #FDE68A; }
    .pill-rose   { background: #FDF2F8; color: #DB2777; border-color: #FCE7F3; }
    .pill-purple { background: #F5F3FF; color: #7C3AED; border-color: #EDE9FE; }
    .pill-cyan   { background: #ECFEFF; color: #0891B2; border-color: #CFFAFE; }
    .pill-slate  { background: #F1F5F9; color: #475569; border-color: #E2E8F0; }

    /* ==========================================================================
       TWO-COLUMN DASHBOARD GRID
       ========================================================================== */
    .dashboard-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 20px;
    }

    @media (max-width: 860px) {
      .dashboard-grid {
        grid-template-columns: 1fr;
      }
    }

    .card-panel {
      background: var(--bg-canvas);
      border: 1px solid var(--border-strong);
      border-radius: 24px;
      padding: 24px;
      box-shadow: var(--shadow-md);
      display: flex;
      flex-direction: column;
      gap: 16px;
    }

    .panel-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
    }

    .panel-title {
      font-size: 17px;
      font-weight: 800;
      letter-spacing: -0.02em;
      color: var(--ink-primary);
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .btn-sync {
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      border-radius: 9999px;
      padding: 4px 12px;
      font-size: 12px;
      font-weight: 600;
      color: var(--ink-secondary);
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .btn-sync:hover {
      background: #FFFFFF;
      color: var(--blue-600);
      border-color: #BFDBFE;
    }

    /* Contacts List & Profile Badges */
    .contacts-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
      max-height: 280px;
      overflow-y: auto;
      padding-right: 4px;
    }
    .contacts-list::-webkit-scrollbar {
      width: 4px;
    }
    .contacts-list::-webkit-scrollbar-thumb {
      background: #E2E8F0;
      border-radius: 4px;
    }

    .contact-item {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 10px 14px;
      background: var(--bg-surface);
      border: 1px solid var(--border-subtle);
      border-radius: 16px;
      transition: all 0.2s ease;
      cursor: pointer;
    }
    .contact-item:hover {
      border-color: #CBD5E1;
      background: #FFFFFF;
      transform: translateX(2px);
      box-shadow: var(--shadow-sm);
    }

    .contact-left {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .avatar-disc {
      width: 36px;
      height: 36px;
      border-radius: 12px;
      display: flex;
      align-items: center;
      justify-content: center;
      color: white;
      font-weight: 800;
      font-size: 14px;
      box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
    }

    .contact-details {
      display: flex;
      flex-direction: column;
    }
    .contact-name {
      font-weight: 700;
      font-size: 14px;
      color: var(--ink-primary);
      text-transform: capitalize;
    }
    .contact-meta {
      font-size: 12px;
      color: var(--ink-tertiary);
    }

    .contact-actions {
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .mini-pill-btn {
      background: #FFFFFF;
      border: 1px solid var(--border-strong);
      border-radius: 9999px;
      padding: 4px 10px;
      font-size: 11px;
      font-weight: 700;
      color: var(--ink-secondary);
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .mini-pill-btn:hover {
      background: var(--blue-100);
      border-color: #BFDBFE;
      color: var(--blue-600);
    }

    .btn-del {
      background: #FFFFFF;
      border: 1px solid var(--border-strong);
      border-radius: 9999px;
      width: 24px;
      height: 24px;
      padding: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 11px;
      font-weight: 700;
      color: #94A3B8;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .btn-del:hover {
      background: #FEE2E2;
      border-color: #FECDD3;
      color: #DC2626;
      transform: scale(1.08);
    }

    /* ==========================================================================
       INSPECTOR & SERIAL TERMINAL
       ========================================================================== */
    .terminal-container {
      background: var(--bg-surface);
      border: 1px solid var(--border-strong);
      border-radius: 18px;
      padding: 12px;
      height: 280px;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }

    .terminal-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding-bottom: 8px;
      border-bottom: 1px solid var(--border-subtle);
      margin-bottom: 8px;
    }

    .terminal-status {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      font-family: 'JetBrains Mono', monospace;
      color: var(--ink-secondary);
    }

    .terminal-logs {
      flex: 1;
      overflow-y: auto;
      font-family: 'JetBrains Mono', monospace;
      font-size: 12px;
      line-height: 1.6;
      display: flex;
      flex-direction: column;
      gap: 4px;
      padding-right: 4px;
    }
    .terminal-logs::-webkit-scrollbar {
      width: 4px;
    }
    .terminal-logs::-webkit-scrollbar-thumb {
      background: #E2E8F0;
      border-radius: 4px;
    }

    .log-entry {
      display: flex;
      align-items: baseline;
      gap: 8px;
      word-break: break-word;
    }
    .log-ts {
      color: var(--ink-tertiary);
      font-size: 10px;
      min-width: 55px;
    }

    .log-badge {
      font-size: 9px;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 4px;
      text-transform: uppercase;
      letter-spacing: 0.05em;
    }
    .log-badge.STT     { background: #E0F2FE; color: #0369A1; }
    .log-badge.FAST    { background: #DCFCE7; color: #15803D; font-weight: 800; }
    .log-badge.ARTEMIS { background: #FEF3C7; color: #B45309; }
    .log-badge.TTS     { background: #F3E8FF; color: #7E22CE; }
    .log-badge.SYS     { background: #F1F5F9; color: #475569; }
    .log-badge.CONFIRM { background: #FEF3C7; color: #D97706; font-weight: 800; }
    .log-badge.WAKE    { background: #CCFBF1; color: #0F766E; font-weight: 800; }
    .log-badge.FILTER  { background: #F1F5F9; color: #94A3B8; font-weight: 600; }
    .log-badge.ERROR   { background: #FEE2E2; color: #DC2626; font-weight: 800; }
    .log-badge.STREAM  { background: #F1F5F9; color: #64748B; }

    .log-text {
      color: var(--ink-primary);
      flex: 1;
    }

    /* Execution State & Diagnostics Panel */
    .state-pill {
      font-size: 11px;
      font-weight: 800;
      padding: 4px 12px;
      border-radius: 9999px;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      background: #F1F5F9;
      color: #475569;
    }
    .state-pill.idle       { background: #F1F5F9; color: #475569; }
    .state-pill.processing { background: #EFF6FF; color: #2563EB; }
    .state-pill.executing  { background: #FEF3C7; color: #B45309; }
    .state-pill.completed  { background: #DCFCE7; color: #15803D; }
    .state-pill.failed     { background: #FEE2E2; color: #DC2626; }
    .state-pill.cancelled  { background: #F1F5F9; color: #64748B; }
    .state-pill.waiting    { background: #FEF3C7; color: #D97706; }

    .device-alert {
      display: none;
      padding: 8px 14px;
      border-radius: 12px;
      font-size: 12px;
      font-weight: 600;
      background: #FEF3C7;
      color: #92400E;
      border: 1px solid #FDE68A;
    }
    .device-alert.error {
      background: #FEE2E2;
      color: #991B1B;
      border-color: #FECACA;
    }

    .diag-card {
      background: #F8FAFC;
      border: 1px solid var(--border-strong);
      border-radius: 16px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .diag-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 8px;
    }
    .diag-kv {
      background: #FFFFFF;
      border: 1px solid var(--border-subtle);
      border-radius: 10px;
      padding: 8px 10px;
    }
    .diag-k {
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--ink-tertiary);
      margin-bottom: 2px;
    }
    .diag-v {
      font-size: 12px;
      font-weight: 600;
      color: var(--ink-primary);
      font-family: 'JetBrains Mono', monospace;
      word-break: break-word;
    }
    .diag-stages {
      width: 100%;
      border-collapse: collapse;
      font-size: 11px;
      font-family: 'JetBrains Mono', monospace;
    }
    .diag-stages th, .diag-stages td {
      text-align: left;
      padding: 5px 8px;
      border-bottom: 1px solid var(--border-subtle);
    }
    .diag-stages th {
      color: var(--ink-tertiary);
      font-size: 10px;
      text-transform: uppercase;
    }

    .multitask-card {
      background: #FFFFFF;
      border: 1px solid var(--border-strong);
      border-radius: 16px;
      padding: 14px 16px;
      display: none;
      flex-direction: column;
      gap: 10px;
      box-shadow: 0 4px 16px rgba(15, 23, 42, 0.04);
    }
    .multitask-card.visible {
      display: flex;
    }
    .mt-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .mt-title {
      font-size: 12px;
      font-weight: 800;
      letter-spacing: 0.03em;
      text-transform: uppercase;
      color: var(--ink-primary);
    }
    .mt-state-badge {
      padding: 3px 10px;
      border-radius: 9999px;
      font-size: 11px;
      font-weight: 800;
      font-family: 'JetBrains Mono', monospace;
      background: #EFF6FF;
      color: #1D4ED8;
      border: 1px solid #BFDBFE;
    }
    .mt-state-badge.COMPLETED { background: #DCFCE7; color: #166534; border-color: #BBF7D0; }
    .mt-state-badge.PARTIAL_COMPLETION, .mt-state-badge.WAITING_FOR_USER { background: #FEF3C7; color: #92400E; border-color: #FDE68A; }
    .mt-state-badge.FAILED, .mt-state-badge.CANCELLED { background: #FEE2E2; color: #991B1B; border-color: #FECACA; }
    .mt-step-badge {
      padding: 2px 7px;
      border-radius: 9999px;
      font-size: 10px;
      font-weight: 700;
      display: inline-block;
    }
    .mt-step-badge.COMPLETED { background: #DCFCE7; color: #166534; }
    .mt-step-badge.RUNNING { background: #DBEAFE; color: #1E40AF; }
    .mt-step-badge.WAITING_FOR_USER { background: #FEF3C7; color: #92400E; }
    .mt-step-badge.FAILED { background: #FEE2E2; color: #991B1B; }
    .mt-step-badge.PENDING, .mt-step-badge.SKIPPED, .mt-step-badge.CANCELLED { background: #F1F5F9; color: #475569; }
  </style>
</head>
<body>

  <div class="app-shell">

    <!-- TOP BAR -->
    <header class="top-header">
      <div class="brand-mark">
        <div class="brand-logo-disc">🎙️</div>
        <span>Dhwani</span>
        <div class="device-badge" style="padding: 2px 10px;">
          <div id="devicePulseDot" class="pulse-dot"></div>
          <select id="deviceSelector" style="background: transparent; border: none; font-size: 11px; font-weight: 700; color: #1E293B; cursor: pointer; outline: none;">
            <option value="">Scanning ADB devices...</option>
          </select>
          <button id="btnRefreshDevices" type="button" title="Refresh ADB devices" style="background:none;border:none;cursor:pointer;font-size:12px;color:#475569;">↻</button>
        </div>
      </div>

      <div class="header-pills">
        <div id="providerBadge" class="status-pill blue" title="Active Voice Provider">Sarvam AI</div>
        <div id="execStatePill" class="state-pill idle">Idle</div>
        <div id="voiceStateBadge" class="status-pill blue">Mic: IDLE</div>
        <div id="ttsStatusBadge" class="status-pill amber">TTS: Ready</div>
      </div>
    </header>

    <div id="deviceAlert" class="device-alert"></div>

    <!-- PAN-INDIAN LANGUAGE & TIMBRE VOICE SELECTORS -->
    <div class="selectors-wrapper">
      <div class="lang-bar">
        <span class="lang-label">Language:</span>
        <button class="lang-pill active" data-lang="auto">Auto Detect</button>
        <button class="lang-pill" data-lang="en-IN">English EN</button>
        <button class="lang-pill" data-lang="te-IN">తెలుగు TE</button>
        <button class="lang-pill" data-lang="hi-IN">हिन्दी HI</button>
        <button class="lang-pill" data-lang="ta-IN">தமிழ் TA</button>
        <button class="lang-pill" data-lang="kn-IN">ಕನ್ನಡ KN</button>
        <button class="lang-pill" data-lang="ml-IN">മലയാളം ML</button>
        <button class="lang-pill" data-lang="bn-IN">বাংলা BN</button>
        <button class="lang-pill" data-lang="mr-IN">मराठी MR</button>
        <button class="lang-pill" data-lang="gu-IN">ગુજરાતી GU</button>
        <button class="lang-pill" data-lang="pa-IN">ਪੰਜਾਬੀ PA</button>
      </div>

      <div class="voice-bar" style="flex-wrap:wrap; width:100%;">
        <span class="voice-label">Audio &amp; Voice:</span>
        <select id="micSelector" title="Microphone Input Device" style="max-width:190px; font-size:11px; padding:4px 8px; border-radius:9999px; border:1px solid #E2E8F0; background:#FFF;">
          <option value="">Default Microphone</option>
        </select>
        <select id="speakerSelector" title="Speaker Output Device" style="max-width:190px; font-size:11px; padding:4px 8px; border-radius:9999px; border:1px solid #E2E8F0; background:#FFF;">
          <option value="">Default Speaker</option>
        </select>
        <label style="display:inline-flex; align-items:center; gap:5px; font-size:11px; font-weight:700; color:#475569; cursor:pointer; padding:4px 8px;">
          <input type="checkbox" id="chkVoiceResponses" checked> Voice Responses
        </label>
        <div id="wakeWordBar" role="region" aria-label="Wake Word Activation Controls" style="display:inline-flex; align-items:center; gap:8px; flex-wrap:wrap; margin-left:4px; padding:3px 10px; border-radius:9999px; border:1px solid #CBD5E1; background:#F8FAFC;">
          <button id="btnWakeWord" type="button" class="btn-sync" data-legacy-wake="MEOW" aria-pressed="false" aria-label="Toggle Wake Word Mode" title="Always-On Never-Off Wake Word: Hey Chinna / Chinna (legacy: MEOW)">🎙️ Wake Word (<span id="wakeWordNameBadge">CHINNA</span>): OFF</button>
          <span id="wakeMicDot" aria-hidden="true" style="width:9px; height:9px; border-radius:50%; background:#94A3B8; display:inline-block;"></span>
          <span id="wakeWordStatusText" style="font-size:11px; font-weight:700; color:#475569;">Never-Off Standby Ready</span>
        </div>
      </div>

      <div class="voice-bar">
        <span class="voice-label">Bulbul v3 Voice:</span>
        <button class="voice-pill active" data-voice="priya" title="Warm & Universal Female Voice (Sarvam Bulbul v3)">
          👩 Priya <span class="voice-sub">Universal</span>
        </button>
        <button class="voice-pill" data-voice="simran" title="Expressive Modern Female Voice (Sarvam Bulbul v3)">
          👩 Simran <span class="voice-sub">Expressive</span>
        </button>
        <button class="voice-pill" data-voice="aditya" title="Clear & Confident Male Voice (Sarvam Bulbul v3)">
          👨 Aditya <span class="voice-sub">Deep Male</span>
        </button>
        <button class="voice-pill" data-voice="ishita" title="Soft & Calm Female Voice (Sarvam Bulbul v3)">
          👩 Ishita <span class="voice-sub">Soft</span>
        </button>
        <button class="voice-pill" data-voice="shubh" title="Sarvam Default Conversational Male Voice (Bulbul v3)">
          👨 Shubh <span class="voice-sub">Default</span>
        </button>
        <div id="voiceAckBadge" class="voice-ack-badge">
          <span class="pulse-dot"></span>
          <span id="activeVoiceInfo">Priya (English)</span>
        </div>
      </div>
    </div>

    <!-- HERO LIVE COMMAND & TRANSCRIPT CARD -->
    <section class="hero-card">
      <div class="hero-headline">
        voice <span class="token-pill mic">🎙️ live</span> every <span class="token-pill device">📱 Galaxy A36</span> action.
      </div>

      <!-- CONVERSATIONAL DIALOGUE TIMELINE (ELDER & SCREEN-READER ACCESSIBLE) -->
      <section id="conversationCard" class="diag-card" role="region" aria-label="Dhwani Conversation" style="margin-bottom:12px;">
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
          <div style="font-size:12px; font-weight:800; letter-spacing:0.03em; color:var(--ink-primary);">
            💬 Dhwani Conversation (<span id="convTopicLabel">general</span>)
          </div>
          <div style="display:flex; gap:6px; align-items:center; flex-wrap:wrap;">
            <button id="btnConvMode" class="btn-sync" aria-pressed="false" aria-label="Start Continuous Voice Conversation">🎙️ Continuous Chat: OFF</button>
            <button id="btnResetConv" class="btn-sync" aria-label="Reset Conversation Context">↺ Reset Chat</button>
          </div>
        </div>
        <div id="chatMessages" role="log" aria-live="polite" aria-relevant="additions" style="max-height:210px; overflow-y:auto; display:flex; flex-direction:column; gap:8px; padding:6px 4px;">
          <div style="align-self:flex-start; background:#EFF6FF; border:1px solid #BFDBFE; color:#1E3A8A; padding:8px 12px; border-radius:12px; font-size:14px; max-width:88%;">
            నమస్తే అండీ! నేను ధ్వని, మీ AI సహాయకుడిని. తెలుగులో గానీ ఇంగ్లీష్ లో గానీ సహజంగా మాట్లాడండి.
          </div>
        </div>
      </section>

      <!-- Live Transcribed Speech Unit -->
      <div id="transcriptBox" class="transcript-box">
        <div class="transcript-header">
          <span class="transcript-tag">Live Spoken Transcript</span>
          <div id="routeBadge" class="route-candy-tag">
            <span>● Standby</span>
          </div>
        </div>

        <div id="transcriptText" class="transcript-content placeholder">
          Tap the transmitter or type a command below...
        </div>
      </div>

      <!-- Real-Time Latency Telemetry Candy Strip -->
      <div id="latencyStrip" class="latency-strip">
        <div class="latency-chip vad" title="Voice Activity Detection Speech Capture Duration">
          <span class="chip-label">🎙️ VAD</span>
          <span id="latVad" class="chip-val">--</span>
        </div>
        <div class="latency-chip stt" title="Prisma v3.0 STT Model RoundTrip">
          <span class="chip-label">⚡ STT</span>
          <span id="latStt" class="chip-val">--</span>
        </div>
        <div class="latency-chip router" title="NLP Intent Router & Normalizer">
          <span class="chip-label">🧠 Router</span>
          <span id="latRouter" class="chip-val">--</span>
        </div>
        <div class="latency-chip exec" title="Target Device Execution Time">
          <span class="chip-label">📱 Exec</span>
          <span id="latExec" class="chip-val">--</span>
        </div>
        <div class="latency-chip tts" title="Timbre v3.0 TTS Voice Synthesis">
          <span class="chip-label">🔊 TTS</span>
          <span id="latTts" class="chip-val">--</span>
        </div>
        <div class="latency-chip total" title="Total End-to-End Pipeline Latency">
          <span class="chip-label">⏱️ Total</span>
          <span id="latTotal" class="chip-val">--</span>
        </div>
      </div>

      <!-- Interactive Disambiguation & Confirmation Banner -->
      <div id="confirmationBanner" class="confirmation-banner" style="display: none;">
        <div class="confirm-content">
          <div class="confirm-icon">🔔</div>
          <div class="confirm-text-wrap">
            <div class="confirm-title">Confirmation Required</div>
            <div id="confirmQuestion" class="confirm-question">Please confirm your action...</div>
          </div>
        </div>
        <div class="confirm-actions">
          <button id="btnConfirmVoice" class="btn-sync" onclick="voiceReplyConfirmation()" title="Reply by voice: say Yes, Proceed or No, Cancel (or press Space)">
            🎙️ Voice Reply
          </button>
          <button id="btnConfirmYes" class="btn-confirm-yes" onclick="answerConfirmation('Yes')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>
            Yes, Proceed
          </button>
          <button id="btnConfirmNo" class="btn-confirm-no" onclick="answerConfirmation('No')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
            No, Cancel
          </button>
        </div>
      </div>

      <!-- Transmitter & Manual Prompt Bar -->
      <div class="transmitter-row">
        <div class="tactile-toggle-wrap">
          <!-- One-Shot Voice Toggle Switch -->
          <div id="pillTransmitter" class="pill-transmitter" title="Click to toggle Voice ON / OFF [Space]">
            <div class="pill-thumb">🎙️</div>
            <div id="pillLabel" class="pill-label">Voice: OFF [Space]</div>
          </div>

          <!-- Separate Cancel Processing / Execution Control -->
          <button id="btnStopTask" class="btn-stop-task" title="Cancel active STT, execution, or TTS processing [Esc]">
            <span class="stop-icon">⏹</span>
            <span>Cancel Processing [Esc]</span>
          </button>

          <div id="combinedVoiceStatus" class="status-pill blue" style="font-size:12px;">
            Voice: OFF | Status: IDLE
          </div>

          <!-- Soundwave Equalizer -->
          <div id="soundwave" class="soundwave-cluster">
            <div class="wave-bar"></div>
            <div class="wave-bar"></div>
            <div class="wave-bar"></div>
            <div class="wave-bar"></div>
            <div class="wave-bar"></div>
          </div>
        </div>

        <!-- Sleek Manual Search/Command Bar -->
        <div class="prompt-input-bar">
          <input type="text" id="promptInput" aria-label="Type message or smartphone command" placeholder="తెలుగులో మాట్లాడండి లేదా టైప్ చేయండి (ఉదా: నమస్తే ధ్వని / open Canva / call nanna)...">
          <button id="btnRunPrompt" class="btn-run" aria-label="Send message or command">Run ↵</button>
        </div>

        <!-- Consent-Controlled Accessibility & Conversation Preferences -->
        <div id="prefsBar" style="display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-top:8px; font-size:11px; color:#475569;">
          <label style="display:inline-flex; align-items:center; gap:4px;">
            Accessibility:
            <select id="selAccessibility" aria-label="Accessibility Mode" style="font-size:11px; padding:3px 6px; border-radius:8px; border:1px solid #CBD5E1;">
              <option value="standard">Standard</option>
              <option value="low_vision">Low Vision / Blind Friendly</option>
              <option value="elderly_simple">Elderly Simple</option>
            </select>
          </label>
          <label style="display:inline-flex; align-items:center; gap:4px; cursor:pointer;">
            <input type="checkbox" id="chkPrefsConsent" aria-label="Consent to save preferences locally">
            Consent to remember preferences
          </label>
          <button id="btnSavePrefs" class="btn-sync" aria-label="Save Preferences">Save Prefs</button>
          <button id="btnClearPrefs" class="btn-sync" aria-label="Clear Saved Preferences">Clear Prefs</button>
        </div>
      </div>

      <!-- Floating Quick-Action Candy Pills -->
      <div class="quick-actions-bar">
        <div class="action-pill pill-blue" data-prompt="take screenshot">📸 Screenshot</div>
        <div class="action-pill pill-green" data-prompt="open whatsapp">💬 WhatsApp</div>
        <div class="action-pill pill-rose" data-prompt="search youtube for Google DeepMind">▶️ YouTube</div>
        <div class="action-pill pill-green" data-prompt="battery">🔋 Battery</div>
        <div class="action-pill pill-slate" data-prompt="open settings">⚙️ Settings</div>
        <div class="action-pill pill-amber" data-prompt="turn on flashlight">🔦 Torch</div>
        <div class="action-pill pill-cyan" data-prompt="home">🏠 Home</div>
        <div class="action-pill pill-purple" data-prompt="back">🔙 Back</div>
      </div>

      <!-- Live Multitask Orchestration & Verification Monitor -->
      <div id="multitaskCard" class="multitask-card">
        <div class="mt-header">
          <div class="mt-title">🧩 Live Multitask Execution Monitor</div>
          <span id="mtStateBadge" class="mt-state-badge PLANNING">PLANNING</span>
        </div>
        <div class="diag-grid">
          <div class="diag-kv"><div class="diag-k">Task ID</div><div id="mtTaskId" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Command</div><div id="mtCommand" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Route Mode</div><div id="mtRoute" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Step Progress</div><div id="mtStepSummary" class="diag-v">0 / 0</div></div>
          <div class="diag-kv"><div class="diag-k">Current Step</div><div id="mtCurrentStep" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">TTS Status</div><div id="mtTtsStatus" class="diag-v">PENDING</div></div>
          <div class="diag-kv"><div class="diag-k">Verification</div><div id="mtVerification" class="diag-v">Pending...</div></div>
          <div class="diag-kv"><div class="diag-k">Total Task Time</div><div id="mtTotalTime" class="diag-v">--</div></div>
        </div>
        <div id="mtConfirmNote" style="display:none; padding:6px 10px; border-radius:8px; background:#FEF3C7; color:#92400E; font-size:12px; font-weight:700;"></div>
        <table class="diag-stages">
          <thead>
            <tr><th>#</th><th>Step</th><th>Route</th><th>Status</th><th>Duration</th><th>Verification Evidence</th></tr>
          </thead>
          <tbody id="mtStepsBody"></tbody>
        </table>
        <div class="diag-kv"><div class="diag-k">Final Outcome</div><div id="mtFinalOutcome" class="diag-v">--</div></div>
      </div>

      <!-- Universal UI Perception & Safety Diagnostics -->
      <div id="uiPerceptionCard" class="diag-card" role="region" aria-label="Live Android UI Perception Diagnostics">
        <div class="mt-header" style="margin-bottom:8px;">
          <div class="mt-title">👁️ Universal UI Perception &amp; Action Verification</div>
          <button id="btnObserveUi" type="button" class="prefs-btn" aria-label="Inspect current phone screen">Inspect Live Screen</button>
        </div>
        <div class="diag-grid">
          <div class="diag-kv"><div class="diag-k">Foreground App</div><div id="uiFgApp" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">UI Framework</div><div id="uiFramework" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Accessibility Quality</div><div id="uiAccQuality" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Visible / Interactive</div><div id="uiCounts" class="diag-v">--</div></div>
        </div>
        <div class="diag-kv" style="margin-top:6px;">
          <div class="diag-k">Spoken Accessibility Screen Summary</div>
          <div id="uiSpokenSummary" class="diag-v">Click "Inspect Live Screen" or run a UI task to inspect active Android screen understanding.</div>
        </div>
        <div id="uiSafetyBanner" style="display:none; margin-top:6px; padding:6px 10px; border-radius:8px; background:#FEE2E2; color:#991B1B; font-size:12px; font-weight:700;"></div>
      </div>

      <!-- API-Free Google Maps & Location Diagnostics -->
      <div id="mapsDiagnosticsCard" class="diag-card" role="region" aria-label="Google Maps and Location Diagnostics">
        <div class="mt-header" style="margin-bottom:8px;">
          <div class="mt-title">🗺️ Google Maps &amp; Location Diagnostics (API-Free)</div>
          <button id="btnCheckMaps" type="button" class="prefs-btn" aria-label="Check Google Maps and GPS readiness">Check Maps &amp; GPS</button>
        </div>
        <div class="diag-grid">
          <div class="diag-kv"><div class="diag-k">Google Maps App</div><div id="mapsPkgState" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Location / GPS &amp; Perm</div><div id="mapsLocState" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">TalkBack / Accessibility</div><div id="mapsAccState" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Screen / Nav Status</div><div id="mapsScreenState" class="diag-v">--</div></div>
        </div>
        <div class="diag-kv" style="margin-top:6px;">
          <div class="diag-k">Intent URI &amp; Extracted Candidates</div>
          <div id="mapsCandidatesSummary" class="diag-v">Click "Check Maps &amp; GPS" or ask for nearby places / directions in Telugu or English.</div>
        </div>
      </div>

      <!-- Stage-by-Stage Execution Trace & Diagnostics -->
      <div id="diagCard" class="diag-card">
        <div class="diag-grid">
          <div class="diag-kv"><div class="diag-k">Request ID</div><div id="diagReqId" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Detected Language</div><div id="diagLang" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Normalized Command</div><div id="diagNorm" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Intent &amp; Entities</div><div id="diagIntent" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Execution Route</div><div id="diagRoute" class="diag-v">--</div></div>
          <div class="diag-kv"><div class="diag-k">Execution Outcome</div><div id="diagOutcome" class="diag-v">--</div></div>
        </div>
        <table class="diag-stages">
          <thead>
            <tr><th>Stage</th><th>Status</th><th>Detail</th><th>Duration</th></tr>
          </thead>
          <tbody id="diagStagesBody">
            <tr><td colspan="4" style="color: #94A3B8;">Submit a command to inspect stage-by-stage trace.</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- TWO-COLUMN DASHBOARD GRID -->
    <div class="dashboard-grid">

      <!-- LEFT: CONTACT & MEMORY VAULT -->
      <section class="card-panel">
        <div class="panel-header">
          <div class="panel-title">
            <span>📇 Saved Contacts</span>
          </div>
          <div style="display: flex; gap: 6px;">
            <button id="btnAddContact" class="btn-sync">+ Add</button>
            <button id="btnSyncMemory" class="btn-sync">↻ Sync</button>
          </div>
        </div>

        <div id="contactsContainer" class="contacts-list">
          <div style="font-size: 13px; color: #94A3B8;">Loading contacts...</div>
        </div>
      </section>

      <!-- RIGHT: SLEEK TELEMETRY INSPECTOR -->
      <section class="card-panel">
        <div class="panel-header">
          <div class="panel-title">
            <span>⚡ Real-Time Inspector</span>
          </div>
          <div style="display: flex; gap: 6px;">
            <button id="btnClearLogs" class="btn-sync">Clear</button>
          </div>
        </div>

        <div class="terminal-container">
          <div class="terminal-header">
            <div class="terminal-status">
              <span style="color: #22C55E;">●</span> ADB-5037 Bus Active
            </div>
            <div style="font-size: 10px; color: #94A3B8;">115200 BAUD</div>
          </div>

          <div id="terminalLogs" class="terminal-logs">
            <div class="log-entry">
              <span class="log-ts">00:00:00</span>
              <span class="log-badge SYS">SYS</span>
              <span class="log-text">Artemis Voice OS console ready on Samsung Galaxy A36.</span>
            </div>
          </div>
        </div>
      </section>

    </div>

    <!-- DYNAMIC ANDROID APPLICATION INVENTORY & DIAGNOSTICS -->
    <section id="appInventoryCard" class="card-panel" style="margin-top: 16px;">
      <div class="panel-header">
        <div class="panel-title">
          <span>📦 Installed Android Application Inventory</span>
        </div>
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
          <input id="appSearchInput" type="text" placeholder="Search apps or package ID..." style="font-size:12px; padding:5px 10px; border-radius:9999px; border:1px solid #CBD5E1; min-width:210px;">
          <button id="btnRefreshApps" class="btn-sync">↻ Refresh Inventory</button>
        </div>
      </div>
      <div class="diag-grid" style="margin-bottom:10px;">
        <div class="diag-kv"><div class="diag-k">Inventory Device</div><div id="appInvDevice" class="diag-v">--</div></div>
        <div class="diag-kv"><div class="diag-k">Total Packages</div><div id="appInvTotal" class="diag-v">0</div></div>
        <div class="diag-kv"><div class="diag-k">Launchable Apps</div><div id="appInvLaunchable" class="diag-v">0</div></div>
        <div class="diag-kv"><div class="diag-k">Disabled Apps</div><div id="appInvDisabled" class="diag-v">0</div></div>
        <div class="diag-kv"><div class="diag-k">Freshness &amp; Time</div><div id="appInvFreshness" class="diag-v">--</div></div>
        <div class="diag-kv"><div class="diag-k">Discovery Status</div><div id="appInvError" class="diag-v">Pending</div></div>
      </div>
      <div id="appOpDiag" class="diag-kv" style="margin-bottom:10px; display:none;">
        <div class="diag-k">Selected App Operation Diagnostics</div>
        <div id="appOpDiagBody" class="diag-v">--</div>
      </div>
      <div style="max-height:240px; overflow-y:auto; border:1px solid var(--border-subtle); border-radius:10px;">
        <table class="diag-stages">
          <thead>
            <tr><th>Display Name</th><th>Package ID</th><th>Launchable</th><th>State</th><th>Type</th><th>Actions</th></tr>
          </thead>
          <tbody id="appInventoryBody">
            <tr><td colspan="6" style="color:#94A3B8;">Connect an Android device and click Refresh Inventory.</td></tr>
          </tbody>
        </table>
      </div>
    </section>

  </div>

  <!-- CLIENT-SIDE EVENT STREAMING & INTERACTIONS -->
  <script>
    const socket = io();

    // State Variables
    let currentLanguage = 'auto';
    let currentVoice = 'priya';
    let lastInputWasVoice = false;
    let pendingVoiceConfirmAutoListen = false;
    let userCancelledFlag = false;
    let isTransmitting = false;
    let activeRequestId = null;
    let currentAckAudio = null;

    const execStatePill = document.getElementById('execStatePill');
    const deviceAlert = document.getElementById('deviceAlert');
    const devicePulseDot = document.getElementById('devicePulseDot');
    const btnRefreshDevices = document.getElementById('btnRefreshDevices');

    function setExecState(state, label) {
      if (!execStatePill) return;
      const clsMap = {
        idle: 'idle',
        processing: 'processing',
        executing: 'executing',
        completed: 'completed',
        failed: 'failed',
        cancelled: 'cancelled',
        waiting_for_confirmation: 'waiting',
        clarification_needed: 'waiting',
        unsupported: 'failed'
      };
      execStatePill.className = 'state-pill ' + (clsMap[state] || 'idle');
      execStatePill.textContent = label || state.replace(/_/g, ' ');
    }

    function escapeHtml(s) {
      return String(s || '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
    }

    function resetDiagnostics(reqId, originalText) {
      document.getElementById('diagReqId').textContent = reqId || '--';
      document.getElementById('diagLang').textContent = 'Detecting...';
      document.getElementById('diagNorm').textContent = originalText || '--';
      document.getElementById('diagIntent').textContent = '--';
      document.getElementById('diagRoute').textContent = '--';
      document.getElementById('diagOutcome').textContent = 'Pending...';
      document.getElementById('diagStagesBody').innerHTML = '';
      const mtCard = document.getElementById('multitaskCard');
      if (mtCard) mtCard.classList.remove('visible');
    }

    function renderMultitaskPlan(plan) {
      if (!plan) return;
      const card = document.getElementById('multitaskCard');
      if (!card) return;
      card.classList.add('visible');

      const state = String(plan.state || 'PLANNING').toUpperCase();
      const badge = document.getElementById('mtStateBadge');
      if (badge) {
        badge.className = 'mt-state-badge ' + state;
        badge.textContent = state;
      }
      document.getElementById('mtTaskId').textContent = plan.task_id || '--';
      document.getElementById('mtCommand').textContent = plan.original_command || '--';
      document.getElementById('mtRoute').textContent = plan.execution_route || '--';
      const total = plan.total_planned_steps || (plan.steps ? plan.steps.length : 0);
      const doneCnt = (plan.completed_steps || []).length;
      const failCnt = (plan.failed_steps || []).length;
      document.getElementById('mtStepSummary').textContent =
        `${doneCnt} done` + (failCnt ? ` / ${failCnt} failed` : '') + ` of ${total} planned`;

      let curLabel = '--';
      if (plan.current_step_id && Array.isArray(plan.steps)) {
        const cur = plan.steps.find(s => s.step_id === plan.current_step_id);
        if (cur) curLabel = `Step ${cur.step_id}: ${cur.title}`;
      } else if (state === 'VERIFYING') {
        curLabel = 'Verifying outcome...';
      }
      document.getElementById('mtCurrentStep').textContent = curLabel;
      document.getElementById('mtTtsStatus').textContent = plan.tts_status || 'PENDING';
      document.getElementById('mtVerification').textContent = plan.verification_result || 'Pending...';
      document.getElementById('mtTotalTime').textContent =
        plan.total_duration_ms ? `${Math.round(plan.total_duration_ms)} ms` : 'Running...';
      document.getElementById('mtFinalOutcome').textContent = plan.final_outcome || '--';

      const cNote = document.getElementById('mtConfirmNote');
      if (cNote) {
        if (plan.waiting_for_confirmation && plan.confirmation_question) {
          cNote.style.display = 'block';
          cNote.textContent = '⚠ Waiting for confirmation: ' + plan.confirmation_question;
        } else {
          cNote.style.display = 'none';
        }
      }

      const tbody = document.getElementById('mtStepsBody');
      if (tbody && Array.isArray(plan.steps)) {
        tbody.innerHTML = '';
        plan.steps.forEach(s => {
          const tr = document.createElement('tr');
          const dur = s.duration_ms ? `${Math.round(s.duration_ms)} ms` : '--';
          const ev = s.verification_evidence || s.result || '--';
          const st = String(s.status || 'PENDING').toUpperCase();
          tr.innerHTML =
            `<td>${escapeHtml(s.step_id)}</td>` +
            `<td>${escapeHtml(s.title)}</td>` +
            `<td>${escapeHtml(s.route)}</td>` +
            `<td><span class="mt-step-badge ${escapeHtml(st)}">${escapeHtml(st)}</span></td>` +
            `<td>${escapeHtml(dur)}</td>` +
            `<td>${escapeHtml(ev)}</td>`;
          tbody.appendChild(tr);
        });
      }
    }

    function appendStageRow(stage) {
      const tbody = document.getElementById('diagStagesBody');
      if (!tbody) return;
      const tr = document.createElement('tr');
      const dur = stage.duration_ms !== undefined ? `${stage.duration_ms} ms` : '--';
      tr.innerHTML = `<td>${escapeHtml(stage.stage)}</td><td>${escapeHtml(stage.status)}</td><td>${escapeHtml(stage.detail)}</td><td>${escapeHtml(dur)}</td>`;
      tbody.appendChild(tr);
    }

    function renderCommandResult(res) {
      if (!res) return;
      if (res.request_id) document.getElementById('diagReqId').textContent = res.request_id;
      if (res.detected_language) {
        const dl = res.detected_language;
        document.getElementById('diagLang').textContent = `${dl.mixture_label || dl.primary_language} (${Math.round((dl.confidence || 0) * 100)}%)`;
      }
      if (res.normalized_text !== undefined) {
        document.getElementById('diagNorm').textContent = res.normalized_text || '--';
      }
      if (res.intent) {
        const entStr = Object.keys(res.intent.entities || {}).length ? ' ' + JSON.stringify(res.intent.entities) : '';
        document.getElementById('diagIntent').textContent = `${res.intent.intent}${entStr}`;
      }
      if (res.execution_route) {
        document.getElementById('diagRoute').textContent = res.hybrid_route ? `${res.execution_route} (${res.hybrid_route})` : res.execution_route;
      }
      document.getElementById('diagOutcome').textContent = `${(res.status || '').toUpperCase()}: ${res.message || ''}`;

      if (res.app_operation) {
        const opBox = document.getElementById('appOpDiag');
        const opBody = document.getElementById('appOpDiagBody');
        if (opBox && opBody) {
          opBox.style.display = 'block';
          const op = res.app_operation;
          opBody.textContent =
            `req=${op.request_id} | label=${op.display_name || '--'} | pkg=${op.package_name || '--'} | ` +
            `device=${op.device_serial} | method=${op.execution_method} | fg=${op.foreground || '--'} | ` +
            `verify=${op.verification_evidence || '--'}` +
            (op.failure_reason ? ` | error=${op.failure_reason}` : '');
        }
      }

      if (res.task_plan) {
        renderMultitaskPlan(res.task_plan);
      }

      if (Array.isArray(res.stages) && res.stages.length) {
        const tbody = document.getElementById('diagStagesBody');
        tbody.innerHTML = '';
        res.stages.forEach(appendStageRow);
      }

      setExecState(res.status === 'partial' ? 'waiting_for_confirmation' : (res.status || 'idle'), res.status === 'partial' ? 'PARTIAL' : undefined);
      if (res.status === 'waiting_for_confirmation') {
        showConfirmation(res.message || 'Confirmation required. Proceed?');
      }
      if (['completed', 'failed', 'cancelled', 'rejected', 'unsupported', 'clarification_needed', 'waiting_for_confirmation', 'waiting_for_user'].includes(res.status)) {
        isTransmitting = false;
        micActive = false;
        if (uiStatus === 'PROCESSING' || uiStatus === 'EXECUTING') uiStatus = 'IDLE';
        updateCombinedVoiceUI('');
      }
      if (res.status === 'completed') {
        transcriptText.className = 'transcript-content';
        transcriptText.textContent = `✔ ${res.message || 'Done'}`;
      } else if (res.status === 'partial' || res.status === 'failed' || res.status === 'unsupported' || res.status === 'clarification_needed') {
        transcriptText.className = 'transcript-content';
        transcriptText.textContent = `⚠ ${res.message || 'Action could not complete'}`;
      }
    }

    // DOM References
    const pillTransmitter = document.getElementById('pillTransmitter');
    const pillLabel = document.getElementById('pillLabel');
    const btnStopTask = document.getElementById('btnStopTask');
    const soundwave = document.getElementById('soundwave');
    const transcriptBox = document.getElementById('transcriptBox');
    const transcriptText = document.getElementById('transcriptText');
    const routeBadge = document.getElementById('routeBadge');
    const promptInput = document.getElementById('promptInput');
    const btnRunPrompt = document.getElementById('btnRunPrompt');
    const contactsContainer = document.getElementById('contactsContainer');
    const terminalLogs = document.getElementById('terminalLogs');
    const btnClearLogs = document.getElementById('btnClearLogs');
    const btnSyncMemory = document.getElementById('btnSyncMemory');
    const confirmationBanner = document.getElementById('confirmationBanner');
    const confirmQuestion = document.getElementById('confirmQuestion');
    const appSearchInput = document.getElementById('appSearchInput');
    const btnRefreshApps = document.getElementById('btnRefreshApps');
    const chatMessages = document.getElementById('chatMessages');
    const btnConvMode = document.getElementById('btnConvMode');
    const btnResetConv = document.getElementById('btnResetConv');
    const btnSavePrefs = document.getElementById('btnSavePrefs');
    const btnClearPrefs = document.getElementById('btnClearPrefs');
    let continuousConvActive = false;
    let wakeWordActive = false;
    let activeConversationId = 'webui-conv-main';
    const btnWakeWord = document.getElementById('btnWakeWord');
    const wakeMicDot = document.getElementById('wakeMicDot');
    const wakeWordStatusText = document.getElementById('wakeWordStatusText');
    const wakeWordNameBadge = document.getElementById('wakeWordNameBadge');
    const micSelector = document.getElementById('micSelector');
    const speakerSelector = document.getElementById('speakerSelector');
    const chkVoiceResponses = document.getElementById('chkVoiceResponses');
    const voiceStateBadge = document.getElementById('voiceStateBadge');
    const ttsStatusBadge = document.getElementById('ttsStatusBadge');
    const combinedVoiceStatus = document.getElementById('combinedVoiceStatus');
    const deviceSelector = document.getElementById('deviceSelector');
    let micActive = false;
    let uiStatus = 'IDLE';
    let toggleInFlight = false;

    function renderWakeWordUi(data) {
      if (!data) return;
      wakeWordActive = !!data.active;
      const ww = (data.wake_word || 'chinna').toUpperCase();
      if (wakeWordNameBadge) wakeWordNameBadge.textContent = ww;
      const stLabels = {
        waiting_for_wake_word: `Waiting for "${ww}"`,
        wake_word_detected: `Wake word "${ww}" detected!`,
        listening_for_command: 'Listening for command...',
        command_captured: 'Command captured',
        processing: 'Processing command...',
        executing: 'Executing task...',
        speaking: 'Speaking response...',
        returned_to_standby: `Returned to standby (${ww})`,
        mic_unavailable: 'Microphone unavailable',
        recognition_failed: 'Recognition failed',
        disabled: 'Disabled',
      };
      const st = data.status || (wakeWordActive ? 'waiting_for_wake_word' : 'disabled');
      if (wakeWordStatusText) wakeWordStatusText.textContent = stLabels[st] || st;
      if (wakeMicDot) {
        if (st === 'mic_unavailable' || st === 'recognition_failed') {
          wakeMicDot.style.background = '#EF4444';
        } else if (data.mic_active) {
          wakeMicDot.style.background = '#10B981';
        } else if (wakeWordActive) {
          wakeMicDot.style.background = '#F59E0B';
        } else {
          wakeMicDot.style.background = '#94A3B8';
        }
      }
      if (btnWakeWord) {
        btnWakeWord.setAttribute('aria-pressed', wakeWordActive ? 'true' : 'false');
        btnWakeWord.textContent = wakeWordActive
          ? `🎙️ Always-On (${ww}): ON (Disable)`
          : `🎙️ Wake Word (${ww}): OFF`;
      }
      if (typeof updateCombinedVoiceUI === 'function') {
        updateCombinedVoiceUI('');
      }
    }

    function enableWakeWordMode(silent = false) {
      const dev = deviceSelector ? deviceSelector.value : '';
      return fetch('/api/wake_word/enable', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          lang: currentLanguage,
          voice: currentVoice,
          device: dev,
          input_device: micSelector ? micSelector.value : '',
          output_device: speakerSelector ? speakerSelector.value : '',
          voice_responses_enabled: chkVoiceResponses ? chkVoiceResponses.checked : true,
          conversation_id: activeConversationId,
        })
      }).then(r => r.json()).then(d => {
        if (d && (d.status === 'enabled' || d.status === 'initiated')) {
          renderWakeWordUi({ active: true, status: 'waiting_for_wake_word', wake_word: d.wake_word || 'chinna', mic_active: true });
        } else if (!silent && d && d.message) {
          appendLog('ERROR', d.message);
        }
      }).catch(() => {});
    }

    if (btnWakeWord) {
      btnWakeWord.addEventListener('click', () => {
        if (wakeWordActive) {
          try { localStorage.setItem('dhwani_never_off_wake', 'false'); } catch (_) {}
          fetch('/api/wake_word/disable', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cancel_active_task: false }) })
            .then(r => r.json())
            .then(d => renderWakeWordUi({ active: false, status: 'disabled', wake_word: d.wake_word || 'chinna', mic_active: false }));
          return;
        }
        try { localStorage.setItem('dhwani_never_off_wake', 'true'); } catch (_) {}
        enableWakeWordMode(false);
      });
    }

    // Restore saved language, voice, and server state on load (prevents 429 storms on refresh)
    window.addEventListener('load', () => {
      try {
        const savedLang = localStorage.getItem('dhwani_lang');
        if (savedLang) {
          const pill = document.querySelector(`.lang-pill[data-lang="${savedLang}"]`);
          if (pill) {
            document.querySelectorAll('.lang-pill').forEach(p => p.classList.remove('active'));
            pill.classList.add('active');
            currentLanguage = savedLang;
          }
        }
        const savedVoice = localStorage.getItem('dhwani_voice');
        if (savedVoice) {
          const vpill = document.querySelector(`.voice-pill[data-voice="${savedVoice}"]`);
          if (vpill) {
            document.querySelectorAll('.voice-pill').forEach(p => p.classList.remove('active'));
            vpill.classList.add('active');
            currentVoice = savedVoice;
          }
        }
        const savedTts = localStorage.getItem('dhwani_tts_enabled');
        if (savedTts !== null && chkVoiceResponses) {
          chkVoiceResponses.checked = savedTts !== 'false';
        }
        const activeVoiceInfo = document.getElementById('activeVoiceInfo');
        if (activeVoiceInfo) {
          activeVoiceInfo.textContent = `${currentVoice} (${LANG_LABELS[currentLanguage] || currentLanguage})`;
        }
      } catch (_) {}

      let autoWake = true;
      try { autoWake = localStorage.getItem('dhwani_never_off_wake') !== 'false'; } catch (_) {}
      setTimeout(() => {
        fetch('/api/voice/status')
          .then(r => r.json())
          .then(st => {
            if (st) {
              micActive = !!st.mic_active;
              uiStatus = st.ui_status || 'IDLE';
              updateCombinedVoiceUI('');
              if (st.wake_word_mode) {
                renderWakeWordUi({ active: true, status: st.wake_word_status || 'waiting_for_wake_word', wake_word: st.wake_word || 'chinna', mic_active: !!st.mic_active });
                return;
              }
              if (autoWake && !st.busy && !st.mic_active && !isTransmitting) {
                enableWakeWordMode(true);
              }
            }
          })
          .catch(() => {});
      }, 650);
    });

    function appendChatTurn(role, text, badgeLabel = '') {
      if (!chatMessages || !text) return;
      const bubble = document.createElement('div');
      const isUser = role === 'user';
      bubble.style.alignSelf = isUser ? 'flex-end' : 'flex-start';
      bubble.style.background = isUser ? '#DCFCE7' : '#EFF6FF';
      bubble.style.border = isUser ? '1px solid #86EFAC' : '1px solid #BFDBFE';
      bubble.style.color = isUser ? '#14532D' : '#1E3A8A';
      bubble.style.padding = '8px 12px';
      bubble.style.borderRadius = '12px';
      bubble.style.fontSize = '14px';
      bubble.style.maxWidth = '88%';
      bubble.textContent = (badgeLabel ? `[${badgeLabel}] ` : '') + text;
      chatMessages.appendChild(bubble);
      chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    if (btnConvMode) {
      btnConvMode.addEventListener('click', () => {
        if (wakeWordActive || continuousConvActive) {
          try { localStorage.setItem('dhwani_never_off_wake', 'false'); } catch (_) {}
          fetch('/api/wake_word/disable', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cancel_active_task: false }) })
            .then(r => r.json())
            .then(d => {
              continuousConvActive = false;
              renderWakeWordUi({ active: false, status: 'disabled', wake_word: (d && d.wake_word) || 'chinna', mic_active: false });
              btnConvMode.textContent = '🎙️ Trigger-Only Chat: OFF';
              btnConvMode.setAttribute('aria-pressed', 'false');
            });
          return;
        }
        try { localStorage.setItem('dhwani_never_off_wake', 'true'); } catch (_) {}
        enableWakeWordMode(false).then(() => {
          continuousConvActive = true;
          btnConvMode.textContent = '🎙️ Trigger-Only Chat: ON (Say Chinna)';
          btnConvMode.setAttribute('aria-pressed', 'true');
        });
      });
    }

    if (btnResetConv) {
      btnResetConv.addEventListener('click', () => {
        fetch('/api/conversation/reset', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ conversation_id: activeConversationId })
        }).then(() => {
          if (chatMessages) chatMessages.innerHTML = '';
          appendChatTurn('assistant', 'కొత్త సంభాషణ ప్రారంభమైంది. చెప్పండి, నేను ఏమి సహాయం చేయగలను?');
        });
      });
    }

    if (btnSavePrefs) {
      btnSavePrefs.addEventListener('click', () => {
        const consented = !!(document.getElementById('chkPrefsConsent') && document.getElementById('chkPrefsConsent').checked);
        const acc = document.getElementById('selAccessibility') ? document.getElementById('selAccessibility').value : 'standard';
        fetch('/api/preferences', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            consent_granted: consented,
            preferred_language: currentLanguage === 'auto' ? 'te-IN' : currentLanguage,
            preferred_voice: currentVoice,
            accessibility_mode: acc
          })
        }).then(r => r.json()).then(d => {
          appendLog(d.ok ? 'SYS' : 'ERROR', d.message || 'Preference update finished.');
        });
      });
    }

    if (btnClearPrefs) {
      btnClearPrefs.addEventListener('click', () => {
        fetch('/api/preferences/clear', { method: 'POST' })
          .then(r => r.json())
          .then(() => {
            const chk = document.getElementById('chkPrefsConsent');
            if (chk) chk.checked = false;
            appendLog('SYS', 'Saved user preferences cleared.');
          });
      });
    }

    socket.on('dialogue_turn', (data) => {
      if (!data) return;
      if (data.user_text) appendChatTurn('user', data.user_text);
      if (data.assistant_text) appendChatTurn('assistant', data.assistant_text, data.decision_type || '');
    });

    socket.on('conversation_session_state', (data) => {
      if (!data || !btnConvMode) return;
      continuousConvActive = !!data.active;
      btnConvMode.textContent = continuousConvActive ? '🎙️ Continuous Chat: ON (Tap to Stop)' : '🎙️ Continuous Chat: OFF';
      btnConvMode.setAttribute('aria-pressed', continuousConvActive ? 'true' : 'false');
    });

    function loadAppInventory(forceRefresh = false) {
      const q = encodeURIComponent((appSearchInput && appSearchInput.value) ? appSearchInput.value.trim() : '');
      const url = `/api/apps?q=${q}&force_refresh=${forceRefresh ? '1' : '0'}`;
      fetch(url)
        .then(r => r.json())
        .then(data => {
          document.getElementById('appInvDevice').textContent = data.device_serial || '--';
          document.getElementById('appInvTotal').textContent = String(data.total_packages || 0);
          document.getElementById('appInvLaunchable').textContent = String(data.launchable_apps || 0);
          document.getElementById('appInvDisabled').textContent = String(data.disabled_apps || 0);
          const tsStr = data.refreshed_at ? new Date(data.refreshed_at * 1000).toLocaleTimeString() : '--';
          document.getElementById('appInvFreshness').textContent =
            `${data.fresh ? 'Fresh' : 'Stale'} | ${tsStr} (${Math.round(data.discovery_ms || 0)}ms)`;
          document.getElementById('appInvError').textContent = data.error || 'OK';

          const tbody = document.getElementById('appInventoryBody');
          if (!tbody) return;
          tbody.innerHTML = '';
          const apps = data.apps || [];
          if (!apps.length) {
            tbody.innerHTML = `<tr><td colspan="6" style="color:#94A3B8;">${escapeHtml(data.error || 'No matching apps found.')}</td></tr>`;
            return;
          }
          apps.forEach(a => {
            const tr = document.createElement('tr');
            const st = a.enabled ? 'Enabled' : 'Disabled';
            const typ = a.third_party ? '3P User' : 'System';
            tr.innerHTML =
              `<td>${escapeHtml(a.display_name)}</td>` +
              `<td>${escapeHtml(a.package_name)}</td>` +
              `<td>${a.launchable ? '✔ Yes' : '— No'}</td>` +
              `<td>${escapeHtml(st)}</td>` +
              `<td>${escapeHtml(typ)}</td>` +
              `<td style="display:flex; gap:4px;">` +
              `<button class="btn-sync" onclick="inspectAppPkg('${escapeHtml(a.package_name)}')">Inspect</button>` +
              (a.launchable && a.enabled ? `<button class="btn-sync" onclick="launchAppPkg('${escapeHtml(a.display_name)}')">Launch</button>` : '') +
              `</td>`;
            tbody.appendChild(tr);
          });
        })
        .catch(err => {
          const el = document.getElementById('appInvError');
          if (el) el.textContent = err.message;
        });
    }

    function inspectAppPkg(pkg) {
      fetch(`/api/apps/inspect/${encodeURIComponent(pkg)}`)
        .then(r => r.json())
        .then(info => {
          const opBox = document.getElementById('appOpDiag');
          const opBody = document.getElementById('appOpDiagBody');
          if (opBox && opBody) {
            opBox.style.display = 'block';
            opBody.textContent = `INSPECT ${info.package_name}: version=${info.version_name || '--'} | enabled=${info.enabled !== false} | lock=${!!info.app_lock_enabled} | hidden=${!!info.hidden} | suspended=${!!info.suspended}`;
          }
        });
    }

    function launchAppPkg(name) {
      if (promptInput) {
        promptInput.value = `open ${name}`;
        document.getElementById('btnRunPrompt').click();
      }
    }

    if (btnRefreshApps) btnRefreshApps.addEventListener('click', () => loadAppInventory(true));
    if (appSearchInput) appSearchInput.addEventListener('input', () => loadAppInventory(false));
    loadAppInventory(false);

    const LANG_LABELS = {
      'auto': 'Auto Detect',
      'en-IN': 'English',
      'te-IN': 'Telugu',
      'ta-IN': 'Tamil',
      'kn-IN': 'Kannada',
      'hi-IN': 'Hindi',
      'ml-IN': 'Malayalam',
      'bn-IN': 'Bengali',
      'mr-IN': 'Marathi',
      'gu-IN': 'Gujarati',
      'pa-IN': 'Punjabi',
      'or-IN': 'Odia'
    };

    function playVoiceAcknowledgement(type = 'lang') {
      const activeVoiceInfo = document.getElementById('activeVoiceInfo');
      if (activeVoiceInfo) {
        activeVoiceInfo.textContent = `${currentVoice} (${LANG_LABELS[currentLanguage] || currentLanguage})`;
      }
      if (type === 'lang') {
        return;
      }

      fetch(`/api/acknowledge?lang=${encodeURIComponent(currentLanguage)}&voice=${encodeURIComponent(currentVoice)}&type=${type}`)
        .then(r => r.json())
        .then(data => {
          if (data && data.text) {
            transcriptBox.classList.add('active');
            transcriptText.className = 'transcript-content';
            transcriptText.textContent = `"${data.text}"`;

            appendLog('TTS', `🔊 [${data.voice} // ${data.lang}]: "${data.text}"`);
          }
        })
        .catch(err => {
          console.error('Failed to trigger voice acknowledgment:', err);
        });
    }

    // Language Pill Selector
    document.querySelectorAll('.lang-pill').forEach(pill => {
      pill.addEventListener('click', () => {
        if (pill.classList.contains('active')) return;
        document.querySelectorAll('.lang-pill').forEach(p => p.classList.remove('active'));
        pill.classList.add('active');
        currentLanguage = pill.getAttribute('data-lang') || 'en-IN';
        try { localStorage.setItem('dhwani_lang', currentLanguage); } catch (_) {}
        appendLog('SYS', `🌐 Language switched to ${currentLanguage} (${pill.textContent.trim()})`);
        playVoiceAcknowledgement('lang');
      });
    });

    // Timbre Voice Pill Selector
    document.querySelectorAll('.voice-pill').forEach(pill => {
      pill.addEventListener('click', () => {
        if (pill.classList.contains('active')) return;
        document.querySelectorAll('.voice-pill').forEach(p => p.classList.remove('active'));
        pill.classList.add('active');
        currentVoice = pill.getAttribute('data-voice') || 'priya';
        try { localStorage.setItem('dhwani_voice', currentVoice); } catch (_) {}
        appendLog('SYS', `🎙️ Voice switched to ${currentVoice}`);
        playVoiceAcknowledgement('voice');
      });
    });

    if (chkVoiceResponses) {
      chkVoiceResponses.addEventListener('change', () => {
        try { localStorage.setItem('dhwani_tts_enabled', chkVoiceResponses.checked ? 'true' : 'false'); } catch (_) {}
      });
    }

    // Confirmation Banner Helpers
    function showConfirmation(question) {
      if (confirmQuestion && confirmationBanner) {
        confirmQuestion.textContent = question;
        confirmationBanner.style.display = 'flex';
      }
    }

    function hideConfirmation() {
      if (confirmationBanner) {
        confirmationBanner.style.display = 'none';
      }
    }

    function answerConfirmation(answer) {
      pendingVoiceConfirmAutoListen = false;
      hideConfirmation();
      setExecState('executing', 'Confirming...');
      fetch('/api/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ answer, async: true })
      })
      .then(async r => {
        const data = await r.json();
        if (!r.ok) {
          throw new Error(data.message || `HTTP ${r.status}`);
        }
        if (data.status === 'initiated') {
          appendLog('SYS', 'Confirmation approved — executing task...');
          return;
        }
        renderCommandResult(data);
        appendLog(data.status === 'completed' ? 'FAST' : 'SYS', data.message || 'Confirmation processed.');
        resetTransmitter();
      })
      .catch(err => {
        setExecState('failed', 'Failed');
        appendLog('ERROR', 'Confirmation failed: ' + err.message);
        resetTransmitter();
      });
    }

    function voiceReplyConfirmation() {
      pendingVoiceConfirmAutoListen = false;
      if (micActive) return;
      if (toggleInFlight || isTransmitting) {
        setTimeout(() => {
          if (!micActive && !isTransmitting && !toggleInFlight) startListening();
        }, 250);
        return;
      }
      appendLog('SYS', '🎙️ Listening for voice reply ("Yes, proceed" or "No, cancel")...');
      startListening();
    }

    // Append log line with high-contrast pill badge
    function appendLog(type, text, ts) {
      const entry = document.createElement('div');
      entry.className = 'log-entry';

      const timeSpan = document.createElement('span');
      timeSpan.className = 'log-ts';
      timeSpan.textContent = ts || new Date().toLocaleTimeString();

      const badgeSpan = document.createElement('span');
      badgeSpan.className = `log-badge ${type || 'STREAM'}`;
      badgeSpan.textContent = type || 'STREAM';

      const textSpan = document.createElement('span');
      textSpan.className = 'log-text';
      textSpan.textContent = text;

      entry.appendChild(timeSpan);
      entry.appendChild(badgeSpan);
      entry.appendChild(textSpan);
      terminalLogs.appendChild(entry);

      terminalLogs.scrollTop = terminalLogs.scrollHeight;
    }

    const CANDY_GRADIENTS = [
      'linear-gradient(135deg, #EC4899 0%, #F43F5E 100%)',
      'linear-gradient(135deg, #3B82F6 0%, #06B6D4 100%)',
      'linear-gradient(135deg, #10B981 0%, #059669 100%)',
      'linear-gradient(135deg, #F59E0B 0%, #D97706 100%)',
      'linear-gradient(135deg, #8B5CF6 0%, #6366F1 100%)',
      'linear-gradient(135deg, #06B6D4 0%, #3B82F6 100%)'
    ];

    function getAvatarGradient(str) {
      let hash = 0;
      for (let i = 0; i < str.length; i++) {
        hash = (hash << 5) - hash + str.charCodeAt(i);
        hash |= 0;
      }
      return CANDY_GRADIENTS[Math.abs(hash) % CANDY_GRADIENTS.length];
    }

    // Render Contact Badges
    function renderContacts(data) {
      if (!data) return;
      contactsContainer.innerHTML = '';

      const contacts = data.contacts || {};
      const names = Object.keys(contacts);

      if (names.length === 0) {
        contactsContainer.innerHTML = `
          <div style="font-size: 13px; color: #94A3B8; padding: 24px 12px; text-align: center; line-height: 1.6;">
            No contacts saved yet.<br>Click <strong>+ Add</strong> or <strong>↻ Sync</strong> to load contacts.
          </div>
        `;
        return;
      }

      names.forEach(name => {
        const item = contacts[name];
        const card = document.createElement('div');
        card.className = 'contact-item';

        const initial = name.charAt(0).toUpperCase();
        const gradient = getAvatarGradient(name);

        card.innerHTML = `
          <div class="contact-left">
            <div class="avatar-disc" style="background: ${gradient};">${initial}</div>
            <div class="contact-details">
              <span class="contact-name">${name}</span>
              <span class="contact-meta">${item.phone || item.email || ''}</span>
            </div>
          </div>
          <div class="contact-actions">
            <button class="mini-pill-btn btn-call" data-name="${name}">Call</button>
            <button class="mini-pill-btn btn-wa" data-name="${name}">WA</button>
            <button class="btn-del btn-remove-contact" data-name="${name}" title="Remove contact">✕</button>
          </div>
        `;

        card.addEventListener('click', (e) => {
          if (e.target.classList.contains('btn-call')) {
            e.stopPropagation();
            executePrompt(`call ${name}`);
          } else if (e.target.classList.contains('btn-wa')) {
            e.stopPropagation();
            executePrompt(`send whatsapp to ${name} saying hello`);
          } else if (e.target.classList.contains('btn-remove-contact') || e.target.closest('.btn-remove-contact')) {
            e.stopPropagation();
            deleteContact(name);
          } else {
            promptInput.value = `call ${name}`;
            promptInput.focus();
          }
        });

        contactsContainer.appendChild(card);
      });
    }

    function deleteContact(name) {
      fetch('/api/contacts/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name })
      })
      .then(r => r.json())
      .then(data => {
        appendLog('SYS', `Removed ${name} from saved contacts.`);
        renderContacts(data);
      })
      .catch(err => appendLog('ERROR', 'Delete error: ' + err));
    }

    function updateCombinedVoiceUI(detailText) {
      const micText = micActive ? 'ON' : 'OFF';
      const statusText = detailText ? `${uiStatus} (${detailText})` : uiStatus;
      if (combinedVoiceStatus) {
        combinedVoiceStatus.textContent = `Voice: ${micText} | Status: ${statusText}`;
      }
      if (voiceStateBadge) {
        voiceStateBadge.textContent = `Mic: ${micText} (${uiStatus})`;
      }
      if (wakeWordActive) {
        pillTransmitter.classList.add('transmitting');
        pillLabel.textContent = uiStatus === 'RECORDING'
          ? 'Always-On (Chinna): Recording...'
          : 'Always-On: Say "Hey Chinna" [Space]';
        soundwave.classList.add('active');
      } else if (micActive) {
        pillTransmitter.classList.add('transmitting');
        pillLabel.textContent = uiStatus === 'RECORDING' ? 'Voice: ON — Recording (Tap to Stop Mic)' : 'Voice: ON — Listening (Tap to Stop Mic)';
        soundwave.classList.add('active');
      } else {
        pillTransmitter.classList.remove('transmitting');
        pillLabel.textContent = 'Always-On: OFF (Tap for "Hey Chinna") [Space]';
        soundwave.classList.remove('active');
      }
      const busyProcessing = ['PROCESSING', 'EXECUTING', 'VERIFYING', 'SPEAKING'].includes(uiStatus);
      if (btnStopTask) {
        if (micActive || busyProcessing || isTransmitting) {
          btnStopTask.classList.add('active');
        } else {
          btnStopTask.classList.remove('active');
        }
      }
    }

    function loadAudioDevices() {
      fetch('/api/audio/devices')
        .then(r => r.json())
        .then(data => {
          if (micSelector && Array.isArray(data.inputs)) {
            micSelector.innerHTML = '<option value="">Default Microphone</option>';
            data.inputs.forEach(d => {
              const opt = document.createElement('option');
              opt.value = String(d.index);
              opt.textContent = (d.is_default ? '★ ' : '') + d.name;
              if (d.is_default) opt.selected = true;
              micSelector.appendChild(opt);
            });
          }
          if (speakerSelector && Array.isArray(data.outputs)) {
            speakerSelector.innerHTML = '<option value="">Default Speaker</option>';
            data.outputs.forEach(d => {
              const opt = document.createElement('option');
              opt.value = String(d.index);
              opt.textContent = (d.is_default ? '★ ' : '') + d.name;
              if (d.is_default) opt.selected = true;
              speakerSelector.appendChild(opt);
            });
          }
        })
        .catch(console.error);
    }
    loadAudioDevices();

    function _buildListenPayload() {
      return {
        lang: currentLanguage,
        voice: currentVoice,
        continuous: false,
        device: deviceSelector ? deviceSelector.value : '',
        input_device: micSelector ? micSelector.value : '',
        output_device: speakerSelector ? speakerSelector.value : '',
        voice_responses_enabled: chkVoiceResponses ? chkVoiceResponses.checked : true
      };
    }

    function toggleVoice() {
      if (toggleInFlight) return;
      const busyProcessing = ['PROCESSING', 'EXECUTING', 'VERIFYING', 'SPEAKING'].includes(uiStatus);
      if (busyProcessing || isTransmitting) {
        appendLog('ERROR', `Command is still in ${uiStatus}. Wait for IDLE or click Cancel Processing.`);
        return;
      }
      if (wakeWordActive) {
        try { localStorage.setItem('dhwani_never_off_wake', 'false'); } catch (_) {}
        toggleInFlight = true;
        fetch('/api/wake_word/disable', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cancel_active_task: false })
        })
          .then(r => r.json())
          .then(d => {
            micActive = false;
            uiStatus = 'IDLE';
            renderWakeWordUi({ active: false, status: 'disabled', wake_word: (d && d.wake_word) || 'chinna', mic_active: false });
            updateCombinedVoiceUI('');
          })
          .finally(() => { toggleInFlight = false; });
        return;
      }
      if (micActive) {
        stopListeningOnly();
        return;
      }
      userCancelledFlag = false;
      try { localStorage.setItem('dhwani_never_off_wake', 'true'); } catch (_) {}
      toggleInFlight = true;
      enableWakeWordMode(false).finally(() => { toggleInFlight = false; });
    }

    function stopListeningOnly() {
      userCancelledFlag = true;
      toggleInFlight = true;
      appendLog('SYS', '🎙️ Manual Voice OFF requested — stopping microphone capture...');
      fetch('/api/voice/stop', { method: 'POST' })
        .then(async r => {
          const data = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(data.message || `HTTP ${r.status}`);
          micActive = false;
          if (data.ui_status) uiStatus = data.ui_status;
          updateCombinedVoiceUI(data.message || '');
        })
        .catch(err => {
          appendLog('ERROR', 'Failed to stop microphone: ' + err.message);
        })
        .finally(() => {
          toggleInFlight = false;
        });
    }

    // Trigger One-Shot Microphone Capture (Voice ON)
    function startListening() {
      if (toggleInFlight || micActive || isTransmitting) return;
      userCancelledFlag = false;
      lastInputWasVoice = true;
      toggleInFlight = true;
      micActive = true;
      uiStatus = 'LISTENING';
      updateCombinedVoiceUI('Waiting for speech...');
      setExecState('processing', 'LISTENING');

      transcriptBox.classList.add('active');
      transcriptText.className = 'transcript-content';
      transcriptText.textContent = currentLanguage === 'auto'
        ? 'Voice: ON | Listening (English/Auto — pick an Indian language pill for native speech)...'
        : `Voice: ON | Listening (${currentLanguage})...`;

      routeBadge.className = 'route-candy-tag';
      routeBadge.innerHTML = '<span>● One-Shot Capture</span>';

      fetch('/api/listen', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(_buildListenPayload())
      })
        .then(async r => {
          const data = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(data.message || `HTTP ${r.status}`);
          if (data.request_id) {
            activeRequestId = data.request_id;
            resetDiagnostics(data.request_id, '(listening...)');
          }
        })
        .catch(err => {
          isTransmitting = false;
          micActive = false;
          uiStatus = 'IDLE';
          updateCombinedVoiceUI('');
          setExecState('idle', 'IDLE');
          appendLog('ERROR', 'Failed to engage microphone: ' + err.message);
        })
        .finally(() => {
          toggleInFlight = false;
        });
    }

    // Trigger Text Command Execution with Request ID & Full Error Handling
    function executePrompt(promptText, onAccepted) {
      if (!promptText || !promptText.trim()) return;
      lastInputWasVoice = false;
      pendingVoiceConfirmAutoListen = false;
      const cleanPrompt = promptText.trim();
      const lower = cleanPrompt.toLowerCase();

      // Intercept STOP / QUIT commands immediately!
      if (/^(?:(?:hey\s+|hi\s+|hello\s+)?(?:meow|vinda|winda|binda|chinna)\s+)?(?:stop|quit|cancel|abort|halt|pause|exit|never\s*mind|kill|terminate|ruk|roko|bas|aapu|aapandi|band\s*karo|band\s*kara|thambva|ఆపు|ఆపండి|వద్దు|క్విట్|రుకో|रोको|रुक|बंद\s*करो|रोक\s*दो|थांबवा|थांबा|நிறுத்து|நில்|ನಿಲ್ಲಿಸು|ನಿಲ್ಲು|ବନ୍ଦ\s*କର)(?:\s+(?:the\s+|that\s+|this\s+|current\s+|going\s+)*(?:going\s+task|current\s+task|task|it|now)?)?$/i.test(lower)) {
        stopTask();
        if (onAccepted) onAccepted();
        return;
      }

      if (isTransmitting) {
        appendLog('ERROR', 'A command is already executing. Wait for completion or click Stop.');
        return;
      }

      const reqId = 'req-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 6);
      activeRequestId = reqId;
      isTransmitting = true;
      hideConfirmation();
      setExecState('processing', 'Processing...');
      resetDiagnostics(reqId, cleanPrompt);

      pillTransmitter.classList.add('transmitting');
      pillLabel.textContent = 'Processing... (Tap to Stop)';
      if (btnStopTask) btnStopTask.classList.add('active');
      transcriptBox.classList.add('active');
      transcriptText.className = 'transcript-content';
      transcriptText.textContent = `"${cleanPrompt}"`;

      const selectedDev = deviceSelector ? deviceSelector.value : '';
      fetch('/api/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          prompt: cleanPrompt,
          lang: currentLanguage,
          voice: currentVoice,
          device: selectedDev,
          request_id: reqId,
          conversation_id: activeConversationId
        })
      })
        .then(async r => {
          const data = await r.json().catch(() => ({}));
          if (!r.ok) {
            throw new Error(data.message || `HTTP ${r.status}`);
          }
          if (onAccepted) onAccepted();
          if (data.stages) {
            renderCommandResult(data);
            resetTransmitter();
          }
        })
        .catch(err => {
          setExecState('failed', 'Failed');
          document.getElementById('diagOutcome').textContent = 'FAILED: ' + err.message;
          appendLog('ERROR', 'Execution rejected: ' + err.message);
          resetTransmitter();
        });
    }

    // Cancel Processing / Execution
    function stopTask() {
      userCancelledFlag = true;
      pendingVoiceConfirmAutoListen = false;
      appendLog('SYS', '⏹ Cancelling active processing / task...');
      hideConfirmation();
      micActive = false;
      uiStatus = 'CANCELLED';
      resetTransmitter();
      setExecState('cancelled', 'CANCELLED');
      routeBadge.className = 'route-candy-tag';
      routeBadge.textContent = '● Standby';

      fetch('/api/stop', { method: 'POST' })
        .then(r => r.json())
        .then(() => {
          uiStatus = 'IDLE';
          resetTransmitter();
          routeBadge.className = 'route-candy-tag';
          routeBadge.textContent = '● Standby';
        })
        .catch(err => {
          appendLog('ERROR', 'Cancel request error: ' + err);
          resetTransmitter();
        });
    }

    function resetTransmitter() {
      isTransmitting = false;
      micActive = false;
      updateCombinedVoiceUI('');
    }

    // Device Selection Discovery & Switcher
    function updateDeviceAlert(data) {
      if (!deviceAlert) return;
      if (!data || data.adb_available === false) {
        deviceAlert.style.display = 'block';
        deviceAlert.className = 'device-alert error';
        deviceAlert.textContent = `⚠ ADB unavailable: ${(data && data.error) || 'Install Android platform-tools and add adb to PATH.'}`;
        if (devicePulseDot) devicePulseDot.style.background = '#EF4444';
        return;
      }
      if (!data.ready) {
        deviceAlert.style.display = 'block';
        deviceAlert.className = data.devices && data.devices.length ? 'device-alert' : 'device-alert error';
        deviceAlert.textContent = `⚠ ${data.status_message || 'No ready Android device selected.'}`;
        if (devicePulseDot) devicePulseDot.style.background = '#F59E0B';
        return;
      }
      deviceAlert.style.display = 'none';
      if (devicePulseDot) devicePulseDot.style.background = '#22C55E';
    }

    function loadDevices() {
      fetch('/api/devices')
        .then(r => r.json())
        .then(data => {
          updateDeviceAlert(data);
          if (!data || !deviceSelector) return;
          deviceSelector.innerHTML = '';
          if (!data.devices || data.devices.length === 0) {
            const opt = document.createElement('option');
            opt.value = '';
            opt.textContent = 'No ADB devices attached';
            deviceSelector.appendChild(opt);
            return;
          }
          if (data.needs_selection) {
            const promptOpt = document.createElement('option');
            promptOpt.value = '';
            promptOpt.textContent = 'Select target device...';
            promptOpt.selected = true;
            deviceSelector.appendChild(promptOpt);
          }
          data.devices.forEach(d => {
            const opt = document.createElement('option');
            opt.value = d.serial;
            opt.textContent = d.label;
            if (d.serial === data.active) opt.selected = true;
            deviceSelector.appendChild(opt);
          });
        })
        .catch(err => {
          updateDeviceAlert({ adb_available: false, error: err.message });
        });
    }
    loadDevices();

    if (btnRefreshDevices) {
      btnRefreshDevices.addEventListener('click', loadDevices);
    }

    if (deviceSelector) {
      deviceSelector.addEventListener('change', (e) => {
        const chosen = e.target.value;
        if (!chosen) return;
        fetch('/api/device/set', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ device: chosen })
        })
        .then(r => r.json())
        .then(res => {
          appendLog(res.ready ? 'SYS' : 'ERROR', `Target device ${chosen}: ${res.message || res.status}`);
          loadDevices();
        })
        .catch(err => appendLog('ERROR', 'Failed to switch device: ' + err));
      });
    }

    // Socket.IO Real-Time Stream Listeners
    fetch('/api/memory').then(r => r.json()).then(renderContacts).catch(console.error);
    socket.on('connect', () => {
      appendLog('SYS', 'Telemetry stream connected to server.');
      loadDevices();
      fetch('/api/memory').then(r => r.json()).then(renderContacts);
    });

    socket.on('disconnect', () => {
      appendLog('ERROR', 'Telemetry stream lost. Attempting reconnect...');
    });

    socket.on('tx_start', (data) => {
      isTransmitting = true;
      setExecState('processing', 'Processing...');
      pillTransmitter.classList.add('transmitting');
      pillLabel.textContent = 'Processing... (Tap to Stop)';
      if (btnStopTask) btnStopTask.classList.add('active');
    });

    socket.on('stage_update', (data) => {
      if (!data) return;
      if (activeRequestId && data.request_id && data.request_id !== activeRequestId) return;
      appendStageRow(data);
      if (data.stage === 'adb_execution' || data.stage === 'artemis_execution') {
        setExecState('executing', 'Executing...');
      }
    });

    socket.on('command_result', (data) => {
      if (!data) return;
      if (activeRequestId && data.request_id && data.request_id !== activeRequestId && !String(data.request_id).startsWith(activeRequestId)) return;
      if (data.status && data.status !== 'waiting_for_confirmation') {
        hideConfirmation();
      }
      if (lastInputWasVoice && (data.status === 'waiting_for_user' || data.status === 'clarification_needed')) {
        pendingVoiceConfirmAutoListen = true;
      }
      renderCommandResult(data);
    });

    function isStaleEvent(reqId) {
      return !!(activeRequestId && reqId && reqId !== activeRequestId && !String(reqId).startsWith(activeRequestId));
    }

    socket.on('mic_state', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      micActive = !!data.mic_active;
      if (data.ui_status) uiStatus = data.ui_status;
      if (!micActive && uiStatus === 'PROCESSING') {
        updateCombinedVoiceUI('Processing your command');
      } else {
        updateCombinedVoiceUI('');
      }
    });

    socket.on('voice_lifecycle', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      if (data.mic_active !== undefined) micActive = !!data.mic_active;
      if (data.ui_status) uiStatus = data.ui_status;
      updateCombinedVoiceUI(data.detail || '');
      if (uiStatus === 'PROCESSING') setExecState('processing', 'PROCESSING');
      else if (uiStatus === 'EXECUTING' || uiStatus === 'VERIFYING') setExecState('executing', uiStatus);
      else if (uiStatus === 'SPEAKING') setExecState('processing', 'SPEAKING');
      else if (uiStatus === 'ERROR') setExecState('failed', 'ERROR');
      else if (uiStatus === 'CANCELLED') setExecState('cancelled', 'CANCELLED');
      else if (uiStatus === 'IDLE') setExecState('idle', 'IDLE');
    });

    socket.on('voice_error', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      if (data.request_id) document.getElementById('diagReqId').textContent = data.request_id;
      const clsTag = data.failure_class ? ` [${data.failure_class}]` : '';
      const errDetail = `[${data.failing_stage || 'error'}]${clsTag} ${data.error || 'Unknown error'}` + (data.audio_file ? ` (audio: ${data.audio_file})` : '');
      document.getElementById('diagOutcome').textContent = errDetail;
      appendLog('ERROR', `Request ${data.request_id || ''} failed at ${data.failing_stage}${clsTag}: ${data.error}`);
    });

    socket.on('voice_state', (data) => {
      if (!data) return;
      const st = data.state || 'IDLE';
      if (data.request_id && st === 'LISTENING') {
        activeRequestId = data.request_id;
        resetDiagnostics(data.request_id, '(listening...)');
      } else if (isStaleEvent(data.request_id)) {
        return;
      }
      if (data.mic_active !== undefined) micActive = !!data.mic_active;
      if (data.ui_status) uiStatus = data.ui_status;
      updateCombinedVoiceUI(data.detail || '');
    });

    socket.on('tts_status', (data) => {
      if (!data || !ttsStatusBadge || isStaleEvent(data.request_id)) return;
      const st = data.status || 'idle';
      ttsStatusBadge.textContent = st === 'tts_failed' ? 'TTS: Failed' : `TTS: ${st}`;
      const mtTts = document.getElementById('mtTtsStatus');
      if (mtTts) mtTts.textContent = st.toUpperCase();
      if (st === 'tts_failed' && data.text) {
        appendLog('TTS', `Voice output failed (${data.error || 'error'}). Text: "${data.text}"`);
      }
    });

    socket.on('task_plan_update', (data) => {
      if (!data) return;
      const plan = data.plan || data;
      if (!plan || isStaleEvent(plan.task_id || data.request_id)) return;
      renderMultitaskPlan(plan);
    });

    function renderUiObservation(snap) {
      if (!snap) return;
      const card = document.getElementById('uiPerceptionCard');
      if (card) card.style.display = 'block';
      const fg = document.getElementById('uiFgApp');
      const fw = document.getElementById('uiFramework');
      const aq = document.getElementById('uiAccQuality');
      const cnt = document.getElementById('uiCounts');
      const sum = document.getElementById('uiSpokenSummary');
      const saf = document.getElementById('uiSafetyBanner');
      if (fg) fg.textContent = snap.foreground_package || '--';
      if (fw) fw.textContent = snap.ui_framework || 'unknown';
      if (aq) aq.textContent = `${snap.accessibility_quality || '--'} (${snap.source || 'uiautomator'})`;
      if (cnt) cnt.textContent = `${snap.total_elements ?? 0} total / ${snap.interactive_count ?? 0} interactive`;
      if (sum) sum.textContent = snap.spoken_summary_te || snap.spoken_summary_en || 'UI observed.';
      if (saf) {
        if (snap.sensitive_screen) {
          saf.style.display = 'block';
          saf.textContent = `Security Gate: ${snap.sensitive_reason || 'Protected screen'} (Auto-execution paused)`;
        } else {
          saf.style.display = 'none';
        }
      }
    }

    socket.on('ui_diagnostics', (data) => {
      if (!data) return;
      if (data.kind === 'observation' && data.snapshot) renderUiObservation(data.snapshot);
      if (data.kind === 'safety_pause') {
        const saf = document.getElementById('uiSafetyBanner');
        const card = document.getElementById('uiPerceptionCard');
        if (card) card.style.display = 'block';
        if (saf) {
          saf.style.display = 'block';
          saf.textContent = `Safety Pause: ${data.message || data.reason || 'User approval needed'}`;
        }
      }
    });

    const btnObserveUi = document.getElementById('btnObserveUi');
    if (btnObserveUi) {
      btnObserveUi.addEventListener('click', async () => {
        try {
          const r = await fetch(`/api/ui/observe?force=1&device=${encodeURIComponent(deviceSelect?.value || '')}`);
          const d = await r.json();
          if (d.snapshot) renderUiObservation(d.snapshot);
        } catch (err) {
          appendLog('ERROR', `UI observe failed: ${err}`);
        }
      });
    }

    function renderMapsDiagnostics(data) {
      if (!data) return;
      const env = data.environment || data;
      const scr = data.screen || {};
      const pkgEl = document.getElementById('mapsPkgState');
      const locEl = document.getElementById('mapsLocState');
      const accEl = document.getElementById('mapsAccState');
      const scrEl = document.getElementById('mapsScreenState');
      const sumEl = document.getElementById('mapsCandidatesSummary');
      if (pkgEl) {
        pkgEl.textContent = env.maps_installed
          ? `${env.maps_package || 'com.google.android.apps.maps'} (${env.maps_enabled ? 'Enabled' : 'Disabled'})`
          : (env.blocker_code || 'Not Installed');
      }
      if (locEl) {
        const locOn = env.location_enabled ? `GPS ON (mode=${env.location_mode})` : `GPS OFF (mode=${env.location_mode ?? '?'})`;
        const permOn = env.fine_location_granted === true ? 'Fine=Granted' : (env.fine_location_granted === false ? 'Denied' : 'Unknown');
        locEl.textContent = `${locOn} | ${permOn}`;
      }
      if (accEl) {
        accEl.textContent = env.talkback_active
          ? 'TalkBack ACTIVE'
          : (env.accessibility_enabled ? `Accessibility ON (${env.enabled_accessibility_services || 'service'})` : 'Standard');
      }
      if (scrEl) {
        scrEl.textContent = `${scr.screen_type || data.status || 'Ready'}${data.error_code ? ' [' + data.error_code + ']' : ''}`;
      }
      if (sumEl) {
        const cands = (data.candidates || scr.candidates || []).slice(0, 3).map(c => `${c.index}. ${c.name}${c.distance_text ? ' (' + c.distance_text + ')' : ''}`);
        const parts = [];
        if (data.intent_uri) parts.push(`URI: ${data.intent_uri}`);
        if (cands.length) parts.push(`Candidates: ${cands.join(' | ')}`);
        else if (data.destination || data.selected_place) parts.push(`Target: ${data.destination || data.selected_place}`);
        else if (env.blocker_message_en) parts.push(`Blocker: ${env.blocker_message_en}`);
        sumEl.textContent = parts.join(' — ') || data.message || 'Maps environment verified.';
      }
    }

    socket.on('maps_diagnostics', (data) => renderMapsDiagnostics(data));

    const btnCheckMaps = document.getElementById('btnCheckMaps');
    if (btnCheckMaps) {
      btnCheckMaps.addEventListener('click', async () => {
        try {
          const r = await fetch(`/api/maps/status?device=${encodeURIComponent(deviceSelect?.value || '')}`);
          const d = await r.json();
          if (d.environment || d.last_diagnostics) renderMapsDiagnostics(d.last_diagnostics || d);
        } catch (err) {
          appendLog('ERROR', `Maps check failed: ${err}`);
        }
      });
    }

    let _lastStepAckText = '';
    socket.on('acknowledgement', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      appendLog('TTS', `[${data.language} // ${data.stage}] ${data.text}`);
      if (data.stage === 'progress' && data.text && data.text !== _lastStepAckText) {
        _lastStepAckText = data.text;
        appendChatTurn('assistant', data.text, 'STEP');
      }
    });

    socket.on('task_progress', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      transcriptText.className = 'transcript-content';
      transcriptText.textContent = `Step ${data.step}: ${data.detail}`;
    });

    socket.on('vad_capture', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      const elVad = document.getElementById('latVad');
      if (elVad && data.duration_s !== undefined) elVad.textContent = `${data.duration_s}s`;
      if (data.peak_rms !== undefined || data.noise_floor_rms !== undefined) {
        appendLog(
          data.ok ? 'STT' : 'ERROR',
          `🎙 Capture ${data.ok ? 'ready' : data.reason}: dur=${data.duration_s}s | peak=${data.peak_rms} RMS | floor=${data.noise_floor_rms} RMS`
        );
      }
    });

    socket.on('stt_result', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      const elStt = document.getElementById('latStt');
      if (elStt && data.latency_ms !== undefined) elStt.textContent = `${Math.round(data.latency_ms)}ms`;
      if (!data.ok && data.error) {
        transcriptText.className = 'transcript-content';
        transcriptText.textContent = `⚠ ${data.error}`;
      }
    });

    socket.on('log_event', (data) => {
      appendLog(data.type, data.line, data.timestamp);
    });

    socket.on('ask_user_confirmation', (data) => {
      setExecState('waiting_for_confirmation', 'Waiting for Confirmation');
      showConfirmation(data.question || 'Confirmation required. Proceed?');
      if (lastInputWasVoice) {
        pendingVoiceConfirmAutoListen = true;
      }
    });

    socket.on('speech_decoded', (data) => {
      lastInputWasVoice = true;
      transcriptText.className = 'transcript-content';
      transcriptText.textContent = `"${data.text}"`;
    });

    socket.on('wake_word_state', (data) => {
      renderWakeWordUi(data);
    });

    socket.on('routing_state', (data) => {
      if (data.mode === 'FAST') {
        routeBadge.className = 'route-candy-tag fast';
        routeBadge.textContent = '⚡ Fast ADB Intent';
      } else if (data.mode === 'CLARIFY' || data.mode === 'UNSUPPORTED') {
        routeBadge.className = 'route-candy-tag';
        routeBadge.textContent = `⚠ ${data.mode}`;
      } else {
        routeBadge.className = 'route-candy-tag artemis';
        routeBadge.textContent = '🤖 Artemis Vision Agent';
      }
    });

    socket.on('tts_event', (data) => {
      appendLog('TTS', `Speaking feedback: "${data.text}"`);
    });

    socket.on('recording_finished', () => {
      soundwave.classList.remove('active');
      pillLabel.textContent = 'Processing command... ⚡';
    });

    socket.on('tx_complete', (data) => {
      if (data && isStaleEvent(data.request_id)) return;
      micActive = false;
      isTransmitting = false;
      if (data && data.ui_status) {
        uiStatus = data.ui_status;
      } else if (uiStatus !== 'ERROR' && uiStatus !== 'CANCELLED') {
        uiStatus = 'IDLE';
      }
      const errDetail = (data && data.last_error && data.last_error.error && uiStatus === 'ERROR') ? data.last_error.error : '';
      updateCombinedVoiceUI(errDetail);
      if (data && data.status) {
        setExecState(data.status === 'error' ? 'failed' : data.status);
      }
      if (data && data.latency_report && data.latency_report.bottleneck_stage) {
        appendLog('SYS', `⏱ Bottleneck: ${data.latency_report.bottleneck_stage} (${data.latency_report.bottleneck_ms}ms)`);
      }
      routeBadge.className = 'route-candy-tag';
      routeBadge.textContent = '● Standby';
      if (pendingVoiceConfirmAutoListen) {
        pendingVoiceConfirmAutoListen = false;
        setTimeout(() => {
          if (!micActive && !isTransmitting && !toggleInFlight) {
            voiceReplyConfirmation();
          }
        }, 350);
        return;
      }
      let neverOff = true;
      try { neverOff = localStorage.getItem('dhwani_never_off_wake') !== 'false'; } catch (_) {}
      if (neverOff && !userCancelledFlag && !wakeWordActive && !continuousConvActive && (!data || data.ui_status !== 'CANCELLED')) {
        setTimeout(() => {
          if (!micActive && !isTransmitting && !wakeWordActive && !continuousConvActive) {
            enableWakeWordMode(true);
          }
        }, 650);
      }
    });

    socket.on('task_stopped', (data) => {
      appendLog('SYS', '🛑 Task stopped by voice command.');
      stopTask();
    });

    socket.on('telemetry_timing', (data) => {
      if (!data || isStaleEvent(data.request_id)) return;
      const elVad = document.getElementById('latVad');
      const elStt = document.getElementById('latStt');
      const elRouter = document.getElementById('latRouter');
      const elExec = document.getElementById('latExec');
      const elTts = document.getElementById('latTts');
      const elTotal = document.getElementById('latTotal');

      if (elVad && data.vad) elVad.textContent = data.vad;
      if (elStt && data.stt) elStt.textContent = data.stt;
      if (elRouter && data.router) elRouter.textContent = data.router;
      if (elExec && data.exec) elExec.textContent = data.exec;
      if (elTts && data.tts) elTts.textContent = data.tts;
      if (elTotal && data.total) elTotal.textContent = data.total;

      const strip = document.getElementById('latencyStrip');
      if (strip) {
        strip.style.borderColor = '#3B82F6';
        setTimeout(() => { strip.style.borderColor = 'var(--border-strong)'; }, 600);
      }
    });

    // One-Shot Voice Toggle Click & Hotkeys
    pillTransmitter.addEventListener('click', () => {
      toggleVoice();
    });

    if (btnStopTask) {
      btnStopTask.addEventListener('click', () => {
        stopTask();
      });
    }

    // Hotkey: Spacebar to Toggle Voice ON/OFF / Escape to Cancel Processing
    window.addEventListener('keydown', (e) => {
      if (e.code === 'Escape') {
        e.preventDefault();
        stopTask();
        return;
      }
      if (e.target.tagName === 'INPUT') return;

      if (e.code === 'Space') {
        e.preventDefault();
        toggleVoice();
      }
    });

    // Prompt Input Run (only clear input once accepted)
    btnRunPrompt.addEventListener('click', () => {
      const val = promptInput.value.trim();
      if (val) {
        executePrompt(val, () => { promptInput.value = ''; });
      }
    });

    promptInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        const val = promptInput.value.trim();
        if (val) {
          executePrompt(val, () => { promptInput.value = ''; });
        }
      }
    });

    // Quick-Action Candy Pills
    document.querySelectorAll('.action-pill').forEach(pill => {
      pill.addEventListener('click', () => {
        const prompt = pill.getAttribute('data-prompt');
        if (prompt) {
          executePrompt(prompt);
        }
      });
    });

    // Add Contact
    const btnAddContact = document.getElementById('btnAddContact');
    if (btnAddContact) {
      btnAddContact.addEventListener('click', () => {
        const name = prompt('Enter contact name:');
        if (!name || !name.trim()) return;
        const phone = prompt(`Enter phone number for "${name.trim()}":`);
        if (!phone || !phone.trim()) return;

        fetch('/api/contacts/add', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: name.trim(), phone: phone.trim() })
        })
        .then(r => r.json())
        .then(data => {
          appendLog('SYS', `Added ${name.trim()} (${phone.trim()}) to saved contacts.`);
          renderContacts(data);
        })
        .catch(err => appendLog('ERROR', 'Add error: ' + err));
      });
    }

    // Sync Memory Contacts
    if (btnSyncMemory) {
      btnSyncMemory.addEventListener('click', () => {
        btnSyncMemory.textContent = 'Syncing...';
        fetch('/api/contacts/sync', { method: 'POST' })
          .then(async r => {
            const data = await r.json().catch(() => ({}));
            btnSyncMemory.textContent = '↻ Sync';
            if (!r.ok || data.status === 'error') {
              appendLog('ERROR', data.message || `Contact sync failed (HTTP ${r.status}).`);
              return;
            }
            renderContacts({ contacts: data.contacts });
            appendLog('SYS', data.message || 'Synced contacts with device.');
          })
          .catch(err => {
            btnSyncMemory.textContent = '↻ Sync';
            appendLog('ERROR', 'Contact sync error: ' + err);
          });
      });
    }

    // Clear Terminal Logs
    if (btnClearLogs) {
      btnClearLogs.addEventListener('click', () => {
        terminalLogs.innerHTML = '';
        appendLog('SYS', 'Logs cleared.');
      });
    }
  </script>
</body>
</html>
"""


# ==============================================================================
# REST API Endpoints
# ==============================================================================
def _emit_pipeline_event_compat_removed():
    pass


def _execute_text_request_worker(prompt: str, lang: str, device: str, req_id: str, confirmed: bool, conversation_id: str = "default-conv", user_id: str = "default"):
    """Execute text turn through DhwaniPipeline (ConversationalEngine + Action Handoff) and emit telemetry."""
    socketio.emit("tx_start", {
        "request_id": req_id,
        "mode": "TEXT",
        "state": "processing",
    })
    try:
        if confirmed:
            result = pipeline.process_command(
                text=prompt,
                selected_device=device or None,
                language_hint=lang,
                request_id=req_id,
                confirmed=True,
                emit_event=_emit_pipeline_event,
            )
        else:
            result = pipeline.process_turn(
                text=prompt,
                conversation_id=conversation_id,
                user_id=user_id,
                selected_device=device or None,
                language_hint=lang,
                request_id=req_id,
                emit_event=_emit_pipeline_event,
            )
    except Exception as exc:
        result = {
            "request_id": req_id,
            "status": "failed",
            "original_text": prompt,
            "message": f"Internal processing error: {sanitize_diagnostic_text(str(exc))}",
            "stages": [],
            "timings_ms": {},
        }

    timings = result.get("timings_ms", {})
    router_ms = float(timings.get("language_detection", 0.0)) + float(timings.get("normalization", 0.0)) + float(timings.get("intent_extraction", 0.0))
    exec_ms = float(timings.get("adb_execution", timings.get("artemis_execution", 0.0)))
    total_ms = float(timings.get("total", 0.0))
    socketio.emit("telemetry_timing", {
        "request_id": req_id,
        "vad": "0.00s (text)",
        "stt": "0ms (text)",
        "router": f"{router_ms:.1f}ms",
        "exec": f"{exec_ms:.0f}ms",
        "tts": "0ms (text)",
        "total": f"{total_ms:.0f}ms",
    })
    if isinstance(result.get("task_plan"), dict):
        result["task_plan"]["tts_status"] = "SKIPPED"
        socketio.emit("task_plan_update", {"request_id": req_id, "plan": result["task_plan"]})
    socketio.emit("command_result", result)
    socketio.emit("tx_complete", {
        "request_id": req_id,
        "status": result.get("status"),
        "stopped_by_user": result.get("status") == "cancelled",
    })


@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/health", methods=["GET"])
def api_health():
    disc = pipeline.adb.discover_devices()
    return jsonify({
        "status": "ok",
        "adb_available": disc.adb_available,
        "adb_error": disc.error,
        "active_device": TARGET_DEVICE_SERIAL,
        "ready_devices": len(disc.ready_devices),
        "total_devices": len(disc.devices),
        "busy": pipeline.is_busy() or execution_lock.locked() or voice_session.is_active(),
        "pending_confirmation": pipeline.pending.get() is not None,
        "voice_state": voice_session.state_machine.state.value,
        "voice_provider": get_provider_status(),
    })


@app.route("/api/multitask/status", methods=["GET"])
def api_multitask_status():
    """Return latest structured multitask plan snapshot."""
    return jsonify({"plan": _last_multitask_plan})


@app.route("/api/apps", methods=["GET"])
def api_list_apps():
    """Return cached or freshly discovered Android application inventory for active device."""
    q = (request.args.get("q") or "").strip().lower()
    force_refresh = request.args.get("force_refresh") in {"1", "true", "yes"}
    serial = (request.args.get("device") or TARGET_DEVICE_SERIAL or "").strip()
    dev_ok, target_serial, dev_msg = pipeline.adb.resolve_target_device(serial or None)
    if not dev_ok or not target_serial:
        return jsonify({
            "device_serial": serial or "",
            "total_packages": 0,
            "launchable_apps": 0,
            "disabled_apps": 0,
            "fresh": False,
            "error": dev_msg,
            "apps": [],
        }), 200

    inv = pipeline.adb.inventory.get_inventory(target_serial, force_refresh=force_refresh)
    apps_out = []
    for rec in inv.packages.values():
        if q:
            hay = f"{rec.display_name} {rec.package_name} {' '.join(rec.aliases)}".lower()
            if q not in hay:
                continue
        apps_out.append({
            "display_name": rec.display_name,
            "package_name": rec.package_name,
            "launcher_activity": rec.launcher_activity,
            "enabled": rec.enabled,
            "launchable": rec.launchable,
            "third_party": rec.third_party,
            "system_app": rec.system_app,
            "version_name": rec.version_name,
            "requires_auth_or_lock": rec.requires_auth_or_lock,
        })
    # Launchable user apps first, then alphabetical
    apps_out.sort(key=lambda a: (0 if (a["launchable"] and a["enabled"]) else 1, 0 if a["third_party"] else 1, a["display_name"].lower()))
    summary = inv.summary_dict()
    summary["fresh"] = pipeline.adb.inventory.is_fresh(target_serial)
    summary["apps"] = apps_out
    return jsonify(summary), 200


@app.route("/api/apps/refresh", methods=["POST"])
def api_refresh_apps():
    """Force-refresh dynamic Android application inventory."""
    payload = request.get_json(silent=True) or {}
    serial = (payload.get("device") or TARGET_DEVICE_SERIAL or "").strip()
    dev_ok, target_serial, dev_msg = pipeline.adb.resolve_target_device(serial or None)
    if not dev_ok or not target_serial:
        return jsonify({"ok": False, "error": dev_msg}), 400
    inv = pipeline.adb.inventory.get_inventory(target_serial, force_refresh=True)
    summary = inv.summary_dict()
    summary["ok"] = inv.error is None
    summary["fresh"] = True
    return jsonify(summary), 200


@app.route("/api/apps/inspect/<package_name>", methods=["GET"])
def api_inspect_app(package_name: str):
    """Inspect live Android package details safely."""
    serial = (request.args.get("device") or TARGET_DEVICE_SERIAL or "").strip()
    dev_ok, target_serial, dev_msg = pipeline.adb.resolve_target_device(serial or None)
    if not dev_ok or not target_serial:
        return jsonify({"ok": False, "error": dev_msg}), 400
    info = pipeline.adb.inventory.inspect_package(target_serial, package_name.strip())
    inv = pipeline.adb.inventory.get_inventory(target_serial)
    rec = inv.packages.get(package_name.strip())
    if rec:
        info["display_name"] = rec.display_name
        info["launchable"] = rec.launchable
        info["enabled"] = rec.enabled
        info["launcher_activity"] = rec.launcher_activity
    return jsonify(info), 200


@app.route("/api/ui/observe", methods=["GET"])
def api_observe_ui():
    """Return live app-agnostic UI observation snapshot, screen understanding, and available operations."""
    serial = (request.args.get("device") or TARGET_DEVICE_SERIAL or "").strip()
    force = str(request.args.get("force") or "").strip().lower() in {"1", "true", "yes"}
    dev_ok, target_serial, dev_msg = pipeline.adb.resolve_target_device(serial or None)
    if not dev_ok or not target_serial:
        return jsonify({"ok": False, "error": dev_msg}), 400
    snap = pipeline.ui.observe_ui(target_serial, force_refresh=force, use_cache=(not force))
    ops = pipeline.ui.infer_available_operations(snap)
    return jsonify({
        "ok": snap.hierarchy_available or bool(snap.visual_elements),
        "snapshot": snap.summary_dict(),
        "understanding": snap.understanding.to_dict() if snap.understanding else None,
        "available_operations": ops,
    }), 200


@app.route("/api/maps/status", methods=["GET"])
def api_maps_status():
    """Return live API-free Google Maps package, location, TalkBack, and navigation diagnostics."""
    serial = (request.args.get("device") or TARGET_DEVICE_SERIAL or "").strip()
    dev_ok, target_serial, dev_msg = pipeline.adb.resolve_target_device(serial or None)
    if not dev_ok or not target_serial:
        return jsonify({"ok": False, "error": dev_msg}), 400
    env = pipeline.maps.inspect_environment(target_serial)
    observe_screen = str(request.args.get("observe") or "").strip().lower() in {"1", "true", "yes"}
    screen_dict = None
    if observe_screen:
        st, _ = pipeline.maps.inspect_maps_screen(target_serial, allow_visual_fallback=False)
        screen_dict = st.to_dict()
    return jsonify({
        "ok": env.maps_installed and env.maps_enabled,
        "device_serial": target_serial,
        "environment": env.to_dict(),
        "screen": screen_dict,
        "maps_state": dict(pipeline._maps_state),
        "last_diagnostics": dict(pipeline._last_maps_diagnostics),
    }), 200


@app.route("/api/capabilities", methods=["GET"])
def api_capabilities():
    """Return Dhwani's structured Daily-Life capability registry and safety matrix."""
    from dhwani.capabilities import get_capability_matrix
    caps = get_capability_matrix()
    return jsonify({"ok": True, "count": len(caps), "capabilities": caps}), 200


@app.route("/api/audio/devices", methods=["GET"])
def api_audio_devices():
    """Return available host audio input (microphone) and output (speaker) devices."""
    return jsonify(AudioManager.list_devices())


@app.route("/api/voice/status", methods=["GET"])
def api_voice_status():
    """Return centralized VoiceStateMachine and TTS status."""
    return jsonify(voice_session.get_status())


@app.route("/api/voice/provider", methods=["GET"])
def api_voice_provider():
    """Return active voice provider metadata (Sarvam AI / Gnani AI) and available voices."""
    return jsonify({
        **get_provider_status(),
        "voices": get_available_voices(),
    })


@app.route("/api/memory", methods=["GET"])
def api_get_memory():
    return jsonify(load_memory_vault())


@app.route("/api/contacts/add", methods=["POST"])
def api_add_contact():
    """Adds or updates a contact in user_memory.json."""
    payload = request.get_json(silent=True) or {}
    name = payload.get("name", "").strip().lower()
    phone = payload.get("phone", "").strip()
    if not name or not phone:
        return jsonify({"status": "error", "message": "Name and phone are required"}), 400

    mem = pipeline.memory.save_contact(name, phone)
    socketio.emit("memory_updated", mem)
    return jsonify({"status": "added", "contacts": mem.get("contacts", {})})


@app.route("/api/contacts/delete", methods=["POST"])
def api_delete_contact():
    """Deletes a contact from user_memory.json."""
    payload = request.get_json(silent=True) or {}
    name = payload.get("name", "").strip().lower()
    if not name:
        return jsonify({"status": "error", "message": "Name is required"}), 400

    deleted, mem = pipeline.memory.delete_contact(name)
    if deleted:
        socketio.emit("memory_updated", mem)
        return jsonify({"status": "deleted", "contacts": mem.get("contacts", {})})

    return jsonify({"status": "not_found", "contacts": mem.get("contacts", {})}), 404


@app.route("/api/contacts/sync", methods=["GET", "POST"])
def api_sync_contacts():
    """Syncs live device contacts via ADB and merges into user_memory.json."""
    dev_ok, target_serial, dev_msg = pipeline.adb.resolve_target_device(TARGET_DEVICE_SERIAL)
    if not dev_ok or not target_serial:
        return jsonify({"status": "error", "message": dev_msg, "contacts": load_memory_vault().get("contacts", {})}), 400

    ok, fetched, msg = pipeline.adb.sync_contacts(target_serial)
    if not ok:
        return jsonify({"status": "error", "message": msg, "contacts": load_memory_vault().get("contacts", {})}), 502

    added, mem = pipeline.memory.merge_contacts(fetched)
    socketio.emit("memory_updated", mem)
    return jsonify({"status": "synced", "added": added, "message": msg, "contacts": mem.get("contacts", {})})


@app.route("/api/listen", methods=["POST"])
def api_listen():
    """Start One-Shot Voice Capture (Voice ON -> 1 Utterance -> Endpoint -> Voice OFF -> Process)."""
    voice_session.pipeline = pipeline
    payload = request.get_json(silent=True) or {} if request.is_json else {}
    # If Never-Off wake-word standby is currently idle-listening, hand off seamlessly to one-shot capture
    if voice_session._wake_word_mode and not bool(payload.get("wake_word_mode", False)) and not pipeline.is_busy() and not execution_lock.locked():
        if voice_session.state_machine.state in {VoiceState.IDLE, VoiceState.WAKE_WORD_STANDBY, VoiceState.WAKE_WORD_DETECTED}:
            voice_session.disable_wake_word_mode(cancel_active_task=False)
    if voice_session.is_active() or voice_session._mic_active or pipeline.is_busy() or execution_lock.locked():
        return jsonify({
            "status": "busy",
            "mic_active": voice_session._mic_active,
            "ui_status": voice_session._ui_status,
            "message": "Voice or command pipeline is already active.",
        }), 429

    lang = request.args.get("lang") or payload.get("lang") or "en-IN"
    voice = request.args.get("voice") or payload.get("voice") or get_provider_status()["default_voice"]
    device = request.args.get("device") or payload.get("device") or TARGET_DEVICE_SERIAL
    input_dev = payload.get("input_device")
    output_dev = payload.get("output_device")
    voice_responses = payload.get("voice_responses_enabled", True)
    conv_mode = bool(payload.get("conversation_mode", False))
    wake_mode = bool(payload.get("wake_word_mode", False))
    wake_word = payload.get("wake_word")
    wake_sens = payload.get("wake_word_sensitivity")
    conv_id = payload.get("conversation_id") or "default-conv"
    uid = payload.get("user_id") or "default"

    started, msg = voice_session.start_session(
        lang=lang,
        voice=voice,
        selected_device=device or None,
        continuous=wake_mode,
        input_device=input_dev,
        output_device=output_dev,
        voice_responses_enabled=bool(voice_responses),
        clicked_at_mono=time.monotonic(),
        conversation_mode=conv_mode,
        conversation_id=conv_id,
        user_id=uid,
        wake_word_mode=wake_mode,
        wake_word=wake_word,
        wake_word_sensitivity=wake_sens,
    )
    if not started:
        return jsonify({"status": "busy", "message": msg}), 429

    req_id = voice_session.state_machine.active_request_id or voice_session._pending_request_id
    mode_tag = "WAKE_WORD" if wake_mode else ("CONVERSATION" if conv_mode else "ONE_SHOT")
    return jsonify({
        "status": "initiated",
        "request_id": req_id,
        "mode": f"{mode_tag}_{lang}_{voice}",
        "mic_active": True,
        "ui_status": "WAKE_WORD_STANDBY" if wake_mode else "LISTENING",
        "lang": lang,
        "voice": voice,
        "continuous": conv_mode or wake_mode,
        "wake_word_mode": wake_mode,
        "wake_word": voice_session._wake_word,
        "conversation_mode": conv_mode,
        "conversation_id": conv_id,
        "voice_state": voice_session.state_machine.state.value,
    }), 202


@app.route("/api/wake_word/enable", methods=["POST"])
def api_wake_word_enable():
    """Explicitly enable local Meow wake-word standby mode (never auto-enabled at startup)."""
    voice_session.pipeline = pipeline
    if voice_session.is_active() or voice_session._mic_active or pipeline.is_busy() or execution_lock.locked():
        return jsonify({"status": "busy", "message": "Voice or command pipeline is already active."}), 429

    payload = request.get_json(silent=True) or {} if request.is_json else {}
    lang = payload.get("lang") or "te-IN"
    voice = payload.get("voice") or get_provider_status()["default_voice"]
    device = payload.get("device") or TARGET_DEVICE_SERIAL
    input_dev = payload.get("input_device")
    output_dev = payload.get("output_device")
    voice_responses = payload.get("voice_responses_enabled", True)
    wake_word = payload.get("wake_word")
    wake_sens = payload.get("wake_word_sensitivity")
    conv_id = payload.get("conversation_id") or "default-conv"
    uid = payload.get("user_id") or "default"

    started, msg = voice_session.start_session(
        lang=lang,
        voice=voice,
        selected_device=device or None,
        continuous=True,
        input_device=input_dev,
        output_device=output_dev,
        voice_responses_enabled=bool(voice_responses),
        clicked_at_mono=time.monotonic(),
        conversation_id=conv_id,
        user_id=uid,
        wake_word_mode=True,
        wake_word=wake_word,
        wake_word_sensitivity=wake_sens,
    )
    if not started:
        return jsonify({"status": "busy", "message": msg}), 429
    return jsonify({
        "status": "enabled",
        "wake_word_mode": True,
        "wake_word": voice_session._wake_word,
        "mic_active": True,
        "ui_status": "WAKE_WORD_STANDBY",
        "message": msg,
    }), 202


@app.route("/api/wake_word/disable", methods=["POST"])
def api_wake_word_disable():
    """Disable Wake Word monitoring without blindly cancelling an unrelated ongoing task."""
    payload = request.get_json(silent=True) or {} if request.is_json else {}
    cancel_task = bool(payload.get("cancel_active_task", False))
    res = voice_session.disable_wake_word_mode(cancel_active_task=cancel_task)
    return jsonify(res), 200


@app.route("/api/wake_word/status", methods=["GET"])
def api_wake_word_status():
    st = voice_session.get_status()
    return jsonify({
        "wake_word_mode": st.get("wake_word_mode", False),
        "wake_word": st.get("wake_word", "meow"),
        "sensitivity": st.get("wake_word_sensitivity", 0.65),
        "status": st.get("wake_word_status", "disabled"),
        "mic_active": st.get("mic_active", False),
        "voice_state": st.get("state", "IDLE"),
        "stats": st.get("wake_word_stats", {}),
    }), 200


@app.route("/api/voice/stop", methods=["POST"])
def api_voice_stop():
    """Manually turn Voice OFF during capture without cancelling post-capture processing."""
    res = voice_session.stop_listening_only()
    return jsonify(res), 200


@app.route("/api/command", methods=["POST"])
@app.route("/api/simulate", methods=["GET", "POST"])
def api_simulate():
    """Execute a multilingual text command through the unified DhwaniPipeline."""
    payload = request.get_json(silent=True) or {} if request.is_json else {}
    prompt = request.args.get("prompt") or payload.get("text") or payload.get("prompt") or ""
    lang = request.args.get("lang") or payload.get("lang") or "auto"
    device = request.args.get("device") or payload.get("device") or TARGET_DEVICE_SERIAL
    req_id = request.args.get("request_id") or payload.get("request_id") or str(uuid.uuid4())[:12]
    confirmed = bool(payload.get("confirmed", False))
    sync_mode = (request.args.get("sync") in {"1", "true"}) or bool(payload.get("sync", False))
    conv_id = payload.get("conversation_id") or "default-conv"
    user_id = payload.get("user_id") or "default"

    prompt = prompt.strip()
    if not prompt:
        return jsonify({"status": "error", "request_id": req_id, "message": "Command text cannot be empty."}), 400

    # Immediate stop/cancel interception
    if re.search(
        r"^(?:(?:hey\s+|hi\s+|hello\s+)?(?:meow|vinda|winda|binda)\s+)?"
        r"(?:stop|quit|cancel|abort|halt|never\s*mind|exit|kill|terminate|"
        r"ruk|roko|aapu|aapandi|band\s*karo|band\s*kara|thambva|"
        r"ఆపు|ఆపండి|వద్దు|క్విట్|రుకో|रोको|रुक|बंद\s*करो|रोक\s*दो|थांबवा|थांबा|நிறுத்து|நில்|ನಿಲ್ಲಿಸು|ನಿಲ್ಲು|ବନ୍ଦ\s*କର)"
        r"(?:\s+(?:the\s+|that\s+|this\s+|current\s+|going\s+)*(?:going\s+task|current\s+task|task|it|now)?)?$",
        prompt,
        re.IGNORECASE,
    ):
        return api_stop()

    # Prevent duplicate submission of same request_id
    cached = pipeline.get_cached_result(req_id)
    if cached is not None:
        return jsonify(cached), 200

    if pipeline.is_busy() or execution_lock.locked() or voice_session.is_active():
        return jsonify({
            "status": "busy",
            "request_id": req_id,
            "message": "Another command or voice session is currently running. Please wait or press Stop.",
        }), 429

    if sync_mode:
        if confirmed:
            result = pipeline.process_command(
                text=prompt,
                selected_device=device or None,
                language_hint=lang,
                request_id=req_id,
                confirmed=True,
                emit_event=_emit_pipeline_event,
            )
        else:
            result = pipeline.process_turn(
                text=prompt,
                conversation_id=conv_id,
                user_id=user_id,
                selected_device=device or None,
                language_hint=lang,
                request_id=req_id,
                emit_event=_emit_pipeline_event,
            )
        if isinstance(result.get("task_plan"), dict):
            result["task_plan"]["tts_status"] = "SKIPPED"
            socketio.emit("task_plan_update", {"request_id": req_id, "plan": result["task_plan"]})
        socketio.emit("command_result", result)
        return jsonify(result), 200

    thread = threading.Thread(
        target=_execute_text_request_worker,
        args=(prompt, lang, device, req_id, confirmed, conv_id, user_id),
        daemon=True,
    )
    thread.start()
    return jsonify({
        "status": "initiated",
        "request_id": req_id,
        "conversation_id": conv_id,
        "prompt": prompt,
        "lang": lang,
        "device": device,
    }), 202


@app.route("/api/conversation/reset", methods=["POST"])
def api_conversation_reset():
    """Reset short-term dialogue context and pending tasks for one conversation."""
    payload = request.get_json(silent=True) or {}
    conv_id = payload.get("conversation_id") or "default-conv"
    user_id = payload.get("user_id") or "default"
    pipeline.pending.clear()
    ctx = pipeline.dialogue.reset_conversation(conv_id, user_id=user_id)
    return jsonify({"ok": True, "conversation_id": ctx.conversation_id, "generation": ctx.generation}), 200


@app.route("/api/conversation/history", methods=["GET"])
def api_conversation_history():
    """Inspect bounded short-term dialogue history for a conversation."""
    conv_id = request.args.get("conversation_id") or "default-conv"
    user_id = request.args.get("user_id") or "default"
    ctx = pipeline.dialogue.get_context(conv_id, user_id=user_id)
    return jsonify(ctx.to_prompt_summary()), 200


@app.route("/api/preferences", methods=["GET", "POST"])
def api_preferences():
    """Inspect or consent-update long-term accessibility/voice preferences."""
    user_id = request.args.get("user_id") or ((request.get_json(silent=True) or {}).get("user_id") if request.is_json else None) or "default"
    if request.method == "GET":
        return jsonify({"ok": True, "preferences": pipeline.preferences.get_preferences(user_id)}), 200
    payload = request.get_json(silent=True) or {}
    ok, prefs, msg = pipeline.preferences.update_preferences(
        payload,
        user_id=user_id,
        consented=payload.get("consent_granted"),
    )
    return jsonify({"ok": ok, "preferences": prefs, "message": msg}), (200 if ok else 400)


@app.route("/api/preferences/clear", methods=["POST"])
def api_preferences_clear():
    """Clear stored long-term preferences for user."""
    payload = request.get_json(silent=True) or {}
    user_id = payload.get("user_id") or "default"
    prefs = pipeline.preferences.clear_preferences(user_id=user_id)
    return jsonify({"ok": True, "preferences": prefs}), 200


@app.route("/api/confirm", methods=["POST"])
def api_confirm():
    """Confirm or cancel a waiting high-impact or disambiguated action."""
    payload = request.get_json(silent=True) or {}
    answer = (payload.get("answer") or "").strip()
    speak_ack = bool(payload.get("speak_ack", False))
    async_mode = bool(payload.get("async", False))
    if not answer:
        return jsonify({"status": "error", "message": "Confirmation answer ('Yes' or 'No') is required."}), 400

    voice_session.pipeline = pipeline

    def _run_confirm():
        result = pipeline.confirm_pending(answer, emit_event=_emit_pipeline_event)
        if speak_ack and result.get("request_id"):
            st = result.get("status", "failed")
            ack_key = "rejected" if st == "rejected" else ("completed" if st == "completed" else "failed")
            lang = (result.get("detected_language") or {}).get("primary_language") or voice_session._active_lang
            voice_session.speak_acknowledgement(
                ack_key,
                lang,
                str(result["request_id"]),
                result=result.get("message", ""),
                reason=result.get("message", ""),
            )
        if isinstance(result.get("task_plan"), dict):
            result["task_plan"]["tts_status"] = "COMPLETED" if speak_ack else "SKIPPED"
            socketio.emit("task_plan_update", {"request_id": result.get("request_id"), "plan": result["task_plan"]})
        socketio.emit("command_result", result)
        socketio.emit("tx_complete", {
            "request_id": result.get("request_id"),
            "status": result.get("status"),
            "stopped_by_user": result.get("status") in {"cancelled", "rejected"},
        })
        return result

    if async_mode:
        threading.Thread(target=_run_confirm, daemon=True).start()
        return jsonify({"status": "initiated", "message": "Confirmation accepted."}), 202

    result = _run_confirm()
    return jsonify(result), 200


LANGUAGE_ACKNOWLEDGMENTS = {
    "en-IN": {
        "switch": "Language set to English. Ready for your command.",
        "voice": "Voice changed to {voice}. How can I help you today?"
    },
    "te-IN": {
        "switch": "భాష తెలుగుగా మార్చబడింది. మీ ఆదేశం కోసం వేచి చూస్తున్నాను.",
        "voice": "వాయిస్ {voice}గా మార్చబడింది. నేను సిద్ధంగా ఉన్నాను."
    },
    "ta-IN": {
        "switch": "மொழி தமிழுக்கு மாற்றப்பட்டது. உங்கள் கட்டளைக்காக காத்திருக்கிறேன்.",
        "voice": "குரல் {voice}க்கு மாற்றப்பட்டது. நான் தயாராக உள்ளேன்."
    },
    "kn-IN": {
        "switch": "ಭಾಷೆಯನ್ನು ಕನ್ನಡಕ್ಕೆ ಬದಲಾಯಿಸಲಾಗಿದೆ. ನಿಮ್ಮ ಆಜ್ಞೆಗಾಗಿ ಕಾಯುತ್ತಿದ್ದೇನೆ.",
        "voice": "ಧ್ವನಿ {voice}ಗೆ ಬದಲಾಯಿಸಲಾಗಿದೆ. ನಾನು ಸಿದ್ಧನಾಗಿದ್ದೇನೆ."
    },
    "hi-IN": {
        "switch": "भाषा हिन्दी में सेट कर दी गई है। आपके आदेश की प्रतीक्षा है।",
        "voice": "आवाज़ {voice} में सेट कर दी गई है। मैं तैयार हूँ।"
    },
    "ml-IN": {
        "switch": "ഭാഷ മലയാളത്തിലേക്ക് മാറ്റി. നിങ്ങളുടെ നിർദ്ദേശത്തിനായി കാത്തിരിക്കുന്നു.",
        "voice": "ശബ്ദം {voice} ആയി മാറ്റി. ഞാൻ തയ്യാറാണ്."
    },
    "bn-IN": {
        "switch": "ভাষা বাংলায় পরিবর্তন করা হয়েছে। আপনার নির্দেশের জন্য অপেক্ষা করছি।",
        "voice": "ভয়েস {voice}-এ পরিবর্তন করা হয়েছে। আমি প্রস্তুত।"
    },
    "mr-IN": {
        "switch": "भाषा मराठीमध्ये बदलली आहे. आपल्या आदेशाची वाट पाहत आहे.",
        "voice": "आवाज {voice} मध्ये बदलला आहे. मी तयार आहे."
    },
    "gu-IN": {
        "switch": "ભાષા ગુજરાતીમાં સેટ કરવામાં આવી છે. તમારા આદેશની રાહ જોઉં છું.",
        "voice": "અવાજ {voice} માં બદલાયો છે. હું તૈયાર છું."
    },
    "pa-IN": {
        "switch": "ਭਾਸ਼ਾ ਪੰਜਾਬੀ ਵਿੱਚ ਬਦਲ ਦਿੱਤੀ ਗਈ ਹੈ। ਤੁਹਾਡੇ ਹੁਕਮ ਦੀ ਉਡੀਕ ਹੈ।",
        "voice": "ਆਵਾਜ਼ {voice} ਵਿੱਚ ਬਦਲ ਦਿੱਤੀ ਗਈ ਹੈ। ਮੈਂ ਤਿਆਰ ਹਾਂ।"
    },
    "or-IN": {
        "switch": "ଭାଷା ଓଡ଼ିଆକୁ ପରିବର୍ତ୍ତନ କରାଗଲା। ଆପଣଙ୍କ ଆଦେଶକୁ ଅପେକ୍ଷା।",
        "voice": "ସ୍ୱର {voice}କୁ ସେଟ୍ କରାଗଲା। ମୁଁ ପ୍ରସ୍ତୁତ ଅଛି।"
    }
}


@app.route("/api/audio/<filename>")
def api_serve_audio(filename):
    """Serve synthesized WAV audio files for browser playback."""
    clean_name = os.path.basename(filename)
    audio_path = WORKSPACE_DIR / clean_name
    if audio_path.exists():
        return send_file(str(audio_path), mimetype="audio/wav")
    return jsonify({"error": "Audio file not found"}), 404


@app.route("/api/acknowledge", methods=["GET", "POST"])
def api_acknowledge():
    """Synthesizes and speaks acknowledgment in selected language and voice."""
    lang = request.args.get("lang") or "en-IN"
    voice = request.args.get("voice") or get_provider_status()["default_voice"]
    ack_type = request.args.get("type") or "lang"

    if request.is_json:
        payload = request.get_json(silent=True) or {}
        lang = payload.get("lang") or lang
        voice = payload.get("voice") or voice
        ack_type = payload.get("type") or ack_type

    canonical_lang = resolve_language(lang)
    lang_entry = LANGUAGE_ACKNOWLEDGMENTS.get(canonical_lang, LANGUAGE_ACKNOWLEDGMENTS["en-IN"])
    if ack_type == "voice":
        ack_text = lang_entry["voice"].format(voice=voice)
    else:
        ack_text = lang_entry["switch"]

    # Generate or reuse cached acknowledgement WAV
    safe_lang = canonical_lang.replace("-", "_")
    safe_voice = re.sub(r'[^a-zA-Z0-9_]', '', voice)
    ack_filename = f"ack_{safe_lang}_{safe_voice}_{ack_type}.wav"
    ack_filepath = WORKSPACE_DIR / ack_filename

    try:
        if not ack_filepath.exists() or ack_filepath.stat().st_size == 0:
            synthesize_speech(ack_text, lang=canonical_lang, voice=voice, output_path=str(ack_filepath))

        # Play audio on host PC speakers under HalfDuplexGate (non-blocking)
        threading.Thread(
            target=voice_session.audio.play_wav,
            args=(str(ack_filepath), voice_session._output_device),
            daemon=True,
        ).start()
    except Exception as e:
        print(f"[Ack] Synthesis error: {e}")

    # Emit SocketIO event so connected telemetry console sees the acknowledgement
    socketio.emit("tts_event", {"text": ack_text})
    socketio.emit("log_event", {
        "type": "TTS",
        "line": f"🔊 [{voice} // {canonical_lang}] {ack_text}",
        "timestamp": time.strftime("%H:%M:%S")
    })

    return jsonify({
        "status": "ok",
        "lang": canonical_lang,
        "voice": voice,
        "type": ack_type,
        "text": ack_text,
        "audio_url": f"/api/audio/{ack_filename}"
    })


@app.route("/api/stop", methods=["GET", "POST"])
def api_stop():
    """Cancel only the active Dhwani/Artemis task safely without killing unrelated processes."""
    global current_process
    stopped = False

    # 1. Halt Artemis Daemon scheduler tasks on port 8000 if active
    if TARGET_DEVICE_SERIAL:
        try:
            requests.post("http://127.0.0.1:8000/api/stop", json={"all": True, "device_id": TARGET_DEVICE_SERIAL}, timeout=0.8)
        except Exception:
            pass

    # 2. Stop active voice session & cancel DhwaniPipeline Artemis task
    voice_session.pipeline = pipeline
    voice_stop_res = voice_session.stop_session(cancel_active_task=True)
    if voice_stop_res.get("request_id"):
        stopped = True
    cancel_res = pipeline.cancel_active(serial=TARGET_DEVICE_SERIAL or None)
    if cancel_res.get("artemis_stopped"):
        stopped = True

    # 3. Terminate legacy voice_commander subprocess tree if started via /api/listen
    if current_process:
        try:
            pid = current_process.pid
            try:
                if current_process.stdout:
                    current_process.stdout.close()
            except Exception:
                pass
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False, timeout=4)
            else:
                current_process.terminate()
            stopped = True
        except Exception as e:
            print(f"[STOP] Exception terminating subprocess tree: {e}")
        finally:
            current_process = None

    try:
        if execution_lock.locked():
            execution_lock.release()
    except Exception:
        pass

    socketio.emit("log_event", {
        "type": "SYS",
        "line": "🛑 Active Dhwani task stopped by user request.",
        "timestamp": time.strftime("%H:%M:%S")
    })
    socketio.emit("tx_complete", {"stopped_by_user": True, "status": "cancelled"})
    return jsonify({"status": "stopped", "process_killed": stopped})


@app.route("/api/devices", methods=["GET"])
def api_get_devices():
    """Returns all attached Android devices/emulators (including unauthorized/offline) and readiness."""
    global TARGET_DEVICE_SERIAL
    disc = pipeline.adb.discover_devices()

    # Auto-select ONLY if no target chosen yet and exactly 1 ready device exists
    if not TARGET_DEVICE_SERIAL and len(disc.ready_devices) == 1:
        TARGET_DEVICE_SERIAL = disc.ready_devices[0]["serial"]

    ok, resolved_serial, status_message = pipeline.adb.resolve_target_device(TARGET_DEVICE_SERIAL)
    return jsonify({
        "devices": disc.devices,
        "active": TARGET_DEVICE_SERIAL,
        "resolved": resolved_serial,
        "ready": ok,
        "adb_available": disc.adb_available,
        "error": disc.error,
        "status_message": status_message,
        "needs_selection": len(disc.ready_devices) > 1 and not TARGET_DEVICE_SERIAL,
    })


@app.route("/api/device/set", methods=["POST"])
def api_set_device():
    """Sets active target device serial and validates its ADB state."""
    global TARGET_DEVICE_SERIAL
    payload = request.get_json(silent=True) or {}
    device = (payload.get("device") or "").strip()
    if not device:
        return jsonify({"status": "error", "message": "Device serial required"}), 400

    TARGET_DEVICE_SERIAL = device
    ok, _, status_msg = pipeline.adb.resolve_target_device(TARGET_DEVICE_SERIAL)
    socketio.emit("log_event", {
        "type": "SYS" if ok else "ERROR",
        "line": f"Target hardware switched to {TARGET_DEVICE_SERIAL}: {status_msg}",
        "timestamp": time.strftime("%H:%M:%S")
    })
    return jsonify({
        "status": "ok" if ok else "warning",
        "ready": ok,
        "active": TARGET_DEVICE_SERIAL,
        "message": status_msg,
    })


# ==============================================================================
# Main Entry Point
# ==============================================================================
if __name__ == "__main__":
    host = os.getenv("DHWANI_HOST", "127.0.0.1")
    port = int(os.getenv("DHWANI_PORT", "5000"))

    # Pre-warm ADB daemon cleanly before first command so `adb devices -l` never cold-start times out
    pipeline.adb.run_raw(["start-server"], timeout=10.0)
    if not TARGET_DEVICE_SERIAL:
        TARGET_DEVICE_SERIAL = get_default_device()

    print("=" * 70)
    print("✨  DHWANI // MULTILINGUAL ANDROID CONTROL CONSOLE")
    print(f"Target Device: {TARGET_DEVICE_SERIAL or '(none selected)'}")
    print(f"Memory Vault: {MEMORY_FILE}")
    print(f"Endpoint: http://{host}:{port}")
    print("=" * 70)

    mem = load_memory_vault()
    contacts_count = len(mem.get("contacts", {}))
    print(f"✓ Loaded {contacts_count} contacts from user_memory.json")

    socketio.run(app, host=host, port=port, debug=False, allow_unsafe_werkzeug=True)

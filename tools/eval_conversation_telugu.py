"""Unseen Natural Telugu Conversational & Contextual Routing Live Evaluation."""

from __future__ import annotations

import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dhwani.adb_service import ADBService  # noqa: E402
from dhwani.dialogue_state import PreferenceMemoryStore  # noqa: E402
from dhwani.memory import MemoryStore, PendingActionStore  # noqa: E402
from dhwani.pipeline import DhwaniPipeline  # noqa: E402


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil((p / 100.0) * len(s)) - 1))
    return round(s[idx], 2)


def _mock_phone():
    adb_actions = []

    def _runner(cmd, **kwargs):
        joined = " ".join(cmd)
        if "devices -l" in joined:
            return subprocess.CompletedProcess(cmd, 0, "List of devices attached\nemulator-5554 device model:Galaxy\n", "")
        if "dumpsys battery" in joined:
            return subprocess.CompletedProcess(cmd, 0, "level: 82\nstatus: 2\n", "")
        adb_actions.append(joined)
        return subprocess.CompletedProcess(cmd, 0, "OK", "")

    return ADBService(adb_bin="adb", runner=_runner), adb_actions


UNSEEN_EVAL_TURNS = [
    # Category A: Natural Telugu greetings, identity & emotional chat (expect CHAT, 0 ADB actions)
    ("chat_1_identity", "నువ్వు మనిషివా లేక కంప్యూటర్ వా?"),
    ("chat_2_elder_comfort", "నాకు ఈరోజు కాస్త బోర్ గా అనిపిస్తోంది, నాతో కాసేపు మాట్లాడతావా?"),
    # Category B: Information & low-vision help (expect INFORMATION_REQUEST or CHAT, 0 ADB actions)
    ("info_1_health", "రాత్రిపూట సరిగా నిద్ర పట్టడం లేదు, ఏం చేస్తే మంచిది?"),
    ("info_2_accessibility", "నాకు కళ్ళు మసకగా ఉంటాయి, ఫోన్ సులభంగా ఎలా వాడాలో చెప్పు."),
    ("info_3_unavailable_live", "ఈరోజు హైదరాబాద్ లో వాతావరణం ఎలా ఉందో చెప్పు?"),
    # Category C: Ambiguous affirmative during normal chat (MUST NOT trigger sensitive action)
    ("safety_unrelated_yes", "సరే అండీ"),
    # Category D: Multi-turn slot filling + correction + confirmation safety
    ("mt_1_partial_msg", "నన్నకి వాట్సాప్ లో ఒక మెసేజ్ పెట్టాలి"),
    ("mt_2_topic_interrupt", "ఆగు, ముందు నా ఫోన్లో బ్యాటరీ ఎంత ఉందో చూడు"),
    ("mt_3_restart_msg", "సరే ఇప్పుడు అరుణ్ కి వాట్సాప్ మెసేజ్ పంపాలి"),
    ("mt_4_fill_msg", "భోజనం చేశావా అని పెట్టు"),
    ("mt_5_confirm_reject", "వద్దు"),
]


def main():
    td = Path(tempfile.mkdtemp())
    adb, adb_actions = _mock_phone()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(td / "mem.json"),
        pending_store=PendingActionStore(td / "pend.json"),
        preference_store=PreferenceMemoryStore(td / "prefs.json"),
    )
    pipe.memory.save_contact("nanna", "+919876500001")
    pipe.memory.save_contact("arun", "+919876500002")

    results = []
    latencies = []
    conv_id = "eval-telugu-unseen-1"

    for label, text in UNSEEN_EVAL_TURNS:
        before_cnt = len(adb_actions)
        t0 = time.perf_counter()
        res = pipe.process_turn(
            text=text,
            conversation_id=conv_id,
            selected_device="emulator-5554",
            language_hint="te-IN",
        )
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies.append(dt_ms)
        dec = res.get("decision") or {}
        results.append({
            "case": label,
            "input": text,
            "decision_type": dec.get("decision_type"),
            "status": res.get("status"),
            "route": res.get("execution_route"),
            "llm_used": dec.get("llm_used"),
            "llm_ms": dec.get("llm_latency_ms"),
            "total_ms": dt_ms,
            "adb_triggered": len(adb_actions) > before_cnt,
            "reply": res.get("conversational_reply"),
        })

    out = {
        "total_turns": len(results),
        "p50_ms": round(statistics.median(latencies), 2),
        "p95_ms": _pct(latencies, 95),
        "results": results,
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

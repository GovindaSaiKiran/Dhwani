"""Live Unseen Multi-Category Android Application & UI Perception Evaluation Harness."""

from __future__ import annotations

import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dhwani.adb_service import ADBService  # noqa: E402
from dhwani.memory import MemoryStore, PendingActionStore  # noqa: E402
from dhwani.pipeline import DhwaniPipeline  # noqa: E402


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil((p / 100.0) * len(s)) - 1))
    return round(s[idx], 2)


def main():
    td = Path(tempfile.mkdtemp())
    adb = ADBService()
    pipe = DhwaniPipeline(
        adb_service=adb,
        memory_store=MemoryStore(td / "mem.json"),
        pending_store=PendingActionStore(td / "pend.json"),
    )

    ok, serial, dev_msg = adb.resolve_target_device(None)
    if not ok or not serial:
        print(json.dumps({"ok": False, "error": dev_msg}, indent=2))
        return

    inv = adb.inventory.refresh(serial, enrich_details=False)
    launchable_rows = [
        r for r in inv.packages.values()
        if r.launchable and r.enabled and r.available_to_current_user
    ]

    # Pick diverse unseen categories from actual installed apps on device
    # (utility, productivity/design, calendar/organizer, files, commerce/lifestyle, game/custom surface)
    preferred_picks = [
        "com.sec.android.app.popupcalculator",
        "com.samsung.android.calendar",
        "com.sec.android.app.myfiles",
        "com.canva.editor",
        "com.bigbasket.mobileapp",
        "com.chess",
        "com.sec.android.app.clockpackage",
        "com.openai.chatgpt",
    ]
    selected = []
    seen_pkgs = set()
    for pkg in preferred_picks:
        if pkg in inv.packages and inv.packages[pkg].launchable and inv.packages[pkg].enabled:
            selected.append(inv.packages[pkg])
            seen_pkgs.add(pkg)
        if len(selected) >= 6:
            break
    for r in sorted(launchable_rows, key=lambda x: x.display_name):
        if len(selected) >= 6:
            break
        if r.package_name not in seen_pkgs:
            selected.append(r)
            seen_pkgs.add(r.package_name)

    app_results = []
    launch_latencies = []
    observe_latencies = []
    read_latencies = []

    for idx, rec in enumerate(selected):
        t_l0 = time.perf_counter()
        launch_res = pipe.process_command(
            f"open {rec.display_name}",
            selected_device=serial,
            request_id=f"eval-open-{idx}",
        )
        launch_ms = round((time.perf_counter() - t_l0) * 1000.0, 2)
        launch_latencies.append(launch_ms)
        time.sleep(0.8)  # allow initial activity frame settle before hierarchy dump

        snap = pipe.ui.observe_ui(serial, capture_screenshot=(idx == 3), force_refresh=True, use_cache=False)
        observe_ms = round(snap.latency_ms, 2)
        observe_latencies.append(observe_ms)

        t_r0 = time.perf_counter()
        read_res = pipe.ui.read_visible_content(serial, lang="te-IN", snapshot=snap)
        read_ms = round((time.perf_counter() - t_r0) * 1000.0, 2)
        read_latencies.append(read_ms)

        scroll_tested = False
        scroll_ok = False
        scroll_changed = False
        has_scrollable = any(e.scrollable and e.enabled for e in snap.elements)
        if has_scrollable and not snap.sensitive_screen:
            scroll_tested = True
            sc_res = pipe.ui.scroll(serial, direction="down", snapshot=snap)
            scroll_ok = bool(sc_res.get("ok"))
            scroll_changed = bool(sc_res.get("verified_ui_change"))

        # Test cache hit latency cleanly before navigating home
        t_c0 = time.perf_counter()
        _ = pipe.ui.observe_ui(serial, use_cache=True)
        cache_hit_ms = round((time.perf_counter() - t_c0) * 1000.0, 2)

        app_results.append({
            "display_name": rec.display_name,
            "package_name": rec.package_name,
            "third_party": rec.third_party,
            "launch_status": launch_res.get("status"),
            "launch_ms": launch_ms,
            "foreground_verified_pkg": snap.foreground_package,
            "ui_framework": snap.ui_framework,
            "hierarchy_available": snap.hierarchy_available,
            "accessibility_available": snap.accessibility_available,
            "accessibility_quality": snap.understanding.accessibility_quality if snap.understanding else "unknown",
            "total_elements": len(snap.elements),
            "interactive_elements": len(snap.interactive_elements),
            "sensitive_screen": snap.sensitive_screen,
            "modal_detected": snap.understanding.modal_detected if snap.understanding else False,
            "visual_fallback_recommended": snap.understanding.visual_fallback_recommended if snap.understanding else False,
            "visual_elements_count": len(snap.visual_elements),
            "observe_ms": observe_ms,
            "cache_hit_ms": cache_hit_ms,
            "read_ms": read_ms,
            "visible_texts_sample": (read_res.get("visible_texts") or [])[:5],
            "spoken_summary_te": snap.understanding.spoken_summary_te if snap.understanding else "",
            "scroll_tested": scroll_tested,
            "scroll_ok": scroll_ok,
            "scroll_verified_ui_change": scroll_changed,
        })

        adb.send_keyevent(3, "go home", serial)
        time.sleep(0.35)

    out = {
        "device_serial": serial,
        "inventory_summary": inv.summary_dict(),
        "tested_apps_count": len(app_results),
        "metrics": {
            "launch_p50_ms": round(statistics.median(launch_latencies), 2) if launch_latencies else 0.0,
            "launch_p95_ms": _pct(launch_latencies, 95),
            "launch_max_ms": max(launch_latencies) if launch_latencies else 0.0,
            "observe_p50_ms": round(statistics.median(observe_latencies), 2) if observe_latencies else 0.0,
            "observe_p95_ms": _pct(observe_latencies, 95),
            "observe_max_ms": max(observe_latencies) if observe_latencies else 0.0,
            "read_p50_ms": round(statistics.median(read_latencies), 2) if read_latencies else 0.0,
        },
        "apps": app_results,
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

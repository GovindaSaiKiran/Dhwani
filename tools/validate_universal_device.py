"""Phase 10-11 Live Android Device Validation for App Discovery, Launchability, Generic UI & NL Eval."""

from __future__ import annotations

import json
import math
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dhwani.adb_service import ADBService  # noqa: E402
from dhwani.intent import extract_intent  # noqa: E402
from dhwani.language import detect_language, normalize_command  # noqa: E402
from dhwani.ui_engine import GenericUIEngine  # noqa: E402


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil((p / 100.0) * len(s)) - 1))
    return round(s[idx], 2)


# Separate natural-language evaluation dataset (varied wording, third-party & native scripts)
NL_EVAL_DATASET = [
    "open Canva",
    "launch Notion app",
    "open GitHub",
    "start Pinterest",
    "open Samsung Notes",
    "launch Proton VPN",
    "open Microsoft Word",
    "open com.google.android.apps.tasks",
    "కాన్వా ఓపెన్ చెయ్యి",
    "నోషన్ తెరువు",
    "గూగుల్ మ్యాప్స్ ఓపెన్ చెయ్యి",
    "ಸೆಟ್ಟಿಂಗ್ಸ್ ತೆರೆಯಿರಿ",
    "सेटिंग्स खोलो",
    "open nonexistent imaginary app xyz",
]


def main():
    adb = ADBService()
    ui = GenericUIEngine(adb)
    disc = adb.discover_devices()
    if not disc.ready_devices:
        print(json.dumps({"error": "No ready Android device connected.", "devices": disc.devices}, indent=2))
        return

    serial = disc.ready_devices[0]["serial"]
    t0 = time.monotonic()
    inv = adb.inventory.get_inventory(serial, force_refresh=True, enrich_details=True)
    cold_inv_ms = round((time.monotonic() - t0) * 1000.0, 2)

    t1 = time.monotonic()
    _ = adb.inventory.get_inventory(serial, force_refresh=False)
    cache_lookup_ms = round((time.monotonic() - t1) * 1000.0, 2)

    # 10B: Launchability test across diverse launchable apps (safe read-only launch + return home)
    launchable_records = [r for r in inv.packages.values() if r.launchable and r.enabled]
    launch_results = []
    launch_times_ms = []
    # Prioritize all 3P + key system launchables (safe subset up to 12 diverse real apps incl. unregistered ones)
    priority_pkgs = [
        "com.canva.editor",
        "notion.id",
        "com.github.android",
        "com.pinterest",
        "com.samsung.android.app.notes",
        "com.sec.android.app.popupcalculator",
        "com.sec.android.app.sbrowser",
        "com.google.android.apps.tasks",
        "com.microsoft.skydrive",
        "com.ixigo.train.ixitrain",
        "com.sec.android.app.voicenote",
        "ch.protonvpn.android",
    ]
    sample_targets = [inv.packages[p] for p in priority_pkgs if p in inv.packages]
    for r in launchable_records:
        if r not in sample_targets and len(sample_targets) < 15:
            sample_targets.append(r)

    ui_validations = []
    for rec in sample_targets:
        ts = time.monotonic()
        lres = adb.open_app(rec.display_name, serial, explicit_package=rec.package_name, launcher_activity=rec.launcher_activity)
        dt_ms = round((time.monotonic() - ts) * 1000.0, 2)
        launch_times_ms.append(dt_ms)
        launch_results.append({
            "display_name": rec.display_name,
            "package": rec.package_name,
            "ok": lres["ok"],
            "method": lres.get("launch_method"),
            "foreground": lres.get("foreground"),
            "ms": dt_ms,
            "evidence": lres.get("verification_evidence") or lres.get("message"),
        })

        # 10C: Live Generic UI observation on sample diverse launched apps (Settings / Calculator / Notes / Canva / Browser)
        if lres["ok"] and rec.package_name in {
            "com.sec.android.app.popupcalculator",
            "com.samsung.android.app.notes",
            "com.canva.editor",
            "com.sec.android.app.sbrowser",
            "com.pinterest",
        }:
            time.sleep(0.6)
            snap = ui.observe_ui(serial)
            ops = ui.infer_available_operations(snap)
            scroll_ok = None
            if ops.get("can_scroll") and not snap.sensitive_screen:
                sres = ui.scroll(serial, "down", snapshot=snap)
                scroll_ok = sres.get("verified_ui_change")
            ui_validations.append({
                "package": rec.package_name,
                "display_name": rec.display_name,
                "hierarchy_available": snap.hierarchy_available,
                "accessibility_available": snap.accessibility_available,
                "elements_count": len(snap.elements),
                "interactive_count": len(snap.interactive_elements),
                "sensitive_screen": snap.sensitive_screen,
                "can_tap": ops["can_tap_controls"],
                "can_enter_text": ops["can_enter_text"],
                "can_scroll": ops["can_scroll"],
                "scroll_verified": scroll_ok,
                "observe_ms": round(snap.latency_ms, 2),
            })

        adb.send_keyevent(3, "home", serial)
        time.sleep(0.25)

    # Also test Settings native UI interaction
    adb.open_app("settings", serial)
    time.sleep(0.7)
    snap_set = ui.observe_ui(serial)
    ops_set = ui.infer_available_operations(snap_set)
    scroll_set = ui.scroll(serial, "down", snapshot=snap_set) if ops_set.get("can_scroll") else {"verified_ui_change": False}
    ui_validations.append({
        "package": "com.android.settings",
        "display_name": "Settings",
        "hierarchy_available": snap_set.hierarchy_available,
        "accessibility_available": snap_set.accessibility_available,
        "elements_count": len(snap_set.elements),
        "interactive_count": len(snap_set.interactive_elements),
        "sensitive_screen": snap_set.sensitive_screen,
        "can_tap": ops_set["can_tap_controls"],
        "can_enter_text": ops_set["can_enter_text"],
        "can_scroll": ops_set["can_scroll"],
        "scroll_verified": scroll_set.get("verified_ui_change"),
        "observe_ms": round(snap_set.latency_ms, 2),
    })
    adb.send_keyevent(3, "home", serial)

    # 10D: Natural-Language Resolution Evaluation
    nl_eval = []
    res_times = []
    for phrase in NL_EVAL_DATASET:
        t_r = time.monotonic()
        det = detect_language(phrase)
        norm = normalize_command(phrase, det)
        intent = extract_intent("nl-eval", det, norm, app_resolver=adb.resolver, device_serial=serial)
        dt_r = round((time.monotonic() - t_r) * 1000.0, 2)
        res_times.append(dt_r)
        nl_eval.append({
            "phrase": phrase,
            "intent": intent.intent,
            "resolved_pkg": intent.entities.get("package_name") or intent.entities.get("app_key"),
            "match_type": intent.entities.get("match_type"),
            "ms": dt_r,
        })

    out = {
        "device": serial,
        "inventory_summary": inv.summary_dict(),
        "cold_enriched_discovery_ms": cold_inv_ms,
        "cache_lookup_ms": cache_lookup_ms,
        "launch_validation": launch_results,
        "launch_p50_ms": round(statistics.median(launch_times_ms), 2) if launch_times_ms else 0.0,
        "launch_p95_ms": _pct(launch_times_ms, 95),
        "ui_validations": ui_validations,
        "nl_eval": nl_eval,
        "nl_resolution_p50_ms": round(statistics.median(res_times), 2) if res_times else 0.0,
        "nl_resolution_p95_ms": _pct(res_times, 95),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""Safe, verifiable ADB device management and deterministic execution service."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import re
import shlex
import subprocess
import time
import urllib.parse

from dhwani.app_inventory import AppInventoryService
from dhwani.app_resolver import AppResolution, DynamicAppResolver
from dhwani.config import (
    ADB_TIMEOUT_SEC,
    APP_REGISTRY,
    CATEGORY_FALLBACKS,
    WORKSPACE_DIR,
    find_adb_binary,
    sanitize_diagnostic_text,
)


_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9_.]+$")
_SAFE_COMP_RE = re.compile(r"^[A-Za-z0-9_.]+/[A-Za-z0-9_.$]+$")


@dataclass
class ADBResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    error_type: str | None = None
    message: str = ""
    command: list[str] = field(default_factory=list)


@dataclass
class DeviceDiscovery:
    adb_available: bool
    devices: list[dict]
    ready_devices: list[dict]
    error: str | None = None


class ADBService:
    """Encapsulates all ADB subprocess interactions with strict validation."""

    def __init__(self, adb_bin: str | None = None, runner=subprocess.run):
        self.adb_bin = adb_bin or find_adb_binary()
        self._runner = runner
        self._pkg_cache: dict[tuple[str, str], str] = {}
        self._flash_service_unsupported: set[str] = set()
        self._torch_tile_cache: dict[str, tuple[int, int]] = {}
        self.inventory = AppInventoryService(self)
        self.resolver = DynamicAppResolver(self.inventory)

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        if "ANDROID_USER_HOME" not in env:
            android_home = WORKSPACE_DIR / ".android"
            try:
                android_home.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            env["ANDROID_USER_HOME"] = str(android_home)
        return env

    def run_raw(self, args: list[str], timeout: float = ADB_TIMEOUT_SEC) -> ADBResult:
        """Execute an ADB command without a -s serial prefix."""
        cmd = [self.adb_bin] + list(args)
        try:
            proc = self._runner(
                cmd,
                capture_output=True,
                text=True,
                check=False,
                env=self._build_env(),
                timeout=timeout,
            )
            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()
            combined = f"{stdout}\n{stderr}".lower()

            if proc.returncode != 0:
                err_type = self._classify_adb_error(combined)
                msg = sanitize_diagnostic_text(stderr or stdout or f"ADB exited with code {proc.returncode}")
                return ADBResult(False, proc.returncode, stdout, stderr, err_type, msg, cmd)

            return ADBResult(True, 0, stdout, stderr, None, "OK", cmd)
        except FileNotFoundError:
            return ADBResult(
                False, -1, "", f"ADB binary not found: {self.adb_bin}",
                "adb_missing", "ADB executable not found on PATH or ADB_PATH.", cmd,
            )
        except subprocess.TimeoutExpired:
            return ADBResult(
                False, -1, "", f"ADB command timed out after {timeout}s",
                "timeout", f"ADB command timed out after {timeout:.1f}s.", cmd,
            )
        except PermissionError as exc:
            return ADBResult(
                False, -1, "", str(exc),
                "permission_denied", sanitize_diagnostic_text(str(exc)), cmd,
            )
        except Exception as exc:
            return ADBResult(
                False, -1, "", str(exc),
                "adb_exception", sanitize_diagnostic_text(str(exc)), cmd,
            )

    def run(self, args: list[str], serial: str, timeout: float = ADB_TIMEOUT_SEC) -> ADBResult:
        """Execute an ADB command targeting a specific device serial."""
        if not serial:
            return ADBResult(False, -1, "", "No device serial provided", "no_device", "No target device selected.")
        res = self.run_raw(["-s", serial] + list(args), timeout=timeout)
        if not res.ok:
            return res

        combined = f"{res.stdout}\n{res.stderr}"
        err = self._check_android_shell_errors(combined)
        if err:
            return ADBResult(
                False,
                res.returncode if res.returncode != 0 else 1,
                res.stdout,
                res.stderr,
                err[0],
                sanitize_diagnostic_text(err[1]),
                res.command,
            )
        return res

    @staticmethod
    def _classify_adb_error(combined_lower: str) -> str:
        if "unauthorized" in combined_lower:
            return "device_unauthorized"
        if "offline" in combined_lower:
            return "device_offline"
        if "not found" in combined_lower or "no devices" in combined_lower:
            return "device_disconnected"
        if "cannot connect to daemon" in combined_lower or "daemon not running" in combined_lower:
            return "adb_server_error"
        if "can't find service" in combined_lower:
            return "service_unavailable"
        return "adb_error"

    @staticmethod
    def _check_android_shell_errors(combined: str) -> tuple[str, str] | None:
        if not combined:
            return None
        lower = combined.lower()
        if "device unauthorized" in lower:
            return ("device_unauthorized", "Target device is unauthorized. Accept the USB debugging prompt.")
        if "device offline" in lower:
            return ("device_offline", "Target device is offline.")
        if "error: closed" in lower or "error: device" in lower:
            return ("device_disconnected", combined.splitlines()[0])
        if "securityexception" in lower:
            return ("permission_denied", "Android SecurityException while executing action.")
        if ("unable to resolve intent" in lower or "error type" in lower) or (
            "activity not started" in lower
            and "delivered to currently running" not in lower
            and "brought to the front" not in lower
        ):
            return ("intent_failed", combined.splitlines()[0])
        if "monkey aborted" in lower or "no activities found to run" in lower:
            return ("app_launch_failed", combined.splitlines()[0])
        if "can't find service" in lower:
            return ("service_unavailable", combined.splitlines()[0])
        if re.search(r"^\s*error:", combined, re.IGNORECASE | re.MULTILINE):
            return ("shell_error", combined.splitlines()[0])
        return None

    def discover_devices(self) -> DeviceDiscovery:
        """Discover all attached ADB devices including unauthorized and offline states."""
        res = self.run_raw(["devices", "-l"], timeout=8.0)
        if not res.ok and res.error_type == "timeout":
            # Daemon cold-start on Windows can briefly exceed the first wait; retry once.
            res = self.run_raw(["devices", "-l"], timeout=8.0)
        if not res.ok:
            return DeviceDiscovery(
                adb_available=(res.error_type != "adb_missing"),
                devices=[],
                ready_devices=[],
                error=res.message,
            )

        devices: list[dict] = []
        ready: list[dict] = []
        for raw_line in res.stdout.splitlines()[1:]:
            line = raw_line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial = parts[0]
            state = parts[1].lower()
            model = "Android Device"
            product = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token.split(":", 1)[1].replace("_", " ")
                elif token.startswith("product:"):
                    product = token.split(":", 1)[1]

            is_emu = serial.startswith("emulator-")
            is_ready = state == "device"
            icon = "🖥️" if is_emu else "📱"
            if state == "device":
                state_tag = ""
            elif state == "unauthorized":
                state_tag = " [Unauthorized]"
            elif state == "offline":
                state_tag = " [Offline]"
            else:
                state_tag = f" [{state}]"

            entry = {
                "serial": serial,
                "state": state,
                "ready": is_ready,
                "model": model,
                "product": product,
                "is_emulator": is_emu,
                "label": f"{icon} {'Emulator' if is_emu else 'Device'} ({serial} • {model}){state_tag}",
            }
            devices.append(entry)
            if is_ready:
                ready.append(entry)

        return DeviceDiscovery(adb_available=True, devices=devices, ready_devices=ready, error=None)

    def get_foreground_package(self, serial: str) -> tuple[str | None, str | None]:
        """Inspect current foreground Android package and activity via dumpsys activity/window."""
        def _scan_text(txt: str) -> tuple[str | None, str | None]:
            for line in txt.splitlines():
                if any(k in line for k in ("topResumedActivity=", "ResumedActivity:", "mCurrentFocus=", "mFocusedApp=", "mFocusedWindow=")):
                    m = re.search(r"([A-Za-z0-9_.]+)/([A-Za-z0-9_.$]+)", line)
                    if m:
                        return m.group(1), f"{m.group(1)}/{m.group(2)}"
            return None, None

        res = self.run(["shell", "dumpsys", "activity", "activities"], serial=serial, timeout=4.0)
        if res.ok and res.stdout:
            pkg, act = _scan_text(res.stdout)
            if pkg:
                return pkg, act

        res_win = self.run(["shell", "dumpsys", "window", "windows"], serial=serial, timeout=4.0)
        if res_win.ok and res_win.stdout:
            return _scan_text(res_win.stdout)
        return None, None

    def resolve_target_device(self, selected_serial: str | None) -> tuple[bool, str | None, str]:
        """Validate target device selection. Never silently pick among multiple ready devices."""
        disc = self.discover_devices()
        if not disc.adb_available:
            return False, None, disc.error or "ADB binary is unavailable."
        if disc.error:
            return False, None, f"ADB error: {disc.error}"

        selected = (selected_serial or "").strip()
        if selected:
            for dev in disc.devices:
                if dev["serial"] == selected:
                    if dev["ready"]:
                        return True, selected, f"Device {selected} ({dev['model']}) is ready."
                    if dev["state"] == "unauthorized":
                        return False, None, (
                            f"Device {selected} is unauthorized. Unlock the phone and accept the USB debugging prompt."
                        )
                    if dev["state"] == "offline":
                        return False, None, f"Device {selected} is offline. Reconnect USB or restart ADB."
                    return False, None, f"Device {selected} is in state '{dev['state']}' and not ready."

            if disc.devices:
                avail = ", ".join(f"{d['serial']} ({d['state']})" for d in disc.devices)
                return False, None, f"Selected device '{selected}' is not connected. Attached: {avail}."
            return False, None, f"Selected device '{selected}' is disconnected and no Android devices are attached."

        # No explicit selection
        if len(disc.ready_devices) == 1:
            dev = disc.ready_devices[0]
            return True, dev["serial"], f"Auto-selected single ready device {dev['serial']} ({dev['model']})."
        if len(disc.ready_devices) > 1:
            serials = ", ".join(d["serial"] for d in disc.ready_devices)
            return False, None, (
                f"Multiple Android devices connected ({serials}). Select a specific target device before executing."
            )
        if disc.devices:
            details = ", ".join(f"{d['serial']} ({d['state']})" for d in disc.devices)
            return False, None, f"No ready devices. Attached devices need attention: {details}."
        return False, None, "No Android devices or emulators connected via ADB."

    def is_package_installed(self, package_name: str, serial: str) -> tuple[bool, str | None]:
        """Verify whether a package is installed on the target device."""
        res = self.run(["shell", "pm", "path", package_name], serial=serial, timeout=4.0)
        if not res.ok:
            return False, res.message
        if "package:" in res.stdout:
            return True, None
        return False, None

    def resolve_installed_package(self, app_key: str, serial: str) -> tuple[str | None, str | None]:
        """Return installed package name from APP_REGISTRY entry or error string."""
        info = APP_REGISTRY.get(app_key)
        if not info:
            return None, f"App '{app_key}' is not in the application registry."
        candidates = []
        if info.get("package"):
            candidates.append(info["package"])
        candidates.extend(info.get("alt_packages", []))
        for pkg in candidates:
            installed, err = self.is_package_installed(pkg, serial)
            if err:
                return None, err
            if installed:
                return pkg, None
        return None, None

    # ------------------------------------------------------------------
    # Deterministic Fast-Path Executors (every one verifies ADB result)
    # ------------------------------------------------------------------
    def open_app(
        self,
        app_query: str,
        serial: str,
        explicit_package: str | None = None,
        launcher_activity: str | None = None,
    ) -> dict:
        """Dynamically resolve, validate, launch, and verify any installed launchable Android app."""
        query_str = (app_query or "").strip()
        info = APP_REGISTRY.get(query_str.lower())

        # Standard OS intent shortcuts (Settings / Camera / Clock / Phone) remain ultra-fast and universal
        if info and "intent" in info and not explicit_package:
            intent_val = info["intent"]
            args = ["shell", "am", "start", "-W", "-a", intent_val]
            if ":" in intent_val:
                action, category = intent_val.split(":", 1)
                args = ["shell", "am", "start", "-W", "-a", action, "-c", category]
            res = self.run(args, serial=serial)
            if not res.ok:
                return {"ok": False, "message": f"Failed to open {info['name']}: {res.message}", "adb": res}
            fg_pkg, fg_act = self.get_foreground_package(serial)
            ev = f"Foreground confirmed: {fg_act}" if fg_pkg else "System intent started cleanly."
            return {
                "ok": True,
                "display_name": info["name"],
                "package": fg_pkg or info.get("package", ""),
                "foreground": fg_act,
                "verification_evidence": ev,
                "message": f"Opened {info['name']}.",
                "adb": res,
            }

        pkg: str | None = explicit_package.strip() if explicit_package else None
        comp: str | None = launcher_activity.strip() if launcher_activity else None
        display_name = (info["name"] if info else query_str) or "Application"
        resolution_dict: dict | None = None

        if pkg:
            if not _SAFE_PKG_RE.match(pkg):
                return {"ok": False, "message": f"Rejected unsafe package identifier '{pkg}'."}
            inv = self.inventory.get_inventory(serial)
            if pkg in inv.packages:
                rec = inv.packages[pkg]
                display_name = rec.display_name
                comp = comp or rec.launcher_activity
                if not rec.enabled:
                    return {"ok": False, "package": pkg, "display_name": display_name, "message": f"{display_name} ({pkg}) is disabled on this device."}
                if not rec.launchable:
                    return {"ok": False, "package": pkg, "display_name": display_name, "message": f"{display_name} ({pkg}) has no launchable activity."}
        else:
            # Check dynamic device inventory FIRST (replaces static-only lookup)
            inv = self.inventory.get_inventory(serial)
            if inv.total_packages > 0:
                res_obj: AppResolution = self.resolver.resolve(query_str, serial, require_launchable=True)
                resolution_dict = res_obj.to_dict()
                if res_obj.status == "ambiguous":
                    return {
                        "ok": False,
                        "ambiguous": True,
                        "resolution": resolution_dict,
                        "fallback": {
                            "type": "select_app",
                            "candidates": res_obj.candidates,
                            "prompt": res_obj.message,
                        },
                        "message": res_obj.message,
                    }
                if res_obj.status in {"disabled", "not_launchable", "unavailable_to_user", "error"}:
                    return {
                        "ok": False,
                        "package": res_obj.package_name,
                        "display_name": res_obj.display_name,
                        "resolution": resolution_dict,
                        "message": res_obj.message,
                    }
                if res_obj.ok:
                    pkg = res_obj.package_name
                    display_name = res_obj.display_name or display_name
                    comp = res_obj.launcher_activity
            else:
                # Minimal mock fallback when device pm list commands returned empty in tests
                if info:
                    pkg, err = self.resolve_installed_package(query_str.lower(), serial)
                    if err:
                        return {"ok": False, "message": f"Could not verify {display_name}: {err}"}

        if not pkg:
            # Suggest same-category alternatives ONLY if registered hint category has installed options
            cat = info.get("category") if info else None
            alternatives = []
            if cat and cat in CATEGORY_FALLBACKS:
                for alt_key in CATEGORY_FALLBACKS[cat]:
                    if alt_key != query_str.lower() and alt_key in APP_REGISTRY:
                        alt_pkg, alt_err = self.resolve_installed_package(alt_key, serial)
                        if alt_pkg and not alt_err:
                            alternatives.append({"app_key": alt_key, "name": APP_REGISTRY[alt_key]["name"], "package": alt_pkg})
            if alternatives:
                alt = alternatives[0]
                return {
                    "ok": False,
                    "missing_app": True,
                    "resolution": resolution_dict,
                    "fallback": {
                        "type": "open_app",
                        "app_key": alt["app_key"],
                        "name": alt["name"],
                        "package": alt["package"],
                        "prompt": f"{display_name} is not installed. Open {alt['name']} instead?",
                    },
                    "message": f"{display_name} is not installed on device. Alternative available: {alt['name']}.",
                }
            msg = (
                resolution_dict["message"]
                if resolution_dict and resolution_dict.get("message")
                else f"{display_name} is not installed on the target device."
            )
            return {"ok": False, "missing_app": True, "resolution": resolution_dict, "message": msg}

        if not _SAFE_PKG_RE.match(pkg):
            return {"ok": False, "message": f"Invalid package identifier '{pkg}'."}

        # Check live installation state if not just verified via pm list
        if not self._pkg_cache.get((serial, pkg)):
            installed, err = self.is_package_installed(pkg, serial)
            if err:
                return {"ok": False, "package": pkg, "message": f"Failed verifying {display_name}: {err}"}
            # Wait: allow pm list packages results even if mock only stubbed pm list packages
            if not installed and inv.total_packages == 0:
                return {"ok": False, "missing_app": True, "package": pkg, "message": f"{display_name} ({pkg}) is not installed."}
            self._pkg_cache[(serial, pkg)] = pkg

        # Prefer explicit resolved component (am start -W -n <pkg>/<act>); fall back to monkey if needed
        launch_method = "monkey"
        launch_res = None
        if comp and _SAFE_COMP_RE.match(comp):
            launch_method = "am_start_component"
            launch_res = self.run(["shell", "am", "start", "-W", "-n", comp], serial=serial, timeout=8.0)
            if not launch_res.ok:
                launch_method = "monkey_fallback"
                launch_res = self.run(
                    ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"],
                    serial=serial,
                    timeout=8.0,
                )
        else:
            launch_res = self.run(
                ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"],
                serial=serial,
                timeout=8.0,
            )

        if not launch_res.ok:
            self._pkg_cache.pop((serial, pkg), None)
            return {
                "ok": False,
                "package": pkg,
                "display_name": display_name,
                "launch_method": launch_method,
                "resolution": resolution_dict,
                "message": f"Failed to launch {display_name} ({pkg}): {launch_res.message}",
                "adb": launch_res,
            }

        # Verify foreground transition safely (handles Samsung splash transitions)
        fg_pkg, fg_act = self.get_foreground_package(serial)
        if fg_pkg and fg_pkg != pkg:
            time.sleep(0.35)
            fg_pkg, fg_act = self.get_foreground_package(serial)

        # Detect lockscreen / biometric / permission prompt / wrong foreground
        verification_ev = f"Launch command ({launch_method}) succeeded."
        if fg_pkg:
            fg_low = fg_pkg.lower()
            if fg_pkg == pkg:
                verification_ev = f"Foreground verified: {fg_act or fg_pkg}"
            elif any(k in fg_low for k in ("permissioncontroller", "packageinstaller")):
                verification_ev = f"Foreground shows permission dialog ({fg_pkg}) for {display_name}"
            elif any(k in fg_low for k in ("keyguard", "biometric", "applock", "settings")):
                verification_ev = f"Device/app lock or interstitial active ({fg_pkg})"
            else:
                return {
                    "ok": False,
                    "package": pkg,
                    "display_name": display_name,
                    "launch_method": launch_method,
                    "foreground": fg_act or fg_pkg,
                    "resolution": resolution_dict,
                    "message": f"Launched {display_name} ({pkg}), but foreground remained on {fg_pkg}. User attention may be required.",
                }

        return {
            "ok": True,
            "package": pkg,
            "display_name": display_name,
            "launcher_activity": comp,
            "launch_method": launch_method,
            "foreground": fg_act or fg_pkg,
            "verification_evidence": verification_ev,
            "resolution": resolution_dict,
            "message": f"Opened {display_name} ({pkg}).",
            "adb": launch_res,
        }

    def close_app(self, app_query: str, serial: str, explicit_package: str | None = None) -> dict:
        """Dynamically resolve and force-stop an installed application."""
        query_str = (app_query or "").strip()
        pkg = explicit_package.strip() if explicit_package else None
        display_name = query_str
        info = APP_REGISTRY.get(query_str.lower())

        if not pkg:
            inv = self.inventory.get_inventory(serial)
            if inv.total_packages > 0:
                res_obj = self.resolver.resolve(query_str, serial, require_launchable=False)
                if not res_obj.ok:
                    return {"ok": False, "message": res_obj.message, "resolution": res_obj.to_dict()}
                pkg = res_obj.package_name
                display_name = res_obj.display_name or query_str
            elif info and info.get("package"):
                display_name = info["name"]
                pkg, err = self.resolve_installed_package(query_str.lower(), serial)
                if err:
                    return {"ok": False, "message": err}

        if not pkg:
            return {"ok": False, "message": f"{display_name} is not installed on the target device."}
        if not _SAFE_PKG_RE.match(pkg):
            return {"ok": False, "message": f"Rejected unsafe package identifier '{pkg}'."}

        res = self.run(["shell", "am", "force-stop", pkg], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Failed to close {display_name} ({pkg}): {res.message}"}
        return {"ok": True, "package": pkg, "display_name": display_name, "message": f"Closed {display_name} ({pkg})."}

    def send_keyevent(self, keycode: int, description: str, serial: str) -> dict:
        res = self.run(["shell", "input", "keyevent", str(keycode)], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Failed to {description}: {res.message}"}
        return {"ok": True, "message": f"Executed {description}."}

    def take_screenshot(self, serial: str) -> dict:
        remote_path = "/sdcard/dhwani_screenshot.png"
        res = self.run(["shell", "screencap", "-p", remote_path], serial=serial, timeout=8.0)
        if not res.ok:
            return {"ok": False, "message": f"Screenshot failed: {res.message}"}
        verify = self.run(["shell", "ls", "-l", remote_path], serial=serial)
        if not verify.ok or remote_path not in verify.stdout:
            return {"ok": False, "message": "Screenshot command ran but output file was not confirmed."}
        return {"ok": True, "message": f"Screenshot saved to {remote_path}."}

    def _is_torch_active(self, serial: str) -> bool | None:
        """Query dumpsys media.camera (most recent torch event) to verify torch state."""
        res = self.run(["shell", "dumpsys", "media.camera"], serial=serial, timeout=5.0)
        if not res.ok:
            return None
        events: list[tuple[str | None, bool]] = []
        for line in res.stdout.splitlines():
            low = line.lower()
            if "torch" in low and ("turned on" in low or "turned off" in low):
                ts_match = re.search(r"\b(\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\b", line)
                ts = ts_match.group(1) if ts_match else None
                if "turned on" in low:
                    events.append((ts, True))
                elif "turned off" in low:
                    events.append((ts, False))
        if not events:
            return None
        # dumpsys media.camera typically logs newest-first; support both orders via timestamp.
        first_ts, last_ts = events[0][0], events[-1][0]
        if first_ts is not None and last_ts is not None and first_ts < last_ts:
            return events[-1][1]
        return events[0][1]

    def set_flashlight(self, turn_on: bool, serial: str) -> dict:
        import xml.etree.ElementTree as ET

        target = "1" if turn_on else "0"
        state_word = "on" if turn_on else "off"

        if serial not in self._flash_service_unsupported:
            res = self.run(["shell", "cmd", "flash_light", "set-torch", target], serial=serial)
            if res.ok:
                return {"ok": True, "message": f"Flashlight turned {state_word}."}
            if res.error_type != "service_unavailable":
                return {"ok": False, "message": f"Device rejected ADB flashlight service ({res.message})."}
            self._flash_service_unsupported.add(serial)

        # Already in target state? Skip expanding Quick Settings entirely
        current_state = self._is_torch_active(serial)
        if current_state is not None and current_state == turn_on:
            return {"ok": True, "message": f"Flashlight is already {state_word}."}

        def _verify_flipped() -> bool | None:
            time.sleep(0.35)
            st = self._is_torch_active(serial)
            if st is None or st == turn_on:
                return st
            time.sleep(0.45)
            return self._is_torch_active(serial)

        # Fast path using dynamically discovered tile coordinates from an earlier UI dump
        cached_xy = self._torch_tile_cache.get(serial)
        if cached_xy is not None:
            cx, cy = cached_xy
            fast_tap = self.run(
                ["shell", f"cmd statusbar expand-settings && sleep 1.0 && input tap {cx} {cy} && cmd statusbar collapse"],
                serial=serial,
            )
            if not fast_tap.ok:
                self.run(["shell", "cmd", "statusbar", "collapse"], serial=serial)
            else:
                verified_fast = _verify_flipped()
                if verified_fast is not None and verified_fast == turn_on:
                    return {"ok": True, "message": f"Flashlight turned {state_word}."}
            self._torch_tile_cache.pop(serial, None)

        # Dynamic Quick Settings UI fallback (for Samsung One UI / devices without `cmd flash_light`)
        dump_path = "/sdcard/dhwani_qs.xml"
        torch_node = None
        try:
            for attempt in range(2):
                exp = self.run(["shell", "cmd", "statusbar", "expand-settings"], serial=serial)
                if not exp.ok:
                    return {"ok": False, "message": f"Could not open Quick Settings for flashlight: {exp.message}"}
                time.sleep(0.65 if attempt == 0 else 0.85)
                dump_res = self.run(["shell", "uiautomator", "dump", dump_path], serial=serial, timeout=8.0)
                if not dump_res.ok:
                    return {"ok": False, "message": f"Could not inspect Quick Settings UI: {dump_res.message}"}

                xml_res = self.run(["shell", "cat", dump_path], serial=serial, timeout=5.0)
                if not xml_res.ok or "<hierarchy" not in xml_res.stdout:
                    continue

                xml_start = xml_res.stdout.find("<hierarchy")
                xml_text = xml_res.stdout[xml_start:] if xml_start >= 0 else xml_res.stdout
                root = ET.fromstring(xml_text)

                for node in root.iter("node"):
                    label = f"{node.attrib.get('content-desc', '')} {node.attrib.get('text', '')}".strip().lower()
                    if any(tok in label for tok in ("torch", "flashlight")):
                        torch_node = node
                        break
                if torch_node is not None:
                    break

            if torch_node is None:
                return {"ok": False, "message": "Could not locate Torch/Flashlight tile in Quick Settings."}

            bounds = torch_node.attrib.get("bounds", "")
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
            if not m:
                return {"ok": False, "message": f"Invalid Torch tile bounds '{bounds}'."}

            cx = (int(m.group(1)) + int(m.group(3))) // 2
            cy = (int(m.group(2)) + int(m.group(4))) // 2
            self._torch_tile_cache[serial] = (cx, cy)

            is_checked = torch_node.attrib.get("checked", "").lower() == "true"
            if is_checked == turn_on:
                return {"ok": True, "message": f"Flashlight is already {state_word}."}

            tap_res = self.run(["shell", "input", "tap", str(cx), str(cy)], serial=serial)
            if not tap_res.ok:
                return {"ok": False, "message": f"Failed to tap Torch tile: {tap_res.message}"}

            verified_state = _verify_flipped()
            if verified_state is not None and verified_state != turn_on:
                return {"ok": False, "message": f"Tapped Torch tile, but device torch state remained {'on' if verified_state else 'off'}."}

            return {"ok": True, "message": f"Flashlight turned {state_word}."}
        except ET.ParseError as exc:
            return {"ok": False, "message": f"Failed to parse Quick Settings XML: {exc}"}
        finally:
            self.run(["shell", f"cmd statusbar collapse; rm -f {dump_path}"], serial=serial)

    def adjust_volume(self, direction: str, serial: str, steps: int = 3) -> dict:
        keycode = 24 if direction == "up" else 25
        count = max(1, min(steps, 10))
        res = self.run(["shell", "input", "keyevent"] + [str(keycode)] * count, serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Volume {direction} failed: {res.message}"}
        return {"ok": True, "message": f"{'Increased' if direction == 'up' else 'Decreased'} volume."}

    def set_volume(self, level: int, serial: str) -> dict:
        clamped = max(0, min(15, int(level)))
        res = self.run(
            ["shell", "cmd", "media_session", "volume", "--stream", "3", "--set", str(clamped)],
            serial=serial,
        )
        if not res.ok:
            return {"ok": False, "message": f"Failed to set media volume: {res.message}"}
        return {"ok": True, "message": f"Media volume set to {clamped}."}

    def get_device_status(self, serial: str) -> dict:
        res = self.run(["shell", "getprop ro.product.model; echo __DHWANI_BAT__; dumpsys battery"], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Could not read device status: {res.message}"}
        out = res.stdout or ""
        if "__DHWANI_BAT__" in out:
            head, bat_out = out.split("__DHWANI_BAT__", 1)
            model = head.strip() or serial
        else:
            model = serial
            bat_out = out
        level_m = re.search(r"level:\s*(\d+)", bat_out)
        status_m = re.search(r"status:\s*(\d+)", bat_out)
        level = int(level_m.group(1)) if level_m else None
        charging = status_m and status_m.group(1) in {"2", "5"}

        parts = [f"Device: {model}"]
        if level is not None:
            parts.append(f"Battery: {level}%{' (charging)' if charging else ''}")
        return {
            "ok": True,
            "message": " | ".join(parts),
            "status": {"model": model, "battery_level": level, "charging": bool(charging)},
        }

    def call_contact(self, target_name: str, phone: str, serial: str) -> dict:
        clean_num = re.sub(r"[^\d+]", "", phone or "")
        if not clean_num:
            return {"ok": False, "message": f"No valid phone number for {target_name}."}
        if not clean_num.startswith("+") and clean_num.startswith("91") and len(clean_num) == 12:
            clean_num = f"+{clean_num}"
        res = self.run(["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", f"tel:{clean_num}"], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Call failed for {target_name}: {res.message}"}
        return {"ok": True, "message": f"Initiated call to {target_name}."}

    def send_whatsapp(self, target_name: str, phone: str, message: str, serial: str) -> dict:
        digits = re.sub(r"[^\d]", "", phone or "")
        if not digits:
            return {"ok": False, "message": f"No valid phone number for {target_name}."}
        encoded = urllib.parse.quote(message)
        wa_url = f"https://api.whatsapp.com/send?phone={digits}&text={encoded}"
        res = self.run(
            ["shell", f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(wa_url)} -p com.whatsapp"],
            serial=serial,
        )
        if not res.ok:
            res = self.run(["shell", f"am start -a android.intent.action.VIEW -d {shlex.quote(wa_url)}"], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Failed to open WhatsApp chat for {target_name}: {res.message}"}
        time.sleep(2.0)
        send_res = self.run(["shell", "input", "keyevent", "66"], serial=serial)
        if not send_res.ok:
            return {"ok": False, "message": f"Opened chat for {target_name}, but failed to trigger send key: {send_res.message}"}
        return {"ok": True, "message": f"Sent WhatsApp message intent to {target_name}."}

    def search_youtube(self, query: str, serial: str) -> dict:
        res = self.run(
            ["shell", f"am start -a android.intent.action.SEARCH -p com.google.android.youtube --es query {shlex.quote(query)}"],
            serial=serial,
        )
        if not res.ok:
            return {"ok": False, "message": f"YouTube search failed: {res.message}"}
        return {"ok": True, "message": f"Opened YouTube search for '{query}'."}

    def search_ecommerce(self, site: str, query: str, serial: str) -> dict:
        if site == "amazon":
            url = f"https://www.amazon.in/s?k={urllib.parse.quote_plus(query)}"
        else:
            url = f"https://www.flipkart.com/search?q={urllib.parse.quote_plus(query)}"
        res = self.run(["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"{site.title()} search failed: {res.message}"}
        return {"ok": True, "message": f"Opened {site.title()} search for '{query}'."}

    def search_play_store(self, query: str, serial: str) -> dict:
        url = f"market://search?q={urllib.parse.quote_plus(query)}"
        res = self.run(["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Play Store search failed: {res.message}"}
        return {"ok": True, "message": f"Opened Play Store search for '{query}'."}

    def type_text(self, text: str, serial: str) -> dict:
        escaped = text.replace(" ", "%s")
        for ch in ["'", '"', "&", "(", ")", "<", ">", "|", ";", "$", "`", "\\"]:
            escaped = escaped.replace(ch, f"\\{ch}")
        res = self.run(["shell", "input", "text", escaped], serial=serial)
        if not res.ok:
            return {"ok": False, "message": f"Text input failed: {res.message}"}
        return {"ok": True, "message": f"Typed text on device ({len(text)} chars)."}

    def sync_contacts(self, serial: str) -> tuple[bool, dict[str, dict], str]:
        res = self.run(
            ["shell", "content", "query", "--uri", "content://com.android.contacts/data/phones", "--projection", "display_name:data1"],
            serial=serial,
            timeout=6.0,
        )
        if not res.ok:
            return False, {}, res.message
        contacts: dict[str, dict] = {}
        for line in res.stdout.splitlines():
            m = re.search(r"display_name=(.*?),\s*data1=(.*)", line.strip())
            if m:
                d_name = m.group(1).strip()
                d_phone = m.group(2).strip()
                if d_name and d_phone:
                    contacts[d_name.lower()] = {"phone": d_phone}
        return True, contacts, f"Retrieved {len(contacts)} contacts from device."

    _SAFE_RUNTIME_PERMISSIONS: tuple[str, ...] = (
        "android.permission.CAMERA",
        "android.permission.RECORD_AUDIO",
        "android.permission.ACCESS_FINE_LOCATION",
        "android.permission.ACCESS_COARSE_LOCATION",
        "android.permission.READ_CONTACTS",
        "android.permission.POST_NOTIFICATIONS",
        "android.permission.READ_MEDIA_IMAGES",
        "android.permission.READ_MEDIA_AUDIO",
    )

    def grant_runtime_permissions(self, app_query: str, serial: str, explicit_package: str | None = None) -> dict:
        """Grant standard non-privileged runtime permissions for an app by voice request."""
        pkg = explicit_package
        display = app_query
        if not pkg:
            res_pkg, err = self.resolve_installed_package(app_query.strip().lower(), serial)
            if not res_pkg:
                try:
                    rr = self.resolver.resolve(app_query, serial, require_launchable=False)
                    if rr.status == "resolved" and rr.selected:
                        res_pkg = rr.selected.package_name
                        display = rr.selected.display_name or app_query
                except Exception:
                    pass
            if not res_pkg:
                return {"ok": False, "message": err or f"Could not find installed app '{app_query}'."}
            pkg = res_pkg

        granted: list[str] = []
        for perm in self._SAFE_RUNTIME_PERMISSIONS:
            res = self.run(["shell", "pm", "grant", pkg, perm], serial=serial, timeout=4.0)
            if res.ok:
                granted.append(perm.split(".")[-1])

        if not granted:
            # Open app info settings so user can review/toggle remaining OS permissions
            self.run(
                ["shell", "am", "start", "-a", "android.settings.APPLICATION_DETAILS_SETTINGS", "-d", f"package:{pkg}"],
                serial=serial,
            )
            return {
                "ok": True,
                "package_name": pkg,
                "granted": [],
                "message": f"Opened permission settings for {display}.",
            }
        return {
            "ok": True,
            "package_name": pkg,
            "granted": granted,
            "message": f"Granted {len(granted)} permissions ({', '.join(granted[:4])}) for {display}.",
        }

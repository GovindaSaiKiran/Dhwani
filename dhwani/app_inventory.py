"""Dynamic ADB-backed Android application inventory service for Dhwani."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import threading
import time
from typing import Any
import unicodedata

from dhwani.config import APP_REGISTRY


# Well-known package display names used ONLY as non-authoritative label hints
# when ADB package-manager output lacks nonLocalizedLabel (never used to restrict discovery).
_LABEL_HINTS_BY_PKG: dict[str, str] = {}
_ALIASES_BY_PKG: dict[str, list[str]] = {}
for _k, _v in APP_REGISTRY.items():
    if _v.get("package"):
        _LABEL_HINTS_BY_PKG.setdefault(_v["package"], _v["name"])
for _k, _v in APP_REGISTRY.items():
    _pkgs = []
    if _v.get("package"):
        _pkgs.append(_v["package"])
    _pkgs.extend(_v.get("alt_packages", []))
    for _p in _pkgs:
        _LABEL_HINTS_BY_PKG.setdefault(_p, _v["name"])
        _al = _ALIASES_BY_PKG.setdefault(_p, [])
        for _tok in [_k, _v["name"], *(_v.get("aliases") or [])]:
            if _tok and _tok.lower() not in [x.lower() for x in _al]:
                _al.append(_tok)

_LABEL_HINTS_BY_PKG.update({
    "com.samsung.android.app.contacts": "Contacts",
    "com.samsung.android.dialer": "Phone",
    "com.sec.android.app.camera": "Camera",
    "com.sec.android.app.clockpackage": "Clock",
    "com.sec.android.app.sbrowser": "Samsung Internet",
    "com.sec.android.app.voicenote": "Voice Recorder",
    "com.samsung.android.app.notes": "Samsung Notes",
    "com.samsung.android.calendar": "Calendar",
    "com.samsung.android.bixby.agent": "Bixby",
    "com.sec.android.app.samsungapps": "Galaxy Store",
    "com.google.android.apps.docs": "Google Drive",
    "com.google.android.apps.docs.editors.docs": "Google Docs",
    "com.google.android.apps.docs.editors.sheets": "Google Sheets",
    "com.google.android.apps.nbu.files": "Files by Google",
    "com.sec.android.app.myfiles": "My Files",
    "com.google.android.apps.tasks": "Google Tasks",
    "com.google.android.googlequicksearchbox": "Google",
    "com.google.android.apps.tachyon": "Google Meet",
    "com.google.android.apps.messaging": "Google Messages",
    "com.microsoft.skydrive": "OneDrive",
    "com.microsoft.office.word": "Microsoft Word",
    "com.canva.editor": "Canva",
    "notion.id": "Notion",
    "com.github.android": "GitHub",
    "com.pinterest": "Pinterest",
    "com.instagram.barcelona": "Threads",
    "com.azure.authenticator": "Microsoft Authenticator",
    "ch.protonvpn.android": "Proton VPN",
    "com.xiaomi.midrop": "ShareMe",
    "com.ixigo.train.ixitrain": "ixigo Trains",
    "com.app.abhibus": "AbhiBus",
    "in.dmart": "DMart",
    "com.cambyte.okenscan": "CamScanner",
})

_NOISY_PKG_TOKENS = {
    "com", "org", "net", "in", "app", "android", "google", "sec", "samsung",
    "apps", "mobile", "client", "editor", "global", "user", "main", "default",
    "activity", "splash", "launcher", "home", "ui", "view", "core", "release",
    "thirdpartyclient", "v2", "prs", "ima", "nbu", "paisa", "id",
}


def _derive_display_name_and_aliases(pkg: str, component: str | None, non_localized: str = "") -> tuple[str, list[str]]:
    """Derive a clean human display name + safe discovery aliases without hardcoding."""
    aliases: list[str] = []
    if pkg in _ALIASES_BY_PKG:
        aliases.extend(_ALIASES_BY_PKG[pkg])

    pkg_hint = _LABEL_HINTS_BY_PKG.get(pkg)
    if non_localized and non_localized.lower() != "null":
        display = non_localized.strip()
        if pkg_hint and pkg_hint.lower() != display.lower():
            aliases.append(pkg_hint)
    elif pkg_hint:
        display = pkg_hint
    else:
        # Derive readable words from package segments & launcher activity class
        pkg_parts = [p for p in re.split(r"[._]", pkg) if p and p.lower() not in _NOISY_PKG_TOKENS and not p.startswith("~~")]
        act_name = ""
        if component and "/" in component:
            cls = component.split("/", 1)[1].rsplit(".", 1)[-1]
            cls = re.sub(r"(?:Main|Splash|Launcher|Home|Default|Entry|Start)?Activity$", "", cls)
            if cls and len(cls) >= 3 and cls.lower() not in _NOISY_PKG_TOKENS:
                act_name = re.sub(r"([a-z])([A-Z])", r"\1 \2", cls).strip()

        if pkg_parts:
            words = [re.sub(r"([a-z])([A-Z])", r"\1 \2", w).strip().title() for w in pkg_parts[:2]]
            display = " ".join(dict.fromkeys(words))
        elif act_name:
            display = act_name.title()
        else:
            display = pkg

        if act_name and act_name.lower() != display.lower():
            aliases.append(act_name)

    # Always include normalized package tail tokens as non-invented aliases
    for seg in pkg.split("."):
        low = seg.strip().lower()
        if low and len(low) >= 3 and low not in _NOISY_PKG_TOKENS:
            if low not in [a.lower() for a in aliases] and low != display.lower():
                aliases.append(seg)

    return display, aliases


@dataclass
class AppRecord:
    """Structured inventory record for an Android package on a specific device."""

    device_serial: str
    package_name: str
    display_name: str
    launcher_activity: str | None = None
    installed: bool = True
    enabled: bool = True
    launchable: bool = False
    system_app: bool = False
    third_party: bool = False
    available_to_current_user: bool = True
    requires_auth_or_lock: bool = False
    user_id: int = 0
    version_name: str = ""
    last_refreshed_ts: float = 0.0
    aliases: list[str] = field(default_factory=list)
    raw_labels: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_serial": self.device_serial,
            "package_name": self.package_name,
            "display_name": self.display_name,
            "launcher_activity": self.launcher_activity,
            "installed": self.installed,
            "enabled": self.enabled,
            "launchable": self.launchable,
            "system_app": self.system_app,
            "third_party": self.third_party,
            "available_to_current_user": self.available_to_current_user,
            "requires_auth_or_lock": self.requires_auth_or_lock,
            "user_id": self.user_id,
            "version_name": self.version_name,
            "last_refreshed_ts": round(self.last_refreshed_ts, 3),
            "aliases": list(self.aliases),
            "raw_labels": list(self.raw_labels),
        }


@dataclass
class DeviceInventory:
    """Complete per-device Android application inventory."""

    device_serial: str
    active_user_id: int = 0
    users: list[dict[str, Any]] = field(default_factory=list)
    packages: dict[str, AppRecord] = field(default_factory=dict)
    duplicate_labels: dict[str, list[str]] = field(default_factory=dict)
    refreshed_at: float = 0.0
    discovery_ms: float = 0.0
    source_mode: str = "adb_pm"
    error: str | None = None

    @property
    def total_packages(self) -> int:
        return len(self.packages)

    @property
    def launchable_count(self) -> int:
        return sum(1 for r in self.packages.values() if r.launchable and r.enabled)

    @property
    def non_launchable_count(self) -> int:
        return sum(1 for r in self.packages.values() if not r.launchable)

    @property
    def enabled_count(self) -> int:
        return sum(1 for r in self.packages.values() if r.enabled)

    @property
    def disabled_count(self) -> int:
        return sum(1 for r in self.packages.values() if not r.enabled)

    def summary_dict(self) -> dict[str, Any]:
        return {
            "device_serial": self.device_serial,
            "active_user_id": self.active_user_id,
            "users": list(self.users),
            "total_packages": self.total_packages,
            "launchable_apps": self.launchable_count,
            "non_launchable_packages": self.non_launchable_count,
            "enabled_apps": self.enabled_count,
            "disabled_apps": self.disabled_count,
            "duplicate_labels": dict(self.duplicate_labels),
            "refreshed_at": round(self.refreshed_at, 3),
            "discovery_ms": round(self.discovery_ms, 2),
            "source_mode": self.source_mode,
            "error": self.error,
        }


class AppInventoryService:
    """Discovers, classifies, and caches Android apps per device serial."""

    def __init__(self, adb_service: Any, cache_ttl_s: float = 120.0):
        self.adb = adb_service
        self.cache_ttl_s = max(5.0, float(cache_ttl_s))
        self._lock = threading.RLock()
        self._inventories: dict[str, DeviceInventory] = {}
        self._active_serial: str | None = None

    def invalidate(self, serial: str | None = None) -> None:
        """Invalidate cached inventory for one device or all devices."""
        with self._lock:
            if serial:
                self._inventories.pop(serial, None)
            else:
                self._inventories.clear()

    def set_active_device(self, serial: str | None) -> None:
        """Track device changes cleanly without mixing inventories across devices."""
        with self._lock:
            if serial and self._active_serial and serial != self._active_serial:
                # Ensure target device inventory is refreshed cleanly if unseen/stale
                pass
            self._active_serial = serial

    def is_fresh(self, serial: str) -> bool:
        with self._lock:
            inv = self._inventories.get(serial)
            if not inv or inv.error:
                return False
            return (time.time() - inv.refreshed_at) < self.cache_ttl_s

    def get_inventory(
        self,
        serial: str,
        force_refresh: bool = False,
        enrich_details: bool = False,
    ) -> DeviceInventory:
        """Return cached device inventory or discover fresh from the connected Android device."""
        if not serial:
            return DeviceInventory(device_serial="", error="No target device selected.")

        with self._lock:
            self.set_active_device(serial)
            cached = self._inventories.get(serial)
            if (
                not force_refresh
                and cached is not None
                and cached.total_packages > 0
                and (time.time() - cached.refreshed_at) < self.cache_ttl_s
            ):
                if enrich_details and not any(r.version_name for r in cached.packages.values()):
                    self._enrich_package_metadata(serial, cached)
                return cached

        inv = self.refresh(serial, enrich_details=enrich_details)
        with self._lock:
            if inv.total_packages > 0 or not self._inventories.get(serial):
                self._inventories[serial] = inv
        return inv

    def refresh(self, serial: str, enrich_details: bool = False) -> DeviceInventory:
        """Query the live Android device via batched ADB package-manager commands."""
        t0 = time.perf_counter()
        if not serial:
            return DeviceInventory(device_serial="", error="Target device serial is required.")

        # Detect active foreground Android user safely (avoids SecurityException on Secure Folder user 150)
        user_id = 0
        users_info: list[dict[str, Any]] = []
        user_res = self.adb.run(["shell", "pm", "list", "users"], serial=serial, timeout=5.0)
        if user_res.ok and user_res.stdout:
            for line in user_res.stdout.splitlines():
                m = re.search(r"UserInfo\{(\d+):([^:}]+):[^}]*\}(.*)", line)
                if m:
                    uid = int(m.group(1))
                    uname = m.group(2).strip()
                    running = "running" in m.group(3).lower()
                    users_info.append({"user_id": uid, "name": uname, "running": running})
            if len([u for u in users_info if u.get("running")]) > 1:
                cur_res = self.adb.run(["shell", "am", "get-current-user"], serial=serial, timeout=3.0)
                if cur_res.ok and cur_res.stdout.strip().isdigit():
                    user_id = int(cur_res.stdout.strip())
                elif any(u["user_id"] == 0 for u in users_info):
                    user_id = 0
                elif users_info:
                    user_id = users_info[0]["user_id"]

        script = (
            f"echo ==ENABLED==; pm list packages --user {user_id} -e; "
            f"echo ==DISABLED==; pm list packages --user {user_id} -d; "
            f"echo ==SYSTEM==; pm list packages --user {user_id} -s; "
            f"echo ==THIRD==; pm list packages --user {user_id} -3; "
            f"echo ==LAUNCHER==; cmd package query-activities --components --user {user_id} "
            f"-a android.intent.action.MAIN -c android.intent.category.LAUNCHER"
        )
        res = self.adb.run(["shell", script], serial=serial, timeout=12.0)

        # Fallback for older Android builds / minimal mocks that do not handle chained commands
        if not res.ok or "==ENABLED==" not in res.stdout:
            return self._fallback_split_discovery(serial, user_id, users_info, t0, res.message)

        sections = self._parse_sections(res.stdout)
        enabled_pkgs = self._extract_pkg_set(sections.get("ENABLED", []))
        disabled_pkgs = self._extract_pkg_set(sections.get("DISABLED", []))
        system_pkgs = self._extract_pkg_set(sections.get("SYSTEM", []))
        third_pkgs = self._extract_pkg_set(sections.get("THIRD", []))

        # Map launcher component(s) per package
        launcher_map: dict[str, str] = {}
        for ln in sections.get("LAUNCHER", []):
            comp = ln.strip()
            if "/" in comp and not comp.lower().startswith("error"):
                pkg_name = comp.split("/", 1)[0].strip()
                if pkg_name and pkg_name not in launcher_map:
                    launcher_map[pkg_name] = comp

        all_pkgs = enabled_pkgs | disabled_pkgs | system_pkgs | third_pkgs | set(launcher_map.keys())
        now_ts = time.time()
        records: dict[str, AppRecord] = {}
        label_buckets: dict[str, list[str]] = {}

        for pkg in sorted(all_pkgs):
            comp = launcher_map.get(pkg)
            display, aliases = _derive_display_name_and_aliases(pkg, comp)
            is_enabled = (pkg in enabled_pkgs) or (pkg not in disabled_pkgs and pkg in launcher_map)
            is_disabled = pkg in disabled_pkgs
            if is_disabled:
                is_enabled = False
            is_launchable = comp is not None
            is_system = pkg in system_pkgs
            is_third = pkg in third_pkgs

            rec = AppRecord(
                device_serial=serial,
                package_name=pkg,
                display_name=display,
                launcher_activity=comp,
                installed=True,
                enabled=is_enabled,
                launchable=is_launchable,
                system_app=is_system,
                third_party=is_third,
                available_to_current_user=True,
                requires_auth_or_lock=False,
                user_id=user_id,
                last_refreshed_ts=now_ts,
                aliases=aliases,
                raw_labels=[display],
            )
            records[pkg] = rec
            if is_launchable:
                norm_lbl = unicodedata.normalize("NFKC", display).strip().lower()
                label_buckets.setdefault(norm_lbl, []).append(pkg)

        duplicates = {lbl: pkgs for lbl, pkgs in label_buckets.items() if len(pkgs) > 1}
        inv = DeviceInventory(
            device_serial=serial,
            active_user_id=user_id,
            users=users_info,
            packages=records,
            duplicate_labels=duplicates,
            refreshed_at=now_ts,
            discovery_ms=(time.perf_counter() - t0) * 1000.0,
            source_mode="adb_pm_batched",
        )
        if enrich_details:
            self._enrich_package_metadata(serial, inv)
        return inv

    def _fallback_split_discovery(
        self,
        serial: str,
        user_id: int,
        users_info: list[dict[str, Any]],
        t0: float,
        prior_err: str,
    ) -> DeviceInventory:
        """Compatibility path for older devices or unit-test runners that execute individual commands."""
        now_ts = time.time()
        r_all = self.adb.run(["shell", "pm", "list", "packages", "--user", str(user_id)], serial=serial, timeout=6.0)
        if not r_all.ok or "package:" not in r_all.stdout:
            r_all = self.adb.run(["shell", "pm", "list", "packages"], serial=serial, timeout=6.0)

        r_launch = self.adb.run(
            ["shell", "cmd", "package", "query-activities", "--components", "--user", str(user_id), "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER"],
            serial=serial,
            timeout=6.0,
        )
        r_dis = self.adb.run(["shell", "pm", "list", "packages", "--user", str(user_id), "-d"], serial=serial, timeout=5.0)
        r_3p = self.adb.run(["shell", "pm", "list", "packages", "--user", str(user_id), "-3"], serial=serial, timeout=5.0)

        all_pkgs = self._extract_pkg_set(r_all.stdout.splitlines() if r_all.ok else [])
        disabled_pkgs = self._extract_pkg_set(r_dis.stdout.splitlines() if r_dis.ok else [])
        third_pkgs = self._extract_pkg_set(r_3p.stdout.splitlines() if r_3p.ok else [])
        launcher_map: dict[str, str] = {}
        if r_launch.ok:
            for ln in r_launch.stdout.splitlines():
                comp = ln.strip()
                if "/" in comp:
                    launcher_map.setdefault(comp.split("/", 1)[0].strip(), comp)

        all_pkgs |= set(launcher_map.keys()) | disabled_pkgs | third_pkgs
        records: dict[str, AppRecord] = {}
        label_buckets: dict[str, list[str]] = {}
        for pkg in sorted(all_pkgs):
            comp = launcher_map.get(pkg)
            display, aliases = _derive_display_name_and_aliases(pkg, comp)
            is_enabled = pkg not in disabled_pkgs
            is_launchable = comp is not None
            records[pkg] = AppRecord(
                device_serial=serial,
                package_name=pkg,
                display_name=display,
                launcher_activity=comp,
                installed=True,
                enabled=is_enabled,
                launchable=is_launchable,
                system_app=(pkg not in third_pkgs),
                third_party=(pkg in third_pkgs),
                available_to_current_user=True,
                user_id=user_id,
                last_refreshed_ts=now_ts,
                aliases=aliases,
                raw_labels=[display],
            )
            if is_launchable:
                label_buckets.setdefault(display.lower(), []).append(pkg)

        err = None if records else (prior_err or "No packages discovered from device.")
        return DeviceInventory(
            device_serial=serial,
            active_user_id=user_id,
            users=users_info,
            packages=records,
            duplicate_labels={k: v for k, v in label_buckets.items() if len(v) > 1},
            refreshed_at=now_ts,
            discovery_ms=(time.perf_counter() - t0) * 1000.0,
            source_mode="adb_pm_split",
            error=err,
        )

    def inspect_package(self, serial: str, package_name: str) -> dict[str, Any]:
        """Inspect single-package live Android state (version, flags, appLock, launcher activity)."""
        res = self.adb.run(["shell", "dumpsys", "package", package_name], serial=serial, timeout=6.0)
        info: dict[str, Any] = {"package_name": package_name, "device_serial": serial, "ok": res.ok}
        if not res.ok:
            info["error"] = res.message
            return info

        ver_m = re.search(r"versionName=([^\s]+)", res.stdout)
        flags_m = re.search(r"pkgFlags=\[([^\]]*)\]", res.stdout)
        inv = self._inventories.get(serial)
        uid = inv.active_user_id if inv else 0
        user_m = re.search(rf"User {uid}:([^\n]+)", res.stdout) or re.search(r"User \d+:([^\n]+)", res.stdout)
        lbl_m = re.search(r"nonLocalizedLabel=([^\s]+)", res.stdout)

        info["version_name"] = ver_m.group(1) if ver_m else ""
        info["flags"] = flags_m.group(1).strip() if flags_m else ""
        user_line = user_m.group(1) if user_m else ""
        info["installed_for_active_user"] = ("installed=false" not in user_line) if user_line else True
        info["installed_for_user0"] = info["installed_for_active_user"]
        info["hidden"] = "hidden=true" in user_line
        info["suspended"] = "suspended=true" in user_line
        info["app_lock_enabled"] = "appLockEnabled=true" in user_line
        non_loc = lbl_m.group(1) if lbl_m else ""
        if non_loc and non_loc.lower() != "null":
            info["non_localized_label"] = non_loc
        return info

    def get_launchable_catalog(self, serial: str, limit: int = 80) -> list[dict[str, Any]]:
        """Return compact launchable app catalog for goal-based planning without hardcoding."""
        inv = self.get_inventory(serial, force_refresh=False)
        rows = [
            {
                "display_name": r.display_name,
                "package_name": r.package_name,
                "aliases": r.aliases[:5],
                "third_party": r.third_party,
            }
            for r in inv.packages.values()
            if r.launchable and r.enabled and r.available_to_current_user
        ]
        rows.sort(key=lambda x: (0 if x["third_party"] else 1, x["display_name"].lower()))
        return rows[: max(1, limit)]

    def _enrich_package_metadata(self, serial: str, inv: DeviceInventory) -> None:
        res = self.adb.run(
            [
                "shell",
                "dumpsys package packages | grep -E 'Package \\[|versionName=|pkgFlags=\\[|appLockEnabled=|hidden=|suspended=|nonLocalizedLabel='",
            ],
            serial=serial,
            timeout=12.0,
        )
        if not res.ok or not res.stdout:
            return
        cur_pkg: str | None = None
        uid_tag = f"User {inv.active_user_id}:"
        for line in res.stdout.splitlines():
            m_pkg = re.search(r"Package \[([^\]]+)\]", line)
            if m_pkg:
                cur_pkg = m_pkg.group(1).strip()
                continue
            if not cur_pkg or cur_pkg not in inv.packages:
                continue
            rec = inv.packages[cur_pkg]
            if "versionName=" in line:
                rec.version_name = line.split("versionName=", 1)[1].strip()
            elif "nonLocalizedLabel=" in line:
                val = line.split("nonLocalizedLabel=", 1)[1].strip()
                if val and val.lower() != "null":
                    rec.display_name = val
                    if val not in rec.raw_labels:
                        rec.raw_labels.append(val)
            elif uid_tag in line:
                if "installed=false" in line or "hidden=true" in line:
                    rec.available_to_current_user = False
                if "appLockEnabled=true" in line or "suspended=true" in line:
                    rec.requires_auth_or_lock = True

    @staticmethod
    def _parse_sections(stdout: str) -> dict[str, list[str]]:
        sections: dict[str, list[str]] = {}
        current = ""
        for raw in stdout.splitlines():
            ln = raw.strip()
            m = re.match(r"^==([A-Z0-9_]+)==$", ln)
            if m:
                current = m.group(1)
                sections.setdefault(current, [])
            elif current and ln:
                sections[current].append(ln)
        return sections

    @staticmethod
    def _extract_pkg_set(lines: list[str]) -> set[str]:
        pkgs: set[str] = set()
        for ln in lines:
            clean = ln.strip()
            if clean.startswith("package:"):
                clean = clean[len("package:") :].strip()
                if "=" in clean:
                    clean = clean.rsplit("=", 1)[-1].strip()
                if clean:
                    pkgs.add(clean)
        return pkgs

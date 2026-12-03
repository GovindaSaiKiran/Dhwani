"""Dynamic inventory-driven application name resolver and separate alias store."""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import json
from pathlib import Path
import re
import threading
import unicodedata
from typing import Any

from dhwani.app_inventory import AppInventoryService, AppRecord, DeviceInventory
from dhwani.config import WORKSPACE_DIR
from dhwani.language import normalize_command


USER_APP_ALIASES_FILE = WORKSPACE_DIR / "user_app_aliases.json"


class UserAliasStore:
    """Persists user-defined app aliases separately from discovered device inventory."""

    def __init__(self, path: Path = USER_APP_ALIASES_FILE):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(k).strip().lower(): str(v).strip() for k, v in data.items() if str(k).strip() and str(v).strip()}
        except Exception:
            return {}

    def _save(self, mapping: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(mapping, indent=2, ensure_ascii=False), encoding="utf-8")

    def list_aliases(self) -> dict[str, str]:
        with self._lock:
            return self._load()

    def set_alias(self, alias: str, package_name: str) -> dict[str, str]:
        key = unicodedata.normalize("NFKC", alias).strip().lower()
        pkg = package_name.strip()
        if not key or not pkg:
            raise ValueError("Both alias and package_name must be non-empty.")
        with self._lock:
            data = self._load()
            data[key] = pkg
            self._save(data)
            return data

    def remove_alias(self, alias: str) -> dict[str, str]:
        key = unicodedata.normalize("NFKC", alias).strip().lower()
        with self._lock:
            data = self._load()
            data.pop(key, None)
            self._save(data)
            return data


@dataclass
class AppResolution:
    """Structured result of dynamic application name resolution."""

    status: str  # resolved | ambiguous | disabled | not_launchable | unavailable_to_user | not_found | error
    query: str
    normalized_query: str
    package_name: str | None = None
    display_name: str | None = None
    launcher_activity: str | None = None
    confidence: float = 0.0
    match_type: str = "none"
    requires_auth: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)
    inventory_refreshed: bool = False
    message: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "resolved" and bool(self.package_name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "normalized_query": self.normalized_query,
            "package_name": self.package_name,
            "display_name": self.display_name,
            "launcher_activity": self.launcher_activity,
            "confidence": round(self.confidence, 3),
            "match_type": self.match_type,
            "requires_auth": self.requires_auth,
            "candidates": list(self.candidates),
            "inventory_refreshed": self.inventory_refreshed,
            "message": self.message,
            "diagnostics": dict(self.diagnostics),
        }


# Lightweight Indic script -> phonetic Latin transliterator (Devanagari, Telugu, Tamil, Kannada, Malayalam)
def _transliterate_indic_to_latin(text: str) -> str:
    """Best-effort script-agnostic phonetic transliteration of Indic Unicode codepoints."""
    # Offset-based Brahmic block mapping relative to Devanagari U+0900 (Telugu +0x300, Kannada +0x380, etc.)
    # Supports direct mapping of independent vowels, consonants, matras, and virama cleanly.
    _DEVANAGARI_MAP = {
        0x05: "a", 0x06: "aa", 0x07: "i", 0x08: "ee", 0x09: "u", 0x0A: "oo",
        0x0F: "e", 0x10: "ai", 0x13: "o", 0x14: "au",
        0x15: "k", 0x16: "kh", 0x17: "g", 0x18: "gh", 0x1A: "ch", 0x1B: "ch",
        0x1C: "j", 0x1D: "jh", 0x1F: "t", 0x20: "th", 0x21: "d", 0x22: "dh",
        0x23: "n", 0x24: "t", 0x25: "th", 0x26: "d", 0x27: "dh", 0x28: "n",
        0x2A: "p", 0x2B: "ph", 0x2C: "b", 0x2D: "bh", 0x2E: "m",
        0x2F: "y", 0x30: "r", 0x32: "l", 0x33: "l", 0x35: "v",
        0x36: "sh", 0x37: "sh", 0x38: "s", 0x39: "h",
        0x3E: "a", 0x3F: "i", 0x40: "i", 0x41: "u", 0x42: "u",
        0x46: "e", 0x47: "e", 0x48: "ai", 0x4A: "o", 0x4B: "o", 0x4C: "au",
        0x4D: "",  # virama strips inherent 'a'
        0x02: "n", 0x03: "h",
    }
    _BASES = (0x0900, 0x0980, 0x0A00, 0x0A80, 0x0B00, 0x0B80, 0x0C00, 0x0C80, 0x0D00)
    # Extra Dravidian short/long vowels (Telugu/Kannada/Tamil/Malayalam U+0C12=short O -> +0x12)
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        cp = ord(ch)
        mapped = None
        for base in _BASES:
            if base <= cp < base + 0x80:
                off = cp - base
                if off == 0x12:
                    mapped = "o"
                elif off == 0x0E:
                    mapped = "e"
                elif off in _DEVANAGARI_MAP:
                    mapped = _DEVANAGARI_MAP[off]
                    # Inherent 'a' after consonant if next char is NOT a vowel sign/virama
                    if 0x15 <= off <= 0x39:
                        nxt = ord(text[i + 1]) if i + 1 < len(text) else 0
                        nxt_off = nxt - base if (base <= nxt < base + 0x80) else -1
                        if not (0x3E <= nxt_off <= 0x4D):
                            mapped += "a"
                break
        out.append(mapped if mapped is not None else ch)
        i += 1
    res = "".join(out)
    # Strip English-loanword trailing 'a' cleanly & collapse doubles (e.g. kaanva -> kanva / noshana -> noshan)
    res = re.sub(r"([bcdfghjklmnpqrstvwxyz])a\b", r"\1", res)
    return re.sub(r"\s+", " ", res).strip()


def _clean_app_query(raw_query: str) -> str:
    txt = unicodedata.normalize("NFKC", raw_query or "").strip()
    txt = re.sub(r"\s+", " ", txt)
    txt = re.sub(r"^(?:the|my|app)\s+|\s+(?:app|application)$", "", txt, flags=re.IGNORECASE).strip()
    # Translate native script hints if non-ASCII transliteration exists in language.py
    if any(ord(ch) > 127 for ch in txt):
        norm = normalize_command(txt).normalized_text.strip()
        norm_clean = re.sub(r"^(?:open|launch|start|close|the|my)\s+|\s+(?:app|application)$", "", norm, flags=re.IGNORECASE).strip()
        if norm_clean and norm_clean.lower() != txt.lower() and not any(ord(ch) > 127 for ch in norm_clean):
            return norm_clean
        translit = _transliterate_indic_to_latin(norm_clean or txt)
        if translit:
            return translit
    return txt


class DynamicAppResolver:
    """Confidence-based resolver backed by live per-device AppInventoryService."""

    def __init__(self, inventory_service: AppInventoryService, alias_store: UserAliasStore | None = None):
        self.inventory = inventory_service
        self.aliases = alias_store or UserAliasStore()

    def resolve(
        self,
        raw_query: str,
        serial: str,
        require_launchable: bool = True,
        allow_refresh: bool = True,
    ) -> AppResolution:
        cleaned = _clean_app_query(raw_query)
        low_query = cleaned.lower()
        raw_low = unicodedata.normalize("NFKC", raw_query or "").strip().lower()
        if not cleaned:
            return AppResolution(
                status="not_found",
                query=raw_query,
                normalized_query="",
                message="Application name cannot be empty.",
            )

        was_fresh = self.inventory.is_fresh(serial)
        inv = self.inventory.get_inventory(serial, force_refresh=False)
        refreshed_now = not was_fresh
        if inv.error and inv.total_packages == 0:
            return AppResolution(
                status="error",
                query=raw_query,
                normalized_query=cleaned,
                message=f"Could not read installed apps from {serial}: {inv.error}",
                diagnostics=inv.summary_dict(),
            )

        res = self._match_in_inventory(raw_query, cleaned, low_query, raw_low, inv, require_launchable, refreshed_now)
        if res.status == "not_found" and allow_refresh and not refreshed_now:
            # Refresh inventory once on unknown app (handles newly installed apps cleanly)
            inv = self.inventory.get_inventory(serial, force_refresh=True)
            res = self._match_in_inventory(raw_query, cleaned, low_query, raw_low, inv, require_launchable, True)

        return res

    def _match_in_inventory(
        self,
        raw_query: str,
        cleaned: str,
        low_query: str,
        raw_low: str,
        inv: DeviceInventory,
        require_launchable: bool,
        refreshed_now: bool,
    ) -> AppResolution:
        user_aliases = self.aliases.list_aliases()
        scored: list[tuple[float, str, AppRecord]] = []

        # 1. Exact user-defined alias lookup (takes highest priority if package exists)
        ua_pkg = user_aliases.get(low_query) or user_aliases.get(raw_low)
        if ua_pkg and ua_pkg in inv.packages:
            scored.append((0.99, "user_alias", inv.packages[ua_pkg]))

        # 2. Score all packages in device inventory
        q_tokens = set(re.findall(r"[a-z0-9]+", low_query))
        for rec in inv.packages.values():
            pkg_low = rec.package_name.lower()
            lbl_low = unicodedata.normalize("NFKC", rec.display_name).strip().lower()

            if low_query == pkg_low or raw_low == pkg_low:
                scored.append((1.0, "package_id", rec))
                continue

            if low_query == lbl_low or raw_low == lbl_low:
                scored.append((0.98, "exact_label", rec))
                continue

            matched_explicit_alias = any(
                low_query == unicodedata.normalize("NFKC", al).strip().lower()
                or raw_low == unicodedata.normalize("NFKC", al).strip().lower()
                for al in rec.aliases
            )
            if matched_explicit_alias:
                # Only explicit multi-char/full aliases score 0.91; exact_label (0.98) wins decisively
                scored.append((0.91, "alias", rec))
                continue

            # Prefix / whole-token subset match on display name or aliases
            lbl_tokens = set(re.findall(r"[a-z0-9]+", lbl_low))
            if q_tokens and lbl_tokens and q_tokens <= lbl_tokens:
                ratio = len(q_tokens) / max(1, len(lbl_tokens))
                scored.append((0.84 + 0.08 * ratio, "token_match", rec))
                continue

            # Safe fuzzy & phonetic matching (handles Indic transliteration e.g. kanva->Canva, noshan->Notion)
            def _phonetic_norm(s: str) -> str:
                s = s.lower()
                s = s.replace("v", "w").replace("ph", "f").replace("sh", "s").replace("z", "s")
                return re.sub(r"[aeiou]", "", s)

            q_phon = _phonetic_norm(low_query)
            best_sim = difflib.SequenceMatcher(None, low_query, lbl_low).ratio()
            lbl_phon = _phonetic_norm(lbl_low)
            if len(q_phon) >= 3 and lbl_phon:
                best_sim = max(best_sim, difflib.SequenceMatcher(None, q_phon, lbl_phon).ratio() * 0.96)
            for al in rec.aliases:
                sim = difflib.SequenceMatcher(None, low_query, al.lower()).ratio()
                al_phon = _phonetic_norm(al)
                if len(q_phon) >= 3 and al_phon:
                    sim = max(sim, difflib.SequenceMatcher(None, q_phon, al_phon).ratio() * 0.96)
                if sim > best_sim:
                    best_sim = sim
            if best_sim >= 0.78:
                scored.append((round(best_sim * 0.90, 3), "fuzzy", rec))

        if not scored:
            return AppResolution(
                status="not_found",
                query=raw_query,
                normalized_query=cleaned,
                inventory_refreshed=refreshed_now,
                message=(
                    f"No application matching '{cleaned}' was found in the {inv.total_packages} "
                    f"installed packages ({inv.launchable_count} launchable) on device {inv.device_serial}."
                ),
                diagnostics=inv.summary_dict(),
            )

        # Prefer launchable & enabled records when scoring candidates, while keeping non-launchable
        # or disabled exact matches visible so accurate error reasons are reported.
        def _sort_key(item: tuple[float, str, AppRecord]):
            sc, _, r = item
            return (
                sc + (0.04 if (r.launchable and r.enabled) else 0.0),
                1 if r.launchable else 0,
                1 if r.enabled else 0,
            )

        scored.sort(key=_sort_key, reverse=True)
        # Deduplicate per package keeping highest score
        unique: list[tuple[float, str, AppRecord]] = []
        seen_pkgs: set[str] = set()
        for sc, mtype, rec in scored:
            if rec.package_name not in seen_pkgs:
                seen_pkgs.add(rec.package_name)
                unique.append((sc, mtype, rec))

        top_score, top_mtype, top_rec = unique[0]

        # Detect genuine ambiguity: exact_label ties (<= 0.015) or non-exact close ties (<= 0.04)
        tie_window = 0.015 if top_mtype == "exact_label" else 0.045
        launchable_close = [
            (sc, mtype, rec)
            for sc, mtype, rec in unique
            if rec.launchable and (top_score - sc) <= tie_window and sc >= 0.80
        ]
        # Exception: exact package_id match or user_alias is unambiguous
        if len(launchable_close) > 1 and top_mtype not in {"package_id", "user_alias"}:
            cands = [
                {
                    "package_name": r.package_name,
                    "display_name": r.display_name,
                    "launcher_activity": r.launcher_activity,
                    "confidence": round(sc, 3),
                }
                for sc, _, r in launchable_close[:5]
            ]
            names_list = ", ".join(f"{c['display_name']} ({c['package_name']})" for c in cands)
            return AppResolution(
                status="ambiguous",
                query=raw_query,
                normalized_query=cleaned,
                confidence=top_score,
                match_type="ambiguous",
                candidates=cands,
                inventory_refreshed=refreshed_now,
                message=f"Multiple installed applications match '{cleaned}': {names_list}. Which one would you like?",
                diagnostics=inv.summary_dict(),
            )

        # Enforce availability & launchability states with honest failure messages
        if not top_rec.available_to_current_user:
            return AppResolution(
                status="unavailable_to_user",
                query=raw_query,
                normalized_query=cleaned,
                package_name=top_rec.package_name,
                display_name=top_rec.display_name,
                confidence=top_score,
                match_type=top_mtype,
                inventory_refreshed=refreshed_now,
                message=f"{top_rec.display_name} ({top_rec.package_name}) is unavailable to the current Android user (User {inv.active_user_id}).",
                diagnostics=inv.summary_dict(),
            )

        if not top_rec.enabled:
            return AppResolution(
                status="disabled",
                query=raw_query,
                normalized_query=cleaned,
                package_name=top_rec.package_name,
                display_name=top_rec.display_name,
                confidence=top_score,
                match_type=top_mtype,
                inventory_refreshed=refreshed_now,
                message=f"{top_rec.display_name} ({top_rec.package_name}) is installed but disabled on this device.",
                diagnostics=inv.summary_dict(),
            )

        if require_launchable and not top_rec.launchable:
            return AppResolution(
                status="not_launchable",
                query=raw_query,
                normalized_query=cleaned,
                package_name=top_rec.package_name,
                display_name=top_rec.display_name,
                confidence=top_score,
                match_type=top_mtype,
                inventory_refreshed=refreshed_now,
                message=f"{top_rec.display_name} ({top_rec.package_name}) is installed as a background/system component and has no launcher activity.",
                diagnostics=inv.summary_dict(),
            )

        return AppResolution(
            status="resolved",
            query=raw_query,
            normalized_query=cleaned,
            package_name=top_rec.package_name,
            display_name=top_rec.display_name,
            launcher_activity=top_rec.launcher_activity,
            confidence=top_score,
            match_type=top_mtype,
            requires_auth=top_rec.requires_auth_or_lock,
            inventory_refreshed=refreshed_now,
            message=f"Resolved '{cleaned}' to {top_rec.display_name} ({top_rec.package_name}).",
            diagnostics=inv.summary_dict(),
        )

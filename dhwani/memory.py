"""Local user memory (contacts) and pending confirmation state management."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
import threading
import time

from dhwani.config import MEMORY_FILE, PENDING_CONFIRMATION_FILE


class MemoryStore:
    """Thread-safe JSON store for user contacts, profile, addresses, and notes."""

    DEFAULT_DATA = {
        "profile": {},
        "contacts": {},
        "addresses": {},
        "notes": {},
    }

    def __init__(self, filepath: Path = MEMORY_FILE):
        self.filepath = Path(filepath)
        self._lock = threading.Lock()

    def load(self) -> dict:
        with self._lock:
            if not self.filepath.exists():
                data = {k: dict(v) for k, v in self.DEFAULT_DATA.items()}
                self._write_unlocked(data)
                return data
            try:
                with open(self.filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for k, v in self.DEFAULT_DATA.items():
                    if k not in data or not isinstance(data[k], dict):
                        data[k] = dict(v)
                return data
            except Exception:
                return {k: dict(v) for k, v in self.DEFAULT_DATA.items()}

    def _write_unlocked(self, data: dict) -> None:
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def save_contact(self, name: str, phone: str, email: str = "") -> dict:
        clean_name = name.strip().lower()
        data = self.load()
        with self._lock:
            entry = {"phone": phone.strip()}
            if email.strip():
                entry["email"] = email.strip()
            data["contacts"][clean_name] = entry
            self._write_unlocked(data)
            return data

    def delete_contact(self, name: str) -> tuple[bool, dict]:
        clean_name = name.strip().lower()
        data = self.load()
        with self._lock:
            if clean_name in data["contacts"]:
                del data["contacts"][clean_name]
                self._write_unlocked(data)
                return True, data
            return False, data

    def merge_contacts(self, new_contacts: dict[str, dict]) -> tuple[int, dict]:
        data = self.load()
        added = 0
        with self._lock:
            for k, info in new_contacts.items():
                ck = k.strip().lower()
                if ck and ck not in data["contacts"] and info.get("phone"):
                    data["contacts"][ck] = {"phone": info["phone"]}
                    added += 1
            self._write_unlocked(data)
            return added, data

    def resolve_contact(self, query: str) -> tuple[dict | None, float, str | None]:
        """Resolve contact from local memory without blocking on ADB.

        Returns (matched_contact_or_None, confidence_score, disambiguation_candidate_or_None).
        """
        q = query.strip().lower()
        if not q:
            return None, 0.0, None
        contacts = self.load().get("contacts", {})
        if q in contacts:
            info = contacts[q]
            return {"name": q.title(), "phone": info.get("phone", ""), "email": info.get("email", "")}, 1.0, None

        best_key = None
        best_score = 0.0
        for k in contacts:
            ratio = difflib.SequenceMatcher(None, q, k).ratio()
            if len(q) >= 2 and len(k) >= 2 and q[:2] == k[:2]:
                ratio = max(ratio, 0.72)
            if ratio > best_score:
                best_score = ratio
                best_key = k

        if best_key and best_score >= 0.84:
            info = contacts[best_key]
            return {"name": best_key.title(), "phone": info.get("phone", ""), "email": info.get("email", "")}, best_score, None
        if best_key and best_score >= 0.50:
            return None, best_score, best_key.title()
        return None, 0.0, None


class PendingActionStore:
    """Manages pending high-impact or disambiguated actions awaiting user confirmation."""

    def __init__(self, filepath: Path = PENDING_CONFIRMATION_FILE, ttl_sec: float = 180.0):
        self.filepath = Path(filepath)
        self.ttl_sec = ttl_sec
        self._lock = threading.Lock()

    def get(self) -> dict | None:
        with self._lock:
            if not self.filepath.exists():
                return None
            try:
                with open(self.filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if time.time() - float(data.get("timestamp", 0)) > self.ttl_sec:
                    self.filepath.unlink(missing_ok=True)
                    return None
                return data
            except Exception:
                return None

    def set(self, payload: dict) -> dict:
        with self._lock:
            data = dict(payload)
            data["timestamp"] = time.time()
            self.filepath.parent.mkdir(parents=True, exist_ok=True)
            with open(self.filepath, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            return data

    def clear(self) -> None:
        with self._lock:
            try:
                self.filepath.unlink(missing_ok=True)
            except OSError:
                pass

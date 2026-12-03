"""Local user memory (contacts) and pending confirmation state management."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
import re
import threading
import time

from dhwani.config import MEMORY_FILE, PENDING_CONFIRMATION_FILE


_INDIC_CHAR_TO_LATIN = {
    # Telugu vowels & consonants (phonetic approximation for contact matching)
    "అ": "a", "ఆ": "aa", "ఇ": "i", "ఈ": "ee", "ఉ": "u", "ఊ": "oo", "ఎ": "e", "ఏ": "e", "ఐ": "ai", "ఒ": "o", "ఓ": "o", "ఔ": "au",
    "ా": "a", "ి": "i", "ీ": "ee", "ు": "u", "ూ": "oo", "ె": "e", "ే": "e", "ై": "ai", "ొ": "o", "ో": "o", "ౌ": "au", "్": "", "ం": "m", "ః": "h",
    "క": "k", "ఖ": "kh", "గ": "g", "ఘ": "gh", "చ": "ch", "ఛ": "ch", "జ": "j", "ఝ": "jh",
    "ట": "t", "ఠ": "th", "డ": "d", "ఢ": "dh", "ణ": "n", "త": "t", "థ": "th", "ద": "d", "ధ": "dh", "న": "n",
    "ప": "p", "ఫ": "ph", "బ": "b", "భ": "bh", "మ": "m", "య": "y", "ర": "r", "ల": "l", "ళ": "l", "వ": "v",
    "శ": "sh", "ష": "sh", "స": "s", "హ": "h", "క్ష": "ksh",
    # Devanagari / Hindi vowels & consonants
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "च": "ch", "छ": "ch", "ज": "j", "झ": "jh",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ं": "n",
}
_HALANT_CHARS = {"్", "्"}
_VOWEL_SIGNS = set("ాిీుూెేైొోౌ్ంః")


def _indic_to_latin(text: str) -> str:
    """Convert Telugu/Devanagari names into rough phonetic Latin for contact resolution."""
    if not text or not any("\u0900" <= ch <= "\u0D7F" for ch in text):
        return text.lower()
    out: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        mapped = _INDIC_CHAR_TO_LATIN.get(ch)
        if mapped is None:
            out.append(ch.lower())
            continue
        out.append(mapped)
        # Inherent 'a' after a consonant unless followed by vowel sign, halant, end-of-word, or space
        is_tel_cons = "\u0C15" <= ch <= "\u0C39"
        is_dev_cons = "\u0915" <= ch <= "\u0939"
        if is_tel_cons or is_dev_cons:
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt and nxt not in _VOWEL_SIGNS and nxt not in _HALANT_CHARS and not nxt.isspace():
                out.append("a")
    return "".join(out).strip()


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

    def find_matching_contacts(self, query: str, limit: int = 5) -> list[dict]:
        """Return ranked contact candidates (handles exact, partial surname, and Indic phonetics)."""
        q = (query or "").strip().lower()
        if not q:
            return []
        contacts = self.load().get("contacts", {})
        if not contacts:
            return []

        q_variants = [q]
        q_lat = _indic_to_latin(q)
        if q_lat and q_lat != q:
            q_variants.append(q_lat)
        # Bilingual kinship equivalents for common Telugu/Hindi family references
        _kinship_map = {
            "mother": ["amma", "mom", "ma", "అమ్మ"],
            "mom": ["amma", "mother", "అమ్మ"],
            "father": ["nanna", "dad", "papa", "నాన్న"],
            "dad": ["nanna", "father", "papa", "నాన్న"],
            "amma": ["mother", "mom", "అమ్మ"],
            "nanna": ["father", "dad", "నాన్న"],
        }
        for tok in q_variants[:]:
            for syn in _kinship_map.get(tok, []):
                if syn not in q_variants:
                    q_variants.append(syn)

        scored: list[tuple[float, dict]] = []
        for k, info in contacts.items():
            best = 0.0
            k_tokens = [t for t in re.split(r"[\s._-]+", k) if t]
            for qv in q_variants:
                if qv == k:
                    best = max(best, 1.0)
                elif qv in k_tokens:
                    best = max(best, 0.90)
                elif any(t.startswith(qv) for t in k_tokens if len(qv) >= 2):
                    best = max(best, 0.86)
                elif len(qv) >= 3 and qv in k:
                    best = max(best, 0.82)
                else:
                    r = difflib.SequenceMatcher(None, qv, k).ratio()
                    for t in k_tokens:
                        r = max(r, difflib.SequenceMatcher(None, qv, t).ratio())
                    if r >= 0.62:
                        best = max(best, r)
            if best >= 0.62:
                scored.append((best, {"name": k.title(), "phone": info.get("phone", ""), "email": info.get("email", ""), "score": round(best, 3)}))

        scored.sort(key=lambda item: (-item[0], item[1]["name"]))
        return [item[1] for item in scored[:limit]]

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

        q_variants = [q]
        q_lat = _indic_to_latin(q)
        if q_lat and q_lat != q:
            q_variants.append(q_lat)
        for qv in q_variants:
            if qv in contacts:
                info = contacts[qv]
                return {"name": qv.title(), "phone": info.get("phone", ""), "email": info.get("email", "")}, 0.98, None

        best_key = None
        best_score = 0.0
        for k in contacts:
            for qv in q_variants:
                ratio = difflib.SequenceMatcher(None, qv, k).ratio()
                if len(qv) >= 2 and len(k) >= 2 and qv[:2] == k[:2]:
                    ratio = max(ratio, 0.72)
                if ratio > best_score:
                    best_score = ratio
                    best_key = k

        if best_key and best_score >= 0.80:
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

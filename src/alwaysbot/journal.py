"""Persistent audit log: invitations, spending, and sends.

The file keeps who did what, and when. It never stores a secret, a token,
a password, the vault, or the full text of a message.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from alwaysbot.datalock import hold

KINDS = ("invite", "spend", "send", "erase")
MAX_ENTRIES = 400

# Keys that must never be written, whatever the caller passed.
_DROP_PARTS = ("password", "passwd", "secret", "token", "api_key", "vault", "cookie")
_DROP_EXACT = {
    "text", "content", "value", "body", "message", "prompt", "key",
    "invite", "session", "authorization",
}

# Long credentials and well-known key prefixes. Ordinary names stay.
_SECRET_RE = re.compile(
    r"(?:sk-|sk_|ghp_|github_pat_|xox[baprs]-|ya29\.|AKIA)[A-Za-z0-9_\-]{6,}"
    r"|(?<![A-Za-z0-9_/])[A-Za-z0-9_\-]{40,}(?![A-Za-z0-9_\-])"
)
# "mot de passe hunter2" or "password=secret" must not keep the value.
_PASSWORD_RE = re.compile(r"(?i)\b(?:mot de passe|password|passwd)\b\s*[:=]?\s*\S+")

_INT_FIELDS = {
    "tokens", "prompt_tokens", "completion_tokens", "calls", "chars",
    "limit", "month_tokens", "percent",
    "chats", "messages", "memory", "files", "photos", "access",
    "removed", "accounting", "years", "retain_until", "mentions",
}
_STR_FIELDS = {
    "action", "actor", "actor_name", "summary", "project_id", "project",
    "who", "who_id", "role", "role_before", "role_after", "bot_id", "bot",
    "model", "level", "chat_id", "title", "connector", "how",
}


def _zone():
    try:
        return ZoneInfo("Europe/Brussels")
    except Exception:
        return None


def when_label(ts: float) -> str:
    """Date and time in Brussels, the clock the rest of AlwaysBot uses."""
    zone = _zone()
    moment = datetime.fromtimestamp(ts, zone) if zone is not None else datetime.fromtimestamp(ts)
    return moment.strftime("%d/%m/%Y %H:%M")


def _drop_key(key: str) -> bool:
    folded = str(key or "").lower().replace("-", "_")
    if not folded or folded in _DROP_EXACT:
        return True
    return any(part in folded for part in _DROP_PARTS)


def mask_text(text: str, limit: int = 180) -> str:
    """One short line, with credential-shaped pieces removed."""
    clean = " ".join(str(text or "").split())
    clean = _SECRET_RE.sub("…", clean)
    clean = _PASSWORD_RE.sub("…", clean)
    clean = " ".join(clean.split())
    if len(clean) > limit:
        clean = clean[: limit - 1].rstrip() + "…"
    return clean


def _int_field(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > 10**12:
        return None
    return value


def _cost_field(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number <= 0 or number >= 1_000_000_000:
        return None
    return round(number, 6)


def sanitize(entry: dict) -> dict:
    """The only fields the journal keeps, already masked."""
    if not isinstance(entry, dict):
        raise ValueError("Entrée de journal invalide.")
    kind = str(entry.get("kind") or "")
    if kind not in KINDS:
        raise ValueError("Type de journal inconnu.")
    out = {"kind": kind}
    for key in _STR_FIELDS:
        if key not in entry or _drop_key(key):
            continue
        value = entry.get(key)
        if not isinstance(value, str):
            continue
        if key == "summary" and kind == "erase":
            limit = 500
        elif key == "summary":
            limit = 180
        else:
            limit = 80
        text = mask_text(value, limit)
        if text:
            out[key] = text
    for key in _INT_FIELDS:
        if key not in entry:
            continue
        number = _int_field(entry.get(key))
        if number is not None:
            out[key] = number
    if "estimated" in entry:
        out["estimated"] = bool(entry.get("estimated"))
    if entry.get("retained"):
        out["retained"] = True
    cost = _cost_field(entry.get("cost"))
    if cost is not None:
        out["cost"] = cost
    summary = out.get("summary") or ""
    if not summary:
        out["summary"] = {
            "invite": "Invitation",
            "spend": "Dépense",
            "send": "Envoi",
            "erase": "Effacement",
        }[kind]
    return out


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        if not self.path.exists():
            self._write({"seq": 0, "entries": []})

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        entries = data.get("entries")
        if not isinstance(entries, list):
            entries = []
        try:
            seq = int(data.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        return {"seq": max(0, seq), "entries": [item for item in entries if isinstance(item, dict)]}

    def _write(self, data: dict) -> None:
        with hold(self.path):
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def add(self, entry: dict, now: float | None = None) -> dict:
        """Append one event. Returns the stored entry, without any secret field."""
        clean = sanitize(entry)
        moment = time.time() if now is None else float(now)
        with self.lock:
            data = self._read()
            data["seq"] = int(data.get("seq") or 0) + 1
            clean["id"] = "j" + str(data["seq"])
            clean["at"] = int(moment)
            data["entries"].append(clean)
            data["entries"] = self._trim(data["entries"], moment)
            self._write(data)
        return self._public(clean)

    def replace_entries(self, entries: list[dict], now: float | None = None) -> None:
        """Replace the log with these entries, keeping ids and accounting retention."""
        moment = time.time() if now is None else float(now)
        cleaned = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            try:
                body = sanitize(item)
            except ValueError:
                continue
            body["id"] = str(item.get("id") or "")
            try:
                body["at"] = int(item.get("at") or 0)
            except (TypeError, ValueError):
                body["at"] = 0
            if item.get("retained"):
                until = _int_field(item.get("retain_until"))
                if until:
                    body["retained"] = True
                    body["retain_until"] = until
            cleaned.append(body)
        with self.lock:
            data = self._read()
            data["entries"] = self._trim(cleaned, moment)
            self._write(data)

    def _trim(self, entries: list[dict], now: float) -> list[dict]:
        """Drop expired accounting, then cap ordinary lines. Retained lines stay until their date."""
        kept = []
        for item in entries:
            if item.get("retained"):
                try:
                    until = int(item.get("retain_until") or 0)
                except (TypeError, ValueError):
                    until = 0
                if until and until <= int(now):
                    continue
            kept.append(item)
        ordinary = [item for item in kept if not item.get("retained")]
        if len(ordinary) > MAX_ENTRIES:
            drop = {id(item) for item in ordinary[:-MAX_ENTRIES]}
            kept = [item for item in kept if id(item) not in drop]
        return kept

    def entries(self, kind: str = "", project_id: str = "") -> list[dict]:
        """Newest first. kind and project_id narrow the list when set."""
        with self.lock:
            data = self._read()
            trimmed = self._trim(data["entries"], time.time())
            if len(trimmed) != len(data["entries"]):
                data["entries"] = trimmed
                self._write(data)
        found = []
        for item in data["entries"]:
            if kind and item.get("kind") != kind:
                continue
            if project_id and item.get("project_id") != project_id:
                continue
            found.append(self._public(item))
        found.sort(key=lambda item: (int(item.get("at") or 0), str(item.get("id") or "")), reverse=True)
        return found

    @staticmethod
    def _public(item: dict) -> dict:
        out = sanitize(item)
        out["id"] = str(item.get("id") or "")
        try:
            out["at"] = int(item.get("at") or 0)
        except (TypeError, ValueError):
            out["at"] = 0
        out["when"] = when_label(out["at"]) if out["at"] else ""
        return out

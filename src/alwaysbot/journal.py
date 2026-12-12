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

KINDS = ("invite", "spend", "send")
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
        limit = 180 if key == "summary" else 80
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
    cost = _cost_field(entry.get("cost"))
    if cost is not None:
        out["cost"] = cost
    summary = out.get("summary") or ""
    if not summary:
        out["summary"] = {"invite": "Invitation", "spend": "Dépense", "send": "Envoi"}[kind]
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
            if len(data["entries"]) > MAX_ENTRIES:
                data["entries"] = data["entries"][-MAX_ENTRIES:]
            self._write(data)
        return self._public(clean)

    def entries(self, kind: str = "", project_id: str = "") -> list[dict]:
        """Newest first. kind and project_id narrow the list when set."""
        data = self._read()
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

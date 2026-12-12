"""What to do with a message when there is no network.

ask: keep it, and ask before sending once the connection is back.
local: answer on this device, and do not send it later.
improve: answer on this device now, then run the online model later and
         notify only if that answer changes something.

Each message kept here belongs to one discussion (its "thread") and to the
person who wrote it, so it is shown, sent or dropped in that discussion only.
"""

from __future__ import annotations

import json
from pathlib import Path

from alwaysbot.datalock import GatedLock, hold

MODES = ("ask", "local", "improve")

LABELS = {
    "ask": "Demander avant d'envoyer",
    "local": "Répondre seulement ici",
    "improve": "Répondre ici, puis améliorer au retour",
}


class Offline:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = GatedLock(self.path.parent)
        if not self.path.exists():
            self._write({"mode": "improve", "online": True, "items": [], "notices": [], "seq": 0})

    def _read(self) -> dict:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("items", [])
        data.setdefault("notices", [])
        data.setdefault("seq", 0)
        data.setdefault("mode", "improve")
        data.setdefault("online", True)
        return data

    def _write(self, data: dict) -> None:
        with hold(self.path):
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    @staticmethod
    def _mode_of(data: dict, actor: str) -> str:
        modes = data.get("modes") or {}
        mode = modes.get(actor) if actor else None
        if mode not in MODES:
            mode = data.get("mode")
        return mode if mode in MODES else "improve"

    def mode_for(self, actor: str = "") -> str:
        with self.lock:
            return self._mode_of(self._read(), actor)

    def state(self, actor: str = "", visible=None) -> dict:
        """The offline state. With `visible`, only items and notices of discussions it accepts are counted."""
        with self.lock:
            data = self._read()
        items = [item for item in data["items"] if visible is None or visible(item)]
        notices = [notice for notice in data["notices"] if visible is None or visible(notice)]
        waiting = [item for item in items if item["status"] == "waiting"]
        improve = [item for item in items if item["status"] in ("local", "improving")]
        mode = self._mode_of(data, actor)
        return {
            "mode": mode,
            "online": data["online"],
            "label": LABELS[mode],
            "waiting": len(waiting),
            "to_improve": len(improve),
            "notices": notices,
            "items": [
                {
                    "id": item["id"],
                    "chat_id": str(item.get("thread") or ""),
                    "text": item.get("text", ""),
                    "status": item["status"],
                }
                for item in items
                if item["status"] in ("waiting", "sending", "local", "improving")
            ],
        }

    def set_mode(self, mode: str, actor: str = "") -> dict:
        if mode not in MODES:
            raise ValueError("unknown mode")
        with self.lock:
            data = self._read()
            if actor:
                data.setdefault("modes", {})[actor] = mode
            else:
                data["mode"] = mode
            self._write(data)
        return self.state(actor)

    def set_online(self, online: bool) -> dict:
        with self.lock:
            data = self._read()
            data["online"] = bool(online)
            self._write(data)
        return self.state()

    def enqueue(self, text: str, thread: str, local_reply: str = "", actor: str = "", mode: str = "") -> dict:
        with self.lock:
            data = self._read()
            mode = mode if mode in MODES else self._mode_of(data, actor)
            data["seq"] += 1
            status = "waiting" if mode == "ask" else "local" if mode == "improve" else "done"
            item = {
                "id": "q" + str(data["seq"]),
                "text": text,
                "thread": thread,
                "local_reply": local_reply,
                "status": status,
                "mode": mode,
            }
            if actor:
                item["actor"] = actor
            data["items"].append(item)
            self._write(data)
            return item

    def take_waiting(self) -> list[dict]:
        data = self._read()
        waiting = [item for item in data["items"] if item["status"] == "waiting"]
        for item in data["items"]:
            if item["status"] == "waiting":
                item["status"] = "sent"
        self._write(data)
        return waiting

    def claim_waiting(self, allowed) -> list[dict]:
        """Take the waiting messages whose discussion `allowed` accepts, marked as being sent."""
        with self.lock:
            data = self._read()
            taken = []
            for item in data["items"]:
                if item["status"] == "waiting" and allowed(item):
                    item["status"] = "sending"
                    taken.append(dict(item))
            if taken:
                self._write(data)
            return taken

    def mark_sent(self, ids: list[str]) -> None:
        with self.lock:
            data = self._read()
            for item in data["items"]:
                if item["id"] in ids and item["status"] == "sending":
                    item["status"] = "sent"
            self._write(data)

    def drop_waiting(self, allowed) -> list[dict]:
        """Remove the waiting messages whose discussion `allowed` accepts ("Ne pas envoyer")."""
        with self.lock:
            data = self._read()
            dropped = [dict(item) for item in data["items"] if item["status"] == "waiting" and allowed(item)]
            if dropped:
                ids = {item["id"] for item in dropped}
                data["items"] = [item for item in data["items"] if item["id"] not in ids]
                self._write(data)
            return dropped

    def take_to_improve(self) -> list[dict]:
        with self.lock:
            data = self._read()
            due = [dict(item) for item in data["items"] if item["status"] == "local"]
            for item in data["items"]:
                if item["status"] == "local":
                    item["status"] = "improving"
            self._write(data)
            return due

    def release(self, item_id: str) -> None:
        with self.lock:
            data = self._read()
            item = next((entry for entry in data["items"] if entry["id"] == item_id), None)
            if item and item["status"] == "improving":
                item["status"] = "local"
                self._write(data)

    def finish_improvement(self, item_id: str, cloud_reply: str) -> dict | None:
        with self.lock:
            data = self._read()
            item = next((entry for entry in data["items"] if entry["id"] == item_id), None)
            if item is None:
                raise ValueError("missing item")
            item["status"] = "done"
            notice = None
            if cloud_reply.strip() and cloud_reply.strip() != item["local_reply"].strip():
                data["seq"] += 1
                notice = {
                    "id": "n" + str(data["seq"]),
                    "title": "Réponse améliorée",
                    "before": item["local_reply"],
                    "after": cloud_reply,
                    "thread": str(item.get("thread") or ""),
                    "item": item_id,
                }
                data["notices"].append(notice)
            self._write(data)
            return notice

    def dismiss(self, notice_id: str, allowed=None) -> None:
        with self.lock:
            data = self._read()
            data["notices"] = [
                notice for notice in data["notices"]
                if not (notice["id"] == notice_id and (allowed is None or allowed(notice)))
            ]
            self._write(data)

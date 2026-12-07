"""What to do with a message when there is no network.

ask: keep it, and ask before sending once the connection is back.
local: answer on this device, and do not send it later.
improve: answer on this device now, then run the online model later and
         notify only if that answer changes something.
"""

from __future__ import annotations

import json
from pathlib import Path

MODES = ("ask", "local", "improve")

LABELS = {
    "ask": "Demander avant d'envoyer",
    "local": "Répondre sur cet appareil",
    "improve": "Répondre ici, améliorer au retour",
}


class Offline:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"mode": "improve", "online": True, "items": [], "notices": [], "seq": 0})

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def state(self) -> dict:
        data = self._read()
        waiting = [item for item in data["items"] if item["status"] == "waiting"]
        improve = [item for item in data["items"] if item["status"] == "local"]
        return {
            "mode": data["mode"],
            "online": data["online"],
            "label": LABELS[data["mode"]],
            "waiting": len(waiting),
            "to_improve": len(improve),
            "notices": data["notices"],
        }

    def set_mode(self, mode: str) -> dict:
        if mode not in MODES:
            raise ValueError("unknown mode")
        data = self._read()
        data["mode"] = mode
        self._write(data)
        return self.state()

    def set_online(self, online: bool) -> dict:
        data = self._read()
        data["online"] = bool(online)
        self._write(data)
        return self.state()

    def enqueue(self, text: str, thread: str, local_reply: str = "") -> dict:
        data = self._read()
        data["seq"] += 1
        status = "waiting" if data["mode"] == "ask" else "local" if data["mode"] == "improve" else "done"
        item = {
            "id": "q" + str(data["seq"]),
            "text": text,
            "thread": thread,
            "local_reply": local_reply,
            "status": status,
        }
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

    def take_to_improve(self) -> list[dict]:
        data = self._read()
        due = [dict(item) for item in data["items"] if item["status"] == "local"]
        for item in data["items"]:
            if item["status"] == "local":
                item["status"] = "improving"
        self._write(data)
        return due

    def release(self, item_id: str) -> None:
        data = self._read()
        item = next((entry for entry in data["items"] if entry["id"] == item_id), None)
        if item and item["status"] == "improving":
            item["status"] = "local"
            self._write(data)

    def finish_improvement(self, item_id: str, cloud_reply: str) -> dict | None:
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
            }
            data["notices"].append(notice)
        self._write(data)
        return notice

    def dismiss(self, notice_id: str) -> None:
        data = self._read()
        data["notices"] = [notice for notice in data["notices"] if notice["id"] != notice_id]
        self._write(data)

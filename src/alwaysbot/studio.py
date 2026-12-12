"""Bots, projects, and the chats inside them."""

from __future__ import annotations

import json
import time
from pathlib import Path

COLORS = ["#7c5cff", "#3dd68c", "#5aa7ff", "#f5c542", "#ff8a3d", "#f25c8a", "#e85d4c", "#d0d0d0"]

SEED = [
    ("Manager Chismile", "Cabinet", "#7c5cff"),
    ("Perso", "Personnel", "#3dd68c"),
    ("Expat", "Démarches", "#5aa7ff"),
    ("Trading", "Marchés", "#f5c542"),
    ("Hacker", "Code", "#ff8a3d"),
]


class Studio:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"seq": 0, "bots": [], "projects": [], "chats": []})
            for name, role, color in SEED:
                self.add_bot(name, role, color)

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _next(self, data: dict, prefix: str) -> str:
        data["seq"] += 1
        return prefix + str(data["seq"])

    def add_bot(self, name: str, role: str = "", color: str = "") -> dict:
        data = self._read()
        bot = {
            "id": self._next(data, "b"),
            "name": name.strip(),
            "role": role.strip(),
            "color": color if color in COLORS else COLORS[len(data["bots"]) % len(COLORS)],
            "pinned": False,
        }
        data["bots"].append(bot)
        self._write(data)
        return bot

    def pin_bot(self, bot_id: str, pinned: bool) -> None:
        data = self._read()
        for bot in data["bots"]:
            if bot["id"] == bot_id:
                bot["pinned"] = pinned
        self._write(data)

    def add_project(self, name: str) -> dict:
        data = self._read()
        project = {"id": self._next(data, "p"), "name": name.strip()}
        data["projects"].append(project)
        self._write(data)
        return project

    def open_chat(self, bot_id: str, project_id: str = "") -> dict:
        data = self._read()
        chat = {
            "id": self._next(data, "c"),
            "bot_id": bot_id,
            "project_id": project_id,
            "title": "",
            "updated_at": int(time.time()),
            "unread": False,
            "messages": [],
        }
        data["chats"].append(chat)
        self._write(data)
        return chat

    def chat(self, chat_id: str) -> dict | None:
        for chat in self._read()["chats"]:
            if chat["id"] == chat_id:
                return chat
        return None

    def add_message(self, chat_id: str, role: str, text: str) -> None:
        data = self._read()
        for chat in data["chats"]:
            if chat["id"] != chat_id:
                continue
            chat["messages"].append({"role": role, "text": text})
            chat["updated_at"] = int(time.time())
            if not chat["title"] and role == "user":
                chat["title"] = text[:48]
            chat["unread"] = role == "assistant"
        self._write(data)

    def mark_read(self, chat_id: str) -> None:
        data = self._read()
        for chat in data["chats"]:
            if chat["id"] == chat_id:
                chat["unread"] = False
        self._write(data)

    def view(self) -> dict:
        data = self._read()
        bots = sorted(data["bots"], key=lambda bot: (not bot["pinned"], bot["name"].lower()))
        chats = sorted(data["chats"], key=lambda chat: chat["updated_at"], reverse=True)
        light = [{key: chat[key] for key in ("id", "bot_id", "project_id", "title", "updated_at", "unread")} for chat in chats]
        return {"bots": bots, "projects": data["projects"], "chats": light, "colors": COLORS}

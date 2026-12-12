"""Bots, projects, and the chats inside them."""

from __future__ import annotations

import json
import time
from pathlib import Path

COLORS = ["#7c5cff", "#3dd68c", "#5aa7ff", "#f5c542", "#ff8a3d", "#f25c8a", "#e85d4c", "#d0d0d0"]
ICONS = ["🦷", "💼", "🏠", "✈️", "📈", "⌨️", "🤖", "📦", "🔧", "📚"]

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
        self.ensure_bot("Grokcraft", "Améliore AlwaysBot, une ligne du cahier à la fois, après une sauvegarde.", "#d0d0d0", "🛠")

    def _read(self) -> dict:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("notices", [])
        for index, bot in enumerate(data["bots"]):
            bot.setdefault("icon", ICONS[index % len(ICONS)])
            bot.setdefault("pinned", False)
            bot.setdefault("order", index)
            bot.setdefault("memory", [])
            bot.setdefault("home", "agents/" + bot["id"])
        for index, project in enumerate(data["projects"]):
            project.setdefault("icon", "▣")
            project.setdefault("pinned", False)
            project.setdefault("order", index)
        for chat in data["chats"]:
            chat.setdefault("unread", False)
            chat.setdefault("pinned", False)
        return data

    def _write(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _next(self, data: dict, prefix: str) -> str:
        data["seq"] += 1
        return prefix + str(data["seq"])

    def add_bot(self, name: str, role: str = "", color: str = "", icon: str = "") -> dict:
        data = self._read()
        bot_id = self._next(data, "b")
        bot = {
            "id": bot_id,
            "name": name.strip(),
            "role": role.strip(),
            "color": color if color in COLORS else COLORS[len(data["bots"]) % len(COLORS)],
            "icon": (icon or ICONS[len(data["bots"]) % len(ICONS)])[:4],
            "pinned": False,
            "order": len(data["bots"]),
            "memory": [],
            "home": "agents/" + bot_id,
        }
        data["bots"].append(bot)
        self._write(data)
        self._ensure_home(bot)
        return bot

    def ensure_bot(self, name: str, role: str, color: str, icon: str) -> None:
        data = self._read()
        if any(bot["name"] == name for bot in data["bots"]):
            return
        self.add_bot(name, role, color, icon)

    def _ensure_home(self, bot: dict) -> Path:
        folder = self.path.parent / bot["home"]
        folder.mkdir(parents=True, exist_ok=True)
        note = folder / "environnement.txt"
        if not note.exists():
            note.write_text(
                "Dossier propre à cet agent.\nLe Linux séparé sera branché ici quand l'agent tourne sur Ubuntu.\n",
                encoding="utf-8",
            )
        return folder

    def pin(self, kind: str, item_id: str, pinned: bool) -> None:
        data = self._read()
        for item in data["bots"] if kind == "bot" else data["projects"] if kind == "project" else data["chats"]:
            if item["id"] == item_id:
                item["pinned"] = pinned
        self._write(data)

    def pin_bot(self, bot_id: str, pinned: bool) -> None:
        self.pin("bot", bot_id, pinned)

    def move(self, kind: str, item_id: str, direction: int) -> None:
        data = self._read()
        items = data["bots"] if kind == "bot" else data["projects"]
        ordered = sorted(items, key=lambda item: (not item.get("pinned"), item.get("order", 0)))
        index = next((i for i, item in enumerate(ordered) if item["id"] == item_id), -1)
        other = index + direction
        if index < 0 or other < 0 or other >= len(ordered):
            return
        if bool(ordered[index].get("pinned")) != bool(ordered[other].get("pinned")):
            return
        ordered[index]["order"], ordered[other]["order"] = ordered[other].get("order", 0), ordered[index].get("order", 0)
        self._write(data)

    def remember(self, bot_id: str, text: str) -> list[str]:
        data = self._read()
        memory: list[str] = []
        for bot in data["bots"]:
            if bot["id"] == bot_id and text.strip():
                bot["memory"].append(text.strip())
                memory = bot["memory"]
        self._write(data)
        return memory

    def add_project(self, name: str, icon: str = "▣") -> dict:
        data = self._read()
        project = {"id": self._next(data, "p"), "name": name.strip(), "icon": (icon or "▣")[:4], "pinned": False, "order": len(data["projects"])}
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
            if role == "assistant":
                data.setdefault("notices", []).append({
                    "id": "n" + str(data["seq"]),
                    "title": chat["title"] or "AlwaysBot",
                    "text": text[:140],
                    "chat_id": chat_id,
                    "unread": True,
                })
                data["notices"] = data["notices"][-30:]
        self._write(data)

    def mark_read(self, chat_id: str) -> None:
        data = self._read()
        for chat in data["chats"]:
            if chat["id"] == chat_id:
                chat["unread"] = False
        for notice in data.get("notices", []):
            if notice.get("chat_id") == chat_id:
                notice["unread"] = False
        self._write(data)

    def mark_unread(self, chat_id: str) -> None:
        data = self._read()
        for chat in data["chats"]:
            if chat["id"] == chat_id:
                chat["unread"] = True
        self._write(data)

    def view(self) -> dict:
        data = self._read()
        bots = sorted(data["bots"], key=lambda bot: (not bot.get("pinned"), bot.get("order", 0)))
        projects = sorted(data["projects"], key=lambda project: (not project.get("pinned"), project.get("order", 0)))
        chats = sorted(data["chats"], key=lambda chat: chat["updated_at"], reverse=True)
        light = [{key: chat[key] for key in ("id", "bot_id", "project_id", "title", "updated_at", "unread")} for chat in chats]
        unread = sum(1 for chat in chats if chat.get("unread")) + sum(1 for notice in data["notices"] if notice.get("unread"))
        return {
            "bots": bots,
            "projects": projects,
            "chats": light,
            "colors": COLORS,
            "icons": ICONS,
            "notices": data["notices"],
            "unread": unread,
        }

"""Bots, projects, and the chats inside them."""

from __future__ import annotations

import json
import threading
import time
import unicodedata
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


def _fold(text: str) -> tuple[str, list[int]]:
    """Lowercase without accents, keeping for each folded char the index in the original text."""
    folded: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        for piece in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(piece):
                continue
            for low in piece.lower():
                folded.append(low)
                origin.append(index)
    return "".join(folded), origin


def _flat(text: str) -> str:
    """One line, same length, so positions found in the text still point at the same characters."""
    return "".join(" " if char in "\r\n\t" else char for char in text)


def _snippet(text: str, start: int, end: int, width: int = 44) -> dict:
    text = _flat(text)
    left = max(0, start - width)
    right = min(len(text), end + width)
    while left > 0 and text[left - 1] != " " and start - left < width + 12:
        left -= 1
    while right < len(text) and text[right] != " " and right - end < width + 12:
        right += 1
    return {
        "before": ("… " if left > 0 else "") + text[left:start].lstrip() if left > 0 else text[left:start],
        "match": text[start:end],
        "after": text[end:right].rstrip() + (" …" if right < len(text) else ""),
    }


OWNER = "owner"


def member_key(raw: str) -> str:
    """One identity for a name or an email: trimmed, one line, lowercase."""
    return " ".join(str(raw or "").split()).lower()


class Studio:
    def __init__(self, path: Path, owner_aliases: tuple[str, ...] = ()):
        self.owner_aliases = {member_key(item) for item in owner_aliases if member_key(item)}
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        if not self.path.exists():
            self._write({"seq": 0, "bots": [], "projects": [], "chats": []})
            for name, role, color in SEED:
                self.add_bot(name, role, color)
        self.ensure_bot("Grokcraft", "Améliore AlwaysBot, une ligne du cahier à la fois, après une sauvegarde.", "#d0d0d0", "🛠", key="grokcraft")

    def _read(self) -> dict:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("notices", [])
        for index, bot in enumerate(data["bots"]):
            bot.setdefault("icon", ICONS[index % len(ICONS)])
            bot.setdefault("pinned", False)
            bot.setdefault("order", index)
            bot.setdefault("memory", [])
            bot.setdefault("home", "agents/" + bot["id"])
            bot.setdefault("hidden", False)
            bot.setdefault("instructions", "")
        for index, project in enumerate(data["projects"]):
            project.setdefault("icon", "▣")
            project.setdefault("pinned", False)
            project.setdefault("order", index)
            project.setdefault("memory", [])
            if not project.get("members"):
                project["members"] = [{"id": OWNER, "name": "Propriétaire", "role": "owner", "status": "actif"}]
        for chat in data["chats"]:
            chat.setdefault("unread", False)
            chat.setdefault("pinned", False)
            chat.setdefault("member", OWNER)
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _next(self, data: dict, prefix: str) -> str:
        data["seq"] += 1
        return prefix + str(data["seq"])

    def add_bot(self, name: str, role: str = "", color: str = "", icon: str = "") -> dict:
        with self.lock:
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

    def ensure_bot(self, name: str, role: str, color: str, icon: str, key: str = "") -> None:
        with self.lock:
            data = self._read()
            if key and key in data.get("ensured", []):
                return
            if any(bot["name"] == name or (key and bot.get("ensured") == key) for bot in data["bots"]):
                if key:
                    for bot in data["bots"]:
                        if bot["name"] == name or bot.get("ensured") == key:
                            bot["ensured"] = key
                    data.setdefault("ensured", []).append(key)
                    self._write(data)
                return
            bot = self.add_bot(name, role, color, icon)
            if key:
                data = self._read()
                for item in data["bots"]:
                    if item["id"] == bot["id"]:
                        item["ensured"] = key
                data.setdefault("ensured", []).append(key)
                self._write(data)

    def rename(self, kind: str, item_id: str, name: str) -> dict:
        with self.lock:
            """Rename a bot, a project or a discussion. The id, folder, memory and messages stay the same."""
            clean = " ".join(str(name or "").split())
            if kind not in ("bot", "project", "chat"):
                raise ValueError("On ne peut renommer qu'un bot, un projet ou une discussion.")
            if not clean:
                raise ValueError("Le nom ne peut pas être vide.")
            if len(clean) > 80:
                raise ValueError("Le nom est trop long : 80 caractères au plus.")
            data = self._read()
            items = data["bots"] if kind == "bot" else data["projects"] if kind == "project" else data["chats"]
            for item in items:
                if item["id"] == item_id:
                    item["title" if kind == "chat" else "name"] = clean
                    self._write(data)
                    return item
            raise LookupError("Cet élément n'existe plus.")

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

    def set_instructions(self, bot_id: str, text: str) -> dict:
        with self.lock:
            """Save the instructions of one bot. They are sent to the model on every message of that bot."""
            clean = str(text or "").replace("\r\n", "\n").strip()
            if len(clean) > 8000:
                raise ValueError("Les instructions sont trop longues : 8000 caractères au plus.")
            data = self._read()
            for bot in data["bots"]:
                if bot["id"] == bot_id:
                    bot["instructions"] = clean
                    self._write(data)
                    return bot
            raise LookupError("Ce bot n'existe plus.")

    def bot_brief(self, chat_id: str) -> str:
        """What identifies the bot of a discussion: its name, its role, its instructions, its memory."""
        data = self._read()
        chat = next((c for c in data["chats"] if c["id"] == chat_id), None)
        if not chat:
            return ""
        bot = next((b for b in data["bots"] if b["id"] == chat.get("bot_id")), None)
        if not bot:
            return ""
        parts = ["Tu es " + bot["name"] + ", un bot AlwaysBot."]
        role = str(bot.get("role") or "").strip()
        if role:
            parts.append("Ton rôle : " + role)
        instructions = str(bot.get("instructions") or "").strip()
        if instructions:
            parts.append("Tes instructions :\n" + instructions)
        memory = [str(m).strip() for m in bot.get("memory") or [] if str(m).strip()]
        if memory:
            parts.append("Ce que tu dois retenir :\n" + "\n".join("- " + m for m in memory))
        project = next((p for p in data["projects"] if p["id"] == chat.get("project_id")), None)
        if project:
            names = ", ".join(m["name"] for m in project["members"])
            me = self._member(project, chat.get("member") or OWNER)
            parts.append(
                "Projet « " + project["name"] + " » : tu travailles avec ses membres (" + names + "). "
                "Tu parles maintenant avec " + (me["name"] if me else "un membre") + ", dans sa conversation privée : "
                "ne répète pas ce que les autres membres t'ont dit en privé."
            )
            if project["memory"]:
                parts.append("Mémoire commune du projet :\n" + "\n".join("- " + str(m) for m in project["memory"]))
        return "\n\n".join(parts)

    def hide_bot(self, bot_id: str, hidden: bool) -> dict:
        with self.lock:
            """Hide a bot from the list, or bring it back. Its folder, memory and discussions stay."""
            data = self._read()
            for bot in data["bots"]:
                if bot["id"] == bot_id:
                    bot["hidden"] = bool(hidden)
                    self._write(data)
                    return bot
            raise LookupError("Ce bot n'existe plus.")

    def pin(self, kind: str, item_id: str, pinned: bool) -> None:
        with self.lock:
            data = self._read()
            for item in data["bots"] if kind == "bot" else data["projects"] if kind == "project" else data["chats"]:
                if item["id"] == item_id:
                    item["pinned"] = pinned
            self._write(data)

    def pin_bot(self, bot_id: str, pinned: bool) -> None:
        with self.lock:
            self.pin("bot", bot_id, pinned)

    def move(self, kind: str, item_id: str, direction: int) -> None:
        with self.lock:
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
        with self.lock:
            data = self._read()
            memory: list[str] = []
            for bot in data["bots"]:
                if bot["id"] == bot_id and text.strip():
                    bot["memory"].append(text.strip())
                    memory = bot["memory"]
            self._write(data)
            return memory

    # ---- sharing -------------------------------------------------------

    def identity(self, raw: str) -> str:
        """The member id of a session: the local owner for the owner's own accounts."""
        key = member_key(raw)
        if not key or key == OWNER or key in self.owner_aliases:
            return OWNER
        return key

    @staticmethod
    def _project(data: dict, project_id: str) -> dict:
        for project in data["projects"]:
            if project["id"] == project_id:
                return project
        raise LookupError("Ce projet n'existe plus.")

    @staticmethod
    def _member(project: dict, actor: str) -> dict | None:
        return next((m for m in project["members"] if m["id"] == actor), None)

    def is_member(self, project_id: str, actor: str) -> bool:
        data = self._read()
        project = next((p for p in data["projects"] if p["id"] == project_id), None)
        return bool(project and self._member(project, self.identity(actor)))

    def is_owner(self, project_id: str, actor: str) -> bool:
        data = self._read()
        project = next((p for p in data["projects"] if p["id"] == project_id), None)
        member = self._member(project, self.identity(actor)) if project else None
        return bool(member and member.get("role") == "owner")

    def can_access_chat(self, chat_id: str, actor: str) -> bool:
        """A discussion is private: only the person who owns it, and only while a member of its project."""
        actor = self.identity(actor)
        data = self._read()
        chat = next((c for c in data["chats"] if c["id"] == chat_id), None)
        if chat is None:
            return False
        if chat.get("member") != actor:
            return False
        if chat.get("project_id"):
            project = next((p for p in data["projects"] if p["id"] == chat["project_id"]), None)
            return bool(project and self._member(project, actor))
        return True

    def invite(self, project_id: str, actor: str, who: str) -> dict:
        """Record an invitation inside the app. Nothing is sent to the person."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            actor = self.identity(actor)
            me = self._member(project, actor)
            if me is None or me.get("role") != "owner":
                raise PermissionError("Seul le propriétaire du projet peut inviter.")
            label = " ".join(str(who or "").split())
            if not label:
                raise ValueError("Écris un nom ou un email.")
            if len(label) > 80:
                raise ValueError("Le nom est trop long : 80 caractères au plus.")
            key = self.identity(label)
            if self._member(project, key):
                raise ValueError("Cette personne est déjà dans le projet.")
            member = {"id": key, "name": label, "role": "member", "status": "invité", "invited_at": int(time.time())}
            project["members"].append(member)
            self._write(data)
            return member

    def remove_member(self, project_id: str, actor: str, member_id: str) -> None:
        """Reject an invited person. The owner cannot be removed. Their private chats stay on disk, out of reach."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            me = self._member(project, self.identity(actor))
            if me is None or me.get("role") != "owner":
                raise PermissionError("Seul le propriétaire du projet peut rejeter quelqu'un.")
            target = self._member(project, member_id if member_id == OWNER else member_key(member_id))
            if target is None:
                raise LookupError("Cette personne n'est pas dans le projet.")
            if target.get("role") == "owner":
                raise PermissionError("Le propriétaire du projet ne peut pas être rejeté.")
            project["members"] = [m for m in project["members"] if m["id"] != target["id"]]
            self._write(data)

    def add_project_memory(self, project_id: str, actor: str, text: str) -> list[str]:
        """A fact known by the whole project: every member's bot sees it."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            if self._member(project, self.identity(actor)) is None:
                raise PermissionError("Tu n'es pas membre de ce projet.")
            clean = " ".join(str(text or "").split())
            if not clean:
                raise ValueError("Écris ce que le projet doit retenir.")
            if len(clean) > 500:
                raise ValueError("Trop long : 500 caractères au plus.")
            if clean not in project["memory"]:
                project["memory"].append(clean)
            self._write(data)
            return project["memory"]

    def remove_project_memory(self, project_id: str, actor: str, index: int) -> list[str]:
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            if self._member(project, self.identity(actor)) is None:
                raise PermissionError("Tu n'es pas membre de ce projet.")
            if not 0 <= index < len(project["memory"]):
                raise LookupError("Cette ligne n'existe plus.")
            project["memory"].pop(index)
            self._write(data)
            return project["memory"]

    def add_project(self, name: str, icon: str = "▣", actor: str = OWNER) -> dict:
        with self.lock:
            data = self._read()
            actor = self.identity(actor)
            project = {
                "id": self._next(data, "p"),
                "name": name.strip(),
                "icon": (icon or "▣")[:4],
                "pinned": False,
                "order": len(data["projects"]),
                "memory": [],
                "members": [{"id": actor, "name": "Propriétaire" if actor == OWNER else actor, "role": "owner", "status": "actif"}],
            }
            data["projects"].append(project)
            self._write(data)
            return project

    def open_chat(self, bot_id: str, project_id: str = "", actor: str = OWNER) -> dict:
        with self.lock:
            """Start a new discussion for this bot. The bot's earlier discussions stay as they are.

            If this bot already has an empty discussion in the same project, that one is reused,
            so clicking "Nouvelle discussion" twice does not pile up empty discussions.
            """
            data = self._read()
            if not any(bot["id"] == bot_id for bot in data["bots"]):
                raise LookupError("Ce bot n'existe plus.")
            actor = self.identity(actor)
            if project_id:
                project = self._project(data, project_id)
                member = self._member(project, actor)
                if member is None:
                    raise PermissionError("Tu n'es pas membre de ce projet.")
                if member.get("status") != "actif":
                    member["status"] = "actif"
                    self._write(data)
            for chat in reversed(data["chats"]):
                if (
                    chat.get("member") == actor
                    and chat.get("bot_id") == bot_id
                    and (chat.get("project_id") or "") == (project_id or "")
                    and not chat.get("messages")
                ):
                    return chat
            chat = {
                "id": self._next(data, "c"),
                "bot_id": bot_id,
                "project_id": project_id,
                "member": actor,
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

    def history(self, chat_id: str) -> list[dict] | None:
        """The messages already written in one discussion, so the model follows that discussion only."""
        chat = self.chat(chat_id)
        if chat is None:
            return None
        return [
            {"role": m.get("role"), "text": m.get("text", "")}
            for m in chat.get("messages", [])
            if m.get("role") in ("user", "assistant")
        ]

    def add_message(self, chat_id: str, role: str, text: str, model: str = "") -> None:
        with self.lock:
            self._add_message(chat_id, role, text, model)

    def _add_message(self, chat_id: str, role: str, text: str, model: str = "") -> None:
        data = self._read()
        for chat in data["chats"]:
            if chat["id"] != chat_id:
                continue
            message = {"role": role, "text": text}
            if role == "assistant" and model:
                message["model"] = model
            chat["messages"].append(message)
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

    @staticmethod
    def _split_pending(chat: dict) -> tuple[list[dict], list[dict]]:
        """Messages already answered, then the user messages still waiting for a reply."""
        messages = chat.get("messages", [])
        cut = len(messages)
        while cut > 0:
            message = messages[cut - 1]
            if message.get("role") == "user" and message.get("pending"):
                cut -= 1
            else:
                break
        return messages[:cut], messages[cut:]

    @staticmethod
    def _public(chat: dict) -> dict:
        out = dict(chat)
        out.pop("queue_error", None)
        out["messages"] = [dict(m) for m in chat.get("messages", [])]
        out["queue"] = {
            "state": chat.get("queue") or "",
            "error": chat.get("queue_error") or "",
            "pending": len(Studio._split_pending(chat)[1]),
        }
        return out

    def chat_view(self, chat_id: str) -> dict | None:
        with self.lock:
            chat = self.chat(chat_id)
            return self._public(chat) if chat else None

    def enqueue(self, chat_id: str, text: str) -> dict | None:
        """Keep a user message right away, marked as waiting for the reply."""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                chat["messages"].append({"role": "user", "text": text, "pending": True})
                chat["updated_at"] = int(time.time())
                if not chat["title"]:
                    chat["title"] = text[:48]
                chat["unread"] = False
                if chat.get("queue") == "error":
                    chat["queue"] = ""
                    chat["queue_error"] = ""
                self._write(data)
                return self._public(chat)
            return None

    def claim(self, chat_id: str) -> bool:
        """Take this discussion's queue if nobody is answering it yet."""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] == chat_id:
                    if chat.get("queue") in ("busy", "error"):
                        return False
                    if not self._split_pending(chat)[1]:
                        return False
                    chat["queue"] = "busy"
                    self._write(data)
                    return True
            return False

    def batch(self, chat_id: str) -> tuple[list[dict], list[str]]:
        """History before the waiting messages, and the waiting messages in order."""
        with self.lock:
            chat = self.chat(chat_id) or {"messages": []}
            before, pending = self._split_pending(chat)
            history = [
                {"role": m.get("role"), "text": m.get("text", "")}
                for m in before
                if m.get("role") in ("user", "assistant")
            ]
            return history, [str(m.get("text", "")) for m in pending]

    def finish_batch(self, chat_id: str, count: int, reply: str, model: str = "") -> bool:
        """Write the single reply if no new message arrived since the batch was read.

        Returns True when the reply was written, False when newer messages joined the batch.
        """
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                pending = self._split_pending(chat)[1]
                if len(pending) != count:
                    return False
                for message in pending:
                    message.pop("pending", None)
                message = {"role": "assistant", "text": reply}
                if model:
                    message["model"] = model
                chat["messages"].append(message)
                chat["updated_at"] = int(time.time())
                chat["unread"] = True
                chat["queue"] = ""
                chat["queue_error"] = ""
                data.setdefault("notices", []).append({
                    "id": "n" + str(data["seq"]),
                    "title": chat["title"] or "AlwaysBot",
                    "text": reply[:140],
                    "chat_id": chat_id,
                    "unread": True,
                })
                data["notices"] = data["notices"][-30:]
                self._write(data)
                return True
            return True

    def fail_batch(self, chat_id: str, error: str) -> None:
        """The model could not answer. The waiting messages stay, shown with the error."""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] == chat_id:
                    chat["queue"] = "error"
                    chat["queue_error"] = error
            self._write(data)

    def release_stale(self) -> list[str]:
        """After a restart, discussions left 'busy' are free again. Returns discussions still waiting."""
        waiting = []
        with self.lock:
            data = self._read()
            changed = False
            for chat in data["chats"]:
                if chat.get("queue") == "busy":
                    chat["queue"] = ""
                    changed = True
                if chat.get("queue") != "error" and self._split_pending(chat)[1]:
                    waiting.append(chat["id"])
            if changed:
                self._write(data)
        return waiting

    def queue_states(self) -> dict:
        with self.lock:
            states = {}
            for chat in self._read()["chats"]:
                pending = len(self._split_pending(chat)[1])
                if pending or chat.get("queue"):
                    states[chat["id"]] = {"state": chat.get("queue") or "", "pending": pending}
            return states

    def mark_read(self, chat_id: str) -> None:
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] == chat_id:
                    chat["unread"] = False
            for notice in data.get("notices", []):
                if notice.get("chat_id") == chat_id:
                    notice["unread"] = False
            self._write(data)

    def mark_unread(self, chat_id: str) -> None:
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] == chat_id:
                    chat["unread"] = True
            self._write(data)

    def search(self, query: str, limit: int = 40, actor: str = OWNER) -> list[dict]:
        """Find bots, projects and discussions by name, title, or the text of the messages."""
        needle = _fold(" ".join(query.split()))[0]
        if not needle:
            return []
        data = self._read()
        actor = self.identity(actor)
        data["projects"] = [p for p in data["projects"] if self._member(p, actor)]
        mine = {p["id"] for p in data["projects"]}
        data["chats"] = [
            c for c in data["chats"]
            if c.get("member") == actor and (not c.get("project_id") or c["project_id"] in mine)
        ]
        bots = {bot["id"]: bot for bot in data["bots"]}
        hidden = {bot["id"] for bot in data["bots"] if bot.get("hidden")}
        projects = {project["id"]: project for project in data["projects"]}
        results: list[dict] = []
        for bot in sorted(data["bots"], key=lambda bot: (not bot.get("pinned"), bot.get("order", 0))):
            if bot.get("hidden"):
                continue
            if needle in _fold(bot["name"])[0] or needle in _fold(bot.get("role", ""))[0]:
                results.append({"kind": "bot", "id": bot["id"], "name": bot["name"], "role": bot.get("role", "")})
        for project in sorted(data["projects"], key=lambda project: (not project.get("pinned"), project.get("order", 0))):
            if needle in _fold(project["name"])[0]:
                results.append({"kind": "project", "id": project["id"], "name": project["name"]})
        chats: list[dict] = []
        for chat in sorted(data["chats"], key=lambda chat: chat["updated_at"], reverse=True):
            if chat.get("bot_id") in hidden:
                continue
            title = chat.get("title") or ""
            hit: dict | None = None
            count = 0
            folded_title = _fold(title)[0]
            if needle in folded_title:
                hit = {"where": "title"}
            for index, message in enumerate(chat.get("messages", [])):
                text = str(message.get("text") or "")
                folded, origin = _fold(text)
                found = folded.count(needle)
                if not found:
                    continue
                count += found
                if hit is None or hit.get("where") == "title" and "snippet" not in hit:
                    position = folded.find(needle)
                    start = origin[position]
                    end = origin[position + len(needle) - 1] + 1
                    hit = {"where": "text", "message": index, "role": message.get("role", ""), "snippet": _snippet(text, start, end)}
            if hit is None:
                continue
            bot = bots.get(chat.get("bot_id", ""))
            project = projects.get(chat.get("project_id", ""))
            chats.append({
                "kind": "chat",
                "id": chat["id"],
                "bot_id": chat.get("bot_id", ""),
                "project_id": chat.get("project_id", ""),
                "title": title,
                "updated_at": chat["updated_at"],
                "unread": bool(chat.get("unread")),
                "bot_name": bot["name"] if bot else "",
                "project_name": project["name"] if project else "",
                "count": count,
                **hit,
            })
        results.extend(chats[:limit])
        return results

    def view(self, actor: str = OWNER) -> dict:
        data = self._read()
        actor = self.identity(actor)
        data["projects"] = [p for p in data["projects"] if self._member(p, actor)]
        mine = {p["id"] for p in data["projects"]}
        data["chats"] = [
            c for c in data["chats"]
            if c.get("member") == actor and (not c.get("project_id") or c["project_id"] in mine)
        ]
        visible = {c["id"] for c in data["chats"]}
        data["notices"] = [n for n in data["notices"] if n.get("chat_id") in visible]
        bots = sorted(data["bots"], key=lambda bot: (not bot.get("pinned"), bot.get("order", 0)))
        projects = sorted(data["projects"], key=lambda project: (not project.get("pinned"), project.get("order", 0)))
        chats = sorted(data["chats"], key=lambda chat: chat["updated_at"], reverse=True)
        light = [
            {key: chat[key] for key in ("id", "bot_id", "project_id", "title", "updated_at", "unread")}
            | {"queue": chat.get("queue") or "", "pending": len(self._split_pending(chat)[1])}
            for chat in chats
        ]
        unread = sum(1 for chat in chats if chat.get("unread")) + sum(1 for notice in data["notices"] if notice.get("unread"))
        return {
            "bots": bots,
            "projects": [
                dict(p, mine=self._member(p, actor)["role"]) for p in projects
            ],
            "me": actor,
            "chats": light,
            "colors": COLORS,
            "icons": ICONS,
            "notices": data["notices"],
            "unread": unread,
        }

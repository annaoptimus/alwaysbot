"""Bots, projects, and the chats inside them."""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import unicodedata
from pathlib import Path

from alwaysbot import skills as skill_catalog
from alwaysbot.datalock import GatedLock, hold
from alwaysbot.journal import Journal
from alwaysbot.diagnosis import (
    GAVE_UP,
    INCONSISTENT_AFTER,
    MAX_RESTARTS,
    REASONS,
    TOOL_LIMIT,
    heal,
    load_health,
    mark_down,
    note_failure,
    public_fault,
    public_repairs,
    remember_repair,
    resolve_stuck_after,
    trailing_tool_failures,
)
from alwaysbot.memory import KINDS, Memory, text_key

COLORS = ["#7c5cff", "#3dd68c", "#5aa7ff", "#f5c542", "#ff8a3d", "#f25c8a", "#e85d4c", "#d0d0d0"]
ICONS = ["🦷", "💼", "🏠", "✈️", "📈", "⌨️", "🤖", "📦", "🔧", "📚"]

# How many times in a row an agent's reply may call another agent in the same thread.
ROOM_HANDOFF_LIMIT = 6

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
# Project roles: owner (propriétaire), manager, collaborator (collaborateur).
# People invited before the Manager role existed are stored as "member": they are collaborators.
MANAGER = "manager"
COLLABORATOR = "collaborator"


def project_role(member: dict | None) -> str:
    """The role of a project member, with the old "member" role read as collaborator."""
    role = str((member or {}).get("role") or "")
    if role == "owner":
        return "owner"
    if role == MANAGER:
        return MANAGER
    return COLLABORATOR


def role_label(role: str) -> str:
    """The role as the screen says it: Propriétaire, Manager, Collaborateur."""
    key = project_role({"role": role})
    if key == "owner":
        return "Propriétaire"
    if key == MANAGER:
        return "Manager"
    return "Collaborateur"
try:
    BRUSSELS = ZoneInfo("Europe/Brussels")
except Exception:  # no time zone data on this machine
    BRUSSELS = None
# Spending warning: tokens used by each bot during the current month, and the ceiling chosen by the owner.
DEFAULT_SPEND_LIMIT = 1_000_000
SPEND_WARN_RATIO = 0.8
MAX_SPEND_LIMIT = 1_000_000_000
# A copied bot never receives these. They are secrets or the confidential coffre.
_SKIP_DIR_NAMES = {"coffre", ".alwaysbot", "__pycache__"}
_SKIP_FILE_NAMES = {"vault.json", "vault.json.tmp", "vault.key"}
_COPY_FILE_LIMIT = 20 * 1024 * 1024


def _skipped_part(name: str) -> bool:
    """True for a vault file, a key, a hidden file, or the confidential coffre."""
    low = str(name or "").lower()
    if not low or low in {".", ".."}:
        return True
    if low.startswith("."):
        return True
    return low in _SKIP_DIR_NAMES or low in _SKIP_FILE_NAMES or low.endswith(".key") or low.startswith("vault.json")


def _private_flag(value) -> bool:
    """The copy includes private data only when the caller says so explicitly."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "oui", "avec", "yes", "vrai"}
    if isinstance(value, (int, float)):
        return value == 1
    return False


def _visible_name(text: str, fallback: str) -> str:
    from alwaysbot.vault import MASK

    if str(text or "").replace(MASK, "").strip():
        return " ".join(str(text).split())
    return fallback


def member_key(raw: str) -> str:
    """One identity for a name or an email: trimmed, one line, lowercase."""
    return " ".join(str(raw or "").split()).lower()


class Studio:
    def __init__(self, path: Path, owner_aliases: tuple[str, ...] = ()):
        self.owner_aliases = {member_key(item) for item in owner_aliases if member_key(item)}
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = GatedLock(self.path.parent)
        # Restarts a healthy bot just performed, waiting to be resumed (chats and room threads).
        self._restarts: list[dict] = []
        if not self.path.exists():
            self._write({"seq": 0, "bots": [], "projects": [], "chats": []})
            for name, role, color in SEED:
                self.add_bot(name, role, color)
        self._give_links_to_old_name_invites()
        self.ensure_bot("Grokcraft", "Améliore AlwaysBot, une ligne du cahier à la fois, après une sauvegarde.", "#d0d0d0", "🛠", key="grokcraft")

    def _give_links_to_old_name_invites(self) -> None:
        """People invited by name before invitation links existed get their link now."""
        with self.lock:
            data = self._read()
            changed = False
            for project in data["projects"]:
                for member in project.get("members") or []:
                    if member.get("role") != "owner" and "@" not in str(member.get("id") or "") and not member.get("invite_token"):
                        member["invite_token"] = secrets.token_urlsafe(18)
                        changed = True
            if changed:
                self._write(data)

    def _read(self) -> dict:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("notices", [])
        if "notice_seq" not in data:
            # Older files numbered notices from the shared sequence; continue after the highest one.
            numbers = [int(str(n.get("id") or "n0")[1:]) for n in data["notices"] if str(n.get("id") or "")[1:].isdigit()]
            data["notice_seq"] = max(numbers + [int(data.get("seq") or 0)])
        for index, bot in enumerate(data["bots"]):
            bot.setdefault("icon", ICONS[index % len(ICONS)])
            bot.setdefault("pinned", False)
            bot.setdefault("order", index)
            bot.setdefault("memory", [])
            bot.setdefault("home", "agents/" + bot["id"])
            bot.setdefault("hidden", False)
            bot.setdefault("instructions", "")
            bot.setdefault("paused", False)
            bot.setdefault("skills", [])
            bot.setdefault("model", "")
        for index, project in enumerate(data["projects"]):
            project.setdefault("icon", "▣")
            project.setdefault("pinned", False)
            project.setdefault("order", index)
            project.setdefault("marker", "")
            project.setdefault("stars", {})
            project.setdefault("memory", [])
            if not project.get("members"):
                project["members"] = [{"id": OWNER, "name": "Propriétaire", "role": "owner", "status": "actif"}]
        for chat in data["chats"]:
            chat.setdefault("unread", False)
            chat.setdefault("pinned", False)
            chat.setdefault("starred", False)
            chat.setdefault("member", OWNER)
            chat.setdefault("muted", False)
        data.setdefault("send_modes", {})
        data.setdefault("templates", [])
        if not isinstance(data["templates"], list):
            data["templates"] = []
        return data

    def _write(self, data: dict) -> None:
        with hold(self.path):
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
                "skills": [],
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
                    if kind == "chat":
                        item["updated_at"] = int(time.time())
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

    @staticmethod
    def _month(now: float | None = None) -> str:
        moment = datetime.fromtimestamp(now if now is not None else time.time(), BRUSSELS)
        return moment.strftime("%Y-%m")

    def _spend_info(self, bot: dict, now: float | None = None) -> dict:
        """Tokens this bot used this month, its ceiling, and whether to warn."""
        month = self._month(now)
        spend = bot.get("spend") if isinstance(bot.get("spend"), dict) else {}
        current = spend.get("month") == month
        tokens = int(spend.get("tokens") or 0) if current else 0
        limit = bot.get("spend_limit")
        limit = DEFAULT_SPEND_LIMIT if limit is None else int(limit)
        ratio = (tokens / limit) if limit > 0 else 0.0
        if limit > 0 and tokens >= limit:
            level = "over"
        elif limit > 0 and ratio >= SPEND_WARN_RATIO:
            level = "warn"
        else:
            level = "ok"
        return {
            "month": month,
            "tokens": tokens,
            "prompt_tokens": int(spend.get("prompt_tokens") or 0) if current else 0,
            "completion_tokens": int(spend.get("completion_tokens") or 0) if current else 0,
            "calls": int(spend.get("calls") or 0) if current else 0,
            "estimated": bool(spend.get("estimated_calls")) if current else False,
            "limit": limit,
            "default_limit": limit == DEFAULT_SPEND_LIMIT and bot.get("spend_limit") is None,
            "percent": int(round(ratio * 100)) if limit > 0 else 0,
            "warn_percent": int(SPEND_WARN_RATIO * 100),
            "level": level,
        }

    def has_bot(self, bot_id: str) -> bool:
        return any(bot["id"] == bot_id for bot in self._read()["bots"])

    def bot_of_chat(self, chat_id: str) -> str:
        chat = self.chat(chat_id)
        return str(chat.get("bot_id") or "") if chat else ""

    def record_spend(self, bot_id: str, usage: dict | None, now: float | None = None, model: str = "", actor: str = "") -> dict | None:
        """Add the tokens of one reply to the bot's spending of the current month."""
        if not bot_id or not isinstance(usage, dict) or not usage.get("calls"):
            return None
        with self.lock:
            data = self._read()
            bot = next((b for b in data["bots"] if b["id"] == bot_id), None)
            if bot is None:
                return None
            before = self._spend_info(bot, now)["level"]
            month = self._month(now)
            spend = bot.get("spend") if isinstance(bot.get("spend"), dict) else {}
            if spend.get("month") != month:
                spend = {"month": month, "tokens": 0, "prompt_tokens": 0, "completion_tokens": 0, "calls": 0, "estimated_calls": 0}
            for key in ("prompt_tokens", "completion_tokens", "total_tokens", "calls", "estimated_calls"):
                try:
                    value = max(0, int(usage.get(key) or 0))
                except (TypeError, ValueError):
                    value = 0
                target = "tokens" if key == "total_tokens" else key
                spend[target] = int(spend.get(target) or 0) + value
            bot["spend"] = spend
            self._write(data)
            info = self._spend_info(bot, now)
            self._log_spend(data, bot, usage, model, actor, info, before, now)
            return info

    def set_spend_limit(self, bot_id: str, limit) -> dict:
        """Set the monthly token ceiling of a bot. 0 means no ceiling, None goes back to the default."""
        if limit is not None:
            if isinstance(limit, bool):
                raise ValueError("Le plafond doit être un nombre de tokens.")
            if isinstance(limit, float) and not limit.is_integer():
                raise ValueError("Le plafond doit être un nombre entier de tokens.")
            if isinstance(limit, str):
                cleaned = limit.replace(" ", "").replace("\u202f", "").replace("\u00a0", "")
                if not cleaned.isdigit():
                    raise ValueError("Le plafond doit être un nombre entier de tokens.")
                limit = int(cleaned)
            if not isinstance(limit, int):
                raise ValueError("Le plafond doit être un nombre entier de tokens.")
            if limit < 0 or limit > MAX_SPEND_LIMIT:
                raise ValueError("Le plafond doit être entre 0 et 1 000 000 000 tokens.")
        with self.lock:
            data = self._read()
            bot = next((b for b in data["bots"] if b["id"] == bot_id), None)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            if limit is None:
                bot.pop("spend_limit", None)
            else:
                bot["spend_limit"] = limit
            self._write(data)
            return dict(bot, spending=self._spend_info(bot))

    # ---- Journal : invitations, dépenses, envois ------------------------

    def _journal(self) -> Journal:
        path = self.path.parent / "journal.json"
        found = getattr(self, "_journal_box", None)
        if found is None or found.path != path:
            found = Journal(path)
            self._journal_box = found
        return found

    def _journal_add(self, entry: dict, now: float | None = None) -> None:
        """Record one event. A failure here must not undo the action itself."""
        try:
            self._journal().add(entry, now=now)
        except Exception:
            return

    def _journal_actor_name(self, data: dict, actor: str) -> str:
        actor = self.identity(actor)
        if actor == OWNER:
            return "Propriétaire"
        for project in data.get("projects") or []:
            member = self._member(project, actor)
            if member and member.get("name"):
                return str(member["name"])
        return actor or "Quelqu'un"

    @staticmethod
    def _call_tokens(usage: dict) -> tuple[int, int, int]:
        try:
            prompt = max(0, int(usage.get("prompt_tokens") or 0))
        except (TypeError, ValueError):
            prompt = 0
        try:
            completion = max(0, int(usage.get("completion_tokens") or 0))
        except (TypeError, ValueError):
            completion = 0
        try:
            total = max(0, int(usage.get("total_tokens") or 0))
        except (TypeError, ValueError):
            total = 0
        if not total:
            total = prompt + completion
        return prompt, completion, total

    @staticmethod
    def _call_cost(usage: dict):
        for key in ("cost", "total_cost", "cost_usd"):
            raw = usage.get(key)
            if raw is None or isinstance(raw, bool) or not isinstance(raw, (int, float)):
                continue
            number = float(raw)
            if number > 0 and number < 1_000_000_000:
                return round(number, 6)
        return None

    @staticmethod
    def _grouped(number: int) -> str:
        return f"{int(number):,}".replace(",", " ")

    def _log_spend(self, data: dict, bot: dict, usage: dict, model: str, actor: str, info: dict, before: str, now: float | None = None) -> None:
        prompt, completion, total = self._call_tokens(usage)
        try:
            calls = max(1, int(usage.get("calls") or 1))
        except (TypeError, ValueError):
            calls = 1
        cost = self._call_cost(usage)
        name = str(bot.get("name") or "Un bot")
        model_name = " ".join(str(model or "").split())
        who = self._journal_actor_name(data, actor) if str(actor or "").strip() else ""
        parts = [part for part in (who, name, model_name, self._grouped(total) + " tokens") if part]
        if calls > 1:
            parts.append(str(calls) + " appels")
        if cost is not None:
            parts.append(("%g" % cost).replace(".", ","))
        if usage.get("estimated_calls"):
            parts.append("estimé")
        entry = {
            "kind": "spend",
            "action": "call",
            "actor": self.identity(actor) if str(actor or "").strip() else "",
            "actor_name": who,
            "summary": " · ".join(parts),
            "bot_id": str(bot.get("id") or ""),
            "bot": name,
            "model": model_name,
            "tokens": total,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "calls": calls,
            "estimated": bool(usage.get("estimated_calls")),
            "level": info.get("level") or "ok",
            "month_tokens": int(info.get("tokens") or 0),
            "limit": int(info.get("limit") or 0),
        }
        if cost is not None:
            entry["cost"] = cost
        self._journal_add(entry, now)
        level = info.get("level") or "ok"
        if level in ("over", "warn") and level != before:
            if level == "over":
                text = "Avertissement : " + name + " a dépassé son plafond (" + self._grouped(info["tokens"]) + " / " + self._grouped(info["limit"]) + " tokens)."
            else:
                text = "Avertissement : " + name + " a atteint " + str(info.get("percent") or 0) + " % de son plafond (" + self._grouped(info["tokens"]) + " / " + self._grouped(info["limit"]) + " tokens)."
            self._journal_add({
                "kind": "spend",
                "action": "warn",
                "actor": entry["actor"],
                "actor_name": who,
                "summary": text,
                "bot_id": entry["bot_id"],
                "bot": name,
                "model": model_name,
                "tokens": int(info.get("tokens") or 0),
                "level": level,
                "limit": int(info.get("limit") or 0),
                "percent": int(info.get("percent") or 0),
                "month_tokens": int(info.get("tokens") or 0),
            }, now)

    def _log_invite(self, data: dict, project: dict, actor: str, action: str, member: dict, role_before: str = "", role_after: str = "", how: str = "") -> None:
        actor_id = self.identity(actor)
        actor_name = self._journal_actor_name(data, actor_id)
        who = str(member.get("name") or member.get("id") or "")
        who_id = str(member.get("id") or "")
        project_name = str(project.get("name") or "")
        if action == "create":
            summary = actor_name + " a invité " + who + " sur " + project_name + " (" + role_label(member.get("role") or "") + ")."
        elif action == "reject":
            summary = actor_name + " a rejeté " + who + " du projet " + project_name + "."
        elif action == "role":
            summary = actor_name + " a changé le rôle de " + who + " sur " + project_name + " : " + role_label(role_before) + " → " + role_label(role_after) + "."
        elif action == "accept":
            via = "par son lien" if how == "lien" else "par son email"
            summary = who + " a ouvert son accès au projet " + project_name + ", " + via + "."
            actor_id = who_id or actor_id
            actor_name = who or actor_name
        else:
            summary = who + " a ouvert son accès au projet " + project_name + "."
            actor_id = who_id or actor_id
            actor_name = who or actor_name
            action = "open"
        self._journal_add({
            "kind": "invite",
            "action": action,
            "actor": actor_id,
            "actor_name": actor_name,
            "summary": summary,
            "project_id": str(project.get("id") or ""),
            "project": project_name,
            "who": who,
            "who_id": who_id,
            "role": role_label(role_after or member.get("role") or ""),
            "role_before": role_label(role_before) if role_before else "",
            "role_after": role_label(role_after) if role_after else "",
            "how": how if how in ("lien", "email", "projet") else "",
        })

    def note_invite_opened(self, actor: str, how: str = "email") -> None:
        """An invited email just signed in: that opens their access on each project."""
        actor = self.identity(actor)
        if not actor or actor == OWNER:
            return
        with self.lock:
            data = self._read()
            for project in data["projects"]:
                member = self._member(project, actor)
                if member is None or project_role(member) == "owner":
                    continue
                self._log_invite(data, project, actor, "accept", member, how=how if how == "email" else "email")

    def note_send(self, actor: str, chat_id: str, via: str, chars: int = 0, connector: str = "") -> None:
        """A message was actually sent: direct, a draft after validation, or a connector."""
        via = via if via in ("direct", "draft", "connector") else "direct"
        with self.lock:
            data = self._read()
            chat = next((c for c in data["chats"] if c["id"] == chat_id), None)
            bot_name = ""
            bot_id = ""
            project_id = ""
            project_name = ""
            if chat:
                bot_id = str(chat.get("bot_id") or "")
                bot = next((b for b in data["bots"] if b["id"] == bot_id), None)
                bot_name = str(bot.get("name") or "") if bot else ""
                project_id = str(chat.get("project_id") or "")
                project = next((p for p in data["projects"] if p["id"] == project_id), None)
                project_name = str(project.get("name") or "") if project else ""
            actor_id = self.identity(actor)
            actor_name = self._journal_actor_name(data, actor_id)
            if via == "connector":
                service = {"gmail": "Gmail", "slack": "Slack", "drive": "Drive", "calendar": "Agenda", "github": "GitHub"}.get(str(connector or "").lower(), "")
                summary = actor_name + " a envoyé via " + (service or "un connecteur")
            elif via == "draft":
                summary = actor_name + " a envoyé un brouillon"
            else:
                summary = actor_name + " a envoyé un message"
            # The discussion title is often the start of the message. It stays out of the journal.
            if bot_name and via != "connector":
                summary += " · " + bot_name
            if project_name:
                summary += " · " + project_name
            try:
                count = max(0, int(chars or 0))
            except (TypeError, ValueError):
                count = 0
            self._journal_add({
                "kind": "send",
                "action": via,
                "actor": actor_id,
                "actor_name": actor_name,
                "summary": summary,
                "chat_id": str(chat_id or ""),
                "bot_id": bot_id,
                "bot": bot_name,
                "project_id": project_id,
                "project": project_name,
                "chars": count,
                "connector": str(connector or "").lower() if via == "connector" else "",
            })

    def journal_scope(self, actor: str) -> set[str] | None:
        """None: the owner sees everything. A set: projects whose invitations a manager may see."""
        actor = self.identity(actor)
        if actor == OWNER:
            return None
        data = self._read()
        allowed = set()
        for project in data["projects"]:
            if project_role(self._member(project, actor)) in ("owner", MANAGER):
                allowed.add(project["id"])
        return allowed

    def journal_feed(self, actor: str, kind: str = "", project_id: str = "") -> dict:
        """The journal this person is allowed to read. A collaborator is refused."""
        scope = self.journal_scope(actor)
        if scope is not None and not scope:
            raise PermissionError("Le journal est réservé au propriétaire.")
        project_id = str(project_id or "")
        if project_id and scope is not None and project_id not in scope:
            raise PermissionError("Le journal est réservé au propriétaire.")
        kind = kind if kind in ("invite", "spend", "send", "erase") else ""
        if scope is None:
            entries = self._journal().entries(kind, project_id)
        else:
            entries = [
                item for item in self._journal().entries("invite", project_id)
                if item.get("project_id") in scope
            ]
            if kind and kind != "invite":
                entries = []
        return {"entries": entries[:200], "kind": kind, "project": project_id}

    def erasure_view(self, actor: str, person: str = "") -> dict:
        """What the owner would erase for one person, or the list of people when person is empty."""
        if self.identity(actor) != OWNER:
            raise PermissionError("Seul le propriétaire peut effacer les données d'une personne.")
        from alwaysbot import erasure
        if not str(person or "").strip():
            with self.lock:
                return erasure.people(self.path.parent)
        target = self.identity(person)
        if not target:
            raise ValueError("Indique la personne.")
        if target == OWNER:
            raise PermissionError("Les données du propriétaire ne s'effacent pas.")
        with self.lock:
            return erasure.preview(self.path.parent, target, aliases=[person])

    def erase_person(self, actor: str, person: str, confirm: str = "") -> dict:
        """Erase one person's data after an explicit confirmation. Accounting is kept, reduced."""
        if self.identity(actor) != OWNER:
            raise PermissionError("Seul le propriétaire peut effacer les données d'une personne.")
        if str(confirm or "") != "effacer":
            raise ValueError("Confirmation requise. Rien n'a été effacé.")
        if not str(person or "").strip():
            raise ValueError("Indique la personne.")
        target = self.identity(person)
        if not target:
            raise ValueError("Indique la personne.")
        if target == OWNER:
            raise PermissionError("Les données du propriétaire ne s'effacent pas.")
        from alwaysbot import erasure
        with self.lock:
            return erasure.perform(self.path.parent, target, aliases=[person])

    def set_skills(self, bot_id: str, ids) -> dict:
        with self.lock:
            """Choose the skills of one bot. They are sent to the model with its instructions."""
            clean = skill_catalog.clean_ids(ids)
            data = self._read()
            for bot in data["bots"]:
                if bot["id"] == bot_id:
                    bot["skills"] = clean
                    self._write(data)
                    return bot
            raise LookupError("Ce bot n'existe plus.")

    # ---- Modèle de bot : configuration seule, copie avec ou sans données privées ----

    def _secret_material(self):
        """Vault values and coffre bytes, so a model or a copy can be scrubbed.

        The coffre object is returned for its own redaction. A missing or damaged
        store yields nothing: the copy still refuses vault files and the coffre folder.
        """
        from alwaysbot.coffre import Coffre
        from alwaysbot.vault import Vault

        home = self.path.parent
        values: list[str] = []
        blobs: list[bytes] = []
        try:
            values.extend(item for item in Vault.for_home(home).plaintext_values() if isinstance(item, str))
        except (OSError, ValueError):
            pass
        box = None
        try:
            box = Coffre.for_home(home)
            blobs.extend(bytes(item) for item in box.backup_bytes() if isinstance(item, (bytes, bytearray)) and len(item) >= 8)
        except (OSError, ValueError):
            box = None
        return values, blobs, box

    def _redact_text(self, text: str, values: list[str], box) -> str:
        from alwaysbot.vault import mask_text

        cleaned = mask_text("" if text is None else str(text), values)
        if box is not None:
            cleaned = box.redact(cleaned)
        return cleaned

    def _redact_obj(self, value, redact):
        if isinstance(value, str):
            return redact(value)
        if isinstance(value, list):
            return [self._redact_obj(item, redact) for item in value]
        if isinstance(value, dict):
            return {key: self._redact_obj(item, redact) for key, item in value.items()}
        return value

    @staticmethod
    def _public_routing(routing, redact) -> dict | None:
        """Model choice only: address and model name. Keys never leave the vault."""
        if not isinstance(routing, dict):
            return None

        def one(target) -> dict | None:
            if not isinstance(target, dict):
                return None
            clean = {}
            for key in ("base_url", "model"):
                value = str(target.get(key) or "").strip()
                if value:
                    clean[key] = redact(value)[:300]
            return clean or None

        out: dict = {}
        default = one(routing.get("default"))
        if default:
            out["default"] = default
        local = one(routing.get("local"))
        if local:
            out["local"] = local
        fallback = []
        for item in routing.get("fallback") or []:
            clean = one(item)
            if clean:
                fallback.append(clean)
        if fallback:
            out["fallback"] = fallback
        return out or None

    @staticmethod
    def _spend_limit_value(value):
        if value is None or isinstance(value, bool) or not isinstance(value, int):
            return None
        if value < 0 or value > MAX_SPEND_LIMIT:
            return None
        return value

    def _skills_of(self, value) -> list[str]:
        try:
            return skill_catalog.clean_ids(value)
        except ValueError:
            return []

    def _config_of(self, source: dict, redact) -> dict:
        """Instructions, settings, icon, skills and model choice. No private data."""
        color = source.get("color") if source.get("color") in COLORS else COLORS[0]
        icon = (redact(str(source.get("icon") or "")) or "🤖")[:4]
        config = {
            "role": redact(str(source.get("role") or ""))[:400],
            "color": color,
            "icon": icon,
            "instructions": redact(str(source.get("instructions") or ""))[:8000],
            "skills": self._skills_of(source.get("skills")),
            "model": redact(" ".join(str(source.get("model") or "").split()))[:80],
        }
        limit = self._spend_limit_value(source.get("spend_limit"))
        if limit is not None:
            config["spend_limit"] = limit
        routing = self._public_routing(source.get("routing"), redact)
        if routing:
            config["routing"] = routing
        return config

    def _template_public(self, data: dict, template: dict) -> dict:
        bots = {bot["id"] for bot in data["bots"]}
        shown = {
            "id": template.get("id") or "",
            "name": template.get("name") or "Modèle",
            "source_id": template.get("source_id") or "",
            "source_name": template.get("source_name") or "",
            "role": template.get("role") or "",
            "color": template.get("color") if template.get("color") in COLORS else COLORS[0],
            "icon": template.get("icon") or "🤖",
            "instructions": template.get("instructions") or "",
            "skills": template.get("skills") if isinstance(template.get("skills"), list) else [],
            "model": template.get("model") or "",
            "created_at": int(template.get("created_at") or 0),
            "has_source": (template.get("source_id") or "") in bots,
        }
        if template.get("spend_limit") is not None:
            shown["spend_limit"] = template.get("spend_limit")
        routing = self._public_routing(template.get("routing"), lambda text: text)
        if routing:
            shown["routing"] = routing
        return shown

    def templates_of(self, actor: str = OWNER) -> list[dict]:
        if self.identity(actor) != OWNER:
            return []
        data = self._read()
        return [self._template_public(data, item) for item in data.get("templates") or [] if isinstance(item, dict) and item.get("id")]

    def save_template(self, bot_id: str, name: str = "") -> dict:
        """Record a bot as a model: configuration only.

        Memory, discussions, private files, vault secrets and coffre files are not part of it.
        """
        values, _blobs, box = self._secret_material()

        def redact(text: str) -> str:
            return self._redact_text(text, values, box)

        with self.lock:
            data = self._read()
            bot = next((item for item in data["bots"] if item["id"] == bot_id), None)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            label = " ".join(str(name or "").split()) or " ".join(str(bot.get("name") or "").split())
            if not label:
                raise ValueError("Le nom du modèle ne peut pas être vide.")
            if len(label) > 80:
                raise ValueError("Le nom est trop long : 80 caractères au plus.")
            label = _visible_name(redact(label), "Modèle")
            if len(label) > 80:
                label = label[:80].rstrip()
            template = {
                "id": self._next(data, "t"),
                "name": label,
                "source_id": bot["id"],
                "source_name": _visible_name(redact(str(bot.get("name") or "")), label)[:80],
                "created_at": int(time.time()),
            }
            template.update(self._config_of(bot, redact))
            data.setdefault("templates", []).append(template)
            self._write(data)
            return self._template_public(data, template)

    def delete_template(self, template_id: str) -> None:
        with self.lock:
            data = self._read()
            kept = [item for item in data.get("templates") or [] if not (isinstance(item, dict) and item.get("id") == template_id)]
            if len(kept) == len(data.get("templates") or []):
                raise LookupError("Ce modèle n'existe plus.")
            data["templates"] = kept
            self._write(data)

    def _copy_message(self, message: dict, redact) -> dict | None:
        if not isinstance(message, dict):
            return None
        role = message.get("role")
        if role not in ("user", "assistant"):
            return None
        copied = {"role": role, "text": redact(str(message.get("text") or ""))}
        model = str(message.get("model") or "").strip()
        if model:
            copied["model"] = redact(model)[:80]
        before = message.get("before")
        if isinstance(before, str) and before:
            copied["before"] = redact(before)
        if message.get("improve") in ("changed", "same"):
            copied["improve"] = message["improve"]
        if message.get("device"):
            copied["device"] = True
        steps = message.get("steps")
        if isinstance(steps, list) and steps:
            copied["steps"] = self._redact_obj(steps, redact)
        return copied

    def _copy_chats(self, data: dict, source_id: str, dest_id: str, redact) -> int:
        """Discussions of the source bot, with new ids. Nothing stays pending, so nothing is sent again."""
        projects = {project["id"] for project in data["projects"]}
        copies = []
        for chat in data["chats"]:
            if chat.get("bot_id") != source_id:
                continue
            messages = []
            for message in chat.get("messages") or []:
                copied = self._copy_message(message, redact)
                if copied is not None:
                    messages.append(copied)
            draft = redact(str(chat.get("draft") or ""))
            title = redact(str(chat.get("title") or ""))[:200]
            if not messages and not draft.strip() and not title.strip():
                continue
            project_id = chat.get("project_id") or ""
            if project_id not in projects:
                project_id = ""
            copies.append({
                "id": self._next(data, "c"),
                "bot_id": dest_id,
                "project_id": project_id,
                "member": chat.get("member") or OWNER,
                "title": title,
                "updated_at": int(chat.get("updated_at") or time.time()),
                "unread": False,
                "pinned": False,
                "starred": bool(chat.get("starred")),
                "muted": bool(chat.get("muted")),
                "messages": messages,
                "draft": draft,
            })
        data["chats"].extend(copies)
        return len(copies)

    def _agent_dir(self, bot: dict) -> Path:
        home = str(bot.get("home") or "")
        if not home.startswith("agents/") or ".." in home.split("/"):
            raise ValueError("Dossier d'agent invalide.")
        root = (self.path.parent / home).resolve()
        base = (self.path.parent / "agents").resolve()
        if root != base and base not in root.parents:
            raise ValueError("Dossier d'agent invalide.")
        return root

    def _scrub_bytes(self, raw: bytes, values: list[str], blobs: list[bytes], box) -> bytes | None:
        """Mask vault secrets. Drop a file that still holds confidential coffre bytes."""
        from alwaysbot.vault import MASK, MIN_MASK

        for blob in blobs:
            if blob and blob in raw:
                return None
        for secret in values:
            if not isinstance(secret, str) or len(secret) < MIN_MASK:
                continue
            encoded = secret.encode("utf-8")
            if encoded and encoded in raw:
                raw = raw.replace(encoded, MASK.encode("utf-8"))
        if box is None:
            return raw
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None:
            cleaned = box.redact(text)
            if cleaned != text:
                return cleaned.encode("utf-8")
            return raw
        for secret in box.sensitive_strings():
            if not isinstance(secret, str) or len(secret) < MIN_MASK:
                continue
            encoded = secret.encode("utf-8")
            if encoded and encoded in raw:
                raw = raw.replace(encoded, MASK.encode("utf-8"))
        return raw

    def _copy_agent_files(self, source: dict, dest: dict, values, blobs, box) -> int:
        """Private files of the bot. Vault files, keys and the coffre folder are never copied."""
        try:
            src_root = self._agent_dir(source)
            dst_root = self._agent_dir(dest)
        except ValueError:
            return 0
        if not src_root.is_dir() or src_root == dst_root:
            return 0
        copied = 0
        for path in src_root.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                path.resolve().relative_to(src_root)
                rel = path.relative_to(src_root)
            except (ValueError, OSError):
                continue
            if any(_skipped_part(part) for part in rel.parts):
                continue
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            if len(raw) > _COPY_FILE_LIMIT:
                continue
            scrubbed = self._scrub_bytes(raw, values, blobs, box)
            if scrubbed is None:
                continue
            target = dst_root / rel
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(scrubbed)
            except OSError:
                continue
            copied += 1
        return copied

    def create_from_template(self, template_id: str, name: str = "", private=False) -> dict:
        """Create a bot from a model.

        With private data: memory, discussions and the bot's own files.
        Without: configuration only. Vault secrets and coffre files are never included.
        """
        want_private = _private_flag(private)
        values, blobs, box = self._secret_material()

        def redact(text: str) -> str:
            return self._redact_text(text, values, box)

        with self.lock:
            data = self._read()
            stored = next(
                (item for item in data.get("templates") or [] if isinstance(item, dict) and item.get("id") == template_id),
                None,
            )
            if stored is None:
                raise LookupError("Ce modèle n'existe plus.")
            source = next((item for item in data["bots"] if item["id"] == stored.get("source_id")), None)
            if want_private and source is None:
                raise ValueError(
                    "Ce modèle n'a plus son bot d'origine. Choisis « sans ses données privées » pour ne reprendre que la configuration."
                )
            config = self._config_of(stored, redact)
            label = " ".join(str(name or "").split())
            if not label:
                label = (str(stored.get("name") or "Bot") + " copie").strip()
            if len(label) > 80:
                raise ValueError("Le nom est trop long : 80 caractères au plus.")
            label = _visible_name(redact(label), "Bot")[:80]
            bot_id = self._next(data, "b")
            bot = {
                "id": bot_id,
                "name": label,
                "role": config.get("role") or "",
                "color": config.get("color") if config.get("color") in COLORS else COLORS[len(data["bots"]) % len(COLORS)],
                "icon": (config.get("icon") or ICONS[len(data["bots"]) % len(ICONS)])[:4],
                "pinned": False,
                "order": len(data["bots"]),
                "memory": [],
                "home": "agents/" + bot_id,
                "skills": config.get("skills") or [],
                "instructions": config.get("instructions") or "",
                "model": config.get("model") or "",
                "hidden": False,
                "paused": False,
            }
            if config.get("routing"):
                bot["routing"] = config["routing"]
            if config.get("spend_limit") is not None:
                bot["spend_limit"] = config["spend_limit"]
            chats = 0
            if want_private and source is not None:
                bot["memory"] = [redact(str(line)) for line in (source.get("memory") or []) if str(line).strip()]
                chats = self._copy_chats(data, source["id"], bot_id, redact)
            data["bots"].append(bot)
            self._write(data)
            self._ensure_home(bot)
            files = 0
            if want_private and source is not None:
                files = self._copy_agent_files(source, bot, values, blobs, box)
            return {"bot": dict(bot), "private": want_private, "chats": chats, "files": files}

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
        skill_text = skill_catalog.prompt_block(bot.get("skills"))
        if skill_text:
            parts.append(skill_text)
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
        self._sync_graph(data, bot, project)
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

    def pause_bot(self, bot_id: str, paused: bool) -> dict:
        with self.lock:
            """Pause a bot urgently, or resume it. Its discussions and memory stay; waiting messages are kept."""
            data = self._read()
            for bot in data["bots"]:
                if bot["id"] == bot_id:
                    bot["paused"] = bool(paused)
                    if not paused:
                        # A reply that failed while the bot was paused is tried again on resume.
                        for chat in data["chats"]:
                            if chat.get("bot_id") == bot_id and chat.get("queue") == "error":
                                chat["queue"] = ""
                                chat["queue_error"] = ""
                    self._write(data)
                    return bot
            raise LookupError("Ce bot n'existe plus.")

    def bot_paused(self, bot_id: str) -> bool:
        with self.lock:
            return any(bot["id"] == bot_id and bot.get("paused") for bot in self._read()["bots"])

    def chat_paused(self, chat_id: str) -> bool:
        """True when the bot of this discussion is paused."""
        return self.bot_paused(self.bot_of_chat(chat_id))

    def waiting_chats(self, bot_id: str) -> list[str]:
        """Discussions of this bot with messages waiting for a reply and nobody answering them."""
        with self.lock:
            return [
                chat["id"] for chat in self._read()["chats"]
                if chat.get("bot_id") == bot_id and chat.get("queue") != "busy" and self._count_pending(chat)
            ]

    def unclaim(self, chat_id: str) -> None:
        """Stop answering this discussion for now. The waiting messages stay waiting."""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] == chat_id and chat.get("queue") == "busy":
                    chat["queue"] = ""
                    chat.pop("queue_since", None)
                    self._write(data)
                    return

    def pin(self, kind: str, item_id: str, pinned: bool) -> None:
        with self.lock:
            data = self._read()
            for item in data["bots"] if kind == "bot" else data["projects"] if kind == "project" else data["chats"]:
                if item["id"] == item_id:
                    item["pinned"] = pinned
                    if kind == "chat":
                        # Pinned discussions keep the order in which they were pinned.
                        item["pinned_at"] = time.time() if pinned else 0
            self._write(data)

    def star(self, kind: str, item_id: str, starred: bool, actor: str = OWNER) -> None:
        """Star is a favourite used to filter. It never changes the order of the list."""
        actor = self.identity(actor)
        with self.lock:
            data = self._read()
            if kind == "chat":
                for chat in data["chats"]:
                    if chat["id"] == item_id:
                        chat["starred"] = bool(starred)
            elif kind == "project":
                for project in data["projects"]:
                    if project["id"] == item_id:
                        stars = dict(project.get("stars") or {})
                        if starred:
                            stars[actor] = True
                        else:
                            stars.pop(actor, None)
                        project["stars"] = stars
            else:
                raise ValueError("On met une étoile sur une discussion ou un projet.")
            self._write(data)

    MARKERS = ("en cours", "en attente", "bloqué", "à relire", "terminé")

    def set_marker(self, project_id: str, marker: str) -> str:
        """Follow-up marker of a project: one of MARKERS, or empty to clear it."""
        marker = " ".join(str(marker or "").split()).lower()
        if marker and marker not in self.MARKERS:
            raise ValueError("Marqueur inconnu.")
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            project["marker"] = marker
            self._write(data)
            return marker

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

    def remember(self, bot_id: str, text: str, kind: str = "fact") -> list[str]:
        """Keep a note on the bot. A fact also stays in the list the model already receives.

        Every note becomes a node of the bot's graph. The same text twice is one node, heavier.
        """
        kind = str(kind or "fact").strip().lower()
        if kind not in KINDS:
            raise ValueError("Type de mémoire inconnu.")
        with self.lock:
            data = self._read()
            memory: list[str] = []
            found = None
            clean = text.strip()
            for bot in data["bots"]:
                if bot["id"] == bot_id:
                    found = bot
                    if clean and kind == "fact":
                        bot["memory"].append(clean)
                    memory = list(bot.get("memory") or [])
            if found is not None and clean:
                if kind == "fact":
                    self._write(data)
                self._memory_of(found).add_node(kind, clean)
            return memory

    def _memory_of(self, bot: dict) -> Memory:
        self._ensure_home(bot)
        return Memory(self.path.parent / bot["home"] / "memory")

    def _project_graph(self, project_id: str) -> Memory:
        if not project_id or len(project_id) > 40 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in project_id):
            raise LookupError("Ce projet n'existe plus.")
        return Memory(self.path.parent / "graphs" / ("project-" + project_id))

    def _bots_in_project(self, data: dict, project_id: str) -> list[dict]:
        ids = {chat.get("bot_id") for chat in data["chats"] if chat.get("project_id") == project_id}
        return [bot for bot in data["bots"] if bot["id"] in ids]

    def _sync_graph(self, data: dict, bot: dict, project: dict | None = None) -> None:
        """The bot's notes, and the project facts of projects it already works in, are nodes."""
        items: list[tuple[str, str]] = []
        for line in bot.get("memory") or []:
            text = str(line).strip()
            if text:
                items.append(("fact", text))
        wanted: list[str] = []
        if project is not None and project.get("id"):
            wanted.append(str(project["id"]))
        for chat in data["chats"]:
            if chat.get("bot_id") != bot["id"] or not chat.get("project_id"):
                continue
            project_id = str(chat["project_id"])
            if project_id not in wanted:
                wanted.append(project_id)
        for project_id in wanted:
            row = project if project is not None and str(project.get("id")) == project_id else None
            if row is None:
                row = next((item for item in data["projects"] if item["id"] == project_id), None)
            if row is None:
                continue
            project_items = [("project", str(line).strip()) for line in row.get("memory") or [] if str(line).strip()]
            items.extend(project_items)
            if project_items:
                self._project_graph(project_id).ensure_nodes(project_items)
        graph_file = self.path.parent / bot["home"] / "memory" / "graph.json"
        if not items and not graph_file.is_file():
            return
        mem = self._memory_of(bot)
        if items:
            mem.ensure_nodes(items)

    def _remember_project_fact(self, data: dict, project_id: str, text: str) -> None:
        self._project_graph(project_id).add_node("project", text)
        for bot in self._bots_in_project(data, project_id):
            self._memory_of(bot).add_node("project", text)

    def _forget_project_fact(self, data: dict, text: str) -> None:
        key = text_key(text)
        for project in data["projects"]:
            if any(text_key(line) == key for line in project.get("memory") or []):
                continue
            path = self.path.parent / "graphs" / ("project-" + str(project["id"])) / "graph.json"
            if path.is_file():
                Memory(path.parent).remove_kind_text("project", text)
        for bot in data["bots"]:
            path = self.path.parent / str(bot.get("home") or "") / "memory" / "graph.json"
            if path.is_file():
                Memory(path.parent).remove_kind_text("project", text)

    def memory_view(self, bot_id: str) -> dict:
        with self.lock:
            data = self._read()
            bot = next((item for item in data["bots"] if item["id"] == bot_id), None)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            self._sync_graph(data, bot)
            mem = self._memory_of(bot)
            return {"graph": mem.graph(), "memory": list(bot.get("memory") or [])}

    def forget_memory_node(self, bot_id: str, node_id: str) -> dict:
        """Remove one node and its links. A fact leaves the bot list; a project fact leaves the project."""
        with self.lock:
            data = self._read()
            bot = next((item for item in data["bots"] if item["id"] == bot_id), None)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            mem = self._memory_of(bot)
            node = mem.node(node_id)
            if node is None:
                raise LookupError("Ce fait n'existe plus.")
            mem.remove_node(node_id)
            key = text_key(node["text"])
            changed = False
            if node["kind"] == "fact":
                kept = [line for line in bot.get("memory") or [] if text_key(line) != key]
                if kept != list(bot.get("memory") or []):
                    bot["memory"] = kept
                    changed = True
            if node["kind"] == "project":
                for project in data["projects"]:
                    kept = [line for line in project.get("memory") or [] if text_key(line) != key]
                    if kept != list(project.get("memory") or []):
                        project["memory"] = kept
                        changed = True
                self._forget_project_fact(data, node["text"])
            if changed:
                self._write(data)
            return {"graph": mem.graph(), "memory": list(bot.get("memory") or [])}

    def link_memory(self, bot_id: str, source: str, target: str, rel: str) -> dict:
        with self.lock:
            data = self._read()
            bot = next((item for item in data["bots"] if item["id"] == bot_id), None)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            mem = self._memory_of(bot)
            if not mem.link(str(source or ""), str(target or ""), rel):
                raise ValueError("Ces deux éléments ne peuvent pas être liés.")
            return {"graph": mem.graph(), "memory": list(bot.get("memory") or [])}

    def unlink_memory(self, bot_id: str, source: str, target: str, rel: str) -> dict:
        with self.lock:
            data = self._read()
            bot = next((item for item in data["bots"] if item["id"] == bot_id), None)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            mem = self._memory_of(bot)
            if mem.node(str(source or "")) is None or mem.node(str(target or "")) is None:
                raise LookupError("Ce fait n'existe plus.")
            mem.unlink(str(source or ""), str(target or ""), rel)
            return {"graph": mem.graph(), "memory": list(bot.get("memory") or [])}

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
        return bool(member and project_role(member) == "owner")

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

    def invited_email(self, email: str) -> bool:
        """True when this email was invited on at least one project and is not the owner."""
        key = member_key(email)
        if not key or "@" not in key or self.identity(key) == OWNER:
            return False
        data = self._read()
        return any(self._member(project, key) is not None for project in data["projects"])

    def invite_member(self, token: str) -> str | None:
        """The member id a personal invitation link opens, or None if the link is unknown or revoked."""
        token = str(token or "").strip()
        if not token:
            return None
        data = self._read()
        for project in data["projects"]:
            for member in project.get("members") or []:
                if member.get("invite_token") and secrets.compare_digest(str(member["invite_token"]), token):
                    return member["id"]
        return None

    def open_invite_session(self, token: str) -> str | None:
        """Turn a valid invitation link into a session kept on disk, so it survives a restart."""
        with self.lock:
            member_id = self.invite_member(token)
            if member_id is None:
                return None
            data = self._read()
            session = secrets.token_urlsafe(32)
            data.setdefault("invite_sessions", {})[session] = {"member_id": member_id, "invite": token}
            # keep the project id so a rejection can drop this session
            opened = None
            for project in data["projects"]:
                for member in project.get("members") or []:
                    if member.get("id") == member_id and member.get("invite_token") == token:
                        data["invite_sessions"][session]["project_id"] = project["id"]
                        opened = (project, member)
            self._write(data)
            if opened:
                self._log_invite(data, opened[0], member_id, "accept", opened[1], how="lien")
            return session

    def invite_session_member(self, session: str) -> str | None:
        session = str(session or "")
        if not session:
            return None
        data = self._read()
        saved = (data.get("invite_sessions") or {}).get(session)
        if not saved:
            return None
        member_id = saved.get("member_id")
        project_id = saved.get("project_id")
        project = next((p for p in data["projects"] if p["id"] == project_id), None)
        member = self._member(project, member_id) if project else None
        if member is None or member.get("invite_token") != saved.get("invite"):
            return None
        return member_id

    def close_invite_session(self, session: str) -> None:
        with self.lock:
            data = self._read()
            sessions = data.get("invite_sessions") or {}
            if session in sessions:
                sessions.pop(session, None)
                data["invite_sessions"] = sessions
                self._write(data)

    def invite(self, project_id: str, actor: str, who: str) -> dict:
        """Record an invitation inside the app. Nothing is sent to the person."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            actor = self.identity(actor)
            me = self._member(project, actor)
            if me is None or project_role(me) not in ("owner", MANAGER):
                raise PermissionError("Seuls le propriétaire et les managers du projet peuvent inviter.")
            label = " ".join(str(who or "").split())
            if not label:
                raise ValueError("Écris un nom ou un email.")
            if len(label) > 80:
                raise ValueError("Le nom est trop long : 80 caractères au plus.")
            key = self.identity(label)
            if self._member(project, key):
                raise ValueError("Cette personne est déjà dans le projet.")
            member = {"id": key, "name": label, "role": "member", "status": "invité", "invited_at": int(time.time())}
            # A personal link opens the access of a person invited by name: their sign-in
            # is not an email we could recognise. An email invitation is recognised at sign-in.
            if "@" not in key:
                member["invite_token"] = secrets.token_urlsafe(18)
            project["members"].append(member)
            self._write(data)
            self._log_invite(data, project, actor, "create", member)
            return dict(member)

    def remove_member(self, project_id: str, actor: str, member_id: str) -> None:
        """Reject an invited person. The owner cannot be removed. Their private chats stay on disk, out of reach."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            me = self._member(project, self.identity(actor))
            target = self._member(project, member_id if member_id == OWNER else member_key(member_id))
            # Nobody rejects the owner, whoever asks: checked before the actor's own rights.
            if target is not None and project_role(target) == "owner":
                raise PermissionError("Le propriétaire du projet ne peut pas être rejeté.")
            # Only the owner rejects. A manager invites, but does not reject anyone (conservative choice).
            if me is None or project_role(me) != "owner":
                raise PermissionError("Seul le propriétaire du projet peut rejeter quelqu'un.")
            if target is None:
                raise LookupError("Cette personne n'est pas dans le projet.")
            project["members"] = [m for m in project["members"] if m["id"] != target["id"]]
            sessions = data.get("invite_sessions") or {}
            data["invite_sessions"] = {
                token: who for token, who in sessions.items()
                if not (who.get("project_id") == project_id and who.get("member_id") == target["id"])
            }
            self._write(data)
            self._log_invite(data, project, self.identity(actor), "reject", target)

    def set_member_role(self, project_id: str, actor: str, member_id: str, role: str) -> dict:
        """The owner makes a member Manager or Collaborator. Nobody else changes roles, and nobody changes the owner's."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            me = self._member(project, self.identity(actor))
            target = self._member(project, member_id if member_id == OWNER else member_key(member_id))
            if target is not None and project_role(target) == "owner":
                raise PermissionError("Le rôle du propriétaire ne peut pas être changé.")
            if me is None or project_role(me) != "owner":
                raise PermissionError("Seul le propriétaire du projet peut changer les rôles.")
            if target is None:
                raise LookupError("Cette personne n'est pas dans le projet.")
            wanted = member_key(role)
            if wanted == "member":
                wanted = COLLABORATOR
            if wanted not in (MANAGER, COLLABORATOR):
                raise ValueError("Le rôle doit être Manager ou Collaborateur.")
            before = project_role(target)
            target["role"] = wanted
            self._write(data)
            self._log_invite(data, project, self.identity(actor), "role", target, role_before=before, role_after=wanted)
            return dict(target)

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
                self._remember_project_fact(data, project_id, clean)
            return project["memory"]

    def remove_project_memory(self, project_id: str, actor: str, index: int) -> list[str]:
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            if self._member(project, self.identity(actor)) is None:
                raise PermissionError("Tu n'es pas membre de ce projet.")
            if not 0 <= index < len(project["memory"]):
                raise LookupError("Cette ligne n'existe plus.")
            removed = str(project["memory"].pop(index))
            self._write(data)
            self._forget_project_fact(data, removed)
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
                    self._log_invite(data, project, actor, "open", member, how="projet")
            for chat in reversed(data["chats"]):
                if (
                    chat.get("member") == actor
                    and chat.get("bot_id") == bot_id
                    and (chat.get("project_id") or "") == (project_id or "")
                    and not chat.get("messages")
                    and not chat.get("draft")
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
            if m.get("role") in ("user", "assistant") and not m.get("held")
        ]

    # ---- Hors ligne : messages gardés, réponses sur l'appareil, améliorations ----

    def add_held(self, chat_id: str, text: str, offline_id: str) -> None:
        """Mode « Demander avant d'envoyer » : the message is kept in its discussion, not sent yet."""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                chat["messages"].append({"role": "user", "text": text, "held": True, "offline_id": offline_id})
                chat["updated_at"] = int(time.time())
                if not chat["title"]:
                    chat["title"] = text[:48]
            self._write(data)

    def add_device_reply(self, chat_id: str, text: str, reply: str, model: str, offline_id: str, improve: bool) -> None:
        """Modes « Répondre seulement ici » and « améliorer au retour » : the message and the answer given on the device."""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                chat["messages"].append({"role": "user", "text": text, "offline_id": offline_id})
                answer = {"role": "assistant", "text": reply, "device": True, "offline_id": offline_id}
                if model:
                    answer["model"] = model
                if improve:
                    answer["improve"] = "waiting"
                chat["messages"].append(answer)
                chat["updated_at"] = int(time.time())
                if not chat["title"]:
                    chat["title"] = text[:48]
            self._write(data)

    def held_context(self, chat_id: str, offline_id: str) -> list[dict]:
        """The discussion as it was before this kept message (kept messages are not sent yet, so left out)."""
        chat = self.chat(chat_id)
        if chat is None:
            return []
        out = []
        for m in chat.get("messages", []):
            if m.get("offline_id") == offline_id:
                break
            if m.get("held") or m.get("pending"):
                continue
            if m.get("role") in ("user", "assistant"):
                out.append({"role": m["role"], "text": m.get("text", "")})
        return out

    def release_held(self, chat_id: str, offline_ids: list[str]) -> int:
        """« Envoyer » : kept messages become normal messages waiting for the reply, answered together."""
        released = 0
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                for m in chat["messages"]:
                    if m.get("held") and m.get("offline_id") in offline_ids:
                        m.pop("held", None)
                        m["pending"] = True
                        released += 1
                if released:
                    chat["updated_at"] = int(time.time())
                    if chat.get("queue") == "error":
                        chat["queue"] = ""
                        chat["queue_error"] = ""
            if released:
                self._write(data)
        return released

    def drop_held(self, chat_id: str, offline_ids: list[str]) -> int:
        """« Ne pas envoyer » : kept messages are removed from their discussion."""
        dropped = 0
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                before = len(chat["messages"])
                chat["messages"] = [
                    m for m in chat["messages"]
                    if not (m.get("held") and m.get("offline_id") in offline_ids)
                ]
                dropped = before - len(chat["messages"])
                if dropped and not chat["messages"] and chat.get("title") and not chat.get("draft"):
                    chat["title"] = ""
            if dropped:
                self._write(data)
        return dropped

    def apply_improvement(self, chat_id: str, offline_id: str, cloud_reply: str, model: str = "") -> str:
        """Put the online answer in place of the answer given on the device, keeping the first one as « avant ».

        Returns "changed", "same" or "" when the answer on the device is not in this discussion.
        """
        result = ""
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                for m in chat["messages"]:
                    if m.get("role") != "assistant" or m.get("offline_id") != offline_id or not m.get("device"):
                        continue
                    local = str(m.get("text", ""))
                    if cloud_reply.strip() and cloud_reply.strip() != local.strip():
                        m["before"] = local
                        m["text"] = cloud_reply
                        m["improve"] = "changed"
                        if model:
                            m["model"] = model
                        else:
                            m.pop("model", None)
                        chat["unread"] = True
                        self._notice(data, {
                            "kind": "chat",
                            "title": chat["title"] or "AlwaysBot",
                            "text": "Réponse améliorée : " + cloud_reply[:120],
                            "chat_id": chat_id,
                            "unread": True,
                        })
                        result = "changed"
                    else:
                        m["improve"] = "same"
                        result = "same"
                    chat["updated_at"] = int(time.time())
            if result:
                self._write(data)
        return result

    def add_message(self, chat_id: str, role: str, text: str, model: str = "", steps=None) -> None:
        with self.lock:
            self._add_message(chat_id, role, text, model, steps)

    def _add_message(self, chat_id: str, role: str, text: str, model: str = "", steps=None) -> None:
        data = self._read()
        for chat in data["chats"]:
            if chat["id"] != chat_id:
                continue
            message = {"role": role, "text": text}
            if role == "assistant" and model:
                message["model"] = model
            if role == "assistant" and steps:
                message["steps"] = [dict(s) for s in steps]
            chat["messages"].append(message)
            chat["updated_at"] = int(time.time())
            if not chat["title"] and role == "user":
                chat["title"] = text[:48]
            chat["unread"] = role == "assistant"
            if role == "assistant":
                self._notice(data, {
                    "kind": "chat",
                    "title": chat["title"] or "AlwaysBot",
                    "text": text[:140],
                    "chat_id": chat_id,
                    "unread": True,
                })
        self._write(data)


    def _notice(self, data: dict, notice: dict) -> None:
        """Keep a reply for notifications. Each notice gets its own number, so a page can tell new replies apart."""
        data["notice_seq"] = int(data.get("notice_seq") or 0) + 1
        notice["id"] = "n" + str(data["notice_seq"])
        notice["at"] = int(time.time())
        data.setdefault("notices", []).append(notice)
        data["notices"] = data["notices"][-60:]

    @staticmethod
    def _split_pending(chat: dict) -> tuple[list[dict], list[dict]]:
        """Messages already answered, then the user messages still waiting for a reply."""
        messages = chat.get("messages", [])
        cut = len(messages)
        while cut > 0:
            message = messages[cut - 1]
            if message.get("held"):
                cut -= 1  # kept offline, not sent yet: does not hide the waiting messages before it
                continue
            if message.get("role") == "user" and message.get("pending"):
                cut -= 1
            else:
                break
        return messages[:cut], [m for m in messages[cut:] if not m.get("held")]

    @staticmethod
    def _count_pending(chat: dict) -> int:
        return sum(1 for m in Studio._split_pending(chat)[1] if m.get("pending"))

    @staticmethod
    def _public(chat: dict) -> dict:
        out = dict(chat)
        out.pop("queue_error", None)
        out.pop("queue_since", None)
        out["messages"] = [dict(m) for m in chat.get("messages", [])]
        out["queue"] = {
            "state": chat.get("queue") or "",
            "error": chat.get("queue_error") or "",
            "pending": Studio._count_pending(chat),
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
                    if any(bot["id"] == chat.get("bot_id") and bot.get("paused") for bot in data["bots"]):
                        return False
                    if not self._count_pending(chat):
                        return False
                    chat["queue"] = "busy"
                    chat["queue_since"] = time.time()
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
                if m.get("role") in ("user", "assistant") and not m.get("held")
            ]
            return history, [str(m.get("text", "")) for m in pending]

    def finish_batch(self, chat_id: str, count: int, reply: str, model: str = "", steps=None) -> bool:
        """Write the single reply if no new message arrived since the batch was read.

        Returns True when the reply was written, False when newer messages joined the batch.
        """
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                pending = self._split_pending(chat)[1]
                if any(bot["id"] == chat.get("bot_id") and bot.get("paused") for bot in data["bots"]):
                    # The bot was paused while the model was answering: the reply is dropped, the messages stay waiting.
                    if chat.get("queue") == "busy":
                        chat["queue"] = ""
                        chat.pop("queue_since", None)
                        self._write(data)
                    return False
                if len(pending) != count:
                    return False
                for message in pending:
                    message.pop("pending", None)
                message = {"role": "assistant", "text": reply}
                if model:
                    message["model"] = model
                if steps:
                    message["steps"] = [dict(s) for s in steps]
                chat["messages"].append(message)
                chat["updated_at"] = int(time.time())
                chat["unread"] = True
                chat["queue"] = ""
                chat["queue_error"] = ""
                chat.pop("queue_since", None)
                self._notice(data, {
                    "kind": "chat",
                    "title": chat["title"] or "AlwaysBot",
                    "text": reply[:140],
                    "chat_id": chat_id,
                    "unread": True,
                })
                bot = next((item for item in data["bots"] if item["id"] == chat.get("bot_id")), None)
                if bot is not None:
                    self._after_success(data, bot, steps, time.time())
                self._write(data)
                return True
            return True

    def fail_batch(self, chat_id: str, error: str, kind: str = "model", immediate: bool = False) -> None:
        """The model could not answer. The waiting messages stay, shown with the error.

        Repeated failures of the same kind mark the bot down. A paused bot is not a failure.
        """
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] != chat_id:
                    continue
                bot = next((item for item in data["bots"] if item["id"] == chat.get("bot_id")), None)
                if bot is not None and bot.get("paused"):
                    # Paused meanwhile: no error shown, the messages simply wait for the resume.
                    if chat.get("queue") == "busy":
                        chat["queue"] = ""
                        chat.pop("queue_since", None)
                    break
                chat["queue"] = "error"
                chat["queue_error"] = error
                chat.pop("queue_since", None)
                if bot is not None:
                    self._after_failure(data, bot, kind, immediate, time.time())
                break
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
                    chat.pop("queue_since", None)
                    changed = True
                if chat.get("queue") != "error" and self._count_pending(chat):
                    waiting.append(chat["id"])
            if changed:
                self._write(data)
        return waiting

    def queue_states(self) -> dict:
        with self.lock:
            states = {}
            for chat in self._read()["chats"]:
                pending = self._count_pending(chat)
                if pending or chat.get("queue"):
                    states[chat["id"]] = {"state": chat.get("queue") or "", "pending": pending}
            return states

    # ---- Diagnostic : un bot en panne est signalé, un autre peut le relancer ----

    def _bot(self, data: dict, bot_id: str) -> dict | None:
        return next((bot for bot in data["bots"] if bot["id"] == bot_id), None)

    def _eligible(self, bot: dict | None) -> bool:
        """A paused or hidden bot is not a failure, and is not repaired as one."""
        return bool(bot) and not bot.get("paused") and not bot.get("hidden")

    def _person_name(self, data: dict, actor: str) -> str:
        actor = self.identity(actor)
        if actor == OWNER:
            return "le propriétaire"
        for project in data.get("projects") or []:
            member = self._member(project, actor)
            if member and member.get("name"):
                return str(member["name"])
        return "un manager"

    def can_repair(self, actor: str) -> bool:
        """The owner, and a manager of a project, can restart a bot. A collaborator cannot."""
        actor = self.identity(actor)
        if actor == OWNER:
            return True
        data = self._read()
        for project in data.get("projects") or []:
            if project_role(self._member(project, actor)) in ("owner", MANAGER):
                return True
        return False

    def _signal(self, data: dict, bot: dict, health: dict) -> None:
        self._notice(data, {
            "kind": "fault",
            "bot_id": bot["id"],
            "title": (bot.get("name") or "Un bot") + " est en panne",
            "text": str(health.get("reason") or ""),
            "unread": True,
        })

    def _after_failure(self, data: dict, bot: dict, kind: str, immediate: bool, now: float) -> None:
        """Count a failure already held in `data`. Does not read or write the file."""
        if not self._eligible(bot):
            return
        health = load_health(bot.get("health"))
        if note_failure(health, kind, now, immediate=immediate):
            self._signal(data, bot, health)
        bot["health"] = health

    def _after_success(self, data: dict, bot: dict, steps, now: float) -> None:
        """A reply finished. Tool errors in a row can still mark the bot down; a real answer clears the incident."""
        if not self._eligible(bot):
            return
        health = load_health(bot.get("health"))
        failed = trailing_tool_failures(steps)
        if steps:
            health["tool_streak"] = failed
        if failed >= TOOL_LIMIT:
            if mark_down(health, "tools", now):
                self._signal(data, bot, health)
            bot["health"] = health
            return
        # One chat still busy for too long stays a stuck bot. An answer clears the other failures.
        if health.get("down") and health.get("kind") in ("stuck", "inconsistent") and self._any_busy(data, bot["id"]):
            health["streak"] = 0
            bot["health"] = health
            return
        heal(health)
        bot["health"] = health

    def _any_busy(self, data: dict, bot_id: str) -> bool:
        for chat in data["chats"]:
            if chat.get("bot_id") == bot_id and chat.get("queue") == "busy":
                return True
        for room in (data.get("rooms") or {}).values():
            for root in room.get("messages") or []:
                if any(job.get("bot_id") == bot_id and job.get("busy") for job in root.get("waiting") or []):
                    return True
        return False

    def _release_bot(self, data: dict, bot_id: str) -> None:
        """Free a stuck generation and clear the error flag. Messages, memory and instructions stay."""
        for chat in data["chats"]:
            if chat.get("bot_id") != bot_id:
                continue
            if chat.get("queue") in ("busy", "error"):
                chat["queue"] = ""
                chat["queue_error"] = ""
            chat.pop("queue_since", None)
        for room in (data.get("rooms") or {}).values():
            for root in room.get("messages") or []:
                for job in root.get("waiting") or []:
                    if job.get("bot_id") == bot_id and job.get("busy"):
                        job["busy"] = False
                        job.pop("busy_since", None)

    def _wake_for(self, data: dict, bot_id: str) -> tuple[list[str], list[tuple[str, str]]]:
        chats = [
            chat["id"] for chat in data["chats"]
            if chat.get("bot_id") == bot_id and chat.get("queue") != "busy" and self._count_pending(chat)
        ]
        rooms = []
        for project_id, room in (data.get("rooms") or {}).items():
            for root in room.get("messages") or []:
                if any(job.get("bot_id") == bot_id and not job.get("busy") for job in root.get("waiting") or []):
                    rooms.append((project_id, root["id"]))
        return chats, rooms

    def _healthy_peer(self, data: dict, bot_id: str) -> dict | None:
        """Another bot that is not paused, hidden or down. The down bot does not restart itself."""
        peers = []
        for other in data["bots"]:
            if other["id"] == bot_id or not self._eligible(other):
                continue
            if load_health(other.get("health")).get("down"):
                continue
            peers.append(other)
        if not peers:
            return None
        peers.sort(key=lambda bot: (bot.get("order", 0), bot["id"]))
        return peers[0]

    def _maybe_auto_repair(self, data: dict, bot: dict, now: float) -> bool:
        """A healthy bot restarts this one, up to MAX_RESTARTS times for the same incident."""
        if not self._eligible(bot):
            return False
        health = load_health(bot.get("health"))
        if not health.get("down"):
            return False
        if health.get("gave_up") or int(health.get("attempts") or 0) >= MAX_RESTARTS:
            if not health.get("gave_up"):
                health["gave_up"] = True
                kind = health.get("kind") if health.get("kind") in REASONS else "model"
                health["reason"] = REASONS[kind] + " " + GAVE_UP
                bot["health"] = health
                return True
            return False
        peer = self._healthy_peer(data, bot["id"])
        if peer is None:
            return False
        self._release_bot(data, bot["id"])
        health["attempts"] = int(health.get("attempts") or 0) + 1
        health["down"] = False
        health["streak"] = 0
        health["tool_streak"] = 0
        health["kind"] = ""
        health["reason"] = ""
        remember_repair(health, {
            "by": peer["name"],
            "by_id": peer["id"],
            "at": int(now),
            "ok": True,
            "note": "Relance automatique par " + peer["name"] + ". Ça a marché.",
            "actor": "",
        })
        bot["health"] = health
        chats, rooms = self._wake_for(data, bot["id"])
        self._restarts.append({"bot_id": bot["id"], "chats": chats, "rooms": rooms})
        return True

    def note_failure(self, bot_id: str, kind: str = "model", immediate: bool = False, now: float | None = None) -> None:
        """Record one failure of a bot. Paused and hidden bots are ignored."""
        now = time.time() if now is None else now
        with self.lock:
            data = self._read()
            bot = self._bot(data, bot_id)
            if bot is None:
                return
            self._after_failure(data, bot, kind, immediate, now)
            self._write(data)

    def note_success(self, bot_id: str, steps=None, now: float | None = None) -> None:
        """A reply finished. Repeated tool errors can still mark the bot down."""
        now = time.time() if now is None else now
        with self.lock:
            data = self._read()
            bot = self._bot(data, bot_id)
            if bot is None:
                return
            self._after_success(data, bot, steps, now)
            self._write(data)

    def note_tools(self, bot_id: str, steps, now: float | None = None) -> None:
        """The tools of one reply. Three failures in a row, with no success in between, mark the bot down."""
        self.note_success(bot_id, steps, now)

    def _scan_bot(self, data: dict, bot: dict, now: float, stuck_after: float) -> tuple[str, bool]:
        """Return a stuck or inconsistent kind, and whether a timestamp was written."""
        dirty = False
        inconsistent = False
        stuck = False
        grace = min(float(stuck_after), INCONSISTENT_AFTER)
        for chat in data["chats"]:
            if chat.get("bot_id") != bot["id"] or chat.get("queue") != "busy":
                continue
            since = chat.get("queue_since")
            if not since:
                chat["queue_since"] = now
                since = now
                dirty = True
            age = now - float(since)
            if not self._count_pending(chat):
                if age >= grace:
                    inconsistent = True
            elif age >= stuck_after:
                stuck = True
        for room in (data.get("rooms") or {}).values():
            for root in room.get("messages") or []:
                for job in root.get("waiting") or []:
                    if job.get("bot_id") != bot["id"] or not job.get("busy"):
                        continue
                    since = job.get("busy_since")
                    if not since:
                        job["busy_since"] = now
                        dirty = True
                        continue
                    if now - float(since) >= stuck_after:
                        stuck = True
        if inconsistent:
            return "inconsistent", True
        if stuck:
            return "stuck", True
        return "", dirty

    def diagnose(self, now: float | None = None, stuck_after: float | None = None, repair: bool = True) -> None:
        """Find stuck or inconsistent bots, then let a healthy bot restart whoever is down."""
        now = time.time() if now is None else now
        stuck_after = resolve_stuck_after(stuck_after)
        with self.lock:
            data = self._read()
            changed = False
            # Repair only a bot that was already down. One just found stays visible until the next pass.
            already_down = {
                bot["id"] for bot in data["bots"]
                if self._eligible(bot) and load_health(bot.get("health")).get("down")
            }
            for bot in data["bots"]:
                if not self._eligible(bot):
                    continue
                kind, dirty = self._scan_bot(data, bot, now, stuck_after)
                changed = changed or dirty
                if not kind:
                    continue
                health = load_health(bot.get("health"))
                if mark_down(health, kind, now):
                    self._signal(data, bot, health)
                bot["health"] = health
                changed = True
            if repair:
                for bot in data["bots"]:
                    if bot["id"] in already_down and self._maybe_auto_repair(data, bot, now):
                        changed = True
            if changed:
                self._write(data)

    def drain_restarts(self) -> list[dict]:
        """Chats and room threads a repair just freed, so they can be answered again."""
        with self.lock:
            items = self._restarts
            self._restarts = []
            return items

    def fault_of(self, bot_id: str, now: float | None = None) -> dict | None:
        """The failure shown for this bot, or None when it is healthy, paused or hidden."""
        with self.lock:
            bot = self._bot(self._read(), bot_id)
            if not self._eligible(bot):
                return None
            return public_fault(load_health(bot.get("health")))

    def bot_health(self, bot_id: str) -> dict:
        with self.lock:
            bot = self._bot(self._read(), bot_id)
            return load_health(bot.get("health") if bot else None)

    def restart(self, bot_id: str, actor: str, now: float | None = None) -> dict:
        """A person restarts a down bot, through another healthy bot or through the service.

        Discussions, memory and instructions stay. The result says who did it and whether it worked.
        """
        if not self.can_repair(actor):
            raise PermissionError("Seul le propriétaire ou un manager peut relancer un bot.")
        now = time.time() if now is None else now
        with self.lock:
            data = self._read()
            bot = self._bot(data, bot_id)
            if bot is None:
                raise LookupError("Ce bot n'existe plus.")
            if bot.get("paused"):
                return {"ok": False, "error": "Ce bot est en pause d'urgence, pas en panne.", "by": "", "fault": None}
            if bot.get("hidden"):
                return {"ok": False, "error": "Ce bot est caché, pas en panne.", "by": "", "fault": None}
            health = load_health(bot.get("health"))
            blocked = self._any_busy(data, bot_id) or any(
                chat.get("bot_id") == bot_id and chat.get("queue") == "error" for chat in data["chats"]
            )
            if not health.get("down") and not blocked:
                return {"ok": False, "error": "Ce bot n'est pas en panne.", "by": "", "fault": None}
            peer = self._healthy_peer(data, bot_id)
            by = peer["name"] if peer else "le service"
            by_id = peer["id"] if peer else ""
            who = self._person_name(data, actor)
            self._release_bot(data, bot_id)
            still = self._any_busy(data, bot_id) or any(
                chat.get("bot_id") == bot_id and chat.get("queue") == "error" for chat in data["chats"]
            )
            ok = not still
            note = (
                "Relancé par " + by + ", à la demande de " + who + ". " + ("Ça a marché." if ok else "Ça n'a pas marché.")
            )
            remember_repair(health, {
                "by": by,
                "by_id": by_id,
                "at": int(now),
                "ok": ok,
                "note": note,
                "actor": self.identity(actor),
            })
            if ok:
                # A person asking closes the incident. The next failure, if any, starts a new one.
                repairs = list(health.get("repairs") or [])
                heal(health)
                health["repairs"] = repairs[-8:]
            else:
                health["down"] = True
                health["attempts"] = int(health.get("attempts") or 0) + 1
                if health["attempts"] >= MAX_RESTARTS:
                    health["gave_up"] = True
                kind = health.get("kind") if health.get("kind") in REASONS else "model"
                health["kind"] = kind
                if not health.get("since"):
                    health["since"] = int(now)
                health["reason"] = REASONS[kind] + (" " + GAVE_UP if health.get("gave_up") else "")
                if not health.get("reason").strip():
                    health["reason"] = "La relance n'a pas marché. Le bot est toujours en panne."
            bot["health"] = health
            self._write(data)
            chats, rooms = self._wake_for(data, bot_id) if ok else ([], [])
            fault = None if ok or not self._eligible(bot) else public_fault(health)
            return {
                "ok": ok,
                "by": by,
                "error": "" if ok else note,
                "fault": fault,
                "chats": chats,
                "rooms": rooms,
                "note": note,
            }

    # ---- Brouillon avant envoi, ou envoi direct, au choix ----------------

    def send_mode(self, actor: str = OWNER) -> str:
        """This person's choice: "direct" (sent right away) or "draft" (kept as a draft first)."""
        modes = self._read().get("send_modes") or {}
        mode = modes.get(self.identity(actor))
        return mode if mode in ("direct", "draft") else "direct"

    def set_send_mode(self, actor: str, mode: str) -> str:
        mode = str(mode or "").strip().lower()
        if mode not in ("direct", "draft"):
            raise ValueError("Choisis « Envoi direct » ou « Brouillon avant envoi ».")
        with self.lock:
            data = self._read()
            data["send_modes"][self.identity(actor)] = mode
            self._write(data)
        return mode

    def _draft_chat(self, data: dict, chat_id: str) -> dict:
        for chat in data["chats"]:
            if chat["id"] == chat_id:
                return chat
        raise LookupError("Cette discussion n'existe plus.")

    def set_draft(self, chat_id: str, text: str) -> dict:
        """Keep the text as this discussion's draft. Nothing is sent to the bot.
        Empty text removes the draft."""
        text = str(text or "").strip()
        with self.lock:
            data = self._read()
            chat = self._draft_chat(data, chat_id)
            if text:
                chat["draft"] = text
                chat["draft_at"] = int(time.time())
            else:
                chat.pop("draft", None)
                chat.pop("draft_at", None)
            self._write(data)
            return self._public(chat)

    def take_draft(self, chat_id: str) -> str:
        """Remove this discussion's draft and return its text ("" when there is none)."""
        with self.lock:
            data = self._read()
            chat = self._draft_chat(data, chat_id)
            text = str(chat.pop("draft", "") or "")
            chat.pop("draft_at", None)
            if text:
                self._write(data)
            return text

    def restore_draft(self, chat_id: str, text: str) -> None:
        """Put a draft back when sending it failed, unless a newer draft was written meanwhile."""
        with self.lock:
            data = self._read()
            try:
                chat = self._draft_chat(data, chat_id)
            except LookupError:
                return
            if text and not chat.get("draft"):
                chat["draft"] = text
                chat["draft_at"] = int(time.time())
                self._write(data)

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

    # ---- shared project room (Buzz-style) --------------------------------

    def _room(self, data: dict, project_id: str, actor: str) -> tuple[dict, dict, dict]:
        """The project, the member, and the project's room. Only members reach the room."""
        project = self._project(data, project_id)
        member = self._member(project, self.identity(actor))
        if member is None:
            raise PermissionError("Tu n'es pas membre de ce projet.")
        rooms = data.setdefault("rooms", {})
        room = rooms.setdefault(project_id, {"messages": []})
        room.setdefault("messages", [])
        return project, member, room

    def _room_names(self, data: dict, project: dict) -> dict:
        names = {m["id"]: m["name"] for m in project["members"]}
        names.setdefault(OWNER, "Propriétaire")
        return names

    def room_agents(self, data: dict | None = None) -> list[dict]:
        """The agents that can be mentioned in a room: every bot, hidden ones included."""
        data = data or self._read()
        bots = sorted(data["bots"], key=lambda bot: (not bot.get("pinned"), bot.get("order", 0)))
        return [
            {"id": bot["id"], "name": bot["name"], "icon": bot.get("icon") or "🤖", "color": bot.get("color") or "#444", "role": bot.get("role") or ""}
            for bot in bots
        ]

    def find_mentions(self, text: str, bots: list[dict] | None = None) -> list[str]:
        """Ids of the bots mentioned with @Name, in the order they appear, each once.

        Case and accents do not matter. A name with spaces works as it is (@Manager Chismile).
        The name must end at a word boundary, and the @ must not follow a letter (an email is not a mention).
        """
        bots = bots if bots is not None else self.room_agents()
        folded, origin = _fold(text or "")
        table = []
        for bot in bots:
            name = _fold(" ".join(str(bot.get("name") or "").split()))[0]
            if name:
                table.append((name, bot["id"]))
        table.sort(key=lambda item: len(item[0]), reverse=True)
        found: list[str] = []
        index = 0
        while True:
            at = folded.find("@", index)
            if at < 0:
                break
            index = at + 1
            if at > 0 and (folded[at - 1].isalnum() or folded[at - 1] in "._-"):
                continue
            rest = folded[at + 1:]
            for name, bot_id in table:
                if rest.startswith(name):
                    after = rest[len(name):len(name) + 1]
                    if after and (after.isalnum() or after == "_"):
                        continue
                    if bot_id not in found:
                        found.append(bot_id)
                    index = at + 1 + len(name)
                    break
        return found

    def _room_public(self, data: dict, project: dict, room: dict, actor: str) -> dict:
        names = self._room_names(data, project)
        bots = {bot["id"]: bot for bot in data["bots"]}
        me = self.identity(actor)

        def human(item: dict) -> dict:
            author = item.get("author") or OWNER
            return {
                "id": item["id"],
                "kind": "human",
                "author": author,
                "name": "Toi" if author == me else names.get(author, item.get("author_name") or author),
                "mine": author == me,
                "text": item.get("text", ""),
                "at": item.get("at", 0),
                "mentions": list(item.get("mentions") or []),
            }

        messages = []
        for message in room["messages"]:
            out = human(message)
            thread = []
            for reply in message.get("thread") or []:
                if reply.get("kind") == "agent":
                    bot = bots.get(reply.get("bot_id") or "")
                    item = {
                        "id": reply["id"],
                        "kind": "agent",
                        "bot_id": reply.get("bot_id") or "",
                        "name": bot["name"] if bot else reply.get("bot_name") or "Agent",
                        "icon": (bot.get("icon") if bot else "") or "🤖",
                        "color": (bot.get("color") if bot else "") or "#444",
                        "text": reply.get("text", ""),
                        "at": reply.get("at", 0),
                    }
                    if reply.get("model"):
                        item["model"] = reply["model"]
                    if reply.get("error"):
                        item["error"] = True
                    if reply.get("steps"):
                        item["steps"] = [dict(s) for s in reply["steps"]]
                elif reply.get("kind") == "note":
                    item = {
                        "id": reply["id"],
                        "kind": "note",
                        "name": "",
                        "text": reply.get("text", ""),
                        "at": reply.get("at", 0),
                    }
                else:
                    item = human(reply)
                if reply.get("kind") == "agent" and reply.get("handoff_from"):
                    item["handoff_from"] = (bots.get(reply["handoff_from"]) or {}).get("name") or ""
                thread.append(item)
            out["thread"] = thread
            out["waiting"] = [
                {"bot_id": w["bot_id"], "name": (bots.get(w["bot_id"]) or {}).get("name") or w.get("bot_name") or "Agent"}
                | ({"paused": True} if (bots.get(w["bot_id"]) or {}).get("paused") else {})
                for w in message.get("waiting") or []
            ]
            messages.append(out)
        return {
            "project": {"id": project["id"], "name": project["name"], "icon": project.get("icon") or "▣"},
            "members": [
                {"id": m["id"], "name": m["name"], "role": project_role(m), "status": m.get("status", "actif")}
                for m in project["members"]
            ],
            "agents": self.room_agents(data),
            "messages": messages,
            "me": me,
        }

    def mark_room_read(self, project_id: str, actor: str) -> None:
        """This person has seen the agent replies of this project's room."""
        with self.lock:
            data = self._read()
            me = self.identity(actor)
            changed = False
            for notice in data["notices"]:
                if notice.get("kind") == "room" and notice.get("project_id") == project_id and me not in notice.setdefault("seen_by", []):
                    notice["seen_by"].append(me)
                    changed = True
            if changed:
                self._write(data)

    def set_muted(self, chat_id: str, muted: bool) -> None:
        with self.lock:
            data = self._read()
            for chat in data["chats"]:
                if chat["id"] == chat_id:
                    chat["muted"] = bool(muted)
            self._write(data)

    def room_view(self, project_id: str, actor: str) -> dict:
        """The shared room of a project: same messages and threads for every member."""
        with self.lock:
            data = self._read()
            changed = project_id not in (data.get("rooms") or {})
            project, member, room = self._room(data, project_id, actor)
            data.setdefault("rooms", {})[project_id] = room
            opened = member.get("status") != "actif"
            if opened:
                member["status"] = "actif"
                changed = True
            if changed:
                self._write(data)
            if opened:
                self._log_invite(data, project, self.identity(actor), "open", member, how="projet")
            return self._room_public(data, project, room, actor)

    def _clean_room_text(self, text: str) -> str:
        clean = str(text or "").replace("\r\n", "\n").strip()
        if not clean:
            raise ValueError("Écris un message.")
        if len(clean) > 8000:
            raise ValueError("Message trop long : 8000 caractères au plus.")
        return clean

    def room_post(self, project_id: str, actor: str, text: str, parent: str = "") -> tuple[dict, list[str]]:
        """Post in the room, or in the thread of a room message when parent is given.

        Returns the room and the ids of the root messages where a mentioned agent must answer.
        """
        with self.lock:
            data = self._read()
            project, member, room = self._room(data, project_id, actor)
            clean = self._clean_room_text(text)
            actor_id = self.identity(actor)
            bots = self.room_agents(data)
            mentions = self.find_mentions(clean, bots)
            entry = {
                "id": self._next(data, "r"),
                "kind": "human",
                "author": actor_id,
                "author_name": member.get("name") or actor_id,
                "text": clean,
                "at": int(time.time()),
                "mentions": mentions,
            }
            opened = member.get("status") != "actif"
            if opened:
                member["status"] = "actif"
            pending: list[str] = []
            if parent:
                root = next((m for m in room["messages"] if m["id"] == parent), None)
                if root is None:
                    raise LookupError("Ce message n'existe plus dans la pièce.")
                root.setdefault("thread", []).append(entry)
                target = root
            else:
                entry["thread"] = []
                entry["waiting"] = []
                room["messages"].append(entry)
                target = entry
            for bot_id in mentions:
                target.setdefault("waiting", []).append({"bot_id": bot_id, "ask": entry["id"]})
            if mentions:
                pending.append(target["id"])
            data.setdefault("rooms", {})[project_id] = room
            self._write(data)
            if opened:
                self._log_invite(data, project, actor_id, "open", member, how="projet")
            return self._room_public(data, project, room, actor), pending

    def room_claim(self, project_id: str, root_id: str) -> dict | None:
        """Take the next waiting agent answer of one thread, or None when nothing waits."""
        with self.lock:
            data = self._read()
            room = (data.get("rooms") or {}).get(project_id)
            if not room:
                return None
            root = next((m for m in room["messages"] if m["id"] == root_id), None)
            if root is None:
                return None
            waiting = root.get("waiting") or []
            paused = {bot["id"] for bot in data["bots"] if bot.get("paused")}
            while waiting:
                job = next((item for item in waiting if item.get("bot_id") not in paused), None)
                if job is None:
                    return None  # only paused agents wait here: their mentions wait for the resume
                if job.get("busy"):
                    return None
                ask_id = job.get("ask") or root_id
                ask = root if ask_id == root_id else next((r for r in root.get("thread") or [] if r["id"] == ask_id), None)
                if ask is None:
                    waiting.remove(job)
                    continue
                job["busy"] = True
                job["busy_since"] = time.time()
                self._write(data)
                claimed = {"bot_id": job["bot_id"], "ask": ask_id, "root": root_id, "author": ask.get("author") or ""}
                if job.get("from"):
                    claimed["from"] = job["from"]
                    claimed["depth"] = int(job.get("depth") or 1)
                return claimed
            if "waiting" in root:
                root["waiting"] = waiting
            return None

    def room_context(self, project_id: str, root_id: str, job: dict) -> tuple[str, list[dict], str]:
        """What the mentioned agent reads: its brief, the room and the thread as history, and the question."""
        with self.lock:
            data = self._read()
            project = self._project(data, project_id)
            room = (data.get("rooms") or {}).get(project_id) or {"messages": []}
            root = next((m for m in room["messages"] if m["id"] == root_id), None)
            bot = next((b for b in data["bots"] if b["id"] == job["bot_id"]), None)
            if root is None or bot is None:
                raise LookupError("Ce fil n'existe plus.")
            self._sync_graph(data, bot, project)
            names = self._room_names(data, project)
            bots = {b["id"]: b for b in data["bots"]}

            def who(item: dict) -> str:
                if item.get("kind") == "agent":
                    other = bots.get(item.get("bot_id") or "")
                    return (other["name"] if other else item.get("bot_name") or "Agent") + " (agent)"
                return names.get(item.get("author") or OWNER, item.get("author_name") or "un membre")

            brief = ["Tu es " + bot["name"] + ", un bot AlwaysBot."]
            role = str(bot.get("role") or "").strip()
            if role:
                brief.append("Ton rôle : " + role)
            instructions = str(bot.get("instructions") or "").strip()
            if instructions:
                brief.append("Tes instructions :\n" + instructions)
            skill_text = skill_catalog.prompt_block(bot.get("skills"))
            if skill_text:
                brief.append(skill_text)
            memory = [str(m).strip() for m in bot.get("memory") or [] if str(m).strip()]
            if memory:
                brief.append("Ce que tu dois retenir :\n" + "\n".join("- " + m for m in memory))
            humans = ", ".join(m["name"] for m in project["members"])
            agents = ", ".join(b["name"] for b in data["bots"])
            brief.append(
                "Projet « " + project["name"] + " » : tu es dans la pièce commune du projet, avec ses membres (" + humans
                + ") et les agents (" + agents + "). Tout le monde dans le projet voit cette pièce et ses fils. "
                "On t'a mentionné avec @" + bot["name"] + " : réponds dans le fil de ce message, pour tout le projet. "
                "Si tu as besoin d'un autre agent, mentionne-le avec @ et son nom exact (" + agents + ") : "
                "il répondra à son tour dans le même fil. Ne te mentionne pas toi-même. "
                "Les conversations privées des membres ne sont pas dans la pièce."
            )
            if project["memory"]:
                brief.append("Mémoire commune du projet :\n" + "\n".join("- " + str(m) for m in project["memory"]))

            history: list[dict] = []
            earlier = [m for m in room["messages"] if m["id"] != root_id]
            position = next(i for i, m in enumerate(room["messages"]) if m["id"] == root_id)
            earlier = room["messages"][:position][-30:]
            if earlier:
                lines = []
                for message in earlier:
                    lines.append(who(message) + " : " + message.get("text", ""))
                    for reply in message.get("thread") or []:
                        lines.append("    ↳ " + who(reply) + " : " + reply.get("text", ""))
                history.append({"role": "user", "text": "Messages précédents de la pièce commune :\n" + "\n".join(lines)})
                history.append({"role": "assistant", "text": "Bien reçu."})
            thread = root.get("thread") or []
            ask_id = job.get("ask") or root_id
            ask = root if ask_id == root_id else next((r for r in thread if r["id"] == ask_id), root)
            before_ask = []
            for reply in thread:
                if reply["id"] == ask_id:
                    break
                before_ask.append(reply)
            opening = who(root) + " : " + root.get("text", "")
            if before_ask:
                opening += "\n\nDans le fil :\n" + "\n".join(who(r) + " : " + r.get("text", "") for r in before_ask)
            question = opening if ask is root else opening + "\n\nDans le fil, " + who(ask) + " : " + ask.get("text", "")
            return "\n\n".join(brief), history, "Fil à répondre :\n" + question

    def room_answer(self, project_id: str, root_id: str, job: dict, text: str, model: str = "", error: bool = False,
                    steps=None, fault_kind: str = "model") -> None:
        with self.lock:
            data = self._read()
            room = (data.get("rooms") or {}).get(project_id)
            if not room:
                return
            root = next((m for m in room["messages"] if m["id"] == root_id), None)
            if root is None:
                return
            bot = next((b for b in data["bots"] if b["id"] == job["bot_id"]), None)
            reply = {
                "id": self._next(data, "r"),
                "kind": "agent",
                "bot_id": job["bot_id"],
                "bot_name": bot["name"] if bot else "Agent",
                "text": text,
                "at": int(time.time()),
            }
            if model:
                reply["model"] = model
            if error:
                reply["error"] = True
            if steps and not error:
                reply["steps"] = [dict(s) for s in steps]
            root.setdefault("thread", []).append(reply)
            if job.get("from"):
                reply["handoff_from"] = job["from"]
            if not error:
                # Agent-to-agent handoff: another agent mentioned in this reply answers in the same thread.
                depth = int(job.get("depth") or 0)
                bots = self.room_agents(data)
                names = {b["id"]: b["name"] for b in bots}
                called = [b for b in self.find_mentions(text, bots) if b != job["bot_id"]]
                if called:
                    reply["mentions"] = called
                if called and depth >= ROOM_HANDOFF_LIMIT:
                    who = ", ".join(names.get(b, "Agent") for b in called)
                    root["thread"].append({
                        "id": self._next(data, "r"),
                        "kind": "note",
                        "text": "Relais entre agents arrêté après " + str(ROOM_HANDOFF_LIMIT)
                        + " passages : " + who + " n'a pas été appelé. Mentionne-le toi-même pour continuer.",
                        "at": int(time.time()),
                    })
                elif called:
                    waiting = root.setdefault("waiting", [])
                    for bot_id in called:
                        if any(w.get("bot_id") == bot_id and w.get("ask") == reply["id"] for w in waiting):
                            continue
                        waiting.append({
                            "bot_id": bot_id,
                            "ask": reply["id"],
                            "from": job["bot_id"],
                            "depth": depth + 1,
                        })
                bot_name = bot["name"] if bot else "Agent"
                project = next((p for p in data["projects"] if p["id"] == project_id), None)
                self._notice(data, {
                    "kind": "room",
                    "project_id": project_id,
                    "title": bot_name + " · # Pièce commune" + (" · " + project["name"] if project else ""),
                    "text": text[:140],
                    "seen_by": [],
                    "unread": True,
                })
            root["waiting"] = [
                w for w in root.get("waiting") or []
                if not (w.get("bot_id") == job["bot_id"] and (w.get("ask") or root_id) == job.get("ask"))
            ]
            if bot is not None:
                if error:
                    self._after_failure(data, bot, fault_kind or "model", False, time.time())
                else:
                    self._after_success(data, bot, steps, time.time())
            self._write(data)

    def room_hold(self, project_id: str, root_id: str, job: dict) -> None:
        """The agent was paused while answering: its mention stays waiting, not busy, and nothing is written."""
        with self.lock:
            data = self._read()
            room = (data.get("rooms") or {}).get(project_id) or {}
            root = next((m for m in room.get("messages") or [] if m["id"] == root_id), None)
            if root is None:
                return
            for item in root.get("waiting") or []:
                if item.get("bot_id") == job["bot_id"] and (item.get("ask") or root_id) == job.get("ask"):
                    item["busy"] = False
                    item.pop("busy_since", None)
            self._write(data)

    def room_waiting_for(self, bot_id: str) -> list[tuple[str, str]]:
        """Threads of project rooms where this bot has a mention waiting."""
        with self.lock:
            found = []
            for project_id, room in (self._read().get("rooms") or {}).items():
                for root in room.get("messages") or []:
                    if any(w.get("bot_id") == bot_id for w in root.get("waiting") or []):
                        found.append((project_id, root["id"]))
            return found

    def room_waiting(self, project_id: str, root_id: str) -> bool:
        """True when a thread has an agent answer waiting that nobody is writing yet."""
        with self.lock:
            room = (self._read().get("rooms") or {}).get(project_id) or {}
            root = next((m for m in room.get("messages") or [] if m["id"] == root_id), None)
            if not root:
                return False
            paused = {bot["id"] for bot in self._read()["bots"] if bot.get("paused")}
            return any(not w.get("busy") and w.get("bot_id") not in paused for w in root.get("waiting") or [])

    def room_release_stale(self) -> list[tuple[str, str]]:
        """After a restart, answers left busy are free again. Returns the threads still waiting."""
        waiting = []
        with self.lock:
            data = self._read()
            changed = False
            for project_id, room in (data.get("rooms") or {}).items():
                for root in room.get("messages") or []:
                    for job in root.get("waiting") or []:
                        if job.get("busy"):
                            job["busy"] = False
                            job.pop("busy_since", None)
                            changed = True
                    if root.get("waiting"):
                        waiting.append((project_id, root["id"]))
            if changed:
                self._write(data)
        return waiting

    # ---- Routines : each routine writes in its own discussion of the bot ----

    def routine_chat(self, bot_id: str, chat_id: str, title: str) -> str:
        """The discussion where a routine posts its passages, created once for the owner of the bot."""
        with self.lock:
            data = self._read()
            if chat_id and any(c["id"] == chat_id and c.get("bot_id") == bot_id for c in data["chats"]):
                for chat in data["chats"]:
                    if chat["id"] == chat_id and chat.get("title") != title:
                        chat["title"] = title
                        self._write(data)
                return chat_id
            if not any(bot["id"] == bot_id for bot in data["bots"]):
                raise LookupError("Ce bot n'existe plus.")
            chat = {
                "id": self._next(data, "c"),
                "bot_id": bot_id,
                "project_id": "",
                "member": OWNER,
                "title": title,
                "updated_at": int(time.time()),
                "unread": False,
                "messages": [],
            }
            data["chats"].append(chat)
            self._write(data)
            return chat["id"]

    def post_routine(self, chat_id: str, text: str, reply: str, model: str = "", draft: bool = False, steps=None,
                     error: bool = False, fault_kind: str = "exception") -> None:
        """Write one passage of a routine in its discussion.

        The routine's message, then the bot's reply: posted as a normal reply (unread, notification),
        or kept as the discussion's draft when the owner chose « Brouillon avant envoi ».
        """
        with self.lock:
            data = self._read()
            chat = next((c for c in data["chats"] if c["id"] == chat_id), None)
            if chat is None:
                raise LookupError("Cette discussion n'existe plus.")
            chat["messages"].append({"role": "user", "text": text})
            bot = self._bot(data, str(chat.get("bot_id") or ""))
            if draft and not error:
                previous = str(chat.get("draft") or "")
                chat["draft"] = (previous + "\n\n" + reply) if previous else reply
                chat["draft_at"] = int(time.time())
                chat["updated_at"] = int(time.time())
                if bot is not None:
                    self._after_success(data, bot, steps, time.time())
                self._write(data)
                return
            message = {"role": "assistant", "text": reply}
            if model:
                message["model"] = model
            if error:
                message["routine_error"] = True
            if steps and not error:
                message["steps"] = [dict(s) for s in steps]
            chat["messages"].append(message)
            chat["updated_at"] = int(time.time())
            chat["unread"] = True
            self._notice(data, {
                "kind": "chat",
                "title": chat["title"] or "AlwaysBot",
                "text": reply[:140],
                "chat_id": chat_id,
                "unread": True,
            })
            if bot is not None:
                if error:
                    self._after_failure(data, bot, fault_kind or "exception", False, time.time())
                else:
                    self._after_success(data, bot, steps, time.time())
            self._write(data)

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
        all_notices = list(data["notices"])
        data["notices"] = [n for n in data["notices"] if n.get("chat_id") in visible]
        may_restart = self.can_repair(actor)
        bots = []
        for bot in sorted(data["bots"], key=lambda item: (not item.get("pinned"), item.get("order", 0))):
            health = load_health(bot.get("health"))
            fault = public_fault(health) if self._eligible(bot) else None
            shown = {key: value for key, value in bot.items() if key != "health"}
            shown["spending"] = self._spend_info(bot)
            shown["fault"] = fault
            shown["can_restart"] = bool(fault) and may_restart
            repairs = public_repairs(health) if self._eligible(bot) else []
            if repairs:
                shown["repairs"] = repairs
            bots.append(shown)
        projects = sorted(data["projects"], key=lambda project: (not project.get("pinned"), project.get("order", 0)))
        # Pinned discussions first, in the order they were pinned; then the rest, newest activity first.
        # A star never moves a discussion.
        chats = sorted(
            data["chats"],
            key=lambda chat: (0, float(chat.get("pinned_at") or 0)) if chat.get("pinned") else (1, -float(chat.get("updated_at") or 0)),
        )
        light = [
            {key: chat[key] for key in ("id", "bot_id", "project_id", "title", "updated_at", "unread")}
            | {
                "queue": chat.get("queue") or "",
                "pending": self._count_pending(chat),
                "muted": bool(chat.get("muted")),
                "pinned": bool(chat.get("pinned")),
                "starred": bool(chat.get("starred")),
                "draft": bool(chat.get("draft")),
            }
            for chat in chats
        ]
        unread = sum(1 for chat in chats if chat.get("unread")) + sum(1 for notice in data["notices"] if notice.get("unread"))
        by_id = {chat["id"]: chat for chat in chats}
        # Replies this person can be told about: bot replies in their own discussions, agent replies
        # in the rooms of their projects. "read" is per person, "muted" follows the discussion (Muet).
        replies = []
        for notice in all_notices:
            if notice.get("kind") == "fault":
                # One notice per incident. The list mark is the durable signal; this pings once.
                replies.append({
                    "id": notice["id"],
                    "kind": "fault",
                    "bot_id": notice.get("bot_id") or "",
                    "title": notice.get("title") or "Un bot est en panne",
                    "text": notice.get("text") or "",
                    "at": notice.get("at") or 0,
                    "read": actor in (notice.get("seen_by") or []),
                    "muted": False,
                })
                continue
            if notice.get("kind") == "room":
                project_id = notice.get("project_id") or ""
                if project_id not in mine:
                    continue
                replies.append({
                    "id": notice["id"],
                    "kind": "room",
                    "project_id": project_id,
                    "title": notice.get("title") or "AlwaysBot",
                    "text": notice.get("text") or "",
                    "at": notice.get("at") or 0,
                    "read": actor in (notice.get("seen_by") or []),
                    "muted": False,
                })
                continue
            chat = by_id.get(notice.get("chat_id"))
            if chat is None:
                continue
            replies.append({
                "id": notice["id"],
                "kind": "chat",
                "chat_id": chat["id"],
                "bot_id": chat.get("bot_id", ""),
                "title": notice.get("title") or "AlwaysBot",
                "text": notice.get("text") or "",
                "at": notice.get("at") or 0,
                "read": not chat.get("unread"),
                "muted": bool(chat.get("muted")),
            })
        room_unread: dict[str, int] = {}
        for item in replies:
            if item["kind"] == "room" and not item["read"]:
                room_unread[item["project_id"]] = room_unread.get(item["project_id"], 0) + 1
        badge = sum(1 for chat in chats if chat.get("unread") and not chat.get("muted")) + sum(room_unread.values())
        shown_projects = []
        for p in projects:
            shown = dict(p, mine=project_role(self._member(p, actor)))
            shown["starred"] = bool((p.get("stars") or {}).get(actor))
            shown.pop("stars", None)
            shown["marker"] = p.get("marker") or ""
            # The invitation link is for the people who invite: the owner and the managers.
            can_invite = shown["mine"] in ("owner", MANAGER)
            members = []
            for m in p.get("members") or []:
                item = {k: v for k, v in m.items() if k != "invite_token"}
                item["role"] = project_role(m)
                if can_invite and m.get("invite_token"):
                    item["invite_token"] = m["invite_token"]
                members.append(item)
            shown["members"] = members
            shown_projects.append(shown)
        return {
            "bots": bots,
            "skill_catalog": skill_catalog.catalog(),
            "templates": [self._template_public(data, item) for item in data.get("templates") or [] if isinstance(item, dict) and item.get("id")] if actor == OWNER else [],
            "projects": shown_projects,
            "me": actor,
            "chats": light,
            "colors": COLORS,
            "icons": ICONS,
            "notices": data["notices"],
            "unread": unread,
            "replies": replies,
            "room_unread": room_unread,
            "badge": badge,
            "send_mode": (data.get("send_modes") or {}).get(actor) if (data.get("send_modes") or {}).get(actor) in ("direct", "draft") else "direct",
        }

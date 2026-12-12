"""One named bot. It can call workspace tools before answering."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from alwaysbot.config import load_config, route_targets
from alwaysbot.memory import Memory
from alwaysbot.provider import complete, model_label, start_meter, take_meter
from alwaysbot.linux_env import LinuxEnvs
from alwaysbot.tools import TOOL_SPECS, execute

class Reply(str):
    """The reply text, with the name of the model that wrote it (empty when unknown)."""

    model = ""
    usage = None

    def __new__(cls, text: str, model: str = ""):
        reply = super().__new__(cls, text)
        reply.model = model or ""
        return reply


TOOL_GUIDE = """Outils disponibles, uniquement dans ton dossier de travail : list_dir, read_file, write_file, run_command, remember.
Utilise-les quand il faut lire, écrire, lancer une commande, ou retenir un fait. Sinon réponds directement."""


class Bot:
    def __init__(self, config_path: Path, home: Path, post=None):
        self.config = load_config(config_path)
        self.name = self.config.get("name") or "bot"
        self.home = Path(home)
        self.memory = Memory(self.home / "bots" / self.name / "memory")
        self.workspace = self.home / "bots" / self.name / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        instructions = (self.config.get("instructions") or "").strip()
        system_path = self.memory.root / "system.md"
        if instructions and not system_path.read_text(encoding="utf-8").strip():
            self.memory.write_stable("system.md", instructions)
        tools_path = self.memory.root / "tools.md"
        if not tools_path.read_text(encoding="utf-8").strip():
            self.memory.write_stable("tools.md", TOOL_GUIDE)
        self._post = post
        # Un Linux séparé par agent : each studio bot runs its commands in its own Linux, on Ubuntu.
        self.linux = LinuxEnvs(self.home)
        self._agent = threading.local()

    @staticmethod
    def _with_brief(messages: list[dict], brief: str) -> list[dict]:
        """Put the bot's own instructions in the system message, after the stable prefix."""
        brief = (brief or "").strip()
        if not brief:
            return messages
        if messages and messages[0].get("role") == "system":
            messages[0] = {"role": "system", "content": messages[0]["content"] + "\n\n" + brief}
        else:
            messages.insert(0, {"role": "system", "content": brief})
        return messages

    def _context(self, text: str, history: list[dict] | None) -> list[dict]:
        """The messages sent to the model. With a history, only that discussion's turns are used."""
        if history is None:
            return self.memory.messages(text)
        return self.memory.messages(text, turns=history)

    def _linux_agent(self) -> str:
        """The studio bot whose own Linux is used for this reply, or '' for the shared workspace."""
        agent = getattr(self._agent, "id", "")
        if not agent:
            return ""
        try:
            ok, _reason = self.linux.probe()
            if not ok:
                return ""
            self.linux.agent_dir(agent)
        except (OSError, ValueError):
            return ""
        return agent

    def _enter(self, agent_id: str) -> str:
        previous = getattr(self._agent, "id", "")
        self._agent.id = str(agent_id or "")
        return previous

    def chat(self, text: str, brief: str = "", history: list[dict] | None = None, agent_id: str = "") -> "Reply":
        previous = self._enter(agent_id)
        start_meter()
        try:
            reply = self._chat(text, brief, history)
        except BaseException:
            take_meter()
            raise
        finally:
            self._agent.id = previous
        reply.usage = take_meter()
        return reply

    def _chat(self, text: str, brief: str = "", history: list[dict] | None = None) -> "Reply":
        messages = self._with_brief(self._context(text, history), brief)
        reply = ""
        used: dict | None = None
        for _ in range(6):
            kwargs = {"tools": TOOL_SPECS}
            if self._post is not None:
                kwargs["post"] = self._post
            message, used = complete(route_targets(self.config), messages, **kwargs)
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                reply = message.get("content") or ""
                break
            messages.append(message)
            for call in tool_calls:
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                raw_args = fn.get("arguments") or "{}"
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args or "{}")
                    except json.JSONDecodeError:
                        args = {}
                else:
                    args = raw_args
                agent = self._linux_agent()
                if agent:
                    self.linux.prepare(agent)
                    result = execute(
                        name, args, self.linux.linux_dir(agent), self.memory,
                        runner=lambda command, agent=agent: self.linux.run(agent, command),
                    )
                else:
                    result = execute(name, args, self.workspace, self.memory)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or name,
                        "content": result,
                    }
                )
        else:
            reply = reply or "trop d'outils, je m'arrête"
        reply = Reply(reply, model_label(used))
        if history is None:
            self.memory.add_turn("user", text)
            self.memory.add_turn("assistant", reply)
        return reply

    def reply_local(self, text: str, brief: str = "", history: list[dict] | None = None, agent_id: str = "") -> "Reply":
        """Answer without the online model, from memory on this device."""
        local = (self.config.get("routing") or {}).get("local")
        if isinstance(local, dict) and local.get("base_url") and local.get("model"):
            try:
                messages = self._with_brief(self._context(text, history), brief)
                kwargs = {}
                if self._post is not None:
                    kwargs["post"] = self._post
                message, _target = complete([local], messages, **kwargs)
                reply = message.get("content") or ""
                if reply:
                    reply = Reply(reply, "Sur cet appareil")
                    if history is None:
                        self.memory.add_turn("user", text)
                        self.memory.add_turn("assistant", reply)
                    return reply
            except Exception:
                pass
        facts = self.memory.select(text, limit=3)
        if facts:
            lines = "\n".join("- " + node["text"] for node in facts)
            reply = "Réponse sur cet appareil, d'après la mémoire :\n" + lines
        else:
            reply = "Réponse sur cet appareil. J'ai noté : " + text
        reply = Reply(reply)
        if history is None:
            self.memory.add_turn("user", text)
            self.memory.add_turn("assistant", reply)
        return reply

    def remember(self, text: str) -> str:
        return self.memory.add_node("fact", text)

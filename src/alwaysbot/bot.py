"""One named bot. It can call workspace tools before answering."""

from __future__ import annotations

import json
from pathlib import Path

from alwaysbot.config import load_config, route_targets
from alwaysbot.memory import Memory
from alwaysbot.provider import complete
from alwaysbot.tools import TOOL_SPECS, execute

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

    def chat(self, text: str) -> str:
        messages = self.memory.messages(text)
        reply = ""
        for _ in range(6):
            kwargs = {"tools": TOOL_SPECS}
            if self._post is not None:
                kwargs["post"] = self._post
            message, _target = complete(route_targets(self.config), messages, **kwargs)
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
        self.memory.add_turn("user", text)
        self.memory.add_turn("assistant", reply)
        return reply

    def remember(self, text: str) -> str:
        return self.memory.add_node("fact", text)

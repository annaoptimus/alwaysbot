"""One named bot."""

from __future__ import annotations

from pathlib import Path

from alwaysbot.config import load_config, route_targets
from alwaysbot.memory import Memory
from alwaysbot.provider import complete


class Bot:
    def __init__(self, config_path: Path, home: Path, post=None):
        self.config = load_config(config_path)
        self.name = self.config.get("name") or "bot"
        self.memory = Memory(Path(home) / "bots" / self.name / "memory")
        instructions = (self.config.get("instructions") or "").strip()
        system_path = self.memory.root / "system.md"
        if instructions and not system_path.read_text(encoding="utf-8").strip():
            self.memory.write_stable("system.md", instructions)
        self._post = post

    def chat(self, text: str) -> str:
        messages = self.memory.messages(text)
        kwargs = {}
        if self._post is not None:
            kwargs["post"] = self._post
        reply, _target = complete(route_targets(self.config), messages, **kwargs)
        self.memory.add_turn("user", text)
        self.memory.add_turn("assistant", reply)
        return reply

    def remember(self, text: str) -> str:
        return self.memory.add_node("fact", text)

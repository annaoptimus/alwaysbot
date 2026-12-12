"""File memory: stable text first, then a small graph of facts."""

from __future__ import annotations

import json
import re
from pathlib import Path


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-zA-Z0-9àâäéèêëïîôùûüçÀÂÄÉÈÊËÏÎÔÙÛÜÇ]{3,}", text.lower())}


class Memory:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.graph_path = self.root / "graph.json"
        self.turns_path = self.root / "turns.jsonl"
        for name in ("system.md", "tools.md", "long_term.md"):
            path = self.root / name
            if not path.exists():
                path.write_text("", encoding="utf-8")
        if not self.graph_path.exists():
            self._write_graph({"nodes": [], "links": []})

    def write_stable(self, name: str, text: str) -> None:
        if name not in {"system.md", "tools.md", "long_term.md"}:
            raise ValueError("stable file not allowed")
        (self.root / name).write_text(text, encoding="utf-8")

    def stable_text(self) -> str:
        parts = []
        for name in ("system.md", "tools.md", "long_term.md"):
            text = (self.root / name).read_text(encoding="utf-8").strip()
            if text:
                parts.append(text)
        return "\n\n".join(parts)

    def _read_graph(self) -> dict:
        return json.loads(self.graph_path.read_text(encoding="utf-8"))

    def _write_graph(self, graph: dict) -> None:
        self.graph_path.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_node(self, kind: str, text: str) -> str:
        graph = self._read_graph()
        node_id = "n" + str(len(graph["nodes"]) + 1)
        graph["nodes"].append({"id": node_id, "kind": kind, "text": text, "weight": 1})
        self._write_graph(graph)
        return node_id

    def link(self, source: str, target: str, rel: str) -> None:
        graph = self._read_graph()
        graph["links"].append({"from": source, "to": target, "rel": rel})
        self._write_graph(graph)

    def select(self, query: str, limit: int = 8) -> list[dict]:
        query_words = _words(query)
        ranked = []
        for node in self._read_graph()["nodes"]:
            overlap = len(query_words & _words(node["text"]))
            if overlap == 0:
                continue
            ranked.append((overlap * node.get("weight", 1), node))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [node for _, node in ranked[:limit]]

    def add_turn(self, role: str, content: str) -> None:
        with self.turns_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"role": role, "content": content}, ensure_ascii=False) + "\n")

    def recent_turns(self, limit: int = 20) -> list[dict]:
        if not self.turns_path.exists():
            return []
        lines = self.turns_path.read_text(encoding="utf-8").splitlines()
        turns = [json.loads(line) for line in lines if line.strip()]
        return turns[-limit:]

    def messages(self, user_text: str, turns: list[dict] | None = None) -> list[dict]:
        """Stable system text first, so a repeated prefix can hit a provider cache.

        turns: the earlier messages of one discussion. None means the bot's own short memory.
        """
        messages = []
        stable = self.stable_text()
        if stable:
            messages.append({"role": "system", "content": stable})
        if turns is None:
            messages.extend(self.recent_turns())
        else:
            for turn in turns[-20:]:
                role = turn.get("role")
                content = str(turn.get("text", turn.get("content", "")) or "")
                if role in ("user", "assistant") and content:
                    messages.append({"role": role, "content": content})
        facts = self.select(user_text)
        content = user_text
        if facts:
            lines = "\n".join("- " + node["text"] for node in facts)
            content = "Faits liés:\n" + lines + "\n\n" + user_text
        messages.append({"role": "user", "content": content})
        return messages

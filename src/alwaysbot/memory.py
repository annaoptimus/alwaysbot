"""File memory: stable text first, then a small graph of facts."""

from __future__ import annotations

import json
import re
from pathlib import Path

from alwaysbot.datalock import hold

# Facts, concepts, episodes, people, projects. Anything else is stored as a fact.
KINDS = ("fact", "concept", "episode", "person", "project")

# Words that do not make two facts related. "est" must not link "la TVA" to "le ciel est bleu".
_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "you", "your",
    "les", "des", "une", "est", "son", "ses", "aux", "dans", "pour", "avec", "sur", "par",
    "que", "qui", "pas", "plus", "mais", "comme", "tout", "tous", "toute", "toutes",
    "cette", "ces", "cet", "elle", "ils", "elles", "nous", "vous", "leur", "leurs",
    "dont", "donc", "alors", "aussi", "etre", "été", "sont", "fait", "faire", "peut",
    "entre", "sans", "sous", "vers", "chez", "très", "tres", "bien", "quand", "quoi",
    "quel", "quelle", "quels", "quelles", "mon", "ton", "mes", "tes", "notre", "votre",
    "nos", "vos", "oui", "non", "ici", "là", "aux", "dune", "des", "une", "ans",
    "avoir", "été", "etre", "ses", "son", "leur", "alors", "ainsi", "apres", "après",
    "avant", "encore", "juste", "comme", "cela", "ceci", "celui", "celle", "ceux",
    "have", "has", "had", "been", "will", "would", "could", "should", "this", "that",
    "with", "from", "your", "they", "them", "then", "than", "into", "over", "also",
}


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-zA-Z0-9àâäéèêëïîôùûüçÀÂÄÉÈÊËÏÎÔÙÛÜÇ]{3,}", text.lower())}


def text_key(text: str) -> str:
    """Identity of a fact: spacing and case do not make a second node."""
    return " ".join(str(text or "").split()).casefold()


def _kind(kind: str) -> str:
    kind = str(kind or "").strip().lower()
    return kind if kind in KINDS else "fact"


def significant_words(text: str) -> set[str]:
    return {word for word in _words(text) if word not in _STOP}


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
            self._write_graph({"nodes": [], "links": [], "seq": 0})

    def write_stable(self, name: str, text: str) -> None:
        if name not in {"system.md", "tools.md", "long_term.md"}:
            raise ValueError("stable file not allowed")
        with hold(self.root):
            (self.root / name).write_text(text, encoding="utf-8")

    def stable_text(self) -> str:
        parts = []
        for name in ("system.md", "tools.md", "long_term.md"):
            text = (self.root / name).read_text(encoding="utf-8").strip()
            if text:
                parts.append(text)
        return "\n\n".join(parts)

    def _read_graph(self) -> dict:
        """The graph on disk. A missing or broken file becomes an empty graph."""
        if not self.graph_path.exists():
            graph = {"nodes": [], "links": [], "seq": 0}
            self._write_graph(graph)
            return graph
        try:
            data = json.loads(self.graph_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError, ValueError):
            data = None
        graph = self._sanitize(data)
        if graph is None:
            graph = {"nodes": [], "links": [], "seq": 0}
            self._write_graph(graph)
        return graph

    def _sanitize(self, data) -> dict | None:
        if not isinstance(data, dict):
            return None
        nodes = []
        seen: set[str] = set()
        highest = 0
        raw_nodes = data.get("nodes")
        if not isinstance(raw_nodes, list):
            raw_nodes = []
        for raw in raw_nodes:
            if not isinstance(raw, dict):
                continue
            node_id = str(raw.get("id") or "")
            text = str(raw.get("text") or "").strip()
            if not node_id or not text or node_id in seen:
                continue
            seen.add(node_id)
            match = re.fullmatch(r"n(\d+)", node_id)
            if match:
                highest = max(highest, int(match.group(1)))
            try:
                weight = int(raw.get("weight") or 1)
            except (TypeError, ValueError):
                weight = 1
            nodes.append({
                "id": node_id,
                "kind": _kind(str(raw.get("kind") or "fact")),
                "text": text,
                "weight": max(1, min(weight, 1_000_000)),
            })
        ids = {node["id"] for node in nodes}
        links = []
        seen_links: set[tuple[str, str, str]] = set()
        raw_links = data.get("links")
        if not isinstance(raw_links, list):
            raw_links = []
        for raw in raw_links:
            if not isinstance(raw, dict):
                continue
            source = str(raw.get("from") or "")
            target = str(raw.get("to") or "")
            rel = " ".join(str(raw.get("rel") or "").split())[:40]
            if not rel or source == target or source not in ids or target not in ids:
                continue
            key = (source, target, rel)
            if key in seen_links:
                continue
            seen_links.add(key)
            links.append({"from": source, "to": target, "rel": rel})
        try:
            seq = int(data.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        return {"nodes": nodes, "links": links, "seq": max(0, seq, highest)}

    def _write_graph(self, graph: dict) -> None:
        payload = {
            "nodes": graph.get("nodes") or [],
            "links": graph.get("links") or [],
            "seq": int(graph.get("seq") or 0),
        }
        with hold(self.graph_path):
            tmp = self.graph_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.graph_path)

    def graph(self) -> dict:
        raw = self._read_graph()
        return {"nodes": [dict(node) for node in raw["nodes"]], "links": [dict(link) for link in raw["links"]]}

    def node(self, node_id: str) -> dict | None:
        for item in self.graph()["nodes"]:
            if item["id"] == node_id:
                return item
        return None

    def _next_id(self, graph: dict) -> str:
        used = {node["id"] for node in graph["nodes"]}
        number = int(graph.get("seq") or 0) + 1
        while number < 1 or ("n" + str(number)) in used:
            number += 1
        graph["seq"] = number
        return "n" + str(number)

    def _find(self, graph: dict, kind: str, text: str) -> dict | None:
        key = text_key(text)
        kind = _kind(kind)
        for node in graph["nodes"]:
            if node["kind"] == kind and text_key(node["text"]) == key:
                return node
        return None

    def _add_link(self, graph: dict, source: str, target: str, rel: str, *, symmetric: bool = False) -> bool:
        rel = " ".join(str(rel or "").split())[:40]
        if not rel or source == target:
            return False
        ids = {node["id"] for node in graph["nodes"]}
        if source not in ids or target not in ids:
            return False
        if symmetric and target < source:
            source, target = target, source
        for link in graph["links"]:
            if link["rel"] != rel:
                continue
            if link["from"] == source and link["to"] == target:
                return False
            if symmetric and link["from"] == target and link["to"] == source:
                return False
        graph["links"].append({"from": source, "to": target, "rel": rel})
        return True

    def _autolink(self, graph: dict, node: dict) -> None:
        words = significant_words(node["text"])
        if not words:
            return
        for other in graph["nodes"]:
            if other["id"] == node["id"]:
                continue
            if words & significant_words(other["text"]):
                self._add_link(graph, node["id"], other["id"], "concerne", symmetric=True)

    def _insert(self, graph: dict, kind: str, text: str) -> str:
        node_id = self._next_id(graph)
        node = {"id": node_id, "kind": _kind(kind), "text": str(text).strip(), "weight": 1}
        graph["nodes"].append(node)
        self._autolink(graph, node)
        return node_id

    def add_node(self, kind: str, text: str) -> str:
        with hold(self.root):
            return self._add_node(kind, text)

    def _add_node(self, kind: str, text: str) -> str:
        text = str(text or "").strip()
        if not text:
            return ""
        graph = self._read_graph()
        found = self._find(graph, kind, text)
        if found:
            found["weight"] = int(found.get("weight") or 1) + 1
            self._write_graph(graph)
            return found["id"]
        node_id = self._insert(graph, kind, text)
        self._write_graph(graph)
        return node_id

    def ensure_node(self, kind: str, text: str) -> str:
        """Add the node when it is missing. Repeating it does not raise its weight."""
        with hold(self.root):
            return self._ensure_node(kind, text)

    def _ensure_node(self, kind: str, text: str) -> str:
        text = str(text or "").strip()
        if not text:
            return ""
        graph = self._read_graph()
        found = self._find(graph, kind, text)
        if found:
            return found["id"]
        node_id = self._insert(graph, kind, text)
        self._write_graph(graph)
        return node_id

    def ensure_nodes(self, items: list[tuple[str, str]]) -> None:
        with hold(self.root):
            self._ensure_nodes(items)

    def _ensure_nodes(self, items: list[tuple[str, str]]) -> None:
        graph = self._read_graph()
        changed = False
        for kind, text in items:
            text = str(text or "").strip()
            if not text or self._find(graph, kind, text):
                continue
            self._insert(graph, kind, text)
            changed = True
        if changed:
            self._write_graph(graph)

    def link(self, source: str, target: str, rel: str) -> bool:
        with hold(self.root):
            return self._link(source, target, rel)

    def _link(self, source: str, target: str, rel: str) -> bool:
        graph = self._read_graph()
        if not self._add_link(graph, str(source or ""), str(target or ""), rel):
            # Already there is still a success. A missing node is not.
            ids = {node["id"] for node in graph["nodes"]}
            rel_clean = " ".join(str(rel or "").split())[:40]
            if source in ids and target in ids and source != target and rel_clean:
                return True
            return False
        self._write_graph(graph)
        return True

    def unlink(self, source: str, target: str, rel: str | None = None) -> bool:
        with hold(self.root):
            return self._unlink(source, target, rel)

    def _unlink(self, source: str, target: str, rel: str | None = None) -> bool:
        graph = self._read_graph()
        rel_key = " ".join(str(rel).split())[:40] if rel is not None else None
        kept = []
        removed = False
        for link in graph["links"]:
            same_pair = link["from"] == source and link["to"] == target
            if same_pair and (rel_key is None or link["rel"] == rel_key):
                removed = True
                continue
            kept.append(link)
        if removed:
            graph["links"] = kept
            self._write_graph(graph)
        return removed

    def remove_node(self, node_id: str) -> bool:
        with hold(self.root):
            return self._remove_node(node_id)

    def _remove_node(self, node_id: str) -> bool:
        graph = self._read_graph()
        if not any(node["id"] == node_id for node in graph["nodes"]):
            return False
        graph["nodes"] = [node for node in graph["nodes"] if node["id"] != node_id]
        graph["links"] = [link for link in graph["links"] if link["from"] != node_id and link["to"] != node_id]
        self._write_graph(graph)
        return True

    def remove_kind_text(self, kind: str, text: str) -> int:
        with hold(self.root):
            return self._remove_kind_text(kind, text)

    def _remove_kind_text(self, kind: str, text: str) -> int:
        graph = self._read_graph()
        key = text_key(text)
        kind = _kind(kind)
        drop = {node["id"] for node in graph["nodes"] if node["kind"] == kind and text_key(node["text"]) == key}
        if not drop:
            return 0
        graph["nodes"] = [node for node in graph["nodes"] if node["id"] not in drop]
        graph["links"] = [link for link in graph["links"] if link["from"] not in drop and link["to"] not in drop]
        self._write_graph(graph)
        return len(drop)

    def select(self, query: str, limit: int = 8) -> list[dict]:
        """Facts that match the question, plus a neighbor of each match.

        A neighbor can come up even when it shares no word with the question.
        Direct matches stay ahead of neighbors.
        """
        graph = self._read_graph()
        query_words = _words(query)
        nodes = {node["id"]: node for node in graph["nodes"]}
        score: dict[str, float] = {}
        for node in graph["nodes"]:
            overlap = len(query_words & _words(node["text"]))
            if overlap == 0:
                continue
            score[node["id"]] = overlap * int(node.get("weight") or 1)
        extra: dict[str, float] = {}
        for link in graph["links"]:
            source, target = link["from"], link["to"]
            if source in score and target not in score and target in nodes:
                extra[target] = max(extra.get(target, 0), score[source] * 0.25)
            if target in score and source not in score and source in nodes:
                extra[source] = max(extra.get(source, 0), score[target] * 0.25)
        for node_id, value in extra.items():
            score[node_id] = value
        ranked = sorted(score.items(), key=lambda item: (-item[1], item[0]))
        return [dict(nodes[node_id]) for node_id, _value in ranked[:limit]]

    def add_turn(self, role: str, content: str) -> None:
        with hold(self.root):
            with self.turns_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"role": role, "content": content}, ensure_ascii=False) + "\n")

    def recent_turns(self, limit: int = 20) -> list[dict]:
        if not self.turns_path.exists():
            return []
        lines = self.turns_path.read_text(encoding="utf-8").splitlines()
        turns = [json.loads(line) for line in lines if line.strip()]
        return turns[-limit:]

    def messages(self, user_text: str, turns: list[dict] | None = None, sources: list | None = None) -> list[dict]:
        """Stable system text first, so a repeated prefix can hit a provider cache.

        turns: the earlier messages of one discussion. None means the bot's own short memory.
        sources: graphs whose facts may be added to the question. The stable prefix stays this memory's files.
        Facts, including a neighbor reached by a link, are appended to the question, never to the prefix.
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
        pools = [self] if not sources else [pool for pool in sources if pool is not None]
        if not pools:
            pools = [self]
        facts: list[dict] = []
        seen: set[tuple[str, str]] = set()
        for pool in pools:
            for node in pool.select(user_text):
                key = (str(node.get("kind") or ""), text_key(str(node.get("text") or "")))
                if key in seen:
                    continue
                seen.add(key)
                facts.append(node)
                if len(facts) >= 8:
                    break
            if len(facts) >= 8:
                break
        content = user_text
        if facts:
            lines = "\n".join("- " + node["text"] for node in facts)
            content = "Faits liés:\n" + lines + "\n\n" + user_text
        messages.append({"role": "user", "content": content})
        return messages

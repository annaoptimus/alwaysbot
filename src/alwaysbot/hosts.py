"""Pick a machine that is on and has what the task needs."""

from __future__ import annotations

import json
from pathlib import Path


class Pool:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"hosts": []})

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def add(self, name: str, offers: list[str]) -> dict:
        data = self._read()
        host = {
            "name": name,
            "offers": offers,
            "online": True,
            "busy": False,
            "reason": "",
        }
        data["hosts"] = [h for h in data["hosts"] if h["name"] != name]
        data["hosts"].append(host)
        self._write(data)
        return host

    def report(self, name: str, ok: bool, reason: str = "") -> None:
        data = self._read()
        for host in data["hosts"]:
            if host["name"] == name:
                host["online"] = ok
                host["reason"] = "" if ok else reason
                if not ok:
                    host["busy"] = False
        self._write(data)

    def problems(self) -> list[dict]:
        return [
            {"name": host["name"], "reason": host.get("reason", "")}
            for host in self._read()["hosts"]
            if not host["online"]
        ]

    def choose(self, need: str) -> dict | None:
        for host in self._read()["hosts"]:
            if host["online"] and not host.get("busy") and need in host["offers"]:
                return host
        return None

    def claim(self, name: str) -> None:
        self._mark(name, True)

    def release(self, name: str) -> None:
        self._mark(name, False)

    def _mark(self, name: str, busy: bool) -> None:
        data = self._read()
        for host in data["hosts"]:
            if host["name"] == name:
                host["busy"] = busy
        self._write(data)

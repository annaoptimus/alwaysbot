"""Pick a machine that is on and has what the task needs.

Machines declare themselves (name, what they offer, last seen). A machine whose
last declaration is too old is treated as off, with the reason recorded, and is
skipped when a machine is chosen: the others keep working.
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
from pathlib import Path

from alwaysbot.datalock import GatedLock, hold

STALE_AFTER = 90.0  # seconds without a declaration before a machine is treated as off
STALE_REASON = "pas de réponse"
SELF_OFFERS = ["page", "light"]
_NAME = re.compile(r"^[\w .:-]{1,60}$")


def clean_name(name) -> str:
    name = " ".join(str(name or "").split())
    if not _NAME.match(name):
        raise ValueError("Le nom de la machine doit faire 1 à 60 caractères (lettres, chiffres, espace, . _ : -).")
    return name


def clean_offers(offers) -> list[str]:
    if offers is None:
        return []
    if isinstance(offers, str):
        offers = [part for part in offers.split(",")]
    if not isinstance(offers, list):
        raise ValueError("Ce que la machine offre doit être une liste.")
    cleaned: list[str] = []
    for item in offers[:20]:
        text = " ".join(str(item or "").split()).lower()[:30]
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


def local_name(home: Path) -> str:
    """A stable name for this machine: the chosen name, else the host name, kept in the data folder."""
    chosen = os.environ.get("ALWAYSBOT_MACHINE_NAME", "").strip()
    if chosen:
        return clean_name(chosen)
    path = Path(home) / "machine-name"
    if path.exists():
        saved = path.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    name = clean_name(socket.gethostname() or "cette-machine")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(name, encoding="utf-8")
    return name


class Pool:
    def __init__(self, path: Path, stale_after: float | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = GatedLock(self.path.parent)
        if stale_after is None:
            try:
                stale_after = float(os.environ.get("ALWAYSBOT_MACHINE_STALE", "") or STALE_AFTER)
            except ValueError:
                stale_after = STALE_AFTER
        self.stale_after = stale_after
        self.self_name = ""
        if not self.path.exists():
            self._write({"hosts": []})

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {"hosts": []}
        data.setdefault("hosts", [])
        return data

    def _write(self, data: dict) -> None:
        with hold(self.path):
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def add(self, name: str, offers: list[str]) -> dict:
        with self.lock:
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

    def declare(self, name: str, offers=None, now: float | None = None, is_self: bool = False) -> dict:
        """A machine says it is there: name, what it offers, when it was last seen."""
        name = clean_name(name)
        now = time.time() if now is None else now
        with self.lock:
            data = self._read()
            host = next((h for h in data["hosts"] if h["name"] == name), None)
            if host is None:
                host = {"name": name, "offers": [], "busy": False}
                data["hosts"].append(host)
            if offers is not None or "offers" not in host:
                new_offers = clean_offers(offers)
                host["offers"] = new_offers or host.get("offers") or list(SELF_OFFERS)
            host["online"] = True
            host["reason"] = ""
            host["declared"] = True
            host["last_seen"] = now
            if is_self:
                host["self"] = True
                self.self_name = name
            self._write(data)
            return dict(host)

    def declare_self(self, name: str, offers: list[str] | None = None, now: float | None = None) -> dict:
        return self.declare(name, SELF_OFFERS if offers is None else offers, now=now, is_self=True)

    def _settle(self, data: dict, now: float) -> bool:
        """A declared machine not heard from for too long is off: pas de réponse."""
        changed = False
        for host in data["hosts"]:
            if not host.get("declared") or not host.get("online", True):
                continue
            if host.get("self"):
                continue  # this machine is on while this server runs
            seen = float(host.get("last_seen") or 0)
            if now - seen > self.stale_after:
                host["online"] = False
                host["busy"] = False
                host["reason"] = STALE_REASON
                changed = True
        return changed

    def _current(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        with self.lock:
            data = self._read()
            if self._settle(data, now):
                self._write(data)
            return data

    def report(self, name: str, ok: bool, reason: str = "") -> None:
        with self.lock:
            data = self._read()
            for host in data["hosts"]:
                if host["name"] == name:
                    host["online"] = ok
                    host["reason"] = "" if ok else reason
                    if not ok:
                        host["busy"] = False
            self._write(data)

    def problems(self, now: float | None = None) -> list[dict]:
        return [
            {"name": host["name"], "reason": host.get("reason", "")}
            for host in self._current(now)["hosts"]
            if not host["online"]
        ]

    def choose(self, need: str, now: float | None = None) -> dict | None:
        data = self._current(now)
        ready = [host for host in data["hosts"] if host["online"] and not host.get("busy") and need in host["offers"]]
        if not ready:
            return None
        # Spread the work: the machine that took a job least recently goes first.
        ready.sort(key=lambda host: float(host.get("served") or 0))
        return ready[0]

    def claim(self, name: str) -> None:
        self._mark(name, True)

    def release(self, name: str) -> None:
        self._mark(name, False)

    def _mark(self, name: str, busy: bool) -> None:
        with self.lock:
            data = self._read()
            for host in data["hosts"]:
                if host["name"] == name:
                    host["busy"] = busy
                    if busy:
                        host["served"] = time.time()
            self._write(data)

    def view(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        machines = []
        for host in self._current(now)["hosts"]:
            last_seen = host.get("last_seen")
            machines.append({
                "name": host["name"],
                "offers": list(host.get("offers") or []),
                "on": bool(host.get("online", True)),
                "busy": bool(host.get("busy")),
                "reason": "" if host.get("online", True) else (host.get("reason") or STALE_REASON),
                "declared": bool(host.get("declared")),
                "self": bool(host.get("self")),
                "last_seen": last_seen,
                "ago": None if last_seen is None else max(0, int(now - float(last_seen))),
            })
        machines.sort(key=lambda item: (not item["self"], item["name"].lower()))
        return {
            "machines": machines,
            "self": self.self_name,
            "stale_after": int(self.stale_after),
            "on": sum(1 for item in machines if item["on"]),
            "off": sum(1 for item in machines if not item["on"]),
        }

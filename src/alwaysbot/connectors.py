"""Outside accounts. Secrets stay on this computer."""

from __future__ import annotations

import imaplib
import json
import urllib.request
from pathlib import Path

CATALOG = [
    {"id": "gmail", "name": "Gmail", "icon": "✉️", "ready": True, "hint": "Adresse Gmail et mot de passe d'application."},
    {"id": "calendar", "name": "Google Agenda", "icon": "📅", "ready": False, "hint": "Après Gmail."},
    {"id": "drive", "name": "Google Drive", "icon": "📁", "ready": False, "hint": "Après Gmail."},
    {"id": "github", "name": "GitHub", "icon": "🐙", "ready": True, "hint": "Jeton personnel, scope lecture."},
    {"id": "slack", "name": "Slack", "icon": "💬", "ready": False, "hint": "Plus tard."},
]


class Connectors:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("{}", encoding="utf-8")

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def catalog(self) -> list[dict]:
        saved = self._read()
        rows = []
        for item in CATALOG:
            rows.append({**item, "connected": item["id"] in saved})
        return rows

    def save(self, service: str, fields: dict) -> None:
        if service not in {item["id"] for item in CATALOG if item["ready"]}:
            raise ValueError("Ce connecteur n'est pas encore disponible.")
        data = self._read()
        data[service] = {key: str(value) for key, value in fields.items() if value}
        self._write(data)

    def disconnect(self, service: str) -> None:
        data = self._read()
        data.pop(service, None)
        self._write(data)

    def fields(self, service: str) -> dict:
        return self._read().get(service, {})


def gmail_subjects(email: str, password: str, login=None) -> list[str]:
    if login is None:
        box = imaplib.IMAP4_SSL("imap.gmail.com")
        box.login(email, password)
        box.select("INBOX", readonly=True)
        status, data = box.search(None, "ALL")
        ids = data[0].split()[-5:] if status == "OK" else []
        subjects = []
        for number in reversed(ids):
            _, msg = box.fetch(number, "(BODY.PEEK[HEADER.FIELDS (SUBJECT)])")
            raw = msg[0][1].decode("utf-8", "replace") if msg and msg[0] else ""
            subjects.append(raw.replace("Subject:", "").strip() or "(sans objet)")
        box.logout()
        return subjects
    return login(email, password)


def github_login(token: str, fetch=None) -> str:
    if fetch is not None:
        return fetch(token)
    request = urllib.request.Request(
        "https://api.github.com/user",
        headers={"Authorization": "Bearer " + token, "User-Agent": "AlwaysBot", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))["login"]


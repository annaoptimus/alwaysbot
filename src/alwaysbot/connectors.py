"""Outside accounts. Secrets stay on this computer."""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
import urllib.request
from pathlib import Path

CATALOG = [
    {"id": "gmail", "name": "Gmail", "icon": "✉️", "ready": True, "hint": "Fenêtre Google. Le mot de passe ne passe pas par ici."},
    {"id": "calendar", "name": "Google Agenda", "icon": "📅", "ready": False, "hint": "Même fenêtre Google, plus tard."},
    {"id": "drive", "name": "Google Drive", "icon": "📁", "ready": False, "hint": "Même fenêtre Google, plus tard."},
    {"id": "github", "name": "GitHub", "icon": "🐙", "ready": True, "hint": "Jeton personnel, scope lecture."},
    {"id": "slack", "name": "Slack", "icon": "💬", "ready": False, "hint": "Plus tard."},
]

GMAIL_REDIRECT = "http://127.0.0.1:8787/oauth/google"
GMAIL_SCOPE = "openid email https://www.googleapis.com/auth/gmail.readonly"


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
        return [{**item, "connected": item["id"] in saved} for item in CATALOG]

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


def google_auth_url(client_id: str, state: str, verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    query = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": GMAIL_REDIRECT,
        "response_type": "code",
        "scope": GMAIL_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return "https://accounts.google.com/o/oauth2/v2/auth?" + query


def email_from_id_token(token: str) -> str:
    part = token.split(".")[1]
    part += "=" * (-len(part) % 4)
    payload = json.loads(base64.urlsafe_b64decode(part))
    return str(payload.get("email") or "")


def exchange_google_code(client_id: str, client_secret: str, code: str, verifier: str, post=None) -> dict:
    form = {
        "client_id": client_id,
        "code": code,
        "code_verifier": verifier,
        "grant_type": "authorization_code",
        "redirect_uri": GMAIL_REDIRECT,
    }
    if client_secret:
        form["client_secret"] = client_secret
    body = urllib.parse.urlencode(form).encode()
    if post is not None:
        return post(body)
    request = urllib.request.Request("https://oauth2.googleapis.com/token", data=body)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def github_login(token: str, fetch=None) -> str:
    if fetch is not None:
        return fetch(token)
    request = urllib.request.Request(
        "https://api.github.com/user",
        headers={"Authorization": "Bearer " + token, "User-Agent": "AlwaysBot", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))["login"]

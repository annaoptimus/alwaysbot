"""A short allow-list while accounts are added one by one."""

from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

from alwaysbot.datalock import hold


class Gate:
    def __init__(self, users_path: Path, secret_path: Path):
        self.users_path = Path(users_path)
        self.secret_path = Path(secret_path)
        self.sessions: dict[str, str] = {}

    def _users(self) -> list[dict]:
        data = json.loads(self.users_path.read_text(encoding="utf-8"))
        return data["users"]

    def find(self, email: str) -> dict | None:
        wanted = email.strip().lower()
        for user in self._users():
            if user["email"].lower() == wanted:
                return user
        return None

    def _secret(self) -> dict:
        if not self.secret_path.exists():
            return {"users": {}}
        return json.loads(self.secret_path.read_text(encoding="utf-8"))

    def _save(self, data: dict) -> None:
        with hold(self.secret_path):
            self.secret_path.parent.mkdir(parents=True, exist_ok=True)
            self.secret_path.write_text(json.dumps(data), encoding="utf-8")

    def login(self, email: str, password: str) -> tuple[str | None, str]:
        user = self.find(email)
        if not user:
            return None, "Ce compte n'est pas encore autorisé."
        if len(password) < 8:
            return None, "Le mot de passe doit faire au moins 8 caractères."
        key = user["email"].lower()
        data = self._secret()
        stored = data.get("users", {}).get(key)
        if stored is None:
            salt = secrets.token_hex(16)
            data.setdefault("users", {})[key] = {
                "salt": salt,
                "hash": hashlib.sha256((salt + password).encode()).hexdigest(),
            }
            self._save(data)
        else:
            digest = hashlib.sha256((stored["salt"] + password).encode()).hexdigest()
            if digest != stored["hash"]:
                return None, "Mauvais mot de passe."
        token = secrets.token_urlsafe(32)
        self.sessions[token] = key
        return token, ""

    def accept(self, email: str) -> tuple[str | None, str]:
        user = self.find(email)
        if not user:
            return None, "Ce compte n'est pas encore autorisé."
        token = secrets.token_urlsafe(32)
        self.sessions[token] = user["email"].lower()
        return token, ""

    def open_as(self, email: str) -> str:
        """Open a session for an email that an invitation has allowed in."""
        token = secrets.token_urlsafe(32)
        self.sessions[token] = email.strip().lower()
        return token

    def email_for(self, token: str) -> str | None:
        return self.sessions.get(token)

    def logout(self, token: str) -> None:
        self.sessions.pop(token, None)


def identity_email(remote: str, header: str, owner: str) -> tuple[str | None, str]:
    if remote not in {"127.0.0.1", "::1"}:
        return None, "Depuis le téléphone, ouvre l'adresse Tailscale. Le lien direct n'est pas une connexion."
    if header.strip():
        return header.strip().lower(), ""
    return owner.strip().lower(), ""

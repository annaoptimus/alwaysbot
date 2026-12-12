"""A dated copy of the bot's data, kept outside the folder that updates replace.

Secret values are not copied in the clear. The encrypted vault is kept as
ciphertext. The machine key is outside this folder, so it is not part of the copy.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from alwaysbot.vault import MASK, Vault, is_secret_name, parse_env_assignment

_JSON_SECRET_FIELDS = {"api_key", "refresh_token", "access_token", "client_secret", "password", "id_token"}


def _ignore(directory, names):
    skipped = []
    for name in names:
        if name in {".alwaysbot", "vault.key"} or name.endswith(".key"):
            skipped.append(name)
    return skipped


def _env_secret_values(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        parsed = parse_env_assignment(line)
        if parsed is None:
            continue
        key, value = parsed
        if is_secret_name(key) and len(value) >= 8:
            found.append(value)
    return found


def _env_without_secrets(text: str) -> str:
    out = []
    for line in text.splitlines():
        parsed = parse_env_assignment(line)
        if parsed is not None and is_secret_name(parsed[0]) and parsed[1]:
            out.append("# " + parsed[0] + " est dans le coffre.")
            continue
        out.append(line)
    body = "\n".join(out)
    if text.endswith("\n") or body:
        body += "\n"
    return body


def _vault_values(home: Path) -> list[str]:
    if not (Path(home) / "vault.json").is_file():
        return []
    try:
        values = Vault.for_home(home).plaintext_values()
    except OSError:
        return []
    return [value for value in values if len(value) >= 8]


def _strip_json(node) -> None:
    if isinstance(node, dict):
        for key, value in list(node.items()):
            if key in _JSON_SECRET_FIELDS and isinstance(value, str) and value:
                node[key] = True
            elif key == "token" and isinstance(value, str) and len(value) >= 8:
                node[key] = True
            else:
                _strip_json(value)
    elif isinstance(node, list):
        for item in node:
            _strip_json(item)


def _strip_json_files(root: Path) -> None:
    if not root.exists():
        return
    for path in root.rglob("*.json"):
        if path.name in {"vault.json", "vault.json.tmp"}:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            continue
        _strip_json(data)
        try:
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            continue


def _scrub(root: Path, secrets: list[str]) -> None:
    items = sorted({item for item in secrets if isinstance(item, str) and len(item) >= 8}, key=len, reverse=True)
    if not items or not root.exists():
        return
    mask = MASK.encode("utf-8")
    for path in root.rglob("*"):
        if not path.is_file() or path.name in {"vault.json", "vault.json.tmp"}:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        updated = data
        for secret in items:
            raw = secret.encode("utf-8")
            if raw and raw in updated:
                updated = updated.replace(raw, mask)
        if updated != data:
            try:
                path.write_bytes(updated)
            except OSError:
                continue


def backup(home: Path, dest_root: Path) -> Path:
    home = Path(home)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = Path(dest_root) / stamp
    dest.mkdir(parents=True)
    secrets = _vault_values(home)
    if home.exists():
        shutil.copytree(home, dest / "data", dirs_exist_ok=True, ignore=_ignore)
    env = home.parent / ".env"
    if env.is_file():
        text = env.read_text(encoding="utf-8")
        secrets.extend(_env_secret_values(text))
        (dest / ".env").write_text(_env_without_secrets(text), encoding="utf-8")
    _strip_json_files(dest)
    _scrub(dest, secrets)
    return dest

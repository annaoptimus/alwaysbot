"""Encrypted secret store.

Values are encrypted at rest. The encryption key is derived from a machine
secret (Linux machine-id, or the Windows MachineGuid) and a random salt kept
in the vault file. The salt is not the key: a backup of the vault cannot be
decrypted on another machine. When no machine secret exists, a key file is
created outside the data directory, mode 0600, and is not copied into backups.

A value shorter than 8 characters is still encrypted, but it is not masked in
text: masking it would damage ordinary words.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import stat
import threading
from pathlib import Path

from alwaysbot.datalock import GatedLock
from urllib.parse import quote

MASK = "••••••"
MIN_MASK = 8
_OPEN: dict[str, "Vault"] = {}
_LOCKS: dict[str, GatedLock] = {}
_GUARD = threading.RLock()


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _lock_for(path: Path) -> GatedLock:
    key = str(Path(path).resolve())
    with _GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = GatedLock(Path(path).resolve().parent)
            _LOCKS[key] = lock
        return lock


def machine_material() -> bytes:
    """A stable secret that belongs to this machine, not to the data folder."""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                guid, _kind = winreg.QueryValueEx(key, "MachineGuid")
            text = str(guid or "").strip()
            if text:
                return ("win:" + text).encode("utf-8")
        except OSError:
            pass
    for path in (Path("/etc/machine-id"), Path("/var/lib/dbus/machine-id")):
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text:
            return ("linux:" + text).encode("utf-8")
    return b""


def key_file_for(home: Path) -> Path:
    """Fallback key, outside the data directory so a backup of that directory misses it."""
    digest = hashlib.sha256(str(Path(home).resolve()).encode("utf-8")).hexdigest()[:24]
    return Path.home() / ".alwaysbot" / "keys" / (digest + ".key")


def _derive(material: bytes, salt: bytes) -> bytes:
    return hmac.new(material, b"alwaysbot-vault-v1\0" + salt, hashlib.sha256).digest()


def _keystream(key: bytes, nonce: bytes, size: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < size:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:size])


def _restrict(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def check_name(name: str) -> str:
    name = " ".join(str(name or "").split())
    if not name or len(name) > 80:
        raise ValueError("Le nom du secret est vide ou trop long.")
    if any(ch in name for ch in "/\\"):
        raise ValueError("Le nom du secret ne peut pas contenir / ni \\.")
    return name


def mask_text(text: str, secrets: list[str]) -> str:
    """Replace known secret values with a mask. Short values are left as they are."""
    if not isinstance(text, str) or not text:
        return text if isinstance(text, str) else ""
    items = sorted({item for item in secrets if isinstance(item, str) and len(item) >= MIN_MASK}, key=len, reverse=True)
    for secret in items:
        if secret in text:
            text = text.replace(secret, MASK)
        escaped = json.dumps(secret, ensure_ascii=False)[1:-1]
        if escaped and escaped != secret and escaped in text:
            text = text.replace(escaped, MASK)
        quoted = quote(secret, safe="")
        if quoted and quoted != secret and quoted in text:
            text = text.replace(quoted, MASK)
    return text


def redact_data(data, secrets: list[str]):
    """Mask secret values inside strings, anywhere in a JSON-like structure."""
    if isinstance(data, str):
        return mask_text(data, secrets)
    if isinstance(data, list):
        return [redact_data(item, secrets) for item in data]
    if isinstance(data, dict):
        return {key: redact_data(value, secrets) for key, value in data.items()}
    return data


def is_secret_name(name: str) -> bool:
    """True for API keys, client secrets and tokens. Client ids and URLs are not secrets."""
    upper = str(name or "").strip().upper()
    if not upper or upper.endswith("_ID") or upper.endswith("_URL") or upper.endswith("_HOST") or "CLIENT_ID" in upper:
        return False
    return upper.endswith("_KEY") or upper.endswith("_SECRET") or upper.endswith("_TOKEN") or upper.endswith("_PASSWORD") or upper.endswith("_PASSWD") or upper.endswith("_PASS")


def parse_env_assignment(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in line:
        return None
    key, value = line.split("=", 1)
    key = key.strip()
    if key.lower().startswith("export "):
        key = key[7:].strip()
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1]
    if not key:
        return None
    return key, value


def absorb_env(path: Path, vault: "Vault") -> list[str]:
    """Move secret values from a .env file into the vault and drop them from the file.

    Names that are not secrets (client ids, urls) stay. A value already in the
    vault is kept: the coffre is the source of truth once it holds the name.
    """
    path = Path(path)
    if not path.is_file():
        return []
    moved: list[str] = []
    out: list[str] = []
    changed = False
    for line in path.read_text(encoding="utf-8").splitlines():
        parsed = parse_env_assignment(line)
        if parsed is None:
            out.append(line)
            continue
        key, value = parsed
        if is_secret_name(key) and value:
            if not vault.has(key):
                vault.put(key, value)
            out.append("# " + key + " est dans le coffre.")
            moved.append(key)
            changed = True
            continue
        out.append(line)
    if changed:
        text = "\n".join(out)
        if text and not text.endswith("\n"):
            text += "\n"
        path.write_text(text, encoding="utf-8")
    return moved


def secret_name_for(target: dict) -> str:
    """The vault name of a model route: its api_key_env, or one derived from the provider."""
    if not isinstance(target, dict):
        return "MODEL_KEY"
    env = str(target.get("api_key_env") or "").strip()
    if env:
        return env
    blob = (str(target.get("base_url") or "") + " " + str(target.get("model") or "")).lower()
    known = (
        ("minimax", "MINIMAX_API_KEY"),
        ("deepseek", "DEEPSEEK_API_KEY"),
        ("qwen", "QWEN_API_KEY"),
        ("anthropic", "ANTHROPIC_API_KEY"),
        ("claude", "ANTHROPIC_API_KEY"),
        ("openai", "OPENAI_API_KEY"),
        ("gpt", "OPENAI_API_KEY"),
        ("gemini", "GEMINI_API_KEY"),
        ("mimo", "XIAOMI_API_KEY"),
        ("xiaomi", "XIAOMI_API_KEY"),
        ("zhipu", "ZAI_API_KEY"),
        ("glm", "ZAI_API_KEY"),
        ("z.ai", "ZAI_API_KEY"),
    )
    for needle, name in known:
        if needle in blob:
            return name
    model = str(target.get("model") or "modele")
    safe = "".join(ch if ch.isalnum() else "_" for ch in model).strip("_")[:40] or "modele"
    return "MODEL_" + safe.upper()


def _inline_key(target: dict) -> str:
    raw = target.get("api_key")
    if not isinstance(raw, str):
        return ""
    raw = raw.strip()
    if not raw or (raw.startswith("${") and raw.endswith("}")):
        return ""
    return raw


def _migrate_target(target, vault: "Vault") -> bool:
    if not isinstance(target, dict) or "api_key" not in target:
        return False
    inline = _inline_key(target)
    name = secret_name_for(target)
    env_name = str(target.get("api_key_env") or "").strip()
    env_value = os.environ.get(env_name, "") if env_name else ""
    # Same order as the provider: an env var wins over a key written in the file.
    effective = env_value or inline
    if effective and not vault.has(name):
        vault.put(name, effective)
    target.pop("api_key", None)
    if not target.get("api_key_env"):
        target["api_key_env"] = name
    return True


def migrate_routing(routing, vault: "Vault") -> bool:
    """Move plaintext api_key fields into the vault. base_url and model stay."""
    if not isinstance(routing, dict):
        return False
    changed = False
    targets = [routing.get("default"), routing.get("local")]
    fallback = routing.get("fallback")
    if isinstance(fallback, list):
        targets.extend(fallback)
    for target in targets:
        if _migrate_target(target, vault):
            changed = True
    return changed


def _redact_strings(node, vault: "Vault") -> bool:
    """Mask secret values that were pasted into instructions or other text. Returns True if something changed."""
    changed = False
    if isinstance(node, dict):
        for key, value in list(node.items()):
            if isinstance(value, str):
                cleaned = vault.redact(value)
                if cleaned != value:
                    node[key] = cleaned
                    changed = True
            elif _redact_strings(value, vault):
                changed = True
    elif isinstance(node, list):
        for index, value in enumerate(node):
            if isinstance(value, str):
                cleaned = vault.redact(value)
                if cleaned != value:
                    node[index] = cleaned
                    changed = True
            elif _redact_strings(value, vault):
                changed = True
    return changed


def migrate_model_config(config: dict, path: Path | None, vault: "Vault") -> None:
    """Drop plaintext model keys from memory and from the config file."""
    if isinstance(config, dict):
        migrate_routing(config.get("routing"), vault)
        _redact_strings(config, vault)
    if path is None:
        return
    path = Path(path)
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return
    if not isinstance(data, dict):
        return
    changed = migrate_routing(data.get("routing"), vault)
    if _redact_strings(data, vault):
        changed = True
    if not changed:
        return
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


class Vaults:
    """Several vaults read as one. New secrets are written in the first."""

    def __init__(self, primary: "Vault", extras: tuple = ()):
        self.primary = primary
        self.all = [primary, *[item for item in extras if item is not primary]]

    def get(self, name: str) -> str:
        for vault in self.all:
            found = vault.get(name)
            if found:
                return found
        return ""

    def has(self, name: str) -> bool:
        return any(vault.has(name) for vault in self.all)

    def put(self, name: str, value: str) -> None:
        self.primary.put(name, value)

    def delete(self, name: str) -> bool:
        removed = False
        for vault in self.all:
            if vault.delete(name):
                removed = True
        return removed

    def names(self) -> list[str]:
        found = []
        for vault in self.all:
            for name in vault.names():
                if name not in found:
                    found.append(name)
        return sorted(found)

    def public_list(self) -> list[dict]:
        return [{"name": name} for name in self.names()]

    def plaintext_values(self) -> list[str]:
        values = []
        for vault in self.all:
            values.extend(vault.plaintext_values())
        return values

    def redact(self, text: str) -> str:
        return mask_text(text, self.plaintext_values())

    def redact_data(self, data):
        return redact_data(data, self.plaintext_values())

    def redact_log(self, fmt, args) -> str:
        try:
            line = str(fmt) % args
        except Exception:
            line = str(fmt)
        return self.redact(line)


class Vault:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.store_path = self.home / "vault.json"
        self._lock = _lock_for(self.store_path)
        self._master: tuple[bytes, bytes] | None = None
        self.key_path: Path | None = None

    @classmethod
    def for_home(cls, home: Path) -> "Vault":
        key = str(Path(home).resolve())
        with _GUARD:
            found = _OPEN.get(key)
            if found is None:
                found = cls(Path(home))
                _OPEN[key] = found
            return found

    def _material(self) -> bytes:
        machine = machine_material()
        if machine:
            self.key_path = None
            return machine
        path = key_file_for(self.home)
        self.key_path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        except OSError:
            pass
        if path.is_file():
            raw = path.read_bytes()
            if len(raw) >= 32:
                return raw[:32]
        raw = os.urandom(32)
        path.write_bytes(raw)
        _restrict(path)
        return raw

    def _master_key(self, salt: bytes) -> bytes:
        if self._master and self._master[0] == salt:
            return self._master[1]
        master = _derive(self._material(), salt)
        self._master = (salt, master)
        return master

    def _blank(self) -> dict:
        return {"v": 1, "salt": "", "secrets": {}}

    def _read(self) -> dict:
        if not self.store_path.is_file():
            return self._blank()
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return self._blank()
        if not isinstance(data, dict):
            return self._blank()
        secrets = data.get("secrets")
        if not isinstance(secrets, dict):
            data["secrets"] = {}
        if not isinstance(data.get("salt"), str):
            data["salt"] = ""
        data["v"] = 1
        return data

    def _write(self, data: dict) -> None:
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        tmp = self.store_path.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        _restrict(tmp)
        tmp.replace(self.store_path)
        _restrict(self.store_path)

    def _salt_and_master(self, data: dict) -> bytes:
        salt_text = str(data.get("salt") or "")
        if not salt_text:
            salt = os.urandom(16)
            data["salt"] = _b64e(salt)
        else:
            try:
                salt = _b64d(salt_text)
            except (ValueError, TypeError):
                salt = os.urandom(16)
                data["salt"] = _b64e(salt)
        return self._master_key(salt)

    def _encrypt(self, master: bytes, plaintext: str) -> dict:
        nonce = os.urandom(16)
        raw = plaintext.encode("utf-8")
        enc_key = hmac.new(master, b"enc", hashlib.sha256).digest()
        mac_key = hmac.new(master, b"mac", hashlib.sha256).digest()
        cipher = bytes(a ^ b for a, b in zip(raw, _keystream(enc_key, nonce, len(raw))))
        mac = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        return {"n": _b64e(nonce), "c": _b64e(cipher), "m": _b64e(mac)}

    def _decrypt(self, master: bytes, item: dict) -> str:
        if not isinstance(item, dict):
            return ""
        try:
            nonce = _b64d(str(item.get("n") or ""))
            cipher = _b64d(str(item.get("c") or ""))
            mac = _b64d(str(item.get("m") or ""))
        except (ValueError, TypeError):
            return ""
        mac_key = hmac.new(master, b"mac", hashlib.sha256).digest()
        expected = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(mac, expected):
            return ""
        enc_key = hmac.new(master, b"enc", hashlib.sha256).digest()
        raw = bytes(a ^ b for a, b in zip(cipher, _keystream(enc_key, nonce, len(cipher))))
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return ""

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._read()["secrets"]

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._read()["secrets"])

    def public_list(self) -> list[dict]:
        """Names only. Values are never part of this list."""
        return [{"name": name} for name in self.names()]

    def get(self, name: str) -> str:
        with self._lock:
            data = self._read()
            item = data["secrets"].get(name)
            if not isinstance(item, dict):
                return ""
            if not data.get("salt"):
                return ""
            master = self._salt_and_master(data)
            return self._decrypt(master, item)

    def plaintext_values(self) -> list[str]:
        with self._lock:
            data = self._read()
            if not data.get("salt") or not data["secrets"]:
                return []
            master = self._salt_and_master(data)
            values = []
            for item in data["secrets"].values():
                text = self._decrypt(master, item)
                if text:
                    values.append(text)
            return values

    def put(self, name: str, value: str) -> None:
        name = check_name(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Indique une valeur.")
        if len(value) > 8000:
            raise ValueError("Cette valeur est trop longue.")
        with self._lock:
            data = self._read()
            master = self._salt_and_master(data)
            data["secrets"][name] = self._encrypt(master, value)
            self._write(data)

    def delete(self, name: str) -> bool:
        with self._lock:
            data = self._read()
            if name not in data["secrets"]:
                return False
            del data["secrets"][name]
            self._write(data)
            return True

    def redact(self, text: str) -> str:
        return mask_text(text, self.plaintext_values())

    def redact_data(self, data):
        return redact_data(data, self.plaintext_values())

    def redact_log(self, fmt, args) -> str:
        try:
            line = str(fmt) % args
        except Exception:
            line = str(fmt)
        return self.redact(line)

"""Confidential photos and files.

Bytes and names are encrypted at rest with the same authenticated scheme as the
secret vault: a keystream plus an HMAC, keyed from the machine secret and a
salt stored beside the ciphertext. The salt is not the key. A backup of this
folder cannot be decrypted on another machine. When no machine secret exists,
the key file is the one the vault already keeps outside the data directory, so
a backup never copies it.

Nothing here is written into a prompt, a memory, a project file, or a tool
result. Names and contents are masked if they show up on the way to the model.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import stat
import threading
import time
from pathlib import Path

from alwaysbot import vault as vault_mod
from alwaysbot.datalock import GatedLock
from alwaysbot.project_files import TEXT_EXT, clean_name
from alwaysbot.vault import MASK

MAX_BYTES = 10 * 1024 * 1024
TEXT_PREVIEW_BYTES = 200 * 1024
# Full contents longer than this are not copied into the mask list: they are
# still encrypted, and they are never inserted into a prompt.
MASK_TEXT_LIMIT = 262144
BASE64_LIMIT = 65536
MIN_NAME = 3
MIN_CONTENT = 8
ASCII_RUN = 16
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_EXTRA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
}
_ID_OK = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_OPEN: dict[str, "Coffre"] = {}
_LOCKS: dict[str, GatedLock] = {}
_GUARD = threading.RLock()


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _lock_for(home: Path) -> GatedLock:
    key = str(Path(home).resolve())
    with _GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = GatedLock(Path(home).resolve())
            _LOCKS[key] = lock
        return lock


def _restrict(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def _restrict_dir(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    except OSError:
        pass


def _derive(material: bytes, salt: bytes) -> bytes:
    return hmac.new(material, b"alwaysbot-coffre-v1\0" + salt, hashlib.sha256).digest()


def _keystream(key: bytes, nonce: bytes, size: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < size:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:size])


def _mime(name: str) -> str:
    import mimetypes

    guessed = mimetypes.guess_type(name)[0]
    if guessed and guessed != "application/octet-stream":
        return guessed
    return _EXTRA_TYPES.get(Path(name).suffix.lower(), guessed or "application/octet-stream")


def _ascii_runs(raw: bytes) -> list[str]:
    runs: list[str] = []
    current: list[str] = []
    sample = raw[:MASK_TEXT_LIMIT]
    for byte in sample:
        if 32 <= byte < 127:
            current.append(chr(byte))
            continue
        if len(current) >= ASCII_RUN:
            runs.append("".join(current))
        current = []
        if len(runs) >= 20:
            return runs
    if len(current) >= ASCII_RUN and len(runs) < 20:
        runs.append("".join(current))
    return runs


def _mask(text: str, secrets: list[str]) -> str:
    if not isinstance(text, str) or not text or not secrets:
        return text if isinstance(text, str) else ""
    for secret in secrets:
        if not secret or secret not in text:
            escaped = json.dumps(secret, ensure_ascii=False)[1:-1] if secret else ""
        else:
            text = text.replace(secret, MASK)
            escaped = json.dumps(secret, ensure_ascii=False)[1:-1]
        if escaped and escaped != secret and escaped in text:
            text = text.replace(escaped, MASK)
        ascii_escaped = json.dumps(secret)[1:-1] if secret else ""
        if ascii_escaped and ascii_escaped not in (secret, escaped) and ascii_escaped in text:
            text = text.replace(ascii_escaped, MASK)
    return text


def _walk(data, secrets: list[str]):
    if isinstance(data, str):
        return _mask(data, secrets)
    if isinstance(data, list):
        return [_walk(item, secrets) for item in data]
    if isinstance(data, dict):
        return {key: _walk(value, secrets) for key, value in data.items()}
    return data


class Coffre:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.root = self.home / "coffre"
        self.blobs_dir = self.root / "blobs"
        self.index_path = self.root / "index.json"
        self._lock = _lock_for(self.home)
        self._master: tuple[bytes, bytes] | None = None
        self._sensitive: list[str] | None = None
        self._blobs: list[bytes] | None = None
        self._token_seen: int | None = None
        self.key_path: Path | None = None

    @classmethod
    def for_home(cls, home: Path) -> "Coffre":
        key = str(Path(home).resolve())
        with _GUARD:
            found = _OPEN.get(key)
            if found is None:
                found = cls(Path(home))
                _OPEN[key] = found
            return found

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        _restrict_dir(self.root)
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        _restrict_dir(self.blobs_dir)

    def _material(self) -> bytes:
        machine = vault_mod.machine_material()
        if machine:
            self.key_path = None
            return machine
        path = vault_mod.key_file_for(self.home)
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
        return {"v": 1, "salt": "", "files": {}}

    def _read(self) -> dict:
        if not self.index_path.is_file():
            return self._blank()
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            raise ValueError("Le coffre est abîmé.")
        if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
            raise ValueError("Le coffre est abîmé.")
        data["v"] = 1
        if not isinstance(data.get("salt"), str):
            data["salt"] = ""
        return data

    def _write(self, data: dict) -> None:
        self._ensure()
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        _restrict(tmp)
        tmp.replace(self.index_path)
        _restrict(self.index_path)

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

    def _encrypt(self, master: bytes, raw: bytes) -> tuple[bytes, bytes, bytes]:
        nonce = os.urandom(16)
        enc_key = hmac.new(master, b"coffre-enc", hashlib.sha256).digest()
        mac_key = hmac.new(master, b"coffre-mac", hashlib.sha256).digest()
        cipher = bytes(a ^ b for a, b in zip(raw, _keystream(enc_key, nonce, len(raw))))
        mac = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        return nonce, mac, cipher

    def _decrypt(self, master: bytes, nonce: bytes, mac: bytes, cipher: bytes) -> bytes | None:
        mac_key = hmac.new(master, b"coffre-mac", hashlib.sha256).digest()
        expected = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        try:
            if not hmac.compare_digest(mac, expected):
                return None
        except (TypeError, ValueError):
            return None
        enc_key = hmac.new(master, b"coffre-enc", hashlib.sha256).digest()
        return bytes(a ^ b for a, b in zip(cipher, _keystream(enc_key, nonce, len(cipher))))

    def _pack_name(self, master: bytes, name: str) -> dict:
        nonce, mac, cipher = self._encrypt(master, name.encode("utf-8"))
        return {"n": _b64e(nonce), "c": _b64e(cipher), "m": _b64e(mac)}

    def _unpack_name(self, master: bytes, item: dict) -> str:
        if not isinstance(item, dict):
            return ""
        try:
            nonce = _b64d(str(item.get("n") or ""))
            cipher = _b64d(str(item.get("c") or ""))
            mac = _b64d(str(item.get("m") or ""))
        except (ValueError, TypeError):
            return ""
        raw = self._decrypt(master, nonce, mac, cipher)
        if raw is None:
            return ""
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return ""

    def _check_id(self, file_id: str) -> str:
        file_id = str(file_id or "")
        if not _ID_OK.match(file_id):
            raise LookupError("Ce fichier n'existe plus.")
        return file_id

    def _blob_path(self, file_id: str) -> Path:
        file_id = self._check_id(file_id)
        folder = self.blobs_dir.resolve()
        target = (folder / file_id).resolve()
        if target.parent != folder:
            raise LookupError("Ce fichier n'existe plus.")
        return target

    def _read_blob(self, master: bytes, file_id: str) -> bytes:
        path = self._blob_path(file_id)
        if not path.is_file():
            raise LookupError("Ce fichier n'existe plus.")
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise LookupError("Ce fichier n'existe plus.") from exc
        if len(raw) < 48:
            raise ValueError("Ce fichier est abîmé et ne peut pas être ouvert.")
        nonce, mac, cipher = raw[:16], raw[16:48], raw[48:]
        plain = self._decrypt(master, nonce, mac, cipher)
        if plain is None:
            raise ValueError("Ce fichier est abîmé et ne peut pas être ouvert.")
        return plain

    def _write_blob(self, file_id: str, master: bytes, plain: bytes) -> None:
        self._ensure()
        nonce, mac, cipher = self._encrypt(master, plain)
        path = self._blob_path(file_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(nonce + mac + cipher)
        _restrict(tmp)
        tmp.replace(path)
        _restrict(path)

    def _token(self) -> int:
        try:
            return self.index_path.stat().st_mtime_ns
        except OSError:
            return 0

    def _invalidate(self) -> None:
        self._sensitive = None
        self._blobs = None
        self._token_seen = None

    def _entry_name(self, master: bytes, item: dict) -> str:
        return self._unpack_name(master, item.get("name") if isinstance(item, dict) else None)

    def _info_of(self, file_id: str, item: dict, name: str) -> dict:
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        try:
            created = int(item.get("created") or 0)
        except (TypeError, ValueError):
            created = 0
        shown = name or "Fichier abîmé"
        return {
            "id": file_id,
            "name": shown,
            "size": size,
            "type": str(item.get("type") or "application/octet-stream"),
            "created": created,
        }

    def _collect_unlocked(self, data: dict, master: bytes) -> tuple[list[str], list[bytes]]:
        strings: list[str] = []
        blobs: list[bytes] = []
        for file_id, item in data["files"].items():
            if not isinstance(item, dict):
                continue
            name = self._entry_name(master, item)
            if len(name) >= MIN_NAME:
                strings.append(name)
            try:
                plain = self._read_blob(master, str(file_id))
            except (LookupError, ValueError, OSError):
                continue
            if len(plain) >= MIN_CONTENT:
                blobs.append(plain)
            if len(plain) <= MASK_TEXT_LIMIT:
                try:
                    text = plain.decode("utf-8")
                except UnicodeDecodeError:
                    text = ""
                if len(text) >= MIN_CONTENT:
                    strings.append(text)
            if MIN_CONTENT <= len(plain) <= BASE64_LIMIT:
                strings.append(base64.b64encode(plain).decode("ascii"))
            for run in _ascii_runs(plain):
                if run not in strings:
                    strings.append(run)
        strings = sorted({item for item in strings if item}, key=len, reverse=True)
        blobs = sorted({item for item in blobs if len(item) >= MIN_CONTENT}, key=len, reverse=True)
        return strings, blobs

    def _cached(self) -> tuple[list[str], list[bytes]]:
        token = self._token()
        if self._sensitive is None or self._token_seen != token:
            try:
                data = self._read()
            except ValueError:
                self._sensitive = []
                self._blobs = []
                self._token_seen = token
                return [], []
            if not data.get("salt") or not data["files"]:
                self._sensitive = []
                self._blobs = []
                self._token_seen = token
                return [], []
            master = self._salt_and_master(data)
            strings, blobs = self._collect_unlocked(data, master)
            self._sensitive = strings
            self._blobs = blobs
            self._token_seen = self._token()
        return list(self._sensitive or []), list(self._blobs or [])

    def sensitive_strings(self) -> list[str]:
        with self._lock:
            strings, _blobs = self._cached()
            return strings

    def backup_strings(self) -> list[str]:
        """Names and text contents long enough to scrub out of a plaintext backup."""
        return [item for item in self.sensitive_strings() if len(item) >= MIN_CONTENT]

    def backup_bytes(self) -> list[bytes]:
        with self._lock:
            _strings, blobs = self._cached()
            return blobs

    def redact(self, text: str) -> str:
        return _mask(text, self.sensitive_strings())

    def redact_data(self, data):
        return _walk(data, self.sensitive_strings())

    def public_list(self) -> list[dict]:
        with self._lock:
            try:
                data = self._read()
            except ValueError:
                raise
            if not data["files"]:
                return []
            master = self._salt_and_master(data) if data.get("salt") else b""
            items = []
            for file_id, item in data["files"].items():
                if not isinstance(item, dict):
                    continue
                name = self._entry_name(master, item) if master else ""
                items.append(self._info_of(str(file_id), item, name))
            items.sort(key=lambda row: (row["created"], row["id"]), reverse=True)
            return items

    def get_info(self, file_id: str) -> dict:
        file_id = self._check_id(file_id)
        with self._lock:
            data = self._read()
            item = data["files"].get(file_id)
            if not isinstance(item, dict):
                raise LookupError("Ce fichier n'existe plus.")
            master = self._salt_and_master(data)
            name = self._entry_name(master, item)
            return self._info_of(file_id, item, name)

    def read(self, file_id: str) -> bytes:
        file_id = self._check_id(file_id)
        with self._lock:
            data = self._read()
            if file_id not in data["files"]:
                raise LookupError("Ce fichier n'existe plus.")
            if not data.get("salt"):
                raise ValueError("Ce fichier est abîmé et ne peut pas être ouvert.")
            master = self._salt_and_master(data)
            return self._read_blob(master, file_id)

    def put(self, name: str, plain: bytes) -> dict:
        if not isinstance(plain, (bytes, bytearray)):
            raise ValueError("Le fichier n'a pas pu être lu.")
        plain = bytes(plain)
        if not plain:
            raise ValueError("Ce fichier est vide.")
        if len(plain) > MAX_BYTES:
            raise ValueError("Ce fichier dépasse 10 Mo.")
        name = clean_name(name)
        with self._lock:
            data = self._read() if self.index_path.is_file() else self._blank()
            master = self._salt_and_master(data)
            file_id = ""
            while not file_id or file_id in data["files"]:
                file_id = base64.urlsafe_b64encode(os.urandom(12)).decode("ascii").rstrip("=")
            self._write_blob(file_id, master, plain)
            data["files"][file_id] = {
                "name": self._pack_name(master, name),
                "type": _mime(name),
                "size": len(plain),
                "created": int(time.time()),
            }
            self._write(data)
            self._invalidate()
            return self._info_of(file_id, data["files"][file_id], name)

    def put_base64(self, name: str, content: str) -> dict:
        try:
            plain = base64.b64decode(content or "", validate=True)
        except (ValueError, TypeError):
            raise ValueError("Le fichier n'a pas pu être lu.")
        return self.put(name, plain)

    def delete(self, file_id: str) -> bool:
        try:
            file_id = self._check_id(file_id)
        except LookupError:
            return False
        with self._lock:
            if not self.index_path.is_file():
                return False
            data = self._read()
            if file_id not in data["files"]:
                return False
            del data["files"][file_id]
            self._write(data)
            self._invalidate()
            path = self._blob_path(file_id)
            try:
                path.unlink()
            except OSError:
                pass
            return True

    def preview(self, file_id: str) -> dict:
        info = self.get_info(file_id)
        plain = self.read(file_id)
        mime = info["type"]
        if mime in IMAGE_TYPES:
            return {**info, "kind": "image"}
        suffix = Path(info["name"]).suffix.lower()
        is_text = mime.startswith("text/") or suffix in TEXT_EXT or mime in {"application/json", "application/xml"}
        if is_text:
            chunk = plain[: TEXT_PREVIEW_BYTES + 1]
            try:
                text = chunk[:TEXT_PREVIEW_BYTES].decode("utf-8")
            except UnicodeDecodeError:
                text = chunk[:TEXT_PREVIEW_BYTES].decode("latin-1", errors="replace")
            return {**info, "kind": "text", "text": text, "truncated": len(plain) > TEXT_PREVIEW_BYTES}
        return {**info, "kind": "other"}

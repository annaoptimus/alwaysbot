"""A dated copy of the bot's data, kept outside the folder that updates replace.

Secret values are not copied in the clear. The encrypted vault is kept as
ciphertext. The machine key is outside this folder, so it is not part of the copy.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from alwaysbot.coffre import Coffre
from alwaysbot.datalock import gate_for, hold
from alwaysbot.erasure import load_register, merge_registers, reapply, save_register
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


def _coffre_material(home: Path) -> tuple[list[str], list[bytes]]:
    """Plaintext names and bytes of the confidential coffre, to scrub out of a copy.

    The coffre's own ciphertext is left untouched: that is what a restore decrypts.
    """
    if not (Path(home) / "coffre" / "index.json").is_file():
        return [], []
    try:
        box = Coffre.for_home(home)
        return box.backup_strings(), box.backup_bytes()
    except (OSError, ValueError):
        return [], []


def _coffre_ciphertext(path: Path, root: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    if "coffre" not in parts:
        return False
    if path.name.startswith("index.json"):
        return True
    return "blobs" in parts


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


def _scrub(root: Path, secrets: list[str], blobs: list[bytes] | None = None) -> None:
    items = sorted({item for item in secrets if isinstance(item, str) and len(item) >= 8}, key=len, reverse=True)
    raw_blobs = sorted(
        {bytes(item) for item in (blobs or []) if isinstance(item, (bytes, bytearray)) and len(item) >= 8},
        key=len,
        reverse=True,
    )
    if (not items and not raw_blobs) or not root.exists():
        return
    mask = MASK.encode("utf-8")
    for path in root.rglob("*"):
        if not path.is_file() or path.name in {"vault.json", "vault.json.tmp"}:
            continue
        if _coffre_ciphertext(path, root):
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
        for raw in raw_blobs:
            if raw in updated:
                updated = updated.replace(raw, mask)
        if updated != data:
            try:
                path.write_bytes(updated)
            except OSError:
                continue


# A backup is one folder: YYYYMMDD-HHMMSS, or the same name with -2, -3 when
# two copies share a second. "update" is the copy made before an update
# (AlwaysBot-backups). The others are added on top of that.
KINDS = ("regular", "update", "manual", "safety")
LABELS = {
    "regular": "Régulière",
    "update": "Avant mise à jour",
    "manual": "Manuelle",
    "safety": "Sécurité",
}
# Daily copies stay a week. The others are rarer, and a few are kept so a
# restore can still be undone and an update can still be undone.
KEEP = {"regular": 7, "update": 8, "manual": 10, "safety": 5}
REGULAR_INTERVAL = 24 * 60 * 60
_ID = re.compile(r"^[0-9]{8}-[0-9]{6}(?:-\d+)?$")
_PARTIAL_TTL = 3600


class BackupError(ValueError):
    """A backup that cannot be made or restored. The message is for the screen."""


def _zone():
    try:
        return ZoneInfo("Europe/Brussels")
    except Exception:
        return None


def when_label(ts: float) -> str:
    """Date and time in Brussels, the clock the rest of AlwaysBot uses."""
    zone = _zone()
    moment = datetime.fromtimestamp(ts, zone) if zone is not None else datetime.fromtimestamp(ts)
    return moment.strftime("%d/%m/%Y %H:%M")


def size_label(n: int) -> str:
    if n < 1024:
        return "%d o" % n
    if n < 1024 * 1024:
        text = "%.1f" % (n / 1024)
        unit = "Ko"
    else:
        text = "%.1f" % (n / (1024 * 1024))
        unit = "Mo"
    text = text.replace(".", ",")
    if text.endswith(",0"):
        text = text[:-2]
    return text + " " + unit


def _preserved(path: Path) -> bool:
    name = path.name
    return name in {".alwaysbot", "vault.key"} or name.endswith(".key")


def fingerprint(home: Path) -> str:
    """A hash of the data folder and the .env beside it. Secret values are not stored, only mixed in."""
    home = Path(home)
    digest = hashlib.sha256()
    files: list[Path] = []
    if home.exists():
        for path in home.rglob("*"):
            if not path.is_file() or _preserved(path):
                continue
            if any(_preserved(Path(part)) for part in path.relative_to(home).parts):
                continue
            if path.name.endswith(".tmp"):
                continue
            files.append(path)
    env = home.parent / ".env"
    if env.is_file():
        files.append(env)
    for path in sorted(files, key=lambda item: str(item)):
        if path == env:
            rel = ".env"
        else:
            rel = path.relative_to(home).as_posix()
        digest.update(rel.encode("utf-8", "replace"))
        digest.update(b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError:
            continue
        digest.update(b"\0")
    return digest.hexdigest()


def _folder_size(root: Path) -> int:
    total = 0
    if not root.exists():
        return 0
    for path in root.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
            except OSError:
                continue
    return total


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None


def _vault_file_clean(path: Path) -> bool:
    """A vault file in a backup must be ciphertext. A plaintext secret there is refused."""
    if not path.is_file():
        return True
    data = _read_json(path)
    if not isinstance(data, dict):
        return False
    secrets = data.get("secrets", {})
    if secrets is None:
        return True
    if not isinstance(secrets, dict):
        return False
    for item in secrets.values():
        if not isinstance(item, dict):
            return False
        if not all(isinstance(item.get(key), str) and item.get(key) for key in ("n", "c", "m")):
            return False
    return True


def _check_tree(root: Path) -> str:
    """Empty when the copy looks whole. Otherwise a French reason to refuse it."""
    data = root / "data"
    if not data.is_dir():
        return "Cette sauvegarde est incomplète."
    manifest_path = root / "backup.json"
    if manifest_path.is_file():
        manifest = _read_json(manifest_path)
        if not isinstance(manifest, dict) or manifest.get("v") != 1:
            return "Cette sauvegarde est abîmée."
        if manifest.get("complete") is not True:
            return "Cette sauvegarde est incomplète."
        if manifest.get("kind") not in KINDS:
            return "Cette sauvegarde est abîmée."
    for name in ("studio.json", "routines.json", "connectors.json", "inbox.json", "offline.json", "hosts.json"):
        path = data / name
        if path.is_file() and _read_json(path) is None:
            return "Cette sauvegarde est abîmée."
    if not _vault_file_clean(data / "vault.json"):
        return "Cette sauvegarde est abîmée."
    return ""


def _describe(path: Path) -> dict:
    manifest = _read_json(path / "backup.json") if (path / "backup.json").is_file() else None
    if not isinstance(manifest, dict):
        manifest = {}
    try:
        created = float(manifest.get("created") or path.stat().st_mtime)
    except (TypeError, ValueError, OSError):
        created = time.time()
    kind = manifest.get("kind") if manifest.get("kind") in KINDS else "update"
    reason = _check_tree(path)
    size = _folder_size(path)
    return {
        "id": path.name,
        "kind": kind if not reason else (kind if manifest.get("kind") in KINDS else "update"),
        "kind_label": LABELS.get(kind, "Avant mise à jour"),
        "created": created,
        "when": when_label(created),
        "bytes": size,
        "size": size_label(size),
        "ok": not reason,
        "error": reason,
        "fingerprint": str(manifest.get("fingerprint") or ""),
        "path": path,
    }


def _entries(dest_root: Path) -> list[Path]:
    dest_root = Path(dest_root)
    if not dest_root.is_dir():
        return []
    found = []
    for path in dest_root.iterdir():
        if path.is_dir() and _ID.match(path.name):
            found.append(path)
    return found


def list_backups(dest_root: Path) -> list[dict]:
    """Newest first. A partial folder is not a backup: the copy was still running."""
    items = [_describe(path) for path in _entries(dest_root)]
    items.sort(key=lambda item: (item["created"], item["id"]), reverse=True)
    return [{key: value for key, value in item.items() if key != "path"} for item in items]


def _find(dest_root: Path, backup_id: str) -> dict | None:
    if not isinstance(backup_id, str) or not _ID.match(backup_id):
        return None
    path = Path(dest_root) / backup_id
    if not path.is_dir():
        return None
    try:
        if path.resolve().parent != Path(dest_root).resolve():
            return None
    except OSError:
        return None
    return _describe(path)


def _state_path(dest_root: Path) -> Path:
    return Path(dest_root) / "state.json"


def _read_state(dest_root: Path) -> dict:
    data = _read_json(_state_path(dest_root))
    return data if isinstance(data, dict) else {}


def _write_state(dest_root: Path, state: dict) -> None:
    dest = Path(dest_root)
    dest.mkdir(parents=True, exist_ok=True)
    path = _state_path(dest)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _fresh_name(dest_root: Path) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = stamp
    index = 2
    while (dest_root / name).exists() or (dest_root / (name + ".partial")).exists():
        name = stamp + "-" + str(index)
        index += 1
    return name


def _copy_backup(home: Path, dest_root: Path, kind: str) -> Path:
    """Copy home into dest_root. The caller holds the data-folder gate."""
    if kind not in KINDS:
        raise BackupError("Ce type de sauvegarde n'existe pas.")
    home = Path(home)
    dest_root = Path(dest_root)
    dest_root.mkdir(parents=True, exist_ok=True)
    partial = dest_root / (_fresh_name(dest_root) + ".partial")
    partial.mkdir()
    try:
        digest = fingerprint(home)
        secrets = _vault_values(home)
        coffre_text, coffre_bytes = _coffre_material(home)
        secrets.extend(coffre_text)
        data_dest = partial / "data"
        data_dest.mkdir()
        if home.exists():
            shutil.copytree(home, data_dest, dirs_exist_ok=True, ignore=_ignore)
        env = home.parent / ".env"
        if env.is_file():
            text = env.read_text(encoding="utf-8")
            secrets.extend(_env_secret_values(text))
            (partial / ".env").write_text(_env_without_secrets(text), encoding="utf-8")
        _strip_json_files(partial)
        _scrub(partial, secrets, coffre_bytes)
        manifest = {
            "v": 1,
            "kind": kind,
            "created": time.time(),
            "complete": True,
            "fingerprint": digest,
        }
        (partial / "backup.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        final = dest_root / partial.name[: -len(".partial")]
        partial.rename(final)
        return final
    except Exception:
        shutil.rmtree(partial, ignore_errors=True)
        raise


def backup(home: Path, dest_root: Path, kind: str = "update") -> Path:
    """A dated copy. The default kind is the copy made before an update.

    The folder appears only when the copy is finished. A crash leaves a
    ".partial" directory, which is not a backup and cannot be restored.
    """
    home = Path(home)
    gate = gate_for(home)
    with hold(home):
        # hold() waits when another restore already has the gate. The gate is
        # also taken directly so this copy excludes writers for its whole run.
        gate.acquire()
        try:
            return _copy_backup(home, dest_root, kind)
        finally:
            gate.release()


def rotate(dest_root: Path, protect: tuple[str, ...] = ()) -> list[str]:
    """Drop the oldest copies past the retention, per kind.

    Incomplete copies are not counted. Ids in protect are kept even when they
    are the oldest, so the copy just restored is still there to read.
    """
    dest_root = Path(dest_root)
    removed: list[str] = []
    if not dest_root.is_dir():
        return removed
    now = time.time()
    protected = set(protect)
    for path in list(dest_root.iterdir()):
        if not path.is_dir() or not path.name.endswith(".partial"):
            continue
        try:
            stale = now - path.stat().st_mtime > _PARTIAL_TTL
        except OSError:
            stale = False
        if stale:
            shutil.rmtree(path, ignore_errors=True)
            removed.append(path.name)
    grouped: dict[str, list[dict]] = {kind: [] for kind in KEEP}
    for path in _entries(dest_root):
        item = _describe(path)
        if not item["ok"]:
            continue
        grouped.setdefault(item["kind"], []).append(item)
    for kind, keep in KEEP.items():
        survivors = sorted(grouped.get(kind, []), key=lambda item: (item["created"], item["id"]))
        while len(survivors) > keep:
            victim = next((item for item in survivors if item["id"] not in protected), None)
            if victim is None:
                break
            shutil.rmtree(victim["path"], ignore_errors=True)
            removed.append(victim["id"])
            survivors.remove(victim)
    return removed


def maybe_regular(home: Path, dest_root: Path, now: float | None = None, interval: float = REGULAR_INTERVAL) -> Path | None:
    """One regular copy per interval, and none when nothing has changed since the last copy."""
    home = Path(home)
    dest_root = Path(dest_root)
    moment = time.time() if now is None else float(now)
    dest_root.mkdir(parents=True, exist_ok=True)
    state = _read_state(dest_root)
    if "last_regular_at" in state and moment - float(state["last_regular_at"]) < interval:
        return None
    current = fingerprint(home)
    newest = None
    for path in _entries(dest_root):
        item = _describe(path)
        if not item["ok"] or not item["fingerprint"]:
            continue
        if newest is None or (item["created"], item["id"]) > (newest["created"], newest["id"]):
            newest = item
    if newest is not None and newest["fingerprint"] == current:
        state["last_regular_at"] = moment
        _write_state(dest_root, state)
        return None
    made = backup(home, dest_root, kind="regular")
    state["last_regular_at"] = moment
    _write_state(dest_root, state)
    rotate(dest_root)
    return made


def backup_now(home: Path, dest_root: Path) -> dict:
    """A manual copy, even when the data matches the previous one. The user asked for it."""
    made = backup(home, dest_root, kind="manual")
    rotate(dest_root)
    item = _describe(made)
    return {key: value for key, value in item.items() if key != "path"}


def _known_secrets(home: Path, backup_dir: Path) -> list[str]:
    found = _vault_values(home)
    texts, _blobs = _coffre_material(home)
    found.extend(texts)
    env = backup_dir / ".env"
    if env.is_file():
        try:
            found.extend(_env_secret_values(env.read_text(encoding="utf-8")))
        except (OSError, UnicodeError):
            pass
    live = home.parent / ".env"
    if live.is_file():
        try:
            found.extend(_env_secret_values(live.read_text(encoding="utf-8")))
        except (OSError, UnicodeError):
            pass
    return found


def _replace_tree(home: Path, payload: Path) -> None:
    """Put payload in the place of home. Key files that a backup never carries are kept."""
    home = Path(home)
    parent = home.parent
    token = "%x" % (time.time_ns() & 0xFFFFFFFF)
    retired = parent / (".retired-" + home.name + "-" + token)
    kept = parent / (".keys-" + home.name + "-" + token)
    moved = False
    try:
        if home.exists():
            kept.mkdir()
            for path in home.rglob("*"):
                if path.is_file() and _preserved(path):
                    rel = path.relative_to(home)
                    dest = kept / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, dest)
            home.rename(retired)
            moved = True
        payload.rename(home)
        if kept.exists():
            for path in kept.rglob("*"):
                if not path.is_file():
                    continue
                dest = home / path.relative_to(kept)
                if dest.exists():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
        if moved and retired.exists():
            shutil.rmtree(retired, ignore_errors=True)
    except Exception:
        if moved and retired.exists() and not home.exists():
            retired.rename(home)
        raise
    finally:
        shutil.rmtree(kept, ignore_errors=True)


def restore(home: Path, dest_root: Path, backup_id: str, hook=None) -> dict:
    """Replace the data folder with a backup.

    A damaged or unfinished copy is refused and the data stays as it is.
    A safety copy of the current data is made after the copy is accepted and
    before it replaces anything, so the restore itself can be undone.
    """
    home = Path(home)
    dest_root = Path(dest_root)
    chosen = _find(dest_root, backup_id)
    if chosen is None:
        raise BackupError("Cette sauvegarde est introuvable.")
    if not chosen["ok"]:
        raise BackupError(chosen["error"] or "Cette sauvegarde est abîmée.")
    gate = gate_for(home)
    gate.acquire()
    try:
        if hook is not None:
            hook()
        chosen = _find(dest_root, backup_id)
        if chosen is None:
            raise BackupError("Cette sauvegarde est introuvable.")
        if not chosen["ok"]:
            raise BackupError(chosen["error"] or "Cette sauvegarde est abîmée.")
        safety = _copy_backup(home, dest_root, "safety")
        # The live erasure register must survive the swap: an older backup does not
        # cancel an erasure, and the register is reapplied to the restored files.
        live_register = load_register(home)
        source = chosen["path"]
        payload = Path(tempfile.mkdtemp(prefix="alwaysbot-restore-", dir=str(home.parent)))
        try:
            shutil.copytree(source / "data", payload, dirs_exist_ok=True)
            secrets = _known_secrets(home, source)
            _texts, blobs = _coffre_material(home)
            _strip_json_files(payload)
            _scrub(payload, secrets, blobs)
            if not _vault_file_clean(payload / "vault.json"):
                raise BackupError("Cette sauvegarde est abîmée.")
            reason = ""
            # The staged tree has no manifest; check the json files the same way.
            for name in ("studio.json", "routines.json", "connectors.json", "vault.json"):
                path = payload / name
                if name == "vault.json":
                    continue
                if path.is_file() and _read_json(path) is None:
                    reason = "Cette sauvegarde est abîmée."
            if reason:
                raise BackupError(reason)
            _replace_tree(home, payload)
            payload = None
        finally:
            if payload is not None and payload.exists():
                shutil.rmtree(payload, ignore_errors=True)
        secrets = _known_secrets(home, source)
        _texts, blobs = _coffre_material(home)
        _strip_json_files(home)
        _scrub(home, secrets, blobs)
        env_src = source / ".env"
        if env_src.is_file():
            try:
                text = _env_without_secrets(env_src.read_text(encoding="utf-8"))
            except (OSError, UnicodeError):
                text = ""
            for secret in secrets:
                if isinstance(secret, str) and len(secret) >= 8 and secret in text:
                    text = text.replace(secret, MASK)
            (home.parent / ".env").write_text(text, encoding="utf-8")
        merged = merge_registers(live_register, load_register(home))
        save_register(home, merged)
        reapply(home, merged)
        rotate(dest_root, protect=(backup_id, safety.name))
        safety_item = _describe(safety)
        return {
            "ok": True,
            "restored": backup_id,
            "safety": safety_item["id"],
            "safety_when": safety_item["when"],
        }
    finally:
        gate.release()


def default_dest() -> Path:
    """The same folder the update script fills, outside the directory an update replaces."""
    raw = os.environ.get("ALWAYSBOT_BACKUP_DEST", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / "AlwaysBot-backups"


def auto_enabled(home: Path) -> bool:
    """Regular copies run for a real data folder. A test folder under the temp dir does not start them."""
    flag = os.environ.get("ALWAYSBOT_BACKUP_AUTO", "").strip().lower()
    if flag in {"0", "off", "non", "no", "false"}:
        return False
    if flag in {"1", "on", "oui", "yes", "true"}:
        return True
    try:
        Path(home).resolve().relative_to(Path(tempfile.gettempdir()).resolve())
    except ValueError:
        return True
    return False

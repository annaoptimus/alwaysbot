"""Files of a project, stored in the project's own folder and shown in the library."""

from __future__ import annotations

import base64
import binascii
import mimetypes
import re
import time
from pathlib import Path

from alwaysbot.datalock import hold

MAX_BYTES = 10 * 1024 * 1024
TEXT_PREVIEW_BYTES = 200 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css",
            ".yml", ".yaml", ".toml", ".ini", ".log", ".xml", ".sh", ".sql"}


def clean_name(name: str) -> str:
    """Keep a plain file name: no folders, no control characters, no hidden dot files."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    name = name.lstrip(".").strip()
    if not name:
        raise ValueError("Le nom du fichier est vide.")
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 10:
            name = stem[: 119 - len(ext)] + "." + ext
        else:
            name = name[:120]
    return name


def _project_id(project_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", project_id or ""):
        raise LookupError("Ce projet n'existe plus.")
    return project_id


class ProjectFiles:
    def __init__(self, root: Path):
        self.root = Path(root)

    def folder(self, project_id: str) -> Path:
        folder = self.root / _project_id(project_id) / "files"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _free_name(self, folder: Path, name: str) -> str:
        if not (folder / name).exists():
            return name
        stem, dot, ext = name.rpartition(".")
        if not dot:
            stem, ext = name, ""
        index = 2
        while True:
            candidate = stem + " (" + str(index) + ")" + ("." + ext if dot else "")
            if not (folder / candidate).exists():
                return candidate
            index += 1

    def save(self, project_id: str, name: str, data: bytes) -> dict:
        with hold(self.root):
            return self._save(project_id, name, data)

    def _save(self, project_id: str, name: str, data: bytes) -> dict:
        if len(data) > MAX_BYTES:
            raise ValueError("Ce fichier dépasse 10 Mo.")
        folder = self.folder(project_id)
        final = self._free_name(folder, clean_name(name))
        (folder / final).write_bytes(data)
        return self._info(folder / final)

    def save_base64(self, project_id: str, name: str, content: str) -> dict:
        try:
            data = base64.b64decode(content or "", validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("Le fichier n'a pas pu être lu.")
        return self.save(project_id, name, data)

    def list(self, project_id: str) -> list[dict]:
        folder = self.folder(project_id)
        files = [self._info(path) for path in folder.iterdir() if path.is_file() and not path.name.startswith(".")]
        files.sort(key=lambda item: item["modified"], reverse=True)
        return files

    def path(self, project_id: str, name: str) -> Path:
        folder = self.folder(project_id).resolve()
        target = (folder / clean_name(name)).resolve()
        if target.parent != folder or not target.is_file():
            raise LookupError("Ce fichier n'existe plus.")
        return target

    def delete(self, project_id: str, name: str) -> None:
        with hold(self.root):
            self.path(project_id, name).unlink()

    def preview(self, project_id: str, name: str) -> dict:
        target = self.path(project_id, name)
        info = self._info(target)
        mime = info["type"]
        if mime in IMAGE_TYPES:
            return {**info, "kind": "image"}
        if mime == "application/pdf":
            return {**info, "kind": "pdf"}
        is_text = mime.startswith("text/") or target.suffix.lower() in TEXT_EXT or mime in {"application/json", "application/xml"}
        if is_text:
            raw = target.read_bytes()[: TEXT_PREVIEW_BYTES + 1]
            try:
                text = raw[:TEXT_PREVIEW_BYTES].decode("utf-8")
                return {**info, "kind": "text", "text": text, "truncated": len(raw) > TEXT_PREVIEW_BYTES}
            except UnicodeDecodeError:
                try:
                    return {**info, "kind": "text", "text": raw[:TEXT_PREVIEW_BYTES].decode("latin-1"), "truncated": len(raw) > TEXT_PREVIEW_BYTES}
                except UnicodeDecodeError:
                    pass
        return {**info, "kind": "other"}

    @staticmethod
    def _info(path: Path) -> dict:
        stat = path.stat()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return {"name": path.name, "size": stat.st_size, "modified": int(stat.st_mtime), "type": mime}

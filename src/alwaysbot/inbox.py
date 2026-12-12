"""Per-person conversation list: pins stay on top, activity sorts the rest."""

from __future__ import annotations

import json
from pathlib import Path

from alwaysbot.datalock import hold


class Inbox:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"items": []})

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        with hold(self.path):
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _item(self, data: dict, item_id: str) -> dict:
        for item in data["items"]:
            if item["id"] == item_id:
                return item
        item = {
            "id": item_id,
            "title": item_id,
            "pinned": False,
            "pin_order": 0,
            "starred": False,
            "unread": False,
            "archived": False,
            "muted": False,
            "updated_at": 0,
            "preview": "",
        }
        data["items"].append(item)
        return item

    def touch(self, item_id: str, preview: str, when: int) -> None:
        with hold(self.path):
            self._touch(item_id, preview, when)

    def _touch(self, item_id: str, preview: str, when: int) -> None:
        data = self._read()
        item = self._item(data, item_id)
        item["preview"] = preview
        item["updated_at"] = when
        item["unread"] = True
        if item["archived"]:
            item["archived"] = False
        self._write(data)

    def set_flag(self, item_id: str, flag: str, value) -> None:
        with hold(self.path):
            self._set_flag(item_id, flag, value)

    def _set_flag(self, item_id: str, flag: str, value) -> None:
        if flag not in {"pinned", "starred", "unread", "archived", "muted"}:
            raise ValueError("unknown flag")
        data = self._read()
        item = self._item(data, item_id)
        item[flag] = value
        if flag == "pinned" and value:
            orders = [other["pin_order"] for other in data["items"] if other["pinned"]]
            item["pin_order"] = (max(orders) if orders else 0) + 1
        self._write(data)

    def visible(self) -> list[dict]:
        items = [item for item in self._read()["items"] if not item["archived"]]
        pinned = [item for item in items if item["pinned"]]
        rest = [item for item in items if not item["pinned"]]
        pinned.sort(key=lambda item: item["pin_order"])
        rest.sort(key=lambda item: item["updated_at"], reverse=True)
        return pinned + rest

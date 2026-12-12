"""One task list. Moving a card that someone else just moved asks for confirmation."""

from __future__ import annotations

import json
from pathlib import Path

from alwaysbot.datalock import hold

COLUMNS = ["todo", "doing", "done"]


class Board:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"tasks": [], "notices": [], "seq": 0})

    def _read(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        with hold(self.path):
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def add(self, title: str, assignee: str = "") -> dict:
        with hold(self.path):
            return self._add(title, assignee)

    def _add(self, title: str, assignee: str = "") -> dict:
        data = self._read()
        data["seq"] += 1
        task = {
            "id": "t" + str(data["seq"]),
            "title": title,
            "column": "todo",
            "assignee": assignee,
            "updated_by": "",
        }
        data["tasks"].append(task)
        self._write(data)
        return task

    def move(self, task_id: str, column: str, actor: str, confirm: bool = False) -> dict:
        with hold(self.path):
            return self._move(task_id, column, actor, confirm)

    def _move(self, task_id: str, column: str, actor: str, confirm: bool = False) -> dict:
        if column not in COLUMNS:
            raise ValueError("unknown column")
        data = self._read()
        task = next((item for item in data["tasks"] if item["id"] == task_id), None)
        if task is None:
            raise ValueError("missing task")
        previous_actor = task["updated_by"]
        changed_by_someone_else = previous_actor not in ("", actor) and task["column"] != column
        if changed_by_someone_else and not confirm:
            return {
                "ok": False,
                "need_confirm": True,
                "task_id": task_id,
                "current_column": task["column"],
                "moved_by": previous_actor,
            }
        task["column"] = column
        task["updated_by"] = actor
        if changed_by_someone_else and confirm:
            data["notices"].append(
                {
                    "task_id": task_id,
                    "actor": actor,
                    "column": column,
                    "for": previous_actor,
                }
            )
        self._write(data)
        return {"ok": True, "task": task}

    def tasks(self) -> list[dict]:
        return self._read()["tasks"]

    def notices_for(self, actor: str) -> list[dict]:
        return [notice for notice in self._read()["notices"] if notice["for"] == actor]

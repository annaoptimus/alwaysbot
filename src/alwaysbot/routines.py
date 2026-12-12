"""Routines : heure, jour, et déclencheur. Historique de chaque passage.

A routine belongs to a bot: a name, an instruction, an optional schedule
(a time of day in Europe/Brussels, on chosen days of the week, or once on a
date), and an optional webhook trigger protected by a secret. Every run is
kept in the history: when, why, status, duration, result or error.
"""

from __future__ import annotations

import hmac
import json
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from alwaysbot.datalock import GatedLock, hold

try:
    from zoneinfo import ZoneInfo
    BRUSSELS = ZoneInfo("Europe/Brussels")
except Exception:  # no time zone data on this machine
    BRUSSELS = None

ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]
DAY_SHORT = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
MAX_NAME = 80
MAX_INSTRUCTION = 8000
KEEP_RUNS = 400  # runs kept in the history of one routine
# A slot missed while the server was stopped still runs if it is less than this old.
CATCH_UP_SECONDS = 6 * 3600
REASONS = ("schedule", "trigger", "manual")
STATUSES = ("running", "ok", "draft", "error", "paused", "skipped")


def _now() -> float:
    return time.time()


def local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, BRUSSELS)


def parse_time(value) -> str:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError("L'heure doit être au format HH:MM.")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("L'heure doit être au format HH:MM.")
    return "%02d:%02d" % (hour, minute)


def parse_days(value) -> list[int]:
    if value is None:
        return list(ALL_DAYS)
    if not isinstance(value, (list, tuple)):
        raise ValueError("Les jours doivent être une liste.")
    days = set()
    for item in value:
        if isinstance(item, bool):
            raise ValueError("Jour inconnu.")
        try:
            day = int(item)
        except (TypeError, ValueError):
            raise ValueError("Jour inconnu.")
        if day not in ALL_DAYS:
            raise ValueError("Jour inconnu (0 = lundi … 6 = dimanche).")
        days.add(day)
    if not days:
        raise ValueError("Choisis au moins un jour.")
    return sorted(days)


def parse_date(value) -> str:
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError("La date doit être au format AAAA-MM-JJ.")


def _at(day: date, hhmm: str) -> float:
    hour, minute = (int(p) for p in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=BRUSSELS).timestamp()


def _slot_key(ts: float) -> str:
    return local(ts).strftime("%Y-%m-%dT%H:%M")


def once_at(routine: dict) -> float | None:
    schedule = routine.get("schedule") or {}
    if schedule.get("type") != "once":
        return None
    try:
        return _at(date.fromisoformat(schedule["date"]), schedule["time"])
    except (KeyError, ValueError):
        return None


def slots_between(routine: dict, start: float, end: float) -> list[float]:
    """Scheduled moments in (start, end], for a weekly schedule."""
    schedule = routine.get("schedule") or {}
    if schedule.get("type") != "weekly" or end <= start:
        return []
    days = schedule.get("days") or ALL_DAYS
    hhmm = schedule.get("time") or "09:00"
    first = local(start).date() - timedelta(days=1)
    last = local(end).date()
    found = []
    day = first
    while day <= last:
        if day.weekday() in days:
            ts = _at(day, hhmm)
            if start < ts <= end:
                found.append(ts)
        day += timedelta(days=1)
    return sorted(found)


def next_run(routine: dict, now: float) -> float | None:
    """The next scheduled moment strictly after now, or None."""
    if not routine.get("enabled"):
        return None
    schedule = routine.get("schedule") or {}
    if schedule.get("type") == "once":
        ts = once_at(routine)
        done = routine.get("once_done")
        return ts if ts is not None and not done and ts > now else None
    if schedule.get("type") == "weekly":
        ahead = slots_between(routine, now, now + 8 * 86400)
        return ahead[0] if ahead else None
    return None


def schedule_label(schedule: dict | None) -> str:
    schedule = schedule or {}
    kind = schedule.get("type")
    if kind == "weekly":
        days = sorted(schedule.get("days") or ALL_DAYS)
        if days == ALL_DAYS:
            when = "Tous les jours"
        elif days == [0, 1, 2, 3, 4]:
            when = "En semaine"
        elif days == [5, 6]:
            when = "Le week-end"
        else:
            when = ", ".join(DAY_SHORT[d] for d in days)
        return when + " à " + str(schedule.get("time") or "")
    if kind == "once":
        try:
            day = date.fromisoformat(schedule.get("date") or "")
            return "Une fois le " + day.strftime("%d/%m/%Y") + " à " + str(schedule.get("time") or "")
        except ValueError:
            return "Une fois"
    return "Sans horaire"


class Routines:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = GatedLock(self.path.parent)
        if not self.path.exists():
            self._write({"seq": 0, "routines": [], "runs": []})

    def _read(self) -> dict:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.setdefault("seq", 0)
        data.setdefault("routines", [])
        data.setdefault("runs", [])
        return data

    def _write(self, data: dict) -> None:
        with hold(self.path):
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def _next(self, data: dict, prefix: str) -> str:
        data["seq"] = int(data.get("seq") or 0) + 1
        return prefix + str(data["seq"])

    @staticmethod
    def _find(data: dict, routine_id: str) -> dict:
        for routine in data["routines"]:
            if routine["id"] == routine_id:
                return routine
        raise LookupError("Cette routine n'existe plus.")

    # ---- validation ----------------------------------------------------

    @staticmethod
    def _clean_name(value) -> str:
        name = " ".join(str(value or "").split())
        if not name:
            raise ValueError("Donne un nom à la routine.")
        if len(name) > MAX_NAME:
            raise ValueError("Le nom est trop long : 80 caractères au plus.")
        return name

    @staticmethod
    def _clean_instruction(value) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("Écris ce que le bot doit faire (la consigne).")
        if len(text) > MAX_INSTRUCTION:
            raise ValueError("La consigne est trop longue : 8000 caractères au plus.")
        return text

    @staticmethod
    def _clean_schedule(value) -> dict:
        if not value or not isinstance(value, dict) or (value.get("type") or "none") == "none":
            return {"type": "none"}
        kind = value.get("type")
        if kind == "weekly":
            return {"type": "weekly", "time": parse_time(value.get("time")), "days": parse_days(value.get("days"))}
        if kind == "once":
            return {"type": "once", "time": parse_time(value.get("time")), "date": parse_date(value.get("date"))}
        raise ValueError("Horaire inconnu.")

    # ---- public view ---------------------------------------------------

    def _public(self, data: dict, routine: dict, now: float) -> dict:
        runs = [r for r in data["runs"] if r.get("routine_id") == routine["id"]]
        last = max(runs, key=lambda r: r.get("started_at") or 0) if runs else None
        out = {k: v for k, v in routine.items()}
        out["schedule_label"] = schedule_label(routine.get("schedule"))
        out["next_run"] = next_run(routine, now)
        out["runs"] = len(runs)
        out["last_run"] = dict(last) if last else None
        out["once_done"] = bool(routine.get("once_done"))
        return out

    def list(self, bot_id: str = "", now: float | None = None) -> list[dict]:
        now = _now() if now is None else now
        with self.lock:
            data = self._read()
            items = [r for r in data["routines"] if not bot_id or r.get("bot_id") == bot_id]
            return [self._public(data, r, now) for r in items]

    def get(self, routine_id: str, now: float | None = None) -> dict:
        now = _now() if now is None else now
        with self.lock:
            data = self._read()
            return self._public(data, self._find(data, routine_id), now)

    def bot_of(self, routine_id: str) -> str:
        with self.lock:
            return str(self._find(self._read(), routine_id).get("bot_id") or "")

    # ---- create, edit, enable, delete ------------------------------------

    def create(self, bot_id: str, fields: dict, now: float | None = None) -> dict:
        now = _now() if now is None else now
        name = self._clean_name(fields.get("name"))
        instruction = self._clean_instruction(fields.get("instruction"))
        schedule = self._clean_schedule(fields.get("schedule"))
        trigger = fields.get("trigger")
        trigger = True if trigger is None else bool(trigger)
        with self.lock:
            data = self._read()
            routine = {
                "id": self._next(data, "r"),
                "bot_id": bot_id,
                "name": name,
                "instruction": instruction,
                "schedule": schedule,
                "trigger": trigger,
                "secret": secrets.token_urlsafe(18),
                "enabled": bool(fields.get("enabled", True)),
                "created_at": int(now),
                "updated_at": int(now),
                # Slots at or before this moment are not run: a new routine waits for its next slot.
                "checked_until": now,
                "once_done": False,
                "chat_id": "",
            }
            data["routines"].append(routine)
            self._write(data)
            return self._public(data, routine, now)

    def update(self, routine_id: str, fields: dict, now: float | None = None) -> dict:
        now = _now() if now is None else now
        with self.lock:
            data = self._read()
            routine = self._find(data, routine_id)
            if "name" in fields:
                routine["name"] = self._clean_name(fields.get("name"))
            if "instruction" in fields:
                routine["instruction"] = self._clean_instruction(fields.get("instruction"))
            if "schedule" in fields:
                schedule = self._clean_schedule(fields.get("schedule"))
                if schedule != routine.get("schedule"):
                    routine["schedule"] = schedule
                    routine["checked_until"] = now
                    routine["once_done"] = False
            if "trigger" in fields:
                routine["trigger"] = bool(fields.get("trigger"))
            if "enabled" in fields:
                self._set_enabled(routine, bool(fields.get("enabled")), now)
            routine["updated_at"] = int(now)
            self._write(data)
            return self._public(data, routine, now)

    @staticmethod
    def _set_enabled(routine: dict, enabled: bool, now: float) -> None:
        if enabled and not routine.get("enabled"):
            # Slots missed while the routine was off are not run.
            routine["checked_until"] = max(float(routine.get("checked_until") or 0), now)
        routine["enabled"] = enabled

    def set_enabled(self, routine_id: str, enabled: bool, now: float | None = None) -> dict:
        return self.update(routine_id, {"enabled": bool(enabled)}, now)

    def new_secret(self, routine_id: str, now: float | None = None) -> dict:
        now = _now() if now is None else now
        with self.lock:
            data = self._read()
            routine = self._find(data, routine_id)
            routine["secret"] = secrets.token_urlsafe(18)
            routine["trigger"] = True
            self._write(data)
            return self._public(data, routine, now)

    def delete(self, routine_id: str) -> dict:
        with self.lock:
            data = self._read()
            routine = self._find(data, routine_id)
            data["routines"] = [r for r in data["routines"] if r["id"] != routine_id]
            data["runs"] = [r for r in data["runs"] if r.get("routine_id") != routine_id]
            self._write(data)
            return routine

    def set_chat(self, routine_id: str, chat_id: str) -> None:
        with self.lock:
            data = self._read()
            try:
                routine = self._find(data, routine_id)
            except LookupError:
                return
            routine["chat_id"] = chat_id
            self._write(data)

    def check_secret(self, routine_id: str, given: str) -> dict | None:
        """The routine when the webhook secret matches and its trigger is on, else None."""
        with self.lock:
            data = self._read()
            routine = next((r for r in data["routines"] if r["id"] == routine_id), None)
            if routine is None or not routine.get("trigger"):
                return None
            secret = str(routine.get("secret") or "")
            if not secret or not given or not hmac.compare_digest(secret.encode(), str(given).encode()):
                return None
            return dict(routine)

    # ---- scheduling ------------------------------------------------------

    def due(self, now: float | None = None) -> list[tuple[str, float]]:
        """Scheduled runs due at `now`, each slot claimed once (kept on disk, so a restart does not rerun it).

        Returns (routine_id, slot time). A slot older than CATCH_UP_SECONDS is passed over.
        """
        now = _now() if now is None else now
        claimed: list[tuple[str, float]] = []
        with self.lock:
            data = self._read()
            changed = False
            for routine in data["routines"]:
                schedule = routine.get("schedule") or {}
                if not routine.get("enabled") or schedule.get("type") not in ("weekly", "once"):
                    continue
                since = float(routine.get("checked_until") or routine.get("created_at") or now)
                if schedule.get("type") == "once":
                    ts = once_at(routine)
                    if routine.get("once_done") or ts is None or ts > now:
                        continue
                    routine["once_done"] = True
                    routine["enabled"] = False
                    changed = True
                    if ts > since and now - ts <= CATCH_UP_SECONDS:
                        claimed.append((routine["id"], ts))
                    continue
                slots = slots_between(routine, since, now)
                routine["checked_until"] = now
                changed = True
                fresh = [ts for ts in slots if now - ts <= CATCH_UP_SECONDS]
                if fresh:
                    # Several slots missed (server stopped): one catch-up run, not one per slot.
                    claimed.append((routine["id"], fresh[-1]))
            if changed:
                self._write(data)
        return claimed

    # ---- history ---------------------------------------------------------

    def start_run(self, routine_id: str, reason: str, slot: float | None = None, now: float | None = None) -> dict:
        now = _now() if now is None else now
        if reason not in REASONS:
            raise ValueError("raison inconnue")
        with self.lock:
            data = self._read()
            routine = self._find(data, routine_id)
            run = {
                "id": self._next(data, "p"),
                "routine_id": routine_id,
                "bot_id": routine.get("bot_id") or "",
                "reason": reason,
                "slot": slot,
                "started_at": now,
                "ended_at": None,
                "duration_ms": None,
                "status": "running",
                "result": "",
                "error": "",
                "chat_id": "",
                "model": "",
            }
            data["runs"].append(run)
            mine = [r for r in data["runs"] if r.get("routine_id") == routine_id]
            if len(mine) > KEEP_RUNS:
                drop = {r["id"] for r in sorted(mine, key=lambda r: r.get("started_at") or 0)[: len(mine) - KEEP_RUNS]}
                data["runs"] = [r for r in data["runs"] if r["id"] not in drop]
            self._write(data)
            return dict(run)

    def finish_run(self, run_id: str, status: str, result: str = "", error: str = "", chat_id: str = "",
                   model: str = "", now: float | None = None) -> dict | None:
        now = _now() if now is None else now
        if status not in STATUSES:
            raise ValueError("statut inconnu")
        with self.lock:
            data = self._read()
            run = next((r for r in data["runs"] if r["id"] == run_id), None)
            if run is None:
                return None
            run["status"] = status
            run["ended_at"] = now
            run["duration_ms"] = max(0, int(round((now - float(run.get("started_at") or now)) * 1000)))
            run["result"] = str(result or "")[:20000]
            run["error"] = str(error or "")[:2000]
            if chat_id:
                run["chat_id"] = chat_id
            if model:
                run["model"] = model
            self._write(data)
            return dict(run)

    def skip_run(self, routine_id: str, reason: str, status: str, note: str, slot: float | None = None,
                 now: float | None = None) -> dict:
        run = self.start_run(routine_id, reason, slot, now)
        return self.finish_run(run["id"], status, error=note, now=now) or run

    def history(self, routine_id: str, limit: int = 100) -> list[dict]:
        with self.lock:
            data = self._read()
            self._find(data, routine_id)
            runs = [dict(r) for r in data["runs"] if r.get("routine_id") == routine_id]
            runs.sort(key=lambda r: r.get("started_at") or 0, reverse=True)
            return runs[:limit]

    def recover(self, now: float | None = None) -> int:
        """After a restart, runs left 'running' are marked as interrupted."""
        now = _now() if now is None else now
        with self.lock:
            data = self._read()
            count = 0
            for run in data["runs"]:
                if run.get("status") == "running":
                    run["status"] = "error"
                    run["error"] = "Interrompu par un arrêt d'AlwaysBot."
                    run["ended_at"] = now
                    run["duration_ms"] = max(0, int(round((now - float(run.get("started_at") or now)) * 1000)))
                    count += 1
            if count:
                self._write(data)
            return count

"""Erase one person's data, and keep only the accounting the law still requires.

Belgium keeps supporting accounting documents for 7 years. That duration is
the default and can be changed with ALWAYSBOT_ACCOUNTING_YEARS (1 to 30).
What stays is the minimum: amounts, dates and references. Message text,
names and files do not stay in the product.

A register of erasures (who, by which name, and the reduced accounting)
is reapplied when a backup is restored, so an old copy cannot put the
erased data back into circulation. The register is not the journal: the
journal records the erasure without the person's name or their messages.
"""

from __future__ import annotations

import json
import os
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from alwaysbot.coffre import Coffre
from alwaysbot.datalock import hold
from alwaysbot.journal import Journal
from alwaysbot.memory import Memory
from alwaysbot.project_files import TEXT_EXT

# Pièces comptables, Belgique. Override with ALWAYSBOT_ACCOUNTING_YEARS.
DEFAULT_ACCOUNTING_YEARS = 7

_PROTECTED = {
    "studio.json", "journal.json", "erasures.json", "vault.json", "connectors.json",
    "routines.json", "offline.json", "inbox.json", "hosts.json", "board.json",
    "auth.json", "config.json", "backup.json",
}
_PHOTO_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
_TEXT_EXT = set(TEXT_EXT) | {".txt", ".md", ".markdown", ".csv", ".json"}
_COUNT_KEYS = (
    "chats", "messages", "memory", "photos", "files", "access",
    "journal", "accounting", "mentions",
)


def person_key(raw: str) -> str:
    """Same identity as a project member: trimmed, one line, lowercase."""
    return " ".join(str(raw or "").split()).lower()


def accounting_years(override: int | None = None) -> int:
    """How long reduced accounting is kept. Invalid values fall back to 7."""
    if override is None:
        raw = os.environ.get("ALWAYSBOT_ACCOUNTING_YEARS", "").strip()
        if not raw:
            return DEFAULT_ACCOUNTING_YEARS
        try:
            override = int(raw)
        except ValueError:
            return DEFAULT_ACCOUNTING_YEARS
    if isinstance(override, bool) or not isinstance(override, int):
        return DEFAULT_ACCOUNTING_YEARS
    if override < 1 or override > 30:
        return DEFAULT_ACCOUNTING_YEARS
    return override


def law_text(years: int) -> str:
    if years == DEFAULT_ACCOUNTING_YEARS:
        return "Belgique : les pièces comptables sont conservées 7 ans."
    return (
        "Conservation de %d ans (réglage actuel). "
        "Par défaut, 7 ans : la durée belge pour les pièces comptables."
    ) % years


def _zone():
    try:
        return ZoneInfo("Europe/Brussels")
    except Exception:
        return None


def plus_years(ts: float, years: int) -> int:
    """The same calendar moment, years later, on the Brussels clock."""
    zone = _zone()
    moment = datetime.fromtimestamp(float(ts), zone) if zone is not None else datetime.fromtimestamp(float(ts))
    day = 28 if moment.month == 2 and moment.day == 29 else moment.day
    later = moment.replace(year=moment.year + years, day=day)
    return int(later.timestamp())


def until_label(ts: int) -> str:
    zone = _zone()
    moment = datetime.fromtimestamp(int(ts), zone) if zone is not None else datetime.fromtimestamp(int(ts))
    return moment.strftime("%d/%m/%Y")


def _read_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with hold(path):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def _fold_map(text: str) -> tuple[str, list[int]]:
    folded: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(str(text or "")):
        for piece in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(piece):
                continue
            folded.append(piece.lower())
            origin.append(index)
    return "".join(folded), origin


def _boundary(char: str) -> bool:
    return not char or not (char.isalnum() or char == "_")


def _needles(person: dict) -> list[str]:
    cached = person.get("needles")
    if isinstance(cached, list):
        return cached
    found: list[str] = []
    raws = [person.get("id") or ""]
    raws.extend(person.get("names") or [])
    for raw in raws:
        folded = _fold_map(str(raw))[0].strip()
        if len(folded) < 3 or folded in found:
            continue
        found.append(folded)
    found.sort(key=len, reverse=True)
    person["needles"] = found
    return found


def _spans(text: str, person: dict) -> list[tuple[int, int]]:
    folded, origin = _fold_map(text)
    if not folded or not origin:
        return []
    spans: list[tuple[int, int]] = []
    for needle in _needles(person):
        start = 0
        while True:
            found = folded.find(needle, start)
            if found < 0:
                break
            before = folded[found - 1] if found else ""
            after_at = found + len(needle)
            after = folded[after_at] if after_at < len(folded) else ""
            if _boundary(before) and _boundary(after):
                spans.append((origin[found], origin[after_at - 1] + 1))
            start = found + 1
    if not spans:
        return []
    spans.sort()
    merged = [spans[0]]
    for left, right in spans[1:]:
        if left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    return merged


def mentions(text: str, person: dict) -> bool:
    return bool(_spans(str(text or ""), person))


def redact(text: str, person: dict) -> str:
    raw = str(text or "")
    spans = _spans(raw, person)
    if not spans:
        return raw
    out = []
    cursor = 0
    for left, right in spans:
        out.append(raw[cursor:left])
        out.append("…")
        cursor = right
    out.append(raw[cursor:])
    cleaned = "".join(out)
    return cleaned if cleaned.strip() else "…"


def same_person(value, person: dict) -> bool:
    key = person_key(value)
    if not key:
        return False
    if key == person["id"] or key == "owner":
        return key == person["id"]
    return key in person.get("name_keys") or set()


def _blank_counts() -> dict:
    return {key: 0 for key in _COUNT_KEYS} | {"until": 0}


def _add_name(names: list[str], value) -> None:
    clean = " ".join(str(value or "").split())
    if not clean or person_key(clean) == "owner":
        return
    if clean not in names:
        names.append(clean)


def build_person(home: Path, person_id: str, aliases=None) -> dict:
    """The identity to match: the member id, plus the names and emails already stored."""
    person_id = person_key(person_id)
    names: list[str] = []
    _add_name(names, person_id)
    for alias in aliases or []:
        _add_name(names, alias)
    data = _read_json(Path(home) / "studio.json") or {}
    if isinstance(data, dict):
        for project in data.get("projects") or []:
            if not isinstance(project, dict):
                continue
            for member in project.get("members") or []:
                if isinstance(member, dict) and person_key(member.get("id")) == person_id:
                    _add_name(names, member.get("name"))
                    _add_name(names, member.get("id"))
    journal = _read_json(Path(home) / "journal.json") or {}
    if isinstance(journal, dict):
        for entry in journal.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            if person_key(entry.get("who_id")) == person_id:
                _add_name(names, entry.get("who"))
                _add_name(names, entry.get("who_id"))
            if person_key(entry.get("actor")) == person_id:
                _add_name(names, entry.get("actor_name"))
                _add_name(names, entry.get("actor"))
    register = load_register(home)
    for item in register["people"]:
        if item.get("id") == person_id:
            for name in item.get("names") or []:
                _add_name(names, name)
    titled = [name for name in names if any(char.isupper() for char in name)]
    display = titled[0] if titled else (names[0] if names else person_id)
    return {
        "id": person_id,
        "names": names,
        "name_keys": {person_key(name) for name in names if person_key(name)},
        "display": display,
    }


def load_register(home: Path) -> dict:
    data = _read_json(Path(home) / "erasures.json")
    people = []
    if isinstance(data, dict) and isinstance(data.get("people"), list):
        for item in data["people"]:
            if not isinstance(item, dict):
                continue
            person_id = person_key(item.get("id"))
            if not person_id or person_id == "owner":
                continue
            names = []
            for name in item.get("names") or []:
                _add_name(names, name)
            accounting = []
            for stub in item.get("accounting") or []:
                if isinstance(stub, dict) and stub.get("id"):
                    accounting.append(dict(stub))
            try:
                erased_at = int(item.get("erased_at") or 0)
            except (TypeError, ValueError):
                erased_at = 0
            try:
                years = int(item.get("years") or DEFAULT_ACCOUNTING_YEARS)
            except (TypeError, ValueError):
                years = DEFAULT_ACCOUNTING_YEARS
            people.append({
                "id": person_id,
                "names": names,
                "erased_at": erased_at,
                "years": years if 1 <= years <= 30 else DEFAULT_ACCOUNTING_YEARS,
                "accounting": accounting,
            })
    return {"version": 1, "people": people}


def save_register(home: Path, register: dict) -> None:
    path = Path(home) / "erasures.json"
    people = register.get("people") or []
    if not people:
        if path.exists():
            with hold(path):
                path.unlink()
        return
    _write_json(path, {"version": 1, "people": people})


def merge_registers(left: dict, right: dict) -> dict:
    """Union of two erasure registers. An erasure is never dropped by the older copy."""
    by_id: dict[str, dict] = {}
    for source in (left, right):
        for person in (source or {}).get("people") or []:
            person_id = person_key(person.get("id"))
            if not person_id:
                continue
            current = by_id.get(person_id)
            if current is None:
                by_id[person_id] = {
                    "id": person_id,
                    "names": list(person.get("names") or []),
                    "erased_at": int(person.get("erased_at") or 0),
                    "years": int(person.get("years") or DEFAULT_ACCOUNTING_YEARS),
                    "accounting": [dict(item) for item in person.get("accounting") or [] if isinstance(item, dict)],
                }
                continue
            for name in person.get("names") or []:
                if name not in current["names"]:
                    current["names"].append(name)
            erased_at = int(person.get("erased_at") or 0)
            if erased_at and (not current["erased_at"] or erased_at < current["erased_at"]):
                current["erased_at"] = erased_at
            years = int(person.get("years") or 0)
            if years > int(current.get("years") or 0):
                current["years"] = years
            have = {item.get("id"): item for item in current["accounting"]}
            for item in person.get("accounting") or []:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                previous = have.get(item["id"])
                if previous is None:
                    copied = dict(item)
                    current["accounting"].append(copied)
                    have[item["id"]] = copied
                elif int(item.get("retain_until") or 0) > int(previous.get("retain_until") or 0):
                    previous["retain_until"] = int(item["retain_until"])
    return {"version": 1, "people": list(by_id.values())}


def _upsert(register: dict, person: dict, years: int, now: float) -> dict:
    for item in register["people"]:
        if item["id"] == person["id"]:
            for name in person.get("names") or []:
                if name not in item["names"]:
                    item["names"].append(name)
            if not item.get("erased_at"):
                item["erased_at"] = int(now)
            item["years"] = max(int(item.get("years") or 0), years)
            return item
    item = {
        "id": person["id"],
        "names": list(person.get("names") or []),
        "erased_at": int(now),
        "years": years,
        "accounting": [],
    }
    register["people"].append(item)
    return item


def _entry_concerns(entry: dict, person: dict) -> bool:
    if same_person(entry.get("actor"), person) or same_person(entry.get("who_id"), person):
        return True
    for key in ("summary", "actor_name", "who", "actor", "who_id", "title"):
        if mentions(str(entry.get(key) or ""), person):
            return True
    return False


def _accounting_summary(entry: dict, person: dict) -> str:
    parts = ["Écriture comptable"]
    bot = str(entry.get("bot") or "")
    if bot and not mentions(bot, person):
        parts.append(bot)
    model = str(entry.get("model") or "")
    if model and not mentions(model, person):
        parts.append(model)
    try:
        tokens = int(entry.get("tokens") or 0)
    except (TypeError, ValueError):
        tokens = 0
    if tokens:
        parts.append(str(tokens) + " tokens")
    cost = entry.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        parts.append(("%g" % float(cost)).replace(".", ","))
    return " · ".join(parts)


def _stub_from(entry: dict, until: int) -> dict:
    stub = {
        "id": str(entry.get("id") or ""),
        "at": int(entry.get("at") or 0),
        "kind": "spend",
        "action": str(entry.get("action") or "call"),
        "retain_until": int(until),
    }
    for key in ("bot_id", "bot", "model"):
        value = str(entry.get(key) or "")
        if value:
            stub[key] = value
    for key in ("tokens", "prompt_tokens", "completion_tokens", "calls", "limit", "month_tokens"):
        try:
            number = int(entry.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if number:
            stub[key] = number
    cost = entry.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
        stub["cost"] = round(float(cost), 6)
    return stub


def _anonymize_spend(entry: dict, person: dict, until: int) -> dict:
    clean = {
        "id": str(entry.get("id") or ""),
        "at": int(entry.get("at") or 0),
        "kind": "spend",
        "action": str(entry.get("action") or "call") if str(entry.get("action") or "") in ("call", "warn") else "call",
        "summary": _accounting_summary(entry, person),
        "retained": True,
        "retain_until": int(until),
    }
    for key in ("bot_id", "bot", "model", "level"):
        value = str(entry.get(key) or "")
        if value and not mentions(value, person):
            clean[key] = value
    for key in ("tokens", "prompt_tokens", "completion_tokens", "calls", "limit", "month_tokens", "percent"):
        if key in entry:
            clean[key] = entry.get(key)
    if "estimated" in entry:
        clean["estimated"] = bool(entry.get("estimated"))
    if "cost" in entry:
        clean["cost"] = entry.get("cost")
    return clean


def plan_journal(entries: list[dict], person: dict, years: int, now: float, prior=None) -> tuple[list[dict], list[dict], dict]:
    """Drop nominative lines, reduce spend lines, and keep prior accounting stubs."""
    counts = _blank_counts()
    prior = [item for item in (prior or []) if isinstance(item, dict) and item.get("id")]
    prior_by_id = {str(item.get("id")): item for item in prior}
    new_entries: list[dict] = []
    stubs: list[dict] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_id = str(entry.get("id") or "")
        if entry.get("retained"):
            try:
                until = int(entry.get("retain_until") or 0)
            except (TypeError, ValueError):
                until = 0
            if until and until <= int(now):
                continue
        if entry.get("kind") == "erase":
            new_entries.append(entry)
            continue
        known = prior_by_id.get(entry_id)
        if not _entry_concerns(entry, person) and known is None:
            new_entries.append(entry)
            continue
        if entry.get("kind") == "spend" or known is not None:
            try:
                at = int(entry.get("at") or now)
            except (TypeError, ValueError):
                at = int(now)
            until = int((known or {}).get("retain_until") or 0) or plus_years(at, years)
            if until <= int(now):
                if _entry_concerns(entry, person) or not entry.get("retained"):
                    counts["journal"] += 1
                continue
            clean = _anonymize_spend(entry, person, until)
            new_entries.append(clean)
            stubs.append(_stub_from(clean, until))
            seen.add(clean["id"])
            counts["until"] = max(int(counts["until"]), until)
            # A line already reduced is not a new erasure. A line that still names the person is.
            if _entry_concerns(entry, person) or not entry.get("retained"):
                counts["accounting"] += 1
            continue
        counts["journal"] += 1
    have = {str(item.get("id") or "") for item in new_entries}
    for stub in prior:
        stub_id = str(stub.get("id") or "")
        if not stub_id or stub_id in have or stub_id in seen:
            continue
        try:
            until = int(stub.get("retain_until") or 0)
        except (TypeError, ValueError):
            until = 0
        if not until or until <= int(now):
            continue
        clean = _anonymize_spend(stub, person, until)
        new_entries.append(clean)
        stubs.append(_stub_from(clean, until))
        counts["accounting"] += 1
        counts["until"] = max(int(counts["until"]), until)
    return new_entries, stubs, counts


def _strip_lines(text: str, person: dict) -> tuple[str, int]:
    lines = str(text or "").splitlines()
    kept = [line for line in lines if not mentions(line, person)]
    return "\n".join(kept).strip(), len(lines) - len(kept)


def _authored(item: dict, person: dict) -> bool:
    if item.get("kind") == "agent" or item.get("kind") == "note":
        return False
    return same_person(item.get("author"), person) or same_person(item.get("author_name"), person)


def plan_studio(data: dict, person: dict) -> tuple[dict, dict, set[str]]:
    data = json.loads(json.dumps(data))
    counts = _blank_counts()
    deleted: set[str] = set()
    chats = []
    for chat in data.get("chats") or []:
        if not isinstance(chat, dict):
            continue
        if same_person(chat.get("member"), person):
            counts["chats"] += 1
            counts["messages"] += len(chat.get("messages") or [])
            if str(chat.get("draft") or "").strip():
                counts["messages"] += 1
            if str(chat.get("title") or "").strip():
                counts["messages"] += 1
            deleted.add(str(chat.get("id") or ""))
            continue
        changed = False
        title = str(chat.get("title") or "")
        if mentions(title, person):
            chat["title"] = redact(title, person)
            counts["mentions"] += 1
            changed = True
        draft = str(chat.get("draft") or "")
        if mentions(draft, person):
            chat["draft"] = redact(draft, person)
            counts["mentions"] += 1
            changed = True
        messages = []
        for message in chat.get("messages") or []:
            if not isinstance(message, dict):
                messages.append(message)
                continue
            if mentions(str(message.get("text") or ""), person) or mentions(str(message.get("before") or ""), person):
                message = dict(message)
                message["text"] = redact(str(message.get("text") or ""), person)
                if message.get("before"):
                    message["before"] = redact(str(message.get("before") or ""), person)
                counts["mentions"] += 1
                changed = True
            messages.append(message)
        if changed:
            chat["messages"] = messages
        chats.append(chat)
    data["chats"] = chats
    rooms = data.get("rooms") if isinstance(data.get("rooms"), dict) else {}
    for room in rooms.values():
        if not isinstance(room, dict):
            continue
        kept_messages = []
        for message in room.get("messages") or []:
            if not isinstance(message, dict):
                continue
            thread = []
            for reply in message.get("thread") or []:
                if not isinstance(reply, dict):
                    continue
                if _authored(reply, person):
                    counts["messages"] += 1
                    continue
                if mentions(str(reply.get("text") or ""), person):
                    reply = dict(reply)
                    reply["text"] = redact(str(reply.get("text") or ""), person)
                    counts["mentions"] += 1
                thread.append(reply)
            if _authored(message, person):
                counts["messages"] += 1
                if not thread:
                    continue
                message = dict(message)
                message["text"] = ""
                message["author"] = ""
                message.pop("author_name", None)
                message.pop("mentions", None)
                message["erased"] = True
                message["thread"] = thread
                message["waiting"] = []
                kept_messages.append(message)
                continue
            if mentions(str(message.get("text") or ""), person):
                message = dict(message)
                message["text"] = redact(str(message.get("text") or ""), person)
                counts["mentions"] += 1
            message["thread"] = thread
            kept_messages.append(message)
        room["messages"] = kept_messages
    notices = []
    for notice in data.get("notices") or []:
        if not isinstance(notice, dict):
            continue
        if str(notice.get("chat_id") or "") in deleted:
            counts["messages"] += 1
            continue
        blob = str(notice.get("text") or "") + "\n" + str(notice.get("title") or "")
        if mentions(blob, person):
            counts["messages"] += 1
            continue
        seen = notice.get("seen_by")
        if isinstance(seen, list):
            notice["seen_by"] = [item for item in seen if not same_person(item, person)]
        notices.append(notice)
    data["notices"] = notices
    for project in data.get("projects") or []:
        if not isinstance(project, dict):
            continue
        members = [member for member in project.get("members") or [] if isinstance(member, dict)]
        kept_members = [member for member in members if not same_person(member.get("id"), person)]
        if len(kept_members) != len(members):
            counts["access"] += 1
            project["members"] = kept_members
        stars = project.get("stars")
        if isinstance(stars, dict):
            project["stars"] = {key: value for key, value in stars.items() if not same_person(key, person)}
        memory = [str(line) for line in project.get("memory") or []]
        kept_memory = [line for line in memory if line.strip() and not mentions(line, person)]
        counts["memory"] += len(memory) - len(kept_memory)
        project["memory"] = kept_memory
    for bot in data.get("bots") or []:
        if not isinstance(bot, dict):
            continue
        memory = [str(line) for line in bot.get("memory") or []]
        kept_memory = [line for line in memory if line.strip() and not mentions(line, person)]
        counts["memory"] += len(memory) - len(kept_memory)
        bot["memory"] = kept_memory
        instructions, removed = _strip_lines(str(bot.get("instructions") or ""), person)
        if removed:
            bot["instructions"] = instructions
            counts["memory"] += removed
    modes = data.get("send_modes")
    if isinstance(modes, dict):
        data["send_modes"] = {key: value for key, value in modes.items() if not same_person(key, person)}
    sessions = data.get("invite_sessions")
    if isinstance(sessions, dict):
        data["invite_sessions"] = {
            token: row for token, row in sessions.items()
            if not (isinstance(row, dict) and same_person(row.get("member_id"), person))
        }
    return data, counts, deleted


def _photo_name(name: str) -> bool:
    return Path(str(name or "")).suffix.lower() in _PHOTO_EXT


def _is_project_file(path: Path, home: Path) -> bool:
    try:
        parts = path.resolve().relative_to(Path(home).resolve()).parts
    except ValueError:
        return False
    return len(parts) >= 4 and parts[0] == "projects" and parts[2] == "files"


def _text_of(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def matching_files(home: Path, person: dict) -> list[Path]:
    """Project files about the person, and any other file whose name names them."""
    home = Path(home)
    if not home.is_dir():
        return []
    found = []
    for path in home.rglob("*"):
        if not path.is_file() or path.name.startswith(".") or path.name.endswith(".tmp"):
            continue
        if path.name in _PROTECTED or path.suffix == ".key":
            continue
        parts = path.parts
        if "coffre" in parts or "blobs" in parts:
            continue
        named = mentions(path.name, person)
        about = False
        if _is_project_file(path, home) and path.suffix.lower() in _TEXT_EXT and not named:
            about = mentions(_text_of(path), person)
        if named or about:
            found.append(path)
    return found


def _looks_text(info: dict) -> bool:
    mime = str(info.get("type") or "")
    if mime.startswith("text/") or mime in {"application/json", "application/xml"}:
        return True
    return Path(str(info.get("name") or "")).suffix.lower() in _TEXT_EXT


def matching_coffre(home: Path, person: dict) -> list[dict]:
    try:
        box = Coffre.for_home(home)
        items = box.public_list()
    except (ValueError, OSError):
        return []
    hits = []
    for info in items:
        if not isinstance(info, dict):
            continue
        name = str(info.get("name") or "")
        photo = str(info.get("type") or "").startswith("image/") or _photo_name(name)
        hit = mentions(name, person)
        if not hit and not photo and _looks_text(info):
            try:
                raw = box.read(str(info.get("id") or ""))
            except (LookupError, ValueError, OSError):
                raw = b""
            if raw:
                try:
                    text = raw.decode("utf-8")
                except UnicodeError:
                    text = ""
                hit = bool(text) and mentions(text, person)
        if hit:
            hits.append({"id": str(info.get("id") or ""), "photo": photo})
    return hits


def _memory_dirs(home: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    if not Path(home).is_dir():
        return found
    for name in ("graph.json", "turns.jsonl", "long_term.md"):
        for path in Path(home).rglob(name):
            if "coffre" in path.parts:
                continue
            folder = str(path.parent)
            if folder not in seen:
                seen.add(folder)
                found.append(path.parent)
    return found


def scrub_memory(home: Path, person: dict) -> int:
    removed = 0
    for folder in _memory_dirs(home):
        graph_path = folder / "graph.json"
        if graph_path.is_file():
            memory = Memory(folder)
            drop = [node["id"] for node in memory.graph()["nodes"] if mentions(str(node.get("text") or ""), person)]
            for node_id in drop:
                if memory.remove_node(node_id):
                    removed += 1
        for name in ("long_term.md", "system.md", "tools.md"):
            path = folder / name
            if not path.is_file():
                continue
            text = _text_of(path)
            cleaned, count = _strip_lines(text, person)
            if count:
                path.write_text(cleaned + ("\n" if cleaned else ""), encoding="utf-8")
                removed += count
        turns = folder / "turns.jsonl"
        if turns.is_file():
            try:
                lines = turns.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError):
                lines = []
            kept = [line for line in lines if line.strip() and not mentions(line, person)]
            if len(kept) != len(lines):
                removed += len(lines) - len(kept)
                body = ("\n".join(kept) + "\n") if kept else ""
                turns.write_text(body, encoding="utf-8")
    return removed


def _scrub_loose(path: Path, person: dict, deleted: set[str]) -> int:
    """Offline queue, inbox and task board: drop or redact what names the person."""
    data = _read_json(path)
    if not isinstance(data, dict):
        return 0
    removed = 0
    changed = False
    if "items" in data and isinstance(data["items"], list):
        items = []
        for item in data["items"]:
            if not isinstance(item, dict):
                items.append(item)
                continue
            thread = str(item.get("thread") or item.get("id") or "")
            if same_person(item.get("actor"), person) or thread in deleted:
                removed += 1
                changed = True
                continue
            blob = " ".join(str(item.get(key) or "") for key in ("text", "preview", "title", "local_reply"))
            if mentions(blob, person):
                for key in ("text", "preview", "title", "local_reply"):
                    if key in item and isinstance(item[key], str):
                        item[key] = redact(item[key], person)
                removed += 1
                changed = True
            items.append(item)
        data["items"] = items
    if "notices" in data and isinstance(data["notices"], list):
        notices = []
        for notice in data["notices"]:
            if not isinstance(notice, dict):
                continue
            if str(notice.get("thread") or "") in deleted:
                removed += 1
                changed = True
                continue
            blob = " ".join(str(notice.get(key) or "") for key in ("title", "text", "before", "after"))
            if mentions(blob, person):
                removed += 1
                changed = True
                continue
            notices.append(notice)
        data["notices"] = notices
    if "tasks" in data and isinstance(data["tasks"], list):
        tasks = []
        for task in data["tasks"]:
            if not isinstance(task, dict):
                tasks.append(task)
                continue
            if same_person(task.get("assignee"), person) or mentions(str(task.get("title") or ""), person):
                removed += 1
                changed = True
                continue
            tasks.append(task)
        data["tasks"] = tasks
    if "modes" in data and isinstance(data["modes"], dict):
        modes = {key: value for key, value in data["modes"].items() if not same_person(key, person)}
        if len(modes) != len(data["modes"]):
            data["modes"] = modes
            changed = True
    if changed:
        _write_json(path, data)
    return removed


def _scrub_routines(path: Path, person: dict, deleted: set[str]) -> int:
    data = _read_json(path)
    if not isinstance(data, dict):
        return 0
    removed = 0
    changed = False
    for routine in data.get("routines") or []:
        if not isinstance(routine, dict):
            continue
        name, count = _strip_lines(str(routine.get("name") or ""), person)
        instruction, more = _strip_lines(str(routine.get("instruction") or ""), person)
        removed += count + more
        if count:
            routine["name"] = name or "Routine"
            changed = True
        if more:
            routine["instruction"] = instruction or "Consigne retirée lors d'un effacement de données."
            if not instruction:
                routine["enabled"] = False
            changed = True
        if str(routine.get("chat_id") or "") in deleted:
            routine["chat_id"] = ""
            changed = True
    for run in data.get("runs") or []:
        if not isinstance(run, dict):
            continue
        for key in ("result", "error"):
            text = str(run.get(key) or "")
            if text and mentions(text, person):
                run[key] = ""
                removed += 1
                changed = True
        if str(run.get("chat_id") or "") in deleted:
            run["chat_id"] = ""
            changed = True
    if changed:
        _write_json(path, data)
    return removed


def inspect(home: Path, person: dict, years: int, now: float) -> dict:
    """What an erasure would remove and what accounting it would keep. Nothing is written."""
    home = Path(home)
    counts = _blank_counts()
    data = _read_json(home / "studio.json")
    seen_memory: set[str] = set()
    if isinstance(data, dict):
        _planned, studio_counts, _deleted = plan_studio(data, person)
        for key in _COUNT_KEYS:
            counts[key] += studio_counts.get(key) or 0
        for bucket in (data.get("bots") or [], data.get("projects") or []):
            for item in bucket:
                if not isinstance(item, dict):
                    continue
                for line in item.get("memory") or []:
                    text = str(line or "")
                    if mentions(text, person):
                        seen_memory.add(" ".join(text.split()).casefold())
    journal = _read_json(home / "journal.json")
    entries = journal.get("entries") if isinstance(journal, dict) else []
    if not isinstance(entries, list):
        entries = []
    register = load_register(home)
    prior = []
    for item in register["people"]:
        if item["id"] == person["id"]:
            prior = item.get("accounting") or []
    _new, _stubs, journal_counts = plan_journal(entries, person, years, now, prior)
    counts["journal"] += journal_counts["journal"]
    counts["accounting"] += journal_counts["accounting"]
    counts["until"] = max(int(counts["until"]), int(journal_counts["until"]))
    counts["memory"] += scrub_memory_count(home, person, seen_memory)
    for path in matching_files(home, person):
        if _photo_name(path.name):
            counts["photos"] += 1
        else:
            counts["files"] += 1
    for hit in matching_coffre(home, person):
        if hit["photo"]:
            counts["photos"] += 1
        else:
            counts["files"] += 1
    from alwaysbot.records import nominative_count

    counts["mentions"] += nominative_count(home, person)
    return counts


def scrub_memory_count(home: Path, person: dict, seen: set[str] | None = None) -> int:
    """How many memory lines name the person, without deleting them.

    `seen` holds texts already counted from the bot and project lists, so a fact
    stored twice (the list and the graph) is one element in the summary.
    """
    seen = set(seen or ())
    total = 0
    for folder in _memory_dirs(home):
        graph_path = folder / "graph.json"
        if graph_path.is_file():
            try:
                graph = Memory(folder).graph()
            except (OSError, ValueError):
                graph = {"nodes": []}
            for node in graph["nodes"]:
                text = str(node.get("text") or "")
                key = " ".join(text.split()).casefold()
                if not text or not mentions(text, person) or key in seen:
                    continue
                seen.add(key)
                total += 1
        for name in ("long_term.md", "system.md", "tools.md"):
            path = folder / name
            if path.is_file():
                _cleaned, count = _strip_lines(_text_of(path), person)
                total += count
        turns = folder / "turns.jsonl"
        if turns.is_file():
            try:
                lines = turns.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError):
                lines = []
            total += sum(1 for line in lines if mentions(line, person))
    return total


def apply(home: Path, person: dict, years: int, now: float, prior=None) -> list[dict]:
    """Delete the person's data and return the reduced accounting that stays."""
    home = Path(home)
    studio_path = home / "studio.json"
    data = _read_json(studio_path)
    deleted: set[str] = set()
    if isinstance(data, dict):
        planned, _counts, deleted = plan_studio(data, person)
        if planned != data:
            _write_json(studio_path, planned)
    scrub_memory(home, person)
    for path in matching_files(home, person):
        try:
            path.unlink()
        except OSError:
            pass
    from alwaysbot.records import scrub_person

    scrub_person(home, person)
    hits = matching_coffre(home, person)
    if hits:
        try:
            box = Coffre.for_home(home)
            for hit in hits:
                box.delete(hit["id"])
        except (ValueError, OSError):
            pass
    for name in ("offline.json", "inbox.json", "board.json"):
        path = home / name
        if path.is_file():
            _scrub_loose(path, person, deleted)
    routines = home / "routines.json"
    if routines.is_file():
        _scrub_routines(routines, person, deleted)
    journal_path = home / "journal.json"
    journal_data = _read_json(journal_path) or {"seq": 0, "entries": []}
    entries = journal_data.get("entries") if isinstance(journal_data, dict) else []
    if not isinstance(entries, list):
        entries = []
    new_entries, stubs, _counts = plan_journal(entries, person, years, now, prior)
    if new_entries != entries:
        Journal(journal_path).replace_entries(new_entries, now=now)
    elif not journal_path.exists():
        Journal(journal_path)
    return stubs


def _has_work(counts: dict) -> bool:
    return any(int(counts.get(key) or 0) for key in _COUNT_KEYS if key != "accounting") or int(counts.get("accounting") or 0)


def _summary(counts: dict, years: int) -> str:
    removed = []

    def bit(key: str, one: str, many: str) -> None:
        count = int(counts.get(key) or 0)
        if count:
            removed.append("%d %s" % (count, one if count == 1 else many))

    bit("chats", "discussion privée", "discussions privées")
    bit("messages", "message", "messages")
    bit("memory", "élément de mémoire", "éléments de mémoire")
    bit("photos", "photo", "photos")
    bit("files", "fichier", "fichiers")
    bit("access", "accès", "accès")
    bit("journal", "entrée de journal nominative", "entrées de journal nominatives")
    bit("mentions", "mention retirée ailleurs", "mentions retirées ailleurs")
    accounting = int(counts.get("accounting") or 0)
    if accounting:
        until = until_label(int(counts["until"])) if counts.get("until") else ""
        text = "Effacement des données d'une personne. Comptabilité conservée"
        if until:
            text += " jusqu'au " + until
        text += " : %d %s (montants, dates, références, sans le contenu des messages)." % (
            accounting, "écriture" if accounting == 1 else "écritures",
        )
    else:
        text = "Effacement des données d'une personne. Aucune écriture comptable à conserver (durée : %d ans)." % years
    if removed:
        text += " Effacé : " + ", ".join(removed) + "."
    else:
        text += " Rien de plus à effacer."
    return text


def report(person: dict, counts: dict, years: int, already: bool = False) -> dict:
    erased = []

    def add(key: str, one: str, many: str) -> None:
        count = int(counts.get(key) or 0)
        if count:
            erased.append({"key": key, "count": count, "label": "%d %s" % (count, one if count == 1 else many)})

    add("chats", "discussion privée", "discussions privées")
    add("messages", "message", "messages")
    add("memory", "élément de mémoire", "éléments de mémoire")
    add("photos", "photo", "photos")
    add("files", "fichier", "fichiers")
    add("access", "accès ou invitation", "accès ou invitations")
    add("journal", "entrée de journal nominative", "entrées de journal nominatives")
    add("mentions", "mention retirée des autres textes", "mentions retirées des autres textes")
    accounting = int(counts.get("accounting") or 0)
    until = int(counts.get("until") or 0)
    kept = {
        "count": accounting,
        "years": years,
        "until": until_label(until) if until else "",
        "what": "Montants, dates et références. Pas le contenu des messages.",
        "law": law_text(years),
    }
    if accounting and until:
        kept["detail"] = (
            "Chaque écriture est gardée %d ans à partir de sa date. La plus tardive court jusqu'au %s."
            % (years, kept["until"])
        )
    elif not accounting:
        kept["detail"] = "Aucune dépense à conserver pour cette personne. La durée légale reste %d ans." % years
    return {
        "person": {"id": person["id"], "name": person.get("display") or person["id"]},
        "years": years,
        "law": law_text(years),
        "erased": erased,
        "kept": kept,
        "summary": _summary(counts, years),
        "already": already,
        "backups": "Les sauvegardes déjà faites ne remettent pas ces données : l'effacement est réappliqué à chaque restauration.",
        "short_name": not _needles(person),
    }


def reapply(home: Path, register: dict | None = None, now: float | None = None) -> None:
    """Apply every recorded erasure again. Used after a restore, and before listing people."""
    home = Path(home)
    register = merge_registers(load_register(home), register or {"people": []})
    if not register["people"]:
        return
    moment = time.time() if now is None else float(now)
    for person_row in register["people"]:
        kept = []
        for stub in person_row.get("accounting") or []:
            try:
                until = int(stub.get("retain_until") or 0)
            except (TypeError, ValueError):
                until = 0
            if until > int(moment):
                kept.append(stub)
        person_row["accounting"] = kept
    save_register(home, register)
    for person_row in list(register["people"]):
        person = build_person(home, person_row["id"], person_row.get("names"))
        years = int(person_row.get("years") or DEFAULT_ACCOUNTING_YEARS)
        stubs = apply(home, person, years, moment, person_row.get("accounting") or [])
        person_row["accounting"] = stubs
        for name in person.get("names") or []:
            if name not in person_row["names"]:
                person_row["names"].append(name)
    save_register(home, register)


def people(home: Path, now: float | None = None) -> dict:
    """People the owner can erase: members, and anyone who still has a discussion or a journal line."""
    home = Path(home)
    reapply(home, now=now)
    years = accounting_years()
    data = _read_json(home / "studio.json") or {}
    journal = _read_json(home / "journal.json") or {}
    found: dict[str, dict] = {}

    def consider(raw_id, name, project: str = "") -> None:
        person_id = person_key(raw_id)
        if not person_id or person_id == "owner":
            return
        row = found.get(person_id)
        if row is None:
            row = {"id": person_id, "name": " ".join(str(name or "").split()) or person_id, "projects": []}
            found[person_id] = row
        clean = " ".join(str(name or "").split())
        if clean and (row["name"] == person_id or any(char.isupper() for char in clean)):
            row["name"] = clean
        if project and project not in row["projects"]:
            row["projects"].append(project)

    if isinstance(data, dict):
        for project in data.get("projects") or []:
            if not isinstance(project, dict):
                continue
            for member in project.get("members") or []:
                if isinstance(member, dict):
                    consider(member.get("id"), member.get("name"), str(project.get("name") or ""))
        for chat in data.get("chats") or []:
            if isinstance(chat, dict):
                consider(chat.get("member"), "")
    if isinstance(journal, dict):
        for entry in journal.get("entries") or []:
            if not isinstance(entry, dict) or entry.get("kind") == "erase":
                continue
            if entry.get("kind") == "spend":
                consider(entry.get("actor"), entry.get("actor_name"))
                continue
            consider(entry.get("who_id"), entry.get("who"))
            consider(entry.get("actor"), entry.get("actor_name"))
    rows = sorted(found.values(), key=lambda row: (row["name"].lower(), row["id"]))
    return {"people": rows, "years": years, "law": law_text(years)}


def preview(home: Path, person_id: str, aliases=None, years: int | None = None, now: float | None = None) -> dict:
    home = Path(home)
    moment = time.time() if now is None else float(now)
    years = accounting_years(years)
    reapply(home, now=moment)
    person = build_person(home, person_id, aliases)
    if not person["id"] or person["id"] == "owner":
        raise PermissionError("Les données du propriétaire ne s'effacent pas.")
    counts = inspect(home, person, years, moment)
    register = load_register(home)
    already = any(item["id"] == person["id"] for item in register["people"]) and not _has_work(counts)
    return report(person, counts, years, already)


def perform(home: Path, person_id: str, aliases=None, years: int | None = None, now: float | None = None, log: bool = True) -> dict:
    """Erase the person. Accounting is reduced and kept; everything else about them goes."""
    home = Path(home)
    moment = time.time() if now is None else float(now)
    years = accounting_years(years)
    person = build_person(home, person_id, aliases)
    if not person["id"] or person["id"] == "owner":
        raise PermissionError("Les données du propriétaire ne s'effacent pas.")
    counts = inspect(home, person, years, moment)
    register = load_register(home)
    already = any(item["id"] == person["id"] for item in register["people"])
    row = _upsert(register, person, years, moment)
    save_register(home, register)
    stubs = apply(home, person, years, moment, row.get("accounting") or [])
    row["accounting"] = stubs
    for name in person.get("names") or []:
        if name not in row["names"]:
            row["names"].append(name)
    save_register(home, register)
    if log and (_has_work(counts) or not already):
        Journal(home / "journal.json").add({
            "kind": "erase",
            "action": "erase",
            "actor": "owner",
            "actor_name": "Propriétaire",
            "summary": _summary(counts, years),
            "chats": int(counts.get("chats") or 0),
            "messages": int(counts.get("messages") or 0),
            "memory": int(counts.get("memory") or 0),
            "files": int(counts.get("files") or 0),
            "photos": int(counts.get("photos") or 0),
            "access": int(counts.get("access") or 0),
            "removed": int(counts.get("journal") or 0),
            "mentions": int(counts.get("mentions") or 0),
            "accounting": int(counts.get("accounting") or 0),
            "years": years,
            "retain_until": int(counts.get("until") or 0),
        }, now=moment)
    done = not _has_work(counts) and already
    return report(person, counts, years, done)

"""Automatic diagnosis of one bot.

A bot is down when the model fails several times in a row, its tools fail several
times in a row, a reply never finishes, an unexpected error stops it, or its state
no longer makes sense. A bot that is only paused or hidden is not down: the caller
checks that before asking. One isolated model error is not a failure.
"""

from __future__ import annotations

import os

# How many reply failures in a row before the bot is down. One error is not enough.
REPLY_LIMIT = 3
# How many tool failures in a row, with no successful tool in between.
TOOL_LIMIT = 3
# Automatic restarts of the same incident. After this, a healthy bot stops trying.
MAX_RESTARTS = 3
# A reply may use tools for a while. Only a generation left busy far longer is stuck.
STUCK_AFTER = 20 * 60
# Busy, but nothing is waiting: inconsistent, after a short moment so a handover is not flagged.
INCONSISTENT_AFTER = 5.0

REASONS = {
    "model": "Le modèle a échoué plusieurs fois de suite.",
    "tools": "Les outils ont échoué plusieurs fois de suite.",
    "stuck": "Une réponse n'a pas fini depuis trop longtemps.",
    "exception": "Une erreur inattendue a arrêté le bot.",
    "inconsistent": "Une discussion est marquée en cours, alors qu'aucun message n'attend.",
}
GAVE_UP = "Trois relances automatiques n'ont pas suffi : le bot est toujours en panne."


def blank_health() -> dict:
    return {
        "down": False,
        "kind": "",
        "reason": "",
        "since": 0,
        "streak": 0,
        "tool_streak": 0,
        "attempts": 0,
        "gave_up": False,
        "noticed": False,
        "incident": 0,
        "repairs": [],
    }


def load_health(raw) -> dict:
    health = blank_health()
    if not isinstance(raw, dict):
        return health
    for key in health:
        if key in raw:
            health[key] = raw[key]
    if not isinstance(health["repairs"], list):
        health["repairs"] = []
    health["repairs"] = [item for item in health["repairs"] if isinstance(item, dict)][-8:]
    health["attempts"] = _int(health.get("attempts"))
    health["since"] = _int(health.get("since"))
    health["streak"] = _int(health.get("streak"))
    health["tool_streak"] = _int(health.get("tool_streak"))
    health["down"] = bool(health.get("down"))
    health["gave_up"] = bool(health.get("gave_up"))
    health["noticed"] = bool(health.get("noticed"))
    return health


def _int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def resolve_stuck_after(value: float | None) -> float:
    if value is not None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return STUCK_AFTER
        return number if number > 0 else STUCK_AFTER
    raw = os.environ.get("ALWAYSBOT_STUCK_AFTER", "").strip()
    if not raw:
        return STUCK_AFTER
    try:
        number = float(raw)
    except ValueError:
        return STUCK_AFTER
    return number if number > 0 else STUCK_AFTER


def trailing_tool_failures(steps) -> int:
    """Failed tools at the end of one reply. A successful tool in between resets the run."""
    streak = 0
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        if step.get("ok") is False:
            streak += 1
        else:
            streak = 0
    return streak


def heal(health: dict) -> None:
    """The bot answered. The incident is over. Discussions, memory and instructions are untouched."""
    health.clear()
    health.update(blank_health())


def mark_down(health: dict, kind: str, now: float) -> bool:
    """Mark the bot down. Returns True only the first time this incident should be signaled."""
    now = _int(now)
    if kind not in REASONS:
        kind = "exception"
    attempts = _int(health.get("attempts"))
    if attempts >= MAX_RESTARTS:
        health["gave_up"] = True
    if health.get("gave_up"):
        health["down"] = True
        health["kind"] = kind
        if not health.get("since"):
            health["since"] = now
        health["reason"] = REASONS[kind] + " " + GAVE_UP
        notify = not health.get("noticed")
        health["noticed"] = True
        return notify
    if health.get("down"):
        return False
    continuing = bool(attempts or health.get("since"))
    if not continuing:
        health["repairs"] = []
        health["incident"] = _int(health.get("incident")) + 1
        health["since"] = now
        health["noticed"] = False
    elif not health.get("since"):
        health["since"] = now
    health["down"] = True
    health["kind"] = kind
    health["reason"] = REASONS[kind]
    notify = not health.get("noticed")
    health["noticed"] = True
    return notify


def note_failure(health: dict, kind: str, now: float, immediate: bool = False) -> bool:
    """Count one failure. Repeated model or tool errors, or one uncaught exception, mark the bot down."""
    if kind == "tools":
        health["tool_streak"] = _int(health.get("tool_streak")) + 1
        if immediate or health["tool_streak"] >= TOOL_LIMIT:
            return mark_down(health, "tools", now)
        return False
    if immediate:
        return mark_down(health, kind, now)
    health["streak"] = _int(health.get("streak")) + 1
    if health["streak"] >= REPLY_LIMIT:
        return mark_down(health, kind if kind in REASONS else "model", now)
    return False


def public_repairs(health: dict) -> list[dict]:
    rows = []
    for item in health.get("repairs") or []:
        if not isinstance(item, dict):
            continue
        rows.append({
            "by": str(item.get("by") or ""),
            "at": _int(item.get("at")),
            "ok": bool(item.get("ok")),
            "note": str(item.get("note") or ""),
        })
    return rows[-6:]


def public_fault(health: dict) -> dict | None:
    """What the screen shows. None when the bot is not down."""
    if not health.get("down"):
        return None
    return {
        "down": True,
        "kind": str(health.get("kind") or ""),
        "reason": str(health.get("reason") or REASONS.get(health.get("kind") or "", "")),
        "since": _int(health.get("since")),
        "attempts": _int(health.get("attempts")),
        "max_attempts": MAX_RESTARTS,
        "gave_up": bool(health.get("gave_up")),
        "repairs": public_repairs(health),
    }


def remember_repair(health: dict, repair: dict) -> None:
    health.setdefault("repairs", []).append(repair)
    health["repairs"] = [item for item in health["repairs"] if isinstance(item, dict)][-8:]

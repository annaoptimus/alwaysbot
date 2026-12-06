"""Load a bot config. Environment variables replace ${NAME}."""

from __future__ import annotations

import json
import os
from pathlib import Path


def expand_env(value):
    if isinstance(value, str):
        out = value
        for key, env in os.environ.items():
            out = out.replace("${" + key + "}", env)
        return out
    if isinstance(value, list):
        return [expand_env(item) for item in value]
    if isinstance(value, dict):
        return {key: expand_env(item) for key, item in value.items()}
    return value


def load_config(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("bot config must be a JSON object")
    return expand_env(data)


def route_targets(config: dict) -> list[dict]:
    routing = config.get("routing") or {}
    targets = []
    default = routing.get("default")
    if isinstance(default, dict) and default.get("base_url") and default.get("model"):
        targets.append(default)
    for item in routing.get("fallback") or []:
        if isinstance(item, dict) and item.get("base_url") and item.get("model"):
            targets.append(item)
    return targets

"""Paths stay inside one bot workspace."""

from __future__ import annotations

from pathlib import Path


def resolve_inside(root: Path, relative: str) -> Path:
    base = root.resolve()
    target = (base / (relative or ".")).resolve()
    if target != base and base not in target.parents:
        raise ValueError("path leaves the workspace")
    return target

"""A dated copy of the bot's data, kept outside the folder that updates replace."""

from __future__ import annotations

import shutil
import time
from pathlib import Path


def backup(home: Path, dest_root: Path) -> Path:
    home = Path(home)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = Path(dest_root) / stamp
    dest.mkdir(parents=True)
    if home.exists():
        shutil.copytree(home, dest / "data", dirs_exist_ok=True)
    env = home.parent / ".env"
    if env.exists():
        shutil.copy2(env, dest / ".env")
    return dest

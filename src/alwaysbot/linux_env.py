"""Un Linux séparé par agent, sur Ubuntu et le Spark, sans toucher à Megatron.

Chaque agent a son propre Linux : ses commandes tournent dans un bac à sable à lui
(bubblewrap), où seul son dossier est visible et modifiable, monté sur /workspace.
Le reste du disque n'apparaît pas : ni le dossier d'un autre agent, ni celui de
Megatron, ni les clés d'AlwaysBot. Pas de réseau, pas de GPU, environnement vidé,
limites de mémoire, de processus et de temps.

Toujours sous le dossier d'AlwaysBot (agents/<id>/linux) : jamais un chemin de
Megatron, jamais un conteneur, un compte ou un port qui ne soit pas à AlwaysBot.
Sur Windows, rien ne change : le Linux séparé vient sur Ubuntu.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from alwaysbot.datalock import hold

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TIMEOUT = 20
MEMORY_BYTES = 2 * 1024 ** 3  # 2 Go par commande, pour laisser la machine à Megatron
MAX_TASKS = 256
OUTPUT_LIMIT = 8000
NOTE_NAME = "linux.json"

SYSTEM_LINKS = (("/bin", "usr/bin"), ("/lib", "usr/lib"), ("/lib64", "usr/lib64"), ("/sbin", "usr/sbin"))


def safe_id(agent_id) -> str:
    agent_id = str(agent_id or "")
    if not _ID.match(agent_id):
        raise ValueError("Identifiant d'agent invalide.")
    return agent_id


def _inside(base: Path, target: Path) -> bool:
    base = base.resolve()
    target = target.resolve()
    return target == base or base in target.parents


class LinuxEnvs:
    def __init__(self, home: Path, platform: str | None = None):
        self.home = Path(home)
        self.platform = platform or sys.platform
        self._probe: tuple[bool, str] | None = None
        self._lock = threading.Lock()

    # ----- where things are -----

    def agent_dir(self, agent_id: str) -> Path:
        folder = self.home / "agents" / safe_id(agent_id)
        if not _inside(self.home, folder):
            raise ValueError("Le dossier de l'agent sort du dossier d'AlwaysBot.")
        if any("megatron" in part.lower() for part in folder.resolve().parts):
            raise ValueError("Ce chemin appartient à Megatron : AlwaysBot n'y touche pas.")
        return folder

    def linux_dir(self, agent_id: str) -> Path:
        return self.agent_dir(agent_id) / "linux"

    # ----- can this machine give each agent its own Linux? -----

    def on_linux(self) -> bool:
        return self.platform.startswith("linux")

    def _bwrap_args_probe(self) -> list[str]:
        args = ["bwrap", "--unshare-all", "--ro-bind", "/usr", "/usr"]
        args += self._system_links()
        return args + ["--", "/bin/sh", "-c", "exit 0"]

    @staticmethod
    def _system_links() -> list[str]:
        args: list[str] = []
        for link, target in SYSTEM_LINKS:
            if Path(link).is_symlink():
                args += ["--symlink", target, link]
            elif Path(link).exists():
                args += ["--ro-bind", link, link]
        return args

    def probe(self) -> tuple[bool, str]:
        """Is a separate Linux possible here? Tried once, the answer is kept."""
        with self._lock:
            if self._probe is not None:
                return self._probe
            if not self.on_linux():
                self._probe = (False, "Le Linux séparé vient sur Ubuntu, pas sur ce Windows.")
                return self._probe
            if os.environ.get("ALWAYSBOT_LINUX", "").strip().lower() in ("off", "0", "non", "no"):
                self._probe = (False, "Le Linux séparé est désactivé (ALWAYSBOT_LINUX=off).")
                return self._probe
            if not shutil.which("bwrap"):
                self._probe = (False, "bubblewrap n'est pas installé : sudo apt install bubblewrap.")
                return self._probe
            try:
                done = subprocess.run(self._bwrap_args_probe(), capture_output=True, text=True, timeout=10)
                if done.returncode == 0:
                    self._probe = (True, "")
                else:
                    detail = (done.stderr or "").strip().splitlines()
                    self._probe = (False, "bubblewrap ne peut pas isoler ici" + (" : " + detail[-1][:160] if detail else "."))
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._probe = (False, "bubblewrap ne répond pas : " + str(exc)[:160])
            return self._probe

    # ----- preparing -----

    def _note(self, agent_id: str) -> dict:
        path = self.agent_dir(agent_id) / NOTE_NAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def prepare(self, agent_id: str) -> dict:
        """Create the agent's own Linux folder, once. Does nothing on Windows."""
        ok, _reason = self.probe()
        if not ok:
            return self.status(agent_id)
        folder = self.linux_dir(agent_id)
        note = self.agent_dir(agent_id) / NOTE_NAME
        env_note = self.agent_dir(agent_id) / "environnement.txt"
        with hold(self.home):
            folder.mkdir(parents=True, exist_ok=True)
            if not note.exists():
                note.write_text(json.dumps({"created": time.time(), "backend": "bubblewrap"}, indent=2), encoding="utf-8")
            env_note.write_text(
            "Dossier propre à cet agent.\n"
            "Son Linux séparé est dans linux/ : ses commandes y tournent, monté sur /workspace.\n"
            "Il ne voit ni les autres agents, ni Megatron.\n",
            encoding="utf-8",
        )
        return self.status(agent_id)

    def status(self, agent_id: str) -> dict:
        agent_id = safe_id(agent_id)
        ok, reason = self.probe()
        folder = self.linux_dir(agent_id)
        prepared = folder.is_dir()
        files = 0
        size = 0
        if prepared:
            for path in folder.rglob("*"):
                if path.is_file():
                    files += 1
                    try:
                        size += path.stat().st_size
                    except OSError:
                        pass
        note = self._note(agent_id)
        if not self.on_linux():
            state = "windows"
        elif not ok:
            state = "unavailable"
        elif prepared:
            state = "ready"
        else:
            state = "not_prepared"
        return {
            "agent_id": agent_id,
            "state": state,
            "available": ok,
            "prepared": prepared,
            "reason": reason,
            "backend": "bubblewrap" if ok else "",
            "folder": "agents/" + agent_id,
            "linux_folder": "agents/" + agent_id + "/linux",
            "files": files,
            "bytes": size,
            "created": note.get("created"),
            "commands": int(note.get("commands") or 0),
            "last_command": note.get("last_command"),
            "memory_limit_mb": MEMORY_BYTES // 1024 ** 2,
            "hostname": "alwaysbot-" + agent_id,
            "platform": "linux" if self.on_linux() else "windows" if self.platform.startswith("win") else self.platform,
        }

    # ----- running -----

    def command_args(self, agent_id: str, command: str) -> list[str]:
        folder = self.linux_dir(agent_id)
        args = [
            "bwrap",
            "--unshare-all",  # also no network: the agent's Linux cannot reach Megatron's port
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
            "--setenv", "HOME", "/workspace",
            "--setenv", "LANG", "C.UTF-8",
            "--setenv", "TERM", "dumb",
            "--hostname", "alwaysbot-" + safe_id(agent_id),
            "--ro-bind", "/usr", "/usr",
        ]
        args += self._system_links()
        if Path("/etc").is_dir():
            args += ["--ro-bind", "/etc", "/etc"]
        args += [
            "--proc", "/proc",
            "--dev", "/dev",
            "--tmpfs", "/tmp",
            "--tmpfs", "/run",
            "--bind", str(folder), "/workspace",
            "--chdir", "/workspace",
            "--cap-drop", "ALL",
        ]
        limits: list[str] = []
        if shutil.which("prlimit"):
            limits = ["prlimit", "--as=" + str(MEMORY_BYTES), "--"]  # no --nproc: it counts every process of the user and stops bubblewrap
        return limits + args + ["/bin/sh", "-c", command]

    def _count(self, agent_id: str) -> None:
        note = self.agent_dir(agent_id) / NOTE_NAME
        data = self._note(agent_id)
        data["commands"] = int(data.get("commands") or 0) + 1
        data["last_command"] = time.time()
        try:
            with hold(self.home):
                note.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass

    def run(self, agent_id: str, command: str, timeout: float = TIMEOUT) -> str:
        """Run a shell command inside the agent's own Linux. Never falls back to the host shell."""
        command = str(command or "").strip()
        if not command:
            return "missing command"
        ok, reason = self.probe()
        if not ok:
            return "Linux séparé indisponible : " + reason
        self.prepare(agent_id)
        try:
            done = subprocess.run(
                self.command_args(agent_id, command),
                capture_output=True,
                text=True,
                timeout=timeout,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            )
        except subprocess.TimeoutExpired:
            self._count(agent_id)
            return "timed out"
        self._count(agent_id)
        output = (done.stdout or "") + (done.stderr or "")
        return ("exit " + str(done.returncode) + "\n" + output)[:OUTPUT_LIMIT]

    def check(self, agent_id: str) -> dict:
        """Show that the agent's Linux is its own: its name, its system, and what it can see."""
        result = self.run(
            agent_id,
            "echo nom=$(cat /proc/sys/kernel/hostname); "
            ". /etc/os-release 2>/dev/null && echo systeme=\"$PRETTY_NAME\"; "
            "echo dossier=$(pwd); "
            "echo racine=$(ls / | tr '\\n' ' '); "
            "echo megatron=$(ls -d /*megatron* /workspace/*megatron* 2>/dev/null | wc -l)",
        )
        status = self.status(agent_id)
        status["check"] = result
        return status

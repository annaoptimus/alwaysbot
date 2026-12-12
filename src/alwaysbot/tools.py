"""File and shell tools. Files cannot leave the bot workspace."""

from __future__ import annotations

import fnmatch
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from alwaysbot.datalock import hold
from alwaysbot.workspace import resolve_inside

# Commands may run tests or builds: longer than before, but still bounded.
COMMAND_TIMEOUT = 120
MAX_COMMAND_TIMEOUT = 600
READ_LIMIT = 40000
OUTPUT_LIMIT = 8000
SEARCH_LIMIT = 100
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files in a folder of the bot's own folder (default: the root).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Folder, relative to the bot's folder."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file in the bot's folder. Returns the lines with their line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer", "description": "First line to read (1 = start)."},
                    "end_line": {"type": "integer", "description": "Last line to read."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search a text or regular expression in the files of the bot's folder. Returns path:line: text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Text or regular expression to find."},
                    "path": {"type": "string", "description": "Folder or file to search in (default: the whole folder)."},
                    "glob": {"type": "string", "description": "Only files matching this pattern, e.g. *.py."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Modify a file by replacing an exact text snippet (old_text) with new_text. "
                           "old_text must appear exactly once, unless replace_all is true.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_text": {"type": "string", "description": "Exact text to replace, copied from the file."},
                    "new_text": {"type": "string", "description": "Replacement text (empty to delete)."},
                    "replace_all": {"type": "boolean", "description": "Replace every occurrence."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a text file in the bot's folder (creates it, or replaces it entirely). "
                           "To change part of an existing file, prefer edit_file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command with the bot's folder as the working directory. "
                           "Timeout 120 s by default (timeout_s up to 600). Returns the exit code and the output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout_s": {"type": "integer", "description": "Seconds before the command is stopped (max 600)."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_open",
            "description": "Open a public http or https page in the bot's web session. Internal addresses are refused.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_follow",
            "description": "Follow a link on the current page (its number, or the address shown).",
            "parameters": {
                "type": "object",
                "properties": {"link": {"type": "string"}},
                "required": ["link"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_read",
            "description": "Read the page that is already open.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the public web and open the results.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fill",
            "description": "Fill a field on the current page (its number or its name) and submit the form. Do not put a secret in the value.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["field", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Store a durable fact in the bot memory graph.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
]


def _int(value, default=None):
    try:
        if value is None or value == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _rel(workspace: Path, path: Path) -> str:
    try:
        rel = path.resolve().relative_to(workspace.resolve())
    except ValueError:
        return path.name
    text = str(rel).replace(os.sep, "/")
    return text or "."


def command_timeout(args: dict) -> int:
    wanted = _int(args.get("timeout_s"), COMMAND_TIMEOUT) or COMMAND_TIMEOUT
    return max(1, min(MAX_COMMAND_TIMEOUT, wanted))


_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|SESSION|PRIVATE)", re.I)
_KEEP_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "COMSPEC",
             "PATHEXT", "USERPROFILE", "WINDIR", "SHELL", "TERM", "TZ", "PYTHONIOENCODING")


def host_env() -> dict:
    """Environment for a command run on this machine (no separate Linux): keys and tokens are removed."""
    env = {}
    for name in _KEEP_ENV:
        if name in os.environ:
            env[name] = os.environ[name]
    env.setdefault("PATH", os.defpath)
    env.setdefault("LANG", "C.UTF-8")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_host_command(command: str, workspace: Path, timeout: int) -> tuple[int | None, str]:
    """Run a shell command on this machine, in the bot's folder, with secrets removed from the environment.

    Returns (exit code, output); exit code is None when the command timed out.
    """
    kwargs: dict = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=workspace,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        env=host_env(),
        **kwargs,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        return None, (out or "") + (err or "")
    return proc.returncode, (out or "") + (err or "")


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    if b"\x00" in data[:8000]:
        raise ValueError("binary file")
    return data.decode("utf-8", errors="replace")


def _numbered(text: str, start: int | None, end: int | None) -> str:
    lines = text.splitlines()
    total = len(lines)
    first = max(1, start or 1)
    last = min(total, end or total)
    if total == 0:
        return "(fichier vide)"
    if first > total:
        return "error: start_line " + str(first) + " is past the end of the file (" + str(total) + " lines)"
    width = len(str(last))
    out = [str(n).rjust(width) + "\t" + lines[n - 1] for n in range(first, last + 1)]
    body = "\n".join(out)
    if len(body) > READ_LIMIT:
        body = body[:READ_LIMIT] + "\n… (tronqué, utilise start_line/end_line)"
    return body


def execute(name: str, args: dict, workspace: Path, memory=None, runner=None) -> str:
    """runner, when given, runs shell commands inside the agent's own separate Linux."""
    if not isinstance(args, dict):
        args = {}
    try:
        return _execute(name, args, workspace, memory, runner)
    except ValueError as exc:
        if "leaves the workspace" in str(exc):
            return "error: le chemin sort du dossier du bot : " + str(args.get("path") or "")
        return "error: " + str(exc)
    except PermissionError:
        return "error: accès refusé : " + str(args.get("path") or "")
    except OSError as exc:
        return "error: " + (exc.strerror or str(exc))


def _execute(name: str, args: dict, workspace: Path, memory=None, runner=None) -> str:
    workspace.mkdir(parents=True, exist_ok=True)
    if name == "list_dir":
        folder = resolve_inside(workspace, str(args.get("path") or "."))
        if not folder.exists():
            return "error: missing directory " + str(args.get("path") or ".")
        if not folder.is_dir():
            return "error: not a directory " + str(args.get("path") or ".")
        names = sorted(path.name + ("/" if path.is_dir() else "") for path in folder.iterdir())
        return "\n".join(names) or "(empty)"
    if name == "read_file":
        path = resolve_inside(workspace, str(args.get("path") or ""))
        if path.is_dir():
            return "error: " + str(args.get("path")) + " is a directory (use list_dir)"
        if not path.is_file():
            return "error: missing file " + str(args.get("path") or "")
        try:
            text = _read_text(path)
        except ValueError:
            return "error: binary file " + str(args.get("path"))
        return _numbered(text, _int(args.get("start_line")), _int(args.get("end_line")))
    if name == "search_files":
        query = str(args.get("query") or "")
        if not query:
            return "error: missing query"
        try:
            pattern = re.compile(query)
        except re.error:
            pattern = re.compile(re.escape(query))
        root = resolve_inside(workspace, str(args.get("path") or "."))
        if not root.exists():
            return "error: missing path " + str(args.get("path") or ".")
        glob = str(args.get("glob") or "")
        files: list[Path] = []
        if root.is_file():
            files = [root]
        else:
            for current, dirs, names in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (Path(current) / d).is_symlink())
                for item in sorted(names):
                    candidate = Path(current) / item
                    if glob and not fnmatch.fnmatch(item, glob):
                        continue
                    files.append(candidate)
        hits = []
        for candidate in files:
            try:
                safe = resolve_inside(workspace, str(candidate))
                if not safe.is_file() or safe.stat().st_size > 2_000_000:
                    continue
                text = _read_text(safe)
            except (ValueError, OSError):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    hits.append(_rel(workspace, candidate) + ":" + str(number) + ": " + line.strip()[:240])
                    if len(hits) >= SEARCH_LIMIT:
                        return "\n".join(hits) + "\n… (plus de " + str(SEARCH_LIMIT) + " résultats, précise la recherche)"
        return "\n".join(hits) or "aucun résultat"
    if name == "edit_file":
        path = resolve_inside(workspace, str(args.get("path") or ""))
        if not path.is_file():
            return "error: missing file " + str(args.get("path") or "")
        old = args.get("old_text")
        new = args.get("new_text")
        if not isinstance(old, str) or old == "":
            return "error: old_text is required (the exact text to replace)"
        if new is None:
            new = ""
        new = str(new)
        try:
            text = _read_text(path)
        except ValueError:
            return "error: binary file " + str(args.get("path"))
        count = text.count(old)
        if count == 0:
            return ("error: old_text not found in " + str(args.get("path"))
                    + " : copy the exact text from the file (spaces and indentation included). Nothing was changed.")
        replace_all = bool(args.get("replace_all"))
        if count > 1 and not replace_all:
            return ("error: old_text appears " + str(count) + " times in " + str(args.get("path"))
                    + " : add more surrounding lines to make it unique, or set replace_all. Nothing was changed.")
        updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
        with hold(path):
            path.write_bytes(updated.encode("utf-8"))
        done = count if replace_all else 1
        return "edited " + str(args.get("path")) + " (" + str(done) + " remplacement" + ("s" if done > 1 else "") + ")"
    if name == "write_file":
        path = resolve_inside(workspace, str(args.get("path") or ""))
        if path == workspace.resolve():
            return "error: missing path"
        if path.is_dir():
            return "error: " + str(args.get("path")) + " is a directory"
        existed = path.exists()
        content = args.get("content")
        with hold(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("" if content is None else str(content), encoding="utf-8")
        return ("overwrote " if existed else "wrote ") + str(args.get("path"))
    if name == "run_command":
        command = str(args.get("command") or "").strip()
        if not command:
            return "error: missing command"
        timeout = command_timeout(args)
        if runner is not None:
            try:
                return runner(command, timeout)
            except TypeError:
                return runner(command)
        code, output = run_host_command(command, workspace, timeout)
        if code is None:
            return ("timed out after " + str(timeout) + "s\n" + output)[:OUTPUT_LIMIT]
        return ("exit " + str(code) + "\n" + output)[:OUTPUT_LIMIT]
    if name == "remember":
        if memory is None:
            return "memory unavailable"
        text = str(args.get("text") or "").strip()
        if not text:
            return "error: missing text"
        node_id = memory.add_node("fact", text)
        return "remembered " + node_id
    return "error: unknown tool " + name


# ----- steps shown under the bot's reply -----

MAX_STEPS = 60
STEP_OUTPUT_LIMIT = 1500
_REDACT = [
    re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-\+/=]{8,}"),
    re.compile(r"(?i)\b([A-Z0-9_]*(?:api[_-]?key|token|secret|password|passwd|pwd)[A-Z0-9_]*)(\s*[=:]\s*)([^\s'\"]{3,})"),
]


def redact(text: str) -> str:
    """Hide things that look like keys, tokens or passwords."""
    text = str(text or "")
    for pattern in _REDACT[:-1]:
        text = pattern.sub(lambda m: (m.group(1) + " ") if m.re.groups and m.group(1).lower() == "bearer" else "•••", text)
    text = _REDACT[-1].sub(lambda m: m.group(1) + m.group(2) + "•••", text)
    return text


def _web_target(value: str) -> str:
    """An address shown beside a web step, without a token in the query."""
    text = str(value or "").strip()
    if text.isdigit():
        return text
    try:
        from alwaysbot.browse import public_url
        shown = public_url(text)
    except Exception:
        shown = ""
    return _short(shown or redact(text), 200)


def _short(text, limit: int = 160) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def describe_step(name: str, args: dict, result: str, seconds: float = 0.0) -> dict:
    """One compact step for the discussion: what the bot did, on which file, and a short output."""
    if not isinstance(args, dict):
        args = {}
    result = str(result or "")
    step: dict = {"tool": name}
    path = _short(args.get("path") or "", 200)
    failed = result.startswith("error:") or result.startswith("missing") or result.startswith("unknown tool")
    if name == "list_dir":
        step["title"] = "Dossier listé"
        step["target"] = path if path not in ("", ".") else "son dossier"
        count = 0 if result in ("(empty)",) or failed else len(result.splitlines())
        step["summary"] = "vide" if result == "(empty)" else (str(count) + " élément" + ("s" if count > 1 else ""))
    elif name == "read_file":
        step["title"] = "Fichier lu"
        step["target"] = path
        if not failed:
            lines = len(result.splitlines())
            step["summary"] = str(lines) + " ligne" + ("s" if lines > 1 else "")
    elif name == "search_files":
        step["title"] = "Recherche"
        step["target"] = _short(args.get("query") or "", 120) + ((" dans " + path) if path and path != "." else "")
        if not failed:
            hits = 0 if result == "aucun résultat" else len([l for l in result.splitlines() if not l.startswith("…")])
            step["summary"] = "aucun résultat" if hits == 0 else str(hits) + " résultat" + ("s" if hits > 1 else "")
    elif name == "edit_file":
        step["title"] = "Fichier modifié"
        step["target"] = path
        if not failed:
            step["summary"] = result.split("(", 1)[1].rstrip(")") if "(" in result else ""
            old = str(args.get("old_text") or "").splitlines()
            new = str(args.get("new_text") or "").splitlines()
            diff = ["- " + l for l in old[:20]] + ["+ " + l for l in new[:20]]
            if len(old) > 20 or len(new) > 20:
                diff.append("…")
            result_out = "\n".join(diff)
            step["output"] = redact(result_out)[:STEP_OUTPUT_LIMIT]
    elif name == "write_file":
        step["title"] = "Fichier remplacé" if result.startswith("overwrote") else "Fichier écrit"
        step["target"] = path
        if not failed:
            content = str(args.get("content") or "")
            lines = len(content.splitlines())
            step["summary"] = str(lines) + " ligne" + ("s" if lines > 1 else "")
    elif name == "run_command":
        step["title"] = "Commande"
        step["target"] = _short(args.get("command") or "", 300)
        first, _sep, rest = result.partition("\n")
        if first.startswith("exit "):
            try:
                step["exit"] = int(first[5:].strip())
            except ValueError:
                pass
            step["output"] = redact(rest.rstrip())[:STEP_OUTPUT_LIMIT]
            if step.get("exit") not in (0, None):
                failed = True
        elif first.startswith("timed out"):
            step["summary"] = "arrêtée : trop longue"
            step["output"] = redact(rest.rstrip())[:STEP_OUTPUT_LIMIT]
            failed = True
        elif result.startswith("Linux séparé indisponible"):
            failed = True
    elif name == "remember":
        step["title"] = "Retenu"
        step["target"] = _short(args.get("text") or "", 160)
    elif name == "web_open":
        step["title"] = "Page ouverte"
        step["target"] = _web_target(args.get("url") or "")
    elif name == "web_follow":
        step["title"] = "Lien suivi"
        step["target"] = _web_target(args.get("link") or "")
    elif name == "web_read":
        step["title"] = "Page lue"
        step["target"] = ""
    elif name == "web_search":
        step["title"] = "Recherche web"
        step["target"] = _short(args.get("query") or "", 120)
    elif name == "web_fill":
        step["title"] = "Champ rempli"
        step["target"] = _short(args.get("field") or "", 80)
    else:
        step["title"] = "Outil " + _short(name, 40)
        step["target"] = ""
    if "output" not in step:
        if name in ("read_file", "list_dir", "search_files") and not failed:
            step["output"] = redact(result)[:STEP_OUTPUT_LIMIT]
        elif failed or name not in ("edit_file",):
            step["output"] = redact(result)[:STEP_OUTPUT_LIMIT] if (failed and result) else step.get("output", "")
    if failed and result and not step.get("output"):
        step["output"] = redact(result)[:STEP_OUTPUT_LIMIT]
    step["ok"] = not failed
    if seconds:
        step["seconds"] = round(seconds, 1)
    step["target"] = redact(step.get("target") or "")
    return {k: v for k, v in step.items() if v not in ("", None) or k in ("ok",)}

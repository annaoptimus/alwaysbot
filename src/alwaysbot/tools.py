"""File and shell tools. Files cannot leave the bot workspace."""

from __future__ import annotations

import subprocess
from pathlib import Path

from alwaysbot.workspace import resolve_inside

TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files in the bot workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file in the bot workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write a text file in the bot workspace.",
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
            "description": "Run a shell command with the workspace as the working directory. Timeout 20s.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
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


def execute(name: str, args: dict, workspace: Path, memory=None, runner=None) -> str:
    """runner, when given, runs shell commands inside the agent's own separate Linux."""
    workspace.mkdir(parents=True, exist_ok=True)
    if name == "list_dir":
        folder = resolve_inside(workspace, str(args.get("path") or "."))
        if not folder.exists():
            return "missing directory"
        names = sorted(path.name + ("/" if path.is_dir() else "") for path in folder.iterdir())
        return "\n".join(names) or "(empty)"
    if name == "read_file":
        path = resolve_inside(workspace, str(args.get("path") or ""))
        if not path.is_file():
            return "missing file"
        return path.read_text(encoding="utf-8")[:20000]
    if name == "write_file":
        path = resolve_inside(workspace, str(args.get("path") or ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(args.get("content") or ""), encoding="utf-8")
        return "wrote " + str(args.get("path"))
    if name == "run_command":
        command = str(args.get("command") or "").strip()
        if not command:
            return "missing command"
        if runner is not None:
            return runner(command)
        try:
            done = subprocess.run(
                command,
                shell=True,
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=20,
            )
        except subprocess.TimeoutExpired:
            return "timed out"
        output = (done.stdout or "") + (done.stderr or "")
        return ("exit " + str(done.returncode) + "\n" + output)[:8000]
    if name == "remember":
        if memory is None:
            return "memory unavailable"
        node_id = memory.add_node("fact", str(args.get("text") or ""))
        return "remembered " + node_id
    return "unknown tool " + name

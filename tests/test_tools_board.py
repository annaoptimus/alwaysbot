import json
import tempfile
import unittest
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.inbox import Inbox
from alwaysbot.projects import Board
from alwaysbot.tools import execute
from alwaysbot.workspace import resolve_inside


class WorkspaceTests(unittest.TestCase):
    def test_path_cannot_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                resolve_inside(root, "../secret")

    def test_write_and_read_stay_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            execute("write_file", {"path": "note.txt", "content": "bonjour"}, root)
            self.assertEqual(execute("read_file", {"path": "note.txt"}, root), "1\tbonjour")  # line numbers, like Claude Code
            listing = execute("list_dir", {"path": "."}, root)
            self.assertIn("note.txt", listing)


class InboxTests(unittest.TestCase):
    def test_pins_stay_above_newer_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Inbox(Path(tmp) / "inbox.json")
            inbox.touch("old", "premier", 1)
            inbox.set_flag("old", "pinned", True)
            inbox.touch("new", "deuxieme", 5)
            visible = inbox.visible()
            self.assertEqual([item["id"] for item in visible], ["old", "new"])
            self.assertTrue(visible[1]["unread"])

    def test_mark_unread_and_archive_hides(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Inbox(Path(tmp) / "inbox.json")
            inbox.touch("a", "salut", 2)
            inbox.set_flag("a", "unread", False)
            inbox.set_flag("a", "unread", True)
            self.assertTrue(inbox.visible()[0]["unread"])
            inbox.set_flag("a", "archived", True)
            self.assertEqual(inbox.visible(), [])
            inbox.touch("a", "encore", 3)
            self.assertEqual(inbox.visible()[0]["id"], "a")


class BoardTests(unittest.TestCase):
    def test_second_move_waits_for_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = Board(Path(tmp) / "board.json")
            task = board.add("Facture")
            board.move(task["id"], "doing", "anna")
            blocked = board.move(task["id"], "done", "othman")
            self.assertTrue(blocked["need_confirm"])
            self.assertEqual(blocked["moved_by"], "anna")
            self.assertEqual(board.tasks()[0]["column"], "doing")
            done = board.move(task["id"], "done", "othman", confirm=True)
            self.assertTrue(done["ok"])
            self.assertEqual(board.notices_for("anna")[0]["column"], "done")


class ToolLoopTests(unittest.TestCase):
    def test_bot_runs_a_tool_then_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "bot.json"
            config.write_text(
                json.dumps(
                    {
                        "name": "anna",
                        "instructions": "Tu es Anna.",
                        "routing": {
                            "default": {
                                "base_url": "https://example.invalid/v1",
                                "model": "fake",
                                "api_key": "k",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            calls = {"n": 0}

            def post(base_url, api_key, model, messages, tools=None):
                calls["n"] += 1
                if calls["n"] == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "function": {
                                    "name": "write_file",
                                    "arguments": json.dumps({"path": "a.txt", "content": "x"}),
                                },
                            }
                        ],
                    }
                self.assertEqual(messages[-1]["role"], "tool")
                return {"role": "assistant", "content": "écrit"}

            bot = Bot(config, root / "data", post=post)
            self.assertEqual(bot.chat("écris"), "écrit")
            self.assertEqual((bot.workspace / "a.txt").read_text(encoding="utf-8"), "x")

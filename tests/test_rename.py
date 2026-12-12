import json
import tempfile
import unittest
from pathlib import Path

from alwaysbot.studio import Studio


class RenameTests(unittest.TestCase):
    def test_rename_bot_project_and_chat_keeps_everything_else(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            bot = studio.add_bot("Dylan", "App", "#f25c8a", "📦")
            studio.remember(bot["id"], "Note")
            project = studio.add_project("AlwaysBot")
            chat = studio.open_chat(bot["id"], project["id"])
            studio.add_message(chat["id"], "user", "bonjour")

            studio.rename("bot", bot["id"], "  Dylan   Dev ")
            studio.rename("project", project["id"], "AlwaysBot 2")
            studio.rename("chat", chat["id"], "Premier échange")

            view = studio.view()
            renamed = next(item for item in view["bots"] if item["id"] == bot["id"])
            self.assertEqual(renamed["name"], "Dylan Dev")
            self.assertEqual(renamed["memory"], ["Note"])
            self.assertEqual(renamed["home"], bot["home"])
            self.assertEqual(next(item for item in view["projects"] if item["id"] == project["id"])["name"], "AlwaysBot 2")
            stored = studio.chat(chat["id"])
            self.assertEqual(stored["title"], "Premier échange")
            self.assertEqual(len(stored["messages"]), 1)
            studio.add_message(chat["id"], "user", "encore")
            self.assertEqual(studio.chat(chat["id"])["title"], "Premier échange")
            self.assertTrue(any(item["id"] == chat["id"] for item in studio.search("premier echange")))

    def test_rename_refuses_empty_long_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            bot = studio.view()["bots"][0]
            with self.assertRaises(ValueError):
                studio.rename("bot", bot["id"], "   ")
            with self.assertRaises(ValueError):
                studio.rename("bot", bot["id"], "x" * 81)
            with self.assertRaises(ValueError):
                studio.rename("notice", bot["id"], "Nom")
            with self.assertRaises(LookupError):
                studio.rename("bot", "b999", "Nom")
            self.assertEqual(studio.view()["bots"][0]["name"], bot["name"])

    def test_renamed_grokcraft_is_not_created_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            grok = next(bot for bot in studio.view()["bots"] if bot["name"] == "Grokcraft")
            studio.rename("bot", grok["id"], "GrokCraft 2")
            again = Studio(path)
            names = [bot["name"] for bot in again.view()["bots"]]
            self.assertIn("GrokCraft 2", names)
            self.assertNotIn("Grokcraft", names)

    def test_existing_data_without_marker_gets_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            Studio(path)
            data = json.loads(path.read_text(encoding="utf-8"))
            data.pop("ensured", None)
            for bot in data["bots"]:
                bot.pop("ensured", None)
            path.write_text(json.dumps(data), encoding="utf-8")
            studio = Studio(path)
            grok = next(bot for bot in studio.view()["bots"] if bot["name"] == "Grokcraft")
            studio.rename("bot", grok["id"], "Atelier")
            names = [bot["name"] for bot in Studio(path).view()["bots"]]
            self.assertEqual(names.count("Atelier"), 1)
            self.assertNotIn("Grokcraft", names)


if __name__ == "__main__":
    unittest.main()

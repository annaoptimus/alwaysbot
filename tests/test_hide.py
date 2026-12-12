import json
import tempfile
import unittest
from pathlib import Path

from alwaysbot.studio import Studio


class HideTests(unittest.TestCase):
    def test_hide_and_restore_keeps_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            bot = studio.add_bot("Trading", "Marchés", "#f5c542", "📈")
            studio.remember(bot["id"], "Note")
            chat = studio.open_chat(bot["id"])
            studio.add_message(chat["id"], "user", "analyse du marché")

            studio.hide_bot(bot["id"], True)
            again = Studio(path)
            stored = next(item for item in again.view()["bots"] if item["id"] == bot["id"])
            self.assertTrue(stored["hidden"])
            self.assertEqual(stored["memory"], ["Note"])
            self.assertEqual(stored["home"], bot["home"])
            self.assertEqual(len(again.chat(chat["id"])["messages"]), 1)
            self.assertFalse(any(item["id"] == bot["id"] for item in again.search("trading")))
            self.assertFalse(any(item.get("bot_id") == bot["id"] for item in again.search("marché")))

            again.hide_bot(bot["id"], False)
            restored = Studio(path)
            self.assertFalse(next(item for item in restored.view()["bots"] if item["id"] == bot["id"])["hidden"])
            self.assertTrue(any(item["id"] == bot["id"] for item in restored.search("trading")))
            self.assertTrue(any(item.get("bot_id") == bot["id"] for item in restored.search("marche")))

    def test_unknown_bot_and_old_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            Studio(path)
            data = json.loads(path.read_text(encoding="utf-8"))
            for bot in data["bots"]:
                bot.pop("hidden", None)
            path.write_text(json.dumps(data), encoding="utf-8")
            studio = Studio(path)
            self.assertTrue(all(bot["hidden"] is False for bot in studio.view()["bots"]))
            with self.assertRaises(LookupError):
                studio.hide_bot("b999", True)

    def test_hidden_grokcraft_is_not_created_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            grok = next(bot for bot in studio.view()["bots"] if bot["name"] == "Grokcraft")
            studio.hide_bot(grok["id"], True)
            names = [bot["name"] for bot in Studio(path).view()["bots"]]
            self.assertEqual(names.count("Grokcraft"), 1)


if __name__ == "__main__":
    unittest.main()

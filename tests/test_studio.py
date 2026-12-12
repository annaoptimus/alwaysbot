import tempfile
import unittest
from pathlib import Path

from alwaysbot.studio import Studio


class StudioTests(unittest.TestCase):
    def test_bots_can_be_created_and_pinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            self.assertGreaterEqual(len(studio.view()["bots"]), 5)
            bot = studio.add_bot("Dylan", "App", "#f25c8a")
            studio.pin_bot(bot["id"], True)
            names = [item["name"] for item in studio.view()["bots"]]
            self.assertEqual(names[0], "Dylan")

    def test_a_project_holds_a_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            project = studio.add_project("AlwaysBot")
            bot = studio.view()["bots"][0]
            chat = studio.open_chat(bot["id"], project["id"])
            studio.add_message(chat["id"], "user", "cela fonctionne ?")
            studio.add_message(chat["id"], "assistant", "oui")
            stored = studio.chat(chat["id"])
            self.assertEqual(stored["project_id"], project["id"])
            self.assertEqual(stored["title"], "cela fonctionne ?")
            self.assertEqual(len(stored["messages"]), 2)
            self.assertTrue(stored["unread"])
            studio.mark_read(chat["id"])
            self.assertFalse(studio.chat(chat["id"])["unread"])

    def test_move_pin_and_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            first = studio.add_project("A")
            second = studio.add_project("B")
            studio.move("project", second["id"], -1)
            names = [item["name"] for item in studio.view()["projects"]]
            self.assertEqual(names[0], "B")
            studio.pin("project", first["id"], True)
            self.assertEqual(studio.view()["projects"][0]["name"], "A")
            bot = studio.add_bot("Dylan", "App", "#f25c8a", "📦")
            self.assertEqual(bot["icon"], "📦")
            self.assertEqual(studio.remember(bot["id"], "Le cabinet est à Uccle"), ["Le cabinet est à Uccle"])
            self.assertTrue((Path(tmp) / bot["home"]).is_dir())

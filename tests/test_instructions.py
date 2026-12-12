import json
import tempfile
import unittest
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.studio import Studio


def _bot(root: Path, seen: list) -> Bot:
    config = root / "bot.json"
    config.write_text(json.dumps({
        "name": "anna",
        "instructions": "Tu es AlwaysBot.",
        "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
    }), encoding="utf-8")

    def post(base_url, api_key, model, messages):
        seen.append(messages)
        return "ok"

    return Bot(config, root / "data", post=post)


class InstructionsTests(unittest.TestCase):
    def test_instructions_are_saved_and_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            bot = studio.add_bot("Trading", "Marchés")
            self.assertEqual(bot.get("instructions", ""), "")
            studio.set_instructions(bot["id"], "  Réponds en trois points.\r\nCite les risques.  ")
            again = Studio(path)
            stored = next(b for b in again.view()["bots"] if b["id"] == bot["id"])
            self.assertEqual(stored["instructions"], "Réponds en trois points.\nCite les risques.")
            again.set_instructions(bot["id"], "")
            self.assertEqual(next(b for b in Studio(path).view()["bots"] if b["id"] == bot["id"])["instructions"], "")
            with self.assertRaises(LookupError):
                studio.set_instructions("b999", "x")
            with self.assertRaises(ValueError):
                studio.set_instructions(bot["id"], "a" * 8001)

    def test_brief_names_the_bot_of_the_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            trading = studio.add_bot("Trading", "Marchés")
            perso = studio.add_bot("Perso", "Personnel")
            studio.set_instructions(trading["id"], "Réponds en trois points.")
            studio.remember(trading["id"], "Le compte est chez Keytrade")
            chat = studio.open_chat(trading["id"])
            brief = studio.bot_brief(chat["id"])
            self.assertIn("Tu es Trading", brief)
            self.assertIn("Ton rôle : Marchés", brief)
            self.assertIn("Réponds en trois points.", brief)
            self.assertIn("Le compte est chez Keytrade", brief)
            other = studio.bot_brief(studio.open_chat(perso["id"])["id"])
            self.assertIn("Tu es Perso", other)
            self.assertNotIn("trois points", other)
            self.assertEqual(studio.bot_brief("c999"), "")
            self.assertEqual(studio.bot_brief(""), "")

    def test_bot_instructions_reach_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seen: list = []
            bot = _bot(root, seen)
            studio = Studio(root / "studio.json")
            trading = studio.add_bot("Trading", "Marchés")
            studio.set_instructions(trading["id"], "Réponds en trois points.")
            chat = studio.open_chat(trading["id"])
            bot.chat("bonjour", studio.bot_brief(chat["id"]))
            system = seen[-1][0]
            self.assertEqual(system["role"], "system")
            self.assertTrue(system["content"].startswith("Tu es AlwaysBot."))
            self.assertIn("Réponds en trois points.", system["content"])
            self.assertEqual(seen[-1][-1]["content"], "bonjour")
            bot.reply_local("salut", studio.bot_brief(chat["id"]))
            self.assertIn("Réponds en trois points.", seen[-1][0]["content"])

    def test_without_brief_nothing_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen: list = []
            bot = _bot(Path(tmp), seen)
            bot.chat("bonjour")
            self.assertNotIn("Tu es Trading", seen[-1][0]["content"])


if __name__ == "__main__":
    unittest.main()

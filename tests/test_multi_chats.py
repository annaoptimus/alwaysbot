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
        seen.append([dict(m) for m in messages])
        return "réponse"

    return Bot(config, root / "data", post=post)


class MultiChatTests(unittest.TestCase):
    def test_new_discussion_keeps_the_previous_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            bot = studio.add_bot("Trading", "Marchés")
            first = studio.open_chat(bot["id"])
            studio.add_message(first["id"], "user", "Parle-moi du CAC")
            studio.add_message(first["id"], "assistant", "Le CAC est stable.")
            second = studio.open_chat(bot["id"])
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual(second["messages"], [])
            kept = Studio(path).chat(first["id"])
            self.assertEqual([m["text"] for m in kept["messages"]], ["Parle-moi du CAC", "Le CAC est stable."])
            self.assertEqual(kept["title"], "Parle-moi du CAC")
            ids = [c["id"] for c in studio.view()["chats"] if c["bot_id"] == bot["id"]]
            self.assertEqual(sorted(ids), sorted([first["id"], second["id"]]))

    def test_empty_discussion_is_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            bot = studio.add_bot("Perso")
            empty = studio.open_chat(bot["id"])
            again = studio.open_chat(bot["id"])
            self.assertEqual(empty["id"], again["id"])
            project = studio.add_project("Cabinet")
            in_project = studio.open_chat(bot["id"], project["id"])
            self.assertNotEqual(in_project["id"], empty["id"])
            self.assertEqual(studio.open_chat(bot["id"], project["id"])["id"], in_project["id"])
            with self.assertRaises(LookupError):
                studio.open_chat("b999")

    def test_model_sees_only_this_discussion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seen: list = []
            model = _bot(root, seen)
            studio = Studio(root / "studio.json")
            bot = studio.add_bot("Trading")
            studio.set_instructions(bot["id"], "Réponds en trois points.")
            first = studio.open_chat(bot["id"])
            studio.add_message(first["id"], "user", "Secret de la première discussion")
            studio.add_message(first["id"], "assistant", "Noté.")
            second = studio.open_chat(bot["id"])
            model.chat("Bonjour", studio.bot_brief(second["id"]), studio.history(second["id"]))
            sent = json.dumps(seen[-1], ensure_ascii=False)
            self.assertNotIn("Secret de la première discussion", sent)
            self.assertIn("Réponds en trois points.", sent)
            studio.add_message(second["id"], "user", "Bonjour")
            studio.add_message(second["id"], "assistant", "réponse")
            model.chat("Et le CAC ?", studio.bot_brief(first["id"]), studio.history(first["id"]))
            roles = [(m["role"], m["content"]) for m in seen[-1] if m["role"] != "system"]
            self.assertEqual(roles, [
                ("user", "Secret de la première discussion"),
                ("assistant", "Noté."),
                ("user", "Et le CAC ?"),
            ])
            self.assertNotIn("Bonjour", json.dumps(roles, ensure_ascii=False))
            self.assertIsNone(studio.history("c999"))
            self.assertEqual(studio.history(second["id"])[0]["text"], "Bonjour")


if __name__ == "__main__":
    unittest.main()

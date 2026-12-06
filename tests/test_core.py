import json
import tempfile
import unittest
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.config import expand_env, route_targets
from alwaysbot.memory import Memory
from alwaysbot.provider import ProviderError, complete


class MemoryTests(unittest.TestCase):
    def test_stable_prefix_stays_before_the_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp))
            memory.write_stable("system.md", "Tu es AlwaysBot.")
            memory.add_turn("user", "hier")
            memory.add_turn("assistant", "oui")
            memory.add_node("fact", "Le projet s'appelle AlwaysBot")
            messages = memory.messages("parle du projet")
            self.assertEqual(messages[0]["role"], "system")
            self.assertEqual(messages[0]["content"], "Tu es AlwaysBot.")
            self.assertEqual(messages[1]["content"], "hier")
            self.assertIn("AlwaysBot", messages[-1]["content"])
            self.assertTrue(messages[-1]["content"].endswith("parle du projet"))

    def test_select_ignores_unrelated_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp))
            memory.add_node("fact", "La TVA belge est un sujet de comptabilité")
            memory.add_node("fact", "Le ciel est bleu aujourd'hui")
            found = memory.select("quelle TVA")
            self.assertEqual(len(found), 1)
            self.assertIn("TVA", found[0]["text"])


class ProviderTests(unittest.TestCase):
    def test_fallback_when_the_first_key_is_missing(self):
        calls = []

        def post(base_url, api_key, model, messages):
            calls.append(model)
            return "ok " + model

        targets = [
            {"base_url": "https://first.example/v1", "model": "first", "api_key_env": "MISSING_KEY"},
            {"base_url": "https://second.example/v1", "model": "second", "api_key": "secret"},
        ]
        text_message, used = complete(targets, [], post=post)
        self.assertEqual(text_message["content"], "ok second")
        self.assertEqual(used["model"], "second")
        self.assertEqual(calls, ["second"])

    def test_all_failures_are_reported(self):
        def post(base_url, api_key, model, messages):
            raise ProviderError("down " + model)

        with self.assertRaises(ProviderError) as raised:
            complete(
                [{"base_url": "https://a.example/v1", "model": "a", "api_key": "k"}],
                [],
                post=post,
            )
        self.assertIn("down a", str(raised.exception))


class BotTests(unittest.TestCase):
    def test_chat_stores_both_turns(self):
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

            def post(base_url, api_key, model, messages):
                self.assertTrue(messages[0]["content"].startswith("Tu es Anna."))
                self.assertEqual(messages[-1]["content"], "bonjour")
                return "salut"

            bot = Bot(config, root / "data", post=post)
            self.assertEqual(bot.chat("bonjour"), "salut")
            turns = bot.memory.recent_turns()
            self.assertEqual([turn["role"] for turn in turns], ["user", "assistant"])

    def test_env_placeholder_expands(self):
        import os

        os.environ["ALWAYSBOT_TEST_KEY"] = "abc"
        self.assertEqual(expand_env("x-${ALWAYSBOT_TEST_KEY}"), "x-abc")
        targets = route_targets(
            {
                "routing": {
                    "default": {"base_url": "https://a.example/v1", "model": "m"},
                    "fallback": [{"base_url": "", "model": "skip"}],
                }
            }
        )
        self.assertEqual(len(targets), 1)


if __name__ == "__main__":
    unittest.main()

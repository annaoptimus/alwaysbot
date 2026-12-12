"""Skills : finance, comptabilité, e-commerce, dropshipping, et construction d'un système du genre d'Odoo."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot import skills
from alwaysbot.bot import Bot
from alwaysbot.studio import Studio

WANTED = {"finance", "comptabilite", "ecommerce", "dropshipping", "odoo"}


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


class CatalogTests(unittest.TestCase):
    def test_the_five_domain_skills_exist(self):
        self.assertEqual({skill["id"] for skill in skills.catalog()}, WANTED)
        for skill in skills.catalog():
            self.assertTrue(skill["name"])
            self.assertTrue(skill["summary"])
            self.assertGreater(len(skill["text"]), 400, skill["id"])

    def test_clean_ids(self):
        self.assertEqual(skills.clean_ids(["odoo", "finance", "odoo"]), ["finance", "odoo"])
        self.assertEqual(skills.clean_ids(None), [])
        self.assertEqual(skills.clean_ids("finance"), ["finance"])
        with self.assertRaises(ValueError):
            skills.clean_ids(["cuisine"])
        with self.assertRaises(ValueError):
            skills.clean_ids(42)
        self.assertEqual(skills.prompt_block([]), "")


class SkillStudioTests(unittest.TestCase):
    def test_skills_are_saved_per_bot_and_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            shop = studio.add_bot("Boutique", "Ventes")
            other = studio.add_bot("Perso", "")
            self.assertEqual(shop.get("skills"), [])
            saved = studio.set_skills(shop["id"], ["dropshipping", "ecommerce"])
            self.assertEqual(saved["skills"], ["ecommerce", "dropshipping"])
            again = Studio(path)
            view = again.view()
            stored = {b["id"]: b for b in view["bots"]}
            self.assertEqual(stored[shop["id"]]["skills"], ["ecommerce", "dropshipping"])
            self.assertEqual(stored[other["id"]]["skills"], [])
            self.assertEqual({s["id"] for s in view["skill_catalog"]}, WANTED)
            again.set_skills(shop["id"], [])
            self.assertEqual(next(b for b in Studio(path).view()["bots"] if b["id"] == shop["id"])["skills"], [])
            with self.assertRaises(LookupError):
                studio.set_skills("b999", ["finance"])
            with self.assertRaises(ValueError):
                studio.set_skills(shop["id"], ["inconnu"])

    def test_active_skills_reach_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seen: list = []
            bot = _bot(root, seen)
            studio = Studio(root / "studio.json")
            shop = studio.add_bot("Boutique", "Ventes")
            studio.set_instructions(shop["id"], "Réponds court.")
            studio.set_skills(shop["id"], ["finance", "odoo"])
            chat = studio.open_chat(shop["id"])
            bot.chat("Quelle marge ?", studio.bot_brief(chat["id"]))
            system = seen[-1][0]["content"]
            self.assertIn("Réponds court.", system)
            self.assertIn("Skill Finance.", system)
            self.assertIn("Skill Système type Odoo", system)
            self.assertNotIn("Skill Dropshipping.", system)
            bot.reply_local("salut", studio.bot_brief(chat["id"]))
            self.assertIn("Skill Finance.", seen[-1][0]["content"])
            studio.set_skills(shop["id"], [])
            bot.chat("bonjour", studio.bot_brief(chat["id"]))
            self.assertNotIn("Skill Finance.", seen[-1][0]["content"])
            self.assertNotIn("Skills actifs", seen[-1][0]["content"])


class SkillHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
        }), encoding="utf-8")
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        bot._post = lambda base_url, api_key, model, messages: "ok"
        captured = {}
        original = ThreadingHTTPServer

        class FakeServer:
            def __init__(self, address, handler):
                captured["handler"] = handler

            def serve_forever(self):
                return None

        main_module.ThreadingHTTPServer = FakeServer
        try:
            main_module._serve(bot, "127.0.0.1", 0)
        finally:
            main_module.ThreadingHTTPServer = original
        self.server = original(("127.0.0.1", 0), captured["handler"])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.cookie = ""
        self.call("/v1/me")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookie}
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookie = got.split(";", 1)[0]
        payload = json.loads(res.read().decode("utf-8"))
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload

    def test_skills_endpoint(self):
        studio = self.call("/v1/studio")
        self.assertEqual(studio["_status"], 200)
        self.assertEqual({s["id"] for s in studio["skill_catalog"]}, WANTED)
        bot_id = studio["bots"][0]["id"]
        saved = self.call("/v1/bots/skills", {"id": bot_id, "skills": ["comptabilite", "finance"]})
        self.assertEqual(saved["_status"], 200, saved)
        self.assertEqual(saved["bot"]["skills"], ["finance", "comptabilite"])
        stored = next(b for b in self.call("/v1/studio")["bots"] if b["id"] == bot_id)
        self.assertEqual(stored["skills"], ["finance", "comptabilite"])
        self.assertEqual(self.call("/v1/bots/skills", {"id": bot_id, "skills": ["nope"]})["_status"], 400)
        self.assertEqual(self.call("/v1/bots/skills", {"id": "b999", "skills": []})["_status"], 404)


if __name__ == "__main__":
    unittest.main()

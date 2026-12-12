"""Modèle de bot : copie avec ou sans données privées, jamais le coffre ni les secrets."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.coffre import Coffre
from alwaysbot.routines import Routines
from alwaysbot.studio import Studio
from alwaysbot.vault import MASK, Vault

SECRET = "sk-alwaysbot-secret-991122"
COFFRE_NAME = "photo-secrete.pdf"
COFFRE_BYTES = b"coffre-bytes-confidentiels-991122"
ROUTINE_MARK = "ROUTINE-NE-PAS-COPIER"


def _tree(root: Path) -> str:
    parts = []
    if not root.exists():
        return ""
    for path in root.rglob("*"):
        if path.is_symlink():
            parts.append("SYMLINK " + path.name)
            continue
        rel = path.relative_to(root).as_posix()
        parts.append(rel)
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(parts)


def _forbidden(text: str):
    return SECRET in text or COFFRE_NAME in text or COFFRE_BYTES.decode() in text or "api_key" in text or ROUTINE_MARK in text


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.path = self.home / "studio.json"
        self.studio = Studio(self.path)
        self.bot = self.studio.add_bot("Trading", "Marchés", "#f5c542", "📈")
        self.other = self.studio.add_bot("Perso", "Personnel", "#3dd68c", "🏠")
        self.bot_id = self.bot["id"]
        instructions = "Réponds court. Ne cite pas " + COFFRE_NAME + ". Clé " + SECRET
        self.studio.set_instructions(self.bot_id, instructions)
        self.studio.set_skills(self.bot_id, ["odoo", "finance"])
        self.studio.set_spend_limit(self.bot_id, 250000)
        self.studio.pause_bot(self.bot_id, True)
        Vault.for_home(self.home).put("Jeton boutique", SECRET)
        Coffre.for_home(self.home).put(COFFRE_NAME, COFFRE_BYTES)
        self.studio.remember(self.bot_id, "Le client a payé " + SECRET)
        self.studio.remember(self.bot_id, "Préfère le matin")
        graph = self.studio.memory_view(self.bot_id)["graph"]
        nodes = {node["text"]: node["id"] for node in graph["nodes"]}
        self.studio.link_memory(self.bot_id, nodes["Le client a payé " + SECRET], nodes["Préfère le matin"], "rappelé par")
        self.project = self.studio.add_project("Cabinet")
        self.personal = self.studio.open_chat(self.bot_id)
        self.studio.add_message(self.personal["id"], "user", "Bonjour, la clé est " + SECRET)
        self.studio.add_message(
            self.personal["id"],
            "assistant",
            "Bien reçu",
            "MiniMax",
            steps=[{"tool": "read_file", "output": "clé " + SECRET}],
        )
        self.studio.star("chat", self.personal["id"], True)
        self.in_project = self.studio.open_chat(self.bot_id, self.project["id"])
        self.studio.add_message(self.in_project["id"], "user", "Dans le projet, fichier " + COFFRE_NAME)
        agent = self.home / self.bot["home"]
        linux = agent / "linux"
        linux.mkdir(parents=True, exist_ok=True)
        (linux / "notes.txt").write_text("note privee\nclé " + SECRET + "\n", encoding="utf-8")
        (linux / "stolen.bin").write_bytes(COFFRE_BYTES)
        (linux / "clef.key").write_text(SECRET, encoding="utf-8")
        (agent / "vault.json").write_text("VAULT-FILE-MARKER " + SECRET, encoding="utf-8")
        planted = agent / "coffre"
        planted.mkdir(exist_ok=True)
        (planted / "cache.txt").write_text("COFFRE-DIR-MARKER " + SECRET, encoding="utf-8")
        (linux / "vers-vault").symlink_to(self.home / "vault.json")
        other_linux = self.home / self.other["home"] / "linux"
        other_linux.mkdir(parents=True, exist_ok=True)
        (other_linux / "autre.txt").write_text("AUTRE-BOT " + SECRET, encoding="utf-8")
        routine = Routines(self.home / "routines.json")
        routine.create(self.bot_id, {
            "name": "Matin",
            "instruction": "Dis bonjour " + ROUTINE_MARK,
            "schedule": {"type": "weekly", "time": "09:00", "days": [0]},
        })
        data = json.loads(self.path.read_text(encoding="utf-8"))
        for bot in data["bots"]:
            if bot["id"] == self.bot_id:
                bot["model"] = "DeepSeek"
                bot["routing"] = {
                    "default": {
                        "base_url": "https://api.deepseek.com/v1",
                        "model": "deepseek-chat",
                        "api_key": SECRET,
                        "api_key_env": "DEEPSEEK_API_KEY",
                    },
                    "fallback": [{
                        "base_url": "https://api.minimax.io/v1",
                        "model": "MiniMax-M3",
                        "api_key": SECRET,
                    }],
                }
        for chat in data["chats"]:
            if chat["id"] == self.personal["id"]:
                for message in chat["messages"]:
                    if message["role"] == "user":
                        message["pending"] = True
                chat["queue"] = "busy"
                chat["queue_since"] = 1
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.studio = Studio(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def _template_blob(self) -> str:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return json.dumps(data.get("templates") or [], ensure_ascii=False)

    def _saved(self, name="Modèle Trading"):
        return self.studio.save_template(self.bot_id, name)

    def test_model_keeps_configuration_only(self):
        saved = self._saved()
        self.assertEqual(saved["name"], "Modèle Trading")
        self.assertEqual(saved["source_id"], self.bot_id)
        self.assertEqual(saved["role"], "Marchés")
        self.assertEqual(saved["color"], "#f5c542")
        self.assertEqual(saved["icon"], "📈")
        self.assertEqual(saved["skills"], ["finance", "odoo"])
        self.assertEqual(saved["model"], "DeepSeek")
        self.assertEqual(saved["spend_limit"], 250000)
        self.assertEqual(saved["routing"]["default"]["model"], "deepseek-chat")
        self.assertEqual(saved["routing"]["fallback"][0]["model"], "MiniMax-M3")
        self.assertIn("Réponds court", saved["instructions"])
        self.assertNotIn(SECRET, saved["instructions"])
        self.assertNotIn(COFFRE_NAME, saved["instructions"])
        self.assertIn(MASK, saved["instructions"])
        self.assertNotIn("memory", saved)
        self.assertNotIn("messages", saved)
        self.assertNotIn("paused", saved)
        self.assertTrue(saved["has_source"])
        blob = self._template_blob()
        self.assertFalse(_forbidden(blob), blob)
        self.assertNotIn("DEEPSEEK_API_KEY", blob)
        again = Studio(self.path)
        stored = again.view()["templates"][0]
        self.assertEqual(stored["id"], saved["id"])
        self.assertNotIn(SECRET, json.dumps(stored))
        # The source bot is left as it is, secret included.
        source = next(bot for bot in again.view()["bots"] if bot["id"] == self.bot_id)
        self.assertIn(SECRET, source["instructions"])
        self.assertTrue(source["paused"])
        self.assertIn("Le client a payé " + SECRET, source["memory"])

    def test_copy_with_private_data(self):
        saved = self._saved()
        before_ids = {chat["id"] for chat in json.loads(self.path.read_text(encoding="utf-8"))["chats"] if chat["bot_id"] == self.bot_id}
        created = self.studio.create_from_template(saved["id"], "Trading copie", True)
        self.assertTrue(created["private"])
        self.assertGreaterEqual(created["chats"], 2)
        self.assertGreaterEqual(created["files"], 1)
        new = created["bot"]
        self.assertNotEqual(new["id"], self.bot_id)
        self.assertEqual(new["name"], "Trading copie")
        self.assertEqual(new["role"], "Marchés")
        self.assertEqual(new["icon"], "📈")
        self.assertEqual(new["color"], "#f5c542")
        self.assertEqual(new["skills"], ["finance", "odoo"])
        self.assertEqual(new["model"], "DeepSeek")
        self.assertEqual(new["spend_limit"], 250000)
        self.assertEqual(new["routing"]["default"]["base_url"], "https://api.deepseek.com/v1")
        self.assertEqual(new["routing"]["default"]["model"], "deepseek-chat")
        self.assertNotIn("api_key", new["routing"]["default"])
        self.assertNotIn("api_key_env", new["routing"]["default"])
        self.assertFalse(new.get("paused"))
        self.assertFalse(new.get("hidden"))
        self.assertIn("Réponds court", new["instructions"])
        self.assertNotIn(SECRET, new["instructions"])
        self.assertNotIn(COFFRE_NAME, new["instructions"])
        self.assertTrue(any(line.startswith("Le client a payé ") and SECRET not in line and MASK in line for line in new["memory"]))
        self.assertIn("Préfère le matin", new["memory"])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        copied = [chat for chat in data["chats"] if chat["bot_id"] == new["id"]]
        self.assertGreaterEqual(len(copied), 2)
        self.assertTrue(any(chat["project_id"] == self.project["id"] for chat in copied))
        self.assertTrue(any(chat.get("starred") for chat in copied))
        blob = json.dumps(copied, ensure_ascii=False)
        self.assertIn("Bien reçu", blob)
        self.assertIn("MiniMax", blob)
        self.assertIn("Dans le projet", blob)
        self.assertNotIn(SECRET, blob)
        self.assertNotIn(COFFRE_NAME, blob)
        self.assertIn(MASK, blob)
        self.assertTrue(all("pending" not in message for chat in copied for message in chat["messages"]))
        self.assertTrue(all(not chat.get("queue") for chat in copied))
        self.assertNotIn("queue_since", blob)
        graph = self.studio.memory_view(new["id"])["graph"]
        texts = [node["text"] for node in graph["nodes"]]
        self.assertTrue(any("Le client a payé" in text and SECRET not in text for text in texts))
        self.assertTrue(any(link["rel"] == "rappelé par" for link in graph["links"]))
        self.assertNotIn(SECRET, json.dumps(graph))
        folder = self.home / new["home"]
        notes = (folder / "linux" / "notes.txt").read_text(encoding="utf-8")
        self.assertIn("note privee", notes)
        self.assertNotIn(SECRET, notes)
        self.assertIn(MASK, notes)
        self.assertFalse((folder / "linux" / "stolen.bin").exists())
        self.assertFalse((folder / "linux" / "clef.key").exists())
        self.assertFalse((folder / "linux" / "vers-vault").exists())
        self.assertFalse((folder / "vault.json").exists())
        self.assertFalse((folder / "coffre").exists())
        dumped = _tree(folder)
        self.assertIn("note privee", dumped)
        self.assertNotIn("AUTRE-BOT", dumped)
        self.assertNotIn("VAULT-FILE-MARKER", dumped)
        self.assertNotIn("COFFRE-DIR-MARKER", dumped)
        self.assertNotIn("SYMLINK", dumped)
        self.assertFalse(_forbidden(dumped), dumped)
        # The original bot, its files and its secret stay where they were.
        source_notes = (self.home / self.bot["home"] / "linux" / "notes.txt").read_text(encoding="utf-8")
        self.assertIn(SECRET, source_notes)
        self.assertTrue((self.home / self.bot["home"] / "coffre" / "cache.txt").is_file())
        self.assertEqual(Vault.for_home(self.home).get("Jeton boutique"), SECRET)
        self.assertEqual(Coffre.for_home(self.home).public_list()[0]["name"], COFFRE_NAME)
        source_ids = {chat["id"] for chat in data["chats"] if chat["bot_id"] == self.bot_id}
        self.assertEqual(source_ids, before_ids)
        source_personal = next(chat for chat in data["chats"] if chat["id"] == self.personal["id"])
        self.assertTrue(any(message.get("pending") for message in source_personal["messages"]))
        self.assertIn(SECRET, json.dumps(source_personal))
        routines = (self.home / "routines.json").read_text(encoding="utf-8")
        self.assertIn(self.bot_id, routines)
        self.assertNotIn(new["id"], routines)
        self.assertIn(ROUTINE_MARK, routines)
        self.assertNotIn(ROUTINE_MARK, dumped)
        self.assertNotIn(ROUTINE_MARK, self._template_blob())

    def test_copy_without_private_data(self):
        saved = self._saved()
        created = self.studio.create_from_template(saved["id"], "Trading nu", False)
        self.assertFalse(created["private"])
        self.assertEqual(created["chats"], 0)
        self.assertEqual(created["files"], 0)
        new = created["bot"]
        self.assertEqual(new["instructions"][:13], "Réponds court")
        self.assertEqual(new["skills"], ["finance", "odoo"])
        self.assertEqual(new["icon"], "📈")
        self.assertEqual(new["model"], "DeepSeek")
        self.assertEqual(new["routing"]["default"]["model"], "deepseek-chat")
        self.assertNotIn("api_key", json.dumps(new["routing"]))
        self.assertEqual(new["memory"], [])
        self.assertNotIn(SECRET, new["instructions"])
        self.assertNotIn(COFFRE_NAME, new["instructions"])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(any(chat["bot_id"] == new["id"] for chat in data["chats"]))
        folder = self.home / new["home"]
        self.assertTrue((folder / "environnement.txt").is_file())
        self.assertFalse((folder / "linux" / "notes.txt").exists())
        self.assertFalse((folder / "memory" / "graph.json").exists())
        self.assertEqual(self.studio.memory_view(new["id"])["graph"]["nodes"], [])
        dumped = _tree(folder)
        self.assertNotIn("note privee", dumped)
        self.assertNotIn("Le client", dumped)
        self.assertNotIn("Bien reçu", dumped)
        self.assertFalse(_forbidden(dumped), dumped)
        self.assertFalse(_forbidden(json.dumps(new)), json.dumps(new))
        # A string that does not ask for private data stays on configuration only.
        bare = self.studio.create_from_template(saved["id"], "Trading encore", "sans")
        self.assertFalse(bare["private"])
        self.assertEqual(bare["bot"]["memory"], [])
        self.assertEqual(bare["chats"], 0)

    def test_missing_source_refuses_private_data_and_still_copies_configuration(self):
        saved = self._saved()
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data["bots"] = [bot for bot in data["bots"] if bot["id"] != self.bot_id]
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        studio = Studio(self.path)
        with self.assertRaises(ValueError):
            studio.create_from_template(saved["id"], "Sans origine", True)
        created = studio.create_from_template(saved["id"], "Configuration seule", False)
        self.assertEqual(created["bot"]["skills"], ["finance", "odoo"])
        self.assertEqual(created["bot"]["memory"], [])
        self.assertNotIn(SECRET, created["bot"]["instructions"])
        self.assertFalse((self.home / created["bot"]["home"] / "linux" / "notes.txt").exists())
        with self.assertRaises(LookupError):
            studio.create_from_template("t999", "Personne", False)
        with self.assertRaises(LookupError):
            studio.save_template("b999", "Absent")
        with self.assertRaises(ValueError):
            studio.save_template(self.other["id"], "x" * 81)
        studio.delete_template(saved["id"])
        self.assertEqual(studio.view()["templates"], [])
        with self.assertRaises(LookupError):
            studio.delete_template(saved["id"])

    def test_a_guest_does_not_see_templates(self):
        saved = self._saved()
        self.studio.invite(self.project["id"], "owner", "Luan")
        self.assertEqual(self.studio.templates_of("luan"), [])
        self.assertEqual(self.studio.view("luan")["templates"], [])
        self.assertEqual(self.studio.view("owner")["templates"][0]["id"], saved["id"])


class TemplateHttpTests(unittest.TestCase):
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
        self.cookies = {}
        self.call("owner", "/v1/me")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, who, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookies.get(who, "")}
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookies[who] = got.split(";", 1)[0]
        raw = res.read().decode("utf-8")
        status = res.status if hasattr(res, "status") else res.code
        if path == "/" or not raw.startswith("{") and not raw.startswith("["):
            return {"_status": status, "_raw": raw}
        payload = json.loads(raw or "{}")
        payload["_status"] = status
        payload["_raw"] = raw
        return payload

    def test_endpoints_page_and_guest(self):
        page = Path(__file__).resolve().parents[1] / "src" / "alwaysbot" / "page.html"
        source = page.read_text(encoding="utf-8")
        for needle in (
            "Enregistrer comme modèle",
            "Créer un bot depuis un modèle",
            "Sans ses données privées",
            "Avec ses données privées",
            "/v1/bots/template",
            "/v1/bots/from-template",
            "Les secrets du Vault",
            "coffre confidentiel",
            "tpl-without",
            "tpl-with",
        ):
            self.assertIn(needle, source)
        served = self.call("owner", "/")
        self.assertEqual(served["_status"], 200)
        self.assertIn("Sans ses données privées", served["_raw"])
        self.assertIn("Avec ses données privées", served["_raw"])

        studio = self.call("owner", "/v1/studio")
        bot_id = studio["bots"][0]["id"]
        self.call("owner", "/v1/bots/instructions", {"id": bot_id, "instructions": "Réponds en trois points."})
        self.call("owner", "/v1/bots/skills", {"id": bot_id, "skills": ["finance"]})
        self.call("owner", "/v1/memory", {"bot_id": bot_id, "text": "Note privée du bot"})
        chat_id = self.call("owner", "/v1/chats", {"bot_id": bot_id})["chat"]["id"]
        self.call("owner", "/v1/chat", {"message": "Bonjour le modèle", "chat_id": chat_id, "thread": chat_id})

        saved = self.call("owner", "/v1/bots/template", {"id": bot_id, "name": "Modèle test"})
        self.assertEqual(saved["_status"], 200, saved)
        self.assertEqual(saved["template"]["skills"], ["finance"])
        self.assertIn("trois points", saved["template"]["instructions"])
        self.assertNotIn("memory", saved["template"])
        self.assertNotIn("Note privée", json.dumps(saved["template"]))
        template_id = saved["template"]["id"]

        bare = self.call("owner", "/v1/bots/from-template", {"template": template_id, "name": "Copie nue", "private": False})
        self.assertEqual(bare["_status"], 200, bare)
        self.assertFalse(bare["private"])
        self.assertEqual(bare["chats"], 0)
        self.assertEqual(bare["bot"]["memory"], [])
        self.assertEqual(bare["bot"]["skills"], ["finance"])
        self.assertIn("trois points", bare["bot"]["instructions"])

        full = self.call("owner", "/v1/bots/from-template", {"template": template_id, "name": "Copie pleine", "private": True})
        self.assertEqual(full["_status"], 200, full)
        self.assertTrue(full["private"])
        self.assertGreaterEqual(full["chats"], 1)
        self.assertIn("Note privée du bot", full["bot"]["memory"])
        listed = self.call("owner", "/v1/studio")
        copied_chats = [chat for chat in listed["chats"] if chat["bot_id"] == full["bot"]["id"]]
        self.assertTrue(copied_chats)
        opened = self.call("owner", "/v1/chats?id=" + copied_chats[0]["id"])
        self.assertIn("Bonjour le modèle", [message["text"] for message in opened["chat"]["messages"]])

        self.assertEqual(self.call("owner", "/v1/bots/from-template", {"template": "t999", "name": "X", "private": False})["_status"], 404)
        self.assertEqual(self.call("owner", "/v1/bots/template", {"id": "b999", "name": "X"})["_status"], 404)
        self.assertEqual(self.call("owner", "/v1/bots/template/delete", {"id": template_id})["_status"], 200)
        self.assertEqual(self.call("owner", "/v1/studio")["templates"], [])

        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        invited = self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        self.call("visitor", "/v1/invite/accept", {"token": invited["member"]["invite_token"]})
        self.assertEqual(self.call("visitor", "/v1/bots/template", {"id": bot_id, "name": "Non"})["_status"], 403)
        self.assertEqual(self.call("visitor", "/v1/bots/from-template", {"template": template_id, "name": "Non", "private": True})["_status"], 403)
        self.assertEqual(self.call("visitor", "/v1/bots/template/delete", {"id": template_id})["_status"], 403)
        self.assertEqual(self.call("visitor", "/v1/studio").get("templates"), [])


if __name__ == "__main__":
    unittest.main()

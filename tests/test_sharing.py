"""Inviting someone on a project: private discussions, common project memory."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.studio import OWNER, Studio


def _setup():
    tmp = tempfile.TemporaryDirectory()
    studio = Studio(Path(tmp.name) / "studio.json")
    project = studio.add_project("Cabinet")
    bot = studio.add_bot("Manager", "Cabinet")
    return tmp, studio, project, bot


class SharingStudioTests(unittest.TestCase):
    def test_invite_adds_a_member_with_a_status(self):
        tmp, studio, project, _bot = _setup()
        with tmp:
            member = studio.invite(project["id"], OWNER, "  Luan Dupont ")
            self.assertEqual(member["name"], "Luan Dupont")
            self.assertEqual(member["status"], "invité")
            shown = next(p for p in studio.view()["projects"] if p["id"] == project["id"])
            self.assertEqual([m["role"] for m in shown["members"]], ["owner", "collaborator"])
            with self.assertRaises(ValueError):
                studio.invite(project["id"], OWNER, "luan dupont")
            with self.assertRaises(ValueError):
                studio.invite(project["id"], OWNER, "  ")
            with self.assertRaises(PermissionError):
                studio.invite(project["id"], "luan dupont", "autre")

    def test_each_member_has_a_private_conversation(self):
        tmp, studio, project, bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "luan@example.com")
            mine = studio.open_chat(bot["id"], project["id"], OWNER)
            theirs = studio.open_chat(bot["id"], project["id"], "Luan@Example.com")
            self.assertNotEqual(mine["id"], theirs["id"])
            studio.add_message(mine["id"], "user", "secret du propriétaire")
            studio.add_message(theirs["id"], "user", "question de Luan")
            self.assertTrue(studio.can_access_chat(theirs["id"], "luan@example.com"))
            self.assertFalse(studio.can_access_chat(mine["id"], "luan@example.com"))
            self.assertFalse(studio.can_access_chat(theirs["id"], OWNER))
            luan_view = studio.view("luan@example.com")
            self.assertEqual([c["id"] for c in luan_view["chats"]], [theirs["id"]])
            self.assertEqual([c["id"] for c in studio.view(OWNER)["chats"]], [mine["id"]])
            self.assertEqual(studio.history(theirs["id"]), [{"role": "user", "text": "question de Luan"}])
            self.assertEqual([r["id"] for r in studio.search("secret", actor="luan@example.com") if r["kind"] == "chat"], [])
            self.assertEqual(len([r for r in studio.search("secret") if r["kind"] == "chat"]), 1)
            self.assertEqual(studio.view("luan@example.com")["notices"], [])
            status = next(m for m in studio.view()["projects"][0]["members"] if m["id"] == "luan@example.com")["status"]
            self.assertEqual(status, "actif")

    def test_only_members_see_the_project(self):
        tmp, studio, project, bot = _setup()
        with tmp:
            self.assertEqual(studio.view("luan")["projects"], [])
            with self.assertRaises(PermissionError):
                studio.open_chat(bot["id"], project["id"], "luan")
            studio.invite(project["id"], OWNER, "luan")
            self.assertEqual([p["id"] for p in studio.view("luan")["projects"]], [project["id"]])
            self.assertEqual(studio.view("luan")["projects"][0]["mine"], "collaborator")

    def test_project_memory_is_shared_and_reaches_the_model(self):
        tmp, studio, project, bot = _setup()
        with tmp:
            home = Path(tmp.name)
            config = home / "bot.json"
            config.write_text(json.dumps({
                "name": "anna",
                "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
            }), encoding="utf-8")
            seen = []

            def post(base_url, api_key, model, messages):
                seen.append([dict(m) for m in messages])
                return "ok"

            ai = Bot(config, home / "data", post=post)
            studio.invite(project["id"], OWNER, "luan")
            studio.add_project_memory(project["id"], "luan", "Le cabinet ouvre à 8h")
            mine = studio.open_chat(bot["id"], project["id"], OWNER)
            theirs = studio.open_chat(bot["id"], project["id"], "luan")
            studio.add_message(mine["id"], "user", "mot de passe: ananas")
            studio.add_message(mine["id"], "assistant", "noté")
            ai.chat("Quand ouvre-t-on ?", studio.bot_brief(theirs["id"]), studio.history(theirs["id"]))
            sent = json.dumps(seen[-1], ensure_ascii=False)
            self.assertIn("Le cabinet ouvre à 8h", sent)
            self.assertNotIn("ananas", sent)
            ai.chat("Et moi ?", studio.bot_brief(mine["id"]), studio.history(mine["id"]))
            sent = json.dumps(seen[-1], ensure_ascii=False)
            self.assertIn("Le cabinet ouvre à 8h", sent)
            self.assertIn("ananas", sent)
            self.assertIn("luan", studio.bot_brief(mine["id"]))
            with self.assertRaises(PermissionError):
                studio.add_project_memory(project["id"], "intrus", "x")
            studio.remove_project_memory(project["id"], OWNER, 0)
            self.assertNotIn("8h", studio.bot_brief(theirs["id"]))

    def test_remove_member_and_owner_is_protected(self):
        tmp, studio, project, bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "luan")
            theirs = studio.open_chat(bot["id"], project["id"], "luan")
            with self.assertRaises(PermissionError):
                studio.remove_member(project["id"], "luan", "luan")
            with self.assertRaises(PermissionError):
                studio.remove_member(project["id"], OWNER, OWNER)
            studio.remove_member(project["id"], OWNER, "luan")
            members = studio.view()["projects"][0]["members"]
            self.assertEqual([m["id"] for m in members], [OWNER])
            self.assertEqual(studio.view("luan")["projects"], [])
            self.assertFalse(studio.can_access_chat(theirs["id"], "luan"))
            with self.assertRaises(LookupError):
                studio.remove_member(project["id"], OWNER, "luan")

    def test_members_survive_a_restart_and_old_projects_get_an_owner(self):
        tmp, studio, project, bot = _setup()
        with tmp:
            studio.invite(project["id"], OWNER, "luan")
            studio.add_project_memory(project["id"], OWNER, "fait commun")
            chat = studio.open_chat(bot["id"], project["id"], "luan")
            path = studio.path
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["projects"][0]["members"][1]["id"], "luan")
            again = Studio(path)
            shown = again.view()["projects"][0]
            self.assertEqual([m["id"] for m in shown["members"]], [OWNER, "luan"])
            self.assertEqual(shown["memory"], ["fait commun"])
            self.assertTrue(again.can_access_chat(chat["id"], "luan"))
            for item in data["projects"]:
                item.pop("members")
                item.pop("memory")
            for item in data["chats"]:
                item.pop("member")
            path.write_text(json.dumps(data), encoding="utf-8")
            old = Studio(path)
            self.assertEqual(old.view()["projects"][0]["mine"], "owner")
            self.assertEqual(len(old.view()["chats"]), 1)

    def test_owner_aliases_are_the_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json", owner_aliases=("Anna@Example.com",))
            project = studio.add_project("P")
            self.assertEqual(studio.identity("anna@example.com"), OWNER)
            self.assertTrue(studio.is_owner(project["id"], "anna@example.com"))
            with self.assertRaises(ValueError):
                studio.invite(project["id"], "anna@example.com", "anna@example.com")


class SharingHttpTests(unittest.TestCase):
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
        self.cookies = {"owner": "", "guest": ""}
        self.call("owner", "/v1/me")
        self.call("guest", "/v1/me", headers={"Tailscale-User-Login": "huuchihoang@gmail.com"})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, who, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookies[who]}
        head.update(headers or {})
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookies[who] = got.split(";", 1)[0]
        payload = json.loads(res.read().decode("utf-8"))
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload

    def test_invite_flow_over_http(self):
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        pid = project["id"]
        bot_id = self.call("owner", "/v1/studio")["bots"][0]["id"]
        self.assertEqual(self.call("guest", "/v1/studio")["projects"], [])
        self.assertEqual(self.call("guest", "/v1/chats", {"bot_id": bot_id, "project_id": pid})["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/projects/invite", {"project": pid, "who": "x"})["_status"], 403)
        invited = self.call("owner", "/v1/projects/invite", {"project": pid, "who": "huuchihoang@gmail.com"})
        self.assertEqual(invited["member"]["status"], "invité")
        self.assertEqual([p["id"] for p in self.call("guest", "/v1/studio")["projects"]], [pid])
        mine = self.call("owner", "/v1/chats", {"bot_id": bot_id, "project_id": pid})["chat"]["id"]
        theirs = self.call("guest", "/v1/chats", {"bot_id": bot_id, "project_id": pid})["chat"]["id"]
        self.assertNotEqual(mine, theirs)
        self.assertEqual(self.call("guest", "/v1/chats?id=" + mine)["_status"], 404)
        self.assertEqual(self.call("owner", "/v1/chats?id=" + theirs)["_status"], 404)
        self.assertEqual(self.call("guest", "/v1/chat", {"message": "salut", "chat_id": mine})["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/connectors")["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/items/rename", {"kind": "project", "id": pid, "name": "Vol"})["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/projects/members/remove", {"project": pid, "member": "huuchihoang@gmail.com"})["_status"], 403)
        self.assertEqual(self.call("owner", "/v1/projects/members/remove", {"project": pid, "member": "owner"})["_status"], 403)
        self.assertEqual(self.call("guest", "/v1/projects/memory", {"project": pid, "text": "Fait commun"})["memory"], ["Fait commun"])
        self.assertEqual(self.call("owner", "/v1/studio")["projects"][0]["memory"], ["Fait commun"])
        self.call("owner", "/v1/projects/members/remove", {"project": pid, "member": "huuchihoang@gmail.com"})
        self.assertEqual(self.call("guest", "/v1/studio")["projects"], [])
        self.assertEqual(self.call("guest", "/v1/chats?id=" + theirs)["_status"], 404)


if __name__ == "__main__":
    unittest.main()

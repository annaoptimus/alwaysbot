"""An invitation opens the person's access, not only a name noted on the project."""

import argparse
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.studio import OWNER, Studio


class InviteAccessStudioTests(unittest.TestCase):
    def test_name_invite_gets_a_link_and_email_invite_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            project = studio.add_project("Cabinet")
            by_name = studio.invite(project["id"], OWNER, "Luan")
            by_email = studio.invite(project["id"], OWNER, "othman@example.com")
            self.assertTrue(by_name.get("invite_token"))
            self.assertFalse(by_email.get("invite_token"))
            self.assertEqual(studio.invite_member(by_name["invite_token"]), "luan")
            self.assertIsNone(studio.invite_member("inconnu"))
            self.assertTrue(studio.invited_email("Othman@Example.com"))
            self.assertFalse(studio.invited_email("autre@example.com"))
            owner_view = studio.view(OWNER)["projects"][0]["members"]
            self.assertTrue(next(m for m in owner_view if m["id"] == "luan").get("invite_token"))

    def test_old_name_invite_gets_a_link_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            project = studio.add_project("Cabinet")
            studio.invite(project["id"], OWNER, "Luan")
            data = json.loads(studio.path.read_text(encoding="utf-8"))
            data["projects"][0]["members"][1].pop("invite_token", None)
            studio.path.write_text(json.dumps(data), encoding="utf-8")
            again = Studio(studio.path)
            members = again.view(OWNER)["projects"][0]["members"]
            token = next(m for m in members if m["id"] == "luan").get("invite_token")
            self.assertTrue(token)
            self.assertEqual(again.invite_member(token), "luan")

    def test_link_session_ends_when_the_person_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            studio = Studio(Path(tmp) / "studio.json")
            project = studio.add_project("Cabinet")
            member = studio.invite(project["id"], OWNER, "Luan")
            session = studio.open_invite_session(member["invite_token"])
            self.assertEqual(studio.invite_session_member(session), "luan")
            again = Studio(studio.path)
            self.assertEqual(again.invite_session_member(session), "luan")
            studio.remove_member(project["id"], OWNER, "luan")
            self.assertIsNone(studio.invite_session_member(session))
            self.assertIsNone(studio.open_invite_session(member["invite_token"]))
            self.assertFalse(studio.invited_email("luan"))


class InviteAccessHttpTests(unittest.TestCase):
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

    def call(self, who, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json", "Cookie": self.cookies.get(who, "")}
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

    def test_invited_email_outside_the_allow_list_can_sign_in(self):
        stranger = {"Tailscale-User-Login": "othman@example.com"}
        before = self.call("stranger", "/v1/me", headers=stranger)
        self.assertEqual(before["_status"], 401)
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        pid = project["id"]
        self.call("owner", "/v1/projects/invite", {"project": pid, "who": "othman@example.com"})
        self.cookies["stranger"] = ""
        signed = self.call("stranger", "/v1/me", headers=stranger)
        self.assertEqual(signed["_status"], 200)
        self.assertEqual(signed["email"], "othman@example.com")
        view = self.call("stranger", "/v1/studio")
        self.assertEqual([p["id"] for p in view["projects"]], [pid])
        self.assertEqual(view["me"], "othman@example.com")
        self.assertFalse(any(m.get("invite_token") for m in view["projects"][0]["members"]))
        self.assertEqual(self.call("stranger", "/v1/connectors")["_status"], 403)
        bot_id = self.call("owner", "/v1/studio")["bots"][0]["id"]
        chat = self.call("stranger", "/v1/chats", {"bot_id": bot_id, "project_id": pid})
        self.assertEqual(chat["_status"], 200)
        self.call("owner", "/v1/projects/members/remove", {"project": pid, "member": "othman@example.com"})
        self.assertEqual(self.call("stranger", "/v1/studio")["projects"], [])
        self.cookies["stranger"] = ""
        self.assertEqual(self.call("stranger", "/v1/me", headers=stranger)["_status"], 401)

    def test_name_invite_link_signs_the_person_in_as_that_member(self):
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        pid = project["id"]
        invited = self.call("owner", "/v1/projects/invite", {"project": pid, "who": "Luan"})
        token = invited["member"]["invite_token"]
        bad = self.call("visitor", "/v1/invite/accept", {"token": "pas-un-lien"})
        self.assertEqual(bad["_status"], 403)
        self.assertIn("invitation", bad["error"])
        accepted = self.call("visitor", "/v1/invite/accept", {"token": token})
        self.assertEqual(accepted["_status"], 200)
        self.assertTrue(self.cookies.get("visitor", "").startswith("alwaysbot="))
        # On this PC, /v1/me opens the owner session by itself; the invitation session must win.
        me = self.call("visitor", "/v1/me")
        self.assertEqual(me["_status"], 200)
        self.assertEqual(me["email"], "luan")
        view = self.call("visitor", "/v1/studio")
        self.assertEqual(view["_status"], 200)
        self.assertEqual(view["me"], "luan")
        self.assertEqual([p["id"] for p in view["projects"]], [pid])
        self.assertFalse(any(m.get("invite_token") for m in view["projects"][0]["members"]))
        bot_id = self.call("owner", "/v1/studio")["bots"][0]["id"]
        mine = self.call("owner", "/v1/chats", {"bot_id": bot_id, "project_id": pid})["chat"]["id"]
        theirs = self.call("visitor", "/v1/chats", {"bot_id": bot_id, "project_id": pid})
        self.assertEqual(theirs["_status"], 200)
        self.assertNotEqual(mine, theirs["chat"]["id"])
        self.assertEqual(self.call("visitor", "/v1/chats?id=" + mine)["_status"], 404)
        self.assertEqual(self.call("visitor", "/v1/connectors")["_status"], 403)
        self.call("owner", "/v1/projects/members/remove", {"project": pid, "member": "luan"})
        self.assertEqual(self.call("visitor", "/v1/studio")["_status"], 401)
        self.assertEqual(self.call("visitor2", "/v1/invite/accept", {"token": token})["_status"], 403)


if __name__ == "__main__":
    unittest.main()

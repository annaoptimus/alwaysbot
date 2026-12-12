"""Star (favourite, no order change), project markers, and activity that lifts a discussion but never above pinned ones."""

import argparse
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.studio import OWNER, Studio


class StarsStudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = Studio(Path(self.tmp.name) / "studio.json")
        self.bot = self.studio.view(OWNER)["bots"][0]["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def chat(self, text):
        chat = self.studio.open_chat(self.bot)
        self.studio.add_message(chat["id"], "user", text)
        time.sleep(1.05)
        return chat["id"]

    def order(self):
        return [c["id"] for c in self.studio.view(OWNER)["chats"]]

    def test_activity_lifts_a_discussion_but_never_above_pinned(self):
        a, b, c = self.chat("A"), self.chat("B"), self.chat("C")
        self.assertEqual(self.order(), [c, b, a])
        self.studio.pin("chat", a, True)
        self.assertEqual(self.order(), [a, c, b])
        self.studio.add_message(b, "assistant", "réponse")
        self.assertEqual(self.order(), [a, b, c])
        view = {x["id"]: x for x in self.studio.view(OWNER)["chats"]}
        self.assertTrue(view[a]["pinned"])
        self.assertFalse(view[b]["pinned"])
        # Unpinning puts it back according to its last activity.
        self.studio.pin("chat", a, False)
        self.assertEqual(self.order(), [b, c, a])

    def test_pinned_discussions_keep_the_order_they_were_pinned(self):
        a, b, c = self.chat("A"), self.chat("B"), self.chat("C")
        self.studio.pin("chat", b, True)
        time.sleep(0.01)
        self.studio.pin("chat", a, True)
        self.studio.add_message(a, "user", "encore")
        self.assertEqual(self.order(), [b, a, c])

    def test_star_does_not_change_the_order(self):
        a, b, c = self.chat("A"), self.chat("B"), self.chat("C")
        self.studio.star("chat", a, True)
        self.assertEqual(self.order(), [c, b, a])
        view = {x["id"]: x for x in self.studio.view(OWNER)["chats"]}
        self.assertTrue(view[a]["starred"])
        self.assertFalse(view[a]["pinned"])
        self.studio.star("chat", a, False)
        self.assertFalse({x["id"]: x for x in self.studio.view(OWNER)["chats"]}[a]["starred"])

    def test_renaming_a_discussion_is_activity(self):
        a, b = self.chat("A"), self.chat("B")
        self.studio.rename("chat", a, "A renommée")
        self.assertEqual(self.order(), [a, b])

    def test_project_marker_and_personal_star(self):
        project = self.studio.add_project("Cabinet")
        self.assertEqual(self.studio.view(OWNER)["projects"][0]["marker"], "")
        self.studio.set_marker(project["id"], "Bloqué")
        shown = self.studio.view(OWNER)["projects"][0]
        self.assertEqual(shown["marker"], "bloqué")
        with self.assertRaises(ValueError):
            self.studio.set_marker(project["id"], "urgent")
        self.studio.set_marker(project["id"], "")
        self.assertEqual(self.studio.view(OWNER)["projects"][0]["marker"], "")
        self.studio.invite(project["id"], OWNER, "Luan")
        self.studio.star("project", project["id"], True, OWNER)
        self.assertTrue(self.studio.view(OWNER)["projects"][0]["starred"])
        self.assertFalse(self.studio.view("luan")["projects"][0]["starred"])
        self.assertNotIn("stars", self.studio.view(OWNER)["projects"][0])
        again = Studio(self.studio.path)
        self.assertTrue(again.view(OWNER)["projects"][0]["starred"])


class StarsHttpTests(unittest.TestCase):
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

    def test_star_pin_and_marker_through_the_api(self):
        studio = self.call("/v1/studio")
        bot_id = studio["bots"][0]["id"]
        chat = self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]
        project = self.call("/v1/projects", {"name": "Cabinet"})["project"]["id"]
        starred = self.call("/v1/items/star", {"kind": "chat", "id": chat, "starred": True})
        self.assertEqual(starred["_status"], 200)
        self.assertTrue(next(c for c in starred["chats"] if c["id"] == chat)["starred"])
        pinned = self.call("/v1/items/pin", {"kind": "chat", "id": chat, "pinned": True})
        self.assertTrue(next(c for c in pinned["chats"] if c["id"] == chat)["pinned"])
        marked = self.call("/v1/projects/marker", {"id": project, "marker": "à relire"})
        self.assertEqual(next(p for p in marked["projects"] if p["id"] == project)["marker"], "à relire")
        self.assertEqual(self.call("/v1/projects/marker", {"id": project, "marker": "nope"})["_status"], 400)
        self.assertEqual(self.call("/v1/items/star", {"kind": "bot", "id": bot_id, "starred": True})["_status"], 400)
        self.assertEqual(self.call("/v1/items/star", {"kind": "chat", "id": "c999", "starred": True})["_status"], 403)
        pstar = self.call("/v1/items/star", {"kind": "project", "id": project, "starred": True})
        self.assertTrue(next(p for p in pstar["projects"] if p["id"] == project)["starred"])


if __name__ == "__main__":
    unittest.main()

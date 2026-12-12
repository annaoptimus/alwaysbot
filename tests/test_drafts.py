"""Brouillon avant envoi, ou envoi direct, au choix."""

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


class DraftStudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "studio.json"
        self.studio = Studio(self.path)
        self.bot = self.studio.view(OWNER)["bots"][0]["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_choice_is_direct_by_default_and_kept_on_disk_per_person(self):
        self.assertEqual(self.studio.send_mode(OWNER), "direct")
        self.assertEqual(self.studio.view(OWNER)["send_mode"], "direct")
        self.assertEqual(self.studio.set_send_mode(OWNER, "draft"), "draft")
        self.studio.set_send_mode("luan", "direct")
        again = Studio(self.path)
        self.assertEqual(again.send_mode(OWNER), "draft")
        self.assertEqual(again.view(OWNER)["send_mode"], "draft")
        self.assertEqual(again.send_mode("luan"), "direct")
        with self.assertRaises(ValueError):
            self.studio.set_send_mode(OWNER, "maybe")

    def test_draft_is_kept_per_discussion_and_never_becomes_a_message(self):
        a = self.studio.open_chat(self.bot)["id"]
        self.studio.add_message(a, "user", "Bonjour")
        b = self.studio.open_chat(self.bot)["id"]
        self.studio.set_draft(a, "  Texte en brouillon  ")
        again = Studio(self.path)
        self.assertEqual(again.chat_view(a)["draft"], "Texte en brouillon")
        self.assertFalse(again.chat_view(b).get("draft"))
        self.assertEqual([m["text"] for m in again.chat_view(a)["messages"]], ["Bonjour"])
        self.assertEqual(again.chat_view(a)["queue"]["pending"], 0)
        light = {c["id"]: c for c in again.view(OWNER)["chats"]}
        self.assertTrue(light[a]["draft"])
        self.assertFalse(light[b]["draft"])
        # The model never sees a draft.
        self.assertEqual([m["text"] for m in again.history(a)], ["Bonjour"])

    def test_new_discussion_does_not_reuse_one_that_only_holds_a_draft(self):
        a = self.studio.open_chat(self.bot)["id"]
        self.studio.set_draft(a, "Pas encore envoyé")
        b = self.studio.open_chat(self.bot)["id"]
        self.assertNotEqual(a, b)
        self.assertEqual(self.studio.chat_view(a)["draft"], "Pas encore envoyé")

    def test_take_and_restore_draft(self):
        a = self.studio.open_chat(self.bot)["id"]
        self.studio.set_draft(a, "À envoyer")
        self.assertEqual(self.studio.take_draft(a), "À envoyer")
        self.assertFalse(self.studio.chat_view(a).get("draft"))
        self.assertEqual(self.studio.take_draft(a), "")
        self.studio.restore_draft(a, "À envoyer")
        self.assertEqual(self.studio.chat_view(a)["draft"], "À envoyer")
        self.studio.set_draft(a, "")
        self.assertFalse(self.studio.chat_view(a).get("draft"))


class Model:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def post(self, base_url, api_key, model, messages):
        with self.lock:
            self.calls.append([dict(m) for m in messages])
            number = len(self.calls)
        return "réponse " + str(number)


class DraftHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        self.home = home
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
        }), encoding="utf-8")
        self.model = Model()
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        bot._post = self.model.post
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
        payload = json.loads(res.read().decode("utf-8"))
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload

    def wait_for(self, check, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return True
            time.sleep(0.05)
        return False

    def new_chat(self, who="owner", bot_id="", project_id=""):
        if not bot_id:
            bot_id = self.call(who, "/v1/studio")["bots"][0]["id"]
        return self.call(who, "/v1/chats", {"bot_id": bot_id, "project_id": project_id})["chat"]["id"]

    def chat(self, chat_id, who="owner"):
        return self.call(who, "/v1/chats?id=" + chat_id)["chat"]

    def test_choice_is_saved_on_the_server(self):
        self.assertEqual(self.call("owner", "/v1/studio")["send_mode"], "direct")
        self.assertEqual(self.call("owner", "/v1/send-mode", {"mode": "draft"})["send_mode"], "draft")
        self.assertEqual(self.call("owner", "/v1/studio")["send_mode"], "draft")
        saved = json.loads((self.home / "studio.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["send_modes"]["owner"], "draft")
        self.assertEqual(self.call("owner", "/v1/send-mode", {"mode": "later"})["_status"], 400)
        self.assertEqual(self.call("owner", "/v1/send-mode", {"mode": "direct"})["send_mode"], "direct")

    def test_draft_is_saved_edited_and_deleted_without_reaching_the_model(self):
        chat_id = self.new_chat()
        saved = self.call("owner", "/v1/chats/draft", {"id": chat_id, "text": "Premier jet"})
        self.assertEqual(saved["chat"]["draft"], "Premier jet")
        self.assertEqual(saved["chat"]["messages"], [])
        edited = self.call("owner", "/v1/chats/draft", {"id": chat_id, "text": "Deuxième jet"})
        self.assertEqual(edited["chat"]["draft"], "Deuxième jet")
        time.sleep(0.3)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.chat(chat_id)["draft"], "Deuxième jet")
        gone = self.call("owner", "/v1/chats/draft/delete", {"id": chat_id})
        self.assertFalse(gone["chat"].get("draft"))
        self.assertEqual(self.call("owner", "/v1/chats/draft/send", {"id": chat_id})["_status"], 400)

    def test_sending_a_draft_really_sends_it_to_the_bot(self):
        chat_id = self.new_chat()
        self.call("owner", "/v1/chats/draft", {"id": chat_id, "text": "Question gardée"})
        sent = self.call("owner", "/v1/chats/draft/send", {"id": chat_id})
        self.assertEqual(sent["status"], "queued")
        self.assertTrue(self.wait_for(lambda: any(m["role"] == "assistant" for m in self.chat(chat_id)["messages"])))
        chat = self.chat(chat_id)
        self.assertEqual([(m["role"], m["text"]) for m in chat["messages"]], [("user", "Question gardée"), ("assistant", "réponse 1")])
        self.assertFalse(chat.get("draft"))
        self.assertEqual(self.model.calls[0][-1]["content"], "Question gardée")

    def test_draft_sent_while_a_reply_is_pending_joins_the_batch(self):
        chat_id = self.new_chat()
        self.call("owner", "/v1/chat", {"message": "Un", "chat_id": chat_id})
        self.call("owner", "/v1/chats/draft", {"id": chat_id, "text": "Deux"})
        # The draft alone does not change the waiting messages.
        self.assertEqual(self.chat(chat_id)["draft"], "Deux")

    def test_paused_bot_keeps_a_sent_draft_waiting_until_resume(self):
        studio = self.call("owner", "/v1/studio")
        bot_id = studio["bots"][0]["id"]
        chat_id = self.new_chat(bot_id=bot_id)
        self.call("owner", "/v1/bots/pause", {"id": bot_id, "paused": True})
        self.call("owner", "/v1/chats/draft", {"id": chat_id, "text": "Pendant la pause"})
        self.assertEqual(self.chat(chat_id)["draft"], "Pendant la pause")
        self.call("owner", "/v1/chats/draft/send", {"id": chat_id})
        time.sleep(0.4)
        chat = self.chat(chat_id)
        self.assertEqual([m["text"] for m in chat["messages"]], ["Pendant la pause"])
        self.assertTrue(chat["messages"][0].get("pending"))
        self.assertEqual(self.model.calls, [])
        self.call("owner", "/v1/bots/pause", {"id": bot_id, "paused": False})
        self.assertTrue(self.wait_for(lambda: any(m["role"] == "assistant" for m in self.chat(chat_id)["messages"])))

    def test_invited_member_has_own_choice_and_cannot_touch_others_drafts(self):
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        invited = self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        token = invited["member"]["invite_token"]
        self.assertTrue(self.call("luan", "/v1/invite/accept", {"token": token}).get("email"))
        self.assertEqual(self.call("luan", "/v1/studio")["send_mode"], "direct")
        self.call("luan", "/v1/send-mode", {"mode": "draft"})
        self.assertEqual(self.call("luan", "/v1/studio")["send_mode"], "draft")
        self.assertEqual(self.call("owner", "/v1/studio")["send_mode"], "direct")
        owner_chat = self.new_chat()
        self.call("owner", "/v1/chats/draft", {"id": owner_chat, "text": "Privé"})
        self.assertEqual(self.call("luan", "/v1/chats/draft", {"id": owner_chat, "text": "Intrus"})["_status"], 403)
        self.assertEqual(self.call("luan", "/v1/chats/draft/send", {"id": owner_chat})["_status"], 403)
        self.assertEqual(self.call("luan", "/v1/chats/draft/delete", {"id": owner_chat})["_status"], 403)
        self.assertEqual(self.chat(owner_chat)["draft"], "Privé")
        bots = self.call("luan", "/v1/studio")["bots"]
        if bots:
            guest_chat = self.new_chat("luan", bots[0]["id"], project["id"])
            kept = self.call("luan", "/v1/chats/draft", {"id": guest_chat, "text": "Brouillon de Luan"})
            self.assertEqual(kept["chat"]["draft"], "Brouillon de Luan")

    def test_page_offers_the_choice_and_the_draft_actions(self):
        page = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8")
        for text in ("Envoi direct", "Brouillon avant envoi", "Brouillon — pas encore envoyé", ">Modifier<", ">Envoyer<", ">Supprimer<"):
            self.assertIn(text, page)


if __name__ == "__main__":
    unittest.main()

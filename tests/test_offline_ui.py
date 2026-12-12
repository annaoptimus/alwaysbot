"""Hors ligne : demander avant d'envoyer, répondre seulement ici, ou répondre ici puis améliorer au retour."""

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

from alwaysbot.offline import Offline


class Model:
    def __init__(self):
        self.calls = []
        self.same = False
        self.same_text = ""
        self.lock = threading.Lock()

    def post(self, base_url, api_key, model, messages):
        with self.lock:
            self.calls.append([dict(m) for m in messages])
            number = len(self.calls)
        if self.same:
            return self.same_text
        return "réponse en ligne"


class OfflineHttpTests(unittest.TestCase):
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

    def offline(self, who="owner"):
        return self.call(who, "/v1/offline")

    def texts(self, chat_id, who="owner"):
        return [(m["role"], m["text"]) for m in self.chat(chat_id, who)["messages"]]

    def answered(self, chat_id, who="owner"):
        return self.wait_for(lambda: any(m["role"] == "assistant" and not m.get("device") for m in self.chat(chat_id, who)["messages"]))

    def test_mode_is_saved_per_person_and_survives_restart(self):
        self.assertEqual(self.offline()["mode"], "improve")
        self.assertEqual(self.call("owner", "/v1/offline/mode", {"mode": "ask"})["mode"], "ask")
        self.assertEqual(self.offline()["mode"], "ask")
        self.assertEqual(self.offline()["label"], "Demander avant d'envoyer")
        saved = json.loads((self.home / "offline.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["modes"]["owner"], "ask")
        self.assertEqual(Offline(self.home / "offline.json").mode_for("owner"), "ask")
        self.assertEqual(self.call("owner", "/v1/offline/mode", {"mode": "later"})["_status"], 400)
        self.assertEqual(self.offline()["mode"], "ask")

    def test_ask_keeps_the_message_visible_then_sends_it_to_its_own_discussion(self):
        self.call("owner", "/v1/offline/mode", {"mode": "ask"})
        a = self.new_chat()
        self.call("owner", "/v1/chat", {"message": "Facture de mars", "chat_id": a, "thread": a, "offline": True})
        b = self.new_chat()
        self.assertNotEqual(a, b)
        self.call("owner", "/v1/chat", {"message": "Et le devis", "chat_id": a, "thread": a, "offline": True})
        self.call("owner", "/v1/chat", {"message": "Autre discussion", "chat_id": b, "thread": b, "offline": True})
        held = self.chat(a)["messages"]
        self.assertEqual([(m["text"], m.get("held")) for m in held], [("Facture de mars", True), ("Et le devis", True)])
        self.assertEqual(self.chat(a)["queue"]["pending"], 0)
        state = self.offline()
        self.assertEqual(state["waiting"], 3)
        self.assertEqual(sorted(item["chat_id"] for item in state["items"]), sorted([a, a, b]))
        time.sleep(0.3)
        self.assertEqual(self.model.calls, [])
        sent = self.call("owner", "/v1/offline/send", {})
        self.assertEqual(sent["sent"], 3)
        self.assertEqual(sorted(sent["chats"]), sorted([a, b]))
        self.assertTrue(self.answered(a))
        self.assertTrue(self.answered(b))
        self.assertEqual(self.texts(a), [("user", "Facture de mars"), ("user", "Et le devis"), ("assistant", "réponse en ligne")])
        self.assertEqual(self.texts(b), [("user", "Autre discussion"), ("assistant", "réponse en ligne")])
        # The two kept messages of one discussion are answered together, as one batch.
        batch = [c for c in self.model.calls if "Facture de mars" in c[-1]["content"]]
        self.assertEqual(len(batch), 1)
        self.assertIn("Et le devis", batch[0][-1]["content"])
        self.assertEqual(self.offline()["waiting"], 0)

    def test_do_not_send_removes_the_kept_message(self):
        self.call("owner", "/v1/offline/mode", {"mode": "ask"})
        a = self.new_chat()
        self.call("owner", "/v1/chat", {"message": "À garder", "chat_id": a, "offline": True})
        self.call("owner", "/v1/chat", {"message": "À retirer", "chat_id": a, "offline": True})
        dropped = self.call("owner", "/v1/offline/drop", {"chat_id": a})
        self.assertEqual(dropped["dropped"], 2)
        self.assertEqual(self.chat(a)["messages"], [])
        self.assertEqual(self.offline()["waiting"], 0)
        time.sleep(0.3)
        self.assertEqual(self.model.calls, [])

    def test_kept_message_does_not_hide_messages_waiting_for_a_reply(self):
        a = self.new_chat()
        bot_id = self.chat(a)["bot_id"]
        self.call("owner", "/v1/bots/pause", {"id": bot_id, "paused": True})
        self.call("owner", "/v1/chat", {"message": "Pendant la pause", "chat_id": a})
        self.call("owner", "/v1/offline/mode", {"mode": "ask"})
        self.call("owner", "/v1/chat", {"message": "Hors ligne", "chat_id": a, "offline": True})
        self.assertEqual(self.chat(a)["queue"]["pending"], 1)
        self.call("owner", "/v1/bots/pause", {"id": bot_id, "paused": False})
        self.assertTrue(self.answered(a))
        messages = self.chat(a)["messages"]
        self.assertEqual([(m["text"], bool(m.get("held"))) for m in messages[:2]], [("Pendant la pause", False), ("Hors ligne", True)])
        self.assertEqual(messages[2]["role"], "assistant")

    def test_sending_kept_messages_while_paused_waits_for_the_resume(self):
        self.call("owner", "/v1/offline/mode", {"mode": "ask"})
        a = self.new_chat()
        bot_id = self.chat(a)["bot_id"]
        self.call("owner", "/v1/chat", {"message": "Gardé", "chat_id": a, "offline": True})
        self.call("owner", "/v1/bots/pause", {"id": bot_id, "paused": True})
        self.call("owner", "/v1/offline/send", {})
        time.sleep(0.4)
        self.assertEqual(self.model.calls, [])
        self.assertTrue(self.chat(a)["messages"][0].get("pending"))
        self.assertFalse(self.chat(a)["messages"][0].get("held"))
        self.call("owner", "/v1/bots/pause", {"id": bot_id, "paused": False})
        self.assertTrue(self.answered(a))

    def test_local_answers_on_the_device_and_nothing_is_sent_later(self):
        self.call("owner", "/v1/offline/mode", {"mode": "local"})
        a = self.new_chat()
        data = self.call("owner", "/v1/chat", {"message": "Note ça", "chat_id": a, "offline": True})
        self.assertEqual(data["status"], "local")
        messages = self.chat(a)["messages"]
        self.assertTrue(messages[-1].get("device"))
        self.assertNotIn("improve", messages[-1])
        self.call("owner", "/v1/offline/back", {})
        time.sleep(0.5)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.offline()["to_improve"], 0)
        self.assertEqual(len(self.chat(a)["messages"]), 2)

    def test_improve_replaces_the_answer_and_keeps_the_first_one(self):
        self.call("owner", "/v1/offline/mode", {"mode": "improve"})
        a = self.new_chat()
        self.call("owner", "/v1/chat", {"message": "Explique", "chat_id": a, "offline": True})
        reply = self.chat(a)["messages"][-1]
        self.assertEqual(reply["improve"], "waiting")
        local = reply["text"]
        self.assertEqual(self.offline()["to_improve"], 1)
        self.call("owner", "/v1/offline/back", {})
        self.assertTrue(self.wait_for(lambda: self.chat(a)["messages"][-1].get("improve") == "changed"))
        reply = self.chat(a)["messages"][-1]
        self.assertEqual(reply["text"], "réponse en ligne")
        self.assertEqual(reply["before"], local)
        self.assertEqual(self.offline()["to_improve"], 0)
        self.assertEqual(self.offline()["notices"][0]["thread"], a)
        # The online model saw the question and the answer given on the device.
        prompt = self.model.calls[-1][-1]["content"]
        self.assertIn("Explique", prompt)
        self.assertIn(local, prompt)

    def test_improve_says_nothing_more_when_the_answer_does_not_change(self):
        self.model.same = True
        self.call("owner", "/v1/offline/mode", {"mode": "improve"})
        a = self.new_chat()
        self.call("owner", "/v1/chat", {"message": "Pareil", "chat_id": a, "offline": True})
        local = self.chat(a)["messages"][-1]["text"]
        self.model.same_text = local
        self.call("owner", "/v1/offline/back", {})
        self.assertTrue(self.wait_for(lambda: self.chat(a)["messages"][-1].get("improve") == "same"))
        self.assertEqual(self.chat(a)["messages"][-1]["text"], local)
        self.assertEqual(self.offline()["notices"], [])

    def test_draft_sent_offline_in_ask_mode_is_kept_in_its_discussion(self):
        self.call("owner", "/v1/offline/mode", {"mode": "ask"})
        a = self.new_chat()
        self.call("owner", "/v1/chats/draft", {"id": a, "text": "Brouillon hors ligne"})
        sent = self.call("owner", "/v1/chats/draft/send", {"id": a, "offline": True})
        self.assertEqual(sent["status"], "waiting")
        chat = self.chat(a)
        self.assertFalse(chat.get("draft"))
        self.assertEqual([(m["text"], m.get("held")) for m in chat["messages"]], [("Brouillon hors ligne", True)])

    def test_invited_member_only_sees_and_sends_their_own_kept_messages(self):
        project = self.call("owner", "/v1/projects", {"name": "Cabinet"})["project"]
        invited = self.call("owner", "/v1/projects/invite", {"project": project["id"], "who": "Luan"})
        token = invited["member"]["invite_token"]
        self.assertTrue(self.call("luan", "/v1/invite/accept", {"token": token}).get("email"))
        self.call("owner", "/v1/offline/mode", {"mode": "ask"})
        owner_chat = self.new_chat()
        self.call("owner", "/v1/chat", {"message": "Privé", "chat_id": owner_chat, "offline": True})
        self.assertEqual(self.call("luan", "/v1/chat", {"message": "Intrus", "chat_id": owner_chat, "offline": True})["_status"], 403)
        self.assertEqual(self.offline("luan")["_status"], 200)
        self.assertEqual(self.offline("luan")["waiting"], 0)
        self.assertEqual(self.offline("luan")["mode"], "improve")
        self.call("luan", "/v1/offline/mode", {"mode": "local"})
        self.assertEqual(self.offline("luan")["mode"], "local")
        self.assertEqual(self.offline("owner")["mode"], "ask")
        self.assertEqual(self.call("luan", "/v1/offline/send", {})["sent"], 0)
        self.assertEqual(self.call("luan", "/v1/offline/drop", {})["dropped"], 0)
        self.assertEqual(self.offline("owner")["waiting"], 1)
        self.assertTrue(self.chat(owner_chat)["messages"][0].get("held"))
        bots = self.call("luan", "/v1/studio")["bots"]
        self.assertTrue(bots)
        if bots:
            guest_chat = self.new_chat("luan", bots[0]["id"], project["id"])
            self.call("luan", "/v1/offline/mode", {"mode": "ask"})
            kept = self.call("luan", "/v1/chat", {"message": "De Luan", "chat_id": guest_chat, "offline": True})
            self.assertEqual(kept["status"], "waiting")
            self.assertEqual(self.offline("luan")["waiting"], 1)
            self.assertEqual(self.call("luan", "/v1/offline/send", {})["sent"], 1)
            self.assertTrue(self.answered(guest_chat, "luan"))

    def test_page_offers_the_offline_choice_and_the_kept_messages(self):
        page = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8")
        for text in ("Demander avant d'envoyer", "Répondre seulement ici", "Répondre ici, puis améliorer au retour",
                     "Gardé hors ligne · en attente du réseau", "Ne pas envoyer", "Voir avant / après", "Sur cet appareil"):
            self.assertIn(text, page)


if __name__ == "__main__":
    unittest.main()

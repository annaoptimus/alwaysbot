"""Pause d'urgence : a paused bot keeps the messages but does not call the model until it resumes."""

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

from alwaysbot.studio import Studio


class Gate:
    """A fake model whose answers are released by the test."""

    def __init__(self):
        self.calls: list[str] = []
        self.release = threading.Semaphore(0)
        self.lock = threading.Lock()
        self.hold = True

    def post(self, base_url, api_key, model, messages, tools=None):
        users = [m["content"] for m in messages if m["role"] == "user"]
        with self.lock:
            self.calls.append(users[-1] if users else "")
            number = len(self.calls)
        if self.hold:
            self.release.acquire(timeout=20)
        return "réponse " + str(number)


class PauseHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}},
        }), encoding="utf-8")
        self.home = home
        self.model = Gate()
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
        self.cookies = {"owner": "", "guest": ""}
        self.call("/v1/me")
        self.call("/v1/me", who="guest", headers={"Tailscale-User-Login": "huuchihoang@gmail.com"})

    def tearDown(self):
        for _ in range(10):
            self.model.release.release()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None, who="owner", headers=None):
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

    def wait_for(self, check, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return True
            time.sleep(0.05)
        return False

    def bots(self):
        return self.call("/v1/studio")["bots"]

    def bot(self, bot_id):
        return next(b for b in self.bots() if b["id"] == bot_id)

    def stored_bot(self, bot_id):
        data = json.loads((self.home / "studio.json").read_text(encoding="utf-8"))
        return next(b for b in data["bots"] if b["id"] == bot_id)

    def new_chat(self, bot_id):
        return self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]

    def send(self, chat_id, text):
        return self.call("/v1/chat", {"message": text, "chat_id": chat_id, "thread": chat_id})

    def chat(self, chat_id):
        return self.call("/v1/chats?id=" + chat_id)["chat"]

    def pause(self, bot_id, paused=True):
        return self.call("/v1/bots/pause", {"id": bot_id, "paused": paused})

    def test_pause_persists_and_unknown_bot(self):
        bot_id = self.bots()[0]["id"]
        self.assertFalse(self.bot(bot_id).get("paused"))
        self.assertTrue(self.pause(bot_id)["bot"]["paused"])
        self.assertTrue(self.bot(bot_id)["paused"])
        self.assertTrue(self.stored_bot(bot_id)["paused"])
        # A restart reads the same flag.
        self.assertTrue(next(b for b in Studio(self.home / "studio.json").view()["bots"] if b["id"] == bot_id)["paused"])
        self.assertFalse(self.pause(bot_id, False)["bot"]["paused"])
        self.assertFalse(self.stored_bot(bot_id)["paused"])
        self.assertEqual(self.pause("b999")["_status"], 404)

    def test_messages_sent_while_paused_are_kept_and_answered_together_on_resume(self):
        self.model.hold = False
        bots = self.bots()
        bot_id, other_id = bots[0]["id"], bots[1]["id"]
        chat_id = self.new_chat(bot_id)
        other = self.new_chat(other_id)
        self.pause(bot_id)

        self.assertEqual(self.send(chat_id, "Premier en pause")["status"], "queued")
        self.send(chat_id, "Deuxième en pause")
        time.sleep(0.6)
        # Reading the discussion again does not start an answer while paused.
        waiting = self.chat(chat_id)
        self.assertEqual([(m["text"], m.get("pending")) for m in waiting["messages"]],
                         [("Premier en pause", True), ("Deuxième en pause", True)])
        self.assertEqual(waiting["queue"]["state"], "")
        self.assertEqual(self.model.calls, [])

        # Another bot is not paused and answers as usual.
        self.send(other, "Pour l'autre bot")
        self.assertTrue(self.wait_for(lambda: len(self.chat(other)["messages"]) == 2))
        self.assertEqual(len(self.model.calls), 1)

        self.pause(bot_id, False)
        self.assertTrue(self.wait_for(lambda: len(self.chat(chat_id)["messages"]) == 3))
        done = self.chat(chat_id)
        self.assertEqual([m["role"] for m in done["messages"]], ["user", "user", "assistant"])
        self.assertFalse(any(m.get("pending") for m in done["messages"]))
        self.assertEqual(len(self.model.calls), 2)
        self.assertIn("Premier en pause", self.model.calls[1])
        self.assertIn("Deuxième en pause", self.model.calls[1])
        self.assertIn("plusieurs messages", self.model.calls[1])

    def test_reply_in_progress_is_dropped_when_paused(self):
        bot_id = self.bots()[0]["id"]
        chat_id = self.new_chat(bot_id)
        self.send(chat_id, "Question en cours")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 1))
        self.assertEqual(self.chat(chat_id)["queue"]["state"], "busy")

        self.pause(bot_id)
        self.send(chat_id, "Encore une question")
        self.model.release.release()  # the answer comes back after the pause
        time.sleep(0.6)
        waiting = self.chat(chat_id)
        self.assertEqual([m["role"] for m in waiting["messages"]], ["user", "user"])
        self.assertTrue(all(m.get("pending") for m in waiting["messages"]))
        self.assertEqual(waiting["queue"]["state"], "")
        self.assertEqual(len(self.model.calls), 1)

        self.model.hold = False
        self.pause(bot_id, False)
        self.assertTrue(self.wait_for(lambda: len(self.chat(chat_id)["messages"]) == 3))
        done = self.chat(chat_id)
        self.assertEqual([m["role"] for m in done["messages"]], ["user", "user", "assistant"])
        self.assertEqual(len(self.model.calls), 2)
        self.assertIn("Question en cours", self.model.calls[1])
        self.assertIn("Encore une question", self.model.calls[1])

    def test_room_mentions_wait_while_paused_and_are_answered_on_resume(self):
        self.model.hold = False
        bots = self.bots()
        paused_bot = next(b for b in bots if b["name"] == "Trading")
        other_bot = next(b for b in bots if b["name"] == "Perso")
        project = self.call("/v1/projects", {"name": "Cabinet"})["project"]
        self.pause(paused_bot["id"])

        posted = self.call("/v1/rooms", {"project": project["id"], "text": "@Trading regarde ça"})
        self.assertFalse(posted.get("error"))
        # Another agent mentioned in the same thread is not blocked by the paused one.
        root = posted["room"]["messages"][0]["id"]
        self.call("/v1/rooms", {"project": project["id"], "text": "@Perso et toi ?", "parent": root})
        self.assertTrue(self.wait_for(lambda: any(
            r.get("kind") == "agent" and r.get("bot_id") == other_bot["id"]
            for r in self.call("/v1/rooms?project=" + project["id"])["room"]["messages"][0]["thread"]
        )))
        time.sleep(0.5)
        room = self.call("/v1/rooms?project=" + project["id"])["room"]
        agents = [r for r in room["messages"][0]["thread"] if r.get("kind") == "agent"]
        self.assertEqual([r["bot_id"] for r in agents], [other_bot["id"]])
        waiting = room["messages"][0]["waiting"]
        self.assertEqual([(w["bot_id"], w.get("paused")) for w in waiting], [(paused_bot["id"], True)])
        self.assertEqual(len(self.model.calls), 1)

        self.pause(paused_bot["id"], False)
        self.assertTrue(self.wait_for(lambda: any(
            r.get("kind") == "agent" and r.get("bot_id") == paused_bot["id"]
            for r in self.call("/v1/rooms?project=" + project["id"])["room"]["messages"][0]["thread"]
        )))
        room = self.call("/v1/rooms?project=" + project["id"])["room"]
        self.assertEqual(room["messages"][0]["waiting"], [])
        self.assertEqual(len(self.model.calls), 2)

    def test_offline_improvement_waits_while_paused(self):
        self.model.hold = False
        bot_id = self.bots()[0]["id"]
        chat_id = self.new_chat(bot_id)
        self.call("/v1/offline/mode", {"mode": "improve"})
        self.call("/v1/chat", {"message": "Hors ligne", "chat_id": chat_id, "thread": chat_id, "offline": True, "force_mode": "improve"})
        self.assertEqual(self.call("/v1/offline")["to_improve"], 1)
        self.pause(bot_id)
        self.call("/v1/offline/online", {"online": True})
        time.sleep(0.5)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.call("/v1/offline")["to_improve"], 1)
        self.pause(bot_id, False)
        self.assertTrue(self.wait_for(lambda: self.call("/v1/offline")["to_improve"] == 0))
        self.assertEqual(len(self.model.calls), 1)

    def test_guest_cannot_pause(self):
        bot_id = self.bots()[0]["id"]
        project = self.call("/v1/projects", {"name": "Cabinet"})["project"]
        self.call("/v1/projects/invite", {"project": project["id"], "who": "huuchihoang@gmail.com"})
        refused = self.call("/v1/bots/pause", {"id": bot_id, "paused": True}, who="guest")
        self.assertEqual(refused["_status"], 403)
        self.assertFalse(self.stored_bot(bot_id).get("paused"))


class PauseStudioTests(unittest.TestCase):
    def test_old_data_is_not_paused_and_paused_queue_is_not_claimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            self.assertTrue(all(bot["paused"] is False for bot in studio.view()["bots"]))
            bot = studio.add_bot("Perso")
            chat = studio.open_chat(bot["id"])
            studio.enqueue(chat["id"], "gardé")
            studio.pause_bot(bot["id"], True)
            self.assertFalse(studio.claim(chat["id"]))
            self.assertTrue(Studio(path).bot_paused(bot["id"]))
            self.assertEqual(studio.waiting_chats(bot["id"]), [chat["id"]])
            studio.pause_bot(bot["id"], False)
            self.assertTrue(studio.claim(chat["id"]))
            studio.pause_bot(bot["id"], True)
            self.assertFalse(studio.finish_batch(chat["id"], 1, "trop tard"))
            view = studio.chat_view(chat["id"])
            self.assertEqual([(m["role"], m.get("pending")) for m in view["messages"]], [("user", True)])
            self.assertEqual(view["queue"]["state"], "")


if __name__ == "__main__":
    unittest.main()

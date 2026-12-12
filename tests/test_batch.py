"""Several messages sent before the reply are kept and answered together."""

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
        self.calls: list[list[dict]] = []
        self.release = threading.Semaphore(0)
        self.lock = threading.Lock()
        self.fail = False

    def post(self, base_url, api_key, model, messages):
        with self.lock:
            self.calls.append([dict(m) for m in messages])
            number = len(self.calls)
        self.release.acquire(timeout=20)
        if self.fail:
            raise __import__("alwaysbot.provider", fromlist=["ProviderError"]).ProviderError("modèle en panne")
        users = [m["content"] for m in messages if m["role"] == "user"]
        return "réponse " + str(number) + " à " + str(len(users)) + " message(s)"


class BatchHttpTests(unittest.TestCase):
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
        self.cookie = ""
        self.call("/v1/me")

    def tearDown(self):
        for _ in range(10):
            self.model.release.release()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json", "Cookie": self.cookie})
        try:
            res = urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookie = got.split(";", 1)[0]
        return json.loads(res.read().decode("utf-8"))

    def new_chat(self, bot_id):
        return self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]

    def send(self, chat_id, text):
        return self.call("/v1/chat", {"message": text, "chat_id": chat_id, "thread": chat_id})

    def chat(self, chat_id):
        return self.call("/v1/chats?id=" + chat_id)["chat"]

    def wait_for(self, check, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return True
            time.sleep(0.05)
        return False

    def stored(self, chat_id):
        data = json.loads((self.home / "studio.json").read_text(encoding="utf-8"))
        return next(chat for chat in data["chats"] if chat["id"] == chat_id)

    def test_messages_sent_before_the_reply_are_kept_in_order_and_answered_once(self):
        bots = self.call("/v1/studio")["bots"]
        chat_id = self.new_chat(bots[0]["id"])
        other = self.new_chat(bots[1]["id"])

        first = self.send(chat_id, "Premier message")
        self.assertEqual(first["status"], "queued")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 1))
        # The message is saved at once, before the model answers.
        self.assertEqual([m["text"] for m in self.stored(chat_id)["messages"]], ["Premier message"])

        self.send(chat_id, "Deuxième message")
        self.send(chat_id, "Troisième message")
        waiting = self.chat(chat_id)
        self.assertEqual([m["text"] for m in waiting["messages"]], ["Premier message", "Deuxième message", "Troisième message"])
        self.assertTrue(all(m.get("pending") for m in waiting["messages"]))
        self.assertEqual(waiting["queue"], {"state": "busy", "error": "", "pending": 3})

        # Another bot's discussion has its own queue and is answered on its own.
        self.send(other, "Message pour l'autre bot")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 2))
        self.assertEqual(self.chat(other)["queue"]["pending"], 1)

        # The first answer did not know the later messages: it is dropped, and the model is asked again with all three.
        self.model.release.release()
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 3))
        asked = self.model.calls[2][-1]["content"]
        self.assertIn("plusieurs messages", asked)
        positions = [asked.index(text) for text in ("Premier message", "Deuxième message", "Troisième message")]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn("autre bot", asked)
        self.assertEqual([m["role"] for m in self.chat(chat_id)["messages"]], ["user", "user", "user"])

        self.model.release.release()  # the other bot's answer
        self.model.release.release()  # the combined answer
        self.assertTrue(self.wait_for(lambda: self.chat(chat_id)["queue"]["pending"] == 0 and self.chat(other)["queue"]["pending"] == 0))
        done = self.chat(chat_id)
        self.assertEqual([m["role"] for m in done["messages"]], ["user", "user", "user", "assistant"])
        self.assertEqual([m["text"] for m in done["messages"][:3]], ["Premier message", "Deuxième message", "Troisième message"])
        self.assertFalse(any(m.get("pending") for m in done["messages"]))
        self.assertEqual(done["queue"]["state"], "")
        other_done = self.chat(other)
        self.assertEqual([(m["role"], m["text"]) for m in other_done["messages"]][:1], [("user", "Message pour l'autre bot")])
        self.assertEqual([m["role"] for m in other_done["messages"]], ["user", "assistant"])
        self.assertEqual(len(self.model.calls), 3)

        # Reloading reads the same stored discussion: no duplicate, nothing lost.
        again = Studio(self.home / "studio.json").chat(chat_id)
        self.assertEqual(again["messages"], self.stored(chat_id)["messages"])
        self.assertEqual(len(again["messages"]), 4)
        listed = {c["id"]: c for c in self.call("/v1/studio")["chats"]}
        self.assertEqual(listed[chat_id]["pending"], 0)

    def test_next_message_after_the_reply_follows_the_discussion(self):
        bot_id = self.call("/v1/studio")["bots"][0]["id"]
        chat_id = self.new_chat(bot_id)
        self.send(chat_id, "Bonjour")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 1))
        self.model.release.release()
        self.assertTrue(self.wait_for(lambda: len(self.chat(chat_id)["messages"]) == 2))
        self.send(chat_id, "Et ensuite ?")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 2))
        roles = [(m["role"], m["content"]) for m in self.model.calls[1] if m["role"] != "system"]
        self.assertEqual(roles[0], ("user", "Bonjour"))
        self.assertEqual(roles[1][0], "assistant")
        self.assertEqual(roles[2], ("user", "Et ensuite ?"))
        self.assertNotIn("plusieurs messages", roles[2][1])
        self.model.release.release()
        self.assertTrue(self.wait_for(lambda: len(self.chat(chat_id)["messages"]) == 4))
        self.assertEqual([m["role"] for m in self.chat(chat_id)["messages"]], ["user", "assistant", "user", "assistant"])

    def test_failed_reply_keeps_the_messages_and_a_new_message_retries_them_together(self):
        bot_id = self.call("/v1/studio")["bots"][0]["id"]
        chat_id = self.new_chat(bot_id)
        self.model.fail = True
        self.send(chat_id, "Message gardé")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 1))
        self.model.release.release()
        self.assertTrue(self.wait_for(lambda: self.chat(chat_id)["queue"]["state"] == "error"))
        failed = self.chat(chat_id)
        self.assertEqual([(m["text"], m.get("pending")) for m in failed["messages"]], [("Message gardé", True)])
        self.assertIn("panne", failed["queue"]["error"])
        # Reading again does not retry in a loop while the error stands.
        time.sleep(0.3)
        self.chat(chat_id)
        self.assertEqual(len(self.model.calls), 1)

        self.model.fail = False
        self.send(chat_id, "On réessaie")
        self.assertTrue(self.wait_for(lambda: len(self.model.calls) == 2))
        asked = self.model.calls[1][-1]["content"]
        self.assertIn("Message gardé", asked)
        self.assertIn("On réessaie", asked)
        self.model.release.release()
        self.assertTrue(self.wait_for(lambda: len(self.chat(chat_id)["messages"]) == 3))
        self.assertEqual([m["role"] for m in self.chat(chat_id)["messages"]], ["user", "user", "assistant"])


class BatchStudioTests(unittest.TestCase):
    def test_waiting_messages_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "studio.json"
            studio = Studio(path)
            bot = studio.add_bot("Perso")
            chat = studio.open_chat(bot["id"])
            studio.enqueue(chat["id"], "un")
            self.assertTrue(studio.claim(chat["id"]))
            studio.enqueue(chat["id"], "deux")
            self.assertFalse(studio.claim(chat["id"]))
            restarted = Studio(path)
            self.assertEqual(restarted.release_stale(), [chat["id"]])
            history, texts = restarted.batch(chat["id"])
            self.assertEqual(history, [])
            self.assertEqual(texts, ["un", "deux"])
            self.assertTrue(restarted.claim(chat["id"]))
            self.assertFalse(restarted.finish_batch(chat["id"], 1, "trop tôt"))
            self.assertTrue(restarted.finish_batch(chat["id"], 2, "ensemble"))
            view = restarted.chat_view(chat["id"])
            self.assertEqual([(m["role"], m["text"]) for m in view["messages"]], [("user", "un"), ("user", "deux"), ("assistant", "ensemble")])
            self.assertEqual(view["queue"]["pending"], 0)
            self.assertEqual(restarted.release_stale(), [])


if __name__ == "__main__":
    unittest.main()

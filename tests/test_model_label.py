"""Each bot reply shows which model wrote it: MiniMax, then DeepSeek."""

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

from alwaysbot.bot import Bot
from alwaysbot.provider import ProviderError, model_label
from alwaysbot.studio import Studio

MINIMAX = {"base_url": "https://api.minimax.io/v1", "model": "MiniMax-M3.1-Flash", "api_key": "k"}
DEEPSEEK = {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_key": "k"}


class Models:
    """Two fake providers. MiniMax can be switched off to force the fallback."""

    def __init__(self):
        self.calls: list[tuple[str, list[dict]]] = []
        self.minimax_down = False
        self.tool_first = False
        self.lock = threading.Lock()

    def post(self, base_url, api_key, model, messages, tools=None):
        with self.lock:
            self.calls.append((model, [dict(m) for m in messages]))
        if "minimax" in base_url and self.minimax_down:
            raise ProviderError("MiniMax indisponible")
        if self.tool_first and tools and not any(m["role"] == "tool" for m in messages):
            return {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "function": {"name": "list_dir", "arguments": "{}"}}]}
        return "réponse de " + model


class ModelLabelTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps({
            "name": "AlwaysBot",
            "routing": {"default": MINIMAX, "fallback": [DEEPSEEK]},
        }), encoding="utf-8")
        self.home = home
        self.models = Models()
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        bot._post = self.models.post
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
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json", "Cookie": self.cookie})
        try:
            res = urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        got = res.headers.get("Set-Cookie")
        if got:
            self.cookie = got.split(";", 1)[0]
        return json.loads(res.read().decode("utf-8"))

    def new_chat(self):
        bot_id = self.call("/v1/studio")["bots"][0]["id"]
        return self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]

    def send(self, chat_id, text, **extra):
        body = {"message": text, "chat_id": chat_id, "thread": chat_id}
        body.update(extra)
        return self.call("/v1/chat", body)

    def chat(self, chat_id):
        return self.call("/v1/chats?id=" + chat_id)["chat"]

    def wait_reply(self, chat_id, count):
        end = time.time() + 10
        while time.time() < end:
            chat = self.chat(chat_id)
            if len(chat["messages"]) >= count and chat["messages"][-1]["role"] == "assistant":
                return chat
            time.sleep(0.05)
        self.fail("no reply")

    def stored(self, chat_id):
        data = json.loads((self.home / "studio.json").read_text(encoding="utf-8"))
        return next(chat for chat in data["chats"] if chat["id"] == chat_id)

    def test_minimax_answer_is_labelled_minimax(self):
        chat_id = self.new_chat()
        self.assertEqual(self.send(chat_id, "Bonjour")["status"], "queued")
        chat = self.wait_reply(chat_id, 2)
        reply = chat["messages"][-1]
        self.assertEqual(reply["text"], "réponse de MiniMax-M3.1-Flash")
        self.assertEqual(reply["model"], "MiniMax")
        self.assertNotIn("model", chat["messages"][0])

    def test_deepseek_answer_is_labelled_deepseek_when_minimax_fails(self):
        chat_id = self.new_chat()
        self.models.minimax_down = True
        self.send(chat_id, "Bonjour")
        reply = self.wait_reply(chat_id, 2)["messages"][-1]
        self.assertEqual(reply["text"], "réponse de deepseek-chat")
        self.assertEqual(reply["model"], "DeepSeek")
        tried = [model for model, _ in self.models.calls]
        self.assertEqual(tried[-1], "deepseek-chat")
        self.assertTrue(all(model == "MiniMax-M3.1-Flash" for model in tried[:-1]))

    def test_label_survives_reload(self):
        chat_id = self.new_chat()
        self.send(chat_id, "Un")
        self.wait_reply(chat_id, 2)
        self.models.minimax_down = True
        self.send(chat_id, "Deux")
        self.wait_reply(chat_id, 4)
        stored = self.stored(chat_id)["messages"]
        self.assertEqual([m.get("model") for m in stored], [None, "MiniMax", None, "DeepSeek"])
        # A restart reads the same file, and the discussion sent to the page keeps the labels.
        again = Studio(self.home / "studio.json").chat_view(chat_id)
        self.assertEqual([m.get("model") for m in again["messages"]], [None, "MiniMax", None, "DeepSeek"])
        self.assertEqual([m.get("model") for m in self.chat(chat_id)["messages"]], [None, "MiniMax", None, "DeepSeek"])

    def test_history_sent_to_the_model_has_no_label(self):
        chat_id = self.new_chat()
        self.send(chat_id, "Un")
        self.wait_reply(chat_id, 2)
        self.send(chat_id, "Deux")
        self.wait_reply(chat_id, 4)
        second = self.models.calls[-1][1]
        self.assertTrue(any(m["role"] == "assistant" for m in second))
        for message in second:
            self.assertEqual(set(message) - {"tool_calls", "tool_call_id"}, {"role", "content"})
        self.assertNotIn("MiniMax\"", json.dumps([m for m in second if m["role"] != "system"]))
        history = Studio(self.home / "studio.json").history(chat_id)
        for turn in history:
            self.assertEqual(set(turn), {"role", "text"})

    def test_batched_messages_get_one_reply_with_the_right_label(self):
        chat_id = self.new_chat()
        studio = Studio(self.home / "studio.json")
        # Two messages waiting together, answered by DeepSeek.
        studio.enqueue(chat_id, "Premier")
        studio.enqueue(chat_id, "Deuxième")
        self.assertTrue(studio.claim(chat_id))
        self.models.minimax_down = True
        bot = Bot(self.home / "config.json", self.home / "direct", post=self.models.post)
        history, texts = studio.batch(chat_id)
        reply = bot.chat("\n".join(texts), "", history)
        self.assertEqual(reply.model, "DeepSeek")
        self.assertTrue(studio.finish_batch(chat_id, len(texts), reply, reply.model))
        messages = self.chat(chat_id)["messages"]
        self.assertEqual([m["role"] for m in messages], ["user", "user", "assistant"])
        self.assertEqual(messages[-1]["model"], "DeepSeek")

    def test_tool_calls_record_the_model_that_wrote_the_final_text(self):
        chat_id = self.new_chat()
        self.models.tool_first = True
        self.send(chat_id, "Liste")
        reply = self.wait_reply(chat_id, 2)["messages"][-1]
        self.assertEqual(reply["model"], "MiniMax")
        self.assertEqual(len(self.models.calls), 2)

    def test_offline_reply_on_the_device_claims_no_online_model(self):
        chat_id = self.new_chat()
        data = self.send(chat_id, "Hors ligne", offline=True, force_mode="local")
        self.assertTrue(data["reply"].startswith("Réponse sur cet appareil"))
        self.assertEqual(data.get("model"), "")
        messages = self.chat(chat_id)["messages"]
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertNotIn("model", messages[-1])
        self.assertEqual(self.models.calls, [])

    def test_old_messages_without_a_model_stay_without_label(self):
        chat_id = self.new_chat()
        studio = Studio(self.home / "studio.json")
        studio.add_message(chat_id, "user", "ancien")
        studio.add_message(chat_id, "assistant", "ancienne réponse")
        self.assertNotIn("model", self.chat(chat_id)["messages"][-1])


class ModelLabelUnitTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(model_label(MINIMAX), "MiniMax")
        self.assertEqual(model_label(DEEPSEEK), "DeepSeek")
        self.assertEqual(model_label({"base_url": "http://127.0.0.1:8819/v1", "model": "fake"}), "fake")
        self.assertEqual(model_label({"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4.6"}), "Z.ai")
        self.assertEqual(model_label(None), "")

    def test_reply_is_still_a_plain_string(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.json"
            config.write_text(json.dumps({"name": "a", "routing": {"default": MINIMAX, "fallback": [DEEPSEEK]}}), encoding="utf-8")
            models = Models()
            bot = Bot(config, root / "data", post=models.post)
            reply = bot.chat("salut")
            self.assertEqual(reply, "réponse de MiniMax-M3.1-Flash")
            self.assertIsInstance(reply, str)
            self.assertEqual(reply.model, "MiniMax")
            local = bot.reply_local("salut")
            self.assertEqual(local.model, "")
            config.write_text(json.dumps({"name": "a", "routing": {"default": MINIMAX, "local": {"base_url": "http://localhost:1/v1", "model": "petit", "api_key": "k"}}}), encoding="utf-8")
            bot = Bot(config, root / "data2", post=models.post)
            self.assertEqual(bot.reply_local("salut").model, "Sur cet appareil")


if __name__ == "__main__":
    unittest.main()

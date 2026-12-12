"""Warning when a bot spends too much: tokens per bot, ceiling, warning before the ceiling."""

import argparse
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot import provider
from alwaysbot.bot import Bot
from alwaysbot.studio import DEFAULT_SPEND_LIMIT, Studio


def _studio():
    tmp = tempfile.TemporaryDirectory()
    return tmp, Studio(Path(tmp.name) / "studio.json")


class SpendStudioTests(unittest.TestCase):
    def test_new_bot_starts_at_zero_with_default_ceiling(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            sp = bot["spending"]
            self.assertEqual(sp["tokens"], 0)
            self.assertEqual(sp["limit"], DEFAULT_SPEND_LIMIT)
            self.assertEqual(sp["level"], "ok")

    def test_usage_adds_up_per_bot_and_warns_before_the_ceiling(self):
        tmp, studio = _studio()
        with tmp:
            first, second = studio.view()["bots"][:2]
            studio.set_spend_limit(first["id"], 1000)
            studio.record_spend(first["id"], {"prompt_tokens": 500, "completion_tokens": 200, "total_tokens": 700, "calls": 1})
            info = studio.record_spend(first["id"], {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100, "calls": 2, "estimated_calls": 1})
            self.assertEqual(info["tokens"], 800)
            self.assertEqual(info["calls"], 3)
            self.assertEqual(info["percent"], 80)
            self.assertEqual(info["level"], "warn")
            self.assertTrue(info["estimated"])
            info = studio.record_spend(first["id"], {"total_tokens": 250, "calls": 1})
            self.assertEqual(info["level"], "over")
            bots = {b["id"]: b for b in studio.view()["bots"]}
            self.assertEqual(bots[second["id"]]["spending"]["tokens"], 0)
            self.assertEqual(bots[first["id"]]["spending"]["tokens"], 1050)

    def test_no_ceiling_never_warns_and_limit_is_checked(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            studio.set_spend_limit(bot["id"], 0)
            info = studio.record_spend(bot["id"], {"total_tokens": 5_000_000, "calls": 1})
            self.assertEqual(info["level"], "ok")
            saved = studio.set_spend_limit(bot["id"], "2 000")
            self.assertEqual(saved["spending"]["limit"], 2000)
            self.assertEqual(saved["spending"]["level"], "over")
            studio.set_spend_limit(bot["id"], None)
            again = next(b for b in studio.view()["bots"] if b["id"] == bot["id"])
            self.assertEqual(again["spending"]["limit"], DEFAULT_SPEND_LIMIT)
            for bad in (-1, "abc", 1.5, True, 2_000_000_000):
                with self.assertRaises(ValueError):
                    studio.set_spend_limit(bot["id"], bad)
            with self.assertRaises(LookupError):
                studio.set_spend_limit("b999", 10)

    def test_count_starts_again_each_month(self):
        tmp, studio = _studio()
        with tmp:
            bot = studio.view()["bots"][0]
            december = datetime(2026, 12, 12, 12, 0).timestamp()
            january = datetime(2027, 1, 2, 12, 0).timestamp()
            studio.record_spend(bot["id"], {"total_tokens": 900, "calls": 1}, now=december)
            data = json.loads((Path(tmp.name) / "studio.json").read_text(encoding="utf-8"))
            stored = next(b for b in data["bots"] if b["id"] == bot["id"])
            self.assertEqual(studio._spend_info(stored, now=december)["tokens"], 900)
            self.assertEqual(studio._spend_info(stored, now=january)["tokens"], 0)
            info = studio.record_spend(bot["id"], {"total_tokens": 5, "calls": 1}, now=january)
            self.assertEqual(info["tokens"], 5)


class SpendProviderTests(unittest.TestCase):
    def test_provider_counts_are_used_and_not_kept_in_the_message(self):
        def post(base_url, api_key, model, messages, tools=None):
            return {"role": "assistant", "content": "ok", "_alwaysbot_usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42}}

        meter = provider.start_meter()
        message, _ = provider.complete([{"base_url": "x", "model": "m", "api_key": "k"}], [{"role": "user", "content": "hi"}], post=post)
        got = provider.take_meter()
        self.assertIs(got, meter)
        self.assertEqual(got["total_tokens"], 42)
        self.assertEqual(got["estimated_calls"], 0)
        self.assertNotIn("_alwaysbot_usage", message)

    def test_missing_counts_are_estimated(self):
        def post(base_url, api_key, model, messages):
            return {"role": "assistant", "content": "abcd" * 10}

        provider.start_meter()
        provider.complete([{"base_url": "x", "model": "m", "api_key": "k"}], [{"role": "user", "content": "x" * 40}], post=post)
        got = provider.take_meter()
        self.assertEqual(got["estimated_calls"], 1)
        self.assertEqual(got["prompt_tokens"], 10)
        self.assertEqual(got["completion_tokens"], 10)

    def test_bot_reply_carries_its_usage_including_tool_rounds(self):
        tmp = tempfile.TemporaryDirectory()
        with tmp:
            home = Path(tmp.name)
            config = home / "config.json"
            config.write_text(json.dumps({"name": "t", "routing": {"default": {"base_url": "https://x.invalid", "model": "m", "api_key": "k"}}}), encoding="utf-8")
            calls = []

            def post(base_url, api_key, model, messages, tools=None):
                calls.append(1)
                if len(calls) == 1:
                    return {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "list_dir", "arguments": "{}"}}],
                            "_alwaysbot_usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
                return {"role": "assistant", "content": "fini", "_alwaysbot_usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25}}

            bot = Bot(config, home, post=post)
            reply = bot.chat("liste", "", [])
            self.assertEqual(str(reply), "fini")
            self.assertEqual(reply.usage["total_tokens"], 40)
            self.assertEqual(reply.usage["calls"], 2)


class SpendHttpTests(unittest.TestCase):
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
        self.usage = {"prompt_tokens": 600, "completion_tokens": 250, "total_tokens": 850}

        def post(base_url, api_key, model, messages, tools=None):
            message = {"role": "assistant", "content": "réponse"}
            if self.usage:
                message["_alwaysbot_usage"] = dict(self.usage)
            return message

        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        bot._post = post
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
        self.status = res.status
        return json.loads(res.read().decode("utf-8"))

    def spending(self, bot_id):
        return next(b for b in self.call("/v1/studio")["bots"] if b["id"] == bot_id)["spending"]

    def wait_for(self, check, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return True
            time.sleep(0.05)
        return False

    def test_reply_counts_toward_its_bot_and_warning_shows_before_ceiling(self):
        bots = self.call("/v1/studio")["bots"]
        bot_id = bots[0]["id"]
        self.call("/v1/bots/spend-limit", {"id": bot_id, "limit": 1000})
        chat_id = self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]
        self.call("/v1/chat", {"message": "Bonjour", "chat_id": chat_id, "thread": chat_id})
        self.assertTrue(self.wait_for(lambda: self.spending(bot_id)["tokens"] == 850))
        sp = self.spending(bot_id)
        self.assertEqual(sp["level"], "warn")
        self.assertEqual(sp["percent"], 85)
        self.assertEqual(self.spending(bots[1]["id"])["tokens"], 0)
        chat = self.call("/v1/chats?id=" + chat_id)["chat"]
        self.assertNotIn("_alwaysbot_usage", json.dumps(chat))

    def test_limit_endpoint_validates(self):
        bot_id = self.call("/v1/studio")["bots"][0]["id"]
        bad = self.call("/v1/bots/spend-limit", {"id": bot_id, "limit": "beaucoup"})
        self.assertEqual(self.status, 400)
        self.assertIn("nombre", bad["error"])
        missing = self.call("/v1/bots/spend-limit", {"id": "b999", "limit": 5})
        self.assertEqual(self.status, 404)
        ok = self.call("/v1/bots/spend-limit", {"id": bot_id, "limit": 3000})
        self.assertEqual(ok["bot"]["spending"]["limit"], 3000)

    def test_page_has_the_spending_dialog_and_banner(self):
        res = urllib.request.urlopen(urllib.request.Request(self.base + "/", headers={"Cookie": self.cookie}), timeout=20)
        page = res.read().decode("utf-8")
        for needle in ('id="spend-banner"', 'id="spend-form"', "Dépense et plafond", "/v1/bots/spend-limit"):
            self.assertIn(needle, page)


if __name__ == "__main__":
    unittest.main()

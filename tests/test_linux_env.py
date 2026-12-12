"""Un Linux séparé par agent sur le Spark, sans toucher à Megatron."""

import argparse
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from alwaysbot.bot import Bot
from alwaysbot.linux_env import LinuxEnvs
from alwaysbot.tools import execute

LINUX = sys.platform.startswith("linux")


def sandbox_works(home: Path) -> bool:
    return LINUX and LinuxEnvs(home).probe()[0]


class LinuxEnvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "megatron").mkdir()
        (self.home / "megatron" / "secret.txt").write_text("MEGATRON", encoding="utf-8")
        (self.home / ".env").write_text("MINIMAX_API_KEY=cache", encoding="utf-8")
        self.env = LinuxEnvs(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_agent_gets_its_own_folder_under_alwaysbot(self):
        a = self.env.linux_dir("b1")
        b = self.env.linux_dir("b2")
        self.assertNotEqual(a, b)
        self.assertEqual(a, self.home / "agents" / "b1" / "linux")
        self.assertEqual(b, self.home / "agents" / "b2" / "linux")

    def test_bad_ids_and_megatron_paths_are_refused(self):
        for bad in ("../megatron", "..", "a/b", "", "b1;rm", "/etc"):
            with self.assertRaises(ValueError):
                self.env.linux_dir(bad)
        mega_home = self.home / "megatron-home"
        mega_home.mkdir()
        with self.assertRaises(ValueError):
            LinuxEnvs(mega_home).linux_dir("b1")

    def test_windows_changes_nothing(self):
        win = LinuxEnvs(self.home, platform="win32")
        status = win.status("b1")
        self.assertEqual(status["state"], "windows")
        self.assertFalse(status["available"])
        win.prepare("b1")
        self.assertFalse(win.linux_dir("b1").exists())
        self.assertIn("Ubuntu", win.run("b1", "ls"))

    def test_an_agent_writes_in_its_own_linux_and_not_in_another(self):
        if not sandbox_works(self.home):
            self.skipTest("pas de Linux séparé ici")
        self.assertEqual(self.env.status("b1")["state"], "not_prepared")
        self.assertTrue(self.env.prepare("b1")["prepared"])
        self.assertEqual(self.env.status("b1")["state"], "ready")
        out = self.env.run("b1", "echo bonjour > salut.txt; cat salut.txt")
        self.assertIn("exit 0", out)
        self.assertEqual((self.env.linux_dir("b1") / "salut.txt").read_text(encoding="utf-8"), "bonjour\n")
        other = self.env.run("b2", "cat salut.txt")
        self.assertNotIn("bonjour", other)
        self.assertIn("exit 1", other)

    def test_the_agent_linux_has_its_own_name_and_sees_neither_megatron_nor_keys(self):
        if not sandbox_works(self.home):
            self.skipTest("pas de Linux séparé ici")
        out = self.env.run(
            "b1",
            "cat /proc/sys/kernel/hostname; ls /; ls " + str(self.home) + "; cat " + str(self.home / "megatron" / "secret.txt")
            + "; cat " + str(self.home / ".env") + "; env",
        )
        self.assertIn("alwaysbot-b1", out)
        self.assertNotIn("MEGATRON", out)
        self.assertNotIn("MINIMAX_API_KEY", out)
        self.assertNotIn("MEGATRON", out)
        listing = self.env.run("b1", "ls -a /; ls -a /workspace")
        self.assertNotIn("megatron", listing)
        self.assertNotIn(".env", listing)

    def test_the_system_is_read_only_and_there_is_no_network(self):
        if not sandbox_works(self.home):
            self.skipTest("pas de Linux séparé ici")
        out = self.env.run("b1", "touch /usr/zz; touch /etc/zz")
        self.assertIn("Read-only", out)
        net = self.env.run("b1", "python3 -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 2)'")
        self.assertIn("exit 1", net)

    def test_check_reports_the_agent_linux(self):
        if not sandbox_works(self.home):
            self.skipTest("pas de Linux séparé ici")
        info = self.env.check("b3")
        self.assertEqual(info["state"], "ready")
        self.assertIn("nom=alwaysbot-b3", info["check"])
        self.assertIn("megatron=0", info["check"])

    def test_a_long_command_is_stopped(self):
        if not sandbox_works(self.home):
            self.skipTest("pas de Linux séparé ici")
        self.assertEqual(self.env.run("b1", "sleep 5", timeout=1), "timed out")

    def test_the_command_arguments_never_mount_the_host_home_or_use_the_gpu(self):
        args = self.env.command_args("b1", "ls")
        self.assertIn("--unshare-all", args)
        self.assertIn("--clearenv", args)
        joined = " ".join(args)
        self.assertNotIn("--bind /home", joined)
        self.assertNotIn("gpu", joined.lower())
        self.assertNotIn("docker", joined)


class BotToolsTests(unittest.TestCase):
    def test_the_bot_tools_use_the_linux_of_the_agent_that_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            if not sandbox_works(home):
                self.skipTest("pas de Linux séparé ici")
            config = home / "config.json"
            config.write_text(json.dumps({"name": "AlwaysBot", "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}}}), encoding="utf-8")
            bot = Bot(config, home)
            calls = {"n": 0}

            def fake_post(url, api_key, model, messages, tools=None):
                payload = {"messages": messages}
                calls["n"] += 1
                if calls["n"] % 2 == 1:
                    return {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "run_command", "arguments": json.dumps({"command": "echo " + payload_agent["id"] + " > qui.txt; cat /proc/sys/kernel/hostname"})}},
                    ]}
                return {"role": "assistant", "content": "fait"}

            payload_agent = {"id": "b1"}
            bot._post = fake_post
            calls["n"] = 0
            bot.chat("écris", agent_id="b1", history=[])
            payload_agent["id"] = "b2"
            calls["n"] = 0
            bot.chat("écris", agent_id="b2", history=[])
            self.assertEqual((home / "agents" / "b1" / "linux" / "qui.txt").read_text(encoding="utf-8").strip(), "b1")
            self.assertEqual((home / "agents" / "b2" / "linux" / "qui.txt").read_text(encoding="utf-8").strip(), "b2")
            self.assertFalse((bot.workspace / "qui.txt").exists())

    def test_without_an_agent_the_shared_workspace_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = home / "config.json"
            config.write_text(json.dumps({"name": "AlwaysBot"}), encoding="utf-8")
            bot = Bot(config, home)
            self.assertEqual(bot._linux_agent(), "")
            self.assertIn("wrote", execute("write_file", {"path": "a.txt", "content": "x"}, bot.workspace))
            self.assertTrue((bot.workspace / "a.txt").exists())


class LinuxHttpTests(unittest.TestCase):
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
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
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
        _payload, cookie = self.raw("/v1/me")
        self.owner = cookie

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def raw(self, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        head = {"Content-Type": "application/json"}
        head.update(headers or {})
        try:
            res = urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=head), timeout=20)
        except urllib.error.HTTPError as exc:
            res = exc
        cookie = (res.headers.get("Set-Cookie") or "").split(";", 1)[0]
        payload = json.loads(res.read().decode("utf-8"))
        payload["_status"] = res.status if hasattr(res, "status") else res.code
        return payload, cookie

    def call(self, path, body=None, cookie=None):
        return self.raw(path, body, {"Cookie": self.owner if cookie is None else cookie})[0]

    def a_bot(self):
        studio = self.call("/v1/studio")
        if studio["bots"]:
            return studio["bots"][0]["id"]
        return self.call("/v1/bots", {"name": "Anna"})["bot"]["id"]

    def test_status_prepare_and_check(self):
        bot_id = self.a_bot()
        info = self.call("/v1/bots/linux?id=" + bot_id)
        self.assertEqual(info["_status"], 200)
        self.assertEqual(info["folder"], "agents/" + bot_id)
        if not sandbox_works(self.home):
            self.assertIn(info["state"], ("windows", "unavailable"))
            return
        self.assertEqual(info["state"], "not_prepared")
        ready = self.call("/v1/bots/linux", {"id": bot_id, "action": "prepare"})
        self.assertEqual(ready["state"], "ready")
        checked = self.call("/v1/bots/linux", {"id": bot_id, "action": "check"})
        self.assertIn("nom=alwaysbot-" + bot_id, checked["check"])
        again = self.call("/v1/bots/linux?id=" + bot_id)
        self.assertEqual(again["commands"], 1)

    def test_unknown_bot_and_action_are_refused(self):
        self.assertEqual(self.call("/v1/bots/linux?id=b999")["_status"], 404)
        bot_id = self.a_bot()
        self.assertEqual(self.call("/v1/bots/linux", {"id": bot_id, "action": "delete"})["_status"], 400)
        self.assertEqual(self.call("/v1/bots/linux?id=../megatron")["_status"], 404)

    def test_without_a_session_nothing_is_shown(self):
        bot_id = self.a_bot()
        payload, _cookie = self.raw("/v1/bots/linux?id=" + bot_id, headers={"Cookie": "alwaysbot=faux"})
        self.assertIn(payload["_status"], (401, 403))

    def test_the_menu_opens_the_agent_folder(self):
        page = urllib.request.urlopen(self.base + "/", timeout=10).read().decode("utf-8")
        self.assertIn('id="linux"', page)
        self.assertIn("openLinux(bot.id)", page)
        self.assertNotIn("Le Linux séparé arrive sur Ubuntu.", page)


if __name__ == "__main__":
    unittest.main()

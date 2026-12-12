"""Le bot code dans son dossier : lire, modifier, lancer une commande, comme Claude Code."""

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from alwaysbot.bot import MAX_TOOL_ROUNDS, TOOL_GUIDE, Bot
from alwaysbot.linux_env import LinuxEnvs
from alwaysbot.studio import Studio
from alwaysbot.tools import describe_step, execute, redact

CONFIG = {"name": "AlwaysBot", "routing": {"default": {"base_url": "https://example.invalid/v1", "model": "fake", "api_key": "k"}}}


def call(name, args):
    return {"id": "c-" + name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class ScriptedModel:
    """A fake model that plays a list of tool rounds, then answers. Records what it was sent."""

    def __init__(self, rounds, answer="fini"):
        self.rounds = list(rounds)
        self.answer = answer
        self.seen: list[list[dict]] = []
        self.tools_seen: list = []

    def __call__(self, base_url, api_key, model, messages, tools=None):
        self.seen.append([dict(m) for m in messages])
        self.tools_seen.append(tools)
        if self.rounds:
            return {"role": "assistant", "content": "", "tool_calls": self.rounds.pop(0)}
        return {"role": "assistant", "content": self.answer}

    def tool_results(self):
        return [m["content"] for m in self.seen[-1] if m.get("role") == "tool"]


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "folder"
        self.root.mkdir()
        self.outside = Path(self.tmp.name) / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("SECRET", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_edit_file_replaces_an_exact_snippet(self):
        (self.root / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        out = execute("edit_file", {"path": "app.py", "old_text": "return a - b", "new_text": "return a + b"}, self.root)
        self.assertTrue(out.startswith("edited app.py"))
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "def add(a, b):\n    return a + b\n")

    def test_edit_file_fails_clearly_when_missing_or_ambiguous(self):
        (self.root / "app.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
        missing = execute("edit_file", {"path": "app.py", "old_text": "y = 2", "new_text": "y = 3"}, self.root)
        self.assertIn("not found", missing)
        ambiguous = execute("edit_file", {"path": "app.py", "old_text": "x = 1", "new_text": "x = 3"}, self.root)
        self.assertIn("2 times", ambiguous)
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "x = 1\nx = 1\n")
        every = execute("edit_file", {"path": "app.py", "old_text": "x = 1", "new_text": "x = 3", "replace_all": True}, self.root)
        self.assertIn("2 remplacements", every)
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "x = 3\nx = 3\n")
        self.assertIn("missing file", execute("edit_file", {"path": "none.py", "old_text": "a", "new_text": "b"}, self.root))

    def test_read_with_line_numbers_and_search(self):
        (self.root / "pkg").mkdir()
        (self.root / "pkg" / "m.py").write_text("import os\n\ndef hello():\n    return 'Hi'\n", encoding="utf-8")
        read = execute("read_file", {"path": "pkg/m.py"}, self.root)
        self.assertEqual(read.splitlines()[2], "3\tdef hello():")
        part = execute("read_file", {"path": "pkg/m.py", "start_line": 3, "end_line": 3}, self.root)
        self.assertEqual(part, "3\tdef hello():")
        found = execute("search_files", {"query": "def \\w+", "glob": "*.py"}, self.root)
        self.assertEqual(found, "pkg/m.py:3: def hello():")
        self.assertEqual(execute("search_files", {"query": "absent"}, self.root), "aucun résultat")
        self.assertIn("missing file", execute("read_file", {"path": "absent.py"}, self.root))

    def test_files_cannot_leave_the_folder_even_through_a_symlink(self):
        os.symlink(self.outside / "secret.txt", self.root / "lien.txt")
        os.symlink(self.outside, self.root / "dossier")
        for name, args in (
            ("read_file", {"path": "../outside/secret.txt"}),
            ("read_file", {"path": str(self.outside / "secret.txt")}),
            ("read_file", {"path": "lien.txt"}),
            ("read_file", {"path": "dossier/secret.txt"}),
            ("edit_file", {"path": "lien.txt", "old_text": "SECRET", "new_text": "PWNED"}),
            ("edit_file", {"path": "../outside/secret.txt", "old_text": "SECRET", "new_text": "PWNED"}),
            ("write_file", {"path": "dossier/new.txt", "content": "x"}),
            ("write_file", {"path": "../outside/new.txt", "content": "x"}),
            ("list_dir", {"path": "dossier"}),
        ):
            out = execute(name, args, self.root)
            self.assertTrue(out.startswith("error:"), (name, args, out))
            self.assertNotIn("SECRET", out)
        self.assertEqual((self.outside / "secret.txt").read_text(encoding="utf-8"), "SECRET")
        self.assertFalse((self.outside / "new.txt").exists())
        self.assertNotIn("SECRET", execute("search_files", {"query": "SECRET"}, self.root))

    def test_commands_have_a_longer_bounded_timeout_and_no_keys_in_their_environment(self):
        with mock.patch.dict(os.environ, {"MINIMAX_API_KEY": "tres-secret", "GITHUB_TOKEN": "ghp_x"}):
            out = execute("run_command", {"command": "env; echo fini"}, self.root)
        self.assertTrue(out.startswith("exit 0"))
        self.assertNotIn("tres-secret", out)
        self.assertNotIn("GITHUB_TOKEN", out)
        started = time.time()
        out = execute("run_command", {"command": "sleep 5", "timeout_s": 1}, self.root)
        self.assertIn("timed out", out)
        self.assertLess(time.time() - started, 4)

    def test_steps_are_compact_and_hide_secrets(self):
        step = describe_step("run_command", {"command": "pytest -q"}, "exit 1\nFAILED test_x\nAPI_KEY=abcd1234\n", 2.0)
        self.assertEqual(step["exit"], 1)
        self.assertFalse(step["ok"])
        self.assertEqual(step["title"], "Commande")
        self.assertNotIn("abcd1234", step["output"])
        self.assertNotIn("ghp_abcdefghijklmnop", redact("jeton ghp_abcdefghijklmnop"))
        edit = describe_step("edit_file", {"path": "a.py", "old_text": "a - b", "new_text": "a + b"}, "edited a.py (1 remplacement)")
        self.assertEqual(edit["output"], "- a - b\n+ a + b")
        self.assertTrue(edit["ok"])


class BotFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.config = self.home / "config.json"
        self.config.write_text(json.dumps(CONFIG), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"ALWAYSBOT_LINUX": "off"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_each_bot_uses_its_own_folder_without_the_separate_linux(self):
        bot = Bot(self.config, self.home)
        self.assertFalse(bot.linux.probe()[0])
        for agent in ("b1", "b2"):
            model = ScriptedModel([
                [call("write_file", {"path": "qui.txt", "content": agent})],
                [call("run_command", {"command": "cat qui.txt; pwd"})],
            ])
            bot._post = model
            reply = bot.chat("écris", agent_id=agent, history=[])
            self.assertEqual(reply, "fini")
            own = self.home / "agents" / agent / "linux"
            self.assertEqual((own / "qui.txt").read_text(encoding="utf-8"), agent)
            self.assertIn(str(own.resolve()), model.tool_results()[-1])
        self.assertFalse((bot.workspace / "qui.txt").exists())
        listing = [s for s in bot.chat("x", agent_id="b1", history=[])]
        self.assertEqual(listing, list("fini"))

    def test_a_bot_cannot_read_another_bots_folder(self):
        bot = Bot(self.config, self.home)
        other = self.home / "agents" / "b2" / "linux"
        other.mkdir(parents=True)
        (other / "prive.txt").write_text("PRIVE-B2", encoding="utf-8")
        model = ScriptedModel([[call("read_file", {"path": "../../b2/linux/prive.txt"})]])
        bot._post = model
        reply = bot.chat("lis", agent_id="b1", history=[])
        self.assertEqual(reply, "fini")
        self.assertIn("sort du dossier", model.tool_results()[0])
        self.assertNotIn("PRIVE-B2", model.tool_results()[0])
        self.assertFalse(reply.steps[0]["ok"])

    def test_tool_errors_go_back_to_the_model_instead_of_crashing(self):
        bot = Bot(self.config, self.home)
        model = ScriptedModel([
            [call("read_file", {"path": "../../../.env"}), call("edit_file", {"path": "absent.py", "old_text": "a", "new_text": "b"})],
            [call("n_existe_pas", {})],
        ], answer="j'ai vu les erreurs")
        bot._post = model
        reply = bot.chat("fais", agent_id="b1", history=[])
        self.assertEqual(reply, "j'ai vu les erreurs")
        results = model.tool_results()
        self.assertTrue(all(r.startswith("error:") for r in results), results)
        self.assertEqual(len(reply.steps), 3)
        self.assertTrue(all(not s["ok"] for s in reply.steps))

    def test_enough_rounds_for_real_coding_with_a_cap(self):
        self.assertGreaterEqual(MAX_TOOL_ROUNDS, 16)
        self.assertLessEqual(MAX_TOOL_ROUNDS, 40)
        bot = Bot(self.config, self.home)
        rounds = [[call("write_file", {"path": "f" + str(i) + ".txt", "content": str(i)})] for i in range(10)]
        model = ScriptedModel(rounds, answer="dix fichiers")
        bot._post = model
        self.assertEqual(bot.chat("code", agent_id="b1", history=[]), "dix fichiers")
        # Endless tool calls: the loop stops at the cap and still answers.
        loop = ScriptedModel([[call("list_dir", {})]] * 200, answer="résumé")
        bot._post = loop
        reply = bot.chat("boucle", agent_id="b1", history=[])
        self.assertTrue(reply)
        self.assertLessEqual(len(loop.seen), MAX_TOOL_ROUNDS)
        self.assertIsNone(loop.tools_seen[-1])

    def test_existing_installs_learn_the_new_tools(self):
        bot = Bot(self.config, self.home)
        stale = bot.memory.root / "tools.md"
        stale.write_text("Outils disponibles, uniquement dans ton dossier de travail : list_dir, read_file, write_file, run_command, remember.", encoding="utf-8")
        again = Bot(self.config, self.home)
        model = ScriptedModel([])
        again._post = model
        again.chat("salut", agent_id="b1", history=[])
        system = model.seen[0][0]
        self.assertEqual(system["role"], "system")
        self.assertIn("edit_file", system["content"])
        self.assertIn("search_files", system["content"])
        self.assertEqual(system["content"].count("edit_file"), TOOL_GUIDE.count("edit_file"))
        names = {spec["function"]["name"] for spec in model.tools_seen[0]}
        self.assertTrue({"read_file", "edit_file", "search_files", "write_file", "run_command", "list_dir"} <= names)

    def test_steps_are_recorded_with_the_reply(self):
        bot = Bot(self.config, self.home)
        model = ScriptedModel([
            [call("write_file", {"path": "calc.py", "content": "def add(a, b):\n    return a - b\n"})],
            [call("read_file", {"path": "calc.py"})],
            [call("edit_file", {"path": "calc.py", "old_text": "a - b", "new_text": "a + b"})],
            [call("run_command", {"command": "python3 -c 'import calc; print(calc.add(2, 3))'"})],
        ], answer="Corrigé.")
        bot._post = model
        reply = bot.chat("corrige calc.py", agent_id="b1", history=[])
        self.assertEqual([s["tool"] for s in reply.steps], ["write_file", "read_file", "edit_file", "run_command"])
        self.assertEqual(reply.steps[2]["title"], "Fichier modifié")
        self.assertEqual(reply.steps[3]["exit"], 0)
        self.assertIn("5", reply.steps[3]["output"])

    def test_with_the_separate_linux_commands_never_fall_back_to_the_host(self):
        self.env.stop()
        try:
            if not sys.platform.startswith("linux") or not LinuxEnvs(self.home).probe()[0]:
                self.skipTest("pas de Linux séparé ici")
            bot = Bot(self.config, self.home)
            model = ScriptedModel([[call("run_command", {"command": "cat /proc/sys/kernel/hostname; echo ok > dedans.txt"})]])
            bot._post = model
            bot.chat("lance", agent_id="b1", history=[])
            self.assertIn("alwaysbot-b1", model.tool_results()[0])
            self.assertTrue((self.home / "agents" / "b1" / "linux" / "dedans.txt").exists())
            with mock.patch("alwaysbot.tools.run_host_command", side_effect=AssertionError("host shell used")):
                with mock.patch.object(bot.linux, "run", return_value="Linux séparé indisponible : test"):
                    model = ScriptedModel([[call("run_command", {"command": "echo x"})]])
                    bot._post = model
                    bot.chat("lance", agent_id="b1", history=[])
                self.assertIn("indisponible", model.tool_results()[0])
        finally:
            self.env.start()


class CodingHttpTests(unittest.TestCase):
    def setUp(self):
        import alwaysbot.__main__ as main_module

        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        config = home / "config.json"
        config.write_text(json.dumps(CONFIG), encoding="utf-8")
        self.home = home
        self.env = mock.patch.dict(os.environ, {"ALWAYSBOT_LINUX": "off"})
        self.env.start()
        bot = main_module._bot(argparse.Namespace(config=str(config), home=str(home)))
        self.model = ScriptedModel([])
        bot._post = self.model
        self.bot = bot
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
        self.env.stop()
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

    def wait_reply(self, chat_id, count):
        end = time.time() + 10
        while time.time() < end:
            chat = self.call("/v1/chats?id=" + chat_id)["chat"]
            if len(chat["messages"]) >= count and not any(m.get("pending") for m in chat["messages"]):
                return chat
            time.sleep(0.1)
        return self.call("/v1/chats?id=" + chat_id)["chat"]

    def test_the_chat_endpoint_returns_the_steps_and_they_persist(self):
        bot_id = self.call("/v1/studio")["bots"][0]["id"]
        chat_id = self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]
        self.model.rounds = [
            [call("write_file", {"path": "hello.py", "content": "print('salut')\n"})],
            [call("run_command", {"command": "python3 hello.py"})],
        ]
        self.model.answer = "J'ai créé hello.py et je l'ai lancé."
        self.call("/v1/chat", {"message": "écris hello.py", "chat_id": chat_id, "thread": chat_id})
        chat = self.wait_reply(chat_id, 2)
        reply = chat["messages"][-1]
        self.assertEqual(reply["role"], "assistant")
        self.assertEqual([s["tool"] for s in reply["steps"]], ["write_file", "run_command"])
        self.assertEqual(reply["steps"][0]["target"], "hello.py")
        self.assertEqual(reply["steps"][1]["exit"], 0)
        self.assertIn("salut", reply["steps"][1]["output"])
        own = self.home / "agents" / bot_id / "linux" / "hello.py"
        self.assertTrue(own.exists())
        # Reload: the steps are stored with the message.
        again = Studio(self.home / "studio.json").chat_view(chat_id)
        self.assertEqual(again["messages"][-1]["steps"], reply["steps"])

    def test_a_plain_reply_has_no_steps(self):
        bot_id = self.call("/v1/studio")["bots"][0]["id"]
        chat_id = self.call("/v1/chats", {"bot_id": bot_id})["chat"]["id"]
        self.call("/v1/chat", {"message": "bonjour", "chat_id": chat_id, "thread": chat_id})
        chat = self.wait_reply(chat_id, 2)
        self.assertNotIn("steps", chat["messages"][-1])


if __name__ == "__main__":
    unittest.main()
